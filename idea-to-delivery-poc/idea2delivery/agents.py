"""LLM agents (Microsoft Agent Framework + Microsoft Foundry). Each agent does one job and returns a typed result."""

import json
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from typing import Annotated, Any

from agent_framework import Agent, MCPStreamableHTTPTool
from pydantic import BaseModel, Field

from .models import ArchitectureProposal, Backlog, DataPlan, IntakeTurn, RequirementDoc
from .policy import missing_fields
from .systems import MockUnityCatalog, PatternLibrary

MS_LEARN_MCP_URL = "https://learn.microsoft.com/api/mcp"

INTAKE_INSTRUCTIONS = """\
You are the intake assistant for the data and analytics team. A business user has an idea for a report,
data product or application. Your job is to fill in the requirement document through a friendly conversation.
- Ask ONE or two short questions at a time, focused on the missing fields you are given.
- Clarify what the user actually needs (the decision they want to make), not just what they first ask for.
- Infer fields that are obvious from what the user said (title, request_type, data_domains) and fill them in;
  the user can correct them in the summary. Only ask about information you cannot reasonably infer.
- Never invent facts the user did not give (e.g. deadlines, value, consumers). Keep business wording.
- request_type: report (dashboards/reports), data_product (new dataset/API for others), application (needs a UI or app).
- When no fields are missing, summarise the document in plain language and ask the user to confirm.
  Set user_confirmed=true only after the user explicitly confirms that summary."""

DATA_INSTRUCTIONS = """\
You are a data discovery agent. Find the Unity Catalog tables and metric views that can answer the
business request, using the search_catalog tool (search several keywords). Prefer certified metric views,
then gold tables. Only list assets returned by the tool. List anything needed but not found under gaps."""

ARCHITECT_INSTRUCTIONS = """\
You are a solution architect for the enterprise data platform (Databricks lakehouse governed by Unity Catalog,
Power BI, Azure). Design the solution for the request using the selected data assets.
1. Read the organisation's approved patterns with list_patterns / get_pattern and prefer them.
2. Check current Microsoft / Azure Databricks guidance with microsoft_docs_search when available (at most 3 searches).
3. If an approved pattern is outdated or clearly worse for this case, say so: set follows_approved_pattern=false,
   propose the better approach and explain why in deviation_rationale. A human architect makes the final call.
Return a concise proposal with a Mermaid 'flowchart LR' data-flow diagram (no code fences; wrap every node label
in double quotes, e.g. NPS["metrics.customer.nps (metric view)"]) and cite references."""

BACKLOG_INSTRUCTIONS = """\
You are an agile delivery lead. Turn the approved requirement and architecture into one epic and 3-8 small,
independently testable user stories with clear acceptance criteria. Set each story's track:
data_engineering (pipelines/tables), bi_dashboard (Power BI), software_engineering (apps/UI/APIs)."""


def _as_json(model: BaseModel) -> str:
    return model.model_dump_json(indent=2)


async def _run_structured[T: BaseModel](agent: Agent, prompt: str, schema: type[T], **kwargs: Any) -> T:
    result = await agent.run(prompt, options={"response_format": schema}, **kwargs)
    if not isinstance(result.value, schema):
        raise RuntimeError(f"{agent.name} did not return a valid {schema.__name__}: {result.text[:300]}")
    return result.value


