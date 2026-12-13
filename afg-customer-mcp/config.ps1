# Shared settings and helpers for afg-customer-mcp. Dot-source it:  . ./config.ps1
# Nothing in this file is secret. Your environment values (tenant, existing resources, names of the objects the
# scripts create) live in config.local.ps1 (gitignored): copy config.local.example.ps1 to config.local.ps1 and fill it in.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# --- Defaults (generic, may be overridden in config.local.ps1) --------------------------------------
$Location          = 'swedencentral'
# Container Apps regions tried in order when creating the environment (Sweden Central sometimes refuses new
# managed environments under high demand). An existing environment is always reused, whatever its region.
$ContainerLocations = @('swedencentral', 'norwayeast', 'westeurope', 'northeurope', 'germanywestcentral')
$ModelDeployment   = 'gpt-5.4'
$ModelName         = 'gpt-5.4'
$ModelVersion      = '2026-03-05'
$ModelCapacityK    = 50                            # thousand tokens per minute (GlobalStandard)
$ApiRoleValue      = 'Customers.Read.All'          # app role APIM's managed identity holds on the Customer API
$McpRoleValue      = 'Mcp.Customers.Read'          # app role the client app holds on the MCP server
$ApimCallsPerMinutePerClient = 60
$ApimApiVersion    = '2025-03-01-preview'          # ARM version with the 'mcp' API type and mcpTools
# Key Vault only: the tenant's governance policy disables public network access unless this tag is present.
# The vault stays protected by Entra ID + Azure RBAC (no access policies, no shared keys).
$KeyVaultExemptTag = 'SecurityControl=Ignore'

# --- Your environment (config.local.ps1) -------------------------------------------------------------
# Tenant, existing Foundry account and API Management instance, and the names of the resource group, Container Apps,
# Entra app registrations, Key Vault certificate and APIM backend/APIs that this project creates.
$local = Join-Path $PSScriptRoot 'config.local.ps1'
if (-not (Test-Path $local)) { throw "Missing $local. Copy config.local.example.ps1 to config.local.ps1 and fill in your values." }
. $local
$SubscriptionId    = if ($env:AZURE_SUBSCRIPTION_ID) { $env:AZURE_SUBSCRIPTION_ID } else { az account show --query id -o tsv }  # current az login unless set

$Root      = $PSScriptRoot
$StateFile = Join-Path $Root '.afg-state.json'     # IDs and URLs only (no secrets); read by the agent
# Tracked SoapUI template (empty property values) and the gitignored copy that setup.ps1 fills in.
$SoapUiProject      = Join-Path $Root 'soapui/AFG-Customer-MCP-JWT-soapui-project.xml'
$SoapUiLocalProject = Join-Path $Root 'soapui/AFG-Customer-MCP-JWT-soapui-project.local.xml'

function Set-SoapUiProperties([hashtable]$Values) {
    <#
      Copies the tracked SoapUI template to the gitignored .local.xml copy and writes the project-level properties
      (IDs/URLs only, never a token or key) into that copy. The tracked template is never modified.
    #>
    $xml = [xml]::new(); $xml.PreserveWhitespace = $true
    $xml.Load($SoapUiProject)
    $ns = [Xml.XmlNamespaceManager]::new($xml.NameTable); $ns.AddNamespace('con', 'http://eviware.com/soapui/config')
    foreach ($key in $Values.Keys) {
        $node = $xml.SelectSingleNode("/con:soapui-project/con:properties/con:property[con:name='$key']/con:value", $ns)
        if (-not $node) { throw "Property $key not found in $SoapUiProject" }
        $node.InnerText = [string]$Values[$key]
    }
    $writer = [Xml.XmlWriter]::Create($SoapUiLocalProject, [Xml.XmlWriterSettings]@{ Encoding = [Text.UTF8Encoding]::new($false) })
    try { $xml.Save($writer) } finally { $writer.Dispose() }
}

