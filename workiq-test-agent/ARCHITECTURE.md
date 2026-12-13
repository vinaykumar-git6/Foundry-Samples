# Architecture — Work IQ Test Agent

## Components

```mermaid
flowchart LR
    U["User (terminal)"] -->|prompt| A["agent.py<br/>Microsoft Agent Framework<br/>Agent + FoundryChatClient"]
    A -->|"Entra ID token<br/>(AzureCliCredential)"| F["Foundry project<br/>model: gpt-5.2"]
    A -->|"stdio (MCP)"| W["Work IQ MCP server<br/>npx @microsoft/workiq mcp<br/>(local process)"]
    W -->|"delegated user token<br/>(cached by Work IQ CLI)"| S["Work IQ service<br/>workiq.svc.cloud.microsoft"]
    S --> M["Microsoft 365<br/>mail, calendar, Teams, files, people"]
```

## Request flow

```mermaid
sequenceDiagram
    autonumber
    participant U as User
    participant A as agent.py (MAF Agent)
    participant F as Foundry gpt-5.2
    participant W as Work IQ MCP (stdio)
    participant S as Work IQ / M365

    U->>A: "What meetings do I have this week?"
    A->>A: read UPN from az login token (expected user)
    A->>W: start server with --account expected user, list tools (read-only filter)
    A->>W: fetch /me
    W-->>A: userPrincipalName
    alt Work IQ user is not the expected user
        A-->>U: ERROR, stop before any data is read
    end
    A->>F: prompt + instructions + tool schemas
    F-->>A: function_call ask(question)
    A->>W: call_tool ask
    W->>S: query as the signed-in user (delegated)
    S-->>W: M365 Copilot answer
    W-->>A: tool result
    A->>F: tool result
    F-->>A: final answer
    A-->>U: answer + list of tools called
```

## Identities

| Hop | Identity | Mechanism |
|---|---|---|
| agent.py → Foundry | Azure CLI user (`az login`) | Entra ID bearer token, role **Foundry User** |
| Work IQ MCP → M365 | **Same user** as `az login` (or `WORKIQ_ACCOUNT` if set) | Delegated OAuth (on behalf of the user), cached by the Work IQ CLI |

Work IQ keeps its own token cache and a default account. If the requested `--account` has no saved sign-in, it
**silently uses the default account**. So the agent checks Work IQ's real identity with `fetch /me` and refuses
to continue on a mismatch ([identity.py](./identity.py)).

No API keys or secrets are stored in this project.

## Safety

- Work IQ identity is verified against the signed-in user before any M365 data is read (fail closed).
- Only read-only Work IQ tools are exposed to the model (`allowed_tools` in [agent.py](./agent.py)).
- Write tools (`do_action`, `create_entity`, `update_entity`, `delete_entity`) are not reachable.
