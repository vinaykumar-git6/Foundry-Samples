<#
.SYNOPSIS
  Remove what learn-mcp-agent created. Asks for confirmation (use -Confirm:$false to skip).

.DESCRIPTION
  Deletes the app role assignment (Tools.Read.All -> agent identity), the Foundry agent (this also deletes
  its agent identity), the project connection, the tools.read consent given to the SoapUI client app
  ($SoapUiClientAppId) and the local state file. The APIM MCP server, its policy, the Learn MCP API app
  registration, the SoapUI client app itself and the Foundry project are not touched.
#>
[CmdletBinding(SupportsShouldProcess, ConfirmImpact = 'High')]
param()
. "$PSScriptRoot/config.ps1"

$state = Get-State
if (-not $PSCmdlet.ShouldProcess("agent $AgentName, its $McpAppRole assignment, connection $ConnectionName", 'Delete')) { return }

Write-Step "1. App role assignment ($McpAppRole -> agent identity)"
if ($state['agentIdentityId']) {
    $apiSpId = Invoke-Native az ad sp show --id $McpApiAppId --query id -o tsv
    $grants = (Invoke-AzJson rest --method get --url "https://graph.microsoft.com/v1.0/servicePrincipals/$apiSpId/appRoleAssignedTo").value |
        Where-Object principalId -eq $state['agentIdentityId']
    foreach ($g in @($grants)) {
        Invoke-Native az rest --method delete --url "https://graph.microsoft.com/v1.0/servicePrincipals/$apiSpId/appRoleAssignedTo/$($g.id)" | Out-Null
        Write-Host "deleted $($g.id)"
    }
    if (-not @($grants).Count) { Write-Host 'none found' }
}
else { Write-Host 'no agent identity in state; skipped' }

Write-Step "2. Agent $AgentName"
try { Invoke-AzRest -Method delete -Url "$FoundryProject/agents/$AgentName`?api-version=v1" -Resource $FoundryResource | Out-Null; Write-Host 'deleted' }
catch { Write-Host "skipped: $($_.Exception.Message.Split("`n")[0])" }

Write-Step "3. Connection $ConnectionName"
try { Invoke-AzRest -Method delete -Url "https://management.azure.com$FoundryArmId/connections/$ConnectionName`?api-version=2025-06-01" | Out-Null; Write-Host 'deleted' }
catch { Write-Host "skipped: $($_.Exception.Message.Split("`n")[0])" }

Write-Step '4. SoapUI: tools.read consent on the SoapUI client app'
try { & "$PSScriptRoot/soapui/setup-obo-client.ps1" -Remove }
catch { Write-Host "skipped: $($_.Exception.Message.Split("`n")[0])" }

Write-Step '5. Local state'
Remove-Item -LiteralPath $StateFile -ErrorAction SilentlyContinue
Write-Host 'done'
