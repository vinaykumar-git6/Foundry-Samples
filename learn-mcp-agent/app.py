"""Local web page for learn-mcp-agent: ask a question, the Foundry agent answers using the Microsoft Learn
MCP server in API Management, authenticating with its own agent-identity JWT (no user delegation).

You call the agent with your Azure CLI sign-in (Foundry RBAC). The MCP hop never uses your identity:
Agent Service sends the agent identity's token to APIM."""

import argparse
import json
import re
import sys
import time
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / ".learn-agent-state.json"
WEB = ROOT / "web"
MAX_BODY = 4096
MAX_QUESTION = 1000
STATIC = {"/": "index.html", "/app.js": "app.js", "/flow.js": "flow.js", "/styles.css": "styles.css"}
SIMULATION = ROOT / "simulation" / "index.html"
MIME = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}
CSP = "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
# The self-contained simulation uses inline script/style; it makes no network calls.
SIMULATION_CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                  "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")


def load_config(path=STATE_FILE):
    state = json.loads(path.read_text(encoding="utf-8-sig"))
    project = urlsplit(state["foundryProject"])
    if project.scheme != "https" or not (project.hostname or "").endswith(".services.ai.azure.com"):
        raise ValueError("foundryProject must be an HTTPS Foundry project endpoint.")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", state["agentName"]):
        raise ValueError("Invalid agentName.")
    return {k: state[k] for k in (
        "foundryProject", "agentName", "agentIdentityAppId", "mcpServerUrl", "mcpAudience", "mcpAppRole",
    )}


class QuestionError(ValueError):
    """The question is missing, empty or too long (message is safe to show)."""


def parse_question(payload):
    if not isinstance(payload, dict) or set(payload) != {"question"} or not isinstance(payload["question"], str):
        raise QuestionError("Send JSON {\"question\": \"...\"}.")
    question = payload["question"].strip()
    if not 0 < len(question) <= MAX_QUESTION:
        raise QuestionError(f"The question must be 1-{MAX_QUESTION} characters.")
    return question


def _tool_error(item):
    error = item.get("error")
    output = item.get("output")
    if isinstance(output, str):
        try:
            output = json.loads(output)
        except ValueError:
            output = None
    if isinstance(output, dict) and (output.get("isError") or output.get("error")):
        error = error or output.get("error") or "MCP returned isError=true."
    if isinstance(error, dict):
        error = error.get("message") or json.dumps(error)
    return error


def summarize_response(data):
    answer, tools = [], []
    for item in data.get("output") or []:
        kind = item.get("type")
        if kind == "message":
            answer.extend(
                part["text"] for part in item.get("content", [])
                if part.get("type") == "output_text" and isinstance(part.get("text"), str)
            )
        elif kind in ("mcp_call", "mcp_list_tools"):
            tools.append({
                "type": kind,
                "name": item.get("name") or "list tools",
                "arguments": item.get("arguments"),
                "error": _tool_error(item),
            })
    ok_calls = [t for t in tools if t["type"] == "mcp_call" and not t["error"]]
    if any(t["error"] for t in tools) or data.get("error"):
        status = "tool_error"
        message = "An MCP call failed. If it mentions 403, the agent identity lacks the app role (see README)."
    elif data.get("status") != "completed":
        status, message = "incomplete", "Foundry did not complete the request."
    elif not ok_calls:
        status, message = "no_tool_evidence", "The agent answered without a successful MCP call."
    else:
        status, message = "success", f"Answered from Microsoft Learn via {len(ok_calls)} MCP call(s) through APIM."
    return {
        "status": status, "message": message,
        "answer": "\n".join(answer) or "No text answer was returned.",
        "tools": tools, "responseId": data.get("id"),
    }


def make_agent_caller():
    from azure.identity import AzureCliCredential
    from openai import OpenAI

    credential = AzureCliCredential()

    def call_agent(config, question):
        # Your token authorizes the call to the agent (Foundry RBAC). The agent's MCP calls use its own identity.
        token = credential.get_token("https://ai.azure.com/.default").token
        endpoint = f"{config['foundryProject']}/agents/{config['agentName']}/endpoint/protocols/openai"
        with OpenAI(base_url=endpoint, api_key=token, default_query={"api-version": "v1"},
                    timeout=180.0, max_retries=0) as client:
            response = client.responses.create(input=question, store=False)
            return summarize_response(response.model_dump(mode="json"))

    return call_agent


