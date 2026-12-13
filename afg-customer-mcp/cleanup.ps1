#Requires -Version 7
<#
  Removes only what setup.ps1 created. Shared resources (API Management instance, Foundry account) are kept.
    ./cleanup.ps1                 # APIM APIs/backend, resource group, app registrations
    ./cleanup.ps1 -RemoveModel    # also delete the gpt-5.4 deployment and your 'Cognitive Services OpenAI User' role
#>
param([switch]$RemoveModel)
. "$PSScriptRoot/config.ps1"
Invoke-Native az account set --subscription $SubscriptionId | Out-Null
$v = "api-version=$ApimApiVersion"

Write-Step 'API Management: MCP server, REST API, backend'
foreach ($path in "/apis/$ApimMcpName", "/apis/$ApimRestApiName", "/backends/$ApimBackendName") {
    try { Invoke-Native az rest --method delete --url "$(Get-ApimArmUrl $path)?$v" | Out-Null; Write-Host "  deleted $path" }
    catch { Write-Host "  $path not found" }
}

Write-Step "Resource group $ResourceGroup (registry, Key Vault, Container Apps environment and app)"
if ((Invoke-Native az group exists -n $ResourceGroup) -eq 'true') {
    Invoke-Native az group delete -n $ResourceGroup --yes --no-wait | Out-Null
    Write-Host '  deletion started (Key Vault stays soft-deleted for 7 days; purge with: az keyvault purge -n <name>)'
}

$state = Get-State
if ($IsWindows -and $state.clientCertThumbprint -and (Test-Path "Cert:\CurrentUser\My\$($state.clientCertThumbprint)")) {
    Remove-Item "Cert:\CurrentUser\My\$($state.clientCertThumbprint)" -DeleteKey
    Write-Host "  removed client certificate $($state.clientCertThumbprint) from Cert:\CurrentUser\My"
}

Write-Step 'Foundry role assignment of the client app (before the app is deleted, so it is not left orphaned)'
$clientApp = Get-GraphApp $ClientAppName
if ($clientApp) {
    $clientSpId = Invoke-Native az ad sp show --id $clientApp.appId --query id -o tsv
    $scope = Invoke-Native az cognitiveservices account show -g $FoundryResourceGroup -n $FoundryAccount --query id -o tsv
    foreach ($id in @(Invoke-AzJson role assignment list --assignee $clientSpId --scope $scope --query '[].id')) {
        Invoke-Native az role assignment delete --ids $id | Out-Null; Write-Host "  removed $id"
    }
}

Write-Step 'Entra ID app registrations (app role assignments go with them)'
foreach ($name in $ClientAppName, $McpAppName, $ApiAppName) {
    $app = Get-GraphApp $name
    if ($app) { Invoke-Native az ad app delete --id $app.appId | Out-Null; Write-Host "  deleted $name ($($app.appId))" }
}

if ($RemoveModel) {
    Write-Step "Foundry: $ModelDeployment deployment and role assignment"
    Invoke-Native az cognitiveservices account deployment delete -g $FoundryResourceGroup -n $FoundryAccount --deployment-name $ModelDeployment | Out-Null
}
if (Test-Path $StateFile) { Remove-Item $StateFile }
Write-Host "`nCleanup done." -ForegroundColor Green
