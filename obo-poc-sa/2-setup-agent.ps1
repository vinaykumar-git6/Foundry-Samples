<#
.SYNOPSIS
  Step 2 - Create the Foundry agent and wire user delegation (agent identity on behalf of the user) to the MCP server.

.DESCRIPTION
  Idempotent: safe to re-run. Requires ./1-deploy-mcp-server.ps1 first (reads .obo-sa-state.json).
  Needs the Foundry User role (or higher) on the project, API Management Service Contributor on the APIM
  instance, and permission to create app registrations.
   1. Create the prompt agent (gives it an agent identity and an agent blueprint).
   2. Let the agent endpoint accept user tokens issued for the blueprint (AgentBlueprint scheme).
   3. Register the client app that users sign in to; it asks for the blueprint's access_agent scope.
   4. Record on the blueprint that the agent may call the MCP server's Mcp.Tools.ReadWrite scope.
   5. Restrict the API Management MCP server policy to tokens requested by this agent identity.
   6. Project connection to the APIM MCP URL with authType AgentOnBehalfOfUser (this is the token exchange).
   7. Publish an agent version whose MCP tool uses that connection.
  The tenant-wide consents are done by an admin in ./3-grant-consent.ps1.

.EXAMPLE
  ./2-setup-agent.ps1
#>
[CmdletBinding()]
param()
. "$PSScriptRoot/config.ps1"

$state = Get-State
foreach ($key in 'mcpServerUrl', 'containerAppUrl', 'serverAppId', 'serverSpId') {
    if (-not $state[$key]) { throw "Missing '$key' in $StateFile. Run ./1-deploy-mcp-server.ps1 first (it publishes the MCP server in API Management)." }
}
$mcpUrl, $serverAppId, $serverSpId = $state.mcpServerUrl, $state.serverAppId, $state.serverSpId
$mcpScope = "api://$serverAppId/$McpScopeValue"
$instructions = @"
You help the signed-in user see their Azure Storage. Use only the Azure MCP storage tools.
- To list storage accounts, call storage_account_get with subscription '$SubscriptionId'.
- To list blob containers, call storage_blob_container_get with the account name.
Report only what the tools return, as a short table (account, resource group, location, containers).
If a tool returns an authorization error, say the signed-in user doesn't have access to that resource.
"@

Write-Step '1/7 Prompt agent'
$agentUrl = "$FoundryProject/agents/$AgentName`?api-version=v1"
$agent = try { Invoke-AzRest -Method get -Url $agentUrl -Resource $FoundryResource } catch { $null }
if (-not $agent) {
    Invoke-AzRest -Method post -Url "$FoundryProject/agents?api-version=v1" -Resource $FoundryResource -Body @{
        name = $AgentName; definition = @{ kind = 'prompt'; model = $ModelDeployment; instructions = $instructions }
    } | Out-Null
    $agent = Invoke-AzRest -Method get -Url $agentUrl -Resource $FoundryResource
}
$agentIdentityId = $agent.instance_identity.principal_id
$blueprintAppId = $agent.blueprint.client_id
$blueprintName = $agent.blueprint_reference.blueprint_id
Write-Host "Agent identity (service principal): $agentIdentityId"
Write-Host "Agent blueprint: app $blueprintAppId, name $blueprintName"

Write-Step '2/7 Agent endpoint accepts blueprint tokens (AgentBlueprint), keeps AzureRbac for the portal'
Invoke-AzRest -Method patch -Url $agentUrl -Resource $FoundryResource -ContentType 'application/merge-patch+json' -Body @{
    agent_endpoint = @{ authorization_schemes = @(
            @{ type = 'AzureRbac'; isolation_key_source = @{ kind = 'Entra' } },
            @{ type = 'AgentBlueprint'; isolation_key_source = @{ kind = 'Entra' } }) }
} | Out-Null
$schemes = (Invoke-AzRest -Method get -Url $agentUrl -Resource $FoundryResource).agent_endpoint.authorization_schemes.type
Write-Host "Schemes: $($schemes -join ', ')"

