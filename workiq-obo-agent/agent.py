"""Foundry prompt agent `workiq-obo-agent` that calls the Work IQ MCP server through a Foundry Tools connection.

GUIDELINE CODE - NOT EXECUTED. Follow README.md before running.

The agent runs in Foundry (server side). Work IQ is reached through the project connection created from the
Foundry Tools catalog ("Work IQ MCP"), which uses OAuth identity passthrough: the first time a user calls the
agent, Foundry returns a consent link; after the user signs in, Work IQ answers as that user.

Usage:
    python agent.py deploy                                   # create/update the prompt agent version
    python agent.py ask "What meetings do I have today?"     # call the agent as the az login user
"""

import argparse
import os
import sys

from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import MCPTool, PromptAgentDefinition
from azure.identity import AzureCliCredential
from dotenv import load_dotenv

from identity import upn_from_access_token

FOUNDRY_SCOPE = "https://ai.azure.com/.default"
WORK_IQ_MCP_URL = "https://workiq.svc.cloud.microsoft/mcp"  # GA MCP endpoint, not the A2A endpoint
SERVER_LABEL = "workiq"
# Read-only: only the Work IQ `ask` tool. The live tools/list is authoritative; `retrieve` is preview.
ALLOWED_TOOLS = ["ask"]
MAX_ROUNDS = 5  # consent + approval round trips before giving up

INSTRUCTIONS = (
    "You are a simple Microsoft 365 work assistant. "
    "For any question about the user's email, calendar, meetings, Teams chats, files or people, "
    "call the workiq `ask` tool with the user's question and answer only from its result. "
    "If the tool returns an error, say so; don't guess. Keep answers short."
)


def deploy(project: AIProjectClient) -> None:
    tool = MCPTool(
        server_label=SERVER_LABEL,
        server_url=WORK_IQ_MCP_URL,
        project_connection_id=os.environ["WORK_IQ_MCP_CONNECTION_ID"],
        allowed_tools=ALLOWED_TOOLS,
        require_approval="always",
    )
    agent = project.agents.create_version(
        agent_name=os.environ["AGENT_NAME"],
        definition=PromptAgentDefinition(
            model=os.environ["FOUNDRY_MODEL_DEPLOYMENT_NAME"], instructions=INSTRUCTIONS, tools=[tool]
        ),
    )
    print(f"Published prompt agent {agent.name} version {agent.version}")


def ask(project: AIProjectClient, prompt: str) -> None:
    reference = {"agent_reference": {"type": "agent_reference", "name": os.environ["AGENT_NAME"]}}
    with project.get_openai_client() as client:
        response = client.responses.create(input=prompt, extra_body=reference)
        for _ in range(MAX_ROUNDS):
            consents = [i for i in response.output if i.type == "oauth_consent_request"]
            approvals = [i for i in response.output if i.type == "mcp_approval_request"]
            if consents:
                # The consent link is shown to the user only; never log or store it.
                print("Work IQ needs your authorization. Open this link and sign in as the SAME user as az login:")
                for item in consents:
                    print(f"  {item.consent_link}")
                input("Press Enter after the confirmation page appears...")
                response = client.responses.create(
                    previous_response_id=response.id, input=prompt, extra_body=reference
                )
                continue
            if approvals:
                decisions = []
                for item in approvals:
                    approved = item.server_label == SERVER_LABEL and item.name in ALLOWED_TOOLS
                    print(f"{'Approving' if approved else 'Refusing'} {item.server_label}.{item.name}")
                    decisions.append(
                        {"type": "mcp_approval_response", "approval_request_id": item.id, "approve": approved}
                    )
                response = client.responses.create(
                    input=decisions, previous_response_id=response.id, extra_body=reference
                )
                continue
            break
        else:
            raise RuntimeError("Too many consent/approval rounds; stopping.")

    calls = [f"{i.name} (error={getattr(i, 'error', None)})" for i in response.output if i.type == "mcp_call"]
    print(f"Work IQ tools called: {calls or 'none'}")
    if not calls:
        print("No Work IQ call was made - the answer below is NOT grounded in Microsoft 365 data.")
    print(f"Agent: {response.output_text or '(no text output)'}")


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("deploy", help="Create or update the prompt agent version.")
    ask_cmd = sub.add_parser("ask", help="Call the agent as the az login user.")
    ask_cmd.add_argument("prompt", nargs="?", default="What meetings do I have today?")
    cli = parser.parse_args()

    credential = AzureCliCredential()
    caller = upn_from_access_token(credential.get_token(FOUNDRY_SCOPE).token)
    if not caller:
        raise RuntimeError("Run `az login` as a user (not a service principal): Work IQ needs a user context.")
    print(f"Foundry caller (az login): {caller}")

    with AIProjectClient(endpoint=os.environ["FOUNDRY_PROJECT_ENDPOINT"], credential=credential) as project:
        if cli.command == "deploy":
            deploy(project)
        else:
            print(f"User: {cli.prompt}")
            ask(project, cli.prompt)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # M365 answers can contain emoji; Windows consoles default to cp1252.
    try:
        main()
    except (RuntimeError, KeyError) as err:
        sys.exit(f"ERROR: {err}")
