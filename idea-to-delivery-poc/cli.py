"""Terminal client for the idea-to-delivery API (local uvicorn or Azure Container Apps).

    python cli.py new --user ops.analyst@example.com        # start a request and chat
    python cli.py resume <run_id>                           # answer whatever the run is waiting for
    python cli.py show <run_id>                             # print status
    python cli.py artifact <run_id> architecture.md         # print an artifact

Set --url or IDEA2DELIVERY_URL (default http://localhost:8000).
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

CHOICES = {"a": "approve", "r": "rework", "x": "reject"}


class Api:
    def __init__(self, base_url: str):
        self.base = base_url.rstrip("/")

    def call(self, method: str, path: str, body: dict | None = None) -> dict | str:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                text = resp.read().decode("utf-8")
                return json.loads(text) if resp.headers.get_content_type() == "application/json" else text
        except urllib.error.HTTPError as err:
            sys.exit(f"API error {err.code}: {err.read().decode('utf-8', 'replace')}")

    def wait(self, run_id: str) -> dict:
        while True:
            status = self.call("GET", f"/runs/{run_id}")
            if status["status"] != "running":
                print()
                return status
            print(f"\r... working ({status['stage']})", end="", flush=True)
            time.sleep(2)


def interact(api: Api, run_id: str, reviewer: str) -> None:
    while True:
        status = api.wait(run_id)
        if status["status"] == "failed":
            print(f"Run failed at {status['stage']}: {status['error']}")
            if input("Retry the failed step? [y/N]: ").strip().lower() == "y":
                api.call("POST", f"/runs/{run_id}/retry")
                continue
            return
        if status["status"] == "completed":
            print(f"Run {run_id} finished: {status['stage']}. Artifacts: {', '.join(status['artifacts']) or 'none'}")
            print(f"Read one with: python cli.py artifact {run_id} <name>")
            return
        req = status["pending"][0]
        if req["kind"] == "user_input":
            print(f"\nAgent: {req['prompt']}")
            answer = input("You (empty = continue later): ").strip()
            if not answer:
                break
            body = {"request_id": req["request_id"], "answer": answer}
        else:
            print(f"\n===== HUMAN GATE: {req['gate']} =====\n{req['summary']}")
            print("Findings:", *(req["findings"] or ["none"]), sep="\n  - ")
            choice = input("[a]pprove / [r]ework / [x] reject / [l]ater: ").strip().lower()[:1]
            if choice not in CHOICES:
                break
            comment = input("Comment: ").strip() if choice != "a" else ""
            body = {"request_id": req["request_id"], "decision": CHOICES[choice], "comment": comment, "reviewer": reviewer}
        api.call("POST", f"/runs/{run_id}/responses", body)
    print(f"Paused. Continue with: python cli.py resume {run_id}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=os.getenv("IDEA2DELIVERY_URL", "http://localhost:8000"))
    parser.add_argument("--reviewer", default=os.getenv("REVIEWER", "reviewer"), help="Name recorded on gate decisions")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("new").add_argument("--user", required=True, help="Requesting business user")
    for name in ("resume", "show"):
        sub.add_parser(name).add_argument("run_id")
    art = sub.add_parser("artifact")
    art.add_argument("run_id")
    art.add_argument("name")
    cli = parser.parse_args()

    api = Api(cli.url)
    if cli.command == "new":
        run_id = api.call("POST", "/runs", {"requester": cli.user})["run_id"]
        print(f"Run {run_id} started.")
        interact(api, run_id, cli.reviewer)
    elif cli.command == "resume":
        interact(api, cli.run_id, cli.reviewer)
    elif cli.command == "show":
        print(json.dumps(api.call("GET", f"/runs/{cli.run_id}"), indent=2))
    else:
        print(api.call("GET", f"/runs/{cli.run_id}/artifacts/{cli.name}"))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except (EOFError, KeyboardInterrupt):
        sys.exit("\nStopped. The run keeps its state on the server; use 'resume' to continue.")
