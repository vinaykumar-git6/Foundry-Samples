# Entra setup guide

Step-by-step guide to the Microsoft Entra ID configuration behind obo-poc-sa: what each script creates
in Entra, which role you need, how to do it in the portal instead, and how to check it worked.

For the architecture, see [ARCHITECTURE.md](ARCHITECTURE.md). For running the app, see [README.md](README.md).

---

## 1. The identities and how they connect

Four Entra identities take part. Each arrow is a **delegated permission** that needs **admin consent**
(granted in step 3). Delegated means every token still represents the signed-in user, so each user
only ever sees what their own Azure RBAC allows.

```mermaid
flowchart LR
    U["User<br/>(Azure Portal account)"] -->|"signs in"| C["App registration<br/>#lt;client-app-name#gt;<br/>(public client, SPA + desktop)"]
    C -->|"grant a<br/>access_agent"| B["Agent blueprint<br/>(created by Foundry)"]
    B -.->|"agent instance"| A["Agent identity<br/>(created by Foundry)"]
    A -->|"grant b<br/>Mcp.Tools.ReadWrite"| S["App registration<br/>#lt;mcp-server-app-name#gt;"]
    S -->|"grant c<br/>user_impersonation"| ARM["Azure Resource Manager"]
    S -->|"grant c<br/>user_impersonation"| ST["Azure Storage"]
    MI["Managed identity<br/>#lt;aca-name#gt;-storage-managed-identity"] -.->|"federated credential<br/>(no secret)"| S
```

| Identity | Type | Created by | Role in the flow |
|---|---|---|---|
| `<client-app-name>` | App registration (public client) | [2-setup-agent.ps1](2-setup-agent.ps1) | Users sign in here (browser UI and `client.py`); gets token T1 for the agent |
| `…-<agent-name>-…-AgentIdentityBlueprint` | Agent identity blueprint | Foundry (when step 2 creates the agent) | Audience of T1; exposes scope `access_agent` |
| `…-<agent-name>-AgentIdentity` | Agent identity (`servicePrincipalType: ServiceIdentity`) | Foundry | Exchanges T1 for T2 (OBO) to call the MCP server |
| `<mcp-server-app-name>` | App registration + service principal | [1-deploy-mcp-server.ps1](1-deploy-mcp-server.ps1) (Bicep) | Validates T2; exchanges it for T3/T4 (OBO) to call ARM / Storage |
| `<aca-name>-storage-managed-identity` | User-assigned managed identity (Azure) | step 1 (Bicep) | Credential of the MCP server app via federation — no client secret |
| `<template-client-app-name>` | App registration | step 1 (template) | Template's own test client. **Not used** by this POC |

No app has a client secret or certificate. No Microsoft Graph permissions are requested.

---

## 2. Who needs which role

| Step | Script | Entra role needed | Azure role needed |
|---|---|---|---|
| 1 | [1-deploy-mcp-server.ps1](1-deploy-mcp-server.ps1) | Permission to create app registrations: none if *Users can register applications* = **Yes** (default), otherwise **Application Developer** | **Contributor** on the subscription; **User Access Administrator** (or Owner) to assign the demo data role; **API Management Service Contributor** on the APIM instance |
| 2 | [2-setup-agent.ps1](2-setup-agent.ps1) | Same as step 1 (creates `<client-app-name>`) | A role on the Foundry project that can create agents **and** project connections (for example Contributor); **API Management Service Contributor** on the APIM instance (pins the policy to the agent identity) |
| 3 | [3-grant-consent.ps1](3-grant-consent.ps1) | **Cloud Application Administrator** (least privileged). Also accepted: Application Administrator, AI Administrator, Privileged Role Administrator, Global Administrator | – |
| 4 | [4-setup-web.ps1](4-setup-web.ps1) | **Owner** of `<client-app-name>` (the creator from step 2 is owner), or Cloud Application Administrator / Application Administrator | – |
| 5 | [5-connect-storage.ps1](5-connect-storage.ps1) | None | Network Contributor on `<resource-group>`; rights to approve the private endpoint on the target account |
| Use | browser UI | **None** | **Reader** to list accounts; **Storage Blob Data Reader** to list containers |