function Invoke-Native {
    # Simple function on purpose: every argument (including -o / -n) is passed to the native command.
    $exe, $arguments = $args
    $stderr = [System.Collections.Generic.List[string]]::new()
    $output = & $exe @arguments 2>&1 | ForEach-Object {
        if ($_ -is [System.Management.Automation.ErrorRecord]) { $stderr.Add($_.ToString()) } else { $_ }
    }
    if ($LASTEXITCODE -ne 0) {
        throw "$exe $($arguments -join ' ') failed with exit code $LASTEXITCODE`n$(($stderr | Select-Object -Last 5) -join "`n")"
    }
    return $output
}

function Invoke-AzJson {
    $text = (Invoke-Native az @args '-o' 'json' | Out-String).Trim()
    if (-not $text) { return $null }
    return $text | ConvertFrom-Json
}

function Invoke-AzRest {
    <# az rest with the JSON body in a temp file (avoids shell quoting issues). #>
    param(
        [Parameter(Mandatory)][string]$Method,
        [Parameter(Mandatory)][string]$Url,
        [object]$Body
    )
    $arguments = @('rest', '--method', $Method, '--url', $Url, '--headers', 'Content-Type=application/json')
    $bodyFile = $null
    try {
        if ($null -ne $Body) {
            $bodyFile = [IO.Path]::GetTempFileName()
            $Body | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath $bodyFile -Encoding utf8NoBOM
            $arguments += @('--body', "@$bodyFile")
        }
        return Invoke-AzJson @arguments
    }
    finally { if ($bodyFile) { Remove-Item -LiteralPath $bodyFile -ErrorAction SilentlyContinue } }
}

function Get-State {
    if (Test-Path $StateFile) { return Get-Content $StateFile -Raw | ConvertFrom-Json -AsHashtable }
    return @{}
}

function Save-State([hashtable]$Values) {
    $state = Get-State
    foreach ($key in $Values.Keys) { $state[$key] = $Values[$key] }
    $state | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $StateFile -Encoding utf8NoBOM
}

function Get-GraphApp([string]$DisplayName) {
    $apps = @(Invoke-AzJson ad app list --display-name $DisplayName --query '[].{id:id, appId:appId, displayName:displayName}' |
        Where-Object displayName -eq $DisplayName)
    if ($apps.Count -gt 1) { throw "More than one app registration is named '$DisplayName'; delete the duplicates first." }
    return $apps | Select-Object -First 1
}

function Confirm-App([string]$DisplayName, [string[]]$ExtraArgs = @()) {
    <# Idempotent: returns the app registration, creating it (single tenant) if missing, plus its service principal. #>
    $app = Get-GraphApp $DisplayName
    if (-not $app) {
        Invoke-Native az ad app create --display-name $DisplayName --sign-in-audience AzureADMyOrg @ExtraArgs -o none | Out-Null
        $app = Get-GraphApp $DisplayName
        Write-Host "  created app registration $DisplayName ($($app.appId))"
    }
    else { Write-Host "  app registration $DisplayName ($($app.appId)) exists" }
    $sp = Invoke-AzJson ad sp list --filter "appId eq '$($app.appId)'" --query '[0].{id:id}'
    if (-not $sp) {
        Invoke-Native az ad sp create --id $app.appId -o none | Out-Null
        $sp = Invoke-AzJson ad sp list --filter "appId eq '$($app.appId)'" --query '[0].{id:id}'
    }
    [pscustomobject]@{ ObjectId = $app.id; AppId = $app.appId; SpId = $sp.id }
}

function Get-StableId($Existing, [string]$Value) {
    <# Keep the GUID of an existing app role / scope so re-runs never rotate identifiers. #>
    $match = @($Existing) | Where-Object { $_ -and $_.value -eq $Value } | Select-Object -First 1
    if ($match) { return $match.id }
    return [guid]::NewGuid().ToString()
}

function Set-SpAssignmentRequired([string]$SpId) {
    Invoke-AzRest -Method patch -Url "https://graph.microsoft.com/v1.0/servicePrincipals/$SpId" -Body @{ appRoleAssignmentRequired = $true } | Out-Null
}

function Grant-AppRole {
    <# Idempotent app role assignment (principal -> resource service principal's app role). #>
    param([Parameter(Mandatory)][string]$PrincipalId, [Parameter(Mandatory)][string]$ResourceSpId, [Parameter(Mandatory)][string]$AppRoleId)
    $existing = (Invoke-AzJson rest --method get --url "https://graph.microsoft.com/v1.0/servicePrincipals/$ResourceSpId/appRoleAssignedTo").value |
        Where-Object { $_.principalId -eq $PrincipalId -and $_.appRoleId -eq $AppRoleId }
    if (-not $existing) {
        Invoke-AzRest -Method post -Url "https://graph.microsoft.com/v1.0/servicePrincipals/$ResourceSpId/appRoleAssignedTo" -Body @{
            principalId = $PrincipalId; resourceId = $ResourceSpId; appRoleId = $AppRoleId
        } | Out-Null
        return 'assigned'
    }
    return 'already assigned'
}

function Grant-AdminConsent {
    <#
      Same effect as "Grant admin consent" in the portal: a tenant-wide oauth2PermissionGrant for every delegated
      permission the app lists in requiredResourceAccess (created or extended, never narrowed).
    #>
    param([Parameter(Mandatory)][string]$AppId)
    $clientSpId = Invoke-Native az ad sp show --id $AppId --query id -o tsv
    $required = Invoke-AzJson ad app show --id $AppId --query 'requiredResourceAccess'
    foreach ($resource in @($required)) {
        $resourceSp = Invoke-AzJson ad sp show --id $resource.resourceAppId --query '{id:id, name:displayName, scopes:oauth2PermissionScopes}'
        $ids = @($resource.resourceAccess | Where-Object type -eq 'Scope' | ForEach-Object id)
        $values = @($resourceSp.scopes | Where-Object { $ids -contains $_.id } | ForEach-Object value)
        if (-not $values) { continue }
        $filter = "clientId eq '$clientSpId' and resourceId eq '$($resourceSp.id)' and consentType eq 'AllPrincipals'"
        $grant = (Invoke-AzJson rest --method get --url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants?`$filter=$filter").value | Select-Object -First 1
        if (-not $grant) {
            Invoke-AzRest -Method post -Url 'https://graph.microsoft.com/v1.0/oauth2PermissionGrants' -Body @{
                clientId = $clientSpId; consentType = 'AllPrincipals'; resourceId = $resourceSp.id; scope = ($values -join ' ')
            } | Out-Null
        }
        else {
            $merged = @(($grant.scope -split ' ') + $values | Where-Object { $_ } | Select-Object -Unique)
            if ($merged.Count -ne @($grant.scope -split ' ' | Where-Object { $_ }).Count) {
                Invoke-AzRest -Method patch -Url "https://graph.microsoft.com/v1.0/oauth2PermissionGrants/$($grant.id)" -Body @{ scope = ($merged -join ' ') } | Out-Null
            }
        }
        Write-Host "  admin consent: $($resourceSp.name) -> $($values -join ' ')"
    }
}

