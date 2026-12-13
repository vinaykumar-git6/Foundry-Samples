<#
.SYNOPSIS
  Step 1 - Deploy Azure MCP Server (storage tools, on-behalf-of auth), publish it through API Management,
  and create a demo storage account.

.DESCRIPTION
  Idempotent: safe to re-run. Needs Contributor on the subscription, API Management Service Contributor on
  the APIM instance in config.ps1, and permission to create app registrations.
   1. Provisions the official azmcp-obo-template (./mcp-server) with azd into the resource group $ResourceGroup from config.local.ps1:
      Azure MCP Server on Container Apps (read-only storage tools, --outgoing-auth-strategy UseOnBehalfOf),
      its server app registration (scope Mcp.Tools.ReadWrite) and a managed identity used as its credential.
      The Container App ingress only accepts the API Management gateway's IPs.
   2. Creates a demo storage account with two containers, and gives the signed-in user
      'Storage Blob Data Reader' on it. Nothing else gets a role: not the MCP server, not the agent.
   3. Publishes the server in API Management as an MCP server (backend + 'mcp' API + token-validation policy).
      Clients (the Foundry agent) use the APIM URL; the user's token is passed through for on-behalf-of.
   4. Checks that anonymous calls are rejected by APIM (401) and that the Container App can't be called directly (403).
  The tenant-wide consent for the server app is done by an admin in ./3-grant-consent.ps1.

.EXAMPLE
  ./1-deploy-mcp-server.ps1
#>
[CmdletBinding()]
param()
. "$PSScriptRoot/config.ps1"

Write-Step '1/4 Provision Azure MCP Server (azd, official template), ingress limited to API Management'
Invoke-Native az account set --subscription $SubscriptionId | Out-Null
Invoke-Native az group create -n $ResourceGroup -l $Location --tags project=obo-poc-sa -o none | Out-Null
$apimGateway = Get-ApimGateway
Write-Host "API Management $ApimName gateway $($apimGateway.GatewayUrl), outbound $($apimGateway.IpRanges -join ', ')"
Push-Location (Join-Path $Root 'mcp-server')
try {
    $envs = (Invoke-Native azd env list --output json | Out-String) | ConvertFrom-Json
    if (-not ($envs | Where-Object { $_.Name -eq $AzdEnvName })) {
        Invoke-Native azd env new $AzdEnvName --subscription $SubscriptionId --location $Location --no-prompt | Out-Null
    }
    Invoke-Native azd env select $AzdEnvName | Out-Null
    Invoke-Native azd env set AZURE_RESOURCE_GROUP $ResourceGroup | Out-Null
    Invoke-Native azd env set MCP_INGRESS_ALLOWED_IPS ($apimGateway.IpRanges -join ',') | Out-Null
    # Names used by infra/main.parameters.json (values from config.local.ps1).
    Invoke-Native azd env set ACA_NAME $AcaName | Out-Null
    Invoke-Native azd env set ENTRA_APP_SERVER_DISPLAY_NAME $McpServerAppDisplayName | Out-Null
    Invoke-Native azd env set ENTRA_APP_CLIENT_DISPLAY_NAME $McpClientAppDisplayName | Out-Null
    $env:AZURE_DEV_USER_AGENT = 'microsoft_foundry_skill'
    try { Invoke-Native azd provision --no-prompt }
    finally { Remove-Item Env:AZURE_DEV_USER_AGENT -ErrorAction SilentlyContinue }
    $values = (Invoke-Native azd env get-values --output json | Out-String) | ConvertFrom-Json
}
finally { Pop-Location }

$serverAppId = $values.ENTRA_APP_SERVER_CLIENT_ID
$serverSpId = Invoke-Native az ad sp show --id $serverAppId --query id -o tsv
$containerAppUrl = $values.CONTAINER_APP_URL
Write-Host "Container App  : $containerAppUrl (APIM backend only)"
Write-Host "Server app ID  : $serverAppId (scope $McpScopeValue)"

Write-Step '2/4 Demo storage account + containers + data-reader role for you'
$rgId = Invoke-Native az group show -n $ResourceGroup --query id -o tsv
$hash = [Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($rgId.ToLowerInvariant()))
$suffix = ([Convert]::ToHexString($hash)).Substring(0, 10).ToLowerInvariant()
$existing = @(Invoke-AzJson storage account list -g $ResourceGroup --query "[?tags.purpose=='obo-demo'].name")
$storageName = if ($existing.Count -gt 0) { $existing[0] } else { "$StorageAccountPrefix$suffix" }
Invoke-Native az storage account create -n $storageName -g $ResourceGroup -l $Location --sku Standard_LRS `
    --allow-shared-key-access false --allow-blob-public-access false --min-tls-version TLS1_2 `
    --tags purpose=obo-demo project=obo-poc-sa -o none | Out-Null
