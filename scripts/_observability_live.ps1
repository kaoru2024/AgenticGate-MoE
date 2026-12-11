$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing\observability"
New-Item -ItemType Directory -Force -Path $root | Out-Null
$log = Join-Path $root "observability.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }

Log "===== observability live pass ====="
docker compose -f deploy/compose/docker-compose.yml --env-file deploy/compose/.env.example up -d prometheus grafana 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
for ($i=0; $i -lt 60; $i++) { Start-Sleep -Seconds 3; if ((curl.exe -s -o NUL -w "%{http_code}" -m 3 http://127.0.0.1:9090/-/ready) -eq "200") { Log "prometheus ready"; break } }

$exporter = Start-Process -FilePath $py -ArgumentList @("-m","host_exporter","--port","9105") -PassThru -WindowStyle Hidden
Start-Sleep -Seconds 4
& $py -m eval_harness.cli engine start --config configs/engine/llama-iq2xxs-fullvram.yaml 2>&1 | Select-Object -Last 2 | Tee-Object -FilePath $log -Append | Out-Host
Start-Sleep -Seconds 5

Log "short agent run while metrics scrape"
& $py -u -m eval_harness.cli run --base-url http://127.0.0.1:18555 --arm baseline --engine configs/engine/llama-iq2xxs-fullvram.yaml --suite data_trap --limit 2 --seeds 1 --max-tokens 768 --model qwen4-35b-a3b-iq2xxs --experiment O-live --out (Join-Path $root "run") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host

Start-Sleep -Seconds 20
foreach ($query in @('up','llamacpp:tokens_predicted_total','llamacpp:prompt_tokens_total','agx_host_mem_cached_bytes','agx_host_mem_available_bytes','agx_host_pgmajfault_total')) {
  $uri = "http://127.0.0.1:9090/api/v1/query?query=" + [uri]::EscapeDataString($query)
  $res = curl.exe -s -m 5 $uri
  Set-Content -Path (Join-Path $root ("query-" + ($query -replace '[^A-Za-z0-9]','_') + ".json")) -Value $res -Encoding UTF8
  Log ("query " + $query + " -> " + ($res.Substring(0, [Math]::Min(160, $res.Length))))
}

& $py -m eval_harness.cli engine stop --config configs/engine/llama-iq2xxs-fullvram.yaml 2>&1 | Select-Object -Last 1 | Out-Null
if ($exporter -and -not $exporter.HasExited) { Stop-Process -Id $exporter.Id -Force -ErrorAction SilentlyContinue }
docker compose -f deploy/compose/docker-compose.yml --env-file deploy/compose/.env.example stop prometheus grafana 2>&1 | Out-Null
Log "===== observability live done ====="
