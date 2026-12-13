"""Pure decision logic: no I/O, no LLM calls. Everything here is unit tested."""

import re

from .models import ArchitectureProposal, Backlog, DataPlan, RequestType, RequirementDoc, Story, Track

# A[label (x)] breaks Mermaid; A["label (x)"] and shapes like A[(db)] are fine.
UNQUOTED_PAREN_LABEL = re.compile(r'\[[^"\[\]()][^"\[\]]*\(')

REQUIRED_FIELDS = (
    "title", "business_unit", "problem_statement", "business_questions", "metrics",
    "data_domains", "consumers", "refresh_frequency", "expected_value",
)


def missing_fields(doc: RequirementDoc) -> list[str]:
    """The intake checklist: required fields that are still empty."""
    missing = [name for name in REQUIRED_FIELDS if not getattr(doc, name)]
    if doc.request_type == RequestType.UNKNOWN:
        missing.append("request_type")
    return missing


def enforce_data_access(plan: DataPlan, accessible: set[str]) -> tuple[DataPlan, list[str]]:
    """Drop any asset the requester cannot access (or that does not exist).

    The agent only sees permission-filtered search results, but the LLM output is never trusted:
    this is the deterministic guardrail that mirrors Unity Catalog permissions.
    """
    kept = [a for a in plan.assets if a.full_name in accessible]
    removed = [a for a in plan.assets if a.full_name not in accessible]
    findings = [f"Removed '{a.full_name}': not in catalog or requester has no access." for a in removed]
    gaps = plan.gaps + [f"Access request or new data needed for '{a.full_name}'" for a in removed]
    return plan.model_copy(update={"assets": kept, "gaps": gaps}), findings


def check_architecture(proposal: ArchitectureProposal, approved_pattern_ids: set[str]) -> list[str]:
    """Findings the architect must see at the review gate."""
    findings = []
    if proposal.follows_approved_pattern and proposal.pattern_id not in approved_pattern_ids:
        findings.append(f"Claims to follow pattern '{proposal.pattern_id}', which is not an approved pattern.")
    if not proposal.follows_approved_pattern:
        if not proposal.deviation_rationale.strip():
            findings.append("Deviates from approved patterns without a rationale.")
        else:
            findings.append("DEVIATION: proposes a non-approved pattern - architect must explicitly accept it.")
    if "flowchart" not in proposal.data_flow_mermaid and "graph" not in proposal.data_flow_mermaid:
        findings.append("Data-flow diagram is missing or not a Mermaid flowchart.")
    elif UNQUOTED_PAREN_LABEL.search(proposal.data_flow_mermaid):
        findings.append('Data-flow diagram has unquoted node labels with parentheses; Mermaid will not render it (use A["x (y)"]).')
    return findings


def can_auto_approve(gate: str, auto_gates: set[str], findings: list[str]) -> bool:
    """Gates start as human-only. A gate can later be switched to auto-approve via config,
    but never when the stage produced findings (e.g. an architecture deviation)."""
    return gate in auto_gates and not findings


def route_stories(backlog: Backlog, story_keys: list[str]) -> dict[Track, list[tuple[str, Story]]]:
    """Group (jira_key, story) pairs by the agent team that should build them."""
    routed: dict[Track, list[tuple[str, Story]]] = {}
    for key, story in zip(story_keys, backlog.stories, strict=True):
        routed.setdefault(story.track, []).append((key, story))
    return routed
