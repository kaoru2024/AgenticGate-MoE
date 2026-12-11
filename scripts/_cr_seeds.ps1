$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing"
$log = Join-Path $root "cr-seeds.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }
function Stop-Gateway {
  $c = Get-NetTCPConnection -LocalPort 7070 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($c) { Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue }
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like "*-m gateway*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  Start-Sleep -Seconds 2
}
function Start-Gateway {
  Stop-Gateway
  $env:AGX_UPSTREAM = "http://127.0.0.1:18555"
  Start-Process -FilePath $py -ArgumentList @("-m","gateway","--config","configs\gateway.yaml","--port","7070") -RedirectStandardOutput (Join-Path $root "gateway-crseeds.out.log") -RedirectStandardError (Join-Path $root "gateway-crseeds.err.log") -WindowStyle Hidden | Out-Null
  for ($i=0; $i -lt 40; $i++) { Start-Sleep -Seconds 2; if ((curl.exe -s -o NUL -w "%{http_code}" -m 3 http://127.0.0.1:7070/readyz) -eq "200") { return $true } }
  return $false
}

Log "===== CR seeds 2-3 ====="
Get-Process llama-server -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 3
& $py -m eval_harness.cli engine start --config configs\engine\llama-iq2xxs-fullvram.yaml 2>&1 | Select-Object -Last 2 | Tee-Object -FilePath $log -Append | Out-Host
if ((curl.exe -s -o NUL -w "%{http_code}" -m 5 http://127.0.0.1:18555/health) -ne "200") { Log "engine failed"; exit 1 }

& $py -u -m eval_harness.cli run --base-url http://127.0.0.1:18555 --arm baseline --engine configs\engine\llama-iq2xxs-fullvram.yaml --suite code_repair --seeds 2,3 --max-tokens 1024 --model qwen4-35b-a3b-iq2xxs --experiment A-cr-seeds --out (Join-Path $root "cr-seeds-baseline") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host

if (Start-Gateway) {
  & $py -u -m eval_harness.cli run --base-url http://127.0.0.1:7070 --arm gateway --engine configs\engine\llama-iq2xxs-fullvram.yaml --suite code_repair --seeds 2,3 --max-tokens 1024 --model qwen4-35b-a3b-iq2xxs --experiment A-cr-seeds --out (Join-Path $root "cr-seeds-gateway") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
} else { Log "gateway failed" }

Stop-Gateway
& $py -m eval_harness.cli engine stop --config configs\engine\llama-iq2xxs-fullvram.yaml 2>&1 | Select-Object -Last 1 | Out-Null
& $py (Join-Path $repo "scripts\_summarize_missing.py") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
Log "===== CR seeds done ====="
