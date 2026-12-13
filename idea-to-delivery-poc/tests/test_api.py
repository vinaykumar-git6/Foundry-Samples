"""HTTP API contract with a fake workflow client (no Azure, no scheduler)."""

from contextlib import asynccontextmanager

import pytest
from conftest import OPS_USER
from fastapi.testclient import TestClient
from test_service import RUN_ID, FakeWorkflows, gate_request, user_request

from app import create_app
from idea2delivery.service import RunService


@pytest.fixture
def fake():
    return FakeWorkflows()


@pytest.fixture
def client(fake, store):
    @asynccontextmanager
    async def fake_service():
        yield RunService(fake, fake, store)

    with TestClient(create_app(fake_service)) as c:
        yield c


def test_health(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_start_follows_async_request_reply(client, fake):
    r = client.post("/runs", json={"requester": OPS_USER})
    assert r.status_code == 202
    run_id = r.json()["run_id"]
    assert r.headers["location"].endswith(f"/runs/{run_id}") and r.headers["retry-after"]
    assert client.get(f"/runs/{run_id}").headers["retry-after"]


def test_easy_auth_identity_wins_over_body(client, fake):
    client.post("/runs", json={"requester": "spoofed@example.com"}, headers={"X-MS-CLIENT-PRINCIPAL-NAME": OPS_USER})
    assert fake.started[0][0]["requester"] == OPS_USER


def test_answer_and_gate_decision(client, fake):
    fake.runtime[RUN_ID] = "RUNNING"
    fake.pending[RUN_ID] = [user_request()]
    body = client.get(f"/runs/{RUN_ID}").json()
    assert body["status"] == "waiting_for_input" and body["pending"][0]["kind"] == "user_input"
    assert client.post(f"/runs/{RUN_ID}/responses", json={"request_id": "req-1", "answer": "idea"}).status_code == 202

    fake.pending[RUN_ID] = [gate_request()]
    r = client.post(f"/runs/{RUN_ID}/responses", json={"request_id": "req-2", "decision": "approve", "reviewer": "x"},
                    headers={"X-MS-CLIENT-PRINCIPAL-NAME": "po@example.com"})
    assert r.status_code == 202
    assert fake.sent[-1] == (RUN_ID, "req-2", {"decision": "approve", "reviewer": "po@example.com", "comment": ""})


def test_errors(client, fake):
    assert client.post("/runs", json={}).status_code == 422
    assert client.get(f"/runs/{RUN_ID}").status_code == 404
    fake.runtime[RUN_ID] = "RUNNING"
    assert client.post(f"/runs/{RUN_ID}/responses", json={"request_id": "nope", "answer": "hi"}).status_code == 409
    assert client.post(f"/runs/{RUN_ID}/retry").status_code == 409
