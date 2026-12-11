$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing\C"
New-Item -ItemType Directory -Force -Path $root | Out-Null
$log = Join-Path $root "experiment-c.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }

Log "===== experiment C: mmap/SSD vs resident RAM ====="

# host exporter for pgmajfault/cached during the runs
$exporter = Start-Process -FilePath $py -ArgumentList @("-m", "host_exporter", "--port", "9105") -PassThru -WindowStyle Hidden
Start-Sleep -Seconds 3
$hostMetrics = curl.exe -s -m 5 http://127.0.0.1:9105/metrics
if ($hostMetrics -notlike "*agx_host_mem_cached_bytes*") { Log "host exporter not ready" } else { Log "host exporter ready" }

$configs = @(
  @{ name = "lazy-ssd"; cfg = "configs\engine\llama-iq4xs-lazy-ssd.yaml" },
  @{ name = "resident-ram"; cfg = "configs\engine\llama-iq4xs-resident-ram.yaml" }
)
foreach ($item in $configs) {
  Log ("engine " + $item.name)
  & $py -m eval_harness.cli engine start --config $item.cfg 2>&1 | Select-Object -Last 2 | Tee-Object -FilePath $log -Append | Out-Host
  if ((curl.exe -s -o NUL -w "%{http_code}" -m 5 http://127.0.0.1:18555/health) -ne "200") {
    Log ("engine failed " + $item.name)
    continue
  }
  $before = curl.exe -s -m 5 http://127.0.0.1:9105/metrics
  $out = Join-Path $root $item.name
  & $py -u -m eval_harness.cli run --base-url http://127.0.0.1:18555 --arm baseline --engine $item.cfg --task DT-001 --seeds 1 --limit 1 --max-tokens 512 --model qwen4-35b-a3b-iq4xs --experiment ("C-" + $item.name) --out $out 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
  $after = curl.exe -s -m 5 http://127.0.0.1:9105/metrics
  $engineMetrics = curl.exe -s -m 5 http://127.0.0.1:18555/metrics
  Set-Content -Path (Join-Path $root ($item.name + "-host-before.txt")) -Value $before -Encoding UTF8
  Set-Content -Path (Join-Path $root ($item.name + "-host-after.txt")) -Value $after -Encoding UTF8
  Set-Content -Path (Join-Path $root ($item.name + "-engine-metrics.txt")) -Value $engineMetrics -Encoding UTF8
  & $py -m eval_harness.cli engine stop --config $item.cfg 2>&1 | Select-Object -Last 1 | Tee-Object -FilePath $log -Append | Out-Host
  Start-Sleep -Seconds 8
}

if ($exporter -and -not $exporter.HasExited) { Stop-Process -Id $exporter.Id -Force -ErrorAction SilentlyContinue }
Log "===== experiment C done ====="
