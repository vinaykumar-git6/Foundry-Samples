"""AFG Customer Assistant: local web portal + Microsoft Agent Framework agent.

  Browser (localhost) -> this app -> Foundry gpt-5.4 (model)
                                  -> APIM MCP server (tools)
                                       -> Customer API on Azure Container Apps (APIM's managed-identity JWT)

The portal's users have no Microsoft identity, so nobody signs in. The application authenticates AS ITSELF with
the OAuth 2.0 client credentials flow and a certificate (private_key_jwt, no client secret):
  * token for the MCP server: aud = api://<MCP app>, roles = [Mcp.Customers.Read], azp = this client app
  * token for Foundry: the same client app, which holds 'Cognitive Services OpenAI User' on the Foundry account
The certificate comes from Key Vault (loaded into memory at start-up) or, on a host outside Azure, from the PEM/PFX
file named by AFG_CLIENT_CERT_PATH (the hosting platform's secret store).
"""

import argparse
import asyncio
import base64
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT.parent / ".afg-state.json"
WEB = ROOT / "web"
MAX_QUESTION = 1000
GUID = re.compile(r"^[0-9a-fA-F-]{36}$")
CSP = "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
SIMULATION = ROOT.parent / "simulation" / "index.html"
# The self-contained simulation uses inline script/style and makes no network calls.
SIMULATION_CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                  "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")

INSTRUCTIONS = (
    "You are the AFG customer service assistant. Answer questions about customers ONLY with data returned by the "
    "customer tools. When the user gives a name, call the search tool first and then get the details by customer ID. "
    "If nothing is found, say so. Never invent customer data. Keep answers short: plain text bullet lines starting "
    "with '- ', no Markdown formatting such as ** or headings."
)


def load_config(path=STATE_FILE):
    state = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    config = {k: state[k] for k in (
        "tenantId", "clientAppId", "mcpResource", "mcpServerUrl", "foundryEndpoint", "modelDeployment",
        "keyVaultUrl", "clientCertName")}
    for key in ("tenantId", "clientAppId"):
        if not GUID.match(config[key]):
            raise ValueError(f"{key} must be a GUID.")
    for key in ("mcpServerUrl", "foundryEndpoint", "keyVaultUrl"):
        if urlsplit(config[key]).scheme != "https":
            raise ValueError(f"{key} must be an HTTPS URL.")
    return config


def jwt_claims(token):
    """Decode the payload for display only. Signature validation is the job of APIM and the API, not the client."""
    payload = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


def token_summary(token):
    c = jwt_claims(token)
    return {
        "aud": c.get("aud"), "roles": c.get("roles"), "clientApp": c.get("azp") or c.get("appid"),
        "tokenType": c.get("idtyp") or ("user" if c.get("scp") else "app"), "issuer": c.get("iss"),
        "tokenVersion": c.get("ver"),
        "expires": datetime.fromtimestamp(c["exp"], timezone.utc).isoformat() if "exp" in c else None,
    }


def parse_question(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("question"), str):
        raise ValueError('Send JSON {"question": "..."}.')
    question = payload["question"].strip()
    if not 0 < len(question) <= MAX_QUESTION:
        raise ValueError(f"The question must be 1-{MAX_QUESTION} characters.")
    return question


def summarize(response):
    """Answer text plus the MCP tool calls the agent made (name, arguments, result or error)."""
    calls, results = [], {}
    for message in response.messages:
        for content in message.contents:
            if content.type == "function_call":
                calls.append({"id": content.call_id, "name": content.name, "arguments": content.arguments})
            elif content.type == "function_result":
                error = getattr(content, "exception", None)
                result = content.result if not error else None
                if not isinstance(result, str):
                    result = json.dumps(result, default=str) if result is not None else None
                results[content.call_id] = {"result": (result or "")[:1500], "error": str(error) if error else None}
    tools = [{**call, **results.get(call["id"], {"result": None, "error": "No result."})} for call in calls]
    ok = [t for t in tools if not t["error"]]
    if any(t["error"] for t in tools):
        status = "tool_error"
    elif ok:
        status = "success"
    else:
        status = "no_tool_call"
    return {"status": status, "answer": response.text or "No text answer was returned.", "tools": tools}


def load_certificate(config):
    """Client certificate bytes (PFX or PEM with private key), held in memory only."""
    path = os.environ.get("AFG_CLIENT_CERT_PATH")
    if path:
        return Path(path).read_bytes()
    from azure.identity import DefaultAzureCredential
    from azure.keyvault.secrets import SecretClient

    # Bootstrap only: the host's Azure identity reads the certificate from Key Vault (Key Vault Secrets User).
    # process_timeout: the Azure CLI can take well over the 10 s default on some machines.
    credential = DefaultAzureCredential(process_timeout=120)
    secret = SecretClient(config["keyVaultUrl"], credential).get_secret(config["clientCertName"])
    if secret.properties.content_type == "application/x-pkcs12":
        return base64.b64decode(secret.value)
    return secret.value.encode()


