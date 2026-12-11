$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing"
$log = Join-Path $root "vllm-wsl-batch.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }

Log "===== vLLM (WSL) batch ====="
Get-Process llama-server -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 3

Start-Process -FilePath "wsl.exe" -ArgumentList @("-d", "Ubuntu-22.04", "--", "bash", "/path/to/vllm_launch.sh") -WindowStyle Hidden | Out-Null

$ready = $false
for ($i = 0; $i -lt 120; $i++) {
  Start-Sleep -Seconds 5
  if ((curl.exe -s -o NUL -w "%{http_code}" -m 3 http://127.0.0.1:8000/v1/models) -eq "200") { $ready = $true; break }
}
Log ("vLLM ready=" + $ready)
if (-not $ready) {
  Get-Content (Join-Path $root "vllm-wsl-serve.log") -Tail 40 | Tee-Object -FilePath $log -Append | Out-Host
  Log "vLLM did not become ready; abort"
  wsl.exe -d Ubuntu-22.04 -- pkill -f "vllm serve" 2>&1 | Out-Null
  exit 1
}

function Invoke-VllmRun($label, [string]$engineCfg, [string]$out, [string]$experiment, [int]$limit) {
  $runArgs = @("-u","-m","eval_harness.cli","run","--base-url","http://127.0.0.1:8000","--arm","baseline",
               "--engine",$engineCfg,"--suite","data_trap","--seeds","1","--limit","$limit",
               "--max-tokens","1024","--model","qwen3-8b-awq","--experiment",$experiment,"--out",$out)
  Log ("RUN " + $label)
  & $py @runArgs 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
  Log ("{0} exit={1}" -f $label, $LASTEXITCODE)
}
function Invoke-VllmGrpo($label, [string]$engineCfg, [string]$out, [string]$experiment, [int]$groupSize) {
  $grpoArgs = @("-u","-m","eval_harness.cli","grpo","--base-url","http://127.0.0.1:8000","--arm","baseline",
                "--engine",$engineCfg,"--task","DT-001","--group-size","$groupSize","--seeds","1",
                "--max-tokens","1024","--model","qwen3-8b-awq","--experiment",$experiment,"--out",$out)
  Log ("GRPO " + $label + " G=" + $groupSize)
  & $py @grpoArgs 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
  Log ("{0} exit={1}" -f $label, $LASTEXITCODE)
}

Invoke-VllmRun "vllm-serial-6" "configs\engine\vllm-qwen3-8b-awq.yaml" (Join-Path $root "vllm-serial-6") "B-vllm-serial" 6
Invoke-VllmGrpo "vllm-g4" "configs\engine\vllm-qwen3-8b-awq.yaml" (Join-Path $root "vllm-g4") "B-vllm-g4" 4
Invoke-VllmGrpo "vllm-g8" "configs\engine\vllm-qwen3-8b-awq-cc8.yaml" (Join-Path $root "vllm-g8") "B-vllm-g8" 8

wsl.exe -d Ubuntu-22.04 -- pkill -f "vllm serve" 2>&1 | Out-Null
& $py (Join-Path $repo "scripts\_summarize_missing.py") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
Log "===== vLLM WSL batch done ====="
