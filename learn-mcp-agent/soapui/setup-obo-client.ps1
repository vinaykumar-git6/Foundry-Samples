<#
.SYNOPSIS
  Let the existing public client app ($SoapUiClientAppId in ../config.local.ps1) get a JWT for the Learn MCP API
  (scope tools.read), for the SoapUI project.

.DESCRIPTION
  Idempotent: safe to re-run. Reuses the public client created by ../../obo-poc/1-obo (no new app, no secret).
  Needs Cloud Application Administrator (or Global Administrator): 'tools.read' requires admin consent.
   1. Checks the client app: public client with redirect http://localhost (used by SoapUI's loopback sign-in).
   2. Declares the delegated permission 'tools.read' on the Learn MCP API app (requiredResourceAccess).
   3. Tenant-wide admin consent for 'tools.read' (so users sign in without a consent prompt).
   4. Writes Learn-MCP-JWT-soapui-project.local.xml (gitignored): a copy of the tracked SoapUI project with the
      properties TenantId, ClientId, ApiAppId, ApiAppIdUri, Scope and ApimGatewayUrl filled in.
  -Remove takes back steps 2 and 3 only; the client app and its existing permissions are left as they were.
  Nothing on the Learn MCP API app or in API Management is changed.

.PARAMETER ClientAppId
  Client ID of the public client app. Default: $SoapUiClientAppId from ../config.local.ps1.

.EXAMPLE
  ./setup-obo-client.ps1
.EXAMPLE
  ./setup-obo-client.ps1 -Remove
#>
[CmdletBinding()]
param(
    [string]$ClientAppId,
    [switch]$Remove
)
. "$PSScriptRoot/../config.ps1"
if (-not $ClientAppId) { $ClientAppId = $SoapUiClientAppId }

$ScopeValue  = 'tools.read'
$Template    = Join-Path $PSScriptRoot 'Learn-MCP-JWT-soapui-project.xml'
$ProjectFile = Join-Path $PSScriptRoot 'Learn-MCP-JWT-soapui-project.local.xml'
$Graph       = 'https://graph.microsoft.com/v1.0'

function Set-ProjectProperties([hashtable]$Values) {
    # Fills the project properties in the gitignored local copy; the tracked template keeps empty values.
    $xml = [xml]::new(); $xml.PreserveWhitespace = $true
    $xml.Load($Template)
    $ns = [Xml.XmlNamespaceManager]::new($xml.NameTable); $ns.AddNamespace('con', 'http://eviware.com/soapui/config')
    foreach ($name in $Values.Keys) {
        $node = $xml.SelectSingleNode("/con:soapui-project/con:properties/con:property[con:name='$name']/con:value", $ns)
        if (-not $node) { throw "Property $name not found in $Template" }
        $node.InnerText = $Values[$name]
    }
    $writer = [Xml.XmlWriter]::Create($ProjectFile, [Xml.XmlWriterSettings]@{ Encoding = [Text.UTF8Encoding]::new($false) })
    try { $xml.Save($writer) } finally { $writer.Dispose() }
}

$client = Invoke-AzJson ad app show --id $ClientAppId --query '{id:id, name:displayName, redirects:publicClient.redirectUris, rra:requiredResourceAccess}'
$clientSpId = Invoke-AzJson ad sp list --filter "appId eq '$ClientAppId'" --query '[0].id'
if (-not $clientSpId) { throw "No service principal for $($client.name) ($ClientAppId)" }
$apiSp = Invoke-AzJson ad sp show --id $McpApiAppId --query "{id:id, scopeId:oauth2PermissionScopes[?value=='$ScopeValue'].id | [0]}"
if (-not $apiSp.scopeId) { throw "Scope $ScopeValue not found on the Learn MCP API ($McpApiAppId)" }

