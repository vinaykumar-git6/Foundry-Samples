# Shared settings and helpers for obo-poc-sa. Dot-source it:  . ./config.ps1
# Environment values (tenant, existing resources, names of the objects the scripts create) live in the
# gitignored config.local.ps1 next to this file; copy config.local.example.ps1 to create it. Nothing here is secret.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# --- Your environment (config.local.ps1) ------------------------------------------------------
$SubscriptionId  = if ($env:AZURE_SUBSCRIPTION_ID) { $env:AZURE_SUBSCRIPTION_ID } else { az account show --query id -o tsv }  # current az login unless set
$local = Join-Path $PSScriptRoot 'config.local.ps1'
if (-not (Test-Path $local)) { throw "Missing $local. Copy config.local.example.ps1 to config.local.ps1 and fill in your values." }
. $local
# ARM ID of the Foundry project, derived from its endpoint https://<account>.<domain>/api/projects/<project>.
$FoundryAccount  = ([uri]$FoundryProject).Host.Split('.')[0]
$FoundryProjectName = ([uri]$FoundryProject).Segments[-1].TrimEnd('/')
$FoundryArmId    = "/subscriptions/$SubscriptionId/resourceGroups/$FoundryResourceGroup/providers/Microsoft.CognitiveServices/accounts/$FoundryAccount/projects/$FoundryProjectName"

# --- Settings used by this POC -----------------------------------------------------------------
$McpScopeValue   = 'Mcp.Tools.ReadWrite'
$DemoContainers  = @('invoices', 'contracts')
$ApimCallsPerMinutePerUser = 60
$ApimApiVersion  = '2025-03-01-preview'        # first ARM version with the 'mcp' API type

$Root      = $PSScriptRoot
$StateFile = Join-Path $Root '.obo-sa-state.json'   # IDs created by the scripts (no secrets); read by client.py
$FoundryResource = 'https://ai.azure.com'

function Invoke-Native {
    # Simple (non-advanced) function on purpose: every argument, including '-o' / '-n', goes to the native command.
    # stdout is returned; stderr is kept out of the output and added to the exception message on failure.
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
    <# az rest with a JSON body written to a temp file (avoids shell quoting issues). #>
    param(
        [Parameter(Mandatory)][string]$Method,
        [Parameter(Mandatory)][string]$Url,
        [object]$Body,
        [string]$Resource,
        [string]$ContentType = 'application/json'
    )
    $arguments = @('rest', '--method', $Method, '--url', $Url, '--headers', "Content-Type=$ContentType")
    if ($Resource) { $arguments += @('--resource', $Resource) }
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

function Grant-AdminConsent {
    <#
      Same effect as "Grant admin consent" in the portal, done through Microsoft Graph:
      for every delegated permission (Scope) the app lists in requiredResourceAccess, create or extend a
      tenant-wide oauth2PermissionGrant. (`az ad app permission admin-consent` uses a legacy API that some
      tenants reject even for administrators.)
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
        Write-Host "  consented: $($resourceSp.name) -> $($values -join ' ')"
    }
}

