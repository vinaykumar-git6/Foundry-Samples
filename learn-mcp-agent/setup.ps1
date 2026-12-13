<#
.SYNOPSIS
  Create a Foundry agent that calls the JWT-protected Microsoft Learn MCP server in API Management,
  authenticating as its own agent identity (app-only; no user delegation, no on-behalf-of).

.DESCRIPTION
  Idempotent: safe to re-run. Needs a Foundry role that can create agents and project connections
  (for example Contributor on the project), and owner of the Learn MCP API app registration ($McpApiAppId) or
  Cloud Application Administrator (to assign its app role).
   1. Prompt agent '$AgentName' (Foundry gives it an agent identity).
   2. App role 'Tools.Read.All' on the Learn MCP API -> the agent identity. This is what puts
      "roles": ["Tools.Read.All"] in the JWT; the APIM policy rejects tokens without it (403).
   3. Project connection with authType AgenticIdentityToken and the API's audience: Agent Service gets a
      JWT for the agent identity and sends it as "Authorization: Bearer" on every MCP call.
   4. Agent version whose MCP tool uses that connection (three read-only Learn tools).
   5. Smoke test: an anonymous call to the APIM MCP URL is rejected (401).
  Nothing in API Management is changed.

.EXAMPLE
  ./setup.ps1
#>
[CmdletBinding()]
param()
. "$PSScriptRoot/config.ps1"

$instructions = @"
You answer questions about Microsoft products and Azure using only the Microsoft Learn MCP tools.
- Always call microsoft_docs_search first; use microsoft_docs_fetch for detail and microsoft_code_sample_search for code.
- Answer concisely in Markdown and cite the Learn pages you used as links.
- If the tools return nothing relevant or fail, say so instead of answering from memory.
"@

Write-Step "1/5 Prompt agent '$AgentName'"
$agentUrl = "$FoundryProject/agents/$AgentName`?api-version=v1"
$agent = try { Invoke-AzRest -Method get -Url $agentUrl -Resource $FoundryResource } catch { $null }
if (-not $agent) {
    Invoke-AzRest -Method post -Url "$FoundryProject/agents?api-version=v1" -Resource $FoundryResource -Body @{
        name = $AgentName; definition = @{ kind = 'prompt'; model = $ModelDeployment; instructions = $instructions }
    } | Out-Null
    $agent = Invoke-AzRest -Method get -Url $agentUrl -Resource $FoundryResource
}
$agentIdentityId = $agent.instance_identity.principal_id
$agentIdentityAppId = Invoke-Native az ad sp show --id $agentIdentityId --query appId -o tsv
Write-Host "Agent identity: object $agentIdentityId, client $agentIdentityAppId"

Write-Step "2/5 App role $McpAppRole on the Learn MCP API -> agent identity"
$apiSp = Invoke-AzJson ad sp show --id $McpApiAppId --query "{id:id, name:displayName, roles:appRoles}"
$roleId = ($apiSp.roles | Where-Object value -eq $McpAppRole).id
if (-not $roleId) { throw "App role $McpAppRole not found on $($apiSp.name)" }
$assigned = (Invoke-AzJson rest --method get --url "https://graph.microsoft.com/v1.0/servicePrincipals/$($apiSp.id)/appRoleAssignedTo").value |
    Where-Object { $_.principalId -eq $agentIdentityId -and $_.appRoleId -eq $roleId }
$roleAssigned = [bool]$assigned
if (-not $assigned) {
    try {
        Invoke-AzRest -Method post -Url "https://graph.microsoft.com/v1.0/servicePrincipals/$($apiSp.id)/appRoleAssignedTo" -Body @{
            principalId = $agentIdentityId; resourceId = $apiSp.id; appRoleId = $roleId
        } | Out-Null
        $roleAssigned = $true
        Write-Host "Assigned $McpAppRole ($roleId) on '$($apiSp.name)' to the agent identity"
    }
    catch {
        if ($_.Exception.Message -notmatch 'Authorization_RequestDenied|Insufficient privileges') { throw }
        # Needs an owner of the API app or Cloud Application Administrator (activate it in PIM, then az login again).
        Write-Warning @"
You can't assign app roles on '$($apiSp.name)'. Ask an Entra admin (Cloud Application Administrator) to run
this once, or activate that role in PIM, run 'az login --tenant $TenantId' and re-run ./setup.ps1:

  POST https://graph.microsoft.com/v1.0/servicePrincipals/$($apiSp.id)/appRoleAssignedTo
  { "principalId": "$agentIdentityId", "resourceId": "$($apiSp.id)", "appRoleId": "$roleId" }

Until then APIM answers the agent's MCP calls with 403 (valid JWT, no $McpAppRole role).
"@
    }
}
else { Write-Host "Already assigned: $McpAppRole on '$($apiSp.name)'" }