class Handler(BaseHTTPRequestHandler):
    server_version = "LearnMcpAgent"
    sys_version = ""

    def __init__(self, *args, config, web, invoke, **kwargs):
        self.config, self.web, self.invoke = config, Path(web), invoke
        super().__init__(*args, **kwargs)

    def log_message(self, format, *args):
        return

    @property
    def origin(self):
        return f"http://localhost:{self.server.server_port}"

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", getattr(self, "csp", CSP))
        super().end_headers()

    def json_response(self, status, value):
        body = json.dumps(value).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def valid_host(self):
        if self.headers.get("Host") not in (f"localhost:{self.server.server_port}", f"127.0.0.1:{self.server.server_port}"):
            self.json_response(403, {"error": "Use the localhost URL printed by the server."})
            return False
        return True

    def do_GET(self):
        if not self.valid_host():
            return
        path = urlsplit(self.path).path
        if path == "/api/config":
            self.json_response(200, {k: self.config[k] for k in (
                "agentName", "agentIdentityAppId", "mcpServerUrl", "mcpAudience", "mcpAppRole")})
            return
        name = STATIC.get(path)
        if path == "/simulation":
            target, self.csp = SIMULATION, SIMULATION_CSP
        elif name:
            target = self.web / name
        else:
            self.json_response(404, {"error": "Not found."})
            return
        body = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", f"{MIME[target.suffix]}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if not self.valid_host():
            return
        if urlsplit(self.path).path != "/api/ask":
            self.json_response(404, {"error": "Not found."})
            return
        if self.headers.get("Origin") != self.origin:
            self.json_response(403, {"error": "Only same-origin localhost requests are allowed."})
            return
        if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
            self.json_response(415, {"error": "Content-Type must be application/json."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY:
                self.json_response(413, {"error": f"Request body must be 1-{MAX_BODY} bytes."})
                return
            question = parse_question(json.loads(self.rfile.read(length)))
        except QuestionError as error:
            self.json_response(400, {"error": str(error)})
            return
        except (ValueError, UnicodeDecodeError):
            self.json_response(400, {"error": "Invalid JSON."})
            return
        started = time.monotonic()
        try:
            result = self.invoke(self.config, question)
        except Exception as error:  # surface a short, token-free reason to the page
            status = getattr(error, "status_code", None)
            body = getattr(error, "body", None)
            code = body.get("code") if isinstance(body, dict) else None
            if code == "tool_user_error":
                self.json_response(502, {"error": (
                    "The agent's MCP call failed (tool_user_error). Usually APIM rejected the agent's JWT: "
                    f"403 = the agent identity lacks the '{self.config['mcpAppRole']}' app role (run ./setup.ps1 "
                    "after an admin grants it; new roles reach tokens within minutes), 401 = wrong audience. "
                    "Check the APIM GatewayLogs of the MCP API.")})
                return
            text = f"Foundry returned HTTP {status}." if status else f"{type(error).__name__}: {str(error)[:300]}"
            hint = " Run 'az login' and check you have a Foundry role on the project." if status in (401, 403) else ""
            self.json_response(502, {"error": text + hint})
            return
        result["seconds"] = round(time.monotonic() - started, 1)
        self.json_response(200, result)


def create_server(config, port=8770, web=WEB, invoke=None):
    server = ThreadingHTTPServer(("127.0.0.1", port),
                                 partial(Handler, config=config, web=web, invoke=invoke or make_agent_caller()))
    server.daemon_threads = True
    return server


def main():
    parser = argparse.ArgumentParser(description="learn-mcp-agent web page")
    parser.add_argument("--port", type=int, default=8770)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("--port must be between 1024 and 65535.")
    try:
        server = create_server(load_config(), args.port)
    except (OSError, ValueError, KeyError) as error:
        print(f"Cannot start: {error}. Run ./setup.ps1 first.", file=sys.stderr)
        return 1
    print(f"Learn MCP agent: http://localhost:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