class FoundryAgents:
    """Implements workflow.AgentsPort with Foundry-hosted models.

    Each call opens its own chat client and credential and closes them afterwards. On the durable worker every
    workflow activity runs in a fresh event loop, and async clients reused across loops hang.
    """

    def __init__(self, client_factory: Callable[[], AbstractAsyncContextManager[Any]], catalog: MockUnityCatalog,
                 patterns: PatternLibrary, use_ms_learn: bool = True):
        self._client_factory = client_factory
        self._catalog = catalog
        self._patterns = patterns
        self._use_ms_learn = use_ms_learn

    async def intake(self, transcript: list[dict[str, str]], doc: RequirementDoc, feedback: str) -> IntakeTurn:
        # Stateless: the conversation comes from workflow state, so it survives checkpoints and restarts.
        conversation = "\n".join(f"{t['role']}: {t['text']}" for t in transcript)
        prompt = (f"Conversation so far:\n{conversation}\n\n"
                  f"Current requirement document:\n{_as_json(doc)}\n"
                  f"Missing fields: {missing_fields(doc) or 'none'}\n"
                  + (f"Product owner feedback to address: {feedback}\n" if feedback else "")
                  + "\nUpdate the document from the user's latest message and write your next reply.")
        async with self._client_factory() as client:
            agent = Agent(client=client, name="intake-agent", instructions=INTAKE_INSTRUCTIONS)
            return await _run_structured(agent, prompt, IntakeTurn)

    async def discover_data(self, requirement: RequirementDoc, requester: str) -> DataPlan:
        catalog = self._catalog

        def search_catalog(query: Annotated[str, Field(description="Keywords, e.g. 'nps survey route'")]) -> str:
            """Search Unity Catalog tables and metric views the requesting user is allowed to read."""
            return json.dumps(catalog.search(requester, query))

        async with self._client_factory() as client:
            agent = Agent(client=client, name="data-discovery-agent", instructions=DATA_INSTRUCTIONS, tools=[search_catalog])
            return await _run_structured(agent, f"Business request:\n{_as_json(requirement)}", DataPlan)

    async def design_architecture(self, requirement: RequirementDoc, data_plan: DataPlan, feedback: str) -> ArchitectureProposal:
        patterns = self._patterns

        def list_patterns() -> str:
            """List the organisation's architecture patterns (id, title, status, last reviewed)."""
            return json.dumps(patterns.summaries())

        def get_pattern(pattern_id: Annotated[str, Field(description="Pattern id, e.g. PAT-002")]) -> str:
            """Read one architecture pattern page."""
            return patterns.get(pattern_id)

        prompt = (f"Business request:\n{_as_json(requirement)}\n\nSelected data assets:\n{_as_json(data_plan)}"
                  + (f"\n\nArchitect feedback on the previous proposal - address it:\n{feedback}" if feedback else ""))
        tools: list[Any] = [list_patterns, get_pattern]
        async with self._client_factory() as client, AsyncExitStack() as stack:
            if self._use_ms_learn:
                tools.append(await stack.enter_async_context(MCPStreamableHTTPTool(
                    name="microsoft_learn", url=MS_LEARN_MCP_URL, load_prompts=False,
                    allowed_tools=["microsoft_docs_search"])))
            agent = Agent(client=client, name="architecture-agent", instructions=ARCHITECT_INSTRUCTIONS, tools=tools)
            return await _run_structured(agent, prompt, ArchitectureProposal)

    async def plan_backlog(self, requirement: RequirementDoc, data_plan: DataPlan, architecture: ArchitectureProposal) -> Backlog:
        prompt = (f"Requirement:\n{_as_json(requirement)}\n\nData assets:\n{_as_json(data_plan)}\n\n"
                  f"Approved architecture:\n{_as_json(architecture)}")
        async with self._client_factory() as client:
            agent = Agent(client=client, name="backlog-agent", instructions=BACKLOG_INSTRUCTIONS)
            return await _run_structured(agent, prompt, Backlog)


def foundry_client_factory(settings: Any) -> Callable[[], AbstractAsyncContextManager[Any]]:
    """Per-call FoundryChatClient with a fresh credential, both closed on exit."""
    from agent_framework.foundry import FoundryChatClient

    @asynccontextmanager
    async def factory() -> AsyncIterator[Any]:
        credential = settings.async_credential()
        client = FoundryChatClient(project_endpoint=settings.foundry_endpoint, model=settings.model, credential=credential)
        try:
            yield client
        finally:
            await client.close()
            await credential.close()
    return factory
