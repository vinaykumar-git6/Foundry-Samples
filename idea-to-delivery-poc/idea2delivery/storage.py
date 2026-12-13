"""Run artifacts (state.json, architecture.md, jira-issues.json, handoff-*.md, reply markers).

Workflow activities can run on any worker replica, so artifacts go to shared storage: Blob Storage on Azure,
a local folder in development. Every write is an idempotent overwrite, because durable activities can run
more than once. Async clients are created per call: activities each run in their own event loop, and
loop-bound clients reused across loops hang.
"""

import asyncio
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

RUN_ID = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")
ARTIFACT_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,80}$")


def check_names(run_id: str, name: str) -> None:
    if not RUN_ID.match(run_id) or not ARTIFACT_NAME.match(name):
        raise ValueError(f"invalid artifact reference {run_id!r}/{name!r}")


class ArtifactStore(Protocol):
    async def write(self, run_id: str, name: str, text: str) -> None: ...
    async def read(self, run_id: str, name: str) -> str | None: ...
    async def delete(self, run_id: str, name: str) -> None: ...
    async def create_once(self, run_id: str, name: str, text: str) -> bool:
        """Create the artifact only if it does not exist. Returns False if it already existed."""
        ...


class LocalArtifactStore:
    def __init__(self, root: Path):
        self.root = root

    def _path(self, run_id: str, name: str) -> Path:
        check_names(run_id, name)
        return self.root / run_id / name

    async def write(self, run_id: str, name: str, text: str) -> None:
        path = self._path(run_id, name)

        def _write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        await asyncio.to_thread(_write)

    async def read(self, run_id: str, name: str) -> str | None:
        path = self._path(run_id, name)
        return await asyncio.to_thread(lambda: path.read_text(encoding="utf-8") if path.exists() else None)

    async def delete(self, run_id: str, name: str) -> None:
        path = self._path(run_id, name)
        await asyncio.to_thread(lambda: path.unlink(missing_ok=True))

    async def create_once(self, run_id: str, name: str, text: str) -> bool:
        path = self._path(run_id, name)

        def _create() -> bool:
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with path.open("x", encoding="utf-8") as f:
                    f.write(text)
                return True
            except FileExistsError:
                return False
        return await asyncio.to_thread(_create)


class BlobArtifactStore:
    """Blob container `<container>/<run_id>/<name>`. Auth is Entra ID only (storage keys are disabled)."""

    def __init__(self, account_url: str, container: str, credential_factory: Callable[[], Any]):
        self.account_url, self.container, self.credential_factory = account_url, container, credential_factory

    async def _call(self, run_id: str, name: str, op: Callable[[Any], Any]) -> Any:
        from azure.storage.blob.aio import BlobClient
        check_names(run_id, name)
        credential = self.credential_factory()
        try:
            async with BlobClient(self.account_url, self.container, f"{run_id}/{name}", credential=credential) as blob:
                return await op(blob)
        finally:
            await credential.close()

    async def write(self, run_id: str, name: str, text: str) -> None:
        await self._call(run_id, name, lambda b: b.upload_blob(text.encode("utf-8"), overwrite=True))

    async def read(self, run_id: str, name: str) -> str | None:
        from azure.core.exceptions import ResourceNotFoundError

        async def _read(blob: Any) -> str | None:
            try:
                return (await (await blob.download_blob()).readall()).decode("utf-8")
            except ResourceNotFoundError:
                return None
        return await self._call(run_id, name, _read)

    async def delete(self, run_id: str, name: str) -> None:
        from azure.core.exceptions import ResourceNotFoundError

        async def _delete(blob: Any) -> None:
            try:
                await blob.delete_blob()
            except ResourceNotFoundError:
                pass
        await self._call(run_id, name, _delete)

    async def create_once(self, run_id: str, name: str, text: str) -> bool:
        from azure.core.exceptions import ResourceExistsError

        async def _create(blob: Any) -> bool:
            try:
                await blob.upload_blob(text.encode("utf-8"), overwrite=False)
                return True
            except ResourceExistsError:
                return False
        return await self._call(run_id, name, _create)