function Get-ApimArmUrl([string]$Path = '') {
    "https://management.azure.com/subscriptions/$SubscriptionId/resourceGroups/$ApimResourceGroup/providers/Microsoft.ApiManagement/service/$ApimName$Path"
}

function Set-ApimPolicy {
    <# PUT an API policy. Not `az rest`: APIM returns policy JSON with a UTF-8 BOM that the Azure CLI can't parse. #>
    param([Parameter(Mandatory)][string]$ApiName, [Parameter(Mandatory)][string]$TemplateFile, [Parameter(Mandatory)][hashtable]$Values)
    $xml = Get-Content -Raw -LiteralPath (Join-Path $Root $TemplateFile)
    foreach ($key in $Values.Keys) { $xml = $xml.Replace("{{$key}}", [string]$Values[$key]) }
    if ($xml -match '\{\{[A-Z_]+\}\}') { throw "Unfilled placeholder $($Matches[0]) in $TemplateFile" }
    $armToken = Invoke-Native az account get-access-token --resource https://management.azure.com/ --query accessToken -o tsv
    try {
        Invoke-RestMethod -Method Put -Uri "$(Get-ApimArmUrl "/apis/$ApiName/policies/policy")?api-version=$ApimApiVersion" `
            -ContentType 'application/json' -Authentication Bearer -Token (ConvertTo-SecureString $armToken -AsPlainText -Force) `
            -Body (@{ properties = @{ format = 'rawxml'; value = $xml } } | ConvertTo-Json -Depth 5) | Out-Null
    }
    finally { Remove-Variable armToken }
}

function Write-Step([string]$Message) { Write-Host "`n=== $Message" -ForegroundColor Cyan }
