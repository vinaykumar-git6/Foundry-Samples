# Architecture

The browser UI is the client of a Foundry agent that reaches Azure Storage through Azure MCP Server,
published through Azure API Management (APIM), entirely on behalf of the signed-in user. It supports three
read-only operations: list accounts, list containers, and inspect one account with its containers. For the
Entra objects and how to configure them, see [ENTRA-SETUP.md](ENTRA-SETUP.md).

```mermaid
sequenceDiagram
    actor User
    participant UI as Browser / MSAL
    participant Entra as Microsoft Entra ID
    participant Local as Local Python proxy
    participant Agent as Foundry agent
    participant APIM as API Management (MCP server)
    participant MCP as Azure MCP Server (Container App)
    participant Storage as ARM / Azure Storage
    User->>UI: Sign in with the Azure Portal account
    UI->>Entra: Authorization code + PKCE, access_agent scope
    Entra-->>UI: User access token for agent blueprint
    User->>UI: Select read-only operation
    UI->>Local: Operation + bearer token
    Local->>Agent: Fixed read-only prompt + same bearer token
    Note over Agent: Validates incoming agent blueprint token
    Agent->>Entra: OBO as agent identity
    Entra-->>Agent: User token for MCP server (T2)
    Agent->>APIM: MCP tool call + T2 (#lt;apim-name#gt;/#lt;apim-api-name#gt;)
    Note over APIM: validate-azure-ad-token (tenant, aud, scp, caller = agent identity), per-user rate limit
    APIM->>MCP: Same request, same T2 (ingress allows only APIM's IP)
    MCP->>Entra: OBO using federated app credential
    Entra-->>MCP: User token for ARM / Storage
    MCP->>Storage: Read, authorized by user RBAC (Blob via private endpoint)
    Storage-->>MCP: Result or access denial
    MCP-->>APIM: Tool output (streamed)
    APIM-->>Agent: Tool output
    Agent-->>Local: Response and MCP activity
    Local-->>UI: Answer, status, tool activity
```

## Identity and trust boundaries

- Azure Portal sign-in cookies can provide Microsoft SSO. Applications cannot read the portal's token.
  The operator selects the same account in MSAL's account picker. The signed-in tenant and object ID
  are shown in the UI for comparison. An existing portal session is not a prerequisite.
- The browser uses the existing public client app and an additional **SPA** redirect URI,
  `http://localhost:8765/redirect.html`. MSAL performs authorization code + PKCE, not implicit grant.
  The redirect bridge is bundled locally and has no access logging, caching, or COOP header.
- MSAL's token cache is memory-only. Refreshing the page requires sign-in again (SSO may avoid credentials).
  Clearing app sign-in removes cached accounts/tokens without logging out of Azure Portal.
- The local proxy forwards only the token supplied in that request; it never signs in with Azure CLI,
  a managed identity, a storage account key, or a backend service account. Foundry is the token
  validation/authorization boundary; the proxy does not claim to validate bearer tokens locally.
- The proxy is bound to `127.0.0.1`, requires an allowed Host and exact same-origin POSTs,
  and does not enable CORS. It serves only built pages/assets and explicitly selected public configuration.
  It is a local development server, not a public production API.
- Only operation IDs and validated account names are accepted, not arbitrary prompts or endpoints.
  The deployed MCP server's `--read-only` mode and agent's two-tool allowlist remain authoritative.
  Operations run through an LLM; this is not a deterministic direct Storage API explorer.
- Responses with consent requests, errors, incomplete runs, or no successful MCP call are visibly marked
  as not verified. Tool-call evidence is not a decoded downstream token or independent proof of its claims.
  Confirm downstream user identity in Entra sign-in logs for a live OBO verification.
- Tokens are not logged or persisted by this app. Foundry is called with `store=False`; this does not
  disable Azure platform diagnostics, Entra sign-in logs, or service-side retention policies.

## API Management (MCP gateway)

The Azure MCP Server is published in the existing APIM instance as an MCP server ("Expose an existing MCP
server": API type `mcp`, path `<apim-api-name>`, backend `<apim-backend-name>` → Container App, MCP
endpoint `/`). The Foundry connection and the agent's MCP tool use the APIM URL.

