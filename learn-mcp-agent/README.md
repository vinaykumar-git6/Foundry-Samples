# learn-mcp-agent: ask Microsoft Learn through a JWT-protected MCP server in API Management

A minimal proof of concept. You type a question on a local web page. A **Foundry prompt agent** answers it
using the **Microsoft Learn MCP server** published in **Azure API Management** as a JWT-protected MCP API.
APIM only accepts calls that carry a valid **JWT**, and the agent sends **its own** JWT (its Foundry agent
identity). There is no user delegation and no on-behalf-of.

| Document | Contents |
|---|---|
| **This README** | How it works, setup, running the page, troubleshooting |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Token details, APIM policy, trust boundaries |
| [simulation/index.html](simulation/index.html) | Animated walkthrough of the token flow; open it in a browser (4 scenarios, no real tokens) |

---

## 1. How it works

```mermaid
flowchart LR
    U["You<br/>(web page)"] -->|"question"| P["app.py<br/>localhost:8770"]
    P -->|"your az login token<br/>(may call the agent)"| A["Foundry prompt agent"]
    A -->|"agent identity:<br/>client credentials"| E["Microsoft Entra ID"]
    E -->|"JWT: aud = Learn MCP API<br/>roles = Tools.Read.All"| A
    A -->|"MCP call +<br/>Authorization: Bearer JWT"| G["API Management<br/>MCP API<br/>validates the JWT"]
    G -->|"JWT removed<br/>(public backend)"| L["Microsoft Learn MCP<br/>learn.microsoft.com/api/mcp"]
```

1. You ask a question on the page. [app.py](app.py) calls the agent with **your** `az login` token. That
   token only proves you may **use** the agent (Foundry RBAC); it never reaches the MCP server.
2. The model calls a Learn tool. The project connection (`$ConnectionName`) has
   `authType: AgenticIdentityToken`, so Agent Service gets a **JWT for the agent identity** with
   audience = the Application ID URI of the Learn MCP API app.
3. APIM's policy validates the JWT: signature and issuer (your tenant), expiry, audience, and the
   `Tools.Read.All` app role. No token → **401**; valid token without the role → **403**.
4. APIM **deletes** the `Authorization` header and forwards the call to the public Microsoft Learn MCP server.
5. The answer (with links to Learn) and the list of MCP calls are shown on the page.

| Token | Who holds it | Key claims | Used for |
|---|---|---|---|
| Your Foundry token | You (`AzureCliCredential`) | `aud=https://ai.azure.com`, your `oid` | Calling the agent |
| Agent JWT | Agent identity of `$AgentName` | `aud=<mcp-app-id>`, `roles=Tools.Read.All`, `idtyp=app`, `azp`/`oid` = agent | Calling the MCP server in APIM |

The MCP server sees the **same identity for every user**: the agent. That's the point of agent identity:
per-agent audit and least privilege, no per-user permissions downstream.

---

## 2. Setup

Prerequisites: PowerShell 7, Azure CLI, Python 3.10+, the existing JWT-protected MCP server in APIM and its
policy (see [../obo-poc/README.md](../obo-poc/README.md)). Your environment values (tenant, Foundry project, MCP URL and
API app ID, names of the agent and connection to create) live in `config.local.ps1`, which is gitignored.

```powershell
Copy-Item config.local.example.ps1 config.local.ps1   # then fill in your values
az login --tenant <tenant-id>
./setup.ps1
```

[setup.ps1](setup.ps1) is idempotent (re-running changes nothing):

| Step | What it does | Needs |
|---|---|---|
| 1 | Prompt agent `$AgentName` (Foundry creates its agent identity) | Foundry role that can create agents |
| 2 | Assigns app role **Tools.Read.All** on the Learn MCP API app to the agent identity | Owner of that app, or **Cloud Application Administrator** |
| 3 | Connection `$ConnectionName`: `RemoteTool`, `AgenticIdentityToken`, audience = the API's Application ID URI | Rights to create project connections |
| 4 | Agent version with one MCP tool limited to `microsoft_docs_search`, `microsoft_docs_fetch`, `microsoft_code_sample_search` | – |
| 5 | Smoke test: anonymous call to the APIM URL → 401 | – |

Nothing in API Management is changed. IDs (no secrets) are saved to `.learn-agent-state.json`.

> **Step 2 needs an admin role.** Without it, setup prints a warning with the exact Microsoft Graph request,
> and continues. Either activate *Cloud Application Administrator* in PIM, run `az login` again and re-run
> `./setup.ps1`, or ask an Entra admin to run that request once. Until then APIM answers the agent with **403**.

---

## 3. Run the web page

