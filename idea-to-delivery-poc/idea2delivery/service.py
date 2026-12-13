"""Run lifecycle for the API, on top of the durable workflow client.

The Durable Task Scheduler owns execution and run state; this module only translates it for clients:
start a run, report status and pending human requests, deliver answers, and rewind a failed run.
All DurableWorkflowClient calls are blocking gRPC calls, so they run in a thread.
"""

import asyncio
import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel

from .models import RunState
from .storage import RUN_ID, ArtifactStore

Status = Literal["running", "waiting_for_input", "completed", "failed"]
DECISIONS = {"approve", "rework", "reject"}
FAILED_STATES = {"FAILED", "TERMINATED"}


class PendingRequest(BaseModel):
    request_id: str
    kind: Literal["user_input", "gate_review"]
    prompt: str = ""
    gate: str = ""
    summary: str = ""
    findings: list[str] = []


class RunStatus(BaseModel):
    run_id: str
    status: Status
    stage: str = "intake"
    pending: list[PendingRequest] = []
    artifacts: list[str] = []
    error: str = ""
    checked_at: datetime


class RunNotFound(Exception):
    pass


class InvalidRequest(Exception):
    pass


class WorkflowClient(Protocol):
    """The parts of agent_framework_durabletask.DurableWorkflowClient this service uses."""
    def start_workflow(self, input: Any = None, *, instance_id: str | None = None) -> str: ...
    def get_runtime_status(self, instance_id: str) -> str | None: ...
    def get_pending_hitl_requests(self, instance_id: str) -> list[dict[str, Any]]: ...
    def send_hitl_response(self, instance_id: str, request_id: str, response: Any) -> None: ...


class OrchestrationAdmin(Protocol):
    """The parts of durabletask's TaskHubGrpcClient this service uses."""
    def get_orchestration_state(self, instance_id: str, *, fetch_payloads: bool = True) -> Any: ...
    def rewind_orchestration(self, instance_id: str, *, reason: str | None = None) -> Any: ...


def new_run_id() -> str:
    return f"{datetime.now(UTC):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"


def reply_marker(request_id: str) -> str:
    return f"reply-{hashlib.sha256(request_id.encode()).hexdigest()[:32]}.json"


def to_pending(raw: dict[str, Any]) -> PendingRequest | None:
    data = raw.get("data")
    if not isinstance(data, dict) or data.get("kind") not in ("user_input", "gate_review"):
        return None  # not one of ours; never unpickle or guess
    return PendingRequest(request_id=raw["request_id"], kind=data["kind"], prompt=str(data.get("prompt", "")),
                          gate=str(data.get("gate", "")), summary=str(data.get("summary", "")),
                          findings=[str(f) for f in data.get("findings", [])])


class RunService:
    def __init__(self, workflows: WorkflowClient, admin: OrchestrationAdmin, store: ArtifactStore):
        self.workflows, self.admin, self.store = workflows, admin, store

    @staticmethod
    def _check(run_id: str) -> None:
        if not RUN_ID.match(run_id):
            raise RunNotFound(run_id)

    async def start(self, requester: str) -> RunStatus:
        if not requester.strip():
            raise InvalidRequest("requester is required")
        run_id = new_run_id()
        await asyncio.to_thread(self.workflows.start_workflow, {"run_id": run_id, "requester": requester.strip()},
                                instance_id=run_id)
        return RunStatus(run_id=run_id, status="running", checked_at=datetime.now(UTC))

    async def get(self, run_id: str) -> RunStatus:
        self._check(run_id)
        runtime = await asyncio.to_thread(self.workflows.get_runtime_status, run_id)
        if runtime is None:
            raise RunNotFound(run_id)
        state_json = await self.store.read(run_id, "state.json")
        state = RunState.model_validate_json(state_json) if state_json else None
        base = {"run_id": run_id, "stage": state.stage.value if state else "intake",
                "artifacts": state.artifacts if state else [], "checked_at": datetime.now(UTC)}
        if runtime == "COMPLETED":
            return RunStatus(status="completed", **base)
        if runtime in FAILED_STATES:
            return RunStatus(status="failed", error=await self._failure(run_id, runtime), **base)
        raw = await asyncio.to_thread(self.workflows.get_pending_hitl_requests, run_id)
        pending = [p for p in map(to_pending, raw) if p is not None]
        # Hide requests already answered: the orchestration status updates only after the worker takes the reply.
        answered = await asyncio.gather(*(self.store.read(run_id, reply_marker(p.request_id)) for p in pending))
        pending = [p for p, done in zip(pending, answered, strict=True) if done is None]
        return RunStatus(status="waiting_for_input" if pending else "running", pending=pending, **base)

    async def respond(self, run_id: str, request_id: str, response: str | dict[str, str]) -> RunStatus:
        status = await self.get(run_id)
        pending = {p.request_id: p for p in status.pending}
        if request_id not in pending:
            raise InvalidRequest(f"run {run_id} is not waiting for request {request_id}")
        kind = pending[request_id].kind
        if kind == "user_input" and not (isinstance(response, str) and response.strip()):
            raise InvalidRequest("this request needs a non-empty 'answer'")
        if kind == "gate_review" and not (isinstance(response, dict) and response.get("decision") in DECISIONS):
            raise InvalidRequest(f"this request needs a 'decision' in {sorted(DECISIONS)}")
        marker = reply_marker(request_id)
        record = json.dumps({"request_id": request_id, "response": response, "at": datetime.now(UTC).isoformat()})
        if not await self.store.create_once(run_id, marker, record):
            raise InvalidRequest(f"request {request_id} was already answered")
        try:
            await asyncio.to_thread(self.workflows.send_hitl_response, run_id, request_id, response)
        except Exception:
            await self.store.delete(run_id, marker)
            raise
        return status.model_copy(update={"status": "running", "pending": [], "checked_at": datetime.now(UTC)})

    async def retry(self, run_id: str) -> RunStatus:
        """Rewind a failed run: failed steps run again, completed steps are not repeated."""
        status = await self.get(run_id)
        if status.status != "failed":
            raise InvalidRequest(f"run {run_id} has not failed")
        await asyncio.to_thread(self.admin.rewind_orchestration, run_id, reason="retry requested via API")
        return status.model_copy(update={"status": "running", "error": "", "checked_at": datetime.now(UTC)})

    async def artifact(self, run_id: str, name: str) -> str:
        status = await self.get(run_id)
        text = await self.store.read(run_id, name) if name in status.artifacts else None
        if text is None:
            raise RunNotFound(f"{run_id}/{name}")
        return text

    async def _failure(self, run_id: str, runtime: str) -> str:
        state = await asyncio.to_thread(self.admin.get_orchestration_state, run_id)
        details = getattr(state, "failure_details", None)
        while details is not None and getattr(details, "inner_failure", None) is not None:
            details = details.inner_failure  # the innermost failure is the application error
        message = getattr(details, "message", "") or runtime.lower()
        return message[:500]
