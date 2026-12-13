"""Typed contracts passed between stages.

Models the LLM fills in (RequirementDoc, IntakeTurn, DataPlan, ArchitectureProposal, Backlog) have no
default values on purpose: OpenAI strict structured output requires every field to be present.
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class RequestType(StrEnum):
    REPORT = "report"
    DATA_PRODUCT = "data_product"
    APPLICATION = "application"
    UNKNOWN = "unknown"


class RequirementDoc(BaseModel):
    """The structured document the intake chatbot fills in behind the conversation."""

    title: str
    business_unit: str
    request_type: RequestType
    problem_statement: str
    business_questions: list[str]
    metrics: list[str]
    data_domains: list[str]
    consumers: str
    refresh_frequency: str
    deadline: str
    expected_value: str

    @classmethod
    def empty(cls) -> "RequirementDoc":
        return cls(
            title="", business_unit="", request_type=RequestType.UNKNOWN, problem_statement="",
            business_questions=[], metrics=[], data_domains=[], consumers="", refresh_frequency="",
            deadline="", expected_value="",
        )


class IntakeTurn(BaseModel):
    reply: str = Field(description="Next natural-language message to the business user.")
    document: RequirementDoc = Field(description="The full requirement document updated with everything known so far.")
    user_confirmed: bool = Field(description="True only when the user explicitly confirmed the final summary.")


class DataAssetRef(BaseModel):
    full_name: str = Field(description="Unity Catalog name, e.g. catalog.schema.table")
    kind: Literal["table", "metric_view"]
    reason: str


class DataPlan(BaseModel):
    assets: list[DataAssetRef]
    gaps: list[str] = Field(description="Data the request needs that was not found in the catalog.")
    notes: str


class ArchitectureProposal(BaseModel):
    summary: str
    pattern_id: str = Field(description="Closest approved pattern id (e.g. PAT-002) or 'none'.")
    follows_approved_pattern: bool
    deviation_rationale: str = Field(description="Why a better approach than the approved pattern is proposed; empty if none.")
    components: list[str]
    data_flow_mermaid: str = Field(description="Mermaid 'flowchart LR' diagram, no code fences.")
    risks: list[str]
    references: list[str] = Field(description="Pattern ids and documentation URLs used.")


class Track(StrEnum):
    DATA_ENGINEERING = "data_engineering"
    SOFTWARE_ENGINEERING = "software_engineering"
    BI_DASHBOARD = "bi_dashboard"


class Story(BaseModel):
    title: str
    description: str
    acceptance_criteria: list[str]
    track: Track


class Backlog(BaseModel):
    epic_title: str
    epic_description: str
    stories: list[Story]


class Stage(StrEnum):
    INTAKE = "intake"
    PO_REVIEW = "po_review"
    DATA_DISCOVERY = "data_discovery"
    ARCHITECTURE = "architecture"
    ARCHITECT_REVIEW = "architect_review"
    BACKLOG = "backlog"
    HANDOFF = "handoff"
    DONE = "done"
    REJECTED = "rejected"


class Decision(StrEnum):
    APPROVE = "approve"
    REWORK = "rework"
    REJECT = "reject"


class GateDecision(BaseModel):
    gate: str
    decision: Decision
    reviewer: str
    comment: str = ""
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class RunState(BaseModel):
    """Everything about one request. Kept in workflow shared state, so it is saved in every checkpoint."""

    run_id: str
    requester: str
    stage: Stage = Stage.INTAKE
    transcript: list[dict[str, str]] = []
    intake_turns: int = 0
    requirement: RequirementDoc | None = None
    data_plan: DataPlan | None = None
    architecture: ArchitectureProposal | None = None
    backlog: Backlog | None = None
    jira_keys: list[str] = []
    decisions: list[GateDecision] = []
    findings: dict[str, list[str]] = {}
    artifacts: list[str] = []

    def last_feedback(self, gate: str) -> str:
        """Reviewer comment if the latest decision at `gate` asked for rework, else empty."""
        for d in reversed(self.decisions):
            if d.gate == gate:
                return d.comment if d.decision == Decision.REWORK else ""
        return ""
