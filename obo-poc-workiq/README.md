# obo-poc-workiq: Foundry agent → Work IQ MCP, as the signed-in user (on-behalf-of)

A step-by-step guideline to connect a **Microsoft Foundry prompt agent** to the **Work IQ MCP server**
on behalf of the signed-in user: the user signs in to a client app, the Foundry **agent identity exchanges the
user's token (on-behalf-of)**, and Work IQ answers from the user's Microsoft 365 data (mail, meetings, files,
chats) under the user's own permissions, sensitivity labels and tenant policy.


---

## 1. How it works

```mermaid
flowchart LR
    U["User"] -->|"signs in"| C["Client app registration<br/>(public client)"]
    C -->|"T1: access_agent"| A["Foundry prompt agent"]
    A -->|"T2: OBO by agent identity<br/>WorkIQAgent.Ask<br/>(connection: AgentOnBehalfOfUser)"| W["Work IQ MCP server<br/>workiq.svc.cloud.microsoft/mcp<br/>(Microsoft-hosted)"]
    W -->|"user's permissions"| M365["Microsoft 365<br/>mail, calendar, files, chats"]
```

| Aspect | Value |
|---|---|
| MCP server | **Work IQ MCP**, hosted by Microsoft: `https://workiq.svc.cloud.microsoft/mcp` — nothing to deploy |
| Azure infrastructure | **None** (only the existing Foundry project) |
| Connection `authType` | `AgentOnBehalfOfUser` ([supported for Work IQ MCP](https://learn.microsoft.com/azure/foundry/agents/how-to/configure-user-delegation#use-supported-scopes)) |
| Connection scope | `api://workiq.svc.cloud.microsoft/WorkIQAgent.Ask` |
| Admin consents | **a** (client app → agent) and **b** (agent identity → Work IQ) |
| Secrets | None |
| Data access decided by | The user's Microsoft 365 permissions, sensitivity labels, tenant policy |
| One-time tenant setup | Provision the Work IQ service principal; Copilot Credits billing |

| Hop | Token holder | Token |
|---|---|---|
| T1 · user → agent | Client app (`<client-app-name>`) | `aud` = agent blueprint, `scp=access_agent`, user `oid` |
| T2 · agent → Work IQ | Agent identity (on behalf of the user) | `aud` = Work IQ, `scp=WorkIQAgent.Ask`, user `oid` |

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Client as Client app<br/>(client.py)
    participant Entra as Microsoft Entra ID
    participant Agent as Foundry prompt agent
    participant WIQ as Work IQ MCP
    User->>Client: sign in
    Client->>Entra: token for api://blueprint/access_agent
    Entra-->>Client: T1 (user)
    Client->>Agent: POST /responses with T1
    Agent->>Entra: OBO as agent identity, assertion T1, scope WorkIQAgent.Ask
    Entra-->>Agent: T2 (user + agent)
    Agent->>WIQ: tools/call ask with T2
    WIQ-->>Agent: answer grounded in the user's Microsoft 365 data
    Agent-->>Client: answer
```

### Why not the quickstart's OAuth flow?

Microsoft's [Work IQ Foundry quickstart](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/mcp/quickstart/foundry)
uses an **OAuth2** connection (in-conversation sign-in) with an app registration that has a **client secret**,
and each user signs in again inside the conversation. This guide uses `AgentOnBehalfOfUser` instead:
**no client secret**, no second sign-in, and the downstream token names both the user and the agent identity.
Use the quickstart's path if your client can't call the agent endpoint with an agent-blueprint token
(for example, the Foundry Playground). See [section 9](#9-alternative-microsofts-oauth2-quickstart).

---

## 2. Prerequisites

| Requirement | Detail |
|---|---|
| Foundry project with a model that supports the MCP tool | `<foundry-account> / <foundry-project>`, model `gpt-5.2` |
| **Foundry Project Manager** on the project | To create the project connection |
| **Foundry User** (or higher) on the project | Developer identity creating the agent |
| **Copilot Credits usage-based billing** with Work IQ in the spending policy | Work IQ API through MCP is billed per use. See [Copilot Credits billing](https://learn.microsoft.com/microsoft-365-copilot/usage-based-billing-overview-copilot-credits). Microsoft's quickstart also lists a **Microsoft 365 Copilot license** per calling user — confirm which applies to your tenant |
| **Global Administrator**, one-time (activate in PIM, then deactivate) | Microsoft's Work IQ docs require it to provision the Work IQ service principal (Step 0) and grant consent for `WorkIQAgent.Ask` (Step 6) |
| Tools | PowerShell 7, Azure CLI, Python 3.10+ |

> **About Global Administrator.** Microsoft's Work IQ documentation names Global Administrator for the
> one-time Work IQ setup, so plan for a short PIM activation. Day-to-day users need no admin role.

> **Data boundary.** Work IQ may process data outside the Azure compliance boundary under Microsoft 365
> service terms, and calls incur Copilot Credits. Review this with your compliance owner before rollout.

---

## 3. Set up the session

Run every step in **one PowerShell 7 session**, in order; each step uses variables from earlier steps.
All steps are safe to re-run.

```powershell
cd .\obo-poc-workiq
az login --tenant '<tenant-id>'
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# --- Your environment (nothing here is secret) --------------------------------------------------
$TenantId        = '<tenant-id>'         # Directory (tenant) ID
$SubscriptionId  = '<subscription-id>'   # Subscription of the Foundry account
$FoundryProject  = 'https://<foundry-account>.services.ai.azure.com/api/projects/<foundry-project>'
$FoundryArmId    = "/subscriptions/$SubscriptionId/resourceGroups/<resource-group>/providers/Microsoft.CognitiveServices/accounts/<foundry-account>/projects/<foundry-project>"
$ModelDeployment = 'gpt-5.2'
$FoundryResource = 'https://ai.azure.com'

# --- Names of the objects this guide creates (pick your own) -------------------------------------
$AgentName      = '<agent-name>'        # Foundry prompt agent
$ConnectionName = '<connection-name>'   # Foundry project connection
$ClientAppName  = '<client-app-name>'   # Entra app registration users sign in to
$WorkIqAppId    = 'fdcc1f02-fc51-4226-8753-f668596af7f7'          # Work IQ first-party app
$WorkIqUrl      = 'https://workiq.svc.cloud.microsoft/mcp'
$WorkIqScope    = 'api://workiq.svc.cloud.microsoft/WorkIQAgent.Ask'

az account set --subscription $SubscriptionId
```

Then define four small helpers used by the steps:

```powershell
function Invoke-Native {
    # Runs a native command; stdout is returned, stderr is added to the error on failure.
    # Deliberately no param() block, so arguments such as -o pass straight through.
    $exe, $arguments = $args
    $stderr = [System.Collections.Generic.List[string]]::new()
    $output = & $exe @arguments 2>&1 | ForEach-Object {
        if ($_ -is [System.Management.Automation.ErrorRecord]) { $stderr.Add($_.ToString()) } else { $_ }
    }
    if ($LASTEXITCODE -ne 0) {
        throw "$exe $($arguments -join ' ') failed with exit code $LASTEXITCODE`n$(($stderr | Select-Object -Last 5) -join "`n")"
    }
    return $output
}

function Invoke-AzJson {
    $text = (Invoke-Native az @args '-o' 'json' | Out-String).Trim()
    if ($text) { $text | ConvertFrom-Json }
}

function Invoke-AzRest {
    # az rest with the JSON body in a temp file (avoids shell quoting issues).
    param(
        [Parameter(Mandatory)][string]$Method,
        [Parameter(Mandatory)][string]$Url,
        [object]$Body,
        [string]$Resource,
        [string]$ContentType = 'application/json'
    )
    $arguments = @('rest', '--method', $Method, '--url', $Url, '--headers', "Content-Type=$ContentType")
    if ($Resource) { $arguments += @('--resource', $Resource) }
    $bodyFile = $null
    try {
        if ($null -ne $Body) {
            $bodyFile = [IO.Path]::GetTempFileName()
            $Body | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $bodyFile -Encoding utf8NoBOM
            $arguments += @('--body', "@$bodyFile")
        }
        Invoke-AzJson @arguments
    }
    finally { if ($bodyFile) { Remove-Item -LiteralPath $bodyFile -ErrorAction SilentlyContinue } }
}

function Grant-AdminConsent {
    # Same as "Grant admin consent" in the portal: a tenant-wide delegated grant (AllPrincipals)
    # for every delegated permission the app declares in requiredResourceAccess.
    param([Parameter(Mandatory)][string]$AppId)
    $clientSpId = Invoke-Native az ad sp show --id $AppId --query id -o tsv
    $required = Invoke-AzJson ad app show --id $AppId --query 'requiredResourceAccess'
    foreach ($resource in @($required)) {
        $resourceSp = Invoke-AzJson ad sp show --id $resource.resourceAppId
        $ids = @($resource.resourceAccess | Where-Object type -eq 'Scope' | ForEach-Object id)
        $values = @($resourceSp.oauth2PermissionScopes | Where-Object { $ids -contains $_.id } | ForEach-Object value)
        if (-not $values) { continue }
        $filter = "clientId eq '$clientSpId' and resourceId eq '$($resourceSp.id)' and consentType eq 'AllPrincipals'"
        $grant = (Invoke-AzJson rest --method get --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants?`$filter=$filter").value | Select-Object -First 1
        if (-not $grant) {
            Invoke-AzRest -Method post -Url 'https://graph.microsoft.com/v1.0/oauth2PermissionGrants' -Body @{
                clientId = $clientSpId; consentType = 'AllPrincipals'; resourceId = $resourceSp.id; scope = ($values -join ' ')
            } | Out-Null
        }
        "consented: $($resourceSp.displayName) -> $($values -join ' ')"
    }
}
```

---

## 4. Step by step

### Step 0 — Provision Work IQ in the tenant (Global Administrator, one-time)

Creates the Work IQ **service principal** so the tenant can issue tokens for it. Without it, Work IQ
doesn't appear under API permissions and token requests fail with `AADSTS500011`.

```powershell
if (-not (az ad sp list --filter "appId eq '$WorkIqAppId'" --query '[0].id' -o tsv)) {
    Invoke-Native az ad sp create --id $WorkIqAppId -o none
}
$workIq     = az ad sp show --id $WorkIqAppId -o json | ConvertFrom-Json
$askScopeId = ($workIq.oauth2PermissionScopes | Where-Object value -eq 'WorkIQAgent.Ask').id
"Work IQ SP: $($workIq.displayName) ($($workIq.id)); WorkIQAgent.Ask scope id: $askScopeId"
$workIq.servicePrincipalNames    # should include api://workiq.svc.cloud.microsoft
```

**Graph Explorer alternative:** `POST https://graph.microsoft.com/v1.0/servicePrincipals` with body
`{ "appId": "fdcc1f02-fc51-4226-8753-f668596af7f7" }` (201 = created, conflict = already exists). See
[Enable your tenant for Work IQ](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/enable-work-iq).

Also set up **Copilot Credits billing** (Copilot Studio usage-based billing plan with an Azure subscription
and resource group, and Work IQ API in the spending policy) before users call the agent.

### Step 1 — Create the agent (Foundry creates its agent identity + blueprint)

```powershell
$instructions = @"
You help the signed-in user with their Microsoft 365 work data. Use only the workiq 'ask' tool.
Answer only from what the tool returns. If the tool returns an error, say so; don't guess.
"@
$agentUrl = "$FoundryProject/agents/$AgentName`?api-version=v1"
$agent = try { Invoke-AzRest -Method get -Url $agentUrl -Resource $FoundryResource } catch { $null }
if (-not $agent) {
    Invoke-AzRest -Method post -Url "$FoundryProject/agents?api-version=v1" -Resource $FoundryResource -Body @{
        name = $AgentName; definition = @{ kind = 'prompt'; model = $ModelDeployment; instructions = $instructions }
    } | Out-Null
    $agent = Invoke-AzRest -Method get -Url $agentUrl -Resource $FoundryResource
}
$agentIdentityId = $agent.instance_identity.principal_id      # agent identity (service principal object id)
$blueprintAppId  = $agent.blueprint.client_id                 # audience of T1
$blueprintName   = $agent.blueprint_reference.blueprint_id
"Agent identity $agentIdentityId; blueprint app $blueprintAppId ($blueprintName)"
```

### Step 2 — Let the agent endpoint accept user tokens for the blueprint

`AgentOnBehalfOfUser` only works when the caller's token is an **agent blueprint** token. Keep `AzureRbac`
too, so the portal still works.

```powershell
Invoke-AzRest -Method patch -Url $agentUrl -Resource $FoundryResource -ContentType 'application/merge-patch+json' -Body @{
    agent_endpoint = @{ authorization_schemes = @(
        @{ type = 'AzureRbac';      isolation_key_source = @{ kind = 'Entra' } },
        @{ type = 'AgentBlueprint'; isolation_key_source = @{ kind = 'Entra' } }) }
} | Out-Null
(Invoke-AzRest -Method get -Url $agentUrl -Resource $FoundryResource).agent_endpoint.authorization_schemes.type
# -> AzureRbac, AgentBlueprint
```

### Step 3 — Client app users sign in to

Single-tenant **public client** (no secret) that requests `access_agent` on the blueprint. The
`http://localhost` desktop redirect is used by `client.py`.

```powershell
$clientAppId = Invoke-Native az ad app list --display-name $ClientAppName --query '[0].appId' -o tsv
if (-not $clientAppId) {
    $clientAppId = Invoke-Native az ad app create --display-name $ClientAppName --sign-in-audience AzureADMyOrg `
        --public-client-redirect-uris http://localhost --query appId -o tsv
}
if (-not (Invoke-Native az ad sp list --filter "appId eq '$clientAppId'" --query '[0].id' -o tsv)) {
    Invoke-Native az ad sp create --id $clientAppId -o none | Out-Null
}
$blueprintSp   = az ad sp show --id $blueprintAppId -o json | ConvertFrom-Json
$accessAgentId = ($blueprintSp.oauth2PermissionScopes | Where-Object value -eq 'access_agent').id
$declared = (az ad app show --id $clientAppId -o json | ConvertFrom-Json).requiredResourceAccess |
    Where-Object resourceAppId -eq $blueprintAppId | ForEach-Object { $_.resourceAccess.id }
if ($declared -notcontains $accessAgentId) {
    Invoke-Native az ad app permission add --id $clientAppId --api $blueprintAppId --api-permissions "$accessAgentId=Scope" | Out-Null
}
"Client app $clientAppId requests api://$blueprintAppId/access_agent"
```

**Portal equivalent:** *Entra ID → App registrations → New registration* (single tenant) → *Authentication →
Add a platform → Mobile and desktop → `http://localhost`* → *API permissions → Add → APIs my organization
uses → `…<agent-name>…AgentIdentityBlueprint` → `access_agent`*.

### Step 4 — Declare the Work IQ permission on the agent blueprint

Records that this agent's identity will request `WorkIQAgent.Ask` from Work IQ (`requiredResourceAccess`),
and lets granted Work IQ scopes flow from the blueprint to its agent identities (`inheritablePermissions`).
Neither grants access by itself — Step 6 does.

```powershell
Invoke-AzRest -Method patch -Url "$FoundryProject/managedAgentIdentityBlueprints/$blueprintName`?api-version=2025-05-01" -Resource $FoundryResource -Body @{
    requiredResourceAccess = @(@{ resourceAppId = $WorkIqAppId; resourceAccess = @(@{ id = $askScopeId; type = 'Scope' }) })
    inheritablePermissions = @(@{ resourceAppId = $WorkIqAppId; inheritableScopes = @{ '@odata.type' = '#microsoft.graph.allAllowedScopes'; kind = 'allAllowed' } })
} | Out-Null
```

### Step 5 — Connection with `AgentOnBehalfOfUser`, and the agent's MCP tool

This is where the token exchange is configured: the agent identity requests exactly
`api://workiq.svc.cloud.microsoft/WorkIQAgent.Ask` on behalf of the caller.

