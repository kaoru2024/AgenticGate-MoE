$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing"
$log = Join-Path $root "resume-batch.log"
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
  $reply = curl.exe -s -m 60 -X POST http://127.0.0.1:7070/v1/chat/completions -H "Content-Type: application/json" --data-binary "@$root\selftest.json"
  if ($reply -like '*"choices"*') { Log ("gateway {0} OK" -f $tag); return $true }
  Log ("gateway {0} FAILED" -f $tag); return $false
}
function Start-Engine([string]$cfg) {
  for ($a = 1; $a -le 3; $a++) {
    & $py -m eval_harness.cli engine start --config $cfg 2>&1 | Select-Object -Last 2 | Tee-Object -FilePath $log -Append | Out-Host
    if ($LASTEXITCODE -eq 0 -and ((curl.exe -s -o NUL -w "%{http_code}" -m 5 http://127.0.0.1:18555/health) -eq "200")) { Log ("engine ready " + $cfg); return $true }
    & $py -m eval_harness.cli engine stop --config $cfg 2>&1 | Select-Object -Last 1 | Out-Null
    Start-Sleep -Seconds 20
  }
  Log ("engine FAILED " + $cfg); return $false
}
function Invoke-Run($label, [string]$suite, [string]$out, [string]$experiment, [string]$effort = "") {
  $runArgs = @("-u","-m","eval_harness.cli","run","--base-url","http://127.0.0.1:7070","--arm","gateway",
               "--engine","configs\engine\llama-iq2xxs-fullvram.yaml","--suite",$suite,"--seeds","1",
               "--max-tokens","1024","--model","qwen4-35b-a3b-iq2xxs","--experiment",$experiment,"--out",$out)
  if ($effort -ne "") { $runArgs += @("--reasoning-effort", $effort) }
  Log ("RUN " + $label)
  & $py @runArgs 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
  Log ("{0} exit={1}" -f $label, $LASTEXITCODE)
}
function Invoke-Grpo($label, [string]$cfg, [string]$out, [string]$experiment, [int]$groups) {
  $grpoArgs = @("-u","-m","eval_harness.cli","grpo","--base-url","http://127.0.0.1:18555","--arm","baseline",
                "--engine",$cfg,"--task","DT-001","--group-size","4","--seeds","$groups",
                "--model","qwen4-35b-a3b-iq2xxs","--experiment",$experiment,"--out",$out)
  Log ("GRPO " + $label)
  & $py @grpoArgs 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
  Log ("{0} exit={1}" -f $label, $LASTEXITCODE)
}

Log "===== resume batch ====="
if (Start-Engine "configs\engine\llama-iq2xxs-fullvram.yaml") {
  if (Start-Gateway "resume") {
    Invoke-Run "off-gw-resume" "data_trap" (Join-Path $root "off-gw-resume") "A-off-final" "off"
    Invoke-Run "cr-gw-resume" "code_repair" (Join-Path $root "cr-gw-resume") "A-cr-final"
  }
  Stop-Gateway
  & $py -m eval_harness.cli engine stop --config "configs\engine\llama-iq2xxs-fullvram.yaml" 2>&1 | Select-Object -Last 1 | Out-Null
  Start-Sleep -Seconds 6
}
foreach ($item in @(@{n=2;cfg="configs\engine\llama-iq2xxs-parallel2.yaml"}, @{n=4;cfg="configs\engine\llama-iq2xxs-parallel4.yaml"})) {
  if (Start-Engine $item.cfg) {
    Invoke-Grpo ("grpo-cc{0}" -f $item.n) $item.cfg (Join-Path $root ("B-grp-cc{0}" -f $item.n)) ("B-grp-cc{0}" -f $item.n) 2
    & $py -m eval_harness.cli engine stop --config $item.cfg 2>&1 | Select-Object -Last 1 | Out-Null
    Start-Sleep -Seconds 6
  }
}
& $py (Join-Path $repo "scripts\_summarize_missing.py") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
Log "===== resume batch done ====="
