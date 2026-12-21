# oracle-mcp-apim: an Oracle MCP server through the Citadel AI Gateway, with Microsoft Entra ID SSO

A setup guide for this scenario: an **Oracle MCP server** is already added to a **Copilot Studio** agent as a tool,
using Oracle OAuth 2.0 (client ID, secret, authorization URL, token URL template and scopes). The goal is to route it
through the **Citadel AI Gateway (Azure API Management)** and to use **Microsoft Entra ID single sign-on**. Entra is
already the identity provider for the Oracle application.

> **Status:** this folder contains a design and setup guide; nothing in it is deployed. Before you change Copilot
> Studio, prove the Entra-to-Oracle token exchange with the half-day spike in [section 5.3](#53-spike-prove-the-exchange).
> The policies are well-formed XML but have not been run in API Management, so test them outside production first.

| File | Contents |
|---|---|
| **This README** | Recommendation, architecture, step-by-step setup, authorization model, troubleshooting |
| [ENTRA-SETUP.md](ENTRA-SETUP.md) | Step-by-step guide to share with the customer: Microsoft Entra admin center and Azure portal steps, and what the Oracle team shares and configures |
| [Oracle-MCP-Entra-Setup-Guide.docx](Oracle-MCP-Entra-Setup-Guide.docx) | Word copy of that guide, for email |
| [entra-setup-overview.png](entra-setup-overview.png) | Overview diagram used in the guide |
| [tools/](tools/) | Sources of the Word copy and the overview diagram. After editing the guide, run `node tools/md-to-docx.js ENTRA-SETUP.md Oracle-MCP-Entra-Setup-Guide.docx` (needs the `docx` npm package); after editing the diagram, `mmdc -i tools/entra-setup-overview.mmd -o entra-setup-overview.png -b white -s 2` |
| [apim/oracle-mcp-entra-policy.xml](apim/oracle-mcp-entra-policy.xml) | Recommended APIM policy: Entra SSO at the gateway; an Oracle token for the same user behind it |
| [apim/oracle-mcp-passthrough-policy.xml](apim/oracle-mcp-passthrough-policy.xml) | Bridge policy: APIM validates the Oracle token and forwards it unchanged |
| [simulation/playground.html](simulation/playground.html) | Offline, animated walkthrough of seven scenarios ([section 8](#8-simulation)) |
| [target-architecture.png](target-architecture.png) | PNG of the [section 2](#2-target-architecture) diagram, for email or slides |
| [NOTICE.md](NOTICE.md) | Attribution |

---

## 1. Short answer

**Yes: validate Entra ID user SSO tokens at the gateway, but don't send them to Oracle.**

- The Oracle MCP server only trusts tokens issued by its own **Oracle IAM identity domain**. Your existing SSO makes
  Entra the *identity provider* for signing in to Oracle. It doesn't make the Oracle MCP server accept Entra access
  tokens.
- **Recommended:** Copilot Studio signs users in with **Entra ID**. Users approve the connector once and get no Oracle
  sign-in prompt. Citadel APIM validates the Entra token, then gets an **Oracle token for the same user** through the
  SSO trust you already have:
  - Entra's on-behalf-of (OBO) flow returns a SAML assertion for the existing Oracle SSO app.
  - Oracle IAM exchanges that assertion for an Oracle token (SAML 2.0 bearer grant).

  APIM caches the Oracle token for that user's current Entra token and calls the Oracle MCP server with it.
- **What you gain:**
  - Users sign in once, with their Microsoft account.
  - Oracle still sees each individual user, so Oracle roles still decide what each person can do.
  - The Oracle client secret moves out of Copilot Studio into Key Vault.
  - Every call is governed and logged in Citadel.
- **Prove the exchange first** with the half-day spike in [section 5.3](#53-spike-prove-the-exchange). Until it
  passes, or if Oracle can't accept the assertion, use the **bridge** ([section 6](#6-bridge-oracle-token-passthrough)).
  Copilot Studio keeps its Oracle OAuth, only the server URL moves to Citadel, and APIM validates the Oracle token.
  This needs no Oracle change.

## 2. Target architecture

```mermaid
sequenceDiagram
    autonumber
    actor U as User in Teams or M365 Copilot
    participant CS as Copilot Studio agent<br/>MCP tool = custom connector
    participant E as Microsoft Entra ID
    participant G as Citadel APIM<br/>MCP server /mcp/oracle-mcp
    participant O as Oracle IAM<br/>identity domain
    participant M as Oracle MCP server
    U->>CS: Ask a question
    CS->>E: On-behalf-of login for the gateway scope (one-time Allow)
    E-->>CS: T1 = Entra token for the gateway app
    CS->>G: MCP request with T1
    G->>G: Validate T1 - tenant, audience, scope, role, connector app
    alt No Oracle token cached for this user and T1
        G->>E: On-behalf-of with T1, requested_token_type saml2<br/>credential = APIM managed identity, no secret
        E-->>G: SAML 2.0 assertion for the Oracle SSO app, NameID = user
        G->>O: SAML 2.0 bearer grant with today's Oracle scopes
        O-->>G: T2 = Oracle token for the same user
        G->>G: Cache T2 for this user and T1 until 5 minutes before expiry
    end
    G->>M: MCP request with T2, T1 removed
    M-->>G: Streamed tool result, Oracle roles applied
    G-->>CS: MCP response
    CS-->>U: Answer
```

PNG for email or slides: [target-architecture.png](target-architecture.png). After editing the diagram, save the block
above as `diagram.mmd` and regenerate the PNG with the Mermaid CLI:
`mmdc -i diagram.mmd -o target-architecture.png -b white -s 2 -w 2000`.

| Token | Issued by | Content | Travels | Never |
|---|---|---|---|---|
| **T1** | Entra ID | `aud` = gateway app, `scp=Oracle.Mcp.Invoke`, `roles=Oracle.Mcp.User`, `azp` = connector app, the user's `oid` | Copilot Studio → APIM | Forwarded to Oracle |
| **SAML assertion** | Entra ID, signed with the Oracle SSO app's certificate | `Audience` = Oracle SSO entity ID, `NameID` = same attribute as browser SSO, `Recipient` = the app's first reply URL | Entra → APIM → Oracle IAM, only when a token is minted | Cached or logged |
| **T2** | Oracle IAM | The scopes Copilot Studio requests today, `sub` = the Oracle user | APIM → Oracle MCP | Returned to Copilot Studio |

What changes compared with today:

| | Today | Target |
|---|---|---|
| Copilot Studio tool authentication | OAuth 2.0 to Oracle IAM; client ID and secret in the connector | OAuth 2.0 to Entra ID with on-behalf-of login; secret-free with the connector's managed identity |
| User experience | Oracle sign-in card per user, completed through SSO | One-time **Allow**; no Oracle sign-in |
| Oracle client secret | In the Copilot Studio connector | In Key Vault, read only by APIM |
| Caller of the Oracle MCP server | Power Platform | Citadel APIM |
| Identity seen by Oracle | The user | The user (unchanged) |
| Gateway controls | None | Entra validation, assignment, Conditional Access, per-user rate limit, Citadel usage metrics and logs |

## 3. Options considered

| Option | Entra token at the gateway | Per-user identity at Oracle | Oracle change | Verdict |
|---|---|---|---|---|
| **A. Entra front door + exchange through the SSO trust** (OBO → SAML → SAML 2.0 bearer grant) | ✅ | ✅ | Allow the SAML2 assertion grant on one Oracle app | **Recommended target**; same chain as Microsoft's [SAP principal propagation policy](https://github.com/Azure/api-management-policy-snippets/blob/master/examples/Request%20OAuth2%20access%20token%20from%20SAP%20using%20AAD%20JWT%20token.xml) |
| **B. Oracle token passthrough**, validated by APIM | ❌ (Oracle token) | ✅ | Publish the signing keys only | **Bridge** until A is proven, or fallback |
| C. APIM credential manager, user-delegated connections | ✅ | ✅ | None | Not recommended: one connection and login per user, and the identity token must target `https://azure-api.net/authorization-manager` |
| D. Shared Oracle service account (client credentials) | ✅ | ❌ | New service user | Not recommended: Oracle sees one identity, so Oracle-side authorization and audit are lost |
| E. Oracle trusts Entra tokens directly | ✅ | ✅ | Identity propagation trust | Not available today: Oracle's JWT-to-UPST exchange only serves OCI control-plane APIs. Redeeming an ID-JAG needs the IdP to issue one, which [Entra doesn't yet](https://techcommunity.microsoft.com/blog/appsonazureblog/mcp-enterprise-authorization-is-here-%E2%80%94-what-entra-and-app-service-can-do-today/4537433). Revisit later |

## 4. Before you start

### 4.1 Who does what

| Step | Who | Role needed |
|---|---|---|
| [5.1](#51-microsoft-entra-id) App registrations, scope, app role, federated credential | Identity engineer | **Application Developer**, or owner of the apps |
| 5.1 Two admin consents, *Assignment required*, group assignment | Entra admin | **Cloud Application Administrator** |
| [5.2](#52-oracle-identity-domain) Oracle app, grant type, signing-certificate access | Oracle identity domain admin | Identity domain administrator or application administrator |
| [5.4](#54-citadel-api-management) Managed identity, Key Vault secret, named values, MCP server and policy | Citadel platform team | Contributor on the Citadel resource group, **Key Vault Secrets Officer**, **API Management Service Contributor** |
| [5.5](#55-copilot-studio) Connector and tool | Copilot Studio maker | Environment maker, in an environment whose data policy allows the custom connector |

### 4.2 Values to collect

| Placeholder | Meaning | Where to find it |
|---|---|---|
| `<tenant-id>` | Entra tenant ID | Entra admin center → Overview |
| `<oracle-domain-url>` | `https://idcs-<id>.identity.oraclecloud.com` | Host of today's **Authorization URL** in the Copilot Studio tool |
| `<oracle-mcp-url>` | Oracle MCP server URL | Copilot Studio tool → **Server URL** |
| `<oracle-scopes>` | Oracle scopes | Copilot Studio tool → **Scopes**; copy exactly |
| `<oracle-sso-app>` | Entra enterprise app used for Oracle SSO | Entra → Enterprise applications |
| `<oracle-sso-entity-id>` | Its **Identifier (Entity ID)** | That app → Single sign-on → Basic SAML Configuration |
| `<apim-gateway-url>` | Citadel gateway, for example `https://<apim-name>.azure-api.net` | Citadel team; the MCP URL becomes `<apim-gateway-url>/mcp/oracle-mcp` |

Names used below: `<gateway-app>` (new app registration for the Oracle MCP API behind Citadel), `<connector-app>`
(new app registration for the Copilot Studio connector), `<apim-uami>` (new user-assigned managed identity on APIM),
`<oracle-apim-client>` (new Oracle confidential app used by APIM).

### 4.3 Platform requirements

- **Oracle MCP server:** MCP `2025-06-18` or later over **Streamable HTTP**. API Management requires this to
  [expose an existing MCP server](https://learn.microsoft.com/azure/api-management/expose-existing-mcp-server), and
  Copilot Studio supports only Streamable HTTP. If the server is older, publish it as a plain HTTP API instead; you
  lose only the MCP-specific features.
- **Network:**
  - Power Platform must reach the APIM gateway: a public endpoint, Application Gateway or Front Door, or
    [Power Platform virtual network support](https://learn.microsoft.com/power-platform/admin/vnet-support-overview).
  - APIM must reach `login.microsoftonline.com`, `<oracle-domain-url>` and the Oracle MCP host. Allow these on
    Citadel's egress firewall.
- **API Management:**
  - A tier with MCP server support (Developer, Basic, Standard, Premium or any v2 tier).
  - The built-in cache, available in every tier except Consumption.
  - Response payload logging off for this API (Citadel's default), because buffering breaks MCP streaming.
- **SSO:** today's Oracle SSO is SAML, with Entra as the identity provider. If it is OIDC, see the note at the end of
  [5.2](#52-oracle-identity-domain).

## 5. Setup: Entra SSO at the gateway (recommended)

Order: 5.1 → 5.2 → **5.3 spike (stop here if it fails)** → 5.4 → 5.5 → 5.6.

### 5.1 Microsoft Entra ID

**A. Managed identity for APIM (Citadel team, first).** Create a user-assigned managed identity `<apim-uami>`, then
add it in *APIM → Security → Managed identities → User assigned*. Keep the system-assigned identity Citadel already
uses. Note the identity's **client ID** and **principal (object) ID**.

**B. `<gateway-app>`.** This registration represents the Oracle MCP API behind Citadel.

| Setting | Value |
|---|---|
| Supported account types | Single tenant |
| Expose an API | Application ID URI `api://<gateway-app-id>`; scope `Oracle.Mcp.Invoke` (who can consent: admins only) |
| Manifest | `"requestedAccessTokenVersion": 2` |
| App roles | `Oracle.Mcp.User` (allowed member types: users/groups) |
| API permissions | `<oracle-sso-app>` → delegated `user_impersonation` (see C) → **Grant admin consent** |
| Certificates & secrets → Federated credentials | **Add credential** → scenario *Managed identity* → `<apim-uami>`. Issuer `https://login.microsoftonline.com/<tenant-id>/v2.0`, subject = principal ID, audience `api://AzureADTokenExchange`. No client secret. Only user-assigned identities can be used ([docs](https://learn.microsoft.com/entra/workload-id/workload-identity-federation-config-app-trust-managed-identity)) |
| Enterprise application → Properties | **Assignment required = Yes**; *Users and groups* → add the approved security group with role `Oracle.Mcp.User` |
| Conditional Access | Include `<gateway-app>` in every policy that protects `<oracle-sso-app>` (for example MFA). Then T1 already meets the Oracle app's requirements, because on-behalf-of can't run an interactive step |

**C. `<oracle-sso-app>` (existing).** Read these values; change only what's noted.

- Copy the **Identifier (Entity ID)** as `<oracle-sso-entity-id>`. If it doesn't start with a scheme such as
  `https:`, Entra expects `spn:<Entity ID>`, so use that form in the named value.
- Note the **first non-wildcard Reply URL**. Entra uses it as the assertion's `Recipient`
  ([OBO with SAML](https://learn.microsoft.com/entra/identity-platform/v2-oauth2-on-behalf-of-flow#saml-assertions-obtained-with-an-oauth20-obo-flow)).
  Oracle accepts its `secure_saml_sp_sso_endpoint` value here, which the spike checks.
- The gateway app needs a delegated permission on this app. If its registration (*App registrations → All
  applications*) doesn't expose `user_impersonation`, add that scope under **Expose an API**.
- Leave the SSO claims and NameID unchanged: the exchange relies on the same user mapping as browser SSO.

**D. `<connector-app>`.** This registration represents the Copilot Studio connector
([Microsoft's steps](https://learn.microsoft.com/microsoft-copilot-studio/advanced-custom-connector-on-behalf-of)).

| Setting | Value |
|---|---|
| Supported account types | Single tenant; no redirect URI yet (added in 5.5) |
| API permissions | `<gateway-app>` → delegated `Oracle.Mcp.Invoke` → **Grant admin consent** |
| Expose an API | Scope `access_as_user` (admins and users); **Authorized client applications** → `fe053c5f-3692-4f14-aef2-ee34fc081cae` (Azure API Connections) with that scope. If that service principal doesn't exist in the tenant, an admin provisions it first |
| Credential | Client secret, or a managed identity federated credential set up in 5.5 |

**E. Consents (Cloud Application Administrator).** Both are tenant-wide delegated grants and still act only as the
signed-in user.

| Grant | Client | Resource | Scope | Without it |
|---|---|---|---|---|
| a | `<connector-app>` | `<gateway-app>` | `Oracle.Mcp.Invoke` | Consent prompt or `AADSTS65001` when the connector signs in |
| b | `<gateway-app>` | `<oracle-sso-app>` | `user_impersonation` | `AADSTS65001` on the SAML on-behalf-of call |

### 5.2 Oracle identity domain

1. Open `<oracle-domain-url>/.well-known/idcs-configuration` and note `secure_saml_sp_sso_endpoint`.
2. Create a confidential application `<oracle-apim-client>`. For the spike, you can instead temporarily enable the
   grant on the app Copilot Studio uses today.
   - **Allowed grant types:** the SAML2 assertion grant (Oracle docs:
     [Assertion grant type](https://docs.oracle.com/en-us/iaas/Content/Identity/api-getstarted/AssertGT.htm)).
     No authorization code or refresh token is needed.
   - **Resources, scopes and app roles:** the same as the existing Copilot Studio app, so the MCP server treats its
     tokens the same way.
   - Note the client ID and generate a secret. Hand the secret to the Citadel team for Key Vault; don't paste it into
     tickets or chat.
3. Oracle trusts the assertion through the existing Entra SAML identity provider: same signing certificate and same
   NameID-to-user mapping as browser SSO. The spike confirms this.

> **If today's SSO is OIDC rather than SAML:** create a dedicated SAML enterprise app in Entra for the exchange, using
> the Entity ID and reply URL from Oracle's SP metadata. Register Entra as a SAML identity provider in the domain,
> without offering it on the sign-in page. Alternatively, stay on the bridge.

### 5.3 Spike: prove the exchange

Run this from a workstation with PowerShell 7 and the Azure CLI, before any Copilot Studio change. It prints claims
and assertion fields, never tokens.

**Temporary setup, removed in step 5:**
- On `<gateway-app>` → **Expose an API** → *Add a client application*: `04b07795-8ddb-461a-bbee-02f9e1bf7b46`
  (Azure CLI) for `Oracle.Mcp.Invoke`.
- A client secret on `<gateway-app>` with a one-day expiry. The workstation can't use APIM's managed identity.

```powershell
$tenantId     = '<tenant-id>'
$gatewayAppId = '<gateway-app-id>'
$entityId     = '<oracle-sso-entity-id>'       # as in Basic SAML Configuration; spn:<id> if it has no scheme
$oracleDomain = '<oracle-domain-url>'
$oracleScopes = '<oracle-scopes>'              # exactly as in Copilot Studio today
$oracleMcpUrl = '<oracle-mcp-url>'

function ConvertFrom-Base64Url([string]$Value) {
    $s = $Value.Replace('-', '+').Replace('_', '/')
    [Convert]::FromBase64String($s.PadRight($s.Length + (4 - $s.Length % 4) % 4, '='))
}
function Get-JwtClaims([string]$Jwt) {
    [Text.Encoding]::UTF8.GetString((ConvertFrom-Base64Url $Jwt.Split('.')[1])) | ConvertFrom-Json
}

# 1. Your Entra token for the gateway app (signed in as a user assigned to the gateway app)
az login --tenant $tenantId
$userToken = az account get-access-token --scope "api://$gatewayAppId/Oracle.Mcp.Invoke" --query accessToken -o tsv
Get-JwtClaims $userToken | Select-Object aud, scp, roles, oid

# 2. Entra on-behalf-of -> SAML 2.0 assertion for the Oracle SSO app
$gatewaySecret = Read-Host 'Temporary gateway app secret' -MaskInput
$obo = Invoke-RestMethod -Method Post -Uri "https://login.microsoftonline.com/$tenantId/oauth2/v2.0/token" -Body @{
    grant_type           = 'urn:ietf:params:oauth:grant-type:jwt-bearer'
    client_id            = $gatewayAppId
    client_secret        = $gatewaySecret
    assertion            = $userToken
    scope                = "$entityId/.default"
    requested_token_use  = 'on_behalf_of'
    requested_token_type = 'urn:ietf:params:oauth:token-type:saml2'
}
$ns = @{ a = 'urn:oasis:names:tc:SAML:2.0:assertion' }
[xml]$saml = [Text.Encoding]::UTF8.GetString((ConvertFrom-Base64Url $obo.access_token))
[pscustomobject]@{
    Issuer    = (Select-Xml -Xml $saml -XPath '//a:Issuer' -Namespace $ns).Node.InnerText
    NameID    = (Select-Xml -Xml $saml -XPath '//a:Subject/a:NameID' -Namespace $ns).Node.InnerText
    Audience  = (Select-Xml -Xml $saml -XPath '//a:Audience' -Namespace $ns).Node.InnerText
    Recipient = (Select-Xml -Xml $saml -XPath '//a:SubjectConfirmationData' -Namespace $ns).Node.Recipient
}
(Invoke-RestMethod "$oracleDomain/.well-known/idcs-configuration" | ConvertTo-Json -Depth 10) -split "`n" |
    Select-String 'secure_saml_sp_sso_endpoint'   # must equal Recipient above

# 3. Oracle IAM: SAML 2.0 bearer grant -> Oracle token for the same user
$client = Get-Credential -Message 'Oracle confidential app: client ID as user name, secret as password'
$basic = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes(
    "$($client.UserName):$($client.GetNetworkCredential().Password)"))
$oracle = Invoke-RestMethod -Method Post -Uri "$oracleDomain/oauth2/v1/token" -Headers @{ Authorization = "Basic $basic" } -Body @{
    grant_type = 'urn:ietf:params:oauth:grant-type:saml2-bearer'
    assertion  = $obo.access_token    # base64url (RFC 7522); on invalid_grant also try [Convert]::ToBase64String((ConvertFrom-Base64Url $obo.access_token))
    scope      = $oracleScopes
}
Get-JwtClaims $oracle.access_token | Select-Object sub, aud, scope, client_id, exp

# 4. The Oracle MCP server accepts the exchanged token: initialize, list tools, then call one read-only tool
function Invoke-Mcp([hashtable]$Message, [string]$Session, [string]$Version) {
    $headers = @{ Authorization = "Bearer $($oracle.access_token)"; Accept = 'application/json, text/event-stream' }
    if ($Session) { $headers['Mcp-Session-Id'] = $Session }
    if ($Version) { $headers['MCP-Protocol-Version'] = $Version }
    $r = Invoke-WebRequest -Method Post -Uri $oracleMcpUrl -ContentType 'application/json' -Headers $headers `
        -Body ($Message | ConvertTo-Json -Depth 10 -Compress) -SkipHttpErrorCheck
    $text = "$($r.Content)"
    $data = $text -split "`n" | Where-Object { $_ -like 'data:*' } | Select-Object -Last 1   # the reply may be SSE
    $json = if ($data) { $data.Substring(5).Trim() } else { $text.Trim() }
    [pscustomobject]@{ Status = [int]$r.StatusCode; Session = $r.Headers['Mcp-Session-Id'] | Select-Object -First 1
                       Body = if ($json) { $json | ConvertFrom-Json } }
}
$init = Invoke-Mcp @{ jsonrpc = '2.0'; id = 1; method = 'initialize'; params = @{
    protocolVersion = '2025-06-18'; capabilities = @{}; clientInfo = @{ name = 'oracle-mcp-spike'; version = '1.0' } } }
$version = $init.Body.result.protocolVersion
[pscustomobject]@{ Status = $init.Status; Error = $init.Body.error.message; Version = $version
                   Server = $init.Body.result.serverInfo.name }                                  # 200, no error, 2025-06-18+
(Invoke-Mcp @{ jsonrpc = '2.0'; method = 'notifications/initialized' } $init.Session $version).Status   # 202
$tools = Invoke-Mcp @{ jsonrpc = '2.0'; id = 2; method = 'tools/list' } $init.Session $version
$tools.Body.result.tools.name                                                                    # Oracle's tools
$call = Invoke-Mcp @{ jsonrpc = '2.0'; id = 3; method = 'tools/call'
    params = @{ name = '<read-only tool from the list>'; arguments = @{} } } $init.Session $version   # add its arguments
[pscustomobject]@{ Status = $call.Status; Error = $call.Body.error.message; IsError = $call.Body.result.isError }   # False

# 5. Clean up: delete the temporary secret and the Azure CLI pre-authorization on the gateway app
Remove-Variable userToken, obo, saml, oracle, gatewaySecret, basic, client, init, tools, call
```

| Step | Passes when | If it fails |
|---|---|---|
| 2 | HTTP 200; `NameID` is the user's Oracle login; `Recipient` equals `secure_saml_sp_sso_endpoint` exactly | `AADSTS65001`: grant b missing. `AADSTS500011`: wrong entity ID (try `spn:`). `interaction_required`: Conditional Access needs more than your token carries; see 5.1 B. `Recipient` differs: make that endpoint the **first** reply URL of `<oracle-sso-app>` (in its app registration **Manifest**, the first entry of `web.redirectUris`) and leave the default reply URL unchanged |
| 3 | HTTP 200, `sub` = the user | `invalid_grant`: Recipient, Audience, NameID mapping, signing trust or Base64 variant. `unauthorized_client`: grant type not enabled. `invalid_scope`: scopes differ from the app's resources |
| 4 | `initialize` returns a result with protocol version `2025-06-18` or later; `notifications/initialized` returns `202`; `tools/list` returns Oracle's tools; the read-only call returns `isError: False` | `401`/`403`: the MCP server rejects tokens from this Oracle client; align its resources and app roles with the Copilot Studio app. Older protocol version: see 4.3. Empty tool list or `isError: True`: the user's Oracle roles or the scopes |

If step 3 only works with standard Base64, set the named value `oracle-assertion-encoding` to `base64` in 5.4.

### 5.4 Citadel API Management

1. **Key Vault:** store the `<oracle-apim-client>` secret, for example as `oracle-mcp-client-secret`. Give APIM's
   identity **Key Vault Secrets User** on that secret.
2. **Named values** (*APIM → Named values*). Add `oracle-client-secret` as type *Key vault*; the others are plain
   values:

   | Name | Value |
   |---|---|
   | `entra-tenant-id` | `<tenant-id>` |
   | `oracle-gateway-app-id` | `<gateway-app>` client ID |
   | `oracle-connector-app-id` | `<connector-app>` client ID |
   | `apim-uami-client-id` | `<apim-uami>` client ID |
   | `oracle-sso-entity-id` | `<oracle-sso-entity-id>` (with `spn:` if it has no scheme) |
   | `oracle-token-url` | `<oracle-domain-url>/oauth2/v1/token` |
   | `oracle-client-id` | `<oracle-apim-client>` client ID |
   | `oracle-client-secret` | Key Vault reference (secret) |
   | `oracle-mcp-scopes` | `<oracle-scopes>` |
   | `oracle-assertion-encoding` | `base64url` (or `base64` per the spike) |

   ```powershell
   $nv = @{ 'entra-tenant-id' = '<tenant-id>'; 'oracle-gateway-app-id' = '<gateway-app-id>' }   # add the rest
   foreach ($name in $nv.Keys) {
       az apim nv create -g <citadel-rg> --service-name <apim-name> --named-value-id $name --display-name $name --value $nv[$name] -o none
   }
   ```

3. **Publish the MCP server.** With Citadel, add an asset to the
   [publish contract](https://github.com/Azure-Samples/ai-hub-gateway-solution-accelerator/tree/main/bicep/infra/citadel-publish-contracts)
   (`main.bicepparam` → `publishAssets`), with the policy file next to the parameter file:

   ```bicep
   {
     assetType: 'mcp-existing'
     name: 'oracle-tool'
     displayName: 'Oracle MCP (via Citadel)'
     description: 'Oracle MCP server. Entra SSO at the gateway; an Oracle token per user behind it.'
     path: 'oracle-mcp'                        // endpoint: {gateway}/mcp/oracle-mcp
     transportType: 'streamable'
     subscriptionRequired: false               // true = Citadel access contract, see step 4
     policyXml: loadTextContent('oracle-mcp-entra-policy.xml')
     metadata: { version: '1.0.0', owner: '<team>', classification: 'confidential' }
     backend: {
       url: '<oracle-mcp-url>'
       authType: 'none'                        // the policy sets Authorization itself
     }
   }
   ```

   Without the publish contract, use *APIM → APIs → MCP servers → Create MCP server → Expose an existing MCP server*.
   Set the base URL to `<oracle-mcp-url>`, transport Streamable HTTP and base path `mcp/oracle-mcp`. Then paste
   [apim/oracle-mcp-entra-policy.xml](apim/oracle-mcp-entra-policy.xml) under *Policies*.
4. **Citadel access contract (optional).** The policy replaces the hub's baseline `security-handler` with its own Entra
   validation and keeps the hub's `mcp-usage` and `raise-alert-events` fragments.
   - `subscriptionRequired: false`: the Entra token is the caller identity. This is the simplest option.
   - `subscriptionRequired: true`: grant the asset through an access contract. The connector then sends the key with a
     *Set HTTP header* policy (Power Apps → custom connector → **Definition → Policies**): header `api-key`, value
     `<subscription key>`, action override, run on request. Anyone who can edit the connector can read the key, so
     rotate it like any key; the policy never forwards it to Oracle. Leave the access contract's JWT option off for
     this asset.
5. **Diagnostics:** keep payload logging off. Exchange failures appear as `oracle-mcp-token-exchange` traces with the
   upstream error code, never a token.

### 5.5 Copilot Studio

1. *Agent → Tools → Add a tool → New tool → Model Context Protocol* (or edit the existing Oracle tool):

   | Field | Value |
   |---|---|
   | Server URL | `<apim-gateway-url>/mcp/oracle-mcp` |
   | Authentication | OAuth 2.0 → **Manual** |
   | Client ID / Client secret | `<connector-app>` client ID and secret; with a managed identity (step 2), a placeholder secret |
   | Authorization URL | `https://login.microsoftonline.com/<tenant-id>/oauth2/v2.0/authorize` |
   | Token URL template / Refresh URL | `https://login.microsoftonline.com/<tenant-id>/oauth2/v2.0/token` |
   | Scopes | `api://<gateway-app-id>/Oracle.Mcp.Invoke` |

   Select **Create**, add the callback URL to `<connector-app>` → *Authentication* → **Web** redirect URIs, and leave
   the wizard open.
2. Edit the connector: *Power Apps → Custom connectors → your connector → Security*.
   - Identity provider **Microsoft Entra ID**; Resource URL `api://<gateway-app-id>`; **Enable on-behalf-of login =
     true**; Scope `api://<gateway-app-id>/Oracle.Mcp.Invoke`.
   - Optional, no secret: *Enable Service Principal Support → Use Managed Identity*.
   - **Update connector.** If the redirect URL it shows differs from the wizard's, add it to `<connector-app>` too.
   - If you enabled the managed identity, the connector now shows its **Issuer** and **Subject**. Add them as a
     federated credential on `<connector-app>` (*Other issuer*, explicit subject identifier, named after the
     connector) before you create the connection in step 3
     ([Microsoft's steps](https://learn.microsoft.com/graph/mcp-server/use-it-admins-mcp-server-copilot-studio#create-federated-credentials-for-the-app-registration)).
3. Back in the wizard: **Next → Create new connection → Add to agent**. Share the connector with users (*Can view*).
4. Test in the test pane, then publish the agent.
5. After cutover:
   - Remove the old Oracle OAuth tool and its connections.
   - Remove the Copilot Studio redirect URL from the old Oracle app, and retire that app's secret.
   - Delete the spike's temporary secret and the Azure CLI pre-authorization.

### 5.6 Verify

```powershell
$mcp = '<apim-gateway-url>/mcp/oracle-mcp'
(Invoke-WebRequest -Method Post -Uri $mcp -SkipHttpErrorCheck).Headers['WWW-Authenticate']   # 401 + resource_metadata
Invoke-RestMethod "$mcp/.well-known/oauth-protected-resource"                                 # authorization server = Entra
```

| Check | Expected |
|---|---|
| Anonymous call | `401`, `WWW-Authenticate` pointing to the gateway's metadata |
| Old Oracle token, or a token for another API | `401` at APIM; nothing reaches Oracle |
| User outside the assigned group | Entra refuses the token (`AADSTS50105`); APIM is never called |
| Copilot Studio test: first tool call | APIM logs show calls to Entra and the Oracle token URL, then the MCP request succeeds |
| Second call with the same T1 | No Entra or Oracle token calls (cache hit) |
| Entra sign-in logs (non-interactive) | `<connector-app>` → `<gateway-app>`, then `<gateway-app>` → `<oracle-sso-app>`, both for the **user** |
| Oracle audit | Tool calls attributed to the user, with client `<oracle-apim-client>` |

## 6. Bridge: Oracle token passthrough

Gets the Oracle MCP server behind Citadel without any Oracle authentication change.

1. **Oracle:** *Domain settings → Access signing certificate → Configure client access*, so APIM can read the signing
   keys.
2. **Token values:** collect these from the Oracle admin, or decode a token locally with `Get-JwtClaims` from 5.3.
   Don't use online decoders.
   - The issuer (often `https://identity.oraclecloud.com/`).
   - The MCP resource's audience.
   - The client ID Copilot Studio uses.
3. **Named values:**

   | Name | Value |
   |---|---|
   | `oracle-openid-config-url` | `<oracle-domain-url>/.well-known/openid-configuration` |
   | `oracle-token-issuer` | Oracle token issuer |
   | `oracle-token-audience` | MCP resource audience |
   | `oracle-copilot-client-id` | Copilot Studio's Oracle client ID |

4. Publish as in 5.4 step 3 with [apim/oracle-mcp-passthrough-policy.xml](apim/oracle-mcp-passthrough-policy.xml).
5. **Copilot Studio:** *Power Apps → Custom connectors → General*, then change only the host and base URL to the
   gateway. Keep today's Oracle OAuth settings; the redirect URL stays the same.

Limits of the bridge:
- The gateway sees Oracle tokens, not Entra tokens. Entra Conditional Access still applies when users sign in to
  Oracle through SSO.
- The Oracle client secret stays in Copilot Studio.
- Entra groups can't gate access at the gateway.

## 7. Authorization layers

| Layer | Enforced by | Decides |
|---|---|---|
| Who can get a token | Entra: *Assignment required* + group, Conditional Access on `<gateway-app>` | Which employees can use the Oracle MCP tool at all |
| Which client can call | APIM: `client-application-ids` = `<connector-app>` | Only the Copilot Studio connector |
| What the token allows | APIM: `scp=Oracle.Mcp.Invoke`, `roles=Oracle.Mcp.User` | Entry to the gateway |
| How much | APIM: 60 calls/minute per user (`rate-limit-by-key`); optional Citadel access contract | Abuse and cost |
| Which tools | Copilot Studio: tool toggles per agent | Tools the agent may call |
| What data | **Oracle roles of the user** in T2 | Final authority on Oracle data; the gateway can't widen it |

Consent is not authorization: grants a and b only let tokens represent the user; Oracle still decides per call.

## 8. Simulation

Open [simulation/playground.html](simulation/playground.html) directly in a browser. It needs no server, sign-in or
network. Pick a scenario, then use Play, Next or the trace. Select any component or step to inspect its synthetic
payload, modeled checks and evidence. Light and dark themes are supported.

| Scenario | Shows | Outcome |
|---|---|---|
| First call: Entra SSO + exchange | Full target flow, including the managed identity, OBO to SAML and the Oracle grant | Success |
| Next call: cached Oracle token | Cache hit; no Entra or Oracle IAM calls | Success |
| Oracle token at the gateway | Old connection or wrong audience | Blocked at APIM (401) |
| User not assigned | *Assignment required* | Blocked at Entra |
| Oracle rejects the assertion | Spike failure mode | Failure at Oracle IAM (502 from APIM) |
| Oracle denies the tool | Oracle roles are the final authority | Blocked by Oracle |
| Bridge: Oracle token passthrough | Interim mode through the existing SSO | Success |

All tokens, claims, users and results are synthetic, and timings are illustrative. The page proves nothing about a
deployment. Regenerate it after editing [simulation/architecture.model.json](simulation/architecture.model.json):

```powershell
node ..\.github\skills\arch-simulation\scripts\render.mjs --model simulation\architecture.model.json --check
node ..\.github\skills\arch-simulation\scripts\render.mjs --model simulation\architecture.model.json --out simulation\playground.html --force
```

## 9. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Copilot Studio asks users to sign in every time | On-behalf-of login off, or Azure API Connections not authorized | 5.5 step 2; 5.1 D |
| `AADSTS65001` when connecting | Grant a missing | 5.1 E |
| `AADSTS50105` | User not in the assigned group | Add the user to the group |
| `401` from APIM, valid-looking token | Wrong audience, scope or role; client isn't `<connector-app>` | Check T1 claims against 5.1 |
| `502`, `stage: entra_on_behalf_of` | Grant b missing, wrong entity ID, or federated credential mismatch (`AADSTS70021`) | 5.1 B/C/E; trace shows the `AADSTS` code |
| `401` with `error: interaction_required` and `insufficient_claims` | Conditional Access on `<oracle-sso-app>` needs more than T1 carries, for example MFA | Include `<gateway-app>` in the same policies (5.1 B), so the connector sign-in satisfies them |
| `502`, `stage: oracle_saml2_bearer` | Oracle refused the assertion or client | Re-run the spike; see the 5.3 table |
| `401` from the Oracle MCP server | Oracle client resources or app roles differ | Align `<oracle-apim-client>` with the Copilot Studio app (5.2) |
| APIM won't save the policy: *Cannot find a property* | Missing named value | 5.4 step 2 |
| APIM won't save the policy: fragment not found | Not a Citadel instance | Delete the two `include-fragment` lines |
| `401` "A valid API key is required via 'api-key' header" | Access contract on, connector sends no key | 5.4 step 4 |
| Streaming stalls or times out | Response body logging or access | Turn off payload logging for this API |
| Bridge: `401` on every call | APIM can't read Oracle signing keys, or issuer/audience mismatch | Section 6 steps 1-3 |

## 10. Security notes

- **No secrets on the Microsoft side:** APIM proves the gateway app's identity with its managed identity. The connector
  can use its managed identity too.
- **One Oracle secret:** held in Key Vault and read by APIM only. Rotate it, or use mutual TLS if the identity domain
  supports it.
- **Token handling:**
  - The Entra token never reaches Oracle.
  - The SAML assertion is used once and isn't cached.
  - Oracle tokens live only in APIM's built-in cache (`caching-type="internal"`). Each is keyed to the user and the
    incoming Entra token (`iat` and `uti`), so a token minted under one sign-in is never reused by another session.
    Entries last until 5 minutes before the token expires; shorter-lived tokens aren't cached.
  - Never enable request tracing or payload logging in production.
- **Least privilege:** only `<gateway-app>` can obtain assertions for the Oracle SSO app, and only on behalf of a user
  who already holds a valid token for it.
- **Policy authors are privileged:** anyone who can edit APIM policies can use these named values. Restrict API
  Management Service Contributor.
- **Conditional Access:** on-behalf-of can't run an interactive step, so apply at least the Oracle SSO app's policies to
  `<gateway-app>` (5.1 B). If Entra still asks for more, APIM relays the claims challenge as
  `401 insufficient_claims`. Copilot Studio's handling of that challenge is unverified, so don't rely on it; test
  your policies with the spike.
- **Nonstandard extension:** Entra calls OBO with SAML output a nonstandard extension. It is documented and is the same
  mechanism as Microsoft's SAP principal-propagation pattern; monitor sign-in logs after go-live.

## 11. References

- API Management: [Expose and govern an existing MCP server](https://learn.microsoft.com/azure/api-management/expose-existing-mcp-server) ·
  [Secure access to MCP servers](https://learn.microsoft.com/azure/api-management/secure-mcp-servers) ·
  [validate-azure-ad-token](https://learn.microsoft.com/azure/api-management/validate-azure-ad-token-policy) ·
  [authentication-managed-identity](https://learn.microsoft.com/azure/api-management/authentication-managed-identity-policy) ·
  [cache-store-value](https://learn.microsoft.com/azure/api-management/cache-store-value-policy) ·
  [Credential manager, user-delegated](https://learn.microsoft.com/azure/api-management/credentials-how-to-user-delegated)
- Microsoft Entra ID: [On-behalf-of flow, SAML assertions](https://learn.microsoft.com/entra/identity-platform/v2-oauth2-on-behalf-of-flow#saml-assertions-obtained-with-an-oauth20-obo-flow) ·
  [Trust a managed identity](https://learn.microsoft.com/entra/workload-id/workload-identity-federation-config-app-trust-managed-identity)
- Copilot Studio: [Connect to an existing MCP server](https://learn.microsoft.com/microsoft-copilot-studio/mcp-add-existing-server-to-agent) ·
  [OBO authentication for custom connectors](https://learn.microsoft.com/microsoft-copilot-studio/advanced-custom-connector-on-behalf-of)
- Oracle: [Assertion grant type](https://docs.oracle.com/en-us/iaas/Content/Identity/api-getstarted/AssertGT.htm) ·
  [Token endpoint](https://docs.oracle.com/en/cloud/paas/iam-domains-rest-api/op-oauth2-v1-token-post.html) ·
  [JWT-to-UPST exchange](https://docs.oracle.com/en-us/iaas/Content/Identity/api-getstarted/json_web_token_exchange.htm) ·
  [ID-JAG exchange](https://docs.oracle.com/en-us/iaas/Content/Identity/api-getstarted/token_exchange_grant_type_id_jag.htm)
- Citadel: [Governance Hub](https://github.com/Azure-Samples/ai-hub-gateway-solution-accelerator) and its
  [publish contract guide](https://github.com/Azure-Samples/ai-hub-gateway-solution-accelerator/blob/main/bicep/infra/citadel-publish-contracts/publish-contract-guide.md)

## Built On + Thanks

- **Pattern inspiration:** Microsoft's APIM policy snippet
  [Request OAuth2 access token from SAP using AAD JWT token](https://github.com/Azure/api-management-policy-snippets/blob/master/examples/Request%20OAuth2%20access%20token%20from%20SAP%20using%20AAD%20JWT%20token.xml)
  (MIT) uses the same chain: managed identity client assertion, OBO to SAML, SAML 2.0 bearer grant, per-user cache. The
  Oracle policy here is written from scratch.
- **[Citadel Governance Hub](https://github.com/Azure-Samples/ai-hub-gateway-solution-accelerator)** (MIT): the
  `mcp-existing` asset shape and the `mcp-usage` / `raise-alert-events` fragments, referenced but not copied.
- **[obo-poc-sa](../obo-poc-sa/README.md):** the Entra validation, protected-resource metadata and `WWW-Authenticate`
  pattern for MCP servers in APIM.
- **[arch-simulation](../.github/skills/arch-simulation/README.md):** the playground template; its provenance is in
  [its NOTICE](../.github/skills/arch-simulation/NOTICE.md).

See [NOTICE.md](NOTICE.md).