```powershell
# Project connection (ARM)
$connection = Invoke-AzRest -Method put -Url "https://management.azure.com$FoundryArmId/connections/$ConnectionName`?api-version=2025-06-01" -Body @{
    properties = @{ category = 'RemoteTool'; target = $WorkIqUrl; authType = 'AgentOnBehalfOfUser'
                    scopes = @($WorkIqScope); metadata = @{ type = 'generic_mcp' } }
}
"Connection: $($connection.properties.authType) -> $($connection.properties.target)"

# New agent version with the Work IQ MCP tool, limited to 'ask'
$tool = [ordered]@{
    type = 'mcp'; server_label = 'workiq'; server_url = $WorkIqUrl; project_connection_id = $ConnectionName
    require_approval = 'never'; allowed_tools = @('ask')
}
$version = Invoke-AzRest -Method post -Url "$FoundryProject/agents/$AgentName/versions?api-version=v1" -Resource $FoundryResource -Body @{
    definition = @{ kind = 'prompt'; model = $ModelDeployment; instructions = $instructions; tools = @($tool) }
}
"Published $AgentName version $($version.version)"
```

| Setting | Why |
|---|---|
| `target` must be `…/mcp` | Not the Work IQ A2A endpoint (that's the separate preview built-in tool) |
| One resource per connection | Don't mix Work IQ scopes with other APIs' scopes |
| `allowed_tools: ['ask']` | Least privilege. `retrieve` is preview and has extra prerequisites; the live `tools/list` is authoritative |
| `require_approval` | `never`: the agent calls `ask` without a per-call approval round trip. Use `always` if your client should approve each call (handle `mcp_approval_request`) |

### Step 6 — Admin consent (Global Administrator per Work IQ docs)

Two tenant-wide delegated grants (`oauth2PermissionGrant`, `consentType: AllPrincipals`):

| Grant | Client | Resource | Scope |
|---|---|---|---|
| **a** | `<client-app-name>` | `…<agent-name>…AgentIdentityBlueprint` | `access_agent` |
| **b** | `…<agent-name>…AgentIdentity` | **Work IQ** service principal | `WorkIQAgent.Ask` |

```powershell
# Grant a: every delegated permission the client app declares (access_agent on the blueprint)
Grant-AdminConsent -AppId $clientAppId