Write-Step "3/7 Client app '$ClientAppName' (users sign in here; it asks for access_agent on the blueprint)"
$clientAppId = Invoke-Native az ad app list --display-name $ClientAppName --query '[0].appId' -o tsv
if (-not $clientAppId) {
    $clientAppId = Invoke-Native az ad app create --display-name $ClientAppName --sign-in-audience AzureADMyOrg `
        --public-client-redirect-uris http://localhost --query appId -o tsv
}
if (-not (Invoke-Native az ad sp list --filter "appId eq '$clientAppId'" --query '[0].id' -o tsv)) {
    Invoke-Native az ad sp create --id $clientAppId -o none | Out-Null
}
$accessAgentId = Invoke-Native az ad sp show --id $blueprintAppId --query "oauth2PermissionScopes[?value=='access_agent'].id | [0]" -o tsv
$declared = Invoke-Native az ad app show --id $clientAppId --query "requiredResourceAccess[?resourceAppId=='$blueprintAppId'].resourceAccess[].id" -o tsv
if ($declared -notcontains $accessAgentId) {
    Invoke-Native az ad app permission add --id $clientAppId --api $blueprintAppId --api-permissions "$accessAgentId=Scope" | Out-Null
}
Write-Host "Client app $clientAppId requests api://$blueprintAppId/access_agent (consent: step 3)"

Write-Step "4/7 Blueprint declares the MCP server permission ($mcpScope)"
$scopeId = Invoke-Native az ad app show --id $serverAppId --query "api.oauth2PermissionScopes[?value=='$McpScopeValue'].id | [0]" -o tsv
Invoke-AzRest -Method patch -Url "$FoundryProject/managedAgentIdentityBlueprints/$blueprintName`?api-version=2025-05-01" -Resource $FoundryResource -Body @{
    requiredResourceAccess = @(@{ resourceAppId = $serverAppId; resourceAccess = @(@{ id = $scopeId; type = 'Scope' }) })
    inheritablePermissions = @(@{ resourceAppId = $serverAppId; inheritableScopes = @{ '@odata.type' = '#microsoft.graph.allAllowedScopes'; kind = 'allAllowed' } })
} | Out-Null
Write-Host "Declared $McpScopeValue ($scopeId) on blueprint $blueprintName"

Write-Step "5/7 API Management accepts MCP calls only from this agent identity"
$agentIdentityAppId = Invoke-Native az ad sp show --id $agentIdentityId --query appId -o tsv
$apimMcpUrl = Publish-ApimMcpServer -BackendUrl $state.containerAppUrl -ServerAppId $serverAppId -AgentIdentityAppId $agentIdentityAppId
if ($apimMcpUrl -ne $mcpUrl) { throw "APIM MCP URL $apimMcpUrl differs from $mcpUrl in $StateFile. Re-run ./1-deploy-mcp-server.ps1." }

Write-Step "6/7 Connection '$ConnectionName' (AgentOnBehalfOfUser = token exchange by the agent identity)"
$connection = Invoke-AzRest -Method put -Url "https://management.azure.com$FoundryArmId/connections/$ConnectionName`?api-version=2025-06-01" -Body @{
    properties = @{ category = 'RemoteTool'; target = $mcpUrl; authType = 'AgentOnBehalfOfUser'; scopes = @($mcpScope); metadata = @{ type = 'generic_mcp' } }
}
Write-Host "Connection: authType=$($connection.properties.authType) target=$($connection.properties.target) scopes=$($connection.properties.scopes -join ',')"

Write-Step '7/7 Agent version with the Azure Storage MCP tool'
$tool = [ordered]@{
    type = 'mcp'; server_label = 'azure_storage'; server_url = $mcpUrl; project_connection_id = $ConnectionName
    require_approval = 'never'; allowed_tools = @('storage_account_get', 'storage_blob_container_get')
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

Save-State @{
    agentName = $AgentName; agentIdentityId = $agentIdentityId; blueprintAppId = $blueprintAppId; blueprintName = $blueprintName
    clientAppId = $clientAppId; foundryProject = $FoundryProject; connectionName = $ConnectionName
}
Write-Host "`nDone. Next: an Entra admin runs ./3-grant-consent.ps1 (see ENTRA-SETUP.md)"