foreach ($container in $DemoContainers) {
    $exists = Invoke-Native az storage container-rm exists --storage-account $storageName -g $ResourceGroup -n $container --query exists -o tsv
    if ($exists -ne 'true') { Invoke-Native az storage container-rm create --storage-account $storageName -g $ResourceGroup -n $container -o none | Out-Null }
}
$userId = Invoke-Native az ad signed-in-user show --query id -o tsv
$userUpn = Invoke-Native az ad signed-in-user show --query userPrincipalName -o tsv
$storageId = Invoke-Native az storage account show -n $storageName -g $ResourceGroup --query id -o tsv
$hasRole = Invoke-Native az role assignment list --assignee $userId --scope $storageId --role 'Storage Blob Data Reader' --query '[].id' -o tsv
if (-not $hasRole) {
    Invoke-Native az role assignment create --assignee-object-id $userId --assignee-principal-type User `
        --role 'Storage Blob Data Reader' --scope $storageId -o none | Out-Null
}
Write-Host "Storage account $storageName with containers: $($DemoContainers -join ', ')"
Write-Host "$userUpn has 'Storage Blob Data Reader' on it (role assignments can take a few minutes to apply)."
# Tenant policy forces publicNetworkAccess=Disabled on storage, so the MCP server reaches blob data privately.
Connect-StoragePrivateEndpoint -StorageAccountId $storageId -SubnetId $values.PRIVATE_ENDPOINT_SUBNET_ID -DnsZoneId $values.BLOB_PRIVATE_DNS_ZONE_ID

Write-Step '3/4 Publish the MCP server in API Management'
$state = Get-State
$agentIdentityAppId = if ($state['agentIdentityId']) { Invoke-Native az ad sp show --id $state['agentIdentityId'] --query appId -o tsv } else { '' }
$mcpUrl = Publish-ApimMcpServer -BackendUrl $containerAppUrl -ServerAppId $serverAppId -AgentIdentityAppId $agentIdentityAppId
Write-Host "MCP server URL (use this): $mcpUrl"

Write-Step '4/4 Smoke test: anonymous calls rejected; Container App not reachable directly'
function Get-AnonymousStatus([string]$Url) {
    try { (Invoke-WebRequest -Method Post -Uri $Url -ContentType 'application/json' -Body '{}' -SkipHttpErrorCheck -TimeoutSec 60).StatusCode } catch { 0 }
}
# A new APIM API and ingress rules can take a minute to apply.
$deadline = (Get-Date).AddMinutes(3)
do {
    $viaApim = Get-AnonymousStatus $mcpUrl
    $direct = Get-AnonymousStatus $containerAppUrl
    $prm = Invoke-WebRequest -Uri "$mcpUrl/.well-known/oauth-protected-resource" -SkipHttpErrorCheck -TimeoutSec 60
    if ($viaApim -eq 401 -and $direct -eq 403 -and $prm.StatusCode -eq 200) { break }
    Start-Sleep -Seconds 15
} while ((Get-Date) -lt $deadline)
if ($viaApim -ne 401) { throw "Expected HTTP 401 from $mcpUrl without a token, got $viaApim" }
if ($direct -ne 403) { throw "Expected HTTP 403 (IP restriction) from $containerAppUrl, got $direct" }
if ($prm.StatusCode -ne 200 -or ($prm.Content | ConvertFrom-Json).resource -ne $mcpUrl) {
    throw "Expected protected-resource metadata for $mcpUrl (HTTP 200), got $($prm.StatusCode)"
}
Write-Host "Anonymous POST $mcpUrl -> 401 (OK: APIM requires an Entra user token)"
Write-Host "Anonymous POST $containerAppUrl -> 403 (OK: only API Management can reach the Container App)"
Write-Host "GET $mcpUrl/.well-known/oauth-protected-resource -> 200, resource = APIM URL (OK)"

Save-State @{
    tenantId = $TenantId; subscriptionId = $SubscriptionId; resourceGroup = $ResourceGroup
    mcpServerUrl = $mcpUrl; containerAppUrl = $containerAppUrl; apimName = $ApimName; apimApiName = $ApimApiName
    serverAppId = $serverAppId; serverSpId = $serverSpId
    templateClientAppId = $values.ENTRA_APP_CLIENT_CLIENT_ID; containerAppName = $values.CONTAINER_APP_NAME
    storageAccount = $storageName
    privateEndpointSubnetId = $values.PRIVATE_ENDPOINT_SUBNET_ID; blobPrivateDnsZoneId = $values.BLOB_PRIVATE_DNS_ZONE_ID
}
Write-Host "`nDone. Next: ./2-setup-agent.ps1"
