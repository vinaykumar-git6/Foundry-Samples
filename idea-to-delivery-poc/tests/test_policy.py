from conftest import OPS_USER, backlog, complete_doc, data_plan, proposal

from idea2delivery.models import RequestType, RequirementDoc, Track
from idea2delivery.policy import can_auto_approve, check_architecture, enforce_data_access, missing_fields, route_stories


def test_empty_doc_is_missing_every_required_field():
    missing = missing_fields(RequirementDoc.empty())
    assert "title" in missing and "metrics" in missing and "request_type" in missing


def test_complete_doc_has_no_missing_fields_and_deadline_is_optional():
    assert missing_fields(complete_doc()) == []


def test_unknown_request_type_is_flagged():
    doc = complete_doc().model_copy(update={"request_type": RequestType.UNKNOWN})
    assert missing_fields(doc) == ["request_type"]


def test_enforce_data_access_drops_unauthorised_and_hallucinated_assets(catalog):
    plan = data_plan("metrics.customer.nps", "metrics.finance.total_revenue", "gold.made.up_table")
    checked, findings = enforce_data_access(plan, catalog.accessible(OPS_USER))
    assert [a.full_name for a in checked.assets] == ["metrics.customer.nps"]
    assert len(findings) == 2
    assert any("metrics.finance.total_revenue" in g for g in checked.gaps)


def test_architecture_following_approved_pattern_has_no_findings(patterns):
    assert check_architecture(proposal(), patterns.approved_ids()) == []


def test_architecture_deviation_is_always_flagged(patterns):
    findings = check_architecture(
        proposal(pattern_id="none", follows_approved_pattern=False, deviation_rationale="Streaming beats SFTP here"),
        patterns.approved_ids())
    assert any(f.startswith("DEVIATION") for f in findings)


def test_architecture_deviation_without_rationale_and_unknown_pattern(patterns):
    assert check_architecture(proposal(follows_approved_pattern=False), patterns.approved_ids()) == [
        "Deviates from approved patterns without a rationale."]
    assert "not an approved pattern" in check_architecture(proposal(pattern_id="PAT-999"), patterns.approved_ids())[0]


def test_architecture_without_mermaid_is_flagged(patterns):
    assert check_architecture(proposal(data_flow_mermaid=""), patterns.approved_ids())


def test_unquoted_parentheses_in_mermaid_label_are_flagged(patterns):
    # Regression: the live model produced NPS[metrics.customer.nps (metric view)], which Mermaid cannot parse.
    bad = proposal(data_flow_mermaid="flowchart LR\n  NPS[metrics.customer.nps (metric view)] --> PBI[Power BI]")
    assert "unquoted node labels" in check_architecture(bad, patterns.approved_ids())[0]
    good = proposal(data_flow_mermaid='flowchart LR\n  NPS["metrics.customer.nps (metric view)"] --> DB[(Delta)]')
    assert check_architecture(good, patterns.approved_ids()) == []


def test_auto_approve_only_for_configured_gate_without_findings():
    assert can_auto_approve("architect", {"architect"}, []) is True
    assert can_auto_approve("architect", {"architect"}, ["DEVIATION: ..."]) is False
    assert can_auto_approve("product_owner", {"architect"}, []) is False


def test_route_stories_groups_by_track_and_keeps_jira_keys():
    routed = route_stories(backlog(), ["DATA-2", "DATA-3", "DATA-4"])
    assert [k for k, _ in routed[Track.DATA_ENGINEERING]] == ["DATA-2", "DATA-4"]
    assert [k for k, _ in routed[Track.BI_DASHBOARD]] == ["DATA-3"]
