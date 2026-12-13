"""Orchestration as a Microsoft Agent Framework workflow, hosted durably on Durable Task Scheduler.

Graph (each box is an Executor; humans are reached through request_info / response_handler):

    start -> intake <-> product_owner gate -> data_discovery -> architecture <-> architect gate -> backlog -> handoff

Hosting follows the `09_workflow_hitl` sample (microsoft/agent-framework-durable-extension):
`DurableAIAgentWorker.configure_workflow` turns each executor into a durable activity and the graph into a
durable orchestration that checkpoints every step and survives restarts. Consequences for this code:

- Executors may run more than once (activity retries), on any worker replica, each call in its own event
  loop. Side effects are idempotent overwrites to shared storage; LLM clients are created per call.
- Run data (`RunState`) lives in workflow shared state as JSON. Human requests are plain JSON dicts so the
  API can read them from the orchestration status without unpickling anything.
- The graph and gates are fixed code; LLM agents only do the work inside a stage.
"""

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from agent_framework import Executor, Workflow, WorkflowBuilder, WorkflowContext, handler, response_handler
from pydantic import BaseModel

from .handoff import gate_summary, render_architecture, render_build_request
from .models import (ArchitectureProposal, Backlog, DataPlan, Decision, GateDecision, IntakeTurn, RequirementDoc,
                     RunState, Stage)
from .policy import can_auto_approve, check_architecture, enforce_data_access, missing_fields, route_stories
from .storage import ArtifactStore
from .systems import MockJira, MockUnityCatalog, PatternLibrary

WORKFLOW_NAME = "idea2delivery"
PO_GATE = "product_owner"
ARCHITECT_GATE = "architect"
STATE_KEY = "run"
OPENING = "Hi! Tell me about the report or data idea you have."
MAX_SUPERSTEPS = 500


@dataclass
class StartRun:
    run_id: str
    requester: str


class GateReviewResponse(BaseModel):
    decision: Literal["approve", "rework", "reject"]
    reviewer: str
    comment: str = ""


def user_input_request(s: RunState, prompt: str) -> dict[str, Any]:
    return {"kind": "user_input", "run_id": s.run_id, "stage": s.stage.value, "prompt": prompt}


def gate_request(gate: str, s: RunState, findings: list[str]) -> dict[str, Any]:
    return {"kind": "gate_review", "run_id": s.run_id, "stage": s.stage.value, "gate": gate,
            "summary": gate_summary(gate, s), "findings": findings}


class AgentsPort(Protocol):
    async def intake(self, transcript: list[dict[str, str]], doc: RequirementDoc, feedback: str) -> IntakeTurn: ...
    async def discover_data(self, requirement: RequirementDoc, requester: str) -> DataPlan: ...
    async def design_architecture(self, requirement: RequirementDoc, data_plan: DataPlan, feedback: str) -> ArchitectureProposal: ...
    async def plan_backlog(self, requirement: RequirementDoc, data_plan: DataPlan, architecture: ArchitectureProposal) -> Backlog: ...


@dataclass
class Deps:
    agents: AgentsPort
    catalog: MockUnityCatalog
    patterns: PatternLibrary
    jira: MockJira
    store: ArtifactStore
    auto_gates: set[str] = field(default_factory=set)
    max_intake_turns: int = 12

    async def write(self, s: RunState, name: str, content: str) -> None:
        await self.store.write(s.run_id, name, content)
        s.artifacts = sorted(set(s.artifacts) | {name})


def load_run(ctx: WorkflowContext[Any, Any]) -> RunState:
    return RunState.model_validate(ctx.get_state(STATE_KEY))


async def save_run(ctx: WorkflowContext[Any, Any], deps: Deps, s: RunState) -> None:
    """Commit to workflow state (durable) and mirror to state.json for the API and humans to read."""
    ctx.set_state(STATE_KEY, s.model_dump(mode="json"))
    await deps.store.write(s.run_id, "state.json", s.model_dump_json(indent=2))


