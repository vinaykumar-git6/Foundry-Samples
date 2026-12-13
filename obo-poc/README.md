# Foundry agent → APIM-secured MCP server (project managed identity)

This proof of concept connects a **Microsoft Foundry agent** to the **Microsoft Learn MCP server**, published through **Azure API Management (APIM)** as a JWT-protected MCP API and protected with **Microsoft Entra ID**.

The agent authenticates as the Foundry **project managed identity** (app-only, no user sign-in). APIM accepts the call only when the token is issued for the Learn MCP API and carries the app role `Tools.Read.All`.

![Sequence diagram](./agentidentity_mcp_access.png)

---

## 1. Components

| Component | Value |
|---|---|
| Entra tenant | `<tenant-id>` |
| Foundry project | `https://<foundry-account>.services.ai.azure.com/api/projects/<foundry-project>` |
| Project managed identity | appId `<project-mi-app-id>`, objectId `<project-mi-object-id>` |
| APIM instance | `<apim-name>` (resource group `<resource-group>`, Developer tier) |
| MCP server in APIM | `<mcp-api-name>`, path `learn-mcp`, endpoint `/api/mcp` |
| MCP URL used by the agent | `https://<apim-name>.azure-api.net/learn-mcp/api/mcp` |
| Backend | `https://learn.microsoft.com/api/mcp` (public Microsoft Learn MCP) |
| Entra API app registration | `<api-app-name>`, client ID `<api-app-id>`, service principal `<api-sp-object-id>` |
| Application ID URI | `https://apim.contoso.com/learn-mcp/api/mcp` |
| Delegated scope (users) | `tools.read` |
| App role (apps and identities) | `Tools.Read.All`, role ID `<app-role-id>` |
| Protected-resource metadata API | `<prm-api-name>` → `/learn-mcp/.well-known/oauth-protected-resource` |
| Logs | Log Analytics workspace `<log-analytics-workspace>` (`AzureDiagnostics`) and Application Insights |

---

## 2. How it works

