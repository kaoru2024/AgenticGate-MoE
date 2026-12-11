<#
.SYNOPSIS
  Manage exactly one inference engine at a time (16 GB VRAM rule).
.EXAMPLE
  powershell -File scripts/engine.ps1 start -Config configs/engine/llama-iq2xxs-fullvram.yaml
#>
param(
  [Parameter(Mandatory = $true)][ValidateSet("start", "stop", "status")][string]$Action,
  [string]$Config = "configs/engine/llama-iq4xs-hybrid.yaml"
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "run scripts/bootstrap.ps1 first" }
& $py -m eval_harness.cli engine $Action --config $Config
exit $LASTEXITCODE