class ClientIdentity:
    """The application's own Entra identity: client credentials with a certificate. No user, no sign-in."""

    def __init__(self, config, credential=None):
        if credential is None:
            from azure.identity import CertificateCredential

            credential = CertificateCredential(
                config["tenantId"], config["clientAppId"], certificate_data=load_certificate(config))
        self.credential = credential
        self.mcp_scope = f"{config['mcpResource']}/.default"

    def mcp_token(self):
        # Cached by azure-identity and renewed shortly before expiry.
        return self.credential.get_token(self.mcp_scope).token


def make_agent_runner(config, identity):
    from agent_framework import Agent, MCPStreamableHTTPTool
    from agent_framework.openai import OpenAIChatClient

    # Same application identity for the model (Foundry RBAC) - no developer or user credential at runtime.
    chat_client = OpenAIChatClient(
        model=config["modelDeployment"], azure_endpoint=config["foundryEndpoint"], credential=identity.credential)

    async def run(token, question):
        mcp = MCPStreamableHTTPTool(
            name="afg-customers",
            url=config["mcpServerUrl"],
            static_headers={"Authorization": f"Bearer {token}"},
            approval_mode="never_require",   # read-only tools
            load_prompts=False,              # REST-backed MCP servers in APIM expose tools only
            request_timeout=60,
        )
        async with mcp:
            agent = Agent(client=chat_client, name="afg-customer-agent", instructions=INSTRUCTIONS, tools=mcp)
            return summarize(await agent.run(question))

    return run


def create_app(config, identity=None, runner=None, port=8780):
    from fastapi import FastAPI, Request
    from fastapi.responses import FileResponse, JSONResponse

    identity = identity or ClientIdentity(config)
    runner = runner or make_agent_runner(config, identity)
    allowed_hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}
    allowed_origins = {f"http://{h}" for h in allowed_hosts}
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # Localhost only, same-origin POSTs only (blocks DNS rebinding and cross-site requests).
        if request.headers.get("host") not in allowed_hosts:
            return JSONResponse({"error": "Use the localhost URL printed by the server."}, status_code=403)
        if request.method == "POST" and request.headers.get("origin") not in allowed_origins:
            return JSONResponse({"error": "Only same-origin requests are allowed."}, status_code=403)
        response = await call_next(request)
        csp = SIMULATION_CSP if request.url.path == "/simulation" else CSP
        response.headers.update({
            "Content-Security-Policy": csp, "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})
        return response

    @app.get("/")
    def index():
        return FileResponse(WEB / "index.html")

    @app.get("/simulation")
    def simulation():
        return FileResponse(SIMULATION, media_type="text/html")

    @app.get("/app.js")
    def script():
        return FileResponse(WEB / "app.js", media_type="text/javascript")

    @app.get("/styles.css")
    def styles():
        return FileResponse(WEB / "styles.css", media_type="text/css")

    @app.get("/api/me")
    async def me():
        try:
            token = await asyncio.to_thread(identity.mcp_token)
        except Exception as error:  # e.g. certificate not registered, role not granted
            return JSONResponse({"error": f"Could not get the client token: {type(error).__name__}"}, status_code=502)
        return {"token": token_summary(token), "mcpServerUrl": config["mcpServerUrl"],
                "model": config["modelDeployment"]}

    @app.post("/api/ask")
    async def ask(request: Request):
        try:
            question = parse_question(await request.json())
        except ValueError as error:
            return JSONResponse({"error": str(error)}, status_code=400)
        started = asyncio.get_running_loop().time()
        try:
            token = await asyncio.to_thread(identity.mcp_token)
            result = await runner(token, question)
        except Exception as error:  # short, token-free reason for the page
            text = str(error)
            hint = ""
            if "401" in text:
                hint = " APIM rejected the client token (audience, app role or client app)."
            elif "403" in text:
                hint = " Access denied - check the app role assignments."
            return JSONResponse({"error": f"{type(error).__name__}: {text[:300]}{hint}"}, status_code=502)
        result["seconds"] = round(asyncio.get_running_loop().time() - started, 1)
        return result

    return app


def main():
    parser = argparse.ArgumentParser(description="AFG Customer Assistant (local)")
    parser.add_argument("--port", type=int, default=8780)
    args = parser.parse_args()
    try:
        config = load_config()
    except (OSError, ValueError, KeyError) as error:
        print(f"Cannot start: {error}. Run ./setup.ps1 first.", file=sys.stderr)
        return 1
    import uvicorn

    print(f"AFG Customer Assistant: http://localhost:{args.port}")
    uvicorn.run(create_app(config, port=args.port), host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
