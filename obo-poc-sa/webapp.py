"""Loopback-only UI and token-forwarding proxy for the existing Foundry OBO POC."""

import argparse
import json
import re
import sys
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / ".obo-sa-state.json"
DIST = ROOT / "web" / "dist"
MAX_BODY = 4096
OPERATIONS = {
    "list_accounts": "List storage accounts",
    "list_containers": "List blob containers",
    "inspect_account": "Inspect account and containers",
}


def load_config(path=STATE_FILE):
    state = json.loads(path.read_text(encoding="utf-8-sig"))
    for key in ("tenantId", "clientAppId", "blueprintAppId", "subscriptionId"):
        UUID(state[key])
    project = urlsplit(state["foundryProject"])
    if (
        project.scheme != "https"
        or not project.hostname
        or not project.hostname.endswith(".services.ai.azure.com")
        or project.port not in (None, 443)
        or project.username
        or project.password
        or project.query
        or project.fragment
        or not re.fullmatch(r"/api/projects/[A-Za-z0-9._-]+", project.path)
    ):
        raise ValueError("foundryProject must be an HTTPS Foundry project endpoint.")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", state["agentName"]):
        raise ValueError("Invalid agentName.")
    return {
        key: state[key]
        for key in (
            "tenantId", "clientAppId", "blueprintAppId", "subscriptionId",
            "foundryProject", "agentName",
        )
    } | {"storageAccount": state.get("storageAccount", "")}


def build_prompt(payload, subscription):
    if not isinstance(payload, dict) or set(payload) - {"operation", "account"}:
        raise ValueError("Send only operation and account.")
    operation = payload.get("operation")
    if not isinstance(operation, str) or operation not in OPERATIONS:
        raise ValueError("Choose a supported read-only operation.")
    account = payload.get("account", "")
    if not isinstance(account, str):
        raise ValueError("Storage account must be a string.")
    account = account.strip()
    if operation != "list_accounts" and not re.fullmatch(r"[a-z0-9]{3,24}", account):
        raise ValueError("Storage account names must be 3-24 lowercase letters or digits.")
    prefix = (
        f"Read-only request for subscription '{subscription}'. "
        "Use only storage_account_get and storage_blob_container_get. "
        "Do not create, change, delete, or upload anything. "
        "Report actual tool results only; state any access or consent errors explicitly. "
    )
    if operation == "list_accounts":
        return prefix + "Call storage_account_get and list the accounts I can access."
    if operation == "list_containers":
        return prefix + (
            f"Call storage_blob_container_get for account '{account}' and list its containers."
        )
    return prefix + (
        f"Call storage_account_get to find account '{account}', report its resource group "
        "and location, then call storage_blob_container_get for that account to list its containers."
    )


def summarize_response(data):
    output = data.get("output") or []
    answer, tools = [], []
    consent = False
    for item in output:
        if item.get("type") == "message":
            answer.extend(
                part["text"] for part in item.get("content", [])
                if part.get("type") == "output_text" and isinstance(part.get("text"), str)
            )
        elif item.get("type") in ("mcp_call", "mcp_list_tools"):
            error = item.get("error")
            tool_output = item.get("output")
            if isinstance(tool_output, str):
                try:
                    tool_output = json.loads(tool_output)
                except ValueError:
                    tool_output = None
            if isinstance(tool_output, dict) and (tool_output.get("isError") or tool_output.get("error")):
                error = error or tool_output.get("error") or "MCP returned isError=true."
            tools.append({
                "type": item["type"],
                "name": item.get("name", "Discover tools"),
                "arguments": item.get("arguments"),
                "error": error,
            })
        elif item.get("type") in ("oauth_consent_request", "mcp_approval_request"):
            consent = True
    has_call = any(tool["type"] == "mcp_call" and not tool["error"] for tool in tools)
    if consent:
        status, message = "needs_consent", "Delegation needs approval. Complete step 3 (admin consent), then retry."
    elif any(tool["error"] for tool in tools) or data.get("error"):
        status, message = "tool_error", "A Foundry or MCP tool reported an error. The operation is not verified."
    elif data.get("status") != "completed":
        status, message = "incomplete", "Foundry did not complete the request. The operation is not verified."
    elif not has_call:
        status, message = "no_tool_evidence", "No successful MCP call was returned. This answer is not verified storage data."
    else:
        status, message = "success", "Foundry returned MCP tool-call evidence. Azure enforces the signed-in user's access."
    return {
        "status": status, "message": message,
        "answer": "\n".join(answer) or "No text answer was returned.",
        "tools": tools, "responseId": data.get("id"),
    }


def call_agent(config, token, prompt):
    endpoint = (
        f"{config['foundryProject']}/agents/{config['agentName']}"
        "/endpoint/protocols/openai"
    )
    # Foundry validates this caller-supplied token. Never substitute CLI/managed-identity credentials.
    with OpenAI(
        base_url=endpoint, api_key=token, default_query={"api-version": "v1"},
        timeout=120.0, max_retries=0,
    ) as client:
        response = client.responses.create(input=prompt, store=False)
        return summarize_response(response.model_dump(mode="json"))


