$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing"
$scratch = Join-Path $root "d-final"
New-Item -ItemType Directory -Force -Path $scratch | Out-Null
$log = Join-Path $scratch "d.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }

Log "===== experiment D: real Langfuse trace + Grafana screenshots ====="
Get-Process llama-server -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 3
& $py -m eval_harness.cli engine start --config configs\engine\llama-iq2xxs-fullvram.yaml 2>&1 | Select-Object -Last 2 | Tee-Object -FilePath $log -Append | Out-Host
if ((curl.exe -s -o NUL -w "%{http_code}" -m 5 http://127.0.0.1:18555/health) -ne "200") { Log "engine failed"; exit 1 }

$env:AGX_UPSTREAM = "http://127.0.0.1:18555"
$env:LANGFUSE_HOST = "http://127.0.0.1:3031"
# Requires LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY in the shell (the demo stack prints them on first boot).
$c = Get-NetTCPConnection -LocalPort 7071 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($c) { Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue }
Start-Process -FilePath $py -ArgumentList @("-m","gateway","--config","configs\gateway-langfuse.yaml","--port","7071") -RedirectStandardOutput (Join-Path $scratch "gateway.out.log") -RedirectStandardError (Join-Path $scratch "gateway.err.log") -WindowStyle Hidden | Out-Null
$ready = $false
for ($i=0; $i -lt 40; $i++) { Start-Sleep -Seconds 2; if ((curl.exe -s -o NUL -w "%{http_code}" -m 3 http://127.0.0.1:7071/readyz) -eq "200") { $ready = $true; break } }
Log ("gateway ready=" + $ready)
if (-not $ready) { exit 1 }

& $py -u -m eval_harness.cli run --base-url http://127.0.0.1:7071 --arm gateway --engine configs\engine\llama-iq2xxs-fullvram.yaml --task DT-002 --task DT-003 --seeds 1 --max-tokens 768 --model qwen4-35b-a3b-iq2xxs --experiment D-live --out (Join-Path $scratch "run") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
Start-Sleep -Seconds 10

$traces = curl.exe -s -m 10 -u ("{0}:{1}" -f $env:LANGFUSE_PUBLIC_KEY, $env:LANGFUSE_SECRET_KEY) "http://127.0.0.1:3031/api/public/traces?limit=20"
Set-Content -Path (Join-Path $scratch "traces.json") -Value $traces -Encoding UTF8
Log ("traces head: " + $traces.Substring(0, [Math]::Min(240, $traces.Length)))

$chrome = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
$out = (Resolve-Path docs\\assets).Path
& $chrome --headless=new --no-sandbox --disable-gpu --hide-scrollbars --user-data-dir=C:\\temp\\chrome-d1 --window-size=1800,1100 --virtual-time-budget=35000 --screenshot="$out\\grafana-inference.png" "http://127.0.0.1:3001/d/agx-inference-agent/agenticgate-moe-inference-and-agent?orgId=1&kiosk&from=now-15m&to=now" 2>&1 | Out-Null
& $chrome --headless=new --no-sandbox --disable-gpu --hide-scrollbars --user-data-dir=C:\\temp\\chrome-d2 --window-size=1800,1100 --virtual-time-budget=35000 --screenshot="$out\\grafana-offload.png" "http://127.0.0.1:3001/d/agx-host-offload-coupling/agenticgate-moe-host-offload-coupling?orgId=1&kiosk&from=now-15m&to=now" 2>&1 | Out-Null

Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like "*-m gateway*7071*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
& $py -m eval_harness.cli engine stop --config configs\engine\llama-iq2xxs-fullvram.yaml 2>&1 | Select-Object -Last 1 | Out-Null
Log "===== D done ====="
