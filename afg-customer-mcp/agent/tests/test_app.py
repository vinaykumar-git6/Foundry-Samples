import base64
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import app as portal

CONFIG = {
    "tenantId": "11111111-1111-1111-1111-111111111111", "clientAppId": "22222222-2222-2222-2222-222222222222",
    "mcpResource": "api://33333333-3333-3333-3333-333333333333",
    "mcpServerUrl": "https://apim.example.net/customers-mcp/mcp",
    "foundryEndpoint": "https://foundry.example.net/", "modelDeployment": "gpt-5.4",
    "keyVaultUrl": "https://kv.example.net/", "clientCertName": "cert",
}


def fake_token(**claims):
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"e30.{body}.sig"


APP_TOKEN = fake_token(aud=CONFIG["mcpResource"], roles=["Mcp.Customers.Read"], azp=CONFIG["clientAppId"],
                       idtyp="app", exp=2000000000)


class FakeCredential:
    def __init__(self):
        self.scopes = []

    def get_token(self, *scopes):
        self.scopes.extend(scopes)
        return SimpleNamespace(token=APP_TOKEN)


def client_for(runner=None, port=8780, credential=None):
    async def default_runner(token, question):
        return {"status": "success", "answer": f"echo {question}", "tools": [], "token_seen": token}

    identity = portal.ClientIdentity(CONFIG, credential=credential or FakeCredential())
    app = portal.create_app(CONFIG, identity=identity, runner=runner or default_runner, port=port)
    return TestClient(app, base_url=f"http://localhost:{port}")


ORIGIN = {"Origin": "http://localhost:8780"}


def test_load_config_rejects_non_https(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({**CONFIG, "mcpServerUrl": "http://insecure/mcp"}))
    with pytest.raises(ValueError):
        portal.load_config(path)


def test_load_config_ok(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({**CONFIG, "extra": "ignored"}))
    assert portal.load_config(path) == CONFIG


def test_certificate_from_path_skips_key_vault(tmp_path, monkeypatch):
    cert = tmp_path / "client.pem"
    cert.write_bytes(b"PEM")
    monkeypatch.setenv("AFG_CLIENT_CERT_PATH", str(cert))
    assert portal.load_certificate(CONFIG) == b"PEM"


@pytest.mark.parametrize("payload", [None, {}, {"question": 1}, {"question": "  "}, {"question": "x" * 1001}])
def test_parse_question_rejects_bad_input(payload):
    with pytest.raises(ValueError):
        portal.parse_question(payload)


def test_token_summary_shows_app_only_claims():
    summary = portal.token_summary(APP_TOKEN)
    assert summary["roles"] == ["Mcp.Customers.Read"] and summary["tokenType"] == "app"
    assert summary["clientApp"] == CONFIG["clientAppId"]


def test_summarize_pairs_calls_with_results():
    response = SimpleNamespace(text="Aisha is Platinum.", messages=[
        SimpleNamespace(contents=[SimpleNamespace(type="function_call", call_id="1", name="get-customer",
                                                  arguments='{"customerId":"C1001"}')]),
        SimpleNamespace(contents=[SimpleNamespace(type="function_result", call_id="1", result='{"name":"Aisha"}',
                                                  exception=None)]),
    ])
    result = portal.summarize(response)
    assert result["status"] == "success"
    assert result["tools"][0]["name"] == "get-customer" and "Aisha" in result["tools"][0]["result"]


def test_summarize_reports_tool_error():
    response = SimpleNamespace(text="", messages=[SimpleNamespace(contents=[
        SimpleNamespace(type="function_call", call_id="1", name="get-customer", arguments="{}"),
        SimpleNamespace(type="function_result", call_id="1", result=None, exception=RuntimeError("401")),
    ])])
    assert portal.summarize(response)["status"] == "tool_error"


def test_ask_needs_no_sign_in_and_sends_app_token_for_mcp_scope():
    credential = FakeCredential()
    result = client_for(credential=credential).post("/api/ask", json={"question": "C1001?"}, headers=ORIGIN).json()
    assert result["answer"] == "echo C1001?" and result["token_seen"] == APP_TOKEN
    assert credential.scopes == [f"{CONFIG['mcpResource']}/.default"]


def test_me_shows_client_token_claims():
    body = client_for().get("/api/me").json()
    assert body["token"]["aud"] == CONFIG["mcpResource"] and body["model"] == "gpt-5.4"


def test_cross_origin_post_is_blocked():
    response = client_for().post("/api/ask", json={"question": "hi"}, headers={"Origin": "https://evil.example"})
    assert response.status_code == 403


def test_foreign_host_header_is_blocked():
    response = client_for().get("/api/me", headers={"Host": "attacker.example:8780"})
    assert response.status_code == 403


def test_security_headers_present():
    response = client_for().get("/")
    assert response.status_code == 200
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]


def test_simulation_is_served_with_its_own_csp_only():
    client = client_for()
    simulation = client.get("/simulation")
    assert simulation.status_code == 200 and "token flow" in simulation.text.lower()
    assert "script-src 'unsafe-inline'" in simulation.headers["Content-Security-Policy"]
    assert "unsafe-inline" not in client.get("/").headers["Content-Security-Policy"]


def test_agent_failure_returns_502_without_token():
    async def failing(token, question):
        raise RuntimeError("Client error '401 Unauthorized'")

    response = client_for(runner=failing).post("/api/ask", json={"question": "hi"}, headers=ORIGIN)
    assert response.status_code == 502 and APP_TOKEN not in response.text and "app role" in response.text
