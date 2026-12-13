"""Workflow logic with fake agents, run in-process by the Agent Framework runner (no Azure, no scheduler).

The same graph runs durably on the worker; tests/test_durable.py covers that hosting."""

import asyncio
import json

from conftest import OPS_USER, FakeAgents, proposal

from idea2delivery.models import IntakeTurn, RequirementDoc
from idea2delivery.workflow import ARCHITECT_GATE, PO_GATE, Deps, GateReviewResponse, StartRun, build_workflow

RUN_ID = "20260101-000000-abcdef"


def make_deps(catalog, patterns, jira, store, agents=None, auto_gates=frozenset(), max_intake_turns=12) -> Deps:
    return Deps(agents=agents or FakeAgents(), catalog=catalog, patterns=patterns, jira=jira, store=store,
                auto_gates=set(auto_gates), max_intake_turns=max_intake_turns)


class Driver:
    """Runs the workflow and answers its human requests from a script."""

    def __init__(self, deps: Deps):
        self.workflow = build_workflow(deps)
        self.result = None

    async def start(self) -> list:
        self.result = await self.workflow.run(StartRun(RUN_ID, OPS_USER))
        return self.pending()

    def pending(self) -> list:
        return self.result.get_request_info_events()

    async def answer(self, response) -> list:
        request = self.pending()[0]
        self.result = await self.workflow.run(responses={request.request_id: response})
        return self.pending()

    def outputs(self) -> list:
        return self.result.get_outputs()


def gate(decision: str, comment: str = "") -> GateReviewResponse:
    return GateReviewResponse(decision=decision, reviewer="tester", comment=comment)


async def through_intake(driver: Driver) -> list:
    pending = await driver.start()
    assert pending[0].data["kind"] == "user_input" and pending[0].data["prompt"].startswith("Hi!")
    await driver.answer("I want NPS by route")
    return await driver.answer("yes")


def test_happy_path_runs_every_stage_and_writes_artifacts(catalog, patterns, jira, store, tmp_path):
    async def scenario():
        agents = FakeAgents()
        driver = Driver(make_deps(catalog, patterns, jira, store, agents))
        pending = await through_intake(driver)
        assert pending[0].data["kind"] == "gate_review" and pending[0].data["gate"] == PO_GATE
        assert "NPS by route" in pending[0].data["summary"]

        pending = await driver.answer(gate("approve"))
        assert pending[0].data["gate"] == ARCHITECT_GATE
        assert any("total_revenue" in f for f in pending[0].data["findings"])  # unauthorised asset removed

        assert await driver.answer(gate("approve")) == []
        assert driver.outputs()[-1]["stage"] == "done"
        assert agents.calls == ["intake", "intake", "data", "architecture", "backlog"]
        state = json.loads((tmp_path / RUN_ID / "state.json").read_text(encoding="utf-8"))
        assert state["artifacts"] == ["architecture.md", "handoff-bi_dashboard.md", "handoff-data_engineering.md",
                                      "jira-issues.json"]
        assert [d["gate"] for d in state["decisions"]] == [PO_GATE, ARCHITECT_GATE]
        handoff = (tmp_path / RUN_ID / "handoff-data_engineering.md").read_text(encoding="utf-8")
        assert "DATA-2" in handoff and "metrics.finance.total_revenue" not in handoff
    asyncio.run(scenario())


def test_requests_are_plain_json_for_the_api(catalog, patterns, jira, store):
    async def scenario():
        driver = Driver(make_deps(catalog, patterns, jira, store))
        pending = await driver.start()
        assert json.loads(json.dumps(pending[0].data)) == pending[0].data
        pending = await through_intake(Driver(make_deps(catalog, patterns, jira, store)))
        assert json.loads(json.dumps(pending[0].data)) == pending[0].data
    asyncio.run(scenario())


def test_architect_rework_feeds_comment_back(catalog, patterns, jira, store):
    async def scenario():
        agents = FakeAgents()
        driver = Driver(make_deps(catalog, patterns, jira, store, agents))
        await through_intake(driver)
        await driver.answer(gate("approve"))
        pending = await driver.answer(gate("rework", "Use Delta Sharing to Fabric"))
        assert pending[0].data["gate"] == ARCHITECT_GATE
        assert agents.feedback == ["", "Use Delta Sharing to Fabric"]
    asyncio.run(scenario())


def test_po_rework_returns_to_intake_with_feedback(catalog, patterns, jira, store):
    async def scenario():
        driver = Driver(make_deps(catalog, patterns, jira, store))
        await through_intake(driver)
        pending = await driver.answer(gate("rework", "Which cabins?"))
        assert pending[0].data["kind"] == "user_input" and "Which cabins?" in pending[0].data["prompt"]
    asyncio.run(scenario())


def test_po_reject_ends_the_run(catalog, patterns, jira, store):
    async def scenario():
        agents = FakeAgents()
        driver = Driver(make_deps(catalog, patterns, jira, store, agents))
        await through_intake(driver)
        assert await driver.answer(gate("reject", "Duplicate")) == []
        assert driver.outputs()[-1]["stage"] == "rejected"
        assert "data" not in agents.calls
    asyncio.run(scenario())


def test_auto_approve_never_skips_a_flagged_deviation(catalog, patterns, jira, store):
    async def scenario():
        deviating = proposal(pattern_id="none", follows_approved_pattern=False, deviation_rationale="Kafka beats SFTP")
        driver = Driver(make_deps(catalog, patterns, jira, store, FakeAgents(architecture=deviating),
                                  auto_gates={PO_GATE, ARCHITECT_GATE}))
        pending = await through_intake(driver)
        assert pending[0].data["gate"] == ARCHITECT_GATE  # PO gate auto-approved; architect gate needs a human
        assert any(f.startswith("DEVIATION") for f in pending[0].data["findings"])
    asyncio.run(scenario())


def test_intake_gives_up_after_max_turns_and_flags_missing_fields(catalog, patterns, jira, store):
    class NeverDone(FakeAgents):
        async def intake(self, transcript, doc, feedback):
            return IntakeTurn(reply="Tell me more", document=RequirementDoc.empty(), user_confirmed=True)

    async def scenario():
        driver = Driver(make_deps(catalog, patterns, jira, store, NeverDone(), max_intake_turns=2))
        await driver.start()
        await driver.answer("dunno")
        pending = await driver.answer("still dunno")
        assert pending[0].data["gate"] == PO_GATE
        assert "Missing field: title" in pending[0].data["findings"]
    asyncio.run(scenario())
