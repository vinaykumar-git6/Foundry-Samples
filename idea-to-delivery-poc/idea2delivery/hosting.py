"""Wiring for the two processes: the durable worker (runs the workflow) and the API (workflow client)."""

from typing import Any

from .settings import ROOT, Settings
from .systems import MockJira, MockUnityCatalog, PatternLibrary
from .workflow import WORKFLOW_NAME, AgentsPort, Deps, build_workflow

# Schema-2 runtime on a task hub used only by this app (see agent-framework-durabletask README).
DEPLOYMENT_MODE = "isolated_v2"


def build_deps(settings: Settings, agents: AgentsPort | None = None) -> Deps:
    catalog = MockUnityCatalog(ROOT / "data" / "unity_catalog.json")
    patterns = PatternLibrary(ROOT / "data" / "patterns")
    if agents is None:
        from .agents import FoundryAgents, foundry_client_factory
        if not (settings.foundry_endpoint and settings.model):
            raise ValueError("FOUNDRY_PROJECT_ENDPOINT and FOUNDRY_MODEL_DEPLOYMENT_NAME must be set for the worker.")
        agents = FoundryAgents(foundry_client_factory(settings), catalog, patterns, use_ms_learn=settings.use_ms_learn)
    return Deps(agents=agents, catalog=catalog, patterns=patterns, jira=MockJira(settings.jira_project_key),
                store=settings.artifact_store(), auto_gates=set(settings.auto_gates))


def create_worker(settings: Settings, deps: Deps) -> Any:
    """A DurableTaskSchedulerWorker with the workflow registered (orchestrator + one activity per executor)."""
    from agent_framework_durabletask import DurableAIAgentWorker
    from durabletask.azuremanaged.worker import DurableTaskSchedulerWorker

    worker = DurableTaskSchedulerWorker(**settings.dts_options())
    DurableAIAgentWorker(worker, deployment_mode=DEPLOYMENT_MODE).configure_workflow(build_workflow(deps))
    return worker


def create_workflow_client(settings: Settings) -> tuple[Any, Any]:
    """(DurableWorkflowClient, underlying DurableTaskSchedulerClient)."""
    from agent_framework_durabletask import DurableWorkflowClient
    from durabletask.azuremanaged.client import DurableTaskSchedulerClient

    raw = DurableTaskSchedulerClient(**settings.dts_options())
    return DurableWorkflowClient(raw, workflow_name=WORKFLOW_NAME), raw
