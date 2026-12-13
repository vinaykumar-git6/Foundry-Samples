import asyncio
import json

import pytest
from conftest import OPS_USER, backlog

from idea2delivery.systems import to_jira_issues


def test_search_returns_only_assets_the_user_can_read(catalog):
    names = [a["full_name"] for a in catalog.search(OPS_USER, "nps revenue")]
    assert "metrics.customer.nps" in names
    assert "metrics.finance.total_revenue" not in names


def test_search_never_leaks_grants(catalog):
    assert all("allowed_groups" not in a for a in catalog.search(OPS_USER, "nps"))


def test_unknown_user_sees_nothing(catalog):
    assert catalog.accessible("new.joiner@example.com") == set()
    assert catalog.accessible("someone@else.com") == set()


def test_user_lookup_is_case_insensitive(catalog):
    assert catalog.accessible(OPS_USER.upper()) == catalog.accessible(OPS_USER)


def test_pattern_library_loads_markdown(patterns):
    assert patterns.approved_ids() == {"PAT-001", "PAT-002", "PAT-003", "PAT-004"}
    assert "Medallion" in patterns.get("PAT-002")
    assert "not found" in patterns.get("PAT-404")


def test_jira_payloads_epic_first_then_labelled_stories():
    issues = to_jira_issues(backlog(), "DATA")
    assert issues[0]["fields"]["issuetype"]["name"] == "Epic"
    assert issues[1]["fields"]["labels"] == ["data_engineering"]
    assert "- row per route/month" in issues[1]["fields"]["description"]


def test_mock_jira_returns_keys_and_payloads(jira):
    keys, payloads = jira.create_backlog(backlog())
    assert keys == ["DATA-1", "DATA-2", "DATA-3", "DATA-4"]
    assert len(json.loads(payloads)) == 4


def test_local_store_create_once_and_name_validation(store):
    async def scenario():
        run_id = "20260101-000000-abcdef"
        assert await store.create_once(run_id, "reply-1.json", "a") is True
        assert await store.create_once(run_id, "reply-1.json", "b") is False
        assert await store.read(run_id, "reply-1.json") == "a"
        await store.delete(run_id, "reply-1.json")
        assert await store.read(run_id, "reply-1.json") is None
        for bad in (("../x", "a.md"), (run_id, "../../secret"), (run_id, "a/b.md")):
            with pytest.raises(ValueError):
                await store.read(*bad)
    asyncio.run(scenario())