# Grant b: agent identity -> Work IQ
$filter = "clientId eq '$agentIdentityId' and resourceId eq '$($workIq.id)' and consentType eq 'AllPrincipals'"
$grant  = (Invoke-AzJson rest --method get --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants?`$filter=$filter").value | Select-Object -First 1
if (-not $grant) {
    Invoke-AzRest -Method post -Url 'https://graph.microsoft.com/v1.0/oauth2PermissionGrants' -Body @{
        clientId = $agentIdentityId; consentType = 'AllPrincipals'; resourceId = $workIq.id; scope = 'WorkIQAgent.Ask'
    } | Out-Null
}
```

**Portal equivalent:** grant a — *App registrations → \<client-app-name\> → API permissions →
Grant admin consent*. Grant b — the agent identity isn't an app registration, so use the Graph request
above (or [Graph Explorer](https://aka.ms/ge)). To limit grant b to specific users, use
`consentType: "Principal"` with a `principalId` per user.

### Step 7 — Test as a user

A small command-line client signs the user in (browser), gets T1 for `access_agent` on the blueprint, and calls
the agent. Save the IDs it needs, create the client, and run it:

```powershell
[ordered]@{
    tenantId = $TenantId; clientAppId = $clientAppId; blueprintAppId = $blueprintAppId
    foundryProject = $FoundryProject; agentName = $AgentName
} | ConvertTo-Json | Set-Content .workiq-state.json -Encoding utf8NoBOM      # IDs only, no secrets

python -m venv .venv
.\.venv\Scripts\python.exe -m pip install "openai==3.42.1" "azure-identity==1.27.0"
.\.venv\Scripts\python.exe client.py --prompt "Summarize my upcoming meetings for today."
```

Save this as `client.py` next to the README:

```python
"""Calls the Foundry Work IQ agent as the signed-in user. Prints token claims (never the token) and tool calls."""

import argparse
import base64
import json
import sys
from pathlib import Path

from azure.identity import InteractiveBrowserCredential
from openai import APIStatusError, OpenAI

STATE = Path(__file__).parent / ".workiq-state.json"


def claims(token: str) -> dict:
    payload = token.split(".")[1]
    data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    return {k: data[k] for k in ("aud", "tid", "azp", "oid", "upn", "preferred_username", "scp") if k in data}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prompt", default="Summarize my upcoming meetings for today.")
    parser.add_argument("--user", help="UPN to pre-fill at sign-in")
    args = parser.parse_args()

    state = json.loads(STATE.read_text(encoding="utf-8"))
    scope = f"api://{state['blueprintAppId']}/access_agent"
    options = {"tenant_id": state["tenantId"], "client_id": state["clientAppId"]}
    if args.user:
        options["login_hint"] = args.user
    credential = InteractiveBrowserCredential(**options)  # uses the http://localhost redirect from Step 3

    print("=== 1. Your token for the agent (claims only)")
    print(json.dumps(claims(credential.get_token(scope).token), indent=2))

    client = OpenAI(
        base_url=f"{state['foundryProject']}/agents/{state['agentName']}/endpoint/protocols/openai",
        api_key=lambda: credential.get_token(scope).token,
        default_query={"api-version": "v1"},
    )
    print(f"\n=== 2. Calling agent '{state['agentName']}': {args.prompt}")
    try:
        response = client.responses.create(input=args.prompt)
    except APIStatusError as err:
        print(f"HTTP {err.status_code}: {err.response.text}")
        return 1

    print("\n=== 3. What the agent did")
    for item in response.output:
        kind = getattr(item, "type", "?")
        if kind == "mcp_list_tools":
            print(f"- listed MCP tools: {', '.join(t.name for t in (item.tools or []))}")
        elif kind == "mcp_call":
            print(f"- called {item.name}({item.arguments})  error={getattr(item, 'error', None)}")
        elif kind == "oauth_consent_request":
            print("- consent required: complete Step 6 (admin consent), then retry")
        else:
            print(f"- {kind}")

    print("\n=== 4. Answer")
    print(response.output_text or "(no text output)")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
```

Expected, in shape:

```text
=== 1. Your token for the agent (claims only)
  "aud": "<blueprint app id>", "scp": "access_agent", "oid": "<your object id>"
=== 3. What the agent did
- listed MCP tools: ask
- called ask({...})  error=None
=== 4. Answer
<summary grounded in your calendar>
```

Other prompts: *"Find recent messages from my manager this week."*, *"Retrieve the latest email about the
quarterly business review."*

The **Foundry Playground can't test this** (it sends a Foundry token, so there's no user token for the
agent identity to exchange). Any client that signs the user in to `<client-app-name>` and requests
`api://<blueprint-app-id>/access_agent` works, including a browser app using MSAL with an SPA redirect.

---

## 5. Verify

```powershell
# Grants a and b
$clientSp = az ad sp show --id $clientAppId --query id -o tsv
foreach ($id in $clientSp, $agentIdentityId) {
    (az rest --method get --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants?`$filter=clientId eq '$id'" -o json |
        ConvertFrom-Json).value | Select-Object consentType, scope
}   # -> AllPrincipals access_agent ; AllPrincipals WorkIQAgent.Ask

