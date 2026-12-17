# AFG Customer MCP - agent, Entra ID, API Management, Container Apps

A small, secured end-to-end sample of this scenario:

> An **external client application** (its users have **no Microsoft identity**) asks about customers in a web portal.
> A local **Microsoft Agent Framework** agent answers with **gpt-5.4** hosted in **Microsoft Foundry**
> (`<foundry-account>`), and gets the data from an **MCP server published in Azure API Management**
> (`<apim-name>`). API Management exposes a mock **Customer REST API** that runs in **Azure Container Apps** and
> validates JWTs **in its own code**.

All environment values (tenant, existing resources, names of the objects the scripts create) live in the gitignored
`config.local.ps1`: copy [config.local.example.ps1](./config.local.example.ps1) to `config.local.ps1` and fill it in.
Names in angle brackets below (`<apim-name>`, `<client-app-name>`, ...) refer to those values.

```
Web portal (localhost) ─► Agent (Agent Framework) ─► Foundry gpt-5.4
                               │  JWT #1: client app, app-only (client credentials + certificate)
                               ▼
                         APIM MCP server  /<apim-mcp-name>/mcp   (validate-azure-ad-token)
                               │  JWT #2: APIM's own managed identity (authentication-managed-identity)
                               ▼
                         Customer API on Azure Container Apps   (validates JWT #2 in code; ingress = APIM IP only)
```

See [ARCHITECTURE.md](./ARCHITECTURE.md) for diagrams and the full request flow.

## Why no user sign-in

The application is used by people **outside the Microsoft tenant**: they cannot sign in with a Microsoft account, so
the client never shows a Microsoft login page. The **application itself** is the authenticated principal:

* It holds an app registration (`<client-app-name>`) with a **certificate credential** (no client secret).
* It uses the **OAuth 2.0 client credentials** grant (`private_key_jwt` client assertion) to get an **app-only JWT**
  for the MCP server (`scope = api://<MCP app>/.default`).
* The token carries `roles = ["Mcp.Customers.Read"]` (an **application permission** that an admin granted) and
  `azp = <client app ID>`. It has no `scp`, `upn` or user `oid`.

The application authenticates and authorizes its own users with its own identity system. Entra ID only answers one
question: is this the registered, trusted client application?

## What was done in Microsoft Entra ID (the core of the design)

Three app registrations, all single tenant (`AzureADMyOrg`), all issuing **v2.0 access tokens**
(`requestedAccessTokenVersion = 2`). Every grant uses **app roles**: no delegated scopes, no user consent, no user
assignment.

| # | App registration | Represents | Exposes | Granted to |
|---|---|---|---|---|
| 1 | `<api-app-name>` | Backend Customer API (Container App) | App role **`Customers.Read.All`** (`allowedMemberTypes = Application`), App ID URI `api://<appId>` | **API Management's system-assigned managed identity** only |
| 2 | `<mcp-app-name>` | MCP server in API Management | App role **`Mcp.Customers.Read`** (`Application`), App ID URI `api://<appId>` | The client app `<client-app-name>` only |
| 3 | `<client-app-name>` | External client application (agent + portal, SoapUI) | Nothing. It is a confidential client with a **certificate** credential | `Mcp.Customers.Read` on #2; `Cognitive Services OpenAI User` (Azure RBAC) on the Foundry account |

Step by step (all in [setup.ps1](./setup.ps1), idempotent, through Microsoft Graph / Azure CLI):

