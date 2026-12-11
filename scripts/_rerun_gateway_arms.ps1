$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing"
New-Item -ItemType Directory -Force -Path $root | Out-Null
$log = Join-Path $root "gateway-rerun.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }

function Stop-Gateway {
  $conn = Get-NetTCPConnection -LocalPort 7070 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($conn) { Stop-Process -Id $conn.OwningProcess -Force -ErrorAction SilentlyContinue }
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -like "*-m gateway*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  Start-Sleep -Seconds 2
}

function Start-Engine([string]$cfg) {
  for ($attempt = 1; $attempt -le 3; $attempt++) {
    Log ("engine start {0} (attempt {1})" -f $cfg, $attempt)
    & $py -m eval_harness.cli engine start --config $cfg 2>&1 | Select-Object -Last 3 | Tee-Object -FilePath $log -Append | Out-Host
    if ($LASTEXITCODE -eq 0 -and ((curl.exe -s -o NUL -w "%{http_code}" -m 5 http://127.0.0.1:18555/health) -eq "200")) {
      Log "engine ready"
      return $true
    }
    & $py -m eval_harness.cli engine stop --config $cfg 2>&1 | Select-Object -Last 1 | Out-Null
    Start-Sleep -Seconds 20
  }
  Log ("engine FAILED: " + $cfg)
  return $false
}

function Stop-Engine([string]$cfg) {
  & $py -m eval_harness.cli engine stop --config $cfg 2>&1 | Select-Object -Last 1 | Tee-Object -FilePath $log -Append | Out-Host
  Start-Sleep -Seconds 5
}

function Start-Gateway([string]$tag) {
  Stop-Gateway
  $env:AGX_UPSTREAM = "http://127.0.0.1:18555"
  $out = Join-Path $root ("gateway-" + $tag + ".out.log")
  $err = Join-Path $root ("gateway-" + $tag + ".err.log")
  Start-Process -FilePath $py -ArgumentList @("-m", "gateway", "--config", "configs\gateway.yaml", "--port", "7070") -RedirectStandardOutput $out -RedirectStandardError $err -WindowStyle Hidden | Out-Null
  for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Seconds 2
    if ((curl.exe -s -o NUL -w "%{http_code}" -m 3 http://127.0.0.1:7070/readyz) -eq "200") { break }
  }
  $payload = '{"model":"qwen4-35b-a3b-iq2xxs","messages":[{"role":"user","content":"ping"}],"max_tokens":8,"stream":false}'
  $probe = Join-Path $root "selftest.json"
  Set-Content -Path $probe -Value $payload -Encoding UTF8
  $reply = curl.exe -s -m 60 -X POST http://127.0.0.1:7070/v1/chat/completions -H "Content-Type: application/json" --data-binary ("@" + $probe)
  if ($reply -like '*"choices"*') {
    Log ("gateway {0} self-test OK" -f $tag)
    return $true
  }
  Log ("gateway {0} self-test FAILED; reply={1}" -f $tag, ($reply -join " "))
  if (Test-Path $err) { Get-Content $err -Tail 20 | Tee-Object -FilePath $log -Append | Out-Host }
  return $false
}

function Invoke-Run($label, [string]$url, [string]$engineCfg, [string]$suite, [string]$seeds, [string]$out, [string]$experiment) {
  $runArgs = @("-u", "-m", "eval_harness.cli", "run", "--base-url", $url, "--arm", "gateway",
               "--engine", $engineCfg, "--suite", $suite, "--seeds", $seeds,
               "--max-tokens", "1024", "--experiment", $experiment, "--out", $out)
  if ($engineCfg -like "*iq2xxs*") { $runArgs += @("--model", "qwen4-35b-a3b-iq2xxs") } else { $runArgs += @("--model", "qwen4-35b-a3b-iq4xs") }
  Log ("RUN " + $label)
  & $py @runArgs 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
  Log ("{0} exit={1}" -f $label, $LASTEXITCODE)
}

Log "===== gateway arms rerun ====="

$offCfg = "configs\engine\llama-iq2xxs-fullvram-off.yaml"
$base = "configs\engine\llama-iq2xxs-fullvram.yaml"

Log "phase off-gateway"
if (Start-Engine $offCfg) {
  if (Start-Gateway "off") {
    Invoke-Run "off-gateway" "http://127.0.0.1:7070" $offCfg "data_trap" "1" (Join-Path $root "off-gateway") "A-off"
  } else { Log "SKIP off-gateway" }
  Stop-Gateway
  Stop-Engine $offCfg
}

Log "phase seeds-gateway"
if (Start-Engine $base) {
  if (Start-Gateway "seeds") {
    Invoke-Run "seeds-gateway" "http://127.0.0.1:7070" $base "data_trap" "2,3" (Join-Path $root "seeds-gateway") "A-seeds"
  } else { Log "SKIP seeds-gateway" }
  Stop-Gateway
  Stop-Engine $base
}

Log "phase cr-gateway"
if (Start-Engine $base) {
  if (Start-Gateway "cr") {
    Invoke-Run "cr-gateway" "http://127.0.0.1:7070" $base "code_repair" "1" (Join-Path $root "cr-gateway") "A-cr"
  } else { Log "SKIP cr-gateway" }
  Stop-Gateway
  Stop-Engine $base
}

Log "summarize"
& $py (Join-Path $repo "scripts\_summarize_missing.py") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
Log "===== gateway rerun done ====="
