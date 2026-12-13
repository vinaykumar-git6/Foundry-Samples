"""Durable worker process: runs the idea-to-delivery workflow on Durable Task Scheduler.

    python worker.py

Runs as its own Container App (no ingress). Any number of replicas can run; the scheduler hands each
workflow step to one of them and replays the run from its history after a crash or redeploy.
"""

import logging
import os
import signal
import sys
import threading
import warnings

from dotenv import load_dotenv

from idea2delivery.hosting import build_deps, create_worker
from idea2delivery.settings import ROOT, Settings

warnings.filterwarnings("ignore", message="ping is removed")  # harmless MCP SDK deprecation warning


def main() -> None:
    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for noisy in ("azure", "httpx"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    settings = Settings.from_env()
    worker = create_worker(settings, build_deps(settings))
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    worker.start()
    logging.info("Worker connected to %s (task hub %s). Waiting for work.", settings.dts_endpoint, settings.taskhub)
    stop.wait()
    logging.info("Stopping worker")
    worker.stop()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
