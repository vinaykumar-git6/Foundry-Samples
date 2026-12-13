<#
.SYNOPSIS
  Step 3 - Tenant-wide consent for the three delegated hops. Run by a Microsoft Entra admin.

.DESCRIPTION
  Idempotent: safe to re-run. Requires ./1-deploy-mcp-server.ps1 and ./2-setup-agent.ps1 first.
  The signed-in user needs an active Entra role that can grant tenant-wide consent for delegated permissions.
  Least privileged: Cloud Application Administrator (also: Application Administrator, AI Administrator,
  Privileged Role Administrator, Global Administrator). No Microsoft Graph permissions are granted.
  (Activate it in Privileged Identity Management if needed, then run `az login` again so the CLI gets a new token.)
  See ENTRA-SETUP.md for the portal equivalent of each grant.

  Consent never grants data access by itself: every call still runs as the signed-in user, so Azure RBAC on
  each storage account decides what the user (and therefore the agent) can see.

   a. client app        -> agent blueprint 'access_agent'         (users can call the agent from the client app)
   b. agent identity    -> MCP server app 'Mcp.Tools.ReadWrite'   (the agent may call the MCP server on behalf of users)
   c. MCP server app    -> Azure Resource Manager + Azure Storage 'user_impersonation'
                                                                  (the MCP server may call Azure on behalf of users)

.EXAMPLE
  ./3-grant-consent.ps1
#>
[CmdletBinding()]
param()
. "$PSScriptRoot/config.ps1"

$state = Get-State
foreach ($key in 'serverAppId', 'serverSpId', 'clientAppId', 'agentIdentityId') {
    if (-not $state[$key]) { throw "Missing '$key' in $StateFile. Run ./1-deploy-mcp-server.ps1 and ./2-setup-agent.ps1 first." }
}

Write-Step 'Check: signed-in user can grant tenant-wide consent'
$allowed = 'Global Administrator', 'Privileged Role Administrator', 'Cloud Application Administrator', 'Application Administrator', 'AI Administrator'
$roles = @(Invoke-AzJson rest --method get --url "https://graph.microsoft.com/v1.0/me/memberOf/microsoft.graph.directoryRole?`$select=displayName" --query 'value[].displayName')
$who = Invoke-Native az ad signed-in-user show --query userPrincipalName -o tsv
if (-not ($roles | Where-Object { $allowed -contains $_ })) {
    throw "$who has active roles [$($roles -join ', ')]. Activate one of [$($allowed -join ', ')] (PIM), run 'az login' again, then re-run this script."
}
Write-Host "$who has: $($roles -join ', ')"

Write-Step "a. Client app -> agent (access_agent)"
Grant-AdminConsent -AppId $state.clientAppId

Write-Step "b. Agent identity -> MCP server ($McpScopeValue), all users"
$filter = "clientId eq '$($state.agentIdentityId)' and resourceId eq '$($state.serverSpId)' and consentType eq 'AllPrincipals'"
$grant = (Invoke-AzJson rest --method get --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants?`$filter=$filter").value | Select-Object -First 1
if (-not $grant) {
    Invoke-AzRest -Method post -Url 'https://graph.microsoft.com/v1.0/oauth2PermissionGrants' -Body @{
        clientId = $state.agentIdentityId; consentType = 'AllPrincipals'; resourceId = $state.serverSpId; scope = $McpScopeValue
    } | Out-Null
}
elseif (($grant.scope -split ' ') -notcontains $McpScopeValue) {
    Invoke-AzRest -Method patch -Url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants/$($grant.id)" -Body @{ scope = "$($grant.scope) $McpScopeValue".Trim() } | Out-Null
}
Write-Host "  consented: agent identity $($state.agentIdentityId) -> $McpScopeValue"

Write-Step 'c. MCP server app -> Azure Resource Manager + Azure Storage (user_impersonation)'
Grant-AdminConsent -AppId $state.serverAppId

Write-Host "`nDone. Next: ./4-setup-web.ps1 (browser sign-in redirect), then: python webapp.py"