$others = @($client.rra | Where-Object resourceAppId -ne $McpApiAppId)
$learn = $client.rra | Where-Object resourceAppId -eq $McpApiAppId
$learnAccess = @(if ($learn) { $learn.resourceAccess | Where-Object id -ne $apiSp.scopeId })
$grant = (Invoke-AzJson rest --method get --url "$Graph/oauth2PermissionGrants?`$filter=clientId eq '$clientSpId' and resourceId eq '$($apiSp.id)'").value |
    Where-Object consentType -eq 'AllPrincipals' | Select-Object -First 1

if ($Remove) {
    Write-Step "Remove $ScopeValue (Learn MCP API) from '$($client.name)'"
    if ($grant) {
        $rest = @($grant.scope -split ' ' | Where-Object { $_ -and $_ -ne $ScopeValue })
        if ($rest.Count) { Invoke-AzRest -Method patch -Url "$Graph/oauth2PermissionGrants/$($grant.id)" -Body @{ scope = $rest -join ' ' } | Out-Null }
        else { Invoke-Native az rest --method delete --url "$Graph/oauth2PermissionGrants/$($grant.id)" | Out-Null }
        Write-Host 'Consent revoked'
    }
    if ($learn) {
        $rra = $others + @(if ($learnAccess.Count) { @{ resourceAppId = $McpApiAppId; resourceAccess = $learnAccess } })
        Invoke-AzRest -Method patch -Url "$Graph/applications/$($client.id)" -Body @{ requiredResourceAccess = @($rra) } | Out-Null
        Write-Host 'Permission removed from the app'
    }
    Write-Host 'Done (the client app itself is kept).'
    return
}

Write-Step "1/4 Check '$($client.name)' ($ClientAppId)"
if (@($client.redirects) -notcontains 'http://localhost') {
    throw "$($client.name) has no public-client redirect URI http://localhost; SoapUI's loopback sign-in needs it."
}
Write-Host 'Public client, redirect http://localhost, no secret needed'

Write-Step "2/4 Permission $ScopeValue on the Learn MCP API"
if ($learn -and ($learn.resourceAccess.id -contains $apiSp.scopeId)) { Write-Host 'Already declared' }
else {
    $rra = $others + @(@{ resourceAppId = $McpApiAppId; resourceAccess = @($learnAccess) + @(@{ id = $apiSp.scopeId; type = 'Scope' }) })
    Invoke-AzRest -Method patch -Url "$Graph/applications/$($client.id)" -Body @{ requiredResourceAccess = @($rra) } | Out-Null
    Write-Host 'Declared'
}

Write-Step "3/4 Admin consent: $ScopeValue for all users"
if (-not $grant) {
    Invoke-AzRest -Method post -Url "$Graph/oauth2PermissionGrants" -Body @{
        clientId = $clientSpId; consentType = 'AllPrincipals'; resourceId = $apiSp.id; scope = $ScopeValue
    } | Out-Null
    Write-Host 'Granted'
}
elseif (($grant.scope -split ' ') -notcontains $ScopeValue) {
    Invoke-AzRest -Method patch -Url "$Graph/oauth2PermissionGrants/$($grant.id)" -Body @{ scope = "$($grant.scope.Trim()) $ScopeValue".Trim() } | Out-Null
    Write-Host "Added $ScopeValue to the existing grant"
}
else { Write-Host 'Already granted' }

Write-Step '4/4 SoapUI project properties (local copy)'
$apiUri = Invoke-Native az ad app show --id $McpApiAppId --query 'identifierUris[0]' -o tsv
Set-ProjectProperties @{
    TenantId = $TenantId; ClientId = $ClientAppId; ApiAppId = $McpApiAppId; ApiAppIdUri = $apiUri
    Scope = "$apiUri/$ScopeValue"; ApimGatewayUrl = ([uri]$McpServerUrl).GetLeftPart([UriPartial]::Authority)
}
Write-Host "ClientId = $ClientAppId in $(Split-Path $ProjectFile -Leaf) (gitignored)"
Write-Host "`nDone. Import $(Split-Path $ProjectFile -Leaf) into SoapUI and run the test case 'Get JWT (browser sign-in)'."
