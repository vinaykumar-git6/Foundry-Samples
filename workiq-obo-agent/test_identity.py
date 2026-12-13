import base64
import json

from identity import upn_from_access_token


def _token(claims: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"header.{body}.signature"


def test_upn_from_user_token():
    assert upn_from_access_token(_token({"upn": "admin@contoso.com"})) == "admin@contoso.com"


def test_upn_falls_back_to_preferred_username():
    assert upn_from_access_token(_token({"preferred_username": "a@b.com"})) == "a@b.com"


# Work IQ needs a user context: a service-principal az login must be refused (agent.py exits).
def test_service_principal_token_has_no_upn():
    assert upn_from_access_token(_token({"appid": "x"})) is None


def test_garbage_token_returns_none():
    assert upn_from_access_token("not-a-jwt") is None
