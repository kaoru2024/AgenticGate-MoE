<#
.SYNOPSIS
  Reproduce experiment A end to end on this workstation: IQ2 baseline + gateway, then IQ4 hybrid.
.DESCRIPTION
  One engine at a time (16 GB rule). Writes results/<OutRoot>/<run-id>/ with run.json,
  per-episode JSON, traces and fingerprint.json.
.EXAMPLE
  powershell -File scripts/run_experiment.ps1 -Seeds 1 -MaxTokens 1024
#>
param(
  [ValidateSet("data_trap", "code_repair")][string]$Suite = "data_trap",
  [string]$Seeds = "1",
  [int]$MaxTokens = 1024,
  [string]$OutRoot = "results\\experiment-A",
  [switch]$SkipIq4
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\\Scripts\\python.exe"
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$log = Join-Path $OutRoot ("run-{0}.log" -f $stamp)
New-Item -ItemType Directory -Force -Path $OutRoot | Out-Null

function Log($m) { "[{0}] {1}" -f (Get-Date -Format "HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }

Log "engine: IQ2 full-VRAM"
& $py -m eval_harness.cli engine start --config configs/engine/llama-iq2xxs-fullvram.yaml | Select-Object -Last 2 | Out-Null

Log "gateway :7070"
$env:AGX_UPSTREAM = "http://127.0.0.1:18555"
$gw = Start-Process -FilePath $py -ArgumentList @("-m", "gateway", "--config", "configs\\gateway.yaml", "--port", "7070") -PassThru -WindowStyle Hidden
$ready = $false
for ($i = 0; $i -lt 30; $i++) {
  Start-Sleep -Seconds 2
  if ((curl.exe -s -o NUL -w "%{http_code}" -m 3 http://127.0.0.1:7070/readyz) -eq "200") { $ready = $true; break }
}
Log "gateway ready=$ready"

try {
  Log "run: IQ2 baseline"
  & $py -u -m eval_harness.cli run --base-url http://127.0.0.1:18555 --arm baseline --suite $Suite --seeds $Seeds --model qwen4-35b-a3b-iq2xxs --experiment A --max-tokens $MaxTokens --out (Join-Path $OutRoot "iq2-baseline") | Out-Host
  Log "run: IQ2 gateway"
  & $py -u -m eval_harness.cli run --base-url http://127.0.0.1:7070 --arm gateway --suite $Suite --seeds $Seeds --model qwen4-35b-a3b-iq2xxs --experiment A --max-tokens $MaxTokens --out (Join-Path $OutRoot "iq2-gateway") | Out-Host
}
finally {
  if ($gw -and -not $gw.HasExited) { Stop-Process -Id $gw.Id -Force -ErrorAction SilentlyContinue }
  & $py -m eval_harness.cli engine stop --config configs/engine/llama-iq2xxs-fullvram.yaml | Select-Object -Last 1 | Out-Null
}

if (-not $SkipIq4) {
  Log "engine: IQ4_XS hybrid"
  Start-Sleep -Seconds 5
  & $py -m eval_harness.cli engine start --config configs/engine/llama-iq4xs-hybrid.yaml | Select-Object -Last 2 | Out-Null
  try {
    Log "run: IQ4 baseline"
    & $py -u -m eval_harness.cli run --base-url http://127.0.0.1:18555 --arm baseline --suite $Suite --seeds $Seeds --model qwen4-35b-a3b-iq4xs --experiment A-iq4 --max-tokens $MaxTokens --out (Join-Path $OutRoot "iq4-baseline") | Out-Host
  }
  finally {
    & $py -m eval_harness.cli engine stop --config configs/engine/llama-iq4xs-hybrid.yaml | Select-Object -Last 1 | Out-Null
  }
}
Log "done"