| Concern | How |
|---|---|
| Authentication at the edge | [apim/mcp-policy.xml](apim/mcp-policy.xml) `validate-azure-ad-token`: tenant, audience = MCP server app (`<app id>` / `api://<app id>`), delegated scope `Mcp.Tools.ReadWrite`, `client-application-ids` = the Foundry agent identity (added by step 2). Failure → 401 with an RFC 9728 `WWW-Authenticate` challenge |
| On-behalf-of preserved | The `Authorization` header is **forwarded unchanged**; the MCP server re-validates T2 and performs its own OBO exchange. APIM holds no credentials and can't widen access |
| Abuse control | `rate-limit-by-key`, 60 calls/minute per user `oid` (`$ApimCallsPerMinutePerUser`) |
| Discovery | Anonymous `GET …/<apim-api-name>/.well-known/oauth-protected-resource` is exempt from validation; APIM rewrites `resource` to its own URL |
| No bypass | Container App ingress `ipSecurityRestrictions` allow only APIM's outbound IP |
| Streaming | No response-body access or logging in the policy (it would buffer and break MCP) |

The MCP API/backend/policy are created with ARM REST from PowerShell (`Publish-ApimMcpServer` in
[config.ps1](config.ps1)), not in the azd Bicep: the APIM instance lives in another resource group and
`azd down` deletes every resource group a deployment touched.

## Network path to storage

```mermaid
flowchart LR
    Agent["Foundry agent"] -->|"HTTPS + Entra token"| APIM["APIM gateway (public)<br/>/#lt;apim-api-name#gt;, 401 without a valid token"]
    APIM -->|"HTTPS from APIM IP"| Ingress["Container App ingress<br/>(allows APIM IP only, else 403)"]
    subgraph VNet["#lt;aca-name#gt;-vnet 10.60.0.0/16"]
        subgraph ACA["aca subnet"]
            MCP["#lt;aca-name#gt;-pe"]
        end
        subgraph PES["private-endpoints subnet"]
            PE["pe-account-blob 10.60.1.x"]
        end
    end
    Ingress --> MCP
    MCP -->|"ARM (public)"| ARM["Azure Resource Manager"]
    MCP -->|"Blob via privatelink DNS"| PE --> SA["Storage account (public access disabled)"]
```

Tenant policy disables public network access on storage, so Blob calls require a private endpoint.
Azure MCP Server blocks private IPs by default; the server enables
`--dangerously-disable-ssrf-protections-by-namespace storage` for the storage tools only.
Add private endpoints for other accounts with [5-connect-storage.ps1](5-connect-storage.ps1).

## Components

| Component | Responsibility |
|---|---|
| [web/](web/) | Accessible responsive HTML/CSS and MSAL browser sign-in |
| [webapp.py](webapp.py) | Loopback static server, operation validation, caller-token forwarding |
| [client.py](client.py) | Command-line client (prints token claims and tool calls) |
| [mcp-server/](mcp-server/README.md) | Azure MCP Server infrastructure (Container App, VNet, Entra server app) |
| [apim/mcp-policy.xml](apim/mcp-policy.xml) | APIM MCP server policy (token validation, agent-identity pin, rate limit) |
| [1–5 scripts](README.md#2-setup-order) | Idempotent setup; see [ENTRA-SETUP.md](ENTRA-SETUP.md#8-scripts-at-a-glance) |
| [test_webapp.py](test_webapp.py), [web/app-logic.test.js](web/app-logic.test.js) | Proxy, HTTP contract and browser logic tests |

Live success requires the three delegated consents, the SPA redirect registration, a private endpoint
for the target storage account, and the signed-in user's storage RBAC.

## Microsoft references

- [Foundry user delegation](https://learn.microsoft.com/azure/foundry/agents/how-to/configure-user-delegation)
- [Expose and govern an existing MCP server in API Management](https://learn.microsoft.com/azure/api-management/expose-existing-mcp-server)
- [Secure access to MCP servers in API Management](https://learn.microsoft.com/azure/api-management/secure-mcp-servers)
- [Microsoft identity platform OBO flow](https://learn.microsoft.com/entra/identity-platform/v2-oauth2-on-behalf-of-flow)
- [MSAL browser redirect bridge](https://github.com/AzureAD/microsoft-authentication-library-for-js/blob/dev/lib/msal-browser/docs/redirect-bridge.md)
