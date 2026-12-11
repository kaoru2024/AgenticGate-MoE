$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing"
$log = Join-Path $root "vllm-batch.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }

Log "===== vLLM batch ====="
$image = docker image inspect vllm/vllm-openai:v0.11.0 2>$null
if ($LASTEXITCODE -ne 0) { Log "vLLM image missing; abort"; exit 1 }

Get-Process llama-server -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 3
powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repo "scripts\vllm.ps1") start
if ($LASTEXITCODE -ne 0) { Log "vLLM start failed"; exit 1 }
Log "vLLM ready"

function Invoke-VllmRun($label, [string]$engineCfg, [string]$out, [string]$experiment, [int]$limit) {
  $runArgs = @("-u", "-m", "eval_harness.cli", "run", "--base-url", "http://127.0.0.1:8000",
               "--arm", "baseline", "--engine", $engineCfg, "--suite", "data_trap",
               "--seeds", "1", "--limit", "$limit", "--max-tokens", "1024",
               "--model", "qwen3-8b-awq", "--experiment", $experiment, "--out", $out)
  Log ("RUN " + $label)
  & $py @runArgs 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
  Log ("{0} exit={1}" -f $label, $LASTEXITCODE)
}

function Invoke-VllmGrpo($label, [string]$engineCfg, [string]$out, [string]$experiment, [int]$groupSize) {
  $grpoArgs = @("-u", "-m", "eval_harness.cli", "grpo", "--base-url", "http://127.0.0.1:8000",
                "--arm", "baseline", "--engine", $engineCfg, "--task", "DT-001",
                "--group-size", "$groupSize", "--seeds", "1", "--max-tokens", "1024",
                "--model", "qwen3-8b-awq", "--experiment", $experiment, "--out", $out)
  Log ("GRPO " + $label + " G=" + $groupSize)
  & $py @grpoArgs 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
  Log ("{0} exit={1}" -f $label, $LASTEXITCODE)
}

Invoke-VllmRun "vllm-serial-6" "configs\engine\vllm-qwen3-8b-awq.yaml" (Join-Path $root "vllm-serial-6") "B-vllm-serial" 6
Invoke-VllmGrpo "vllm-g4" "configs\engine\vllm-qwen3-8b-awq.yaml" (Join-Path $root "vllm-g4") "B-vllm-g4" 4
Invoke-VllmGrpo "vllm-g8" "configs\engine\vllm-qwen3-8b-awq-cc8.yaml" (Join-Path $root "vllm-g8") "B-vllm-g8" 8

powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repo "scripts\vllm.ps1") stop
& $py (Join-Path $repo "scripts\_summarize_missing.py") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
Log "===== vLLM batch done ====="