**No Global Administrator needed.** Only step 3 needs an admin role. If you don't have one, run steps
1, 2, 4 and 5 yourself and send step 3 to your Entra admin ([section 4](#step-3--admin-consent-entra-admin)
lists exactly what to grant). If the role is eligible in Privileged Identity Management (PIM), activate it,
then run `az login --tenant <tenant-id>` again so the CLI picks it up.

---

## 3. Before you start

1. Copy [config.local.example.ps1](config.local.example.ps1) to `config.local.ps1` (gitignored) and fill in
   your values: tenant, region, Foundry project, model, APIM instance and the names of the objects to create.
   [config.ps1](config.ps1) loads it; the subscription is your current `az login` (or `$env:AZURE_SUBSCRIPTION_ID`).
2. Sign in to the right tenant:

   ```powershell
   az login --tenant <tenant-id>
   azd auth login --tenant-id <tenant-id>
   az ad signed-in-user show --query userPrincipalName -o tsv   # confirm the account
   ```

3. Every script is idempotent: re-running it changes nothing that is already correct.
   IDs (no secrets) are saved to `.obo-sa-state.json` and read by the next script.

---

## 4. Step by step

### Step 1 — MCP server app registration (`1-deploy-mcp-server.ps1`)

**What it does in Entra** (through Bicep's Microsoft Graph extension, [entra-app.bicep](mcp-server/infra/modules/entra-app.bicep)):

| Setting on **`<mcp-server-app-name>`** | Value |
|---|---|
| Application ID URI | `api://<server-app-id>` |
| Exposed scope | `Mcp.Tools.ReadWrite` (who can consent: admins and users) |
| Access token version | v2 |
| API permissions (delegated) | Azure Service Management `user_impersonation`; Azure Storage `user_impersonation` |
| Federated credential | Issuer `https://login.microsoftonline.com/<tenant-id>/v2.0`, subject = managed identity principal ID, audience `api://AzureADTokenExchange` |
| Pre-authorized clients | Template client app and VS Code (from the template; not used by this POC) |
| Service principal | Created |

It also creates the template client app, the Azure resources (Container App, VNet, private endpoint,
demo storage), publishes the server in API Management (no Entra change: APIM only validates the tokens
this app's scope produces) and gives **you** Storage Blob Data Reader on the demo account.

```powershell
./1-deploy-mcp-server.ps1
```

**Check in the portal:** *Entra ID → App registrations → All applications → `<mcp-server-app-name>`*:
**Expose an API** shows `Mcp.Tools.ReadWrite`; **API permissions** shows the two `user_impersonation`
entries (status: *Not granted* until step 3); **Certificates & secrets → Federated credentials** shows one
entry and **Client secrets** is empty.

### Step 2 — Agent identity and client app (`2-setup-agent.ps1`)

**What it does in Entra:**

| # | Change | How |
|---|---|---|
| 1 | Foundry creates the **agent identity** and **agent blueprint** when it creates the agent | Foundry API |
| 2 | Agent endpoint accepts tokens issued for the blueprint (`AgentBlueprint` scheme) | Foundry API |
| 3 | Creates app registration **`<client-app-name>`**: single tenant, public client, redirect `http://localhost` (mobile & desktop, used by `client.py`), API permission `access_agent` on the blueprint, plus its service principal | `az ad app create` |
| 4 | Declares on the blueprint that its agents may request `Mcp.Tools.ReadWrite` on the MCP server (`requiredResourceAccess` + `inheritablePermissions`) | Foundry blueprint API |
| 5 | APIM MCP server policy accepts only tokens whose client (`azp`) is the agent identity (APIM, not Entra) | APIM ARM API |
| 6 | Project connection `<connection-name>` to the **APIM URL** with `authType: AgentOnBehalfOfUser` and scope `api://<server-app-id>/Mcp.Tools.ReadWrite` (Foundry, not Entra) | ARM |

```powershell
./2-setup-agent.ps1
```

**Check in the portal:** *App registrations → `<client-app-name>` → API permissions* lists
`access_agent` from the `…AgentIdentityBlueprint` API (*Not granted* until step 3).
*Enterprise applications* → search for `<agent-name>` shows the agent identity and blueprint.

### Step 3 — Admin consent (Entra admin)

This is the only step that needs an admin role. It creates three tenant-wide delegated permission
grants (`oauth2PermissionGrant`, `consentType: AllPrincipals`) — the same as the portal's
**Grant admin consent** button.

| Grant | Client (who calls) | Resource (what's called) | Delegated scope | Without it you see |
|---|---|---|---|---|
| **a** | `<client-app-name>` | `…AgentIdentityBlueprint` | `access_agent` | A consent prompt at sign-in (users may be blocked by the tenant's consent policy) |
| **b** | `…-<agent-name>-AgentIdentity` | `<mcp-server-app-name>` | `Mcp.Tools.ReadWrite` | `oauth_consent_request` in the agent output |
| **c** | `<mcp-server-app-name>` | Azure Resource Manager **and** Azure Storage | `user_impersonation` | MCP server error `IDW10502 … MsalUiRequiredException` |

**Option A — script** (checks your role first, then grants all three):

```powershell
az login --tenant <tenant-id>   # after activating the role in PIM
./3-grant-consent.ps1
```

**Option B — portal** (Cloud Application Administrator or higher):

1. **Grant a:** *Entra ID → App registrations → `<client-app-name>` → API permissions →*
   **Grant admin consent for \<tenant\>** → *Yes*. Status turns to *Granted*.
2. **Grant c:** *App registrations → `<mcp-server-app-name>` → API permissions →*
   **Grant admin consent for \<tenant\>** → *Yes*. Both `user_impersonation` rows turn *Granted*.
3. **Grant b:** the agent identity is not an app registration, so use the script or this
   Microsoft Graph request (for example in [Graph Explorer](https://aka.ms/ge)):

   ```http
   POST https://graph.microsoft.com/v1.0/oauth2PermissionGrants
   Content-Type: application/json

   {
     "clientId": "<agent identity object ID (agentIdentityId in .obo-sa-state.json)>",
     "consentType": "AllPrincipals",
     "resourceId": "<object ID of the MCP server app service principal (serverSpId in .obo-sa-state.json)>",
     "scope": "Mcp.Tools.ReadWrite"
   }
   ```

**To limit who can use it** instead of all users: use `consentType: "Principal"` with a
`principalId` per user, or keep `AllPrincipals` and restrict sign-in (see [section 6](#6-optional-hardening)).

Consent never grants data access by itself: each call is still authorized by the signed-in user's
Azure RBAC.

### Step 4 — Browser sign-in redirect (`4-setup-web.ps1`)

**What it does in Entra:** adds `http://localhost:8765/redirect.html` as a **Single-page application**
redirect URI on `<client-app-name>`. It keeps the existing desktop redirect, permissions and other SPA
redirects. No secret, no implicit grant, no consent, no role.

```powershell
./4-setup-web.ps1 -WhatIf   # preview, makes no calls
./4-setup-web.ps1           # apply (re-run reports "no changes")
./4-setup-web.ps1 -Port 8766   # if you run webapp.py --port 8766
```

**Portal equivalent:** *App registrations → `<client-app-name>` → Authentication → Add a platform →*
**Single-page application** → `http://localhost:8765/redirect.html` → *Configure*.
It must be the **SPA** platform: a *Web* or *Mobile and desktop* redirect fails with `AADSTS9002326`.

### Step 5 — Other storage accounts (`5-connect-storage.ps1`, no Entra change)

Storage public network access is disabled by tenant policy, so the MCP server reads blob data through
private endpoints. To list containers in another account, add one:

```powershell
./5-connect-storage.ps1 -StorageAccountId /subscriptions/<sub>/resourceGroups/<rg>/providers/Microsoft.Storage/storageAccounts/<name>
```

Each user also needs **Storage Blob Data Reader** (or higher) on that account.

---

## 5. Verify the Entra setup

**Quick check from PowerShell** (read-only):

```powershell
$s = Get-Content .obo-sa-state.json -Raw | ConvertFrom-Json

# Step 4: SPA redirect present, no secrets
$app = az ad app show --id $s.clientAppId -o json | ConvertFrom-Json
$app.spa.redirectUris; @($app.passwordCredentials).Count            # -> .../redirect.html ; 0

# Step 3: the three grants
$clientSp = az ad sp show --id $s.clientAppId --query id -o tsv
foreach ($id in $clientSp, $s.agentIdentityId, $s.serverSpId) {
    (az rest --method get --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants?`$filter=clientId eq '$id'" -o json |
        ConvertFrom-Json).value | Select-Object consentType, scope
}   # -> AllPrincipals access_agent / Mcp.Tools.ReadWrite / user_impersonation (x2)

# No Azure roles on the agent identity
az role assignment list --all --assignee $s.agentIdentityId -o tsv   # -> (empty)
```

**End to end:** start the UI (`python webapp.py`), sign in at http://localhost:8765 and run **List containers**.
Then open *Entra ID → Monitoring → Sign-in logs → User sign-ins (non-interactive)* and filter on your user.
Within a few minutes you should see, all with status *Success*:

| Application | Resource |
|---|---|
| `…-<agent-name>-AgentIdentity` | `<mcp-server-app-name>` |
| `<mcp-server-app-name>` | Azure Storage |
| `<mcp-server-app-name>` | Azure Resource Manager (when listing accounts) |

The user column shows **your** account at every hop: that's the on-behalf-of chain working.

---

## 6. Optional hardening

| Goal | Where |
|---|---|
| Only named users or groups can sign in | *Enterprise applications → `<client-app-name>` → Properties →* **Assignment required = Yes**, then **Users and groups → Add** |
| Exclude guests (B2B users in the tenant can currently sign in) | Same as above, or a Conditional Access policy targeting `<client-app-name>` |
| Narrower scope name than the template's `Mcp.Tools.ReadWrite` | Rename in [main.bicep](mcp-server/infra/main.bicep) (`entraAppScopeValue`) and `$McpScopeValue` in [config.ps1](config.ps1); re-run steps 1–3 |
| Remove the unused template client and VS Code pre-authorization from the server app | Remove `preAuthorizedApplications` in [entra-app.bicep](mcp-server/infra/modules/entra-app.bicep); re-run step 1 |
| Require MFA / compliant device for this app | Conditional Access policy targeting `<client-app-name>` |

---

## 7. Remove everything

```powershell
./cleanup.ps1    # asks for confirmation
```

Deletes the agent (with its agent identity, blueprint and their grants), the Foundry connection,
`<client-app-name>` (with its grants and redirects), the resource group, and both template app
registrations. To revoke only the consents, delete the grants listed in [section 5](#5-verify-the-entra-setup)
(`DELETE https://graph.microsoft.com/v1.0/oauth2PermissionGrants/<id>`) or, in the portal,
*Enterprise applications → \<app\> → Permissions → Review permissions*.

---

## 8. Scripts at a glance

| File | Entra changes | Azure / other changes |
|---|---|---|
| [config.ps1](config.ps1) | – | Shared settings and helpers (dot-sourced by every script); loads your values from `config.local.ps1` (template: [config.local.example.ps1](config.local.example.ps1)) |
| [1-deploy-mcp-server.ps1](1-deploy-mcp-server.ps1) | MCP server app + scope + federated credential; template client app | Container App in VNet (APIM-only ingress), APIM MCP server + policy, private endpoint, demo storage, your data role |
| [2-setup-agent.ps1](2-setup-agent.ps1) | Agent identity + blueprint (via Foundry); `<client-app-name>`; blueprint permission declaration | Foundry agent, endpoint schemes, APIM policy pinned to the agent identity, OBO connection to the APIM URL, agent version |
| [3-grant-consent.ps1](3-grant-consent.ps1) | **Admin consent** grants a, b, c | – |
| [4-setup-web.ps1](4-setup-web.ps1) | SPA redirect on `<client-app-name>` | – |
| [5-connect-storage.ps1](5-connect-storage.ps1) | – | Blob private endpoint for another account |
| [webapp.py](webapp.py) + [web/](web/) | – (signs users in) | Local browser UI on http://localhost:8765 |
| [client.py](client.py) | – (signs users in) | Command-line test client; prints token claims |
| [cleanup.ps1](cleanup.ps1) | Deletes all of the above | Deletes all of the above |

## Microsoft references

- [Grant tenant-wide admin consent](https://learn.microsoft.com/entra/identity/enterprise-apps/grant-admin-consent)
- [Foundry: configure user delegation (AgentOnBehalfOfUser)](https://learn.microsoft.com/azure/foundry/agents/how-to/configure-user-delegation)
- [Microsoft identity platform on-behalf-of flow](https://learn.microsoft.com/entra/identity-platform/v2-oauth2-on-behalf-of-flow)
- [Deploy Azure MCP Server with on-behalf-of authentication](https://learn.microsoft.com/azure/developer/azure-mcp-server/how-to/deploy-remote-mcp-server-on-behalf-of)
- [Single-page app registration (redirect URIs)](https://learn.microsoft.com/entra/identity-platform/scenario-spa-app-registration)