class Handler(BaseHTTPRequestHandler):
    server_version = "StorageOBO"
    sys_version = ""

    def __init__(self, *args, config, dist, invoke, **kwargs):
        self.config, self.dist, self.invoke = config, Path(dist), invoke
        super().__init__(*args, **kwargs)

    def log_message(self, format, *args):
        # OAuth callback URLs and request headers must never reach access logs.
        return

    @property
    def origin(self):
        return f"http://localhost:{self.server.server_port}"

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "connect-src 'self' https://login.microsoftonline.com; "
            "frame-src 'self' https://login.microsoftonline.com; "
            "img-src 'self' data:; object-src 'none'; base-uri 'none'; "
            "form-action 'self'; frame-ancestors 'none'",
        )
        super().end_headers()

    def json_response(self, status, value):
        body = json.dumps(value).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def valid_host(self):
        if self.headers.get("Host") not in (
            f"localhost:{self.server.server_port}", f"127.0.0.1:{self.server.server_port}",
        ):
            self.json_response(403, {"error": "Use the localhost URL printed by the server."})
            return False
        return True

    def do_GET(self):
        if not self.valid_host():
            return
        path = urlsplit(self.path).path
        if path == "/api/config":
            self.json_response(200, {
                key: self.config[key] for key in (
                    "tenantId", "clientAppId", "blueprintAppId", "subscriptionId",
                    "agentName", "storageAccount",
                )
            } | {
                "scope": f"api://{self.config['blueprintAppId']}/access_agent",
                "redirectUri": f"{self.origin}/redirect.html",
                "operations": OPERATIONS,
            })
            return
        if path == "/api/health":
            self.json_response(200, {"status": "ok", "mode": "read-only", "cloudVerified": False})
            return
        relative = "index.html" if path == "/" else path.lstrip("/")
        target = (self.dist / relative).resolve()
        if (
            not target.is_relative_to(self.dist.resolve())
            or not target.is_file()
            or (relative not in ("index.html", "redirect.html") and not relative.startswith("assets/"))
        ):
            self.json_response(404, {"error": "Not found. Run npm run build if the UI is missing."})
            return
        mime = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}.get(target.suffix)
        if mime is None:
            self.json_response(404, {"error": "Not found."})
            return
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", f"{mime}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if not self.valid_host():
            return
        if urlsplit(self.path).path != "/api/operations":
            self.json_response(404, {"error": "Not found."})
            return
        if self.headers.get("Origin") != self.origin:
            self.json_response(403, {"error": "Only same-origin localhost requests are allowed."})
            return
        authorization = self.headers.get("Authorization", "")
        if not re.fullmatch(r"Bearer [A-Za-z0-9_.~-]{1,32768}", authorization):
            self.json_response(401, {"error": "Sign in and provide an access token for this agent."})
            return
        if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
            self.json_response(415, {"error": "Content-Type must be application/json."})
            return
        if self.headers.get("Transfer-Encoding"):
            self.json_response(400, {"error": "Transfer-Encoding is not supported."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY:
                self.json_response(413, {"error": f"Request body must be 1-{MAX_BODY} bytes."})
                return
            payload = json.loads(self.rfile.read(length))
            prompt = build_prompt(payload, self.config["subscriptionId"])
        except (ValueError, UnicodeDecodeError):
            self.json_response(400, {"error": "Invalid operation or account. Use a valid read-only operation and account name."})
            return
        try:
            result = self.invoke(self.config, authorization.removeprefix("Bearer "), prompt)
        except APIStatusError as error:
            status = error.status_code if error.status_code in (401, 403, 429) else 502
            self.json_response(status, {
                "error": f"Foundry returned HTTP {error.status_code}. Check sign-in, admin consent and the OBO connection.",
            })
            return
        except APITimeoutError:
            self.json_response(504, {"error": "Foundry timed out. Retry the read-only operation."})
            return
        except APIConnectionError:
            self.json_response(502, {"error": "Cannot reach Foundry. Check network access and the configured endpoint."})
            return
        self.json_response(200, result)


def create_server(config, port=8765, dist=DIST, invoke=call_agent):
    server = ThreadingHTTPServer(
        ("127.0.0.1", port), partial(Handler, config=config, dist=dist, invoke=invoke),
    )
    server.daemon_threads = True
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be between 1024 and 65535.")
    try:
        config = load_config()
        if not (DIST / "index.html").exists() or not (DIST / "redirect.html").exists():
            raise ValueError("Build the UI first: npm install; npm run build")
        server = create_server(config, args.port)
    except (OSError, ValueError, KeyError) as error:
        print(f"Cannot start: {error}", file=sys.stderr)
        return 1
    print(f"Storage OBO UI: http://localhost:{args.port}")
    print("Read-only. Tokens stay in memory; no Azure CLI identity fallback.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