class StageExecutor(Executor):
    def __init__(self, id: str, deps: Deps):
        super().__init__(id=id)
        self.deps = deps


class StartExecutor(StageExecutor):
    @handler
    async def start(self, msg: StartRun, ctx: WorkflowContext[str]) -> None:
        s = RunState(run_id=msg.run_id, requester=msg.requester)
        await save_run(ctx, self.deps, s)
        await ctx.send_message(s.run_id, target_id="intake")


class IntakeExecutor(StageExecutor):
    @handler
    async def begin(self, run_id: str, ctx: WorkflowContext[str]) -> None:
        """Start of the conversation, or a new round after the product owner asked for rework."""
        s = load_run(ctx)
        feedback = s.last_feedback(PO_GATE)
        s.stage, s.intake_turns = Stage.INTAKE, 0
        prompt = (f"The product owner asked for more detail: {feedback}\nCan you help me fill that in?"
                  if feedback and s.requirement else OPENING)
        await self._ask(ctx, s, prompt)

    @response_handler
    async def on_user_message(self, request: dict, answer: str, ctx: WorkflowContext[str]) -> None:
        s = load_run(ctx)
        s.transcript.append({"role": "user", "text": answer})
        s.intake_turns += 1
        turn = await self.deps.agents.intake(s.transcript, s.requirement or RequirementDoc.empty(), s.last_feedback(PO_GATE))
        s.requirement = turn.document
        missing = missing_fields(turn.document)
        if (turn.user_confirmed and not missing) or s.intake_turns >= self.deps.max_intake_turns:
            s.transcript.append({"role": "assistant", "text": "Thanks - your request has been sent to the product owner for review."})
            s.findings["intake"] = [f"Missing field: {f}" for f in missing]
            s.stage = Stage.PO_REVIEW
            await save_run(ctx, self.deps, s)
            await ctx.send_message(s.run_id, target_id=PO_GATE)
        else:
            await self._ask(ctx, s, turn.reply)

    async def _ask(self, ctx: WorkflowContext[str], s: RunState, prompt: str) -> None:
        s.transcript.append({"role": "assistant", "text": prompt})
        await save_run(ctx, self.deps, s)
        await ctx.request_info(user_input_request(s, prompt), str)


class GateExecutor(StageExecutor):
    """A human approval step. Auto-approves only when configured AND the stage produced no findings."""

    def __init__(self, gate: str, deps: Deps, finding_keys: list[str], approve: tuple[str, Stage], rework: tuple[str, Stage]):
        super().__init__(gate, deps)
        self.gate, self.finding_keys, self.approve_to, self.rework_to = gate, finding_keys, approve, rework

    @handler
    async def review(self, run_id: str, ctx: WorkflowContext[str, dict]) -> None:
        s = load_run(ctx)
        findings = [f for key in self.finding_keys for f in s.findings.get(key, [])]
        if can_auto_approve(self.gate, self.deps.auto_gates, findings):
            await self._apply(ctx, s, GateDecision(gate=self.gate, decision=Decision.APPROVE, reviewer="policy:auto-approve"))
        else:
            await ctx.request_info(gate_request(self.gate, s, findings), GateReviewResponse)

    @response_handler
    async def on_decision(self, request: dict, response: GateReviewResponse, ctx: WorkflowContext[str, dict]) -> None:
        decision = GateDecision(gate=self.gate, decision=Decision(response.decision), reviewer=response.reviewer,
                                comment=response.comment)
        await self._apply(ctx, load_run(ctx), decision)

    async def _apply(self, ctx: WorkflowContext[str, dict], s: RunState, decision: GateDecision) -> None:
        s.decisions.append(decision)
        if decision.decision == Decision.REJECT:
            s.stage = Stage.REJECTED
            await save_run(ctx, self.deps, s)
            await ctx.yield_output({"run_id": s.run_id, "stage": s.stage.value, "artifacts": s.artifacts})
            return
        target, s.stage = self.approve_to if decision.decision == Decision.APPROVE else self.rework_to
        await save_run(ctx, self.deps, s)
        await ctx.send_message(s.run_id, target_id=target)


