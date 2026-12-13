"""Gets the client's app-only JWT (client credentials + certificate, no user) and calls the APIM MCP server directly
(no LLM): initialize, tools/list, tools/call get-customer. Proves the JWT chain client -> APIM -> Container App.

    .venv\\Scripts\\python agent\\mcp_check.py
"""

import asyncio
import sys

from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

from app import STATE_FILE, ClientIdentity, load_config, token_summary


async def check(url, token):
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
    async with http, streamable_http_client(url, http_client=http) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            print("tools:", ", ".join(t.name for t in tools))
            name = next(t.name for t in tools if "get" in t.name.lower())
            result = await session.call_tool(name, {"customerId": "C1001"})
            text = " ".join(getattr(c, "text", "") for c in result.content)
            print(f"{name}(C1001) is_error={result.is_error}: {text[:400]}")
            return not result.is_error and "Aisha" in text


def main():
    config = load_config(STATE_FILE)
    token = ClientIdentity(config).mcp_token()
    print("token claims:", token_summary(token))
    ok = asyncio.run(check(config["mcpServerUrl"], token))
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
