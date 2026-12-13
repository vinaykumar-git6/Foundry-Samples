<#
.SYNOPSIS
  Deploy idea-to-delivery (API + durable worker) to Azure Container Apps (idempotent; safe to re-run).

.DESCRIPTION
  1. Registers the Microsoft.DurableTask provider if needed, then deploys infra/main.bicep at subscription scope
     without the apps (RG, ACR, Durable Task Scheduler + task hub, storage, identities, environment).
  2. Builds one image in ACR (or locally with -LocalDockerBuild). The tag is a hash of the source, so an
     unchanged app is not rebuilt.
  3. Deploys the API and worker apps with that image, waits for /healthz, then starts a smoke run and waits for
     the workflow's first human request (proves API -> Durable Task Scheduler -> worker -> Blob, no model call).
  Foundry settings come from .env (FOUNDRY_PROJECT_ENDPOINT, FOUNDRY_MODEL_DEPLOYMENT_NAME, AUTO_APPROVE_GATES).

.EXAMPLE
  ./deploy.ps1 -WhatIfOnly                      # preview changes, deploys nothing
  ./deploy.ps1                                  # deploy; API reachable only from your current public IP
  ./deploy.ps1 -AllowedIpRanges 203.0.113.0/24  # allow a different range
#>
[CmdletBinding()]
param(
    [ValidatePattern('^[a-z0-9]{3,12}$')]
    [string]$Name = 'idea2dlv',
    [string]$Location,
    [string[]]$AllowedIpRanges,
    [switch]$WhatIfOnly,
    [switch]$LocalDockerBuild,
    [string]$PipIndexUrl = 'https://packagefeedproxy.microsoft.io/pypi/simple/'
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot

function Invoke-Native {
    param([string]$Exe, [string[]]$Arguments)
    $output = & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe $($Arguments -join ' ') failed with exit code $LASTEXITCODE" }
    return $output
}

function Read-DotEnv([string]$Path) {
    $values = @{}
    if (-not (Test-Path $Path)) { throw "Missing $Path - copy .env.example to .env and fill it in." }
    foreach ($line in Get-Content $Path) {
        if ($line -match '^\s*([A-Z_][A-Z0-9_]*)\s*=\s*(.*?)\s*(#.*)?$') { $values[$Matches[1]] = $Matches[2] }
    }
    return $values
}

function Get-SourceHash {
    $files = @('Dockerfile', 'requirements.lock', 'app.py', 'worker.py') +
        (Get-ChildItem "$root/idea2delivery" -Filter *.py -File | ForEach-Object { "idea2delivery/$($_.Name)" }) +
        (Get-ChildItem "$root/data" -Recurse -File | ForEach-Object { $_.FullName.Substring($root.Length + 1).Replace('\', '/') })
    $text = ($files | Sort-Object | ForEach-Object { "$_ $((Get-FileHash (Join-Path $root $_) -Algorithm SHA256).Hash)" }) -join "`n"
    $sha = [Security.Cryptography.SHA256]::Create()
    return ([BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($text))) -replace '-', '').Substring(0, 16).ToLower()
}

function Invoke-Deployment([string]$Image, [switch]$WhatIf) {
    $parameters = @{
        '$schema'      = 'https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#'
        contentVersion = '1.0.0.0'
        parameters     = @{
            name                   = @{ value = $Name }
            foundryAccountName     = @{ value = $foundryAccount }
            foundryResourceGroup   = @{ value = $foundryRg }
            foundryProjectEndpoint = @{ value = $envVars['FOUNDRY_PROJECT_ENDPOINT'] }
            modelDeploymentName    = @{ value = $envVars['FOUNDRY_MODEL_DEPLOYMENT_NAME'] }
            allowedIpRanges        = @{ value = @($AllowedIpRanges) }
            containerImage         = @{ value = $Image }
            autoApproveGates       = @{ value = [string]$envVars['AUTO_APPROVE_GATES'] }
        }
    }
    $paramFile = Join-Path ([IO.Path]::GetTempPath()) "idea2delivery-params-$([guid]::NewGuid()).json"
    try {
        $parameters | ConvertTo-Json -Depth 5 | Set-Content $paramFile -Encoding utf8
        $common = @('--name', "idea2delivery-$Name", '--location', $Location,
                    '--template-file', "$root/infra/main.bicep", '--parameters', "@$paramFile")
        if ($WhatIf) {
            Invoke-Native az (@('deployment', 'sub', 'what-if') + $common + @('--result-format', 'ResourceIdOnly'))
            return $null
        }
        $json = Invoke-Native az (@('deployment', 'sub', 'create') + $common + @('--query', 'properties.outputs', '-o', 'json'))
        return ($json | Out-String | ConvertFrom-Json)
    }
    finally { Remove-Item $paramFile -ErrorAction SilentlyContinue }
}

# --- Inputs -------------------------------------------------------------------------------------
$envVars = Read-DotEnv "$root/.env"
foreach ($key in 'FOUNDRY_PROJECT_ENDPOINT', 'FOUNDRY_MODEL_DEPLOYMENT_NAME') {
    if (-not $envVars[$key]) { throw "$key is not set in .env" }
}
$foundryAccount = ([uri]$envVars['FOUNDRY_PROJECT_ENDPOINT']).Host.Split('.')[0]
$foundry = Invoke-Native az @('resource', 'list', '--name', $foundryAccount, '--resource-type',
    'Microsoft.CognitiveServices/accounts', '--query', '[0].{rg:resourceGroup, location:location}', '-o', 'json') |
    Out-String | ConvertFrom-Json
if (-not $foundry) { throw "Foundry account '$foundryAccount' not found in the current subscription (az account show)." }
$foundryRg = $foundry.rg
if (-not $Location) { $Location = $foundry.location }
if (-not $AllowedIpRanges) {
    $myIp = (Invoke-RestMethod -Uri 'https://api.ipify.org' -TimeoutSec 15).Trim()
    $AllowedIpRanges = @("$myIp/32")
}
$subscription = Invoke-Native az @('account', 'show', '--query', 'name', '-o', 'tsv')
Write-Host "Subscription: $subscription | Region: $Location | Foundry: $foundryRg/$foundryAccount | Allowed: $($AllowedIpRanges -join ', ')"
$providerState = Invoke-Native az @('provider', 'show', '-n', 'Microsoft.DurableTask', '--query', 'registrationState', '-o', 'tsv')

if ($WhatIfOnly) {
    if ($providerState -ne 'Registered') {
        Write-Warning "Microsoft.DurableTask is '$providerState' in this subscription; the deployment will register it."
    }
    Invoke-Deployment -Image 'mcr.microsoft.com/k8se/quickstart:latest' -WhatIf
    return
}

# --- 1. Infrastructure --------------------------------------------------------------------------
if ($providerState -ne 'Registered') {
    Write-Host 'Registering the Microsoft.DurableTask resource provider...'
    Invoke-Native az @('provider', 'register', '-n', 'Microsoft.DurableTask', '--wait') | Out-Null
}
Write-Host '1/3 Deploying infrastructure...'
$infra = Invoke-Deployment -Image ''
$acrName = $infra.acrName.value

# --- 2. Image -----------------------------------------------------------------------------------
$tag = Get-SourceHash
$image = "$($infra.acrLoginServer.value)/idea2delivery:$tag"
$existing = $null
try {
    $existing = Invoke-Native az @('acr', 'repository', 'show-tags', '--name', $acrName, '--repository', 'idea2delivery',
        '--query', "[?@=='$tag']", '-o', 'tsv', '--only-show-errors') 2>$null
}
catch { $existing = $null }  # repository does not exist yet
if ($existing) {
    Write-Host "2/3 Image $image already built - skipping."
}
elseif ($LocalDockerBuild) {
    Write-Host "2/3 Building $image locally..."
    Invoke-Native docker @('build', '--build-arg', "PIP_INDEX_URL=$PipIndexUrl", '-t', $image, $root)
    Invoke-Native az @('acr', 'login', '--name', $acrName)
    Invoke-Native docker @('push', $image)
}
else {
    Write-Host "2/3 Building $image in ACR..."
    Invoke-Native az @('acr', 'build', '--registry', $acrName, '--image', "idea2delivery:$tag", '--no-logs', $root)
}

# --- 3. Apps ------------------------------------------------------------------------------------
Write-Host '3/3 Deploying the API and worker apps...'
$outputs = Invoke-Deployment -Image $image
$url = $outputs.appUrl.value
$health = $null
for ($i = 1; $i -le 30; $i++) {
    try {
        $health = Invoke-RestMethod -Uri "$url/healthz" -TimeoutSec 10
        if ($health.status -eq 'ok') { break }
    }
    catch { Start-Sleep -Seconds 10 }
}
if (-not $health -or $health.status -ne 'ok') { throw "Deployed, but $url/healthz did not become healthy." }

# Smoke run: the first steps (start + intake greeting) need no model call, so this checks the wiring only.
$run = Invoke-RestMethod -Method Post -Uri "$url/runs" -ContentType 'application/json' -Body '{"requester":"deploy-smoke-test"}'
$status = $null
for ($i = 1; $i -le 40; $i++) {
    Start-Sleep -Seconds 3
    $status = Invoke-RestMethod -Uri "$url/runs/$($run.run_id)"
    if ($status.status -ne 'running') { break }
}
if (-not $status -or $status.status -ne 'waiting_for_input') {
    throw "Smoke run $($run.run_id) did not reach the first human request (status: $($status.status) $($status.error))."
}
Write-Host "OK: $url is healthy; smoke run $($run.run_id) reached the intake chat via the durable worker."
Write-Host "Durable Task dashboard: $($outputs.taskHubDashboardUrl.value)"
Write-Host "Try: python cli.py --url $url new --user ops.analyst@example.com"
