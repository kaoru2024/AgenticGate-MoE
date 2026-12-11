$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing\expC"
$log = Join-Path $root "expc-strata.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }

function Stop-Strata { strata launch --stop 2>&1 | Select-Object -Last 1 | Out-Null; Start-Sleep -Seconds 4 }

foreach ($arm in @(
  @{ ctx = "16k"; target = "14000" },
  @{ ctx = "32k"; target = "29000" },
  @{ ctx = "64k"; target = "58000" }
)) {
  Log ("strata arm " + $arm.ctx)
  Stop-Strata
  & strata launch --model compact --family qwen4-35b-a3b --context $arm.ctx --vision off --tune skip --access local --port 18777 --no-tui --yes 2>&1 | Select-Object -Last 2 | Tee-Object -FilePath $log -Append | Out-Host
  $ready = $false
  for ($i=0; $i -lt 90; $i++) { Start-Sleep -Seconds 4; if ((curl.exe -s -o NUL -w "%{http_code}" -m 3 http://127.0.0.1:18777/v1/models) -eq "200") { $ready = $true; break } }
  Log ("strata ready=" + $ready)
  if (-not $ready) { continue }
  & $py scripts\bench_context.py --base-url http://127.0.0.1:18777 --model qwen4-35b-a3b-compact --engine strata --label ("strata-compact-" + $arm.ctx) --targets $arm.target --reps 2 --out (Join-Path $root "bench-strata.csv") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
  Stop-Strata
}
Log "===== expC strata arms done ====="
