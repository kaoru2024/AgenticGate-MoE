<#
.SYNOPSIS
  Emit a provenance fingerprint (engine commit, model hashes, GPU thermal state, .wslconfig).
.EXAMPLE
  powershell -File scripts/fingerprint.ps1 -Engine configs/engine/llama-iq4xs-hybrid.yaml -HashMode partial
#>
param(
  [string]$Engine = "configs/engine/llama-iq4xs-hybrid.yaml",
  [ValidateSet("partial", "full", "none")][string]$HashMode = "partial",
  [string]$Out = ""
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$argv = @("fingerprint", "--engine", $Engine, "--hash-mode", $HashMode)
if ($Out) { $argv += @("--out", $Out) }
& $py -m eval_harness.cli @argv
exit $LASTEXITCODE
