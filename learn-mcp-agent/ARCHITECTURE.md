# Architecture

A Foundry prompt agent calls the Microsoft Learn MCP server through API Management. APIM is the access
control point: it accepts only Microsoft Entra JWTs for the *Learn MCP API* app registration that carry the
`Tools.Read.All` app role. The agent authenticates as **its own agent identity** (app-only).

```mermaid
sequenceDiagram
    actor User
    participant Page as Web page
    participant App as app.py (localhost)
    participant Agent as Foundry prompt agent
    participant Entra as Microsoft Entra ID
    participant APIM as API Management (MCP API)
    participant Learn as Microsoft Learn MCP
    User->>Page: Question
    Page->>App: POST /api/ask
    App->>Agent: Responses API + your token (aud ai.azure.com)
    Note over Agent: Model chooses microsoft_docs_search
    Agent->>Entra: Blueprint federated credential, token exchange
    Agent->>Entra: Agent identity, client credentials, scope = Learn MCP API/.default
    Entra-->>Agent: JWT (aud mcp-app-id, roles Tools.Read.All, idtyp app)
    Agent->>APIM: MCP tools/call + Authorization Bearer JWT
    Note over APIM: validate-azure-ad-token, then require role Tools.Read.All or scope tools.read
    APIM->>Learn: Same MCP call, Authorization header deleted
    Learn-->>APIM: Search results (streamed)
    APIM-->>Agent: Tool output
    Agent-->>App: Answer + mcp_call items
    App-->>Page: Answer, status, MCP activity
```

## Identities and tokens

| Identity | Created by | Token it gets | Where it's accepted |
|---|---|---|---|
| You | Azure CLI sign-in | `aud=https://ai.azure.com` | Foundry agent endpoint (Foundry RBAC) only |
| Agent blueprint | Foundry (with the agent) | Federated credential → token exchange | Entra, to act as the agent identity |
| Agent identity `<agent-name>-AgentIdentity` | Foundry (with the agent) | JWT `aud=<mcp-app-id>`, `roles=["Tools.Read.All"]`, `idtyp=app` | The MCP API in APIM |

No client secrets exist anywhere. The JWT is added by Agent Service; the model and `app.py` never see it.

## APIM policy (unchanged, shared)

[../obo-poc/policies/secured-mcp.policy.xml](../obo-poc/policies/secured-mcp.policy.xml):

| Check | Failure |
|---|---|
| `validate-azure-ad-token`: tenant `<tenant-id>`, audience = client ID `<mcp-app-id>` or the Application ID URI | 401 + `WWW-Authenticate` with `resource_metadata` |
| Authorized if `scp` contains `tools.read` **or** `roles` contains `Tools.Read.All` | 403 `insufficient_scope` |
| `set-header Authorization delete` | – (the internal JWT never reaches the public Learn backend) |

The same policy also serves the delegated (`tools.read`) flow from `obo-poc`; this project uses the app-role branch.

## Why the app role matters

The API app has `appRoleAssignmentRequired = false`, so Entra issues a token for it to any identity in the
tenant. Only identities **assigned** `Tools.Read.All` get the `roles` claim, and APIM checks that claim.
So access is granted per agent, by an admin, once — not per user.

## Trust boundaries

- `app.py` binds to `127.0.0.1`, checks Host and Origin, limits body size and question length, and serves
  only three static files. It's a local demo server, not a public API.
- The agent has only three read-only Learn tools, `require_approval: never`.
- Responses are requested with `store=False`.
- Because every user is served with the **agent's** identity, don't give this pattern access to per-user
  data. For that, use user delegation (see `../obo-poc-sa`).

## Microsoft references

- [Agent identity concepts in Microsoft Foundry](https://learn.microsoft.com/azure/foundry/agents/concepts/agent-identity)
- [Connect agents to MCP servers](https://learn.microsoft.com/azure/foundry/agents/how-to/tools/model-context-protocol)
- [Expose and govern an existing MCP server in API Management](https://learn.microsoft.com/azure/api-management/expose-existing-mcp-server)
- [Secure access to MCP servers in API Management](https://learn.microsoft.com/azure/api-management/secure-mcp-servers)