1. **Customer API app (#1).** Created the app and its service principal. Set `identifierUris = api://<appId>` and
   defined app role `Customers.Read.All`. Set **`appRoleAssignmentRequired = true`** on its service principal: Entra ID
   then refuses to issue a token for this API to any principal that doesn't hold the role.
2. **APIM managed identity → #1.** Created an **app role assignment** (`POST /servicePrincipals/{api}/appRoleAssignedTo`)
   from APIM's **system-assigned managed identity** to `Customers.Read.All`. This is the admin consent for an
   application permission. APIM is the only principal that can get a token for the Customer API.
3. **MCP server app (#2).** Created the app and service principal, `identifierUris = api://<appId>`, app role
   `Mcp.Customers.Read`, and `appRoleAssignmentRequired = true`.
4. **Client app (#3).** Created as a confidential client (`isFallbackPublicClient = false`, no redirect URIs, so no
   interactive sign-in is possible). Declared the application permission `Mcp.Customers.Read` on #2
   (`requiredResourceAccess`, type `Role`) and **granted admin consent** with an app role assignment from the client's
   service principal to #2.
5. **Certificate credential, no secret.** Generated an RSA-2048 self-signed certificate (`CN=<client-app-name>`,
   12 months) **inside Azure Key Vault** (`<kv-prefix>-<suffix>`, RBAC mode). Uploaded only its **public part** to the
   client app (`az ad app credential reset --keyvault … --append`). The private key is created in Key Vault.
6. **Foundry access for the client app.** Azure RBAC `Cognitive Services OpenAI User` on `<foundry-account>`, so
   the agent calls gpt-5.4 with the same application identity (Entra token, local auth is disabled on the account).
7. **Your operator account** gets nothing at runtime. It only runs setup: it needs to create app registrations and
   grant app roles (Cloud Application Administrator or Application Administrator + Privileged Role Administrator for
   the grants, or Global Administrator), plus Azure Contributor and User Access Administrator. On the Key Vault it
   gets `Key Vault Certificates Officer` and `Key Vault Secrets User` to create the certificate and load it for the
   local demo.

### Token contract enforced at each hop

| Hop | Token | Must have | Enforced by |
|---|---|---|---|
| Client → APIM MCP server | JWT #1 (client credentials) | `iss` = tenant, `aud` = `<mcp-app-id>` (or `api://` form), `roles` ∋ `Mcp.Customers.Read`, `azp` = `<client-app-id>`, valid signature and lifetime | `validate-azure-ad-token` in [apim/mcp-policy.xml](./apim/mcp-policy.xml) |
| (direct) Client → APIM REST API | JWT #1 | Same rules (the REST API isn't an open side door) | [apim/api-policy.xml](./apim/api-policy.xml) |
| APIM → Container App | JWT #2 (APIM managed identity) | `aud` = `<api-app-id>`, `roles` ∋ `Customers.Read.All`, `azp`/`appid` = APIM's managed identity app ID, RS256 signature from tenant JWKS, issuer and `tid` = tenant, `exp`/`nbf` | **In code**: [customer-api/app/auth.py](./customer-api/app/auth.py) (Container Apps built-in auth is *not* used) |

JWT #1 **never reaches the backend**. The API policy replaces the `Authorization` header with
`authentication-managed-identity resource="api://<Customer API app>"`, so there is no token passthrough.

## Other security controls

* **Network:** the Container App ingress allows only API Management's public IP (`<apim-outbound-ip>/32`). Every other
  caller gets 403 before the code runs. The in-code JWT check is the second layer.
* **APIM:** no subscription keys (identity only), a per-client-app rate limit (60/min), and no
  `context.Response.Body` access (keeps MCP streaming intact). A failed validation returns 401 with `WWW-Authenticate`.
* **Container:** non-root user (UID 10001), slim image built in ACR (cloud build, `--admin-enabled false`). The
  Container App pulls with its **system-assigned identity** (AcrPull), with no registry password.
* **Key Vault:** RBAC authorization, soft delete. It is tagged **`SecurityControl=Ignore`** so the tenant governance
  policy doesn't switch public network access off, and public network access is **Enabled** because the client runs
  outside Azure. Access still requires an Entra token plus an RBAC data-plane role. For production, prefer a private
  endpoint or an IP allow-list.
* **Portal:** binds to `127.0.0.1` only. It rejects foreign `Host` headers and cross-origin POSTs, and sets a strict
  CSP, `X-Frame-Options: DENY` and `nosniff`. Only token *claims* are shown, never the token itself.
* **No secrets anywhere:** the code, `.afg-state.json` (IDs/URLs only) and the SoapUI project hold no secrets. The
  certificate key is held in memory (agent) or in the Windows user store, marked non-exportable (SoapUI).

## Azure resources

| Resource | Name (from `config.local.ps1`) | Notes |
|---|---|---|
| Resource group | `<resource-group>` (`$ResourceGroup`) | Everything created by this project, except the items in shared resources below |
| Key Vault | `<kv-prefix>-<suffix>` (`$KeyVaultNamePrefix` + hash) | Client certificate `<client-cert-name>`; tag `SecurityControl=Ignore` |
| Container Registry | `<acrprefix><suffix>` (`$AcrNamePrefix` + hash) | Image `customer-api:<content hash>` |
| Container Apps env + app | `<container-env-name>`, `<container-app-name>` | In the verified run Sweden Central refused new environments ("high demand"); setup falls back through `$ContainerLocations` |
| APIM (existing) | `<apim-name>` | Added: backend `<apim-backend-name>`, REST API `<apim-rest-api-name>`, MCP server `<apim-mcp-name>` (+ policies) |
| Foundry (existing) | `<foundry-account>` | Added: deployment `gpt-5.4` (2026-03-05, GlobalStandard, 50K TPM) |

MCP endpoint: `https://<apim-name>.azure-api.net/<apim-mcp-name>/mcp`. Tools: `search-customers` and
`get-customer` (generated from the REST API's OpenAPI operations).

## Run it

Prerequisites: PowerShell 7, Azure CLI (`az login --tenant <tenant-id>`), Python 3.11+.
SoapUI 5.9+ is optional.

```powershell
Copy-Item config.local.example.ps1 config.local.ps1   # once; then fill in your values (gitignored)
./setup.ps1                                  # everything, idempotent (about 15 minutes the first time)
./verify.ps1 -Interactive                    # security checks + real MCP call with the app-only token
.venv\Scripts\python agent\app.py            # portal on http://localhost:8780
```

Example questions: *Show me details for customer C1001*, *What loyalty tier is James Carter?*,
*Is Luca Rossi's account active?* The page shows the client token's claims, the answer, and every MCP tool call made
through APIM. The header links to the **[interactive request playground](./simulation/index.html)** (`/simulation`):
an offline, animated walkthrough of the application identities, tool path, and security decisions.

### Interactive request playground

Open [simulation/index.html](./simulation/index.html) directly in a browser, or visit
http://localhost:8780/simulation while the agent portal is running. No Azure connection, credentials, frontend build,
or additional packages are needed.

* **Eight scenarios:** happy path, no token, wrong audience, unassigned client, exhausted request-rate window,
  direct APIM bypass, token passthrough misconfiguration, and APIM missing the backend app role.
* **Playback:** Play/Pause, Previous, Next, Reset, Replay, and 0.5x-4x speed. Select any trace row to jump directly
  to a step. Keyboard shortcuts outside interactive controls: Space, Left/Right arrows, and R.
* **Inspect:** click architecture components, or switch between Request, Tokens, and Checks. The separate identity
  explorer compares the client, APIM managed identity, and Foundry access contracts.
* **Presentation:** responsive layout with a horizontally scrollable architecture on small screens, keyboard
  navigation, reduced-motion support, automatic light/dark mode, and a theme toggle. `?scoutTheme=light` or
  `?scoutTheme=dark` chooses the initial theme.

The happy path demonstrates one `get-customer` call. MCP discovery is compressed; name-based queries in the real
agent may also execute `search-customers` and repeat the protected tool path. The two tool-path tokens are distinct
from the additional Foundry token. Model traffic goes **directly from the agent to Foundry**, not through APIM.

Payloads, timing, counters, and the request trace are illustrative and local to the page. A backend HTTP error may
surface as an MCP protocol/tool error rather than the same outer HTTP status. No deployed telemetry integration
or features of the separate Azure AI Gateway resource are implied.

Focused simulation-model tests use the Node.js built-in runner (Node 18+; Node is needed only for these tests):

```powershell
node --test simulation\tests\simulation.test.mjs
```

How the agent gets its certificate: by default it reads `<client-cert-name>` from Key Vault at start-up (bootstrap
with your Azure CLI identity) and keeps it in memory. On a host outside Azure, set `AFG_CLIENT_CERT_PATH` to a PEM/PFX
file delivered by that platform's secret store. Then no Azure CLI is needed.

## SoapUI: fetch the JWT and call MCP

The tracked template [soapui/AFG-Customer-MCP-JWT-soapui-project.xml](./soapui/AFG-Customer-MCP-JWT-soapui-project.xml)
keeps its project properties empty. Setup writes a filled-in copy, `soapui/AFG-Customer-MCP-JWT-soapui-project.local.xml`
(gitignored; IDs and URLs only), and installs the certificate in `Cert:\CurrentUser\My` (non-exportable key).
**Open the `.local.xml` copy in SoapUI.**

* **Get JWT (client credentials) and call MCP**
  1. *Build client assertion*: a Groovy step signs an RS256 client-assertion JWT (`x5t`, `x5t#S256`, `aud` = token
     endpoint, 5-minute lifetime) with the certificate's key from the Windows store.
  2. *Request token*: `POST https://login.microsoftonline.com/<tenant>/oauth2/v2.0/token` with
     `grant_type=client_credentials`, `scope=api://<MCP app>/.default` and `client_assertion`.
  3. *Decode JWT claims*: logs `aud`, `roles`, `azp`, `iss` and `exp`, asserts the APIM contract, and copies the token
     to the clipboard so you can paste it into https://jwt.ms.
  4. MCP `initialize`, `tools/list` and `tools/call get-customer C1001` through APIM.
* **Security: requests that must be rejected**: no token → 401, forged token → 401, direct call to the Container
  App → 403.

Open the project in SoapUI and run a whole test case, or run it headless:
`& 'C:\Program Files\SmartBear\SoapUI-5.9.1\bin\testrunner.bat' -r soapui\AFG-Customer-MCP-JWT-soapui-project.local.xml`.

## Verified

| Check | Result |
|---|---|
| Unit tests: `customer-api` (JWT validation: signature, issuer v1/v2, audience, tenant, expiry, role, caller, HS256 rejection) | 15 passed |
| Unit tests: `agent` (app-only token flow, config validation, localhost/origin guards, no token leakage) | 17 passed |
| `verify.ps1 -Interactive` (direct Container App 403; MCP and REST without or with a wrong-audience token 401; app-only token → MCP tools → customer C1001) | all passed |
| SoapUI testrunner (2 test cases, 11 assertions) | 0 failed |
| Portal: *Is Luca Rossi's account active?* → `search-customers` → `get-customer` → answer from MCP data | passed |

Not covered here: hosting the agent in Azure (it runs locally by design), private networking for APIM or the
Container App, certificate rotation automation (Key Vault can auto-renew; re-run `setup.ps1` to register the new
public key), and APIM diagnostic logging.

## Clean up

```powershell
./cleanup.ps1               # APIM MCP server, REST API, backend; resource group; client cert in user store;
                            # client app's Foundry role; the three app registrations
./cleanup.ps1 -RemoveModel  # also delete the gpt-5.4 deployment
```

The shared API Management instance and Foundry account are kept.

## Files

| Path | Purpose |
|---|---|
| [config.ps1](./config.ps1) | Generic settings and shared helpers (Graph, ARM, policies, SoapUI properties); loads `config.local.ps1` |
| [config.local.example.ps1](./config.local.example.ps1) | Template for `config.local.ps1` (gitignored): tenant, existing resources, names of created objects |
| [setup.ps1](./setup.ps1) / [verify.ps1](./verify.ps1) / [cleanup.ps1](./cleanup.ps1) | Provision, test and remove |
| [customer-api/](./customer-api) | FastAPI mock API, in-code Entra JWT validation, Dockerfile, tests |
| [apim/](./apim) | MCP server and REST API policy templates |
| [agent/](./agent) | Agent Framework agent, web portal, `mcp_check.py`, tests |
| [soapui/](./soapui) | SoapUI project template (empty properties); setup writes the filled-in `.local.xml` copy |
| [simulation/index.html](./simulation/index.html) | Self-contained request playground: animated architecture, 8 scenarios, token/policy inspectors, trace navigation, and identity explorer |
| [simulation/tests/simulation.test.mjs](./simulation/tests/simulation.test.mjs) | Dependency-free model tests for protected routes, failure boundaries, token isolation, and replay |
| [docs/CUSTOMER-GUIDE-AKS-MCP-APIM.md](./docs/CUSTOMER-GUIDE-AKS-MCP-APIM.md) | Generic customer guide: expose AKS-hosted APIs as MCP servers. Portal steps for Entra ID and APIM, permissions, checklists |

## Built On + Thanks

### Pattern inspiration

The request playground's scenario-driven interaction is inspired by
[Azure AI Gateway Labs - How Azure AI Gateway works](https://azure.github.io/aigateway/labs/00-how-ai-gateway-works/).
The implementation, visual styling, and AFG-specific scenarios are original; no upstream code or content was copied.
See [NOTICE.md](./NOTICE.md) for provenance.
