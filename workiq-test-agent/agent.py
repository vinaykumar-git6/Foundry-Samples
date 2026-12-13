"""Minimal Microsoft Agent Framework agent that calls the Work IQ MCP server on behalf of the signed-in user.

- Model:  gpt-5.2 on the Foundry project (Entra ID auth via `az login`, no API keys).
- Tool:   Work IQ MCP server (`npx @microsoft/workiq mcp`) launched over stdio with delegated permissions.
          It is bound to the same user as `az login` (or WORKIQ_ACCOUNT) and the agent refuses to run if
          Work IQ's actual identity (`/me`) is a different user.

Usage:
    python agent.py "What meetings do I have tomorrow?"
    python agent.py --list-tools
"""

import argparse
import asyncio
import os
import shutil
import sys
import warnings

from agent_framework import Agent, MCPStdioTool
from agent_framework.foundry import FoundryChatClient
from azure.identity.aio import AzureCliCredential
from dotenv import load_dotenv

from identity import check_same_user, upn_from_access_token, upn_from_workiq_me

FOUNDRY_SCOPE = "https://ai.azure.com/.default"

INSTRUCTIONS = (
    "You are a simple Microsoft 365 work assistant. "
    "For any question about the user's email, calendar, meetings, Teams chats, files or people, "
    "call the Work IQ `ask` tool with the user's question and answer only from its result. "
    "If Work IQ asks for EULA acceptance, call the accept_eula tool first and then retry. "
    "Keep answers short."
)

# Test agent is read-only: Work IQ write tools (do_action, create_entity, update_entity, delete_entity)
# are deliberately not exposed to the model, so it can never send mail or change data.
READ_ONLY_TOOLS = ["ask", "retrieve", "fetch", "search_paths", "get_schema", "call_function", "list_agents", "accept_eula"]

# The MCP SDK warns that `ping` is deprecated; it is harmless for this test.
warnings.filterwarnings("ignore", message="ping is removed")


def workiq_tool(account: str) -> MCPStdioTool:
    # npx is a .cmd shim on Windows; resolve the full path so the subprocess can start it.
    npx = shutil.which("npx") or "npx"
    # --account selects the M365 user Work IQ acts for. Work IQ silently falls back to its default
    # cached account if this one isn't signed in, so the identity is verified after connecting.
    args = ["-y", f"@microsoft/workiq@{os.getenv('WORKIQ_VERSION', 'latest')}", "mcp", "--account", account]
    return MCPStdioTool(
        name="workiq",
        command=npx,
        args=args,
        description="Microsoft 365 work data (mail, calendar, Teams, files, people) for the signed-in user.",
        allowed_tools=READ_ONLY_TOOLS,
        request_timeout=180,
    )


async def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("prompt", nargs="?", default="What meetings do I have today?")
    parser.add_argument("--list-tools", action="store_true", help="Only list the Work IQ MCP tools and exit.")
    cli = parser.parse_args()

    async with AzureCliCredential() as credential:
        # The az login user is "the signed-in user"; Work IQ must act on behalf of the same person
        # unless WORKIQ_ACCOUNT explicitly names another M365 account.
        azure_user = upn_from_access_token((await credential.get_token(FOUNDRY_SCOPE)).token)
        expected_user = os.getenv("WORKIQ_ACCOUNT") or azure_user
        check_same_user(expected_user, expected_user)  # fails early if no user could be determined
        print(f"Azure (Foundry) user : {azure_user}")

        async with workiq_tool(expected_user) as workiq:
            me = await workiq.call_tool("fetch", entityUrls=["/me?$select=userPrincipalName"])
            me_text = me if isinstance(me, str) else "".join(c.text or "" for c in me if c.type == "text")
            workiq_user = upn_from_workiq_me(me_text)
            print(f"Work IQ (M365) user  : {workiq_user}")
            check_same_user(expected_user, workiq_user)

            if cli.list_tools:
                for fn in workiq.functions:
                    print(f"- {fn.name}: {(fn.description or '').splitlines()[0][:120]}")
                return

            client = FoundryChatClient(
                project_endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"],
                model=os.environ["FOUNDRY_MODEL_DEPLOYMENT_NAME"],
                credential=credential,
            )
            agent = Agent(client=client, name="workiq-test-agent", instructions=INSTRUCTIONS, tools=[workiq])

            print(f"User: {cli.prompt}")
            result = await agent.run(cli.prompt)
            tool_calls = [c.name for m in result.messages for c in m.contents if c.type == "function_call"]
            print(f"Work IQ tools called: {tool_calls or 'none'}")
            print(f"Agent: {result.text}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to cp1252; M365 answers contain emoji.
    try:
        asyncio.run(main())
    except RuntimeError as err:
        sys.exit(f"ERROR: {err}")
