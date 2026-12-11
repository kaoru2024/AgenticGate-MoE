$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing"
$log = Join-Path $root "a25-mtp.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }
function Stop-Engine([string]$cfg) { & $py -m eval_harness.cli engine stop --config $cfg 2>&1 | Select-Object -Last 1 | Out-Null; Start-Sleep -Seconds 6 }

Log "===== A-25 effort grid + MTP arm ====="
Stop-Engine "configs\engine\llama-iq2xxs-fullvram-mtp.yaml"
& $py -m eval_harness.cli engine start --config configs\engine\llama-iq2xxs-fullvram.yaml 2>&1 | Select-Object -Last 2 | Tee-Object -FilePath $log -Append | Out-Host
if ((curl.exe -s -o NUL -w "%{http_code}" -m 5 http://127.0.0.1:18555/health) -ne "200") { Log "base engine failed"; exit 1 }
foreach ($effort in @("off","low","high","xhigh")) {
  Log ("base arm " + $effort)
  & $py -u -m eval_harness.cli run --base-url http://127.0.0.1:18555 --arm baseline --engine configs\engine\llama-iq2xxs-fullvram.yaml --suite code_repair --seeds 1 --max-tokens 1024 --reasoning-effort $effort --model qwen4-35b-a3b-iq2xxs --experiment ("A-25-" + $effort) --out (Join-Path $root ("a25-" + $effort)) 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
}
Stop-Engine "configs\engine\llama-iq2xxs-fullvram.yaml"
& $py -m eval_harness.cli engine start --config configs\engine\llama-iq2xxs-fullvram-mtp.yaml 2>&1 | Select-Object -Last 2 | Tee-Object -FilePath $log -Append | Out-Host
if ((curl.exe -s -o NUL -w "%{http_code}" -m 5 http://127.0.0.1:18555/health) -eq "200") {
  Log "mtp arm off"
  & $py -u -m eval_harness.cli run --base-url http://127.0.0.1:18555 --arm baseline --engine configs\engine\llama-iq2xxs-fullvram-mtp.yaml --suite code_repair --seeds 1 --max-tokens 1024 --reasoning-effort off --model qwen4-35b-a3b-iq2xxs --experiment "A-25-mtp-off" --out (Join-Path $root "a25-mtp-off") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
} else { Log "mtp engine failed" }
Stop-Engine "configs\engine\llama-iq2xxs-fullvram-mtp.yaml"
Log "===== A-25 + MTP done ====="