# No secrets on the client app; no Azure roles on the agent identity
@((az ad app show --id $clientAppId -o json | ConvertFrom-Json).passwordCredentials).Count   # -> 0
az role assignment list --all --assignee $agentIdentityId -o tsv                            # -> (empty)
```

**End to end:** after a test prompt, open *Entra ID → Monitoring → Sign-in logs → User sign-ins
(non-interactive)*, filter on the user. Expect a successful sign-in with application
`…<agent-name>-AgentIdentity` and the **Work IQ** resource — the user column shows the caller, which proves
the on-behalf-of exchange.

---

## 6. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Work IQ missing from *API permissions*; `AADSTS500011` (resource not found) | Work IQ service principal not provisioned | Step 0 |
| `oauth_consent_request` in the agent output | Grant a or b missing | Step 6 |
| `AADSTS65001` (consent not granted) | Grant b missing or scope mismatch | Step 6; connection scope must be exactly `api://workiq.svc.cloud.microsoft/WorkIQAgent.Ask` |
| Agent call HTTP 400 `tool_user_error` | Called with a Foundry token (Playground, `az` token) | Use `client.py` (blueprint token) |
| Work IQ returns 401/403 or a billing/licensing error | No Copilot Credits billing / spending policy, or user lacks the required license | Step 0 billing; check the user's license |
| Calls go to the A2A endpoint, or a `work_iq_preview` tool appears | Connection target isn't `…/mcp` | Re-run Step 5 with `https://workiq.svc.cloud.microsoft/mcp` |
| `retrieve` not available | Preview tool with extra prerequisites | Keep `allowed_tools: ['ask']` or complete the [retrieve prerequisites](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/mcp/retrieve#prerequisites) |
| Answers about data the user shouldn't see | Not possible by design | Work IQ enforces the user's Microsoft 365 permissions; check which account signed in (token `oid` in client output) |
| PowerShell `… was unexpected at this time` | `az.cmd` mis-parses `(`, `\|`, `[` | Filter with `ConvertFrom-Json` as in the snippets |

---

## 7. Security notes

- **The user's access only.** Every Work IQ call carries the user's identity; Microsoft 365 permissions,
  sensitivity labels and tenant policy apply. The agent identity has no standing access to anyone's data.
- **No secrets.** Public client, Foundry-managed agent identity. (The quickstart's OAuth2 path needs a secret.)
- **Least privilege.** One scope (`WorkIQAgent.Ask`), one tool (`ask`).
- **Who can call it.** Any tenant user (including guests) can sign in by default. Set *Enterprise applications →
  \<client-app-name\> → Properties → Assignment required = Yes* and assign users/groups, and/or use
  Conditional Access.
- **Cost and data boundary.** Calls consume Copilot Credits and Work IQ may process data outside the Azure
  compliance boundary. Use `require_approval: 'always'` if humans should approve each call.
- Global Administrator only for the one-time setup, activated just in time through PIM.

---

## 8. Cleanup

```powershell
Invoke-AzRest -Method delete -Url "$FoundryProject/agents/$AgentName`?api-version=v1" -Resource $FoundryResource   # agent + identity + blueprint + their grants
Invoke-AzRest -Method delete -Url "https://management.azure.com$FoundryArmId/connections/$ConnectionName`?api-version=2025-06-01"
az ad app delete --id $clientAppId                                                                                 # client app + grant a
Remove-Item .workiq-state.json, client.py, .venv -Recurse -ErrorAction SilentlyContinue
```

Leave the Work IQ service principal in place: it's a tenant-wide resource other apps may use.

---

## 9. Alternative: Microsoft's OAuth2 quickstart

[Connect a Microsoft Foundry project to Work IQ](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/mcp/quickstart/foundry)
configures the **Work IQ MCP** catalog tool in the Foundry portal (*Tools → Connect a tool → Catalog → Work IQ
MCP*) with **OAuth2**:

| Field | Value |
|---|---|
| Client ID / Client secret | From a single-tenant app registration with delegated `WorkIQAgent.Ask` and admin consent |
| Authorization URL | `https://login.microsoftonline.com/{tenant-id}/oauth2/v2.0/authorize` |
| Token / Refresh URL | `https://login.microsoftonline.com/{tenant-id}/oauth2/v2.0/token` |
| Scopes | `api://workiq.svc.cloud.microsoft/WorkIQAgent.Ask offline_access` |
| Redirect URI | The OAuth redirect URL Foundry shows after saving, added as a **Web** platform redirect |

| | `AgentOnBehalfOfUser` (this guide) | OAuth2 (quickstart) |
|---|---|---|
| Client secret | None | Required (store, rotate) |
| User experience | One sign-in to the client app | Additional sign-in/consent inside the conversation |
| Downstream token | User + agent identity | User + your OAuth app |
| Works from Foundry Playground | No | Yes |
| Status | Preview | Documented quickstart path |

---

## 10. References

- [Connect a Microsoft Foundry project to Work IQ](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/mcp/quickstart/foundry)
- [Connect agents to Microsoft 365 with Work IQ (Foundry)](https://learn.microsoft.com/azure/foundry/agents/how-to/tools/work-iq)
- [Configure user delegation for tools — supported scopes, `AgentOnBehalfOfUser`](https://learn.microsoft.com/azure/foundry/agents/how-to/configure-user-delegation)
- [Enable your tenant for Work IQ](https://learn.microsoft.com/microsoft-365/copilot/extensibility/work-iq/enable-work-iq)
- [Copilot Credits usage-based billing](https://learn.microsoft.com/microsoft-365-copilot/usage-based-billing-overview-copilot-credits)
- [Microsoft identity platform on-behalf-of flow](https://learn.microsoft.com/entra/identity-platform/v2-oauth2-on-behalf-of-flow)
