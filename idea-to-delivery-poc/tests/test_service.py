"""RunService contract against an in-memory fake of the durable workflow client (no scheduler needed)."""

import asyncio
from types import SimpleNamespace

import pytest
from conftest import OPS_USER

from idea2delivery.models import RunState, Stage
from idea2delivery.service import InvalidRequest, RunNotFound, RunService, reply_marker

RUN_ID = "20260101-000000-abcdef"


class FakeWorkflows:
    """Fake DurableWorkflowClient + raw TaskHubGrpcClient."""

    def __init__(self):
        self.runtime: dict[str, str] = {}
        self.pending: dict[str, list[dict]] = {}
        self.sent: list[tuple[str, str, object]] = []
        self.started: list[tuple[object, str]] = []
        self.rewound: list[str] = []
        self.failure = None
        self.fail_send = False

    def start_workflow(self, input=None, *, instance_id=None):
        self.started.append((input, instance_id))
        self.runtime[instance_id] = "RUNNING"
        return instance_id

    def get_runtime_status(self, instance_id):
        return self.runtime.get(instance_id)

    def get_pending_hitl_requests(self, instance_id):
        return self.pending.get(instance_id, [])

    def send_hitl_response(self, instance_id, request_id, response):
        if self.fail_send:
            raise ConnectionError("scheduler unavailable")
        self.sent.append((instance_id, request_id, response))

    def get_orchestration_state(self, instance_id, *, fetch_payloads=True):
        return SimpleNamespace(failure_details=self.failure)

    def rewind_orchestration(self, instance_id, *, reason=None):
        self.rewound.append(instance_id)
        self.runtime[instance_id] = "RUNNING"


def user_request(request_id="req-1"):
    return {"request_id": request_id, "source_executor_id": "intake",
            "data": {"kind": "user_input", "run_id": RUN_ID, "stage": "intake", "prompt": "Hi!"}}


def gate_request(request_id="req-2"):
    return {"request_id": request_id, "source_executor_id": "product_owner",
            "data": {"kind": "gate_review", "gate": "product_owner", "summary": "doc", "findings": ["x"]}}


@pytest.fixture
def fake():
    return FakeWorkflows()


@pytest.fixture
def service(fake, store):
    return RunService(fake, fake, store)


async def write_state(store, stage=Stage.PO_REVIEW, artifacts=()):
    state = RunState(run_id=RUN_ID, requester=OPS_USER, stage=stage, artifacts=list(artifacts))
    await store.write(RUN_ID, "state.json", state.model_dump_json())


def test_start_uses_run_id_as_instance_id(service, fake):
    status = asyncio.run(service.start(f"  {OPS_USER} "))
    assert fake.started == [({"run_id": status.run_id, "requester": OPS_USER}, status.run_id)]
    assert status.status == "running"


def test_status_mapping(service, fake, store):
    async def scenario():
        fake.runtime[RUN_ID] = "RUNNING"
        assert (await service.get(RUN_ID)).status == "running"
        fake.pending[RUN_ID] = [user_request()]
        status = await service.get(RUN_ID)
        assert status.status == "waiting_for_input" and status.pending[0].prompt == "Hi!"
        await write_state(store, Stage.DONE, ["architecture.md"])
        fake.runtime[RUN_ID] = "COMPLETED"
        status = await service.get(RUN_ID)
        assert (status.status, status.stage, status.artifacts) == ("completed", "done", ["architecture.md"])
    asyncio.run(scenario())


def test_failed_run_reports_innermost_error(service, fake):
    fake.runtime[RUN_ID] = "FAILED"
    fake.failure = SimpleNamespace(message="Activity task #3 failed", inner_failure=SimpleNamespace(
        message="TimeoutError: model timed out", inner_failure=None))
    status = asyncio.run(service.get(RUN_ID))
    assert status.status == "failed" and status.error == "TimeoutError: model timed out"


def test_unknown_payloads_are_ignored(service, fake):
    fake.runtime[RUN_ID] = "RUNNING"
    fake.pending[RUN_ID] = [{"request_id": "x", "data": {"__pickled__": "gAWV", "__type__": "evil:Thing"}}]
    assert asyncio.run(service.get(RUN_ID)).pending == []


def test_answer_is_delivered_once_and_hidden_until_the_workflow_moves_on(service, fake, store):
    async def scenario():
        fake.runtime[RUN_ID] = "RUNNING"
        fake.pending[RUN_ID] = [user_request()]
        await service.respond(RUN_ID, "req-1", "an idea")
        assert fake.sent == [(RUN_ID, "req-1", "an idea")]
        assert (await service.get(RUN_ID)).status == "running"  # scheduler still lists req-1; marker hides it
        with pytest.raises(InvalidRequest):
            await service.respond(RUN_ID, "req-1", "again")
        assert await store.read(RUN_ID, reply_marker("req-1")) is not None
    asyncio.run(scenario())


def test_failed_delivery_removes_the_marker_so_it_can_be_retried(service, fake, store):
    async def scenario():
        fake.runtime[RUN_ID] = "RUNNING"
        fake.pending[RUN_ID] = [user_request()]
        fake.fail_send = True
        with pytest.raises(ConnectionError):
            await service.respond(RUN_ID, "req-1", "an idea")
        assert await store.read(RUN_ID, reply_marker("req-1")) is None
        fake.fail_send = False
        await service.respond(RUN_ID, "req-1", "an idea")
        assert fake.sent == [(RUN_ID, "req-1", "an idea")]
    asyncio.run(scenario())


def test_response_validation(service, fake):
    async def scenario():
        fake.runtime[RUN_ID] = "RUNNING"
        fake.pending[RUN_ID] = [user_request(), gate_request()]
        with pytest.raises(InvalidRequest):
            await service.respond(RUN_ID, "req-1", "   ")
        with pytest.raises(InvalidRequest):
            await service.respond(RUN_ID, "req-1", {"decision": "approve"})
        with pytest.raises(InvalidRequest):
            await service.respond(RUN_ID, "req-2", {"decision": "maybe"})
        with pytest.raises(InvalidRequest):
            await service.respond(RUN_ID, "nope", "hi")
        assert fake.sent == []
    asyncio.run(scenario())


def test_retry_rewinds_only_failed_runs(service, fake):
    async def scenario():
        fake.runtime[RUN_ID] = "RUNNING"
        with pytest.raises(InvalidRequest):
            await service.retry(RUN_ID)
        fake.runtime[RUN_ID] = "FAILED"
        assert (await service.retry(RUN_ID)).status == "running"
        assert fake.rewound == [RUN_ID]
    asyncio.run(scenario())


def test_not_found_and_artifact_access(service, fake, store):
    async def scenario():
        with pytest.raises(RunNotFound):
            await service.get("../../etc")
        with pytest.raises(RunNotFound):
            await service.get(RUN_ID)  # unknown instance
        fake.runtime[RUN_ID] = "COMPLETED"
        await write_state(store, Stage.DONE, ["architecture.md"])
        await store.write(RUN_ID, "architecture.md", "# Architecture")
        assert await service.artifact(RUN_ID, "architecture.md") == "# Architecture"
        for name in ("state.json", reply_marker("req-1"), "missing.md"):
            with pytest.raises(RunNotFound):
                await service.artifact(RUN_ID, name)
    asyncio.run(scenario())
