"""Integration: the real durable worker + workflow client against the Durable Task Scheduler emulator.

Start the emulator first (skipped otherwise):
    docker run -d -p 8080:8080 -e DTS_TASK_HUB_NAMES=idea2delivery,i2dtest mcr.microsoft.com/dts/dts-emulator@sha256:82ceb7df2fdfc2e22b0013c7b87b7a8e443bcd220d4fb37c32ced8ee23438719
"""

import asyncio
import socket
import time

import pytest
from conftest import OPS_USER, FakeAgents

from idea2delivery.hosting import build_deps, create_worker, create_workflow_client
from idea2delivery.service import RunService
from idea2delivery.settings import Settings


def emulator_running() -> bool:
    try:
        with socket.create_connection(("localhost", 8080), timeout=0.5):
            return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not emulator_running(), reason="Durable Task Scheduler emulator not running on :8080")


class Harness:
    def __init__(self, tmp_path, agents: FakeAgents):
        self.settings = Settings(taskhub="i2dtest", artifacts_dir=tmp_path)
        self.agents = agents
        workflows, self.raw = create_workflow_client(self.settings)
        self.service = RunService(workflows, self.raw, self.settings.artifact_store())
        self.worker = None

    def start_worker(self):
        self.worker = create_worker(self.settings, build_deps(self.settings, agents=self.agents))
        self.worker.start()

    def stop_worker(self):
        self.worker.stop()
        self.worker = None

    def close(self):
        if self.worker:
            self.stop_worker()
        self.raw.close()

    def wait(self, run_id, timeout=60):
        deadline = time.time() + timeout
        while time.time() < deadline:
            status = asyncio.run(self.service.get(run_id))
            if status.status != "running":
                return status
            time.sleep(0.3)
        raise TimeoutError(f"run {run_id} did not settle")

    def answer(self, run_id, response):
        status = self.wait(run_id)
        assert status.status == "waiting_for_input", status
        asyncio.run(self.service.respond(run_id, status.pending[0].request_id, response))
        return self.wait(run_id)


APPROVE = {"decision": "approve", "reviewer": "tester", "comment": ""}


@pytest.fixture
def harness(tmp_path):
    h = Harness(tmp_path, FakeAgents())
    yield h
    h.close()


def test_full_run_survives_a_worker_restart(harness):
    harness.start_worker()
    run_id = asyncio.run(harness.service.start(OPS_USER)).run_id
    assert harness.wait(run_id).pending[0].prompt.startswith("Hi!")
    harness.answer(run_id, "I want NPS by route")
    status = harness.answer(run_id, "yes")
    assert status.stage == "po_review" and status.pending[0].gate == "product_owner"

    harness.stop_worker()  # simulate a crash / redeploy while waiting at the gate
    asyncio.run(harness.service.respond(run_id, status.pending[0].request_id, APPROVE))
    time.sleep(2)
    assert asyncio.run(harness.service.get(run_id)).status == "running"  # nothing runs without a worker
    harness.start_worker()  # a new worker picks the run up from durable history

    status = harness.wait(run_id)
    assert status.stage == "architect_review" and status.pending[0].gate == "architect"
    status = harness.answer(run_id, APPROVE)
    assert status.status == "completed" and status.stage == "done"
    assert "handoff-data_engineering.md" in status.artifacts
    assert harness.agents.calls == ["intake", "intake", "data", "architecture", "backlog"]
    assert "DATA-2" in asyncio.run(harness.service.artifact(run_id, "handoff-data_engineering.md"))


def test_failed_step_is_rewound_without_repeating_completed_steps(tmp_path):
    harness = Harness(tmp_path, FakeAgents(fail_architecture_times=1))
    try:
        harness.start_worker()
        run_id = asyncio.run(harness.service.start(OPS_USER)).run_id
        harness.answer(run_id, "idea")
        harness.answer(run_id, "yes")
        status = harness.answer(run_id, APPROVE)
        assert status.status == "failed" and "model timed out" in status.error

        asyncio.run(harness.service.retry(run_id))
        status = harness.wait(run_id)
        assert status.status == "waiting_for_input" and status.stage == "architect_review"
        assert harness.agents.calls.count("data") == 1
    finally:
        harness.close()
