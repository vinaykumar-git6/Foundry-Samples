# obo-poc-sa: browse Azure Storage as yourself, through a Foundry agent (on-behalf-of)

A small proof of concept. You sign in to a **browser UI** with the same Microsoft account you use in the
Azure Portal and run read-only storage operations. A **Foundry prompt agent** calls **Azure MCP Server**,
published through **Azure API Management (APIM)**, on your behalf, which calls Azure on your behalf. Every hop
carries **your** identity (OAuth 2.0 on-behalf-of), so you only ever see what your own Azure RBAC allows.

Neither the agent nor the MCP server has any Azure role. No app has a client secret.

> `AgentOnBehalfOfUser` connections and the agent endpoint's `AgentBlueprint` scheme are **preview** features.

| Document | Contents |
|---|---|
| **This README** | What it is, setup order, running the app, troubleshooting |
| [ENTRA-SETUP.md](ENTRA-SETUP.md) | **Step-by-step Entra guide**: identities, roles needed, what each script changes in Entra, portal equivalents, verification |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Token flow, trust boundaries, network path |

---

## 1. How it works

```mermaid
flowchart LR
    U["You<br/>(browser UI)"] -->|"T1: access_agent"| A["Foundry agent<br/>#lt;agent-name#gt;"]
    A -->|"T2: OBO by agent identity<br/>Mcp.Tools.ReadWrite"| G["API Management<br/>#lt;apim-name#gt;<br/>MCP server /#lt;apim-api-name#gt;"]
    G -->|"T2 passed through<br/>(only APIM's IP is allowed)"| M["Azure MCP Server<br/>(Container Apps, read-only)"]
    M -->|"T3: OBO<br/>user_impersonation"| ARM["Azure Resource Manager<br/>list accounts"]
    M -->|"T4: OBO via private endpoint<br/>user_impersonation"| ST["Azure Storage<br/>list containers"]
```

1. You sign in to the browser UI and get **T1** for the agent; the local proxy forwards it to the Foundry agent.
2. When the model calls a storage tool, the **agent identity** exchanges T1 for **T2** (audience: the MCP server
   app) and calls the MCP server's **APIM URL** `<apim-gateway-url>/<apim-api-name>`.
3. **APIM** validates T2 before anything reaches the server: tenant, audience, scope `Mcp.Tools.ReadWrite`, and
   that the caller is this agent identity. It applies a per-user rate limit, then forwards the request **with the
   same `Authorization` header** to the Container App (the APIM backend). Policy: [apim/mcp-policy.xml](apim/mcp-policy.xml).
4. The **Container App** only accepts traffic from APIM's IP, so the gateway can't be bypassed. Azure MCP Server
   validates T2 again and exchanges it for **T3/T4** to call ARM and Storage as you.

| Hop | Token holder | Token | Mechanism |
|---|---|---|---|
| T1 · you → agent | Client app `<client-app-name>` (public client) | `aud` = agent blueprint, `scp=access_agent`, your `oid` | MSAL sign-in (auth code + PKCE) |
| T2 · agent → APIM → MCP server | Agent identity | `aud` = MCP server app, `scp=Mcp.Tools.ReadWrite`, `azp` = agent identity, your `oid` | Foundry connection `authType: AgentOnBehalfOfUser`; validated by APIM, passed through unchanged |
| T3/T4 · MCP server → Azure | MCP server app (federated managed identity) | `aud` = ARM / Storage, your `oid` | `--outgoing-auth-strategy UseOnBehalfOf` |

What APIM adds: one governed entry point (token validation at the edge, per-user rate limit, gateway logs,
MCP protected-resource metadata at `…/<apim-api-name>/.well-known/oauth-protected-resource`) while the
on-behalf-of chain stays end-to-end — APIM never swaps or strips the user's token.

---

## 2. Setup order