1. A user asks the agent a question. The model decides to call a Microsoft Learn tool.
2. Foundry Agent Service reads the project connection (`<connection-name>`). The connection says: authenticate as the **project managed identity**, audience `https://apim.contoso.com/learn-mcp/api/mcp`.
3. Agent Service asks Entra ID for a token for `<audience>/.default` as the managed identity.
4. Entra issues a **v2 access token**. Because the identity has been assigned the app role, the token contains:
   - `aud` = `<api-app-id>` (v2 tokens always use the API's client ID as the audience)
   - `azp` = `<project-mi-app-id>` (the project managed identity)
   - `idtyp` = `app`
   - `roles` = `Tools.Read.All`
5. Agent Service calls the APIM MCP endpoint with `Authorization: Bearer <token>`.
6. The MCP API policy runs on **every** request:
   - `validate-azure-ad-token` checks the signature, issuing tenant, expiry and audience. Failure → **401** with a `WWW-Authenticate` header pointing to the protected-resource metadata.
   - A policy expression allows the call if the token has **either** the delegated scope `tools.read` **or** the app role `Tools.Read.All`. Neither → **403** `insufficient_scope`.
   - The `Authorization` header is **deleted** before forwarding, so the internal token never reaches the public Learn backend.
7. APIM forwards the request to `learn.microsoft.com/api/mcp` and returns the response to the agent.
8. The agent passes the tool results to the model, which writes the final answer.

### Why the app role is the gate

The API app does not require an assignment before Entra issues tokens (`appRoleAssignmentRequired = false`). Almost any identity in the tenant can therefore get a token for this API, but **only identities assigned `Tools.Read.All` get the `roles` claim**. APIM checks that claim, so without the assignment the flow stops at **403** (step 8 in the diagram).

### Normal MCP traffic pattern

One agent session produces this pattern in the gateway logs:

| Request | Response | Meaning |
|---|---|---|
| `POST` initialize | 200 | Session start; token and role check passed |
| `GET` | 405 | Optional stream opener; the Learn server doesn't support it (harmless) |
| `POST` notifications/initialized | 202 | Client acknowledgement |
| `POST` tools/list, tools/call | 200 | Tool discovery and execution |
| `DELETE` | 405 | Session close; not supported by the Learn server (harmless) |

### Token caching

Agent Service reuses the managed identity token until it expires, and managed identity tokens can be cached for up to 24 hours. Adding or removing the role assignment may therefore take a while to take effect.

---

## 3. Setup

### 3.1 Entra ID – API app registration

On **App registrations → `<api-app-name>`** (the MCP API app):

1. **Expose an API**: Application ID URI `https://apim.contoso.com/learn-mcp/api/mcp`, delegated scope `tools.read`.
2. **Manifest**: `requestedAccessTokenVersion = 2`.
3. **App roles → Create app role**:
   - Display name: `Read Learn MCP tools (app-only)`
   - Allowed member types: **Applications**
   - Value: `Tools.Read.All`

### 3.2 Entra ID – assign the role to the project managed identity

Assigning an app role needs an owner of the API app, or a role such as Application Administrator or Cloud Application Administrator. Use a body file: PowerShell strips double quotes from JSON passed inline to `az`, and Microsoft Graph requires the `Content-Type` header.

```powershell
$body = "$env:TEMP\assignment.json"
'{"principalId":"<project-mi-object-id>","resourceId":"<api-sp-object-id>","appRoleId":"<app-role-id>"}' |
  Set-Content $body -Encoding ascii
az rest --method post `
  --url "https://graph.microsoft.com/v1.0/servicePrincipals/<project-mi-object-id>/appRoleAssignments" `
  --headers "Content-Type=application/json" `
  --body "@$body"
Remove-Item $body
```

### 3.3 APIM – MCP server policy

Apply [policies/secured-mcp.policy.xml](./policies/secured-mcp.policy.xml) on **APIM → MCP servers → `<mcp-api-name>` → Policies**. It uses three APIM **named values**; create them first under **APIM → Named values** (or replace the `{{…}}` references with your values before applying):

| Named value | Value |
|---|---|
| `mcp-tenant-id` | Your Entra tenant ID |
| `mcp-api-app-id` | Client ID of the MCP API app registration |
| `mcp-api-app-id-uri` | Application ID URI of that app (here `https://apim.contoso.com/learn-mcp/api/mcp`) |

Keep a filled-in copy as `policies/secured-mcp.policy.local.xml` if you like; `*.local.xml` is gitignored. The policy contains:

| Part | Purpose |
|---|---|
| `validate-azure-ad-token` | Tenant check plus audiences `{{mcp-api-app-id}}` (v2 tokens) and `{{mcp-api-app-id-uri}}` (v1 tokens) |
| `set-variable learnMcpAuthorized` | `scp` contains `tools.read` **or** `roles` contains `Tools.Read.All` |
| `choose` / `return-response` | Returns **403** with `WWW-Authenticate: Bearer error="insufficient_scope"` when not authorized |
| `set-header Authorization delete` | Strips the caller's token before calling the public backend |
| `on-error` | Adds the RFC 9728 `WWW-Authenticate` challenge (`resource_metadata`) when token validation fails |

Never read `context.Response.Body` in MCP policies: it forces response buffering and breaks MCP streaming.

### 3.4 APIM – protected-resource metadata

A second API (`<prm-api-name>`, path `learn-mcp/.well-known`, no subscription key, one `GET /oauth-protected-resource` operation) returns [policies/secured-mcp-prm.policy.xml](./policies/secured-mcp-prm.policy.xml), which uses the same named values. MCP clients that sign users in interactively use this document to find the tenant and scope. The managed-identity flow doesn't need it, but it keeps the server standards-compliant for user sign-in clients.

### 3.5 Foundry – connection and tool

Portal: **Agent → Tools → Add → Custom → Model Context Protocol (MCP)**:

| Field | Value |
|---|---|
| Name | `<connection-name>` |
| Remote MCP server endpoint | `https://<apim-name>.azure-api.net/learn-mcp/api/mcp` |
| Authentication | Microsoft Entra → **Project managed identity** |
| Audience | `https://apim.contoso.com/learn-mcp/api/mcp` |

Or with the CLI:

```powershell
azd ai project set "https://<foundry-account>.services.ai.azure.com/api/projects/<foundry-project>"
azd ai connection create <connection-name> `
  --kind remote-tool `
  --target "https://<apim-name>.azure-api.net/learn-mcp/api/mcp" `
  --auth-type project-managed-identity `
  --audience "https://apim.contoso.com/learn-mcp/api/mcp"
```

Limit the tool to `microsoft_docs_search`, `microsoft_docs_fetch` and `microsoft_code_sample_search`. Approval can be set to **Never** because these tools are read-only.

> Use the `azure-api.net` hostname. The custom domain `apim.contoso.com` currently serves a **self-signed** certificate, which Foundry and other clients reject.

---

## 4. Validation

### 4.1 Unauthenticated call (policy is active)

```powershell
$r = Invoke-WebRequest -Method Post `
  -Uri "https://<apim-name>.azure-api.net/learn-mcp/api/mcp" `
  -ContentType "application/json" `
  -Headers @{ Accept = "application/json, text/event-stream" } `
  -Body '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"test","version":"1"}}}' `
  -SkipHttpErrorCheck
$r.StatusCode                      # 401
$r.Headers["WWW-Authenticate"]     # Bearer error="invalid_token", resource_metadata="..."
$r.Content                         # custom message from this policy
```

### 4.2 Agent call (gateway logs)

Run the agent in the Foundry Playground, wait 2–5 minutes, then query the workspace:

```kusto
AzureDiagnostics
| where TimeGenerated > ago(1h)
| where Category == "GatewayLogs" and apiId_s == "<mcp-api-name>"
| project TimeGenerated, method_s, url_s, responseCode_d, backendResponseCode_d,
          lastError_source_s, lastError_reason_s
| order by TimeGenerated desc
```

| Result | Meaning |
|---|---|
| 200 / backend 200 | Token accepted, role present, request forwarded |
| 401, `validate-azure-ad-token` | Wrong audience, wrong tenant, expired or missing token |
| 403, no backend code | Token valid but no `Tools.Read.All` role (or a token cached from before the assignment) |
| No rows | The agent isn't calling APIM (wrong URL, or the tool wasn't used) |

### 4.3 Prove the caller identity (optional)

The gateway logs don't show token claims. To record the caller, add this to the policy `<inbound>` section, after `set-variable learnMcpAuthorized` and before `<choose>`. It logs IDs only, never the token.

```xml
<trace source="mcp-jwt" severity="information">
    <message>@{
        var jwt = (Jwt)context.Variables["learnMcpToken"];
        return "learn-mcp caller"
            + " azp=" + jwt.Claims.GetValueOrDefault("azp", jwt.Claims.GetValueOrDefault("appid", "n/a"))
            + " oid=" + jwt.Claims.GetValueOrDefault("oid", "n/a")
            + " idtyp=" + jwt.Claims.GetValueOrDefault("idtyp", "user")
            + " roles=" + jwt.Claims.GetValueOrDefault("roles", "")
            + " scp=" + jwt.Claims.GetValueOrDefault("scp", "")
            + " authorized=" + context.Variables["learnMcpAuthorized"];
    }</message>
</trace>
```

Then query Application Insights:

```kusto
traces
| where timestamp > ago(30m)
| where message startswith "learn-mcp caller"
| project timestamp, message
| order by timestamp desc
```

Expected: `azp=<project-mi-app-id> oid=<project-mi-object-id> idtyp=app roles=Tools.Read.All authorized=True`.

---

## 5. Current status

| Item | Status |
|---|---|
| Policy deployed and evaluated on every request | Verified (401 for missing and wrong-audience tokens) |
| Protected-resource metadata API | Verified (200) |
| `Tools.Read.All` role assigned to the project managed identity | Verified in Entra (created 2026-11-05 08:59 UTC) |
| Foundry agent calls through APIM | Verified in gateway logs: initialize, tools/list and tools/call return 200 |
| Caller identity in logs | Not yet verified (requires the optional trace in 4.3) |
| Delegated user flow (`tools.read`) | Not tested: no client app is pre-authorized or consented for `tools.read` |
| Custom domain `apim.contoso.com` | Self-signed certificate; replace it with a trusted certificate before using it |

---

## 6. Alternatives

| Option | When to use | Change |
|---|---|---|
| **Agent identity** | Only one specific agent should have access | Connection `--auth-type agentic-identity`; assign `Tools.Read.All` to that agent's identity |
| **OAuth identity passthrough** (custom OAuth) | You need a per-user audit trail | Client app registration with `tools.read` and admin consent; scopes `https://apim.contoso.com/learn-mcp/api/mcp/tools.read offline_access`; add Foundry's redirect URL; users need the **Foundry Agent Consumer** role |

---

## 7. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| 401 from APIM | Connection audience doesn't match | Set the audience to `https://apim.contoso.com/learn-mcp/api/mcp` |
| 403 `insufficient_scope` | Role missing or old cached token | Check the role assignment, then wait for the token to refresh (up to 24 h) |
| TLS or connection error | Connection uses the custom domain | Use the `azure-api.net` URL |
| `az rest` "must contain the Content-Type header" | Missing header | Add `--headers "Content-Type=application/json"` |
| `az rest` JSON parse errors in PowerShell | Quotes stripped from inline JSON | Pass the body from a file with `--body "@file.json"` |
| 405 on GET or DELETE | Learn MCP doesn't support stream or session close | Expected; no action |

---

## 8. Rollback

```powershell
# Remove the app role assignment from the project managed identity
az rest --method delete `
  --url "https://graph.microsoft.com/v1.0/servicePrincipals/<project-mi-object-id>/appRoleAssignments/<assignment-id>"
```

To restore the earlier APIM policy, re-apply the original `validate-azure-ad-token` policy (audience URI plus `scp` = `tools.read`). That policy rejects all v2 tokens, because their audience is the client ID rather than the URI. Delete the protected-resource metadata API if you no longer need metadata discovery.

---

## 9. Diagram source

The PNG was rendered with Mermaid CLI (`mmdc -i diagram.mmd -o agentidentity_mcp_access.png -b white -s 2 --size 2181`).

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Agent as Foundry Agent Service<br/>your project
    participant Model as Model deployment
    participant Entra as Microsoft Entra ID<br/>your tenant
    participant APIM as APIM gateway<br/>MCP API JWT policy
    participant Learn as Microsoft Learn MCP<br/>learn.microsoft.com/api/mcp

    rect rgb(240,240,240)
    Note over Entra: One-time setup (already done)
    Note over Entra: MCP API app (api-app-id) exposes<br/>app role Tools.Read.All
    Note over Entra: Role assigned to project managed identity<br/>appId project-mi-app-id, objectId project-mi-object-id
    Note over Agent: Project connection<br/>auth = project managed identity<br/>audience = https://apim.contoso.com/learn-mcp/api/mcp
    end

    User->>Agent: Ask a question
    Agent->>Model: Prompt plus MCP tool definitions
    Model-->>Agent: Decide to call a Learn MCP tool

    Agent->>Entra: Get token as project managed identity<br/>scope = audience/.default
    Note over Entra: Looks up app role assignments<br/>for this identity on the API app
    Entra-->>Agent: v2 access token<br/>aud=api-app-id, azp=project-mi-app-id<br/>idtyp=app, roles=Tools.Read.All
    Note over Agent: Token is cached and reused<br/>until it expires

    Agent->>APIM: POST /learn-mcp/api/mcp (initialize)<br/>Authorization: Bearer token

    Note over APIM: validate-azure-ad-token<br/>signature, issuer tenant, expiry<br/>aud = api-app-id or Application ID URI
    alt Token missing, expired or wrong audience
        APIM-->>Agent: 401 plus WWW-Authenticate<br/>resource_metadata link
    else Token valid
        Note over APIM: set-variable learnMcpAuthorized<br/>scp contains tools.read OR roles contains Tools.Read.All
        alt Neither scope nor role present
            APIM-->>Agent: 403 insufficient_scope
        else Authorized
            Note over APIM: Delete Authorization header<br/>so the token never leaves Azure
            APIM->>Learn: POST /api/mcp (no caller token)
            Learn-->>APIM: 200 server capabilities
            APIM-->>Agent: 200 server capabilities
        end
    end

    Agent->>APIM: POST notifications/initialized
    APIM-->>Agent: 202 Accepted
    Agent->>APIM: GET stream (optional)
    APIM-->>Agent: 405 not supported by Learn, harmless
    Agent->>APIM: POST tools/list then tools/call
    Note over APIM: Same validation runs on every request
    APIM->>Learn: Forward without token
    Learn-->>APIM: 200 tool results
    APIM-->>Agent: 200 tool results
    Agent->>APIM: DELETE session
    APIM-->>Agent: 405 not supported by Learn, harmless

    Agent->>Model: Tool results
    Model-->>Agent: Final answer
    Agent-->>User: Answer grounded in Microsoft Learn
```

## References

- [Set up authentication for MCP tools in Foundry](https://learn.microsoft.com/azure/foundry/agents/how-to/mcp-authentication)
- [Secure access to MCP servers in API Management](https://learn.microsoft.com/azure/api-management/secure-mcp-servers)
- [validate-azure-ad-token policy](https://learn.microsoft.com/azure/api-management/validate-azure-ad-token-policy)
- [Access token claims reference](https://learn.microsoft.com/entra/identity-platform/access-token-claims-reference)
