#Requires -Version 7
<#
  Security checks that need no user sign-in (each must be rejected), plus optional positive check.
    ./verify.ps1                # negative checks
    ./verify.ps1 -Interactive   # also get the client's app-only token and call the MCP tools (no browser)
#>
param([switch]$Interactive)
. "$PSScriptRoot/config.ps1"
$state = Get-State
if (-not $state.mcpServerUrl) { throw 'Run ./setup.ps1 first.' }
$gateway = $state.mcpServerUrl -replace "/$ApimMcpName/mcp$", ''
$failures = 0

function Test-Call([string]$Name, [string]$Method, [string]$Url, [hashtable]$Headers, [int[]]$Expected, [string]$Body) {
    $params = @{ Method = $Method; Uri = $Url; Headers = $Headers; SkipHttpErrorCheck = $true; TimeoutSec = 30 }
    if ($Body) { $params.Body = $Body; $params.ContentType = 'application/json' }
    try { $status = [int](Invoke-WebRequest @params).StatusCode } catch { $status = -1 }
    $ok = $Expected -contains $status
    if (-not $ok) { $script:failures++ }
    Write-Host ("  [{0}] {1} -> HTTP {2} (expected {3})" -f ($(if ($ok) { 'PASS' } else { 'FAIL' })), $Name, $status, ($Expected -join '/')) `
        -ForegroundColor $(if ($ok) { 'Green' } else { 'Red' })
}

$init = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"verify","version":"1"}}}'
$mcpHeaders = @{ Accept = 'application/json, text/event-stream' }
$armToken = Invoke-Native az account get-access-token --resource https://management.azure.com/ --query accessToken -o tsv

Write-Step 'Network: the Container App only accepts API Management'
Test-Call 'Direct call to Container App from this machine' GET "$($state.containerAppUrl)/customers/C1001" @{} 403

Write-Step 'APIM MCP server rejects missing or wrong tokens'
Test-Call 'MCP initialize without a token' POST $state.mcpServerUrl $mcpHeaders 401 $init
Test-Call 'MCP initialize with an ARM token (wrong audience)' POST $state.mcpServerUrl ($mcpHeaders + @{ Authorization = "Bearer $armToken" }) 401 $init

Write-Step 'APIM REST API is not an open side door'
Test-Call 'REST API without a token' GET "$gateway/$ApimRestApiName/customers/C1001" @{} 401
Test-Call 'REST API with an ARM token (wrong audience)' GET "$gateway/$ApimRestApiName/customers/C1001" @{ Authorization = "Bearer $armToken" } 401
Remove-Variable armToken

if ($Interactive) {
    Write-Step 'Positive path: app-only token (client credentials + certificate) and MCP tools through APIM'
    $python = @((Join-Path $Root '.venv/Scripts/python.exe'), (Join-Path $Root '.venv/bin/python')) | Where-Object { Test-Path $_ } | Select-Object -First 1
    Push-Location (Join-Path $Root 'agent')
    try { & $python mcp_check.py; if ($LASTEXITCODE -ne 0) { $failures++ } } finally { Pop-Location }
}

if ($failures) { throw "$failures check(s) failed." }
Write-Host "`nAll checks passed." -ForegroundColor Green
