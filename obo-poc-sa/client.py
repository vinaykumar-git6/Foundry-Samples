"""Calls the Foundry storage agent as the signed-in user (the "calling agent" in this POC).

Flow: you sign in -> this app gets a token for the agent blueprint (scope access_agent) -> it calls the agent's
Responses endpoint -> the agent identity exchanges that user token for an MCP-server token (on-behalf-of) ->
Azure MCP Server exchanges it again for Azure Resource Manager / Storage tokens and lists what *you* can see.

Prints decoded token claims (never the token itself), the MCP tool activity and the answer.

    python client.py
    python client.py --user someone@contoso.com          # pre-fill the account at sign-in
    python client.py --prompt "Which containers are in <account>?"
"""

import argparse
import base64
import json
import sys
from pathlib import Path

from azure.identity import InteractiveBrowserCredential
from openai import APIStatusError, OpenAI

STATE_FILE = Path(__file__).parent / ".obo-sa-state.json"
DEFAULT_PROMPT = "List my storage accounts and the blob containers in each one."


def claims(token: str) -> dict:
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    data = json.loads(base64.urlsafe_b64decode(payload))
    keys = ("aud", "tid", "azp", "oid", "upn", "preferred_username", "scp", "ver")
    return {k: data[k] for k in keys if k in data}


def main() -> int:
    parser = argparse.ArgumentParser(description="Call the storage agent on behalf of the signed-in user.")
    parser.add_argument("--prompt", default=DEFAULT_PROMPT)
    parser.add_argument("--user", help="UPN to pre-fill at sign-in (login hint)")
    args = parser.parse_args()

    if not STATE_FILE.exists():
        print(f"{STATE_FILE.name} not found - run 1-deploy-mcp-server.ps1, 2-setup-agent.ps1 and 3-grant-consent.ps1 first.")
        return 1
    state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    scope = f"api://{state['blueprintAppId']}/access_agent"
    base_url = f"{state['foundryProject']}/agents/{state['agentName']}/endpoint/protocols/openai"

    options = {"tenant_id": state["tenantId"], "client_id": state["clientAppId"]}
    if args.user:
        options["login_hint"] = args.user
    credential = InteractiveBrowserCredential(**options)

    token = credential.get_token(scope).token
    print("=== 1. Your token for the agent (claims only)")
    print(json.dumps(claims(token), indent=2))

    client = OpenAI(base_url=base_url, api_key=lambda: credential.get_token(scope).token,
                    default_query={"api-version": "v1"})
    print(f"\n=== 2. Calling agent '{state['agentName']}': {args.prompt}")
    try:
        response = client.responses.create(input=args.prompt)
    except APIStatusError as err:
        print(f"HTTP {err.status_code}: {err.response.text}")
        return 1

    print("\n=== 3. What the agent did")
    for item in response.output:
        kind = getattr(item, "type", "?")
        if kind == "mcp_list_tools":
            names = [t.name for t in (getattr(item, "tools", None) or [])]
            print(f"- listed MCP tools: {', '.join(names) or '(none)'}  error={getattr(item, 'error', None)}")
        elif kind == "mcp_call":
            print(f"- called {item.name}({item.arguments})  error={getattr(item, 'error', None)}")
        elif kind == "oauth_consent_request":
            print(f"- consent required: {item.consent_link}")
        else:
            print(f"- {kind}")

    print("\n=== 4. Answer")
    print(response.output_text or "(no text output)")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
