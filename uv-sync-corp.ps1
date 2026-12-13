<#
.SYNOPSIS
  `uv sync --frozen` equivalent for corporate networks where files.pythonhosted.org is blocked.

.DESCRIPTION
  Installs the exact versions + hashes from uv.lock through the approved Microsoft package proxy
  (the same index pip is configured with), without modifying uv.lock / uv.toml. The Dockerfile's
  `uv sync --frozen` in the cloud build keeps using public PyPI unchanged.

.EXAMPLE
  cd <sample>\src\<agent>; & "<path>\uv-sync-corp.ps1"
#>
[CmdletBinding()]
param(
    [string]$ProjectDir = (Get-Location).Path,
    [string]$IndexUrl = 'https://packagefeedproxy.microsoft.io/pypi/simple/',
    [switch]$IncludeDev
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Invoke-Uv { uv @args; if ($LASTEXITCODE -ne 0) { throw "uv $($args -join ' ') failed ($LASTEXITCODE)" } }

Push-Location $ProjectDir
try {
    if (-not (Test-Path uv.lock)) { throw "No uv.lock in $ProjectDir" }
    $env:UV_DEFAULT_INDEX = $IndexUrl
    $lockHash = (Get-FileHash uv.lock).Hash
    $req = Join-Path ([IO.Path]::GetTempPath()) "uv-req-$([guid]::NewGuid()).txt"

    $exportArgs = @('export', '--frozen', '--no-emit-project', '-q', '-o', $req)
    if (-not $IncludeDev) { $exportArgs += '--no-dev' }
    Invoke-Uv @exportArgs

    if (-not (Test-Path .venv)) { Invoke-Uv venv -q }
    Invoke-Uv pip install --require-hashes -r $req
    Remove-Item $req -Force

    # Prove the environment matches the lock exactly (no network).
    $syncArgs = @('sync', '--frozen', '--no-install-project', '--offline')
    if (-not $IncludeDev) { $syncArgs += '--no-dev' }
    Invoke-Uv @syncArgs
    if ((Get-FileHash uv.lock).Hash -ne $lockHash) { throw 'uv.lock was modified unexpectedly' }
    Write-Host "OK: .venv matches uv.lock (installed via $IndexUrl). Run with: uv run --no-sync python ..."
}
finally { Pop-Location }
