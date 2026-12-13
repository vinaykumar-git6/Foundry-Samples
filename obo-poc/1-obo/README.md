# Foundry agent → toolbox → APIM MCP server, on behalf of the signed-in user (OBO)

This proof of concept calls the APIM-secured **Microsoft Learn MCP server** (a JWT-protected MCP API in APIM) from a **Foundry prompt agent** through a **Foundry toolbox**, using the **signed-in user's identity**. The agent's own identity performs Microsoft Entra on-behalf-of (OBO) exchanges, so the token APIM receives represents **both the user and the agent**.

All commands use **bash + Azure CLI (`az`) + Azure Developer CLI (`azd`)**.

> Status: **working end to end** (tested 2026-11-05). Agent endpoint authorization with `AgentBlueprint` and the `AgentOnBehalfOfUser` connection type are **preview** features.

![OBO sequence diagram](./obo_toolbox_flow.png)

---

## 1. How it works

### Two identity boundaries

[Toolbox authentication in Microsoft Foundry](https://learn.microsoft.com/azure/foundry/agents/how-to/tools/tool-authentication) splits every tool call into two boundaries. Authentication lives on the **project connection**, not in agent code:

| Boundary | Connection | Auth type | Identity that reaches the target |
|---|---|---|---|
| **Agent → toolbox** (agent-to-toolbox) | `$TOOLBOX_CONNECTION_NAME` | `UserEntraToken` (`user-entra-token`, audience `https://ai.azure.com`) | The signed-in user. The agent identity gets the token on the user's behalf. |
| **Toolbox → APIM** (tool-to-data) | `$OBO_CONNECTION_NAME` | `AgentOnBehalfOfUser` | The user **and** the agent (OBO token with `scp=tools.read`) |

### Tokens in the flow

| # | Hop | Token | Requested by | Prerequisite |
|---|---|---|---|---|
| T1 | User → agent | `aud` = agent blueprint `<blueprint-client-id>`, `scp=access_agent`, `oid` = user, `azp` = client app | Test client (interactive sign-in) | Client app has `access_agent` on the blueprint (admin-consented); agent endpoint has the `AgentBlueprint` scheme |
| T2 | Agent → toolbox | `aud` = `https://ai.azure.com`, `oid` = user | Agent identity, OBO from T1 | Blueprint lists Azure ML Services `user_impersonation`; **delegated grant** agent identity → Azure ML Services `user_impersonation` for the user |
| T3 | Toolbox → APIM | `aud` = `<api-app-id>`, `scp=tools.read`, `oid` = user, `azp` = agent identity | Agent identity, OBO | Blueprint lists `tools.read`; **delegated grant** agent identity → MCP API app `tools.read` |

At APIM, the MCP API policy:
1. Validates T3 (tenant, signature, expiry, audience `<api-app-id>`).
2. Allows the call because `scp` contains `tools.read`.
3. Deletes the `Authorization` header and forwards to `https://learn.microsoft.com/api/mcp`.

> T1's claims were captured by the test client. T2 and T3's claims follow Microsoft's documented OBO behavior; they weren't captured. To log T3's claims at APIM, add the `<trace>` snippet from [../README.md](../README.md) (section 4.3).

### Why these auth types

| Auth type ([reference](https://learn.microsoft.com/azure/foundry/agents/how-to/tools/tool-authentication#set-the-authentication-type-on-the-connection)) | Whose identity reaches the tool | Used here? |
|---|---|---|
| `none` | Anonymous | No – APIM requires a token |
| `custom-keys` | Stored key/header | No |
| `project-managed-identity` | Project managed identity | No – that's the app-only scenario in [../README.md](../README.md) |
| `agentic-identity` | The agent's own identity | No – rejects user tokens by design |
| `oauth2` | The user, after a separate OAuth sign-in per connection | No – alternative for per-user access with a consent link per user |
| `user-entra-token` | The signed-in Entra user (audience-specific token) | **Yes – agent → toolbox** (audience `https://ai.azure.com`) |
| `AgentOnBehalfOfUser` (connection API only) | User + agent, via OBO | **Yes – toolbox → APIM**. [User delegation](https://learn.microsoft.com/azure/foundry/agents/how-to/configure-user-delegation) specifies it for Entra OBO to **custom** MCP servers. It isn't an `azd --auth-type` value, so the connection is created through REST. |

### Why the Playground can't test this

The **Foundry Playground** calls the agent with a Foundry token (`AzureRbac` scheme), so there's no user token issued for the agent blueprint to exchange. The agent then fails with `Saved AB-scoped user token was not found`. OBO needs a client that requests the blueprint's `access_agent` scope, like [obo_client_test.py](./obo_client_test.py).

---

## 2. Identities and resources

The values for your environment live in `obo-env.local.sh` (gitignored); the variable names are shown here.

| Item | Value |
|---|---|
| Tenant | `$TENANT_ID` |
| Foundry project endpoint | `$PROJ` = `https://<foundry-account>.services.ai.azure.com/api/projects/<foundry-project>` |
| Prompt agent | `$AGENT_NAME` (version 3, model `gpt-5.2`) |
| Agent identity (`instance_identity`) | `$AGENT_IDENTITY_ID` |
| Agent blueprint | client ID `$BLUEPRINT_CLIENT_ID`, managed name `$BLUEPRINT_NAME` |
| Test client app | display name `$CLIENT_APP_NAME`, client ID `$CLIENT_APP_ID` |
| Toolbox | `$TOOLBOX_NAME`, version 1 |
| Connection: agent → toolbox | `$TOOLBOX_CONNECTION_NAME` (`UserEntraToken`, audience `https://ai.azure.com`) |
| Connection: toolbox → APIM | `$OBO_CONNECTION_NAME` (`AgentOnBehalfOfUser`) |
| APIM MCP endpoint | `$APIM_MCP_URL` = `https://<apim-name>.azure-api.net/learn-mcp/api/mcp` |
| API app registration | The MCP API app: client ID `$API_APP_ID`, service principal `$API_SP_ID` |
| API Application ID URI | Same as `$APIM_MCP_URL` in this POC |
| API delegated scope | `tools.read` (ID `$TOOLS_READ_SCOPE_ID`) |
| Foundry API (toolbox audience) | **Azure Machine Learning Services**, app ID `18a66f5f-dbdf-4c17-9dd7-1634712a9cbe`, service principal in your tenant `$AZUREML_SP_ID`, scope `user_impersonation` (ID `1a7925b5-f871-417a-9b8b-303f9f29fa10`) |
| Test user (allowed) | `admin@contoso.onmicrosoft.com` |
| Test user (blocked) | guest `guest_example.com#EXT#@contoso.onmicrosoft.com` |
| Log Analytics workspace | `$LOG_WORKSPACE` (APIM gateway logs; API ID `$MCP_API_NAME`) |

## 3. Files in this folder

| File | Purpose |
|---|---|
| [obo-env.sh](./obo-env.sh) | Shared variables (`PROJ`, `ARM`) and `render_payloads`. Loads `obo-env.local.sh`. Use with `source ./obo-env.sh` |
| [obo-env.local.example.sh](./obo-env.local.example.sh) | Template for `obo-env.local.sh` (gitignored): tenant, Foundry project, IDs and names of your environment |
| [scheme.json](./scheme.json) | Agent endpoint authorization schemes (`AzureRbac` + `AgentBlueprint`) |
| [blueprint-permissions.json](./blueprint-permissions.json) | Blueprint `requiredResourceAccess` and `inheritablePermissions` (`${VAR}` placeholders) |
| [conn.json](./conn.json) | Toolbox → APIM connection (`AgentOnBehalfOfUser`, `${VAR}` placeholders) |
| [toolbox.json](./toolbox.json) | Toolbox version definition (`${VAR}` placeholders) |
| [agent.json](./agent.json) | Prompt agent version that uses the toolbox (`${VAR}` placeholders) |
| `*.local.json` | Gitignored copies of the four payloads above with your values, written by `render_payloads`; the commands below send these |
| [obo_client_test.py](./obo_client_test.py) | Test client: sign in (optionally as a specific user), call the agent, print token claims (never the token) and results. Reads its settings from the variables set by `obo-env.sh` |
| [obo_toolbox_flow.mmd](./obo_toolbox_flow.mmd) / [obo_toolbox_flow.png](./obo_toolbox_flow.png) | Sequence diagram source and image |
| [obo-helpers.ps1](./obo-helpers.ps1) | PowerShell equivalent of `obo-env.sh` (legacy; not used below). Reads `obo-env.local.sh` |

---

## 4. Prerequisites

| Requirement | Why |
|---|---|
| bash (Linux, macOS, WSL, Azure Cloud Shell or Git Bash) | Commands below |
| Azure CLI, signed in: `az login --tenant <tenant-id>` | `az rest`, `az ad`, token acquisition |
| Azure Developer CLI 1.32+ with the Foundry extension: `azd ext install microsoft.foundry` | `azd ai connection create` |
| Python 3.10+ with `pip install openai azure-identity` | Test client |
| **Foundry User** (or higher) on the Foundry project | Create agents, toolboxes and connections |
| Owner of the MCP API app registration, or Application/Cloud Application Administrator | Manage the API app |
| Privileged Role Administrator or Global Administrator (or equivalent) | Create delegated permission grants and admin consent |
| APIM MCP server with [../policies/secured-mcp.policy.xml](../policies/secured-mcp.policy.xml) | Accepts `scp=tools.read` (users) or `roles=Tools.Read.All` (apps); see [../README.md](../README.md) |

Put your values in `obo-env.local.sh` once (gitignored), then load the shared variables once per shell, from this
folder, and render the request payloads:

```bash
cd obo-poc/1-obo
cp obo-env.local.example.sh obo-env.local.sh   # first time only; fill in your values
source ./obo-env.sh
render_payloads                                 # conn/toolbox/agent/blueprint-permissions.json -> *.local.json (envsubst)
```

The tracked payload files keep `${VAR}` placeholders. `render_payloads` fills them from your variables into
gitignored `*.local.json` copies (without `envsubst`, copy each file to `<name>.local.json` and edit it by hand). Some
values (agent identity, blueprint, client app) are only known after steps 2 and 4: update `obo-env.local.sh`,
`source ./obo-env.sh` and run `render_payloads` again before steps 5–10.

`obo-env.sh` sets `MSYS_NO_PATHCONV=1`, so Git Bash on Windows doesn't rewrite arguments that start with `/`. Every `az rest` call to the Foundry data plane needs `--resource https://ai.azure.com` (`$FOUNDRY_RESOURCE`). Calls to ARM and Microsoft Graph pick the right token automatically.

---

## 5. Setup, step by step

### Step 1 – API app registration

Check the current configuration:

```bash
az ad app show --id "$API_APP_ID" \
  --query "{uris:identifierUris, tokenVersion:api.requestedAccessTokenVersion, scopes:api.oauth2PermissionScopes[].value}"
```

Set the Application ID URI and v2 access tokens:

```bash
az ad app update --id "$API_APP_ID" --identifier-uris "$APIM_MCP_URL"

az rest --method patch \
  --url "https://graph.microsoft.com/v1.0/applications(appId='${API_APP_ID}')" \
  --headers "Content-Type=application/json" \
  --body '{"api":{"requestedAccessTokenVersion":2}}'
```

For a **new** app only, create the `tools.read` scope. This PATCH replaces the app's whole scope list:

```bash
SCOPE_ID=$(python -c "import uuid; print(uuid.uuid4())")
az rest --method patch \
  --url "https://graph.microsoft.com/v1.0/applications(appId='${API_APP_ID}')" \
  --headers "Content-Type=application/json" \
  --body "{\"api\":{\"requestedAccessTokenVersion\":2,\"oauth2PermissionScopes\":[{\"id\":\"${SCOPE_ID}\",\"value\":\"tools.read\",\"type\":\"Admin\",\"isEnabled\":true,\"adminConsentDisplayName\":\"Read Learn MCP tools\",\"adminConsentDescription\":\"Call the Learn MCP server through APIM on behalf of the signed-in user.\"}]}}"
```

The scope on the `$OBO_CONNECTION_NAME` connection (step 7) must start with exactly this Application ID URI. A mismatch fails the OBO exchange with `AADSTS500011`.

### Step 2 – Create the prompt agent

```bash
az rest --method post \
  --url "${PROJ}/agents?api-version=v1" \
  --resource "$FOUNDRY_RESOURCE" \
  --body "{\"name\":\"${AGENT_NAME}\",\"definition\":{\"kind\":\"prompt\",\"model\":\"gpt-5.2\",\"instructions\":\"Use the Microsoft Learn tools to answer Microsoft and Azure questions. Always cite the Learn URL.\"}}"

az rest --method get \
  --url "${PROJ}/agents/${AGENT_NAME}?api-version=v1" \
  --resource "$FOUNDRY_RESOURCE" \
  --query "{agentIdentity:instance_identity.principal_id, blueprintClientId:blueprint.client_id, blueprintName:blueprint_reference.blueprint_id}"
```

Put the three values into `AGENT_IDENTITY_ID`, `BLUEPRINT_CLIENT_ID` and `BLUEPRINT_NAME` in `obo-env.local.sh`, then `source ./obo-env.sh` again.

### Step 3 – Accept blueprint tokens on the agent endpoint

Updating `authorization_schemes` replaces the whole list. Keep `AzureRbac` so the portal and Playground continue to work.

```bash
az rest --method patch \
  --url "${PROJ}/agents/${AGENT_NAME}?api-version=v1" \
  --resource "$FOUNDRY_RESOURCE" \
  --headers "Content-Type=application/merge-patch+json" \
  --body @scheme.json

az rest --method get \
  --url "${PROJ}/agents/${AGENT_NAME}?api-version=v1" \
  --resource "$FOUNDRY_RESOURCE" \
  --query "agent_endpoint.authorization_schemes[].type"
```

[scheme.json](./scheme.json):
```json
{
  "agent_endpoint": {
    "authorization_schemes": [
      { "type": "AzureRbac",      "isolation_key_source": { "kind": "Entra" } },
      { "type": "AgentBlueprint", "isolation_key_source": { "kind": "Entra" } }
    ]
  }
}
```

With no `token_validation_rules`, Foundry accepts tokens whose audience is the blueprint, from this tenant, with `scp=access_agent`. Any user in the tenant, including guests, can call the agent; to restrict callers, add `token_validation_rules.allowed_principals`.

### Step 4 – Test client app registration

```bash
CLIENT_APP_ID=$(az ad app create \
  --display-name "$CLIENT_APP_NAME" \
  --sign-in-audience AzureADMyOrg \
  --public-client-redirect-uris http://localhost \
  --query appId -o tsv)
az ad sp create --id "$CLIENT_APP_ID"

ACCESS_AGENT_ID=$(az ad sp show --id "$BLUEPRINT_CLIENT_ID" \
  --query "oauth2PermissionScopes[?value=='access_agent'].id | [0]" -o tsv)

az ad app permission add --id "$CLIENT_APP_ID" \
  --api "$BLUEPRINT_CLIENT_ID" --api-permissions "${ACCESS_AGENT_ID}=Scope"
az ad app permission admin-consent --id "$CLIENT_APP_ID"
```

Put the new client ID into `CLIENT_APP_ID` in `obo-env.local.sh` and `source ./obo-env.sh` again; [obo_client_test.py](./obo_client_test.py) reads it from the environment.

### Step 5 – Declare downstream permissions on the blueprint

The blueprint must **list** every downstream API the agent identity will request on the user's behalf. Without this, consent fails with **AADSTS650057** ("resource is not listed in the requested permissions"). This step declares the permissions only; it grants nothing.

```bash
az rest --method patch \
  --url "${PROJ}/managedAgentIdentityBlueprints/${BLUEPRINT_NAME}?api-version=2025-05-01" \
  --resource "$FOUNDRY_RESOURCE" \
  --body @blueprint-permissions.local.json
```

[blueprint-permissions.json](./blueprint-permissions.json) declares Azure ML Services `user_impersonation` (toolbox hop) and the MCP API app's `tools.read` (`${API_APP_ID}`, `${TOOLS_READ_SCOPE_ID}`, APIM hop), and makes both inheritable. Verify in Graph:

```bash
az rest --method get \
  --url "https://graph.microsoft.com/beta/applications?\$filter=appId eq '${BLUEPRINT_CLIENT_ID}'&\$select=requiredResourceAccess" \
  --query "value[0].requiredResourceAccess[].resourceAppId" -o tsv

az rest --method get \
  --url "https://graph.microsoft.com/beta/applications/microsoft.graph.agentIdentityBlueprint/${BLUEPRINT_CLIENT_ID}/inheritablePermissions" \
  --query "value[].{resource:resourceAppId,kind:inheritableScopes.kind}" -o table
```

Optional: pre-authorize the blueprint for `tools.read` on the API app:

```bash
SCOPE_ID=$(az ad app show --id "$API_APP_ID" \
  --query "api.oauth2PermissionScopes[?value=='tools.read'].id | [0]" -o tsv)
az rest --method patch \
  --url "https://graph.microsoft.com/v1.0/applications(appId='${API_APP_ID}')" \
  --headers "Content-Type=application/json" \
  --body "{\"api\":{\"preAuthorizedApplications\":[{\"appId\":\"${BLUEPRINT_CLIENT_ID}\",\"delegatedPermissionIds\":[\"${SCOPE_ID}\"]}]}}"
```

Afterwards, run the step 1 check again to confirm `tools.read` is still listed.

### Step 6 – Grant delegated permissions to the agent identity

Foundry returns a consent link (`oauth_consent_request`), but in this tenant it **didn't save consent**, so both grants were created directly. Microsoft Graph requires the `Content-Type` header.

```bash
# a) APIM hop: agent identity -> MCP API app tools.read (all users)
az rest --method post \
  --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants" \
  --headers "Content-Type=application/json" \
  --body "{\"clientId\":\"${AGENT_IDENTITY_ID}\",\"consentType\":\"AllPrincipals\",\"resourceId\":\"${API_SP_ID}\",\"scope\":\"tools.read\"}"

# b) Toolbox hop: agent identity -> Azure ML Services user_impersonation (one user only)
USER_OID=$(az ad user show --id "admin@contoso.onmicrosoft.com" --query id -o tsv)
az rest --method post \
  --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants" \
  --headers "Content-Type=application/json" \
  --body "{\"clientId\":\"${AGENT_IDENTITY_ID}\",\"consentType\":\"Principal\",\"principalId\":\"${USER_OID}\",\"resourceId\":\"${AZUREML_SP_ID}\",\"scope\":\"user_impersonation\"}"
```

Grant (b) is limited to one user. Repeat it per allowed user, or use `AllPrincipals` for everyone in the tenant. **Users without grant (b) are blocked at the toolbox hop** (see the negative test in section 6).

Verify:

```bash
az rest --method get \
  --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants?\$filter=clientId eq '${AGENT_IDENTITY_ID}'" \
  --query "value[].{resource:resourceId,user:principalId,scope:scope}" -o table
```

### Step 7 – Connection from the toolbox to APIM (`AgentOnBehalfOfUser`)

`azd ai connection create` doesn't offer this auth type, so create it through ARM:

```bash
az rest --method put \
  --url "${ARM}/connections/${OBO_CONNECTION_NAME}?api-version=2025-06-01" \
  --body @conn.local.json \
  --query "properties.{authType:authType,target:target,scopes:scopes}"
```

[conn.json](./conn.json):
```json
{
  "properties": {
    "category": "RemoteTool",
    "target": "${APIM_MCP_URL}",
    "authType": "AgentOnBehalfOfUser",
    "scopes": [ "${APIM_MCP_URL}/tools.read" ],
    "metadata": { "type": "generic_mcp" }
  }
}
```

- `target`: where requests are sent (the APIM gateway).
- `scopes`: the fully qualified delegated scope, which must match the API's Application ID URI.

### Step 8 – Create the toolbox

```bash
TB_VERSION=$(az rest --method post \
  --url "${PROJ}/toolboxes/${TOOLBOX_NAME}/versions?api-version=v1" \
  --resource "$FOUNDRY_RESOURCE" \
  --body @toolbox.local.json \
  --query version -o tsv)
TB_URL="${PROJ}/toolboxes/${TOOLBOX_NAME}/versions/${TB_VERSION}/mcp?api-version=v1"
echo "$TB_URL"
```

[toolbox.json](./toolbox.json) holds one MCP tool, `microsoft_learn`, that points to APIM (`${APIM_MCP_URL}`) and references the `${OBO_CONNECTION_NAME}` connection. The first version becomes the default automatically.

The authentication docs reference connections by full ID (`project.connections.get("<name>").id`). The short connection name also worked in this POC.

### Step 9 – Connection from the agent to the toolbox

```bash
azd ai project set "$PROJ"
azd ai connection create "$TOOLBOX_CONNECTION_NAME" \
  --project-endpoint "$PROJ" \
  --kind remote-tool \
  --target "$TB_URL" \
  --auth-type user-entra-token \
  --audience https://ai.azure.com \
  --metadata type=toolbox_MCP \
  --metadata "toolboxName=${TOOLBOX_NAME}" \
  --metadata "toolboxVersion=${TB_VERSION}"

azd ai connection show "$TOOLBOX_CONNECTION_NAME" --project-endpoint "$PROJ" --output json
```

You can ignore `no active azd environment … run azd init`; it only means this folder isn't an azd project.

### Step 10 – Publish the agent version that uses the toolbox

`server_url` in [agent.json](./agent.json) (`${PROJ}/toolboxes/${TOOLBOX_NAME}/versions/1/mcp?api-version=v1`) must equal the connection target from step 9 **exactly**. Run `render_payloads` again if you changed a value.

```bash
az rest --method post \
  --url "${PROJ}/agents/${AGENT_NAME}/versions?api-version=v1" \
  --resource "$FOUNDRY_RESOURCE" \
  --body @agent.local.json \
  --query "{name:name,version:version}"
```

- Publishing a new version of the **same** agent keeps its identity, blueprint, endpoint schemes and grants. A new agent would get new identities, so steps 3–6 would have to be repeated.
- This POC pins toolbox **version 1** (`/toolboxes/<name>/versions/1/mcp`). The docs recommend the **consumer endpoint** (`/toolboxes/<name>/mcp?api-version=v1`), which always serves the default version. If you switch, change both the connection target and `server_url`.

---

## 6. Test

```bash
python obo_client_test.py                                   # browser sign-in, any account
python obo_client_test.py --user "admin@contoso.onmicrosoft.com"    # pre-fill a specific user
python obo_client_test.py "<previous-response-id>"          # continue after fixing consent
```

### Positive test – user with grant (b)

```text
=== Incoming token claims (sent to the agent)
  "aud": "<blueprint-client-id>",
  "azp": "<client-app-id>",
  "oid": "<user-object-id>",
  "scp": "access_agent"
=== Output items
- mcp_list_tools server=learn_toolbox  tools=3 error=None
- mcp_call server=learn_toolbox microsoft_learn___microsoft_docs_search error=None
- message
=== Answer
... summary ... Learn URL: https://learn.microsoft.com/azure/api-management/validate-azure-ad-token-policy
```

### Negative test – user without grant (b)

```bash
python obo_client_test.py --user "guest_example.com#EXT#@contoso.onmicrosoft.com"
```

| Hop | Result |
|---|---|
| Guest signs in and gets an `access_agent` token | ✅ Pass (`oid=<guest-object-id>`) |
| Agent accepts the blueprint token | ✅ Pass |
| Agent → toolbox | ❌ `oauth_consent_request`, `tools=0`, no answer |
| Toolbox → APIM | Not reached: no gateway entries for the MCP API |

### Verify at APIM

Gateway logs take 2–5 minutes to arrive:

```bash
WS_ID=$(az monitor log-analytics workspace show \
  -g "$RESOURCE_GROUP" -n "$LOG_WORKSPACE" --query customerId -o tsv)

az monitor log-analytics query -w "$WS_ID" -o table --analytics-query "
AzureDiagnostics
| where TimeGenerated > ago(30m)
| where Category == 'GatewayLogs' and apiId_s == '${MCP_API_NAME}'
| project TimeGenerated, method_s, responseCode_d, backendResponseCode_d, lastError_source_s, lastError_reason_s
| order by TimeGenerated desc"
```

A successful run shows each MCP session as `POST` 200 (initialize), `GET` 405, `POST` 202 (initialized), `POST` 200 (tools/list and tools/call), and `DELETE` 405. The 405s are expected: Learn doesn't support stream opening or session close.

---

## 7. Troubleshooting (all seen during this POC)

| Symptom | Cause | Fix |
|---|---|---|
| `Saved AB-scoped user token was not found` (404 from `getAgenticIdentityOBOToken`) | Agent called with a Foundry token (Playground or `https://ai.azure.com/.default`), so there's no user token issued for the blueprint | Call the agent with a token for `api://<blueprint-client-id>/access_agent` (section 6) |
| `oauth_consent_request` for `scope=https://ai.azure.com/.default` | No Azure ML Services grant for this user | Step 6 grant (b) for the user |
| Consent page fails with **AADSTS650057** | Blueprint `requiredResourceAccess` doesn't list the resource | Step 5 |
| Consent page completes but nothing is saved | Interactive consent didn't persist for the agent identity | Create the grant directly (step 6) |
| **AADSTS500011** during OBO | Connection scope doesn't match the API's Application ID URI | Fix `scopes` in [conn.json](./conn.json), rerun step 7 |
| 401 from APIM with `validate-azure-ad-token` | Token audience or tenant mismatch | Check the policy audiences (`<api-app-id>` / Application ID URI) |
| 403 `insufficient_scope` from APIM | Token lacks `tools.read` | Check grant (a) and the connection scope |
| `az rest` → `A non-empty request body is required` | Body file not read | Run from this folder and use `--body @file.json` |
| Graph: `Write requests must contain the Content-Type header` | Missing header | Add `--headers "Content-Type=application/json"` |
| Git Bash: `/subscriptions/...` turns into `C:/Program Files/Git/subscriptions/...` | MSYS path conversion | `export MSYS_NO_PATHCONV=1` (set by `obo-env.sh`) |
| `azd`: `no Foundry project endpoint resolved` | No active project | `azd ai project set "$PROJ"` or `--project-endpoint "$PROJ"` |
| Python: `"redirect_uri" must be a URL with port number` | `azure-identity` rejects `http://localhost` without a port | Omit `redirect_uri` (a random localhost port is used, which matches the `http://localhost` registration) |
| HTTP 400 `previous_response_id: Expected string, got Null` | Field sent as null | Only send it when continuing a response (fixed in the script) |

---

## 8. Security notes

- **Least privilege**: grant (b) (Azure ML Services `user_impersonation`) is per user. It lets the agent identity act as that user against Foundry, so grant it only to users who should use the agent.
- **Who can call the agent**: the default `AgentBlueprint` rules accept any user in the tenant, including guests. Restrict with `token_validation_rules.allowed_principals`, or require user assignment on the test client app. With OAuth identity passthrough (`oauth2`), the toolbox docs require at least **Foundry Agent Consumer** on the project for each user.
- **Same tenant only**: the user's tenant must match the Foundry project's tenant; cross-tenant token exchange isn't supported.
- **No token leaves Azure**: APIM deletes the `Authorization` header before calling the public Learn backend.
- **Audit trail**: T3 carries both the user (`oid`) and the agent (`azp`). APIM can log both with the `<trace>` snippet in [../README.md](../README.md), and Entra sign-in logs record each exchange.
- **Foundry User role for the agent identity**: the toolbox docs list it for prompt agents. It wasn't assigned in this POC and the flow still worked; add it if the toolbox call returns 401/403.
- The test client prints decoded token claims only, never the token.

---

## 9. Cleanup

```bash
# Delegated grants held by the agent identity
az rest --method get \
  --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants?\$filter=clientId eq '${AGENT_IDENTITY_ID}'" \
  --query "value[].id" -o tsv
az rest --method delete --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants/<grant-id>"

# Connections
azd ai connection delete "$TOOLBOX_CONNECTION_NAME" --project-endpoint "$PROJ" --force
az rest --method delete --url "${ARM}/connections/${OBO_CONNECTION_NAME}?api-version=2025-06-01"

# Toolbox and agent
az rest --method delete --url "${PROJ}/toolboxes/${TOOLBOX_NAME}?api-version=v1" --resource "$FOUNDRY_RESOURCE"
az rest --method delete --url "${PROJ}/agents/${AGENT_NAME}?api-version=v1" --resource "$FOUNDRY_RESOURCE"

# Test client app
az ad app delete --id "$CLIENT_APP_ID"
```

Deleting the agent removes its agent identity and managed blueprint.

---

## 10. Diagram source

Rendered with `mmdc -i obo_toolbox_flow.mmd -o obo_toolbox_flow.png -b white -s 2 --size 1784`.

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Client as Test client<br/>client app (client-app-id)
    participant Entra as Microsoft Entra ID<br/>your tenant
    participant Agent as Foundry prompt agent<br/>agent-name<br/>agent identity agent-identity-id
    participant Toolbox as Foundry toolbox<br/>toolbox-name v1
    participant APIM as APIM gateway<br/>MCP API (JWT policy)
    participant Learn as Microsoft Learn MCP

    User->>Client: Run obo_client_test.py
    Client->>Entra: Interactive sign-in<br/>scope api://blueprint-client-id/access_agent
    Entra-->>Client: Token T1<br/>aud=blueprint-client-id, scp=access_agent<br/>oid=user, azp=client-app-id
    Client->>Agent: POST /agents/agent-name/endpoint/protocols/openai/responses<br/>Authorization: Bearer T1
    Note over Agent: AgentBlueprint scheme validates T1<br/>(audience, tenant, scp access_agent)<br/>and keeps it for on-behalf-of exchanges

    Agent->>Agent: Model decides to use the learn_toolbox MCP tool

    rect rgb(235,245,255)
    Note over Agent,Entra: Hop 1 - agent-to-toolbox connection (UserEntraToken, audience ai.azure.com)
    Agent->>Entra: OBO exchange as agent identity, using T1<br/>resource https://ai.azure.com
    Note over Entra: Needs delegated grant<br/>agent identity -> Azure ML Services user_impersonation<br/>(blueprint must list it in requiredResourceAccess)
    Entra-->>Agent: Token T2<br/>aud=https://ai.azure.com, oid=user
    Agent->>Toolbox: MCP tools/list and tools/call<br/>Authorization: Bearer T2
    end

    rect rgb(240,255,240)
    Note over Toolbox,Entra: Hop 2 - toolbox-to-APIM connection (AgentOnBehalfOfUser)
    Toolbox->>Entra: OBO exchange as agent identity<br/>scope api-app-id-uri/tools.read
    Note over Entra: Needs delegated grant<br/>agent identity -> MCP API app tools.read
    Entra-->>Toolbox: Token T3<br/>aud=api-app-id, scp=tools.read<br/>oid=user, azp=agent identity
    Toolbox->>APIM: POST /learn-mcp/api/mcp<br/>Authorization: Bearer T3
    end

    Note over APIM: validate-azure-ad-token (tenant, audience api-app-id)<br/>scp contains tools.read -> authorized<br/>delete Authorization header
    APIM->>Learn: Forward MCP request without caller token
    Learn-->>APIM: Tool results
    APIM-->>Toolbox: 200 tool results
    Toolbox-->>Agent: Tool results
    Agent-->>Client: Final answer with Learn URL
    Client-->>User: Print answer and output items
```

## References

- [Toolbox authentication in Microsoft Foundry](https://learn.microsoft.com/azure/foundry/agents/how-to/tools/tool-authentication)
- [Configure user delegation for tools in Microsoft Foundry](https://learn.microsoft.com/azure/foundry/agents/how-to/configure-user-delegation)
- [User delegation for tools (concepts)](https://learn.microsoft.com/azure/foundry/agents/concepts/user-delegation)
- [Configure agent endpoint authorization](https://learn.microsoft.com/azure/foundry/agents/how-to/configure-agent-endpoint-authorization)
- [Create and manage a toolbox in Foundry](https://learn.microsoft.com/azure/foundry/agents/how-to/tools/toolbox)
- [Connect agents to MCP servers](https://learn.microsoft.com/azure/foundry/agents/how-to/tools/model-context-protocol)
- [validate-azure-ad-token policy](https://learn.microsoft.com/azure/api-management/validate-azure-ad-token-policy)
