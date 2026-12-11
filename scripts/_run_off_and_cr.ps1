$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing"
$log = Join-Path $root "off-cr.log"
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
  $out = Join-Path $root ("gateway-" + $tag + ".out.log")
  $err = Join-Path $root ("gateway-" + $tag + ".err.log")
  Start-Process -FilePath $py -ArgumentList @("-m", "gateway", "--config", "configs\gateway.yaml", "--port", "7070") -RedirectStandardOutput $out -RedirectStandardError $err -WindowStyle Hidden | Out-Null
  for ($i = 0; $i -lt 40; $i++) { Start-Sleep -Seconds 2; if ((curl.exe -s -o NUL -w "%{http_code}" -m 3 http://127.0.0.1:7070/readyz) -eq "200") { break } }
  $payload = '{"model":"qwen4-35b-a3b-iq2xxs","messages":[{"role":"user","content":"ping"}],"max_tokens":8,"stream":false}'
  $probe = Join-Path $root "selftest.json"
  Set-Content -Path $probe -Value $payload -Encoding UTF8
  $reply = curl.exe -s -m 60 -X POST http://127.0.0.1:7070/v1/chat/completions -H "Content-Type: application/json" --data-binary ("@" + $probe)
  if ($reply -like '*"choices"*') { Log ("gateway {0} self-test OK" -f $tag); return $true }
  Log ("gateway {0} self-test FAILED" -f $tag)
  if (Test-Path $err) { Get-Content $err -Tail 20 | Tee-Object -FilePath $log -Append | Out-Host }
  return $false
}

function Invoke-Run($label, [string]$url, [string]$arm, [string]$suite, [string]$out, [string]$experiment, [string]$effort = "") {
  $runArgs = @("-u", "-m", "eval_harness.cli", "run", "--base-url", $url, "--arm", $arm,
               "--engine", "configs\engine\llama-iq2xxs-fullvram.yaml", "--suite", $suite,
               "--seeds", "1", "--max-tokens", "1024", "--model", "qwen4-35b-a3b-iq2xxs",
               "--experiment", $experiment, "--out", $out)
  if ($effort -ne "") { $runArgs += @("--reasoning-effort", $effort) }
  Log ("RUN " + $label)
  & $py @runArgs 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
  Log ("{0} exit={1}" -f $label, $LASTEXITCODE)
}

Log "===== off + code-repair rerun ====="
if ((curl.exe -s -o NUL -w "%{http_code}" -m 5 http://127.0.0.1:18555/health) -ne "200") {
  Log "engine not running; starting"
  & $py -m eval_harness.cli engine start --config configs/engine/llama-iq2xxs-fullvram.yaml 2>&1 | Select-Object -Last 3 | Tee-Object -FilePath $log -Append | Out-Host
}

if (Start-Gateway "off2") {
  Invoke-Run "off2-baseline" "http://127.0.0.1:18555" "baseline" "data_trap" (Join-Path $root "off2-baseline") "A-off2" "off"
  Invoke-Run "off2-gateway" "http://127.0.0.1:7070" "gateway" "data_trap" (Join-Path $root "off2-gateway") "A-off2" "off"
  Invoke-Run "cr-gateway2" "http://127.0.0.1:7070" "gateway" "code_repair" (Join-Path $root "cr-gateway2") "A-cr2"
  Stop-Gateway
} else {
  Log "SKIP off2/cr2 because gateway self-test failed"
}

& $py (Join-Path $repo "scripts\_summarize_missing.py") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
Log "===== off + code-repair rerun done ====="
