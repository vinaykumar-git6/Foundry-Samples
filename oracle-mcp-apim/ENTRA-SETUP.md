# Entra ID setup guide: Oracle MCP server through the Citadel AI Gateway

This guide covers the setup that routes the Oracle MCP server used by Copilot Studio through the Citadel AI Gateway
(Azure API Management), with Microsoft Entra ID single sign-on. It lists what to configure in the Microsoft Entra
admin center and the Azure portal, and what the Oracle team needs to share and configure.

> **Before go-live:** run the validation in [section 6](#6-validate-before-go-live) before you change the Copilot
> Studio tool. Until it passes, the tool's current Oracle OAuth configuration keeps working unchanged.

## 1. What you're setting up

![Setup overview: Copilot Studio, Microsoft Entra ID, the Citadel AI Gateway, Oracle IAM and the Oracle MCP server, with the numbered steps below](entra-setup-overview.png)

1. Copilot Studio signs the user in with **Entra ID** (one-time **Allow**, no Oracle sign-in). It calls the Citadel
   gateway with an Entra token issued for the **gateway app**.
2. The gateway checks the token's tenant, audience, scope `Oracle.Mcp.Invoke`, app role `Oracle.Mcp.User` and the
   calling connector.
3. On behalf of the same user, the gateway asks Entra for a SAML assertion for the **existing Oracle SSO enterprise
   app**. The gateway proves its identity with a managed identity, so no client secret is involved.
4. Oracle IAM exchanges the assertion for an Oracle access token for the same user (SAML 2.0 bearer grant). The gateway
   calls the Oracle MCP server with that token, so Oracle roles still decide what each user can do.

The detailed request sequence, including token caching, is in the setup README and in
[target-architecture.png](target-architecture.png).

The setup uses these objects (rename them to suit your naming standard):

<!-- widths: 26,20,12,42 -->
| Object | Where | New or existing | Purpose |
|---|---|---|---|
| **Gateway app**, for example *Oracle MCP Gateway (Citadel)* | Entra app registration | New | Audience of users' tokens at the gateway; requests SAML assertions for Oracle |
| **Connector app**, for example *Copilot Studio Oracle MCP Connector* | Entra app registration | New | Signs users in from Copilot Studio |
| **Oracle SSO app** | Entra enterprise application | Existing | Today's Oracle single sign-on; its SAML trust is reused |
| **APIM managed identity**, for example *uami-apim-oracle-mcp* | Azure user-assigned managed identity | New | The gateway app's credential, instead of a secret |
| **Oracle APIM client**, for example *apim-oracle-mcp* | Oracle confidential application | New | Lets the gateway redeem SAML assertions at Oracle IAM |
| **Oracle MCP users group** | Entra security group | New or existing | Employees allowed to use the Oracle MCP tool |

## 2. Who does what

<!-- widths: 22,34,44 -->
| Team | Tasks | Roles needed |
|---|---|---|
| Oracle team | [Section 3](#3-oracle-team-share-and-configure) | Identity domain administrator, or application administrator |
| Entra admin | [Steps 2 to 7](#4-azure-portal-and-microsoft-entra-steps) | **Application Developer** to create apps; **Cloud Application Administrator** for consent and assignment; **Conditional Access Administrator** for step 7 |
| Citadel platform team | Steps 1, 8 and 9 | **Contributor** on the Citadel resource group, **Key Vault Secrets Officer**, **API Management Service Contributor** |
| Copilot Studio maker | [Step 10](#5-copilot-studio-connection) | Environment maker, in an environment whose data policy allows the custom connector |

Assigning groups to an application and Conditional Access require Microsoft Entra ID P1 or P2.

## 3. Oracle team: share and configure

### 3.1 Information to share with the Azure team

Each item is one value for the whole Oracle identity domain, read once. Nothing is created per user: users keep their
existing Oracle accounts, matched to their Entra sign-in by today's SSO mapping (O6).

<!-- widths: 6,22,25,29,18 -->
| # | Item | Where to find it | Example | How to share |
|---|---|---|---|---|
| O1 | Identity domain URL | OCI console → **Identity & Security → Domains** → domain → **Domain URL** | `https://idcs-<id>.identity.oraclecloud.com` | Any channel |
| O2 | Oracle MCP server URL | The **Server URL** configured in Copilot Studio today | `https://<oracle-host>/<path>/mcp` | Any channel |
| O3 | MCP protocol version and transport | Oracle product documentation | `2025-06-18` or later, Streamable HTTP | Any channel |
| O4 | OAuth scopes for the MCP server | The **Scopes** configured in Copilot Studio today | Copy the exact string | Any channel |
| O5 | Oracle's SAML sign-in endpoint: one fixed URL for the domain, already used by today's SSO | The `secure_saml_sp_sso_endpoint` value in `<O1>/.well-known/idcs-configuration` | `https://idcs-<id>.identity.oraclecloud.com:443/fed/v1/sp/sso` | Any channel |
| O6 | Entity ID of the Oracle service provider, and the NameID mapping used for Entra SSO | Domain → **Security → Identity providers** → the Entra provider | Entity ID ending `/fed`; NameID = user name or email | Any channel |
| O7 | Client ID of the Oracle APIM client | [Section 3.2](#32-configure-the-oracle-identity-domain) | 32-character ID | Any channel |
| O8 | Client secret of the Oracle APIM client | [Section 3.2](#32-configure-the-oracle-identity-domain) | Secret | **Secret:** the Oracle admin enters it directly in the Citadel Key Vault, or uses a one-time secure share. Never email or chat |
| O9 | Access token lifetime of the MCP resource | Resource application → OAuth configuration | `3600` seconds | Any channel |
| O10 | Network perimeters or IP allow lists on the domain or MCP server, if any | Domain → **Security → Network perimeters** | IP ranges | Any channel |

Only if you start with the passthrough bridge, where Copilot Studio keeps its Oracle OAuth connection, also share:

<!-- widths: 6,24,30,40 -->
| # | Item | Where to find it | Example |
|---|---|---|---|
| O11 | Access token issuer | Domain **OAuth settings**, or the `iss` claim | `https://identity.oraclecloud.com/` |
| O12 | Audience of MCP tokens | Resource application's primary audience, or the `aud` claim | Resource URL |
| O13 | Client ID used by Copilot Studio today | Copilot Studio tool settings | 32-character ID |

### 3.2 Configure the Oracle identity domain

1. **Integrated applications → Add application → Confidential application**. Name it, for example *apim-oracle-mcp*.
2. In the OAuth configuration, under **Client configuration**:
   - **Allowed grant types:** select **SAML2 assertion** only (Oracle's *Assertion grant type*).
   - **Token issuance policy:** add the same resources and scopes (O4), and the same app roles, as the application
     Copilot Studio uses today.
3. Save and **Activate** the application. Share its client ID (O7) and secret (O8).
4. Keep the Entra SAML identity provider used for SSO active, with the NameID mapping reported in O6. Oracle validates
   the gateway's assertions against it.
5. If network perimeters restrict the domain or the MCP server, allow the gateway's outbound IP addresses
   ([section 3.3](#33-what-the-azure-team-shares-with-the-oracle-team)).
6. Bridge only: **Settings → Domain settings → Access signing certificate → Configure client access**, so the gateway can
   read the token signing keys.

### 3.3 What the Azure team shares with the Oracle team

<!-- widths: 40,60 -->
| Item | Why |
|---|---|
| Outbound public IP addresses of the Citadel API Management instance | Network perimeters or allow lists, if used (O10) |
| Test users and go-live date | Oracle-side support and audit |
| Renewal dates of the Oracle SSO app's SAML signing certificate | The Oracle identity provider must trust the new certificate; this is already part of SSO operations |

## 4. Azure portal and Microsoft Entra steps

Before you start, collect O1, O4, O5 and O6 from the Oracle team. The values each step produces are listed in the
[worksheet](#7-values-worksheet).

### Step 1. Create the APIM managed identity (Azure portal)

1. **Managed Identities → Create**: choose the Citadel subscription, resource group and region; name
   `uami-apim-oracle-mcp` → **Review + create**.
2. Open the identity → **Overview**. Record the **Client ID** and **Object (principal) ID**.
3. Open the Citadel API Management instance → **Security → Managed identities → User assigned → Add** → select the
   identity → **Add**. Leave the system-assigned identity enabled.

### Step 2. Register the gateway app (Entra admin center)

1. **Entra ID → App registrations → New registration**: name *Oracle MCP Gateway (Citadel)*; **Accounts in this
   organizational directory only**; no redirect URI → **Register**. Record the **Application (client) ID** and
   **Directory (tenant) ID**.
2. **Expose an API → Add a scope**: accept the Application ID URI `api://<gateway-app-id>` → **Save and continue**.
   - Scope name `Oracle.Mcp.Invoke`; who can consent **Admins only**.
   - Display name *Invoke the Oracle MCP server*; add a description → **Add scope**.
3. **App roles → Create app role**: display name *Oracle MCP User*; allowed member types **Users/Groups**; value
   `Oracle.Mcp.User`; add a description; keep it enabled → **Apply**.
4. **Manifest**: set `requestedAccessTokenVersion` to `2` inside `api` (in the older manifest view:
   `accessTokenAcceptedVersion`: `2`) → **Save**.
5. **Certificates & secrets → Federated credentials → Add credential**:
   - Scenario **Managed identity** → **Select a managed identity** → `uami-apim-oracle-mcp`.
   - Name `apim-oracle-mcp` → **Add**. The issuer and the audience `api://AzureADTokenExchange` are filled in for you.
   - Don't create a client secret.
6. **API permissions → Add a permission → APIs my organization uses** → search for the Oracle SSO app → **Delegated
   permissions** → `user_impersonation` → **Add permissions**. If the permission isn't listed, complete step 3 first.

### Step 3. Check the existing Oracle SSO app (Entra admin center)

1. **Entra ID → Enterprise applications** → the Oracle SSO app → **Single sign-on → Basic SAML Configuration**:
   - Record the **Identifier (Entity ID)** and confirm it matches O6.
   - The **first** reply URL in the list must equal O5 exactly, including any `:443`, because Entra addresses each
     assertion to that URL and Oracle checks the address. If it doesn't match, add O5 here, then make it first:
     **App registrations → All applications** → the Oracle SSO app → **Manifest** → move O5 to the top of
     `web.redirectUris` (in the older manifest view: `replyUrlsWithType`) → **Save**.
   - Don't change which reply URL is marked **Default**, so browser SSO keeps working as today.
2. Leave **Attributes & Claims**, including the NameID, unchanged.
3. **Entra ID → App registrations → All applications** → the Oracle SSO app → **Expose an API**: confirm a scope
   named `user_impersonation` exists. If it doesn't, **Add a scope** with that name (who can consent: **Admins only**).
   Don't change the Application ID URI, which is the Entity ID.

### Step 4. Restrict who can use the tool (Entra admin center)

1. **Entra ID → Enterprise applications** → *Oracle MCP Gateway (Citadel)* → **Properties** → **Assignment required** =
   **Yes** → **Save**.
2. **Users and groups → Add user/group** → select the Oracle MCP users group → role **Oracle MCP User** → **Assign**.

### Step 5. Register the connector app (Entra admin center)

1. **App registrations → New registration**: name *Copilot Studio Oracle MCP Connector*; single tenant; no redirect
   URI → **Register**. Record the client ID.
2. **API permissions → Add a permission → APIs my organization uses** → *Oracle MCP Gateway (Citadel)* → **Delegated
   permissions** → `Oracle.Mcp.Invoke` → **Add permissions**.
3. **Expose an API → Add a scope**: accept the Application ID URI.
   - Scope name `access_as_user`; who can consent **Admins and users**.
   - Fill in the consent texts → **Add scope**.
4. **Expose an API → Authorized client applications → Add a client application**:
   `fe053c5f-3692-4f14-aef2-ee34fc081cae` (Azure API Connections) → select `access_as_user` → **Add application**.
   If that client doesn't exist in the tenant, an admin
   [provisions it first](https://learn.microsoft.com/power-apps/maker/canvas-apps/add-manage-connections#step-1-provision-microsofts-azure-api-connections-service-principal-in-your-microsoft-entra-tenant).
5. **Certificates & secrets → New client secret**, and record the value; it's shown only once. Alternatively, skip the
   secret and use the connector's managed identity in [step 10](#5-copilot-studio-connection).
6. The **Web** redirect URI is added in step 10, after Copilot Studio shows it.

### Step 6. Grant admin consent (Entra admin center)

A Cloud Application Administrator grants both:

<!-- widths: 8,52,40 -->
| Grant | Where | Permission |
|---|---|---|
| a | App registrations → *Copilot Studio Oracle MCP Connector* → **API permissions → Grant admin consent** | Gateway app, `Oracle.Mcp.Invoke` |
| b | App registrations → *Oracle MCP Gateway (Citadel)* → **API permissions → Grant admin consent** | Oracle SSO app, `user_impersonation` |

Both rows must show **Granted**. Consent only lets tokens represent the signed-in user; Oracle still authorizes every
call.

### Step 7. Align Conditional Access (Entra admin center)

**Entra ID → Conditional Access → Policies**: for each policy that targets the Oracle SSO app, for example one that
requires MFA, add both new apps under **Target resources → Include**. Policies that target **All resources** already
cover them.

The gateway's on-behalf-of call can't show an MFA prompt. The user's sign-in to the connector must already satisfy
these policies, and the claims then carry through to the gateway and to Oracle.

### Step 8. Store the Oracle client secret (Azure portal)

1. Open the Citadel Key Vault → **Objects → Secrets → Generate/Import**: name `oracle-mcp-client-secret`; value O8,
   entered by the Oracle admin or received through a secure channel → **Create**.
2. **Access control (IAM) → Add role assignment → Key Vault Secrets User** → assign it to the identity that API
   Management uses for Key Vault named values (system-assigned or `uami-apim-oracle-mcp`). If the vault uses access
   policies instead, grant **Get** on secrets.

### Step 9. Configure API Management (Azure portal)

1. **APIs → Named values → Add**, one entry per row:

   <!-- widths: 34,46,20 -->
   | Name | Value | Type |
   |---|---|---|
   | `entra-tenant-id` | Directory (tenant) ID | Plain |
   | `oracle-gateway-app-id` | Gateway app client ID | Plain |
   | `oracle-connector-app-id` | Connector app client ID | Plain |
   | `apim-uami-client-id` | Managed identity client ID | Plain |
   | `oracle-sso-entity-id` | Entity ID from step 3; prefix `spn:` if it has no scheme such as `https:` | Plain |
   | `oracle-token-url` | `<O1>/oauth2/v1/token` | Plain |
   | `oracle-client-id` | O7 | Plain |
   | `oracle-client-secret` | `oracle-mcp-client-secret` from step 8 | **Key vault** |
   | `oracle-mcp-scopes` | O4 | Plain |
   | `oracle-assertion-encoding` | `base64url`, or `base64` if validation step 2 requires it | Plain |

2. **APIs → MCP servers → Create MCP server → Expose an existing MCP server**:
   - MCP server base URL: O2. Transport: **Streamable HTTP**.
   - Name `oracle-mcp`. Base path `mcp/oracle-mcp` → **Create**.

   With Citadel's publish contract, add an `mcp-existing` asset with the same values instead.
3. Open the MCP server → **Policies**. Paste the policy file `oracle-mcp-entra-policy.xml`, provided with this guide →
   **Save**.
4. Keep request and response payload logging off for this API, because logging breaks MCP streaming.
5. Record the MCP server URL: `https://<apim-gateway>/mcp/oracle-mcp`.

## 5. Copilot Studio connection

### Step 10. Create the tool and connector

1. **Copilot Studio → agent → Tools → Add a tool → New tool → Model Context Protocol**:
   - Server URL: the MCP server URL from step 9.
   - Authentication: **OAuth 2.0 → Manual**, with the connector app's client ID and secret.
   - Authorization URL `https://login.microsoftonline.com/<tenant-id>/oauth2/v2.0/authorize`.
   - Token URL template and Refresh URL `https://login.microsoftonline.com/<tenant-id>/oauth2/v2.0/token`.
   - Scopes `api://<gateway-app-id>/Oracle.Mcp.Invoke`.

   Select **Create**, copy the callback URL, and leave the wizard open.
2. Entra: *Copilot Studio Oracle MCP Connector* → **Authentication → Add a platform → Web** → paste the callback URL
   → **Configure**.
3. **Power Apps → Custom connectors** → the new connector → **Security**:
   - Identity provider **Microsoft Entra ID**. Resource URL `api://<gateway-app-id>`.
   - **Enable on-behalf-of login = true**. Scope as above.
   - Optional, no secret: **Enable Service Principal Support → Use Managed Identity**.
   - **Update connector**. If the redirect URL shown differs from the callback URL, add it to the connector app too.
4. If you enabled the managed identity, the connector now shows an **Issuer** and **Subject**. On the connector app, go
   to **Certificates & secrets → Federated credentials → Add credential** and choose scenario **Other issuer**. Enter
   that issuer and subject, with the connector's name as the credential name.
5. Back in the wizard: **Next → Create new connection → Add to agent**. Share the connector with users (**Can view**).

## 6. Validate before go-live

Run checks 1 to 3 with a test user before step 10. A PowerShell test script for them is provided separately.

<!-- widths: 6,40,54 -->
| # | Check | Expected |
|---|---|---|
| 1 | Entra on-behalf-of from the gateway app, requesting a SAML assertion for the Oracle SSO app | The assertion's NameID is the user's Oracle login, and its Recipient equals O5 |
| 2 | Oracle SAML 2.0 bearer grant with the Oracle APIM client | An Oracle access token whose subject is the same user |
| 3 | Oracle MCP server with that token: `initialize`, `tools/list`, one read-only tool | Protocol `2025-06-18` or later; tools listed; the tool returns no error |
| 4 | Anonymous call to the gateway URL | `401` with a `WWW-Authenticate` header |
| 5 | User outside the Oracle MCP users group | Sign-in fails with `AADSTS50105`; the gateway is never called |
| 6 | Copilot Studio test pane | The tool works after a one-time **Allow** |
| 7 | **Entra ID → Monitoring → Sign-in logs → non-interactive** | Connector app → gateway app, then gateway app → Oracle SSO app, both for the test user |
| 8 | Oracle audit | Calls attributed to the test user, through the Oracle APIM client |

## 7. Values worksheet

<!-- widths: 30,20,26,24 -->
| Item | Produced by | Used in | Value |
|---|---|---|---|
| Directory (tenant) ID | Step 2 | Step 9, step 10 | |
| Gateway app client ID | Step 2 | Step 9, step 10 | |
| Connector app client ID | Step 5 | Step 9, step 10 | |
| Connector app secret, if used | Step 5 | Step 10 only, never stored elsewhere | (don't record here) |
| Managed identity client ID | Step 1 | Step 9 | |
| Oracle SSO app Entity ID | Step 3 | Step 9 | |
| Oracle MCP users group | Step 4 | Step 4 | |
| Identity domain URL (O1) | Oracle team | Step 9 | |
| Oracle MCP server URL (O2) | Oracle team | Step 9 | |
| Scopes (O4) | Oracle team | Step 9 | |
| Oracle SAML sign-in endpoint (O5) | Oracle team | Step 3 | |
| Oracle APIM client ID (O7) | Oracle team | Step 9 | |
| Oracle APIM client secret (O8) | Oracle team | Step 8 (Key Vault only) | (don't record here) |
| API Management outbound IP addresses | Citadel team | Oracle team (3.3) | |
| Gateway MCP server URL | Step 9 | Step 10 | |

## 8. Troubleshooting

<!-- widths: 28,38,34 -->
| Error | Meaning | Fix |
|---|---|---|
| `AADSTS65001` | Consent missing | Step 6, grant a or b |
| `AADSTS50105` | User not assigned to the gateway app | Add the user to the group (step 4) |
| `AADSTS500011` | Entra can't find the Oracle SSO app by that identifier | Check `oracle-sso-entity-id`; add the `spn:` prefix if the Entity ID has no scheme |
| `AADSTS70021` | No matching federated credential | Step 2.5: the managed identity must be `uami-apim-oracle-mcp` |
| `AADSTS50076`, `AADSTS50079` or `interaction_required` | Conditional Access needs MFA that the token doesn't carry | Step 7 |
| `AADSTS50011` | Redirect URI mismatch | Step 10.2 and 10.3: add the exact URL as a **Web** redirect |
| `AADSTS7000215` | Wrong connector secret | Create a new secret (step 5.5) and update the connector |
| Oracle `invalid_grant` | Oracle rejected the assertion | Check the first reply URL (step 3) against O5, the NameID mapping (O6), and the `oracle-assertion-encoding` value |
| Oracle `unauthorized_client` | Grant type not enabled | Section 3.2, step 2 |
| `401` or `403` from the Oracle MCP server | Oracle doesn't accept tokens from the Oracle APIM client | Give it the same resources and app roles as the Copilot Studio app (section 3.2) |

## References

- [Expose and govern an existing MCP server in API Management](https://learn.microsoft.com/azure/api-management/expose-existing-mcp-server)
- [Secure access to MCP servers in API Management](https://learn.microsoft.com/azure/api-management/secure-mcp-servers)
- [On-behalf-of flow: SAML assertions obtained with an OBO flow](https://learn.microsoft.com/entra/identity-platform/v2-oauth2-on-behalf-of-flow#saml-assertions-obtained-with-an-oauth20-obo-flow)
- [Configure an application to trust a managed identity](https://learn.microsoft.com/entra/workload-id/workload-identity-federation-config-app-trust-managed-identity)
- [Copilot Studio: connect to an existing MCP server](https://learn.microsoft.com/microsoft-copilot-studio/mcp-add-existing-server-to-agent)
- [Copilot Studio: OBO authentication for custom connectors](https://learn.microsoft.com/microsoft-copilot-studio/advanced-custom-connector-on-behalf-of)
- [Grant tenant-wide admin consent](https://learn.microsoft.com/entra/identity/enterprise-apps/grant-admin-consent)
- [Oracle IAM: Assertion grant type](https://docs.oracle.com/en-us/iaas/Content/Identity/api-getstarted/AssertGT.htm)
