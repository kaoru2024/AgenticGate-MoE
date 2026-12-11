<#
.SYNOPSIS
  Thin wrapper around the agx CLI.
.EXAMPLE
  powershell -File scripts/run.ps1 -Args "run --engine configs/engine/llama-iq2xxs-fullvram.yaml --arm baseline --suite data_trap --seeds 1 --limit 3 --out results/smoke"
#>
param(
  [Parameter(Mandatory = $true)][string]$Args
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "run scripts/bootstrap.ps1 first" }
$argv = $Args -split " +"
& $py -m eval_harness.cli @argv
exit $LASTEXITCODE