All scripts are idempotent PowerShell 7 scripts. First copy [config.local.example.ps1](config.local.example.ps1)
to `config.local.ps1` (gitignored) and fill in your values; [config.ps1](config.ps1) loads it. This includes the
existing Foundry project and APIM instance (`$ApimResourceGroup`, `$ApimName`; it must be a tier that supports
MCP servers — Developer, Basic, Standard, Premium or a v2 tier) and the names of the objects the scripts create. IDs (no secrets) are saved to `.obo-sa-state.json`.

| Step | Script | Who | What it does |
|---|---|---|---|
| 1 | [1-deploy-mcp-server.ps1](1-deploy-mcp-server.ps1) | Azure engineer | MCP server app registration; Container App in a VNet (ingress: APIM only); **publishes it in APIM** (backend, MCP server API, policy); Blob private endpoint; demo storage; your Storage Blob Data Reader role |
| 2 | [2-setup-agent.ps1](2-setup-agent.ps1) | Foundry developer | Foundry agent (+ agent identity), client app `<client-app-name>`, APIM policy pinned to the agent identity, OBO connection **to the APIM URL**, agent version |
| 3 | [3-grant-consent.ps1](3-grant-consent.ps1) | **Entra admin** (Cloud Application Administrator is enough) | Three delegated admin consents |
| 4 | [4-setup-web.ps1](4-setup-web.ps1) | Owner of the client app | SPA redirect URI for the browser UI |
| 5 | [5-connect-storage.ps1](5-connect-storage.ps1) | Azure engineer (optional) | Private endpoint for each additional storage account |

```powershell
az login --tenant <tenant-id>; azd auth login --tenant-id <tenant-id>
./1-deploy-mcp-server.ps1
./2-setup-agent.ps1
./3-grant-consent.ps1        # or hand to your Entra admin, see ENTRA-SETUP.md
./4-setup-web.ps1
```

Global Administrator is **not** required. See [ENTRA-SETUP.md](ENTRA-SETUP.md) for the roles per step,
the exact Entra changes, how to do each step in the portal, and how to verify.

---

## 3. Run the browser UI

Requires Python 3.10+, Node.js 22.12+ and steps 1–4.

```powershell
uv venv .venv; uv pip install --python .venv\Scripts\python.exe -r requirements.txt   # first time
npm install; npm run build                                                             # first time / after UI changes
.\.venv\Scripts\python.exe webapp.py
```

Open **http://localhost:8765** → **Sign in with Microsoft** → pick your Azure Portal account (your existing
browser session can provide single sign-on; the portal's own token is never reused).

| Operation | Input | MCP tools used |
|---|---|---|
| List accounts | – | `storage_account_get` |
| List containers | Storage account name | `storage_blob_container_get` |
| Inspect account | Storage account name | both |

- Read-only: no uploads, downloads or deletes.
- The local server only listens on `127.0.0.1` and forwards your token unchanged. It never uses your
  `az login` identity, keys or a service account.
- Tokens are held in browser memory only; reloading the page signs you out of the app (not the portal).
- Results without a successful MCP tool call, or with consent/tool errors, are flagged **Needs attention**.
- Other port: `./4-setup-web.ps1 -Port 8766` and `webapp.py --port 8766`.

**Command-line alternative:** `.\.venv\Scripts\python.exe client.py` signs in through the browser,
prints your token claims (never the token) and the agent's tool calls.

The **Foundry Playground can't test this**: it calls the agent with a Foundry token, so there is no user
token for the agent identity to exchange (`tool_user_error`).

---

## 4. Networking

```mermaid
flowchart LR
    A["Foundry agent"] -->|"HTTPS + T2"| G["APIM gateway<br/>#lt;apim-gateway-url#gt;/#lt;apim-api-name#gt;<br/>(validates T2)"]
    X["Anyone else"] -.->|"403 (IP restriction)"| M
    G -->|"HTTPS from #lt;apim-outbound-ip#gt; + T2"| M["Container App #lt;aca-name#gt;-pe<br/>(ingress allows APIM IP only)"]
    M -->|"ARM (public)"| ARM["Azure Resource Manager"]
    M -->|"privatelink DNS"| PE["Blob private endpoint"] --> SA["Storage account<br/>(public access disabled)"]
```