function Connect-StoragePrivateEndpoint {
    <#
      Idempotent: Blob private endpoint for a storage account in the MCP server's VNet, registered in the
      privatelink.blob DNS zone. Needed because public network access on storage is disabled by tenant policy
      (MCAPSGov StorageAccount_PublicNetwork_Modify), so the MCP server can only reach blob data privately.
    #>
    param(
        [Parameter(Mandatory)][string]$StorageAccountId,
        [Parameter(Mandatory)][string]$SubnetId,
        [Parameter(Mandatory)][string]$DnsZoneId
    )
    $accountName = ($StorageAccountId -split '/')[-1]
    $peName = "pe-$accountName-blob"
    $existing = Invoke-AzJson network private-endpoint list -g $ResourceGroup --query "[?name=='$peName'].id"
    if (-not @($existing).Count) {
        Invoke-Native az network private-endpoint create -g $ResourceGroup -n $peName -l $Location `
            --subnet $SubnetId --private-connection-resource-id $StorageAccountId --group-id blob `
            --connection-name "$peName-conn" --tags project=obo-poc-sa -o none | Out-Null
    }
    $zoneGroups = Invoke-AzJson network private-endpoint dns-zone-group list -g $ResourceGroup --endpoint-name $peName --query '[].name'
    if (@($zoneGroups) -notcontains 'default') {
        Invoke-Native az network private-endpoint dns-zone-group create -g $ResourceGroup --endpoint-name $peName `
            -n default --private-dns-zone $DnsZoneId --zone-name blob -o none | Out-Null
    }
    $status = Invoke-Native az network private-endpoint show -g $ResourceGroup -n $peName `
        --query 'privateLinkServiceConnections[0].privateLinkServiceConnectionState.status' -o tsv
    if ($status -ne 'Approved') {
        throw "Private endpoint $peName is '$status'. The storage account owner must approve it (Networking > Private endpoint connections)."
    }
    Write-Host "  private endpoint $peName -> $accountName (blob): $status"
}

function Get-ApimArmUrl([string]$Path = '') {
    "https://management.azure.com/subscriptions/$SubscriptionId/resourceGroups/$ApimResourceGroup/providers/Microsoft.ApiManagement/service/$ApimName$Path"
}

function Get-ApimGateway {
    <# Gateway URL and the CIDR ranges the gateway calls backends from (classic tiers: its public IPs). #>
    $apim = Invoke-AzRest -Method get -Url "$(Get-ApimArmUrl)?api-version=$ApimApiVersion"
    $props = $apim.properties
    $ips = @('publicIPAddresses', 'outboundPublicIPAddresses' | ForEach-Object { if ($props.PSObject.Properties[$_]) { $props.$_ } }) |
        Where-Object { $_ } | Select-Object -Unique
    if (-not $ips) { throw "API Management $ApimName reports no outbound public IP; set MCP_INGRESS_ALLOWED_IPS manually." }
    [pscustomobject]@{ GatewayUrl = $apim.properties.gatewayUrl; IpRanges = @($ips | ForEach-Object { "$_/32" }) }
}

function Publish-ApimMcpServer {
    <#
      Idempotent: publishes the Azure MCP Server (Container App) in API Management as an MCP server
      ("Expose an existing MCP server"): a backend, an API of type 'mcp' at /$ApimApiName, and the policy in
      apim/mcp-policy.xml. Authorization headers pass through, so the on-behalf-of chain is unchanged.
      When -AgentIdentityAppId is given, only tokens requested by that agent identity are accepted.
      Returns the MCP URL clients use.
    #>
    param(
        [Parameter(Mandatory)][string]$BackendUrl,
        [Parameter(Mandatory)][string]$ServerAppId,
        [string]$AgentIdentityAppId
    )
    $v = "api-version=$ApimApiVersion"
    Invoke-AzRest -Method put -Url "$(Get-ApimArmUrl "/backends/$ApimBackendName")?$v" -Body @{
        properties = @{ url = $BackendUrl.TrimEnd('/'); protocol = 'http'; description = 'Azure MCP Server (Container App) of the obo-poc-sa sample' }
    } | Out-Null
    Invoke-AzRest -Method put -Url "$(Get-ApimArmUrl "/apis/$ApimApiName")?$v" -Body @{
        properties = @{
            displayName = $ApimApiDisplayName
            description = 'Read-only Azure Storage tools; every call runs as the signed-in user (OBO).'
            path = $ApimApiName; protocols = @('https'); type = 'mcp'; subscriptionRequired = $false
            backendId = $ApimBackendName
            # Azure MCP Server serves Streamable HTTP at the root of its URL.
            mcpProperties = @{ endpoints = @{ mcp = @{ uriTemplate = '/' } } }
        }
    } | Out-Null
    $clientIds = if ($AgentIdentityAppId) { "<client-application-ids><application-id>$AgentIdentityAppId</application-id></client-application-ids>" } else { '' }
    $policy = (Get-Content -Raw -LiteralPath (Join-Path $Root 'apim/mcp-policy.xml')).
        Replace('{{TENANT_ID}}', $TenantId).Replace('{{SERVER_APP_ID}}', $ServerAppId).Replace('{{SCOPE}}', $McpScopeValue).
        Replace('{{CLIENT_APPLICATION_IDS}}', $clientIds).Replace('{{CALLS_PER_MINUTE}}', "$ApimCallsPerMinutePerUser").Replace('{{API_PATH}}', $ApimApiName)
    # Not `az rest`: APIM returns policy JSON with a UTF-8 BOM, which the Azure CLI can't parse or print.
    $armToken = Invoke-Native az account get-access-token --resource https://management.azure.com/ --query accessToken -o tsv
    Invoke-RestMethod -Method Put -Uri "$(Get-ApimArmUrl "/apis/$ApimApiName/policies/policy")?$v" -ContentType 'application/json' `
        -Authentication Bearer -Token (ConvertTo-SecureString $armToken -AsPlainText -Force) `
        -Body (@{ properties = @{ format = 'rawxml'; value = $policy } } | ConvertTo-Json -Depth 5) | Out-Null
    Remove-Variable armToken
    $gateway = (Invoke-AzRest -Method get -Url "$(Get-ApimArmUrl)?$v").properties.gatewayUrl
    $caller = if ($AgentIdentityAppId) { "agent identity $AgentIdentityAppId only" } else { 'any client (pinned to the agent identity by step 2)' }
    Write-Host "  APIM $ApimName -> MCP server '$ApimApiName' -> backend $BackendUrl; callers: $caller"
    return "$gateway/$ApimApiName"
}

function Write-Step([string]$Message) { Write-Host "`n=== $Message" -ForegroundColor Cyan }
