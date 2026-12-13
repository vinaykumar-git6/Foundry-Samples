<#
.SYNOPSIS
  Remove everything obo-poc-sa created (names from config.local.ps1). Asks for confirmation (use -Confirm:$false to skip).

.DESCRIPTION
  Deletes, in order:
   1. The Foundry agent (this also deletes its agent identity, its blueprint and the consent grants they hold).
   2. The project connection $ConnectionName.
   3. The client app registration $ClientAppName (and its consent grants).
   4. The MCP server API $ApimApiName and backend $ApimBackendName in API Management (the APIM
      instance and everything else in it stay).
   5. The resource group $ResourceGroup via `azd down` (Container App, managed identity, Application Insights,
      demo storage account and its role assignments).
   6. The template's server and client app registrations (`azd down` doesn't delete Entra apps).
   7. The local state file.
  Nothing outside these objects is touched (the Foundry project, model deployment and APIM instance stay).
#>
[CmdletBinding(SupportsShouldProcess, ConfirmImpact = 'High')]
param()
. "$PSScriptRoot/config.ps1"

$state = Get-State
if (-not $PSCmdlet.ShouldProcess("agent $AgentName, connection $ConnectionName, app $ClientAppName, APIM API $ApimApiName + backend $ApimBackendName, resource group $ResourceGroup, MCP server app registrations", 'Delete')) { return }

Write-Step "1. Agent $AgentName"
try { Invoke-AzRest -Method delete -Url "$FoundryProject/agents/$AgentName`?api-version=v1" -Resource $FoundryResource | Out-Null; Write-Host 'deleted' }
catch { Write-Host "skipped: $($_.Exception.Message.Split("`n")[0])" }

Write-Step "2. Connection $ConnectionName"
try { Invoke-AzRest -Method delete -Url "https://management.azure.com$FoundryArmId/connections/$ConnectionName`?api-version=2025-06-01" | Out-Null; Write-Host 'deleted' }
catch { Write-Host "skipped: $($_.Exception.Message.Split("`n")[0])" }

Write-Step "3. Client app $ClientAppName"
$clientAppId = Invoke-Native az ad app list --display-name $ClientAppName --query '[0].appId' -o tsv
if ($clientAppId) { Invoke-Native az ad app delete --id $clientAppId | Out-Null; Write-Host "deleted $clientAppId" } else { Write-Host 'not found' }

Write-Step "4. API Management: MCP server $ApimApiName and backend $ApimBackendName in $ApimName"
foreach ($path in "/apis/$ApimApiName`?deleteRevisions=true&", "/backends/$ApimBackendName`?") {
    try { Invoke-AzRest -Method delete -Url "$(Get-ApimArmUrl $path)api-version=$ApimApiVersion" | Out-Null; Write-Host "deleted $($path.Split('?')[0])" }
    catch { Write-Host "skipped $($path.Split('?')[0]): $($_.Exception.Message.Split("`n")[0])" }
}

Write-Step "5. Resource group $ResourceGroup (azd down)"
Push-Location (Join-Path $Root 'mcp-server')
try {
    if ((Invoke-Native az group exists -n $ResourceGroup) -eq 'true') { Invoke-Native azd down --force --purge --no-prompt | Out-Null; Write-Host 'deleted' }
    else { Write-Host 'not found' }
}
finally { Pop-Location }

Write-Step '6. MCP server app registrations (server + template client)'
foreach ($appId in @($state['serverAppId'], $state['templateClientAppId']) | Where-Object { $_ }) {
    if (Invoke-Native az ad app list --app-id $appId --query '[0].appId' -o tsv) { Invoke-Native az ad app delete --id $appId | Out-Null; Write-Host "deleted $appId" }
    else { Write-Host "not found: $appId" }
}

Write-Step '7. Local state'
Remove-Item -LiteralPath $StateFile -ErrorAction SilentlyContinue
Write-Host 'done'
