<#
.SYNOPSIS
  One-shot local bootstrap: Python env, directories, model inventory, doctor report.
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts/bootstrap.ps1
#>
param(
  [string]$Python = "",
  [switch]$SkipInstall
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

Write-Host "== AgenticGate-MoE bootstrap ==" -ForegroundColor Cyan

if (-not $SkipInstall) {
  if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    throw "uv is required (https://docs.astral.sh/uv/). Install it, then rerun."
  }
  if (-not (Test-Path (Join-Path $repo ".venv"))) {
    uv venv .venv
  }
  uv pip install --python (Join-Path $repo ".venv\Scripts\python.exe") -e ".[dev]"
}
$py = Join-Path $repo ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "virtualenv missing: run without -SkipInstall" }

New-Item -ItemType Directory -Force -Path (Join-Path $repo "results") | Out-Null

Write-Host ""
Write-Host "-- local model inventory (D: drive) --" -ForegroundColor Cyan
& $py -m eval_harness.cli doctor

Write-Host ""
Write-Host "-- next steps --" -ForegroundColor Cyan
Write-Host "  download weights : powershell -File scripts/download_models.ps1"
Write-Host "  start engine     : powershell -File scripts/engine.ps1 start -Config configs/engine/llama-iq4xs-hybrid.yaml"
Write-Host "  start gateway    : .venv\Scripts\python.exe -m gateway --config configs/gateway.yaml"
Write-Host "  validate tasks   : .venv\Scripts\python.exe -m eval_harness.cli bank validate"
Write-Host "  experiment plan  : powershell -File scripts/run.ps1 -Args 'matrix --config configs/experiments/a_gateway_ablation.yaml --dry-run'"
