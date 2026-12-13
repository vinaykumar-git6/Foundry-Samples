"""OBO end-to-end test for the Foundry prompt agent of this proof of concept.

Signs the user in to the test client app, requests a token for the agent
blueprint (access_agent), and calls the agent's Responses endpoint. The agent's
MCP tool then uses the AgentOnBehalfOfUser connection to call APIM on the
user's behalf. Token claims are printed for verification; the token is never printed.

Settings come from environment variables; run `source ./obo-env.sh` first
(values in obo-env.local.sh): TENANT_ID, CLIENT_APP_ID, BLUEPRINT_CLIENT_ID, PROJ, AGENT_NAME.
"""

import argparse
import base64
import json
import os
import sys

from azure.identity import InteractiveBrowserCredential
from openai import APIStatusError, OpenAI

SETTINGS = ("TENANT_ID", "CLIENT_APP_ID", "BLUEPRINT_CLIENT_ID", "PROJ", "AGENT_NAME")
PROMPT = "Search Microsoft Learn for the APIM validate-azure-ad-token policy and summarise it in 3 bullets with the Learn URL."


def token_claims(token: str) -> dict:
    payload = token.split(".")[1]
    payload += "=" * (-len(payload) % 4)
    claims = json.loads(base64.urlsafe_b64decode(payload))
    keys = ("aud", "iss", "tid", "azp", "appid", "oid", "upn", "unique_name", "preferred_username", "scp", "roles", "idtyp", "ver")
    return {k: claims[k] for k in keys if k in claims}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Call the OBO test agent on behalf of a signed-in user.")
    parser.add_argument("previous_response_id", nargs="?", help="Continue from this response ID")
    parser.add_argument("--user", help="UPN to pre-fill at sign-in (login hint)")
    return parser.parse_args()


def load_settings() -> dict:
    missing = [name for name in SETTINGS if not os.environ.get(name)]
    if missing:
        raise SystemExit(f"Missing environment variables {', '.join(missing)}. Run 'source ./obo-env.sh' first.")
    return {name: os.environ[name] for name in SETTINGS}


def main() -> int:
    args = parse_args()
    settings = load_settings()
    blueprint_scope = f"api://{settings['BLUEPRINT_CLIENT_ID']}/access_agent"
    base_url = f"{settings['PROJ']}/agents/{settings['AGENT_NAME']}/endpoint/protocols/openai"
    credential_options = {"tenant_id": settings["TENANT_ID"], "client_id": settings["CLIENT_APP_ID"]}
    if args.user:
        credential_options["login_hint"] = args.user
        print(f"Signing in as {args.user}")
    credential = InteractiveBrowserCredential(**credential_options)

    access = credential.get_token(blueprint_scope)
    print("=== Incoming token claims (sent to the agent)")
    print(json.dumps(token_claims(access.token), indent=2))

    client = OpenAI(
        base_url=base_url,
        api_key=lambda: credential.get_token(blueprint_scope).token,
        default_query={"api-version": "v1"},
    )

    print(f"\n=== Calling {base_url}/responses")
    previous_id = args.previous_response_id
    request = {"input": PROMPT, "tool_choice": "required"}
    if previous_id:
        print(f"continuing from previous response {previous_id}")
        request["previous_response_id"] = previous_id
    try:
        response = client.responses.create(**request)
    except APIStatusError as err:
        print(f"HTTP {err.status_code}")
        print(err.response.text)
        return 1

    print(f"response id: {response.id}  status: {response.status}")
    print("\n=== Output items")
    for item in response.output:
        item_type = getattr(item, "type", "?")
        if item_type == "oauth_consent_request":
            print(f"- oauth_consent_request -> open this link to consent: {item.consent_link}")
        elif item_type in ("mcp_list_tools", "mcp_call"):
            error = getattr(item, "error", None)
            name = getattr(item, "name", "") or ""
            label = getattr(item, "server_label", "") or ""
            tools = getattr(item, "tools", None)
            count = f" tools={len(tools)}" if tools is not None else ""
            print(f"- {item_type} server={label} {name}{count} error={error}")
        else:
            print(f"- {item_type}")

    print("\n=== Answer")
    print(response.output_text or "(no text output)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
