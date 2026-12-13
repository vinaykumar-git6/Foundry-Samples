# Customer guide: expose APIs hosted on AKS as secured MCP servers with Azure API Management and Microsoft Entra ID

| | |
|---|---|
| **Audience** | Identity administrators, API Management and platform (AKS) teams, application owners |
| **Outcome** | REST APIs running on Azure Kubernetes Service (AKS) are published as **MCP servers** in **Azure API Management (APIM)**. Every hop is authenticated with a **Microsoft Entra ID JWT**, and the backend never sees the caller's token. |
| **Pattern** | Generic: one pass through this guide onboards one API. [Part F](#part-f--onboard-the-next-api-repeatable-checklist) repeats it for every further API. |
| **Reference implementation** | This repository (`afg-customer-mcp`). It implements every step with scripts (`setup.ps1`) and has a working agent, policies, in-code JWT validation and a SoapUI test project. |

---

## Contents

1. [Architecture and token flow](#1-architecture-and-token-flow)
2. [Choose the caller identity model](#2-choose-the-caller-identity-model)
3. [Permissions needed](#3-permissions-needed)
4. [Plan: naming and the value worksheet](#4-plan-naming-and-the-value-worksheet)
5. [Part A: Microsoft Entra ID setup](#part-a--microsoft-entra-id-setup)
6. [Part B: AKS: expose the API privately and validate the JWT in code](#part-b--aks-expose-the-api-privately-and-validate-the-jwt-in-code)
7. [Part C: API Management setup](#part-c--api-management-setup)
8. [Part D: Client application](#part-d--client-application)
9. [Part E: Test and verify](#part-e--test-and-verify)
10. [Part F: Onboard the next API (repeatable checklist)](#part-f--onboard-the-next-api-repeatable-checklist)
11. [Variations](#11-variations)
12. [Operations, security hardening and troubleshooting](#12-operations-security-hardening-and-troubleshooting)
13. [Appendix: policies, commands, references](#13-appendix)

---

## 1. Architecture and token flow

```mermaid
flowchart LR
    subgraph CLIENT["Client application (agent, app, partner system)"]
        C["MCP client"]
    end
    subgraph ENTRA["Microsoft Entra ID"]
        E3["App: client<br/>certificate credential"]
        E1["App: MCP server<br/>app role Mcp.Customers.Read"]
        E2["App: backend API<br/>app role Customers.Read.All"]
    end
    subgraph APIM["Azure API Management"]
        M["MCP server /customers-mcp/mcp<br/>validate token 1"]
        R["REST API from OpenAPI<br/>validate token 1, swap to token 2"]
    end
    subgraph AKS["AKS (private network)"]
        I["Internal ingress or internal load balancer"]
        P["API pods<br/>validate token 2 in code"]
    end
    C -- "1. client credentials with certificate" --> E3
    C -- "2. Bearer token 1" --> M
    M -- "3. tool call = REST operation" --> R
    R -- "4. managed identity token request" --> E2
    R -- "5. Bearer token 2" --> I --> P
```

| Token | Issued by | Issued to | Audience (`aud`) | Authorization claim | Checked by |
|---|---|---|---|---|---|
| **#1** | Microsoft Entra ID | The **client app** (OAuth 2.0 client credentials, certificate) | MCP server app | `roles` contains `Mcp.<Domain>.Read`, `azp` = client app ID | APIM `validate-azure-ad-token` (MCP server and REST API policies) |
| **#2** | Microsoft Entra ID | **APIM's managed identity** (policy `authentication-managed-identity`) | Backend API app | `roles` contains `<Domain>.Read.All`, `azp` = APIM managed identity app ID | **Your code in AKS** (and optionally the mesh or ingress) |

How the pieces relate inside APIM:
- An **MCP server** created with *Expose an API as an MCP server* has no backend of its own. Each **tool** points to an **operation** of a REST API in APIM.
- On every tool call APIM runs the global (*All APIs*) policy, then the **MCP server policy**, then the **REST API policy**, and then calls the backend.
- Token #2 is attached in the **inbound** section of the REST API policy, because it must be on the request before it is forwarded. The **outbound** section only processes the response.

Key design principles:
- **No token passthrough.** The backend only trusts APIM's identity. The client's token stops at APIM.
- **Separate audiences per hop.** A token for the MCP server can't be replayed against the backend, or the other way round.
- **App roles, with "assignment required".** Entra ID itself refuses to issue tokens to callers that aren't assigned a role.
- **Defense in depth.** A private network path from APIM to AKS, *plus* JWT validation in the API code.
- **No secrets.** The client uses a certificate, APIM uses a managed identity, and AKS only needs public signing keys to validate.

---

## 2. Choose the caller identity model

Choose the model before you start. Only Part D and the claim check in the MCP server policy change between models.

| Caller | Typical case | Token #1 obtained with | MCP policy checks | Covered in |
|---|---|---|---|---|
| **A. Application without a Microsoft user identity** (default in this guide) | External or partner application, its users have no Microsoft account, back-end agents and daemons | **Client credentials** with a **certificate** (`scope = api://<mcp-app-id>/.default`) | `roles` + `azp` | Parts A–E |
| **B. Signed-in Entra ID users** | Internal staff, Copilot, VS Code, internal agents acting for a user | Authorization code + PKCE, or on-behalf-of | `scp` (delegated scope) + `azp` | [§11.1](#111-callers-with-entra-id-user-identities-delegated) |
| **C. Users from another identity provider** | Customer or partner identity system (Entra External ID, Azure AD B2C, other OIDC) | Their IdP | `validate-jwt` with their OpenID configuration | [§11.2](#112-callers-from-another-identity-provider) |

> **Why model A for external apps:** the users can't sign in with Microsoft, so the *application* is the authenticated
> principal and it authorizes its own users. Entra ID verifies only "is this the registered, trusted client application?".

---

## 3. Permissions needed

### 3.1 People (one-time setup)

| Task | Minimum Microsoft Entra role | Minimum Azure RBAC role and scope | Notes |
|---|---|---|---|
| Create app registrations | **Application Developer** (registrations they create), or **Application Administrator / Cloud Application Administrator** | – | If *Users can register applications* is **No** in the tenant, Application Developer is required |
| Create app roles and App ID URIs, upload certificates to app registrations | Owner of the app registration, **or** Application Administrator / Cloud Application Administrator | – | |
| Set *Assignment required* on enterprise applications | Application Administrator / Cloud Application Administrator (or owner of the service principal) | – | |
| **Grant admin consent** for application permissions (app roles) on **your own APIs** | **Cloud Application Administrator** or **Application Administrator** | – | Only Microsoft Graph application permissions need **Privileged Role Administrator** |
| **Assign an app role to APIM's managed identity** (Microsoft Graph or CLI only) | **Cloud Application Administrator** or **Application Administrator** | – | The portal has no UI for assigning app roles to managed identities ([A4](#a4-give-apims-managed-identity-the-backend-api-role)) |
| Enable APIM managed identity, create backends, APIs, MCP servers and policies, named values | – | **API Management Service Contributor** on the APIM instance | Reader on the resource group helps for navigation |
| Network from APIM to AKS (VNet, peering, NSG, private DNS) | – | **Network Contributor** on the VNets / resource groups involved | |
| Deploy the API to AKS (Deployments, Services, Ingress, config) | – | **Azure Kubernetes Service RBAC Writer** on the namespace (Azure RBAC for Kubernetes), or the equivalent Kubernetes RBAC | Plus **Azure Kubernetes Service Cluster User Role** to get credentials |
| Create the client certificate in Key Vault | – | **Key Vault Certificates Officer** on the vault | Recommended way to generate the certificate |
| Diagnostics (Application Insights / Log Analytics for APIM) | – | **Monitoring Contributor** or Contributor on the target resources | |

### 3.2 Workload identities (runtime) – least privilege

| Identity | Gets | Does **not** get |
|---|---|---|
| **APIM system-assigned managed identity** | App role `<Domain>.Read.All` on **each backend API app** it fronts. (If APIM reads certificates from Key Vault: *Key Vault Secrets User* on that vault.) | No Azure RBAC on AKS, no Microsoft Graph permissions |
| **Client application** (service principal) | App role `Mcp.<Domain>.Read` on the MCP server app(s) it may call | No access to backend API apps, no Graph permissions (remove the default *User.Read*) |
| **AKS workload** | Nothing for validation (it only downloads public signing keys from `login.microsoftonline.com`) | – |

---

## 4. Plan: naming and the value worksheet

Use one naming convention and record every value. You will paste these IDs into policies and configuration.

**Recommended convention** (replace `<domain>` with the business capability, for example `customers` or `orders`):

| Object | Name pattern | Example |
|---|---|---|
| Backend API app registration | `api-<domain>-<env>` | `api-customers-prd` |
| Backend API app role (for APIM) | `<Domain>.Read.All` / `<Domain>.ReadWrite.All` | `Customers.Read.All` |
| MCP server app registration | `mcp-<domain>-<env>` (or one shared `mcp-gateway-<env>`, see [§F.1](#f1-granularity-choices)) | `mcp-customers-prd` |
| MCP app role (for clients) | `Mcp.<Domain>.Read` / `Mcp.<Domain>.Write` | `Mcp.Customers.Read` |
| Client app registration | `client-<consumer>-<env>` (one per consuming application) | `client-partnerx-agent-prd` |
| APIM backend | `be-<domain>-aks` | `be-customers-aks` |
| APIM REST API (and path) | `<domain>-api` | `customers-api` |
| APIM MCP server (and path) | `<domain>-mcp` | `customers-mcp` |

**Worksheet**: fill in as you go.

| # | Value | Where you get it | Your value |
|---|---|---|---|
| W1 | Tenant ID | Entra admin center → Overview | |
| W2 | Backend API app: **Application (client) ID** | A1 | |
| W3 | Backend API app: **service principal object ID** | A2 (Enterprise applications → Object ID) | |
| W4 | Backend API app role ID (`<Domain>.Read.All`) | A1 (Manifest → `appRoles[].id`) | |
| W5 | APIM managed identity: **object (principal) ID** | A3 | |
| W6 | APIM managed identity: **application ID** | A3 | |
| W7 | MCP server app: Application (client) ID | A5 | |
| W8 | Client app: Application (client) ID | A6 | |
| W9 | Client certificate thumbprint | A6 | |
| W10 | AKS API private URL (HTTPS) | Part B | |
| W11 | APIM gateway URL | APIM → Overview | |

---

## Part A – Microsoft Entra ID setup

All steps use the **Microsoft Entra admin center** (<https://entra.microsoft.com>) unless the Azure portal is stated.

### A1. Register the backend API (one per AKS API)

1. **Identity → Applications → App registrations → + New registration.**
   - **Name:** `api-customers-prd`
   - **Supported account types:** *Accounts in this organizational directory only (Single tenant)*
   - **Redirect URI:** leave empty → **Register**.
   - Record the **Application (client) ID** → **W2**.
2. **Expose an API → Application ID URI → Add.** Keep the default `api://<W2>` → **Save**.
   *Don't add any scope here.* Only applications call this API.
3. **App roles → + Create app role:**
   - **Display name:** `Read customers (app-only)`
   - **Allowed member types:** **Applications**
   - **Value:** `Customers.Read.All`
   - **Description:** `Allows the calling application to read customer data.`
   - **Do you want to enable this app role?** ✔ → **Apply**.
   - Add `Customers.ReadWrite.All` the same way if the API has write operations exposed as tools.
4. **Manifest:** find the `api` section and set `"requestedAccessTokenVersion": 2` → **Save**.
   (In the legacy *AAD Graph* manifest format this property is `accessTokenAcceptedVersion: 2`.)
   Tokens then have issuer `https://login.microsoftonline.com/<tenant>/v2.0` and `aud` = `<W2>`.
5. In the same manifest, copy the `id` of the app role → **W4**.

### A2. Require role assignment on the backend API

1. **Identity → Applications → Enterprise applications** → set the filter **Application type = All applications** → open `api-customers-prd`.
2. Record the **Object ID** → **W3**.
3. **Properties → Assignment required? = Yes → Save.**
   Entra ID now refuses to issue a token for this API to any principal that hasn't been assigned an app role
   (error `AADSTS501051`).

### A3. Enable APIM's managed identity (Azure portal)

1. **Azure portal → your API Management instance → Security → Managed identities → System assigned → Status = On → Save → Yes.**
2. Record the **Object (principal) ID** → **W5**.
3. Find its **application ID**: **Entra admin center → Enterprise applications → Application type = Managed Identities** → search the APIM name → record the **Application ID** → **W6**.
   (The backend code checks this value in the `azp`/`appid` claim.)

### A4. Give APIM's managed identity the backend API role

> The portal can't assign **app roles to managed identities**. Run this once in **Azure Cloud Shell**
> (portal toolbar → Cloud Shell → Bash), signed in as a Cloud Application Administrator or Application Administrator.

```bash
API_SP_ID="<W3>"; APIM_MI_ID="<W5>"; ROLE_ID="<W4>"
az rest --method post \
  --url "https://graph.microsoft.com/v1.0/servicePrincipals/$API_SP_ID/appRoleAssignedTo" \
  --body "{\"principalId\":\"$APIM_MI_ID\",\"resourceId\":\"$API_SP_ID\",\"appRoleId\":\"$ROLE_ID\"}"
```

PowerShell alternative (Microsoft Graph PowerShell):

```powershell
Connect-MgGraph -Scopes AppRoleAssignment.ReadWrite.All,Application.Read.All
New-MgServicePrincipalAppRoleAssignedTo -ServicePrincipalId '<W3>' -PrincipalId '<W5>' -ResourceId '<W3>' -AppRoleId '<W4>'
```

**Verify:** Enterprise applications → `api-customers-prd` → **Users and groups**. The APIM instance appears with the
role `Read customers (app-only)`.

### A5. Register the MCP server

1. **App registrations → + New registration:** name `mcp-customers-prd`, *Single tenant*, no redirect URI → **Register**. Record the ID → **W7**.
2. **Expose an API → Application ID URI → Add →** `api://<W7>` → **Save**.
3. **App roles → + Create app role:** display name `Call customer MCP tools`, **Allowed member types: Applications**, value `Mcp.Customers.Read`, enabled → **Apply**.
4. **Manifest:** `"requestedAccessTokenVersion": 2` → **Save**.
5. **Enterprise applications → `mcp-customers-prd` → Properties → Assignment required? = Yes → Save.**

### A6. Register the client application (model A: no user sign-in)

1. **App registrations → + New registration:** name `client-partnerx-agent-prd`, *Single tenant*, **no redirect URI** → **Register**. Record the ID → **W8**.
2. **Authentication:** don't add platforms. Leave **Allow public client flows = No** (it's a confidential client).
3. **Certificate (recommended over a secret):**
   1. **Azure portal → Key Vault → Objects → Certificates → + Generate/Import**: method **Generate**, name `client-partnerx-agent`, type *Self-signed* (or *issued by an integrated CA*), subject `CN=client-partnerx-agent-prd`, validity 12 months, content type **PKCS #12** → **Create**.
   2. Open the certificate → current version → **Download in CER format** (public part only).
   3. **Entra → App registrations → `client-partnerx-agent-prd` → Certificates & secrets → Certificates → Upload certificate** → choose the `.cer` → **Add**. Record the **thumbprint** → **W9**.
   4. Deliver the private key (PFX) to the client's runtime through *their* secret store. Never send it by email or chat.
      If the client runs in Azure, give its managed identity **Key Vault Secrets User** on the vault instead.
4. **API permissions:**
   1. Remove the default **Microsoft Graph → User.Read** (… → *Remove permission*). The app doesn't need it.
   2. **+ Add a permission → APIs my organization uses →** `mcp-customers-prd` → **Application permissions** → tick `Mcp.Customers.Read` → **Add permissions**.
   3. **Grant admin consent for <tenant> → Yes.** The status turns *Granted*.
      (This is an app role assignment from the client's service principal to the MCP app.)
5. **Optional hardening:** set an **Owners** list, and add **Conditional Access for workload identities** (requires
   Microsoft Entra Workload ID Premium) to restrict the client to known IP ranges.

**Result of Part A**

| App | Exposes | Assigned to |
|---|---|---|
| `api-customers-prd` | `Customers.Read.All` | APIM managed identity only |
| `mcp-customers-prd` | `Mcp.Customers.Read` | `client-partnerx-agent-prd` only |
| `client-partnerx-agent-prd` | nothing | – |

---

## Part B – AKS: expose the API privately and validate the JWT in code

### B1. Network path from APIM to AKS (choose one)

| Option | APIM tier | How | When |
|---|---|---|---|
| **Private (recommended)** | Developer / Premium (VNet injection, *External* or *Internal* mode), Standard v2 / Premium v2 (VNet integration for outbound) | Expose the API through an **internal** ingress (for example the AKS *application routing* add-on with an internal NGINX controller, or Application Gateway for Containers) or a Service of type LoadBalancer with `service.beta.kubernetes.io/azure-load-balancer-internal: "true"`. Peer the VNets, add private DNS, and allow only the APIM subnet in the NSG. | Production |
| Public endpoint with allow-list | Any MCP-capable tier | Public ingress, allow only APIM's outbound IP(s) at the ingress or NSG. JWT validation stays mandatory. | Proof of concept, or when private networking isn't possible yet |

Use **HTTPS** between APIM and the ingress. If the ingress certificate comes from a private CA, upload the CA certificate
in **APIM → Security → Certificates → CA certificates** (classic tiers), or configure the backend's TLS settings.

### B2. Make the API's OpenAPI definition available

APIM builds the MCP tools from the API's **operations**, so the definition matters:
- Every operation needs a stable **`operationId`** (it becomes the tool name, for example `get-customer`) and a good **`description`** (the model reads it to choose the tool).
- Use OpenAPI 3.0.x (or 2.0) JSON/YAML. Export it from the build, or serve it on an internal URL.
- Expose only read operations as tools at first. Add write operations only with a separate `…Write` role.

### B3. Validate token #2 in the API code

Validate on **every** request (except anonymous health probes). Use your framework's standard JWT middleware. Don't
write your own parsing.

| Check | Expected value | Fail with |
|---|---|---|
| Signature | RS256, key from `https://login.microsoftonline.com/<W1>/discovery/v2.0/keys` (cache it, refresh on unknown `kid`) | 401 |
| `iss` | `https://login.microsoftonline.com/<W1>/v2.0` (also accept `https://sts.windows.net/<W1>/` if v1 tokens are possible) | 401 |
| `aud` | `<W2>` (also accept `api://<W2>`) | 401 |
| `tid` | `<W1>` | 401 |
| `exp` / `nbf` | Within the validity window (≤ 5 min clock skew) | 401 |
| `roles` | Contains `Customers.Read.All` (write endpoints: `Customers.ReadWrite.All`) | 403 |
| `azp` (v2) / `appid` (v1) | `<W6>`, APIM's managed identity. This pins the API to APIM. | 403 |

Framework building blocks: **.NET** `Microsoft.Identity.Web` (`AddMicrosoftIdentityWebApi` + `RequireRole`) ·
**Java** Spring Security `oauth2-resource-server` (issuer + custom audience/claim validators) ·
**Node.js** `jose` (`createRemoteJWKSet` + `jwtVerify`) · **Python** `PyJWT` with `PyJWKClient`
(reference: [customer-api/app/auth.py](../customer-api/app/auth.py)).

Configuration through environment variables keeps the code generic:

```yaml
# Deployment excerpt
env:
  - name: ENTRA_TENANT_ID          # W1
    value: "<tenant-id>"
  - name: ENTRA_API_APP_ID         # W2
    value: "<api-app-id>"
  - name: REQUIRED_ROLE
    value: "Customers.Read.All"
  - name: ALLOWED_CALLER_APP_IDS   # W6 (comma-separated if several gateways)
    value: "<apim-managed-identity-app-id>"
```

Platform-level alternative: if you run the **Istio-based service mesh add-on**, `RequestAuthentication` +
`AuthorizationPolicy` can enforce issuer, audience and claims before traffic reaches the pod. Keep the in-code checks
as well (defense in depth).

---

## Part C – API Management setup

All steps use the **Azure portal → your API Management instance**.

### C0. Prerequisites

- **Tier:** MCP servers need **Developer, Basic, Basic v2, Standard, Standard v2, Premium or Premium v2** (not Consumption).
- MCP server features are **not supported in APIM workspaces**: create them at service level.
- The network path to AKS from [B1](#b1-network-path-from-apim-to-aks-choose-one) works (APIM can resolve and reach `<W10>`).
- **Logging rule for MCP:** if diagnostics are enabled at **All APIs** scope, open **APIs → All APIs → Settings →
  Diagnostics Logs / Application Insights → Frontend Response → Number of payload bytes to log = 0**. Response-body
  logging breaks MCP streaming. Enable payload logging per API only where it's needed.

### C1. Named values (one place for IDs: reusable across APIs)

**APIs → Named values → + Add** (type *Plain*):

| Name | Value |
|---|---|
| `entra-tenant-id` | W1 |
| `mcp-customers-app-id` | W7 |
| `client-partnerx-app-id` | W8 |
| `api-customers-app-id` | W2 |

Policies reference them as `{{entra-tenant-id}}`. When an ID changes, you edit one named value instead of every policy.

### C2. Backend

**APIs → Backends → + Create new backend:**
- **Name:** `be-customers-aks`
- **Backend hosting type:** *Custom URL*, **Runtime URL:** `<W10>` (for example `https://customers.internal.contoso.com`)
- **Validate certificate chain / name:** ✔ (keep enabled)
- Authorization credentials: **none** (the policy adds the token) → **Create**.

### C3. Import the REST API

1. **APIs → APIs → + Add API → OpenAPI** (from file or URL).
2. **Display name** `Customers API`, **Name** `customers-api`, **API URL suffix** `customers-api` → **Create**.
3. **Settings tab:** **Subscription required = off**. Identity replaces subscription keys; if you also want keys,
   leave it on and give the client a subscription. Set **Web service URL** to `<W10>` → **Save**.
4. **Design tab → All operations → Inbound processing → `</>` (policy code editor)**. Paste the
   [REST API policy](#131-rest-api-policy-validate-token-1-swap-to-token-2) → **Save**.

### C4. Create the MCP server from the API

1. **APIs → MCP Servers → + Create MCP server → Expose an API as an MCP server.**
2. **Backend MCP server:**
   - **API:** `Customers API`
   - **API operations:** select the operations to expose as tools (for example `get-customer`, `search-customers`).
3. **New MCP server:** **Display name** `Customers MCP`, **Name** `customers-mcp`, **Description** (shown to clients).
4. **Products:** optional (only if you also use subscriptions) → **Create**.
5. The **MCP Servers** list shows the **Server URL**: `https://<apim>.azure-api.net/customers-mcp/mcp`.

### C5. MCP server policy

**APIs → MCP Servers → `customers-mcp` → MCP → Policies** → paste the
[MCP server policy](#132-mcp-server-policy-validate-token-1) → **Save**.

Policy rules for MCP servers:
- Never read `context.Response.Body`: it buffers the response and breaks streaming.
- Keep `<base />` in every section so global policies still apply.

### C6. Reuse across APIs (genericity)

- **Named values** (C1) for every ID.
- **Policy fragments** (**APIs → Policy fragments → + Create**) for shared, parameter-free blocks such as error
  shaping, CORS or common rate limits. Include them with `<include-fragment fragment-id="…" />`.
- **Infrastructure as code:** keep each policy as a template with a few parameters (tenant, client app ID(s), MCP app ID,
  backend app ID, role names) and deploy with Bicep/Terraform/CLI. See `apim/*.xml` and `setup.ps1` in this repo.

---

## Part D – Client application

### D1. Get token #1 (client credentials with a certificate)

Request a token from `https://login.microsoftonline.com/<W1>/oauth2/v2.0/token` with
`grant_type=client_credentials`, `client_id=<W8>`, **`scope=api://<W7>/.default`** and a certificate-signed
`client_assertion`. Use a library (MSAL / Azure Identity) instead of hand-building the assertion:

```python
from azure.identity import CertificateCredential
cred = CertificateCredential("<W1>", "<W8>", certificate_path="client.pfx")   # or certificate_data=...
token = cred.get_token("api://<W7>/.default").token                            # cached and auto-renewed
```

The token must contain `aud=<W7>`, `roles=["Mcp.Customers.Read"]` and `azp=<W8>`. Paste it into <https://jwt.ms> to check.

### D2. Call the MCP server

Configure any MCP client (Streamable HTTP) with URL `https://<apim>.azure-api.net/customers-mcp/mcp` and the header
`Authorization: Bearer <token #1>`. Examples:
- **Microsoft Agent Framework** (Python): `MCPStreamableHTTPTool(name=..., url=..., static_headers={"Authorization": f"Bearer {token}"})`.
  Get a fresh token per run. See [agent/app.py](../agent/app.py).
- **VS Code / MCP Inspector:** add an HTTP MCP server with the URL and the `Authorization` header.

---

## Part E – Test and verify

### E1. Positive path

```bash
TOKEN="<token #1>"
curl -s -X POST "https://<apim>.azure-api.net/customers-mcp/mcp" \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'

curl -s -X POST "https://<apim>.azure-api.net/customers-mcp/mcp" \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"get-customer","arguments":{"customerId":"C1001"}}}'
```

You can also use the SoapUI project [soapui/AFG-Customer-MCP-JWT-soapui-project.xml](../soapui/AFG-Customer-MCP-JWT-soapui-project.xml)
(a template with empty properties; the reference implementation's `setup.ps1` writes a filled-in, gitignored
`AFG-Customer-MCP-JWT-soapui-project.local.xml` copy next to it, or fill in the project properties yourself).
It gets token #1 with a certificate, decodes the claims, and calls `initialize`, `tools/list` and `tools/call`.

### E2. Negative tests (all must fail)

| # | Request | Expected |
|---|---|---|
| 1 | MCP call without `Authorization` | **401** from APIM |
| 2 | MCP call with a token for another audience (for example `az account get-access-token`) | **401** from APIM |
| 3 | MCP call with a token from a *different* client app (not listed in `client-application-ids`) | **401** from APIM |
| 4 | Client app without the app role tries to get a token | `AADSTS501051` from Entra ID |
| 5 | Direct call to the REST API path `/customers-api/...` without a valid token #1 | **401** from APIM |
| 6 | Direct call to the AKS ingress from outside the allowed network | Connection refused / **403** |
| 7 | Call to the AKS API with token #1 (wrong audience) from inside the network | **401** from the API |

### E3. Verify token #2 reaches the backend

Log the validated `azp`/`appid` and `roles` claims in the API (never the token). Every request should show
`azp = <W6>`. In APIM you can use **Trace** in the test console for the REST API, or Application Insights request logs.

---

## Part F – Onboard the next API (repeatable checklist)

For each additional AKS API (`<domain>`):

| Step | Action | Who |
|---|---|---|
| F-1 | A1–A2: register `api-<domain>-<env>`, App ID URI, app role `<Domain>.Read.All`, v2 tokens, assignment required | Identity admin |
| F-2 | A4: assign `<Domain>.Read.All` to **the same** APIM managed identity | Identity admin |
| F-3 | A5: register `mcp-<domain>-<env>` with `Mcp.<Domain>.Read` (or add a role to the shared MCP app, see F.1) | Identity admin |
| F-4 | A6 step 4: add the new MCP application permission to each client that needs it → **Grant admin consent** | Identity admin + app owner approval |
| F-5 | B1–B3: private ingress, OpenAPI with `operationId`s, JWT validation configured by env vars (`ENTRA_API_APP_ID`, `REQUIRED_ROLE`, `ALLOWED_CALLER_APP_IDS`) | Platform / API team |
| F-6 | C1–C5: named values, backend, import API, REST policy, MCP server, MCP policy (from the templates) | APIM team |
| F-7 | Part E tests, including all negative tests | API + security |

### F.1 Granularity choices

| Decision | Option 1 | Option 2 | Recommendation |
|---|---|---|---|
| Entra apps for MCP servers | **One per MCP server** (`mcp-customers`, `mcp-orders`) | **One shared** `mcp-gateway` app with a role per server (`Mcp.Customers.Read`, `Mcp.Orders.Read`) | One shared app keeps client setup simple (one audience, one token), with per-server roles enforced in each MCP policy. Use one app per server when servers have different owners or tenants. |
| Entra apps for backends | One per API | One per domain / team | One per API owner boundary |
| Client apps | One per consuming application | Shared across consumers | **Always one per consumer.** It enables audit, revocation and per-client rate limits. |
| Tools per MCP server | All operations | Curated subset | Curated: expose only what the agent needs; separate read and write roles |

---

## 11. Variations

### 11.1 Callers with Entra ID user identities (delegated)

- On the MCP app: **Expose an API → + Add a scope** (for example `Mcp.Customers.Read`, *Admins and users*). Add
  **Authorized client applications** for your known clients.
- The client is a *public* (SPA / desktop: authorization code + PKCE, redirect `http://localhost`) or *web*
  (confidential) app requesting `api://<W7>/Mcp.Customers.Read`.
- In the MCP and REST policies, replace the `roles` claim check with
  `<claim name="scp" match="any" separator=" "><value>Mcp.Customers.Read</value></claim>`.
- If the backend needs the *user's* identity, use the **on-behalf-of** flow instead of `authentication-managed-identity`.
  The backend must then accept delegated tokens (`scp`).

### 11.2 Callers from another identity provider

Replace `validate-azure-ad-token` with `validate-jwt` pointed at the other IdP:

```xml
<validate-jwt header-name="Authorization" failed-validation-httpcode="401" output-token-variable-name="clientToken">
  <openid-config url="https://<their-idp>/.well-known/openid-configuration" />
  <audiences><audience>{{partner-audience}}</audience></audiences>
  <issuers><issuer>{{partner-issuer}}</issuer></issuers>
  <required-claims><claim name="scope" match="any" separator=" "><value>mcp.customers.read</value></claim></required-claims>
</validate-jwt>
```

The rest (token #2 to AKS) is unchanged.

### 11.3 AKS already hosts a native MCP server

Use **MCP Servers → + Create MCP server → Expose an existing MCP server** with the in-cluster MCP endpoint as the
backend. There is no separate REST API in APIM in this case, so put **both** the token #1 validation **and**
`<authentication-managed-identity resource="api://<backend-app-id>" />` in the **MCP server policy's inbound
section**. The AKS MCP server validates token #2 exactly as in [B3](#b3-validate-token-2-in-the-api-code).

---

## 12. Operations, security hardening and troubleshooting

### 12.1 Operations

| Topic | Practice |
|---|---|
| Certificate rotation | Key Vault can auto-renew. Upload the new public certificate to the client app **before** the old one expires (both can coexist), switch the client, then remove the old one. |
| Token caching | APIM caches managed-identity tokens. Clients should cache token #1 until shortly before `exp`. New role assignments appear in tokens only after the current token expires (up to about 1 h). |
| Revocation | Remove the client's app role assignment (Enterprise applications → MCP app → Users and groups), or disable the client's service principal. Tokens that are already issued stay valid until they expire. |
| Rate limiting | `rate-limit-by-key` per client app (`azp`). Add `quota-by-key` for daily limits. |
| Monitoring | APIM → Application Insights / Log Analytics (`GatewayLogs`), per-API diagnostics, alerts on 401/403/5xx spikes. In the API, log `azp`/`appid`, `oid`, operation and correlation ID (never tokens). |
| Change control | Keep app registrations, role assignments and APIM policies in IaC. Review app role assignments quarterly. |

### 12.2 Hardening checklist

- [ ] Assignment required = Yes on **every** API and MCP app
- [ ] Client apps use **certificates**, not secrets; no redirect URIs; no Graph permissions
- [ ] MCP and REST policies validate **tenant, audience, role and client app ID**
- [ ] Backend validates **signature, iss, tid, aud, exp, role and azp/appid**
- [ ] Private network path APIM → AKS; ingress not reachable from the internet
- [ ] HTTPS end to end; certificate validation enabled on the APIM backend
- [ ] No response-body logging at *All APIs* scope; no `context.Response.Body` in MCP policies
- [ ] Write tools behind separate `…Write` roles (and human approval in the agent where needed)
- [ ] Owners set on all app registrations; Conditional Access for workload identities where licensed

### 12.3 Troubleshooting

| Symptom | Where | Likely cause | Fix |
|---|---|---|---|
| `AADSTS501051` when the client requests a token | Entra ID | Client not assigned the MCP app role (assignment required) | A6 step 4: add the permission and grant admin consent |
| `AADSTS700027` (client assertion failed signature validation) | Entra ID | Certificate not uploaded, wrong certificate or thumbprint | Re-upload the `.cer`; check the client uses the matching private key |
| `AADSTS500011` resource principal not found | Entra ID | Wrong scope | Use `api://<W7>/.default` |
| **401** from APIM on the MCP call | APIM | Wrong `aud`, other tenant, client app not in `client-application-ids`, `roles` claim missing | Decode the token at jwt.ms; compare with the policy |
| **500** from APIM, error source `authentication-managed-identity` | APIM | Managed identity off, or wrong `resource` (App ID URI) | A3; `resource` must equal the backend App ID URI `api://<W2>` |
| **401** from the AKS API | Backend | v1 vs v2 issuer or audience mismatch, wrong tenant | Accept both `<W2>` and `api://<W2>`; set `requestedAccessTokenVersion = 2` |
| **403** from the AKS API | Backend | APIM managed identity lacks the role, or `ALLOWED_CALLER_APP_IDS` ≠ W6 | A4; check the app ID (not the object ID) |
| Timeout or 5xx from the backend | Network | APIM can't resolve or reach the internal ingress | DNS, VNet peering, NSG rules, TLS certificate chain |
| `tools/list` empty or streaming hangs | APIM | Response payload logging, or `context.Response.Body` used in a policy | C0 logging rule; remove body access |
| New role not effective | Entra ID / APIM | Cached token | Wait for the token to expire, or get a new client token |

---

## 13. Appendix

### 13.1 REST API policy (validate token #1, swap to token #2)

Apply at **APIs → `customers-api` → All operations → Inbound processing**:

```xml
<policies>
  <inbound>
    <base />
    <validate-azure-ad-token tenant-id="{{entra-tenant-id}}" header-name="Authorization"
        failed-validation-httpcode="401" failed-validation-error-message="Unauthorized"
        output-token-variable-name="clientToken">
      <client-application-ids>
        <application-id>{{client-partnerx-app-id}}</application-id>
        <!-- one line per allowed client application -->
      </client-application-ids>
      <audiences>
        <audience>{{mcp-customers-app-id}}</audience>
        <audience>api://{{mcp-customers-app-id}}</audience>
      </audiences>
      <required-claims>
        <claim name="roles" match="any"><value>Mcp.Customers.Read</value></claim>
      </required-claims>
    </validate-azure-ad-token>
    <set-backend-service backend-id="be-customers-aks" />
    <!-- Replaces the Authorization header with a token for the backend API, issued to APIM's managed identity -->
    <authentication-managed-identity resource="api://{{api-customers-app-id}}" />
  </inbound>
  <backend><base /></backend>
  <outbound><base /></outbound>
  <on-error><base /></on-error>
</policies>
```

### 13.2 MCP server policy (validate token #1)

Apply at **APIs → MCP Servers → `customers-mcp` → Policies**:

```xml
<policies>
  <inbound>
    <base />
    <validate-azure-ad-token tenant-id="{{entra-tenant-id}}" header-name="Authorization"
        failed-validation-httpcode="401" failed-validation-error-message="Unauthorized"
        output-token-variable-name="clientToken">
      <client-application-ids>
        <application-id>{{client-partnerx-app-id}}</application-id>
      </client-application-ids>
      <audiences>
        <audience>{{mcp-customers-app-id}}</audience>
        <audience>api://{{mcp-customers-app-id}}</audience>
      </audiences>
      <required-claims>
        <claim name="roles" match="any"><value>Mcp.Customers.Read</value></claim>
      </required-claims>
    </validate-azure-ad-token>
    <!-- per-client rate limit (azp = calling application) -->
    <rate-limit-by-key calls="60" renewal-period="60"
        counter-key="@(((Jwt)context.Variables[&quot;clientToken&quot;]).Claims.GetValueOrDefault(&quot;azp&quot;, &quot;unknown&quot;))" />
  </inbound>
  <backend><base /></backend>
  <outbound><base /></outbound>
  <on-error>
    <base />
    <choose>
      <when condition="@(context.LastError != null &amp;&amp; context.LastError.Source == &quot;validate-azure-ad-token&quot;)">
        <set-header name="WWW-Authenticate" exists-action="override">
          <value>Bearer error="invalid_token"</value>
        </set-header>
      </when>
    </choose>
  </on-error>
</policies>
```

### 13.3 Useful Graph / CLI commands

```bash
# Who holds a role on an API (service principal object ID = W3)?
az rest --method get --url "https://graph.microsoft.com/v1.0/servicePrincipals/<W3>/appRoleAssignedTo" \
  --query "value[].{principal:principalDisplayName, type:principalType, role:appRoleId}" -o table

# Remove an assignment
az rest --method delete --url "https://graph.microsoft.com/v1.0/servicePrincipals/<W3>/appRoleAssignedTo/<assignment-id>"

# Require assignment on an enterprise application
az rest --method patch --url "https://graph.microsoft.com/v1.0/servicePrincipals/<sp-object-id>" \
  --body '{"appRoleAssignmentRequired": true}'
```

### 13.4 References

- Expose a REST API in API Management as an MCP server: <https://learn.microsoft.com/azure/api-management/export-rest-mcp-server>
- Expose an existing MCP server: <https://learn.microsoft.com/azure/api-management/expose-existing-mcp-server>
- Secure access to MCP servers in API Management: <https://learn.microsoft.com/azure/api-management/secure-mcp-servers>
- `validate-azure-ad-token` policy: <https://learn.microsoft.com/azure/api-management/validate-azure-ad-token-policy>
- `authentication-managed-identity` policy: <https://learn.microsoft.com/azure/api-management/authentication-managed-identity-policy>
- Add app roles to an application: <https://learn.microsoft.com/entra/identity-platform/howto-add-app-roles-in-apps>
- Assign an app role to a managed identity: <https://learn.microsoft.com/entra/identity/managed-identities-azure-resources/how-to-assign-app-role-managed-identity>
- Grant tenant-wide admin consent: <https://learn.microsoft.com/entra/identity/enterprise-apps/grant-admin-consent>
- Microsoft identity platform certificate credentials: <https://learn.microsoft.com/entra/identity-platform/certificate-credentials>
- API Management with microservices in AKS: <https://learn.microsoft.com/azure/api-management/api-management-kubernetes>
