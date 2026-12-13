"""HTTP API for the idea-to-delivery workflow (Azure Container Apps, or uvicorn locally).

The API only talks to Durable Task Scheduler (workflow client) and the artifact store. The workflow itself
runs in the separate worker process (`worker.py`), so the API is stateless and can scale out.

    POST /runs                           start a request          -> 202 + Location + Retry-After
    GET  /runs/{run_id}                  status + pending human requests (poll this)
    POST /runs/{run_id}/responses        answer a pending request (intake reply or gate decision)
    POST /runs/{run_id}/retry            rewind a failed run (completed steps are not repeated)
    GET  /runs/{run_id}/artifacts/{name} architecture.md, jira-issues.json, handoff-*.md
"""

import logging
import os
import warnings
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from idea2delivery.service import InvalidRequest, RunNotFound, RunService, RunStatus
from idea2delivery.settings import ROOT, Settings

# Set by Container Apps built-in authentication (Easy Auth) when it is enabled.
PRINCIPAL_HEADER = "x-ms-client-principal-name"
POLL_SECONDS = "3"
warnings.filterwarnings("ignore", message="ping is removed")  # harmless MCP SDK deprecation warning


class StartBody(BaseModel):
    requester: str = ""


class ResponseBody(BaseModel):
    request_id: str
    answer: str = ""
    decision: str = ""
    comment: str = ""
    reviewer: str = ""


@asynccontextmanager
async def durable_service() -> AsyncIterator[RunService]:
    from idea2delivery.hosting import create_workflow_client

    settings = Settings.from_env()
    workflows, raw = create_workflow_client(settings)
    try:
        yield RunService(workflows, raw, settings.artifact_store())
    finally:
        raw.close()


def create_app(service_factory: Callable[[], AbstractAsyncContextManager[RunService]] = durable_service) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with service_factory() as service:
            app.state.service = service
            yield

    app = FastAPI(title="Idea-to-Delivery", version="0.3.0", lifespan=lifespan)

    def service(request: Request) -> RunService:
        return request.app.state.service

    def caller(request: Request, fallback: str) -> str:
        return request.headers.get(PRINCIPAL_HEADER) or fallback

    def accepted(response: Response, request: Request, status: RunStatus) -> RunStatus:
        response.headers["Location"] = str(request.url_for("get_run", run_id=status.run_id))
        response.headers["Retry-After"] = POLL_SECONDS
        return status

    async def call(coro):
        try:
            return await coro
        except RunNotFound as ex:
            raise HTTPException(404, f"not found: {ex}") from ex
        except InvalidRequest as ex:
            raise HTTPException(409, str(ex)) from ex

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/runs", status_code=202)
    async def start_run(body: StartBody, request: Request, response: Response) -> RunStatus:
        requester = caller(request, body.requester)
        if not requester:
            raise HTTPException(422, "requester is required")
        return accepted(response, request, await call(service(request).start(requester)))

    @app.get("/runs/{run_id}", name="get_run")
    async def get_run(run_id: str, request: Request, response: Response) -> RunStatus:
        status = await call(service(request).get(run_id))
        if status.status == "running":
            response.headers["Retry-After"] = POLL_SECONDS
        return status

    @app.post("/runs/{run_id}/responses", status_code=202)
    async def respond(run_id: str, body: ResponseBody, request: Request, response: Response) -> RunStatus:
        answer: str | dict[str, str] = body.answer
        if body.decision:
            answer = {"decision": body.decision, "reviewer": caller(request, body.reviewer or "anonymous"),
                      "comment": body.comment}
        return accepted(response, request, await call(service(request).respond(run_id, body.request_id, answer)))

    @app.post("/runs/{run_id}/retry", status_code=202)
    async def retry(run_id: str, request: Request, response: Response) -> RunStatus:
        return accepted(response, request, await call(service(request).retry(run_id)))

    @app.get("/runs/{run_id}/artifacts/{name}", response_class=PlainTextResponse)
    async def artifact(run_id: str, name: str, request: Request) -> str:
        return await call(service(request).artifact(run_id, name))

    return app


load_dotenv(ROOT / ".env")
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
for noisy in ("azure", "httpx"):
    logging.getLogger(noisy).setLevel(logging.WARNING)
app = create_app()
