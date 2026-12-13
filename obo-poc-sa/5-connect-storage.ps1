<#
.SYNOPSIS
  Let the MCP server read blob data in another storage account (adds a Blob private endpoint in its VNet).

.DESCRIPTION
  Storage accounts in this tenant have public network access disabled by policy, so the MCP server
  (and therefore the UI and agent) can only list containers through a private endpoint. Idempotent.
  Needs: Network Contributor on the resource group $ResourceGroup, and rights on the target account to approve the connection
  (otherwise the account owner must approve it). Data access is still decided by the signed-in user's RBAC.

.EXAMPLE
  ./5-connect-storage.ps1 -StorageAccountId /subscriptions/<sub>/resourceGroups/<rg>/providers/Microsoft.Storage/storageAccounts/<name>
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('^/subscriptions/[^/]+/resourceGroups/[^/]+/providers/Microsoft\.Storage/storageAccounts/[a-z0-9]{3,24}$')]
    [string]$StorageAccountId
)
. "$PSScriptRoot/config.ps1"

$state = Get-State
foreach ($key in 'privateEndpointSubnetId', 'blobPrivateDnsZoneId') {
    if (-not $state[$key]) { throw "Missing '$key' in state. Run ./1-deploy-mcp-server.ps1 first." }
}
if ($PSCmdlet.ShouldProcess($StorageAccountId, "Create Blob private endpoint in $ResourceGroup")) {
    Connect-StoragePrivateEndpoint -StorageAccountId $StorageAccountId -SubnetId $state.privateEndpointSubnetId -DnsZoneId $state.blobPrivateDnsZoneId
}