- **Inbound:** the only public entry point is the APIM MCP server. The Container App's ingress has an IP allow
  rule for APIM's outbound IP (`MCP_INGRESS_ALLOWED_IPS`, set by step 1 from the APIM instance); direct calls get
  **403**. If APIM's IP ever changes (classic tiers keep it unless the instance is redeployed/moved), re-run step 1.

The tenant's **MCAPSGov** policy `StorageAccount_PublicNetwork_Modify` forces `publicNetworkAccess=Disabled`
on every storage account. So:

- The MCP server runs in a VNet-integrated Container Apps environment (`<aca-name>-vnet-env`) and reaches
  Blob storage through a **private endpoint** (`privatelink.blob.core.windows.net`).
- Azure MCP Server blocks private IP destinations by default, so it starts with
  `--dangerously-disable-ssrf-protections-by-namespace storage` (storage tools only).
- Listing **accounts** goes to Azure Resource Manager and works everywhere. Listing **containers** needs a
  private endpoint for that account: `./5-connect-storage.ps1 -StorageAccountId <resource id>`.

Details: [ARCHITECTURE.md § Network path](ARCHITECTURE.md#network-path-to-storage).

---

## 5. What gets created

| Object | Step | Azure roles |
|---|---|---|
| Resource group `<resource-group>` (`$Location`) | 1 | – |
| Container App `<aca-name>-pe` (Azure MCP Server `3.0.0`, pinned by digest, `--namespace storage --read-only`) in environment `<aca-name>-vnet-env`; ingress allows only APIM's IP | 1 | – |
| In existing APIM `<apim-name>` (rg `<apim-resource-group>`): backend `<apim-backend-name>`, MCP server API `<apim-api-name>` (path `/<apim-api-name>`, no subscription key) + policy [apim/mcp-policy.xml](apim/mcp-policy.xml). Nothing else in the APIM instance is changed | 1, 2 | – |
| VNet `<aca-name>-vnet`, private DNS zone, private endpoint `pe-<account>-blob` | 1, 5 | – |
| Managed identity `<aca-name>-storage-managed-identity` (federated credential of the server app) | 1 | **None** |
| Application Insights + Log Analytics | 1 | – |
| Demo storage `<storage-prefix>…` (containers `invoices`, `contracts`, shared-key access disabled) + your **Storage Blob Data Reader** | 1 | – |
| App registrations `<mcp-server-app-name>`, `<template-client-app-name>` (template, unused) | 1 | n/a |
| Foundry agent `<agent-name>` + agent identity + agent blueprint; connection `<connection-name>` | 2 | **None** |
| App registration `<client-app-name>` | 2, 4 | n/a |
| Three tenant-wide delegated consents | 3 | n/a |

---

## 6. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| UI sign-in `AADSTS50011` / `AADSTS9002326` | Redirect missing or not on the SPA platform | `./4-setup-web.ps1` (port must match) |
| UI: "sign-in window timed out" | Login popup not completed / blocked | Allow popups for localhost; finish login in the popup (use Edge/Chrome if an embedded browser hides it) |
| `oauth_consent_request` in tool activity | Grant a or b missing | Step 3 |
| MCP error `IDW10502 … MsalUiRequiredException` | Grant c missing | Step 3 |
| Graph `403 Authorization_RequestDenied` in step 3 | No consent-capable role active | Activate Cloud Application Administrator (PIM), `az login` again |
| Agent call HTTP 400 `tool_user_error` | Called with a Foundry token (Playground, `az` token) | Use the UI or `client.py` |
| Tool activity / APIM log: **401** from `…/<apim-api-name>` | APIM rejected T2 (wrong audience/scope, or caller isn't the agent identity — e.g. agent recreated) | Re-run step 2 (re-pins the policy to the current agent identity) |
| Tool activity: **429** | APIM per-user rate limit (`$ApimCallsPerMinutePerUser`, default 60/min) | Wait a minute or raise the value in [config.ps1](config.ps1), re-run step 1 |
| Tool activity: **403** `Forbidden` / APIM backend error | Container App ingress doesn't allow APIM's current IP | Re-run step 1 (it reads APIM's IP and updates the allow rule) |
| Step 1: `UnicodeEncodeError … '\ufeff'` from `az rest` | APIM returns policy JSON with a BOM the Azure CLI can't parse | Already handled: the policy is sent with `Invoke-RestMethod`; don't switch it back to `az rest` |
| Step 1 smoke test: APIM URL returns 404 | A new APIM API takes up to a minute to go live | The script retries for 3 minutes; re-run if it still fails |
| `AADSTS500011` during the exchange | Connection scope doesn't match `api://<server-app-id>` | Re-run step 2 |
| Containers: `AuthorizationPermissionMismatch` | No data-plane role (Owner/Contributor isn't enough) | Assign **Storage Blob Data Reader**; wait a few minutes |
| Containers: **403 `AuthorizationFailure`** | Public network access disabled, no private endpoint | `./5-connect-storage.ps1 -StorageAccountId <id>`; don't re-enable public access (policy reverts it) |
| Containers: **`AntiSSRFException` … not allowed per policy** | MCP server blocks private IPs | Keep `privateEndpointNamespaces: ['storage']` in [main.bicep](mcp-server/infra/main.bicep); re-run step 1 |
| PowerShell: `… was unexpected at this time` | `az.cmd` mis-parses `(`, `{`, `[` in arguments | Avoid parentheses in `--query`/URLs, or filter with `ConvertFrom-Json` |

---

## 7. Development

```powershell
npm test                                                  # browser logic tests
npm run build                                             # builds web/dist (served by webapp.py)
.\.venv\Scripts\python.exe -m unittest -v test_webapp     # proxy + HTTP contract tests
```

| Path | Purpose |
|---|---|
| [web/](web/) | Browser UI (MSAL sign-in, operations) |
| [webapp.py](webapp.py) | Loopback static server and token-forwarding proxy |
| [client.py](client.py) | Command-line client |
| [apim/mcp-policy.xml](apim/mcp-policy.xml) | APIM policy for the MCP server (token validation, agent-identity pin, rate limit); placeholders filled by `Publish-ApimMcpServer` in [config.ps1](config.ps1) |
| [simulation/index.html](simulation/index.html) | Self-contained animated walkthrough of the token flow (open in a browser; no real tokens). Two modes: **user delegation (OBO)** — what's deployed, happy path + 4 failure scenarios — and **agent identity (app-only)** for comparison, where the user's token stops at the agent and Azure sees service identities |
| [simulation/playground.html](simulation/playground.html) | Additional offline, Gateway Labs-style request playground. Select a storage operation and scenario, play or step through the architecture, inspect synthetic T1–T4 claims, and explore consent, APIM, private-endpoint and RBAC failures. The original simulation above is unchanged |
| [mcp-server/](mcp-server/README.md) | Copy of Microsoft's `azmcp-obo-template` (azd + Bicep) with documented changes |
| [cleanup.ps1](cleanup.ps1) | Removes everything |

---

### Offline request playground

Open [simulation/playground.html](simulation/playground.html) directly in a browser; no build, server,
credentials or Azure connection is required. Choose **List containers**, **List accounts**, or
**Inspect account**, then use Play, Next, the arrow keys, or the clickable trace. Space plays/pauses;
R resets when focus is outside a control. Components and token cards are independently inspectable.
Light/dark themes and reduced-motion preferences are supported.

All identities, records, claims and counters are synthetic. Failures are shown at the boundary that
enforces them; a downstream HTTP status is not necessarily the outer MCP response status. The
private-endpoint scenario only applies to operations that use Blob storage. This page does not
decode tokens, validate JWTs, authenticate users, or verify a deployment.

Run the playground's focused model tests with `node --test simulation\tests\playground.test.mjs`;
`npm test` includes them alongside the existing browser-logic tests.

### 🙏 Built On + Thanks

- **Pattern inspiration:** [Azure AI Gateway Labs / How Azure AI Gateway works](https://azure.github.io/aigateway/labs/00-how-ai-gateway-works/)
  inspired the scenario-driven request walkthrough. The local [AFG playground](../afg-customer-mcp/simulation/index.html)
  provides the companion interaction reference. The new playground has original code and OBO-specific
  content, not copied lab source or a deployment of the reference gateway product. See [NOTICE.md](NOTICE.md).

---

## 8. Security notes

- **Your access only.** No service identity has Azure roles; Azure RBAC on each resource decides.
- **Read-only.** MCP server `--read-only`, only the `storage` namespace, agent allowed two tools.
- **No secrets.** Public client, Foundry-managed agent identity, federated credential for the MCP server.
- **Who can call it.** Any user in the tenant (including guests) can sign in today. Restrict with
  *Assignment required* on the client app — see [ENTRA-SETUP.md § Optional hardening](ENTRA-SETUP.md#6-optional-hardening).
- **Network.** The only inbound path is the APIM MCP server, which rejects calls without a valid Entra user
  token for the MCP server app from the agent identity (401). The Container App ingress accepts only APIM's
  IP (403 otherwise), and the server validates the token again. Egress to
  Blob goes through private endpoints; the SSRF override applies only to the storage tools, and the VNet
  holds nothing but Blob private endpoints — don't add other workloads to it.
- **Gateway, not a token broker.** APIM forwards the user's token unchanged; it never holds credentials,
  so it can't widen anyone's access. Don't enable response-body logging for this API (it breaks MCP streaming).
- Same tenant only: cross-tenant token exchange isn't supported.

---

## 9. Cleanup

```powershell
./cleanup.ps1    # asks for confirmation
```

Deletes the agent (with its agent identity, blueprint and grants), the connection, the client app, the
APIM MCP server API and its backend, the resource group (`azd down --purge`), both template
app registrations and the local state file. The Foundry project, model deployment and the APIM instance
itself aren't touched.

---

## 10. Verified (2026-11-11, tenant `contoso.onmicrosoft.com`)

| Check | Result |
|---|---|
| UI → List containers on the demo account | ✅ results returned; MCP log `storage_blob_container_get … IsError = False` |
| Entra non-interactive sign-ins for the user | ✅ agent identity → MCP server; MCP server → Azure Storage / ARM; all success |
| Consents a, b, c | ✅ `AllPrincipals`, read back from Graph |
| SPA redirect; secrets on any app | ✅ present, re-run makes no change; 0 secrets |
| Azure roles on agent identity / MCP managed identity | ✅ none |
| Private endpoint | ✅ Approved; DNS → `10.60.1.4`; anonymous MCP call → 401 (direct, before APIM hosting) |
| Tests | ✅ 6 JS + 11 Python tests; production build |

### APIM hosting (2026-12-08)

| Check | Result |
|---|---|
| Steps 1 and 2 against the existing APIM instance | ✅ both green; re-runs make no change (agent "already up to date") |
| Anonymous `POST …/<apim-api-name>` | ✅ 401 from the APIM policy, `WWW-Authenticate` points to the APIM metadata URL |
| Valid Entra token with the wrong audience (ARM) | ✅ 401 at APIM (never reaches the server) |
| `GET …/<apim-api-name>/.well-known/oauth-protected-resource` | ✅ 200, `resource` = APIM URL |
| Direct anonymous call to the Container App | ✅ 403 (ingress allows `<apim-outbound-ip>/32` only) |
| Policy pinned to the agent identity | ✅ `client-application-ids` = `<agent-identity-id>` (matches the client in earlier OBO sign-in logs) |
| Foundry connection / agent tool | ✅ target and `server_url` = APIM URL (agent version 4) |
| **Not yet verified:** live UI run through APIM | Needs an interactive sign-in: run **List containers** in the UI and confirm APIM logs a 200 for the MCP server API |

### Deployed values (not secrets)

The IDs and URLs of a deployment (tenant, MCP server URL, Container App URL, app IDs, agent identity,
blueprint, client app, demo storage account) are written by the scripts to the gitignored
`.obo-sa-state.json`; the names come from your `config.local.ps1`. They are not kept in this repository.
