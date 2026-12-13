import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from app import main
from app.auth import AuthSettings, EntraTokenValidator

TENANT = "11111111-1111-1111-1111-111111111111"
API_APP = "22222222-2222-2222-2222-222222222222"
APIM_APP = "33333333-3333-3333-3333-333333333333"
OTHER_APP = "44444444-4444-4444-4444-444444444444"

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
WRONG_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
SETTINGS = AuthSettings(tenant_id=TENANT, api_app_id=API_APP, allowed_caller_app_ids=frozenset({APIM_APP}))


class FakeJwkClient:
    class _Key:
        key = KEY.public_key()

    def get_signing_key_from_jwt(self, token):
        return self._Key()


def make_token(key=KEY, **overrides):
    now = int(time.time())
    claims = {
        "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0", "aud": API_APP, "tid": TENANT,
        "iat": now, "nbf": now, "exp": now + 600, "azp": APIM_APP, "oid": "apim-mi",
        "roles": ["Customers.Read.All"],
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": "k1"})


@pytest.fixture
def client(monkeypatch):
    validator = EntraTokenValidator(SETTINGS, jwk_client=FakeJwkClient())
    monkeypatch.setattr(main, "get_validator", lambda: validator)
    return TestClient(main.app)


def call(client, token=None, path="/customers/C1001"):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.get(path, headers=headers)


def test_valid_v2_token_returns_customer(client):
    response = call(client, make_token())
    assert response.status_code == 200
    assert response.json()["name"] == "Aisha Rahman"


def test_valid_v1_token_with_api_uri_audience_and_appid(client):
    token = make_token(iss=f"https://sts.windows.net/{TENANT}/", aud=f"api://{API_APP}", azp=None, appid=APIM_APP)
    assert call(client, token).status_code == 200


def test_search_by_partial_name(client):
    response = call(client, make_token(), "/customers?name=rah")
    assert [c["customerId"] for c in response.json()] == ["C1001"]


@pytest.mark.parametrize("token", [
    None,
    make_token(key=WRONG_KEY),
    make_token(aud="api://someone-else"),
    make_token(iss="https://login.microsoftonline.com/other-tenant/v2.0"),
    make_token(tid="99999999-9999-9999-9999-999999999999"),
    make_token(exp=int(time.time()) - 3600),
])
def test_untrusted_tokens_are_401(client, token):
    response = call(client, token)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"].startswith('Bearer error="invalid_token"')


def test_missing_app_role_is_403(client):
    assert call(client, make_token(roles=["Something.Else"])).status_code == 403


def test_user_delegated_token_without_role_is_403(client):
    assert call(client, make_token(roles=None, scp="Customers.Read")).status_code == 403


def test_caller_other_than_apim_is_403(client):
    assert call(client, make_token(azp=OTHER_APP)).status_code == 403


def test_hs256_token_is_rejected(client):
    token = jwt.encode({"aud": API_APP}, "secret-key-of-sufficient-length-1234", algorithm="HS256")
    assert call(client, token).status_code == 401


def test_unknown_customer_is_404(client):
    assert call(client, make_token(), "/customers/C9999").status_code == 404


def test_healthz_is_anonymous(client):
    assert client.get("/healthz").status_code == 200
