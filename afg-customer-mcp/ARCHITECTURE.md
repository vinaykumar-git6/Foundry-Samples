# Architecture - AFG Customer MCP

## Components and trust boundaries

```mermaid
flowchart LR
    subgraph EXT["External client (no Microsoft user identity)"]
        U["Portal user"]
        P["Web portal + Agent<br/>Microsoft Agent Framework<br/>(localhost)"]
        S["SoapUI project"]
    end
    subgraph ENTRA["Microsoft Entra ID (tenant)"]
        C["Client app registration<br/>confidential client, certificate"]
        M["MCP server app registration<br/>app role Mcp.Customers.Read"]
        A["Customer API app registration<br/>app role Customers.Read.All"]
    end
    subgraph AZ["Azure"]
        KV["Key Vault<br/>client certificate"]
        F["Foundry account<br/>gpt-5.4"]
        subgraph APIM["API Management (existing instance)"]
            MCP["MCP server /#lt;apim-mcp-name#gt;/mcp<br/>validate-azure-ad-token"]
            REST["REST API /#lt;apim-rest-api-name#gt;<br/>validate + managed identity"]
        end
        CA["Customer API<br/>Azure Container Apps<br/>JWT validated in code"]
    end
    U --> P
    KV -. "certificate at start-up" .-> P
    P -- "client credentials + cert" --> C
    S -- "client credentials + cert" --> C
    P -- "Bearer JWT #1 (app-only)" --> MCP
    S -- "Bearer JWT #1 (app-only)" --> MCP
    P -- "Entra token, RBAC" --> F
    MCP -- "tool call = REST operation" --> REST
    REST -- "Bearer JWT #2 (APIM managed identity)<br/>ingress allow-list: APIM IP" --> CA
```

## Request flow

```mermaid
sequenceDiagram
    autonumber
    actor User as Portal user
    participant Portal as Portal + Agent (local)
    participant Entra as Microsoft Entra ID
    participant LLM as Foundry gpt-5.4
    participant MCP as APIM MCP server
    participant API as APIM REST API
    participant CA as Customer API (Container App)

    User->>Portal: "Is Luca Rossi's account active?"
    Portal->>Entra: client_credentials, client_assertion signed by certificate,<br/>scope api://#lt;mcp-app-id#gt;/.default
    Entra-->>Portal: JWT #1 (aud MCP app, roles Mcp.Customers.Read, azp client)
    Portal->>LLM: chat + tool list (Entra token of the same client app)
    LLM-->>Portal: call search-customers(name)
    Portal->>MCP: tools/call + Bearer JWT #1
    MCP->>MCP: validate-azure-ad-token (tenant, aud, roles, client app), rate limit
    MCP->>API: GET /customers?name=...
    API->>API: validate JWT #1 again, drop it
    API->>Entra: managed identity token for api://#lt;api-app-id#gt;
    Entra-->>API: JWT #2 (roles Customers.Read.All, azp APIM identity)
    API->>CA: GET /customers?name=... + Bearer JWT #2
    CA->>CA: verify signature (JWKS), iss, tid, aud, exp, role, caller
    CA-->>Portal: customer JSON (through APIM)
    Portal->>LLM: tool result (then get-customer, same path)
    LLM-->>Portal: answer from tool data
    Portal-->>User: answer + tool calls + token claims
```

## Design decisions

| Decision | Why |
|---|---|
| Client credentials with a certificate instead of user sign-in | The client's users have no Microsoft identity. A certificate (private_key_jwt) is the recommended confidential-client credential over a secret. |
| App roles everywhere (no delegated scopes) | App-only calls carry `roles`. `appRoleAssignmentRequired = true` makes Entra ID itself refuse tokens to unassigned callers. |
| Separate Entra apps for the MCP server and the backend API | Each hop has its own audience. A token for one can't be replayed against the other. |
| APIM swaps the token (`authentication-managed-identity`) | No token passthrough: the backend trusts only APIM's identity and never sees client tokens. |
| JWT validated in the container code, not with Container Apps auth | As required. It makes the contract explicit and testable (`customer-api/tests`). |
| Ingress IP allow-list = APIM IP | Defense in depth: unauthenticated traffic never reaches the code. |
| Same validation on the REST API as on the MCP server | Calling the REST API path directly offers no shortcut. |
| Key Vault tagged `SecurityControl=Ignore`, public access on | The tenant policy otherwise disables public access, and the local client must reach the vault. RBAC still guards it. |
