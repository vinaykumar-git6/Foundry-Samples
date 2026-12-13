Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# Environment values: environment variables, or the export NAME="value" lines of obo-env.local.sh (gitignored).
$localEnv = Join-Path $PSScriptRoot 'obo-env.local.sh'
if (Test-Path $localEnv) {
    foreach ($line in Get-Content $localEnv) {
        if ($line -match '^\s*export\s+(\w+)="([^"$]*)"') {
            if (-not [Environment]::GetEnvironmentVariable($Matches[1])) { Set-Item "env:$($Matches[1])" $Matches[2] }
        }
    }
}
foreach ($name in 'RESOURCE_GROUP', 'FOUNDRY_ACCOUNT', 'FOUNDRY_PROJECT') {
    if (-not [Environment]::GetEnvironmentVariable($name)) {
        throw "Set `$env:$name, or copy obo-env.local.example.sh to obo-env.local.sh and fill in your values."
    }
}

$global:proj = "https://$env:FOUNDRY_ACCOUNT.services.ai.azure.com/api/projects/$env:FOUNDRY_PROJECT"
$global:sub  = if ($env:AZURE_SUBSCRIPTION_ID) { $env:AZURE_SUBSCRIPTION_ID } else { az account show --query id -o tsv }  # current az login unless set
$global:arm  = "https://management.azure.com/subscriptions/$global:sub/resourceGroups/$env:RESOURCE_GROUP/providers/Microsoft.CognitiveServices/accounts/$env:FOUNDRY_ACCOUNT/projects/$env:FOUNDRY_PROJECT"

function global:Invoke-Api {
    param(
        [Parameter(Mandatory)][string]$Method,
        [Parameter(Mandatory)][string]$Url,
        [Parameter(Mandatory)][string]$Resource,
        [string]$BodyFile,
        [string]$ContentType = "application/json"
    )
    $t = az account get-access-token --resource $Resource --query accessToken -o tsv
    if ($LASTEXITCODE -ne 0 -or -not $t) { throw "Could not get a token for $Resource. Run 'az login'." }
    try {
        $p = @{ Method = $Method; Uri = $Url; Headers = @{ Authorization = "Bearer $t" } }
        if ($BodyFile) {
            $p.ContentType = $ContentType
            $p.Body = [Text.Encoding]::UTF8.GetBytes((Get-Content -LiteralPath $BodyFile -Raw))
        }
        Invoke-RestMethod @p
    }
    catch {
        $detail = $_.ErrorDetails.Message
        throw "$Method $Url failed: $($_.Exception.Message) $detail"
    }
    finally { $t = $null }
}