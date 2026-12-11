$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing"
$log = Join-Path $root "gateway-only.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }

function Stop-Gateway {
  $conn = Get-NetTCPConnection -LocalPort 7070 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($conn) { Stop-Process -Id $conn.OwningProcess -Force -ErrorAction SilentlyContinue }
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -like "*-m gateway*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  Start-Sleep -Seconds 2
}

function Start-Gateway([string]$tag) {
  Stop-Gateway
  $env:AGX_UPSTREAM = "http://127.0.0.1:18555"
  Start-Process -FilePath $py -ArgumentList @("-m", "gateway", "--config", "configs\gateway.yaml", "--port", "7070") -RedirectStandardOutput (Join-Path $root ("gateway-" + $tag + ".out.log")) -RedirectStandardError (Join-Path $root ("gateway-" + $tag + ".err.log")) -WindowStyle Hidden | Out-Null
  for ($i = 0; $i -lt 40; $i++) { Start-Sleep -Seconds 2; if ((curl.exe -s -o NUL -w "%{http_code}" -m 3 http://127.0.0.1:7070/readyz) -eq "200") { break } }
  $payload = '{"model":"qwen4-35b-a3b-iq2xxs","messages":[{"role":"user","content":"ping"}],"max_tokens":8,"stream":false}'
  $probe = Join-Path $root "selftest.json"
  Set-Content -Path $probe -Value $payload -Encoding UTF8
  $reply = curl.exe -s -m 60 -X POST http://127.0.0.1:7070/v1/chat/completions -H "Content-Type: application/json" --data-binary ("@" + $probe)
  if ($reply -like '*"choices"*') { Log ("gateway {0} self-test OK" -f $tag); return $true }
  Log ("gateway {0} self-test FAILED" -f $tag); return $false
}

function Invoke-Run($label, [string]$arm, [string]$suite, [string]$out, [string]$experiment, [string]$effort = "") {
  $runArgs = @("-u", "-m", "eval_harness.cli", "run", "--base-url", "http://127.0.0.1:7070", "--arm", $arm,
               "--engine", "configs\engine\llama-iq2xxs-fullvram.yaml", "--suite", $suite,
               "--seeds", "1", "--max-tokens", "1024", "--model", "qwen4-35b-a3b-iq2xxs",
               "--experiment", $experiment, "--out", $out)
  if ($effort -ne "") { $runArgs += @("--reasoning-effort", $effort) }
  Log ("RUN " + $label)
  & $py @runArgs 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
  Log ("{0} exit={1}" -f $label, $LASTEXITCODE)
}

Log "===== gateway-only rerun ====="
& $py -m eval_harness.cli engine start --config configs/engine/llama-iq2xxs-fullvram.yaml 2>&1 | Select-Object -Last 3 | Tee-Object -FilePath $log -Append | Out-Host
if ((curl.exe -s -o NUL -w "%{http_code}" -m 5 http://127.0.0.1:18555/health) -ne "200") { Log "engine not healthy"; exit 1 }

if (Start-Gateway "only") {
  Invoke-Run "off2-gateway" "gateway" "data_trap" (Join-Path $root "off2-gateway2") "A-off2" "off"
  Invoke-Run "cr-gateway2" "gateway" "code_repair" (Join-Path $root "cr-gateway2b") "A-cr2"
}
Stop-Gateway
& $py -m eval_harness.cli engine stop --config configs/engine/llama-iq2xxs-fullvram.yaml 2>&1 | Select-Object -Last 2 | Tee-Object -FilePath $log -Append | Out-Host
& $py (Join-Path $repo "scripts\_summarize_missing.py") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
Log "===== gateway-only rerun done ====="