```powershell
uv venv .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.txt   # corporate network: add --index-url https://packagefeedproxy.microsoft.io/pypi/simple/
.\.venv\Scripts\python.exe app.py
```

Open **http://localhost:8770**, type a question (or click an example) and press **Ask** (Ctrl+Enter).
The page shows the answer with links, a status line and the **MCP activity**: every tool the agent
called, with its arguments and result.

The **"What happens when you click Ask"** panel animates the request across You → app.py → Foundry agent →
Entra ID → API Management → Microsoft Learn MCP:

- While the request runs, it shows the hops the page itself makes (with your token), then marks the agent,
  APIM and Learn nodes as busy.
- When Foundry answers, it **replays the agent's part from the actual `mcp_call` items**: token request,
  `Bearer JWT` to APIM, validation, forward without the JWT, and results, per tool call and with the real
  arguments. A failure stops at the hop that failed (for example, APIM 403). **↻ Replay** runs it again.
- The token card shows the configured claims; the agent's real JWT is added by Agent Service and never
  reaches the page.

**Full step-by-step simulation ↗** opens [simulation/index.html](simulation/index.html), served at `/simulation`
with its own Content-Security-Policy (inline script/style allowed, no network access).

- It listens on `127.0.0.1` only and accepts same-origin requests only.
- Answers are marked verified only when at least one MCP call succeeded.
- Tests: `.\.venv\Scripts\python.exe -m unittest -v test_app`

---

## 3b. Get a JWT in SoapUI (delegated, user token)

[soapui/Learn-MCP-JWT-soapui-project.xml](soapui/Learn-MCP-JWT-soapui-project.xml) gets a token for the Learn MCP
API **as you**, with the existing public client app created by
[../obo-poc/1-obo](../obo-poc/1-obo/README.md) (its client ID is `$SoapUiClientAppId` in `config.local.ps1`). It uses no new app and no secret. The agent's own app-only token
can't be reproduced outside Foundry, because the agent identity has no secret. Instead this produces a user token
with `scp=tools.read`, which the same APIM policy also accepts.

One-time setup (Cloud Application Administrator, because `tools.read` needs admin consent):

```powershell
./soapui/setup-obo-client.ps1   # declares + consents tools.read for the client app; idempotent
```

The script also writes `soapui/Learn-MCP-JWT-soapui-project.local.xml` (gitignored): a copy of the tracked project
with the properties `TenantId`, `ClientId`, `ApiAppId`, `ApiAppIdUri`, `Scope` and `ApimGatewayUrl` filled in. The
tracked project keeps them empty. Import the **`.local.xml`** copy in SoapUI (5.9+), then run the **test case** (not single steps) **Get JWT (browser sign-in)**:

```mermaid
sequenceDiagram
    participant S as SoapUI (Groovy)
    participant B as Browser
    participant E as Microsoft Entra ID
    participant A as API Management (MCP API)
    S->>S: PKCE verifier and state, listener on http://localhost:random-port
    S->>B: Open authorize URL (client app, scope tools.read)
    B->>E: Sign in (SSO if you are already signed in)
    E-->>B: Redirect to http://localhost:port with code
    B->>S: code and state
    S->>E: POST /token, code + code_verifier (no secret)
    E-->>S: JWT aud mcp-app-id, scp tools.read, azp client-app-id
    S->>A: MCP tools/list, Authorization Bearer JWT
    A-->>S: 200 and the three Learn tools
```

