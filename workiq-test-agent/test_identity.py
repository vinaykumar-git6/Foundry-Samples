import base64
import json

import pytest

from identity import check_same_user, upn_from_access_token, upn_from_workiq_me


def _token(claims: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"header.{body}.signature"


def test_upn_from_user_token():
    assert upn_from_access_token(_token({"upn": "admin@contoso.com"})) == "admin@contoso.com"


def test_upn_falls_back_to_preferred_username():
    assert upn_from_access_token(_token({"preferred_username": "a@b.com"})) == "a@b.com"


def test_service_principal_token_has_no_upn():
    assert upn_from_access_token(_token({"appid": "x"})) is None


def test_garbage_token_returns_none():
    assert upn_from_access_token("not-a-jwt") is None


def test_upn_from_workiq_me():
    text = '{"results": [{"data": {"userPrincipalName": "user@contoso.com"}, "statusCode": 200}]}'
    assert upn_from_workiq_me(text) == "user@contoso.com"


def test_upn_from_workiq_me_error_result():
    assert upn_from_workiq_me('{"results": [{"data": null, "statusCode": 401}]}') is None
    assert upn_from_workiq_me("oops") is None


def test_same_user_is_case_insensitive():
    check_same_user("Admin@Contoso.com", "admin@contoso.com")


# Regression: az login = admin@contoso.com but Work IQ silently used its cached default
# account user@contoso.com, so the agent read another user's M365 data.
def test_mismatched_workiq_user_is_refused():
    with pytest.raises(RuntimeError, match="user@contoso.com"):
        check_same_user("admin@contoso.com", "user@contoso.com")


def test_unknown_user_is_refused():
    with pytest.raises(RuntimeError):
        check_same_user(None, None)
    with pytest.raises(RuntimeError):
        check_same_user("admin@contoso.com", None)
