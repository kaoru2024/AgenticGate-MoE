$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing\expC"
New-Item -ItemType Directory -Force -Path $root | Out-Null
$log = Join-Path $root "expc.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }

if ((curl.exe -s -o NUL -w "%{http_code}" -m 2 http://127.0.0.1:9105/metrics) -ne "200") {
  Start-Process -FilePath $py -ArgumentList @("-m","host_exporter","--port","9105") -WindowStyle Hidden | Out-Null
  Start-Sleep -Seconds 3
}

$arms = @(
  @{ cfg = "configs\engine\expc\iq4xs-16k-lazyon.yaml";  label = "iq4xs-16k-lazyOn";  targets = "14000" },
  @{ cfg = "configs\engine\expc\iq4xs-16k-lazyoff.yaml"; label = "iq4xs-16k-lazyOff"; targets = "14000" },
  @{ cfg = "configs\engine\expc\iq4xs-32k-lazyon.yaml";  label = "iq4xs-32k-lazyOn";  targets = "14000,29000" },
  @{ cfg = "configs\engine\expc\iq4xs-32k-lazyoff.yaml"; label = "iq4xs-32k-lazyOff"; targets = "14000,29000" },
  @{ cfg = "configs\engine\expc\iq4xs-64k-lazyon.yaml";  label = "iq4xs-64k-lazyOn";  targets = "29000,58000" },
  @{ cfg = "configs\engine\expc\iq4xs-64k-lazyoff.yaml"; label = "iq4xs-64k-lazyOff"; targets = "29000,58000" },
  @{ cfg = "configs\engine\expc\iq4xs-128k-lazyon.yaml"; label = "iq4xs-128k-lazyOn"; targets = "58000" },
  @{ cfg = "configs\engine\expc\iq4xs-128k-lazyoff.yaml";label = "iq4xs-128k-lazyOff";targets = "58000" }
)

foreach ($arm in $arms) {
  Log ("arm " + $arm.label)
  & $py -m eval_harness.cli engine start --config $arm.cfg 2>&1 | Select-Object -Last 2 | Tee-Object -FilePath $log -Append | Out-Host
  if ((curl.exe -s -o NUL -w "%{http_code}" -m 5 http://127.0.0.1:18555/health) -ne "200") {
    Log ("engine failed " + $arm.label)
    & $py -m eval_harness.cli engine stop --config $arm.cfg 2>&1 | Out-Null
    continue
  }
  $csv = Join-Path $root ("host-" + $arm.label + ".csv")
  Remove-Item $csv -ErrorAction SilentlyContinue
  $sampler = Start-Process -FilePath "powershell.exe" -ArgumentList @("-NoProfile","-ExecutionPolicy","Bypass","-File",(Join-Path $repo "scripts\_host_sampler.ps1"),"-OutFile",$csv,"-Seconds","900") -PassThru -WindowStyle Hidden
  & $py scripts\bench_context.py --base-url http://127.0.0.1:18555 --model qwen4-35b-a3b-iq4xs --engine llama.cpp --label $arm.label --targets $arm.targets --reps 2 --out (Join-Path $root "bench.csv") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
  if ($sampler -and -not $sampler.HasExited) { Stop-Process -Id $sampler.Id -Force -ErrorAction SilentlyContinue }
  & $py -m eval_harness.cli engine stop --config $arm.cfg 2>&1 | Select-Object -Last 1 | Out-Null
  Start-Sleep -Seconds 8
}
& $py (Join-Path $repo "scripts\_summarize_missing.py") 2>&1 | Out-Null
Log "===== expC llama arms done ====="