| Step | What it does |
|---|---|
| Sign in (browser) | Authorization code + PKCE through a one-shot loopback listener. The client app is registered with redirect `http://localhost`, and Entra accepts any port on it. Optional project property `LoginHint` pre-fills your account. |
| Redeem authorization code | `POST /oauth2/v2.0/token` (public client, `code_verifier` instead of a secret). |
| Decode JWT claims | Logs `aud`, `iss`, `tid`, `azp`, `oid`, `scp`, `exp`, and checks the audience, tenant and `tools.read` the way APIM does. Copies the token to the clipboard when `CopyTokenToClipboard=true` (paste it into [jwt.ms](https://jwt.ms)). |
| Call MCP tools/list with the JWT | `Authorization: Bearer <JWT>` to APIM. Expects 200 and `microsoft_docs_search`. |

A second test case, **APIM rejects a call without a token**, expects **401** and needs no sign-in.

- The token is kept in the SoapUI **run context** only and is never saved in the project file. The log shows
  only the first 10 characters.
- Command line: `testrunner.bat -s"Learn MCP JWT" -c"Get JWT (browser sign-in)" "-PLoginHint=you@contoso.com" soapui\Learn-MCP-JWT-soapui-project.local.xml`
  (quote `-P…=…`, because `cmd` splits arguments at `=`).
- Undo the permission: `./soapui/setup-obo-client.ps1 -Remove` (keeps the client app and its other permissions).

---

## 4. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Page: "MCP call failed (tool_user_error)"; APIM GatewayLogs show **403** | Agent identity has no `Tools.Read.All` role | Admin step in section 2; new roles reach tokens within minutes |
| APIM GatewayLogs show **401** `validate-azure-ad-token` | Wrong audience/tenant, or no token | Re-run `./setup.ps1` (connection audience must be the API's Application ID URI) |
| Page: "Foundry returned HTTP 401/403" | Your `az login` expired or you have no Foundry role on the project | `az login`; get a Foundry User (or higher) role |
| Answer marked "without a successful MCP call" | The model answered from memory | Rephrase; the instructions tell it to use the tools |
| `pip`/`uv` TLS handshake errors | Corporate network blocks PyPI | Use `--index-url https://packagefeedproxy.microsoft.io/pypi/simple/` |

Check the gateway (2–5 minutes delay):

```kusto
AzureDiagnostics
| where TimeGenerated > ago(1h) and Category == "GatewayLogs" and apiId_s == "<mcp-api-name>"
| project TimeGenerated, method_s, responseCode_d, backendResponseCode_d, lastError_source_s, lastError_reason_s
| order by TimeGenerated desc
```

Entra *Sign-in logs → Service principal sign-ins* show `<agent-name>-AgentIdentity` → the Learn MCP API app.

---

## 5. Files

| Path | Purpose |
|---|---|
| [config.ps1](config.ps1) | Settings and helpers; loads `config.local.ps1` |
| [config.local.example.ps1](config.local.example.ps1) | Template for `config.local.ps1` (gitignored): tenant, Foundry project, MCP URL, API app ID, names |
| [setup.ps1](setup.ps1) | Idempotent setup (agent, app role, connection, agent version, smoke test) |
| [cleanup.ps1](cleanup.ps1) | Removes the role assignment, agent (and its identity), connection, state file |
| [app.py](app.py), [web/](web/) | Local web page and the server that calls the agent; [web/flow.js](web/flow.js) is the live "what happens" panel |
| [test_app.py](test_app.py) | Validation, response summary, HTTP contract and CSP tests |
| [simulation/index.html](simulation/index.html) | Self-contained animation of the flow |
| [soapui/Learn-MCP-JWT-soapui-project.xml](soapui/Learn-MCP-JWT-soapui-project.xml) | SoapUI project template (empty properties): user JWT for the Learn MCP API via the client app, then MCP `tools/list` through APIM. `setup-obo-client.ps1` writes the filled-in `.local.xml` copy |
| [soapui/setup-obo-client.ps1](soapui/setup-obo-client.ps1) | Declares and consents `tools.read` for the client app and writes the `.local.xml` project (`-Remove` undoes the permission) |

## 6. Cleanup

```powershell
./cleanup.ps1   # asks for confirmation; also revokes tools.read from the SoapUI client app. APIM, its policy and the Learn MCP API app are not touched
```

## 7. Verified (2026-12-09, tenant `contoso.onmicrosoft.com`)

| Check | Result |
|---|---|
| `setup.ps1` steps 1, 3, 4, 5 | ✅ agent created (with its agent identity), connection `AgenticIdentityToken`, version published, anonymous → 401 |
| Agent identity gets a JWT for the Learn MCP API | ✅ Entra service-principal sign-ins: blueprint → token exchange, then `<agent-name>-AgentIdentity` → the Learn MCP API app |
| APIM receives and validates the agent JWT | ✅ GatewayLogs: `POST` → **403** ×4 before the role was assigned |
| App role assigned (after PIM activation) | ✅ `Tools.Read.All` → `<agent-name>-AgentIdentity`; `setup.ps1` re-run reports "Already assigned" |
| Question answered end to end | ✅ "How do I secure an MCP server with Azure API Management?" → `success`, 4 MCP calls (`microsoft_docs_search`, `microsoft_docs_fetch` ×3) through APIM, answer with Learn links (44 s) |
| Web page | ✅ 10 unit tests pass; live flow panel replayed a real run ("What is an agent identity…": `tools/list`, `microsoft_docs_search`, `microsoft_docs_fetch`, 29 s) with no console errors |
| SoapUI project (2026-12-11, SoapUI 5.10.1 `testrunner`) | ✅ browser sign-in with the client app → JWT `aud=<mcp-app-id>`, `scp=tools.read`, `azp=<client-app-id>`; APIM `tools/list` → 200 with `microsoft_docs_search`; no token → 401; `setup-obo-client.ps1` re-run reports "Already declared/granted" |
