from pathlib import Path

import pytest

from idea2delivery.models import (ArchitectureProposal, Backlog, DataAssetRef, DataPlan, IntakeTurn, RequestType,
                                  RequirementDoc, Story, Track)
from idea2delivery.storage import LocalArtifactStore
from idea2delivery.systems import MockJira, MockUnityCatalog, PatternLibrary

DATA = Path(__file__).parent.parent / "data"
OPS_USER = "ops.analyst@example.com"


@pytest.fixture
def catalog() -> MockUnityCatalog:
    return MockUnityCatalog(DATA / "unity_catalog.json")


@pytest.fixture
def patterns() -> PatternLibrary:
    return PatternLibrary(DATA / "patterns")


@pytest.fixture
def jira() -> MockJira:
    return MockJira("DATA")


@pytest.fixture
def store(tmp_path) -> LocalArtifactStore:
    return LocalArtifactStore(tmp_path)


def complete_doc() -> RequirementDoc:
    return RequirementDoc(
        title="NPS by route", business_unit="Operations", request_type=RequestType.REPORT,
        problem_statement="Understand which routes drive low NPS.", business_questions=["Which routes have the lowest NPS?"],
        metrics=["NPS"], data_domains=["customer experience"], consumers="Ops leadership", refresh_frequency="daily",
        deadline="", expected_value="Target service fixes on the worst routes.",
    )


def data_plan(*names: str) -> DataPlan:
    return DataPlan(assets=[DataAssetRef(full_name=n, kind="table", reason="needed") for n in names], gaps=[], notes="")


def proposal(**overrides) -> ArchitectureProposal:
    values = dict(summary="Medallion + Power BI", pattern_id="PAT-002", follows_approved_pattern=True, deviation_rationale="",
                  components=["Databricks", "Power BI"], data_flow_mermaid="flowchart LR\n  A-->B", risks=[], references=["PAT-002"])
    return ArchitectureProposal(**(values | overrides))


def backlog() -> Backlog:
    return Backlog(epic_title="NPS by route", epic_description="Epic", stories=[
        Story(title="Gold NPS by route table", description="d", acceptance_criteria=["row per route/month"], track=Track.DATA_ENGINEERING),
        Story(title="NPS dashboard", description="d", acceptance_criteria=["shows bottom 10 routes"], track=Track.BI_DASHBOARD),
        Story(title="Daily refresh job", description="d", acceptance_criteria=["runs at 06:00"], track=Track.DATA_ENGINEERING),
    ])


class FakeAgents:
    """Deterministic stand-in for the Foundry agents. The intake 'user' confirms by answering 'yes'."""

    def __init__(self, architecture=None, fail_architecture_times=0):
        self.architecture = architecture or proposal()
        self.calls: list[str] = []
        self.feedback: list[str] = []
        self.fail_architecture_times = fail_architecture_times

    async def intake(self, transcript, doc, feedback):
        self.calls.append("intake")
        confirmed = transcript[-1]["text"] == "yes"
        return IntakeTurn(reply="Here is the summary - correct?", document=complete_doc(), user_confirmed=confirmed)

    async def discover_data(self, requirement, requester):
        self.calls.append("data")
        return data_plan("metrics.customer.nps", "metrics.finance.total_revenue")

    async def design_architecture(self, requirement, plan, feedback):
        self.calls.append("architecture")
        if self.fail_architecture_times:
            self.fail_architecture_times -= 1
            raise TimeoutError("model timed out")
        self.feedback.append(feedback)
        return self.architecture

    async def plan_backlog(self, requirement, plan, architecture):
        self.calls.append("backlog")
        return backlog()
