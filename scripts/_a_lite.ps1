$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing"
$log = Join-Path $root "a-lite.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }
Log "===== A-lite: effort grid on 10 code-repair tasks ====="
& $py -m eval_harness.cli engine start --config configs\engine\llama-iq2xxs-fullvram.yaml 2>&1 | Select-Object -Last 2 | Tee-Object -FilePath $log -Append | Out-Host
if ((curl.exe -s -o NUL -w "%{http_code}" -m 5 http://127.0.0.1:18555/health) -ne "200") { Log "engine failed"; exit 1 }
foreach ($effort in @("off","low","high","xhigh")) {
  Log ("arm " + $effort)
  & $py -u -m eval_harness.cli run --base-url http://127.0.0.1:18555 --arm baseline --engine configs\engine\llama-iq2xxs-fullvram.yaml --suite code_repair --limit 10 --seeds 1 --max-tokens 1024 --reasoning-effort $effort --model qwen4-35b-a3b-iq2xxs --experiment ("A-lite-" + $effort) --out (Join-Path $root ("a-lite-" + $effort)) 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
}
& $py -m eval_harness.cli engine stop --config configs\engine\llama-iq2xxs-fullvram.yaml 2>&1 | Select-Object -Last 1 | Out-Null
Log "===== A-lite done ====="
