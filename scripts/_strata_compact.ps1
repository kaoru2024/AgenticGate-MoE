$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing"
$log = Join-Path $root "strata-compact.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }
Log "===== Strata Qwen4 Compact run ====="
& $py -u -m eval_harness.cli run --base-url http://127.0.0.1:18777 --arm baseline --task DT-001 --task DT-002 --seeds 1 --max-tokens 1024 --model qwen4-35b-a3b-compact --experiment S-compact --out (Join-Path $root "strata-compact") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
Log ("exit=" + $LASTEXITCODE)
Log "===== done ====="
