# Architecture — workiq-obo-agent

A Foundry-hosted **prompt agent** reaches the Microsoft-hosted **Work IQ MCP server** through a project connection
created from the **Foundry Tools catalog**. Work IQ always runs as the **signed-in user** (OAuth identity
passthrough). Status: design and guideline only — not executed.

## Components

```mermaid
flowchart LR
    U["User<br/>(terminal, az login)"] -->|"prompt + Foundry token"| C["agent.py ask<br/>(Responses API client)"]
    C -->|"Foundry token<br/>(Foundry Agent Consumer)"| A["Foundry prompt agent<br/>workiq-obo-agent<br/>model gpt-5.2"]
    A -->|"mcp tool: ask<br/>(approval required)"| CONN["Project connection<br/>Work IQ MCP (Tools catalog)<br/>OAuth identity passthrough"]
    CONN -->|"user's Work IQ token<br/>scope WorkIQAgent.Ask"| W["Work IQ MCP server<br/>workiq.svc.cloud.microsoft/mcp"]
    W --> M["Microsoft 365<br/>mail, calendar, Teams, files, people"]
    APP["Entra app<br/>workiq-obo-agent-oauth<br/>(client ID + secret)"] -.->|"OAuth client of"| CONN
```

## Request flow (first call by a user)

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant C as agent.py (client)
    participant A as Foundry agent service
    participant E as Microsoft Entra ID
    participant W as Work IQ MCP

    User->>C: ask "What meetings do I have today?"
    C->>A: responses.create (Foundry token, agent_reference)
    A-->>C: oauth_consent_request + consent_link
    C-->>User: open consent link
    User->>E: sign in (same account) and consent WorkIQAgent.Ask
    E->>A: authorization code (to Foundry redirect URL)
    A->>E: redeem code with client ID + secret
    E-->>A: user's Work IQ token (+ refresh token, offline_access)
    User->>C: press Enter
    C->>A: responses.create (previous_response_id)
    A-->>C: mcp_approval_request workiq.ask
    C->>C: approve only server workiq + tool ask
    C->>A: mcp_approval_response (approve)
    A->>W: tools/call ask (user's token)
    W-->>A: answer from the user's Microsoft 365 data
    A-->>C: final answer + mcp_call item
    C-->>User: answer and tools called
```

Later calls by the same user skip steps 3–10: Agent Service reuses (and refreshes) that user's stored token
for this connection.

## Identities

| Hop | Identity | Mechanism |
|---|---|---|
| Client → Foundry agent | `az login` user | Entra token for `https://ai.azure.com`; needs **Foundry Agent Consumer** (or Foundry User) |
| Foundry → Entra (OAuth) | App registration `workiq-obo-agent-oauth` | Authorization code flow, client secret stored in the project connection |
| Foundry → Work IQ | **The user who completed consent** | Delegated token, scope `api://workiq.svc.cloud.microsoft/WorkIQAgent.Ask` |
| Work IQ → Microsoft 365 | Same user | Work IQ enforces the user's permissions, sensitivity labels, tenant policy |

Agent Service partitions stored OAuth tokens **per user and per connection**, so users never share each other's
Work IQ access. The consent window is a separate browser sign-in, so the user must pick the same account as the
Foundry caller; verify it in Entra sign-in logs (README Step 8).

## Compared with the other designs

| | workiq-test-agent | **workiq-obo-agent** | obo-poc-workiq |
|---|---|---|---|
| Agent runs | Locally (Agent Framework) | In Foundry (prompt agent) | In Foundry (prompt agent) |
| Work IQ server | Local `npx @microsoft/workiq mcp` | Remote MCP via Tools catalog connection | Remote MCP via connection |
| User token obtained by | Work IQ CLI cache | **OAuth passthrough** (consent link) | **Entra OBO** exchange by the agent identity |
| Secret | None | OAuth client secret (in the connection) | None |
| Extra user sign-in | Work IQ CLI login | Once per user, in a browser | None |
| Status | Working sample | Documented quickstart path | Preview (`AgentOnBehalfOfUser`) |

## Safety

- Delegated only: no application permissions, no service account with Microsoft 365 access.
- Read-only: `allowed_tools = ["ask"]`, `require_approval = "always"`; [agent.py](agent.py) approves only
  `workiq.ask` and refuses any other tool request.
- The client refuses to run with a service-principal `az login` (Work IQ needs a user).
- No secrets in this project; the only secret lives in the Entra app and the Foundry connection.
- Answers without an `mcp_call` are flagged as not grounded in Microsoft 365 data.
