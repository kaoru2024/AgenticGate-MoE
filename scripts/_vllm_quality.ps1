$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing"
$log = Join-Path $root "vllm-quality.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }

Log "===== vLLM quality rerun (max_tokens 3072) ====="
Get-Process llama-server -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }
wsl.exe -d Ubuntu-22.04 -- bash -lc "pkill -f 'vllm serve' || true" 2>&1 | Out-Null
Start-Sleep -Seconds 3
Start-Process -FilePath "wsl.exe" -ArgumentList @("-d","Ubuntu-22.04","--","bash","/path/to/vllm_launch.sh") -WindowStyle Hidden | Out-Null
$ready = $false
for ($i=0; $i -lt 120; $i++) { Start-Sleep -Seconds 5; if ((curl.exe -s -o NUL -w "%{http_code}" -m 3 http://127.0.0.1:8000/v1/models) -eq "200") { $ready=$true; break } }
Log ("ready=" + $ready)
if (-not $ready) { Get-Content (Join-Path $root "vllm-wsl-serve.log") -Tail 30 | Tee-Object -FilePath $log -Append | Out-Host; exit 1 }

& $py -u -m eval_harness.cli run --base-url http://127.0.0.1:8000 --arm baseline --engine configs\engine\vllm-qwen3-8b-awq.yaml --task DT-001 --task DT-002 --seeds 1 --max-tokens 3072 --model qwen3-8b-awq --experiment B-vllm-quality --out (Join-Path $root "vllm-quality") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host

wsl.exe -d Ubuntu-22.04 -- bash -lc "pkill -f 'vllm serve' || true" 2>&1 | Out-Null
Log "===== vLLM quality done ====="
