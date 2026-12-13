"""Render the build request handed to the existing coding agents (one per delivery track)."""

from .models import RunState, Story, Track

TRACK_TEAM = {
    Track.DATA_ENGINEERING: "Data engineering coding agents (Databricks pipelines)",
    Track.SOFTWARE_ENGINEERING: "Software engineering coding agents",
    Track.BI_DASHBOARD: "Power BI dashboard agent",
}

GUARDRAILS = """\
- Work only in a feature branch and open a pull request; a human reviews and merges. Never deploy to production.
- Use only the data assets listed below. They were checked against the requester's Unity Catalog permissions.
  Anything else needs an access request first.
- Reports may read gold tables and certified metric views only.
- Add automated tests for every acceptance criterion and keep secrets out of code (use managed identity / secret scopes)."""


def render_build_request(state: RunState, track: Track, stories: list[tuple[str, Story]]) -> str:
    req, arch, data = state.requirement, state.architecture, state.data_plan
    assert req and arch and data, "handoff needs requirement, architecture and data plan"
    assets = "\n".join(f"- `{a.full_name}` ({a.kind}): {a.reason}" for a in data.assets) or "- none"
    story_md = "\n\n".join(
        f"### {key} - {s.title}\n{s.description}\n\nAcceptance criteria:\n" + "\n".join(f"- [ ] {c}" for c in s.acceptance_criteria)
        for key, s in stories
    )
    return f"""# Build request: {req.title}

**For:** {TRACK_TEAM[track]}
**Run:** `{state.run_id}` | **Requested by:** {state.requester} ({req.business_unit}) | **Epic:** {state.jira_keys[0]}

## Business context
{req.problem_statement}

Business questions:
{chr(10).join(f"- {q}" for q in req.business_questions)}

- Value: {req.expected_value}
- Refresh: {req.refresh_frequency}
- Consumers: {req.consumers}

## Approved architecture ({arch.pattern_id})
{arch.summary}

```mermaid
{arch.data_flow_mermaid}
```

## Data assets (permission-checked)
{assets}

## Stories
{story_md}

## Guardrails
{GUARDRAILS}
"""


def gate_summary(gate: str, state: RunState) -> str:
    """What the human reviewer sees at a gate."""
    if gate == "product_owner":
        assert state.requirement, "no requirement to review"
        return "Requirement document:\n\n```json\n" + state.requirement.model_dump_json(indent=2) + "\n```"
    arch, data = state.architecture, state.data_plan
    assert arch and data, "no architecture to review"
    assets = ", ".join(f"`{a.full_name}`" for a in data.assets) or "none"
    gaps = "; ".join(data.gaps) or "none"
    return (f"**Data assets:** {assets}\n\n**Data gaps:** {gaps}\n\n"
            f"**Architecture ({arch.pattern_id}):** {arch.summary}\n\nFull proposal: artifact `architecture.md`")


def render_architecture(state: RunState) -> str:
    arch = state.architecture
    assert arch, "no architecture proposal"
    return f"""# Architecture proposal - {state.requirement.title if state.requirement else state.run_id}

{arch.summary}

- Pattern: {arch.pattern_id} (follows approved pattern: {arch.follows_approved_pattern})
- Deviation rationale: {arch.deviation_rationale or "n/a"}

```mermaid
{arch.data_flow_mermaid}
```

## Components
{chr(10).join(f"- {c}" for c in arch.components)}

## Risks
{chr(10).join(f"- {r}" for r in arch.risks)}

## References
{chr(10).join(f"- {r}" for r in arch.references)}
"""
