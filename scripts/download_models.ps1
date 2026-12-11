<#
.SYNOPSIS
  Resumable download of the curated 16 GB-workstation model set to AGX_MODEL_ROOT.
.DESCRIPTION
  Downloads only the quants this project measures:
    * Qwen4-35B-A3B UD-IQ4_XS  (hybrid offload main arm, 32.0 GB)
    * Qwen4-35B-A3B UD-IQ2_XXS  (full-VRAM low-bit arm, 23.4 GB; shard 2 is shared)
    * Qwen3-8B-AWQ              (dense vLLM control, 6.1 GB)
  Never clones a full repo and never writes inside the git checkout.
.EXAMPLE
  powershell -File scripts/download_models.ps1 -Endpoint https://hf-mirror.com
#>
param(
  [string]$Root = $(if ($env:AGX_MODEL_ROOT) { $env:AGX_MODEL_ROOT } else { (Join-Path (Split-Path -Parent $PSScriptRoot) "models") }),
  [string]$Endpoint = $(if ($env:HF_ENDPOINT) { $env:HF_ENDPOINT } else { "https://hf-mirror.com" }),
  [switch]$SkipAwq
)
$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
$py = Join-Path $repo ".venv\Scripts\python.exe"
$hf = Join-Path $repo ".venv\Scripts\hf.exe"
if (-not (Test-Path $hf)) { throw "hf CLI missing: run scripts/bootstrap.ps1 first" }

$env:HF_ENDPOINT = $Endpoint
New-Item -ItemType Directory -Force -Path $Root | Out-Null
$log = Join-Path $Root "download.log"
function Log($m) {
  $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m
  $line | Tee-Object -FilePath $log -Append | Out-Host
}

$jobs = @(
  @{ Repo = "unsloth/Qwen4-35B-A3B-GGUF"; Include = "UD-IQ4_XS/*"; Dir = Join-Path $Root "qwen4-35b-a3b" }
  @{ Repo = "unsloth/Qwen4-35B-A3B-GGUF"; Include = "UD-IQ2_XXS/*"; Dir = Join-Path $Root "qwen4-35b-a3b" }
)
if (-not $SkipAwq) {
  $jobs += @{ Repo = "Qwen/Qwen3-8B-AWQ"; Include = "*"; Dir = Join-Path $Root "qwen3-8b-awq" }
}

foreach ($j in $jobs) {
  New-Item -ItemType Directory -Force -Path $j.Dir | Out-Null
  Log ("START {0} include={1}" -f $j.Repo, $j.Include)
  $attempt = 0
  while ($attempt -lt 10) {
    $attempt++
    & $hf download $j.Repo --include $j.Include --local-dir $j.Dir --max-workers 4 2>&1 |
      Tee-Object -FilePath $log -Append | Out-Host
    if ($LASTEXITCODE -eq 0) { Log ("OK {0} {1}" -f $j.Repo, $j.Include); break }
    Log ("RETRY {0} attempt {1} exit {2}" -f $j.Repo, $attempt, $LASTEXITCODE)
    Start-Sleep -Seconds 15
  }
}

Log "== inventory =="
& $py -m eval_harness.cli doctor
Log "done"
