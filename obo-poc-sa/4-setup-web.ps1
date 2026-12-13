<#
.SYNOPSIS
  Enable localhost SPA sign-in on the existing POC client app without adding permissions or secrets.
.EXAMPLE
  ./4-setup-web.ps1 -WhatIf
.EXAMPLE
  ./4-setup-web.ps1
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [ValidateRange(1024, 65535)]
    [int]$Port = 8765
)
. "$PSScriptRoot\config.ps1"

$state = Get-State
foreach ($key in 'clientAppId', 'tenantId', 'blueprintAppId') {
    if (-not $state[$key]) { throw "Missing '$key' in state. Run ./2-setup-agent.ps1 first." }
    [guid]::Parse($state[$key]) | Out-Null
}
$redirectUri = "http://localhost:$Port/redirect.html"
$action = "Merge SPA redirect URI '$redirectUri'; preserve desktop redirects and all existing permissions"
if ($WhatIfPreference) {
    $PSCmdlet.ShouldProcess($state.clientAppId, $action) | Out-Null
    Write-Host 'Offline dry run only. No Graph calls, consent grants, Azure roles, or resources changed.'
    return
}

$tenant = (Invoke-Native az account show --query tenantId -o tsv | Out-String).Trim()
if ($tenant -ne $state.tenantId) {
    throw "Azure CLI is signed in to a different tenant. Run az login --tenant $($state.tenantId), then retry."
}
# Object-id URL: az.cmd (cmd.exe) mis-parses the applications(appId='...') form.
$objectId = (Invoke-Native az ad app show --id $state.clientAppId --query id -o tsv | Out-String).Trim()
$url = "https://graph.microsoft.com/v1.0/applications/$objectId"
$app = Invoke-AzRest -Method get -Url "$url`?`$select=id,spa"
$uris = @($app.spa.redirectUris | Where-Object { $_ })
if ($uris -contains $redirectUri) {
    Write-Host "Already configured: $redirectUri (no changes)."
    return
}
if ($PSCmdlet.ShouldProcess($state.clientAppId, $action)) {
    Invoke-AzRest -Method patch -Url $url -Body @{
        spa = @{ redirectUris = @($uris + $redirectUri | Sort-Object -Unique) }
    } | Out-Null
    $verified = Invoke-AzRest -Method get -Url "$url`?`$select=spa"
    if (@($verified.spa.redirectUris) -notcontains $redirectUri) {
        throw 'SPA redirect URI verification failed. Open the client app Authentication page in Entra.'
    }
    Write-Host "Verified SPA redirect: $redirectUri"
    Write-Host 'No implicit grant, client secret, consent grant, or Azure role was added.'
}
