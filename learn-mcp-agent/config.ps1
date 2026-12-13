# Shared settings and helpers for learn-mcp-agent. Dot-source it:  . ./config.ps1
# Your environment values live in config.local.ps1 (gitignored). Copy config.local.example.ps1 to start.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# --- Your environment (from config.local.ps1) ---------------------------------------------------
# Sets $TenantId, $FoundryAccount, $FoundryProjectName, $ResourceGroup, $McpServerUrl, $McpApiAppId,
# $AgentName, $ConnectionName and $SoapUiClientAppId.
$local = Join-Path $PSScriptRoot 'config.local.ps1'
if (-not (Test-Path $local)) { throw "Missing $local. Copy config.local.example.ps1 to config.local.ps1 and fill in your values." }
. $local

$SubscriptionId  = if ($env:AZURE_SUBSCRIPTION_ID) { $env:AZURE_SUBSCRIPTION_ID } else { az account show --query id -o tsv }  # current az login unless set
$FoundryProject  = "https://$FoundryAccount.services.ai.azure.com/api/projects/$FoundryProjectName"
$FoundryArmId    = "/subscriptions/$SubscriptionId/resourceGroups/$ResourceGroup/providers/Microsoft.CognitiveServices/accounts/$FoundryAccount/projects/$FoundryProjectName"
$ModelDeployment = 'gpt-5.2'

# Existing MCP server published in API Management (JWT-protected; see ../obo-poc/policies/secured-mcp.policy.xml).
$McpAppRole      = 'Tools.Read.All'                        # app role the APIM policy requires for app-only callers

# --- Settings used by this project -------------------------------------------------------------
$AllowedTools    = @('microsoft_docs_search', 'microsoft_docs_fetch', 'microsoft_code_sample_search')

$Root            = $PSScriptRoot
$StateFile       = Join-Path $Root '.learn-agent-state.json'   # IDs only (no secrets); read by app.py
$FoundryResource = 'https://ai.azure.com'

function Invoke-Native {
    # Non-advanced on purpose: every argument (including '-o') goes to the native command.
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

function Write-Step([string]$Message) { Write-Host "`n=== $Message" -ForegroundColor Cyan }