Write-Step "3/5 Connection '$ConnectionName' (AgenticIdentityToken: the agent's own JWT)"
$audience = (Invoke-Native az ad app show --id $McpApiAppId --query 'identifierUris[0]' -o tsv)
$connection = Invoke-AzRest -Method put -Url "https://management.azure.com$FoundryArmId/connections/$ConnectionName`?api-version=2025-06-01" -Body @{
    properties = @{ category = 'RemoteTool'; target = $McpServerUrl; authType = 'AgenticIdentityToken'; audience = $audience; metadata = @{ type = 'custom_MCP' } }
}
Write-Host "Connection: authType=$($connection.properties.authType) target=$($connection.properties.target) audience=$($connection.properties.audience)"

Write-Step '4/5 Agent version with the Microsoft Learn MCP tool'
$tool = [ordered]@{
    type = 'mcp'; server_label = 'microsoft_learn'; server_url = $McpServerUrl; project_connection_id = $ConnectionName
    require_approval = 'never'; allowed_tools = $AllowedTools
}
$latest = (Invoke-AzRest -Method get -Url $agentUrl -Resource $FoundryResource).versions.latest
$current = $latest.definition.PSObject.Properties['tools'] ? @($latest.definition.tools) : @()
# The service normalizes server_url (trailing '/') and allowed_tools ({tool_names: [...]}); compare normalized values.
function Get-ToolKey($t) {
    $names = if ($t.allowed_tools -is [array]) { $t.allowed_tools } elseif ($t.allowed_tools) { $t.allowed_tools.tool_names } else { @() }
    "$($t.type)|$($t.server_label)|$("$($t.server_url)".TrimEnd('/'))|$($t.project_connection_id)|$($t.require_approval)|$((@($names) | Sort-Object) -join ',')"
}
$wanted = Get-ToolKey ([pscustomobject]$tool)
$have = @($current | ForEach-Object { Get-ToolKey $_ }) -join ';'
if ($have -ne $wanted -or $latest.definition.instructions -ne $instructions) {
    $version = Invoke-AzRest -Method post -Url "$FoundryProject/agents/$AgentName/versions?api-version=v1" -Resource $FoundryResource -Body @{
        definition = @{ kind = 'prompt'; model = $ModelDeployment; instructions = $instructions; tools = @($tool) }
    }
    Write-Host "Published $AgentName version $($version.version)"
}
else { Write-Host "$AgentName version $($latest.version) is already up to date" }

Write-Step '5/5 Smoke test: anonymous MCP call must be rejected by APIM'
$status = try {
    (Invoke-WebRequest -Method Post -Uri $McpServerUrl -ContentType 'application/json' -Body '{}' -SkipHttpErrorCheck -TimeoutSec 60).StatusCode
} catch { 0 }
if ($status -ne 401) { throw "Expected HTTP 401 from $McpServerUrl without a token, got $status" }
Write-Host "Anonymous POST $McpServerUrl -> 401 (OK: APIM requires a JWT)"

Save-State @{
    tenantId = $TenantId; foundryProject = $FoundryProject; agentName = $AgentName
    agentIdentityId = $agentIdentityId; agentIdentityAppId = $agentIdentityAppId
    connectionName = $ConnectionName; mcpServerUrl = $McpServerUrl; mcpAudience = $audience; mcpAppRole = $McpAppRole
    mcpAppRoleAssigned = $roleAssigned
}
$next = if ($roleAssigned) { 'Start the web page' } else { 'After the admin grant above, start the web page' }
Write-Host "`nDone. $next`: .\.venv\Scripts\python.exe app.py   (a new app role can take a few minutes to reach tokens)"
