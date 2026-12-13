"""Environment settings and identity shared by the API (`app.py`) and the worker (`worker.py`).

Locally: `az login` identity, the Durable Task Scheduler emulator and a local artifacts folder.
On Azure Container Apps: a user-assigned managed identity (AZURE_CLIENT_ID), the Durable Task Scheduler
endpoint and Blob Storage. No keys or connection strings anywhere.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .storage import ArtifactStore, BlobArtifactStore, LocalArtifactStore

ROOT = Path(__file__).resolve().parent.parent
EMULATOR = "http://localhost:8080"


@dataclass(frozen=True)
class Settings:
    dts_endpoint: str = EMULATOR
    taskhub: str = "idea2delivery"
    client_id: str = ""
    artifacts_dir: Path = ROOT / "runs"
    storage_account_url: str = ""
    storage_container: str = "runs"
    foundry_endpoint: str = ""
    model: str = ""
    use_ms_learn: bool = True
    jira_project_key: str = "DATA"
    auto_gates: frozenset[str] = field(default_factory=frozenset)

    @classmethod
    def from_env(cls) -> "Settings":
        taskhub = os.getenv("DTS_TASKHUB", "idea2delivery").strip()
        if not taskhub or taskhub.casefold() == "default":
            raise ValueError("DTS_TASKHUB must be a dedicated task hub name, not 'default'.")
        return cls(
            dts_endpoint=os.getenv("DTS_ENDPOINT", EMULATOR).rstrip("/"),
            taskhub=taskhub,
            client_id=os.getenv("AZURE_CLIENT_ID", ""),
            artifacts_dir=Path(os.getenv("ARTIFACTS_DIR") or ROOT / "runs"),
            storage_account_url=os.getenv("RUNS_STORAGE_ACCOUNT_URL", ""),
            storage_container=os.getenv("RUNS_STORAGE_CONTAINER", "runs"),
            foundry_endpoint=os.getenv("FOUNDRY_PROJECT_ENDPOINT", ""),
            model=os.getenv("FOUNDRY_MODEL_DEPLOYMENT_NAME", ""),
            use_ms_learn=os.getenv("USE_MS_LEARN", "true").lower() == "true",
            jira_project_key=os.getenv("JIRA_PROJECT_KEY", "DATA"),
            auto_gates=frozenset(g.strip() for g in os.getenv("AUTO_APPROVE_GATES", "").split(",") if g.strip()),
        )

    @property
    def is_emulator(self) -> bool:
        return self.dts_endpoint.startswith("http://")

    def sync_credential(self) -> Any:
        from azure.identity import AzureCliCredential, ManagedIdentityCredential
        return ManagedIdentityCredential(client_id=self.client_id) if self.client_id else AzureCliCredential()

    def async_credential(self) -> Any:
        """A new async credential. Close it after use (it is bound to the current event loop)."""
        from azure.identity.aio import AzureCliCredential, ManagedIdentityCredential
        return ManagedIdentityCredential(client_id=self.client_id) if self.client_id else AzureCliCredential()

    def dts_options(self) -> dict[str, Any]:
        """Connection options for DurableTaskSchedulerClient / DurableTaskSchedulerWorker."""
        return {
            "host_address": self.dts_endpoint,
            "secure_channel": not self.is_emulator,
            "taskhub": self.taskhub,
            "token_credential": None if self.is_emulator else self.sync_credential(),
        }

    def artifact_store(self) -> ArtifactStore:
        if self.storage_account_url:
            return BlobArtifactStore(self.storage_account_url, self.storage_container, self.async_credential)
        return LocalArtifactStore(self.artifacts_dir)