class DataDiscoveryExecutor(StageExecutor):
    @handler
    async def run(self, run_id: str, ctx: WorkflowContext[str]) -> None:
        s = load_run(ctx)
        assert s.requirement
        plan = await self.deps.agents.discover_data(s.requirement, s.requester)
        s.data_plan, s.findings["data_discovery"] = enforce_data_access(plan, self.deps.catalog.accessible(s.requester))
        s.stage = Stage.ARCHITECTURE
        await save_run(ctx, self.deps, s)
        await ctx.send_message(s.run_id, target_id="architecture")


class ArchitectureExecutor(StageExecutor):
    @handler
    async def run(self, run_id: str, ctx: WorkflowContext[str]) -> None:
        s = load_run(ctx)
        assert s.requirement and s.data_plan
        s.architecture = await self.deps.agents.design_architecture(s.requirement, s.data_plan, s.last_feedback(ARCHITECT_GATE))
        s.findings["architecture"] = check_architecture(s.architecture, self.deps.patterns.approved_ids())
        await self.deps.write(s, "architecture.md", render_architecture(s))
        s.stage = Stage.ARCHITECT_REVIEW
        await save_run(ctx, self.deps, s)
        await ctx.send_message(s.run_id, target_id=ARCHITECT_GATE)


class BacklogExecutor(StageExecutor):
    @handler
    async def run(self, run_id: str, ctx: WorkflowContext[str]) -> None:
        s = load_run(ctx)
        assert s.requirement and s.data_plan and s.architecture
        s.backlog = await self.deps.agents.plan_backlog(s.requirement, s.data_plan, s.architecture)
        # A real Jira client must create issues idempotently (e.g. a label "run:<run_id>:<n>" checked before
        # create): this activity can run again after a crash.
        s.jira_keys, payloads = self.deps.jira.create_backlog(s.backlog)
        await self.deps.write(s, "jira-issues.json", payloads)
        s.stage = Stage.HANDOFF
        await save_run(ctx, self.deps, s)
        await ctx.send_message(s.run_id, target_id="handoff")


class HandoffExecutor(StageExecutor):
    @handler
    async def run(self, run_id: str, ctx: WorkflowContext[Any, dict]) -> None:
        s = load_run(ctx)
        assert s.backlog
        for track, stories in route_stories(s.backlog, s.jira_keys[1:]).items():
            await self.deps.write(s, f"handoff-{track.value}.md", render_build_request(s, track, stories))
        s.stage = Stage.DONE
        await save_run(ctx, self.deps, s)
        await ctx.yield_output({"run_id": s.run_id, "stage": s.stage.value, "artifacts": s.artifacts})


def build_workflow(deps: Deps) -> Workflow:
    start = StartExecutor("start", deps)
    intake = IntakeExecutor("intake", deps)
    po_gate = GateExecutor(PO_GATE, deps, ["intake"], approve=("data_discovery", Stage.DATA_DISCOVERY),
                           rework=("intake", Stage.INTAKE))
    discovery = DataDiscoveryExecutor("data_discovery", deps)
    architecture = ArchitectureExecutor("architecture", deps)
    architect_gate = GateExecutor(ARCHITECT_GATE, deps, ["data_discovery", "architecture"],
                                  approve=("backlog", Stage.BACKLOG), rework=("architecture", Stage.ARCHITECTURE))
    backlog = BacklogExecutor("backlog", deps)
    handoff = HandoffExecutor("handoff", deps)
    return (
        WorkflowBuilder(name=WORKFLOW_NAME, start_executor=start, max_iterations=MAX_SUPERSTEPS)
        .add_edge(start, intake)
        .add_edge(intake, po_gate)
        .add_edge(po_gate, discovery)
        .add_edge(po_gate, intake)
        .add_edge(discovery, architecture)
        .add_edge(architecture, architect_gate)
        .add_edge(architect_gate, backlog)
        .add_edge(architect_gate, architecture)
        .add_edge(backlog, handoff)
        .build()
    )
