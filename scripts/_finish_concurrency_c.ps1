$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing"
$log = Join-Path $root "concurrency-c.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }

function Start-Engine([string]$cfg) {
  for ($a=1; $a -le 3; $a++) {
    & $py -m eval_harness.cli engine start --config $cfg 2>&1 | Select-Object -Last 2 | Tee-Object -FilePath $log -Append | Out-Host
    if ($LASTEXITCODE -eq 0 -and ((curl.exe -s -o NUL -w "%{http_code}" -m 5 http://127.0.0.1:18555/health) -eq "200")) { return $true }
    & $py -m eval_harness.cli engine stop --config $cfg 2>&1 | Select-Object -Last 1 | Out-Null
    Start-Sleep -Seconds 15
  }
  return $false
}

Log "===== concurrency cc=2/4 ====="
foreach ($item in @(@{n=2;cfg="configs\engine\llama-iq2xxs-parallel2.yaml"}, @{n=4;cfg="configs\engine\llama-iq2xxs-parallel4.yaml"})) {
  if (Start-Engine $item.cfg) {
    $grpoArgs = @("-u","-m","eval_harness.cli","grpo","--base-url","http://127.0.0.1:18555","--arm","baseline",
                  "--engine",$item.cfg,"--task","DT-001","--group-size","4","--seeds","2",
                  "--model","qwen4-35b-a3b-iq2xxs","--experiment",("B-grp-cc{0}" -f $item.n),"--out",(Join-Path $root ("B-grp-cc{0}" -f $item.n)))
    Log ("GRPO cc{0}" -f $item.n)
    & $py @grpoArgs 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
    & $py -m eval_harness.cli engine stop --config $item.cfg 2>&1 | Select-Object -Last 1 | Out-Null
    Start-Sleep -Seconds 8
  }
}

Log "===== experiment C ====="
$exporter = Start-Process -FilePath $py -ArgumentList @("-m","host_exporter","--port","9105") -PassThru -WindowStyle Hidden
Start-Sleep -Seconds 3
$croot = Join-Path $root "C"
New-Item -ItemType Directory -Force -Path $croot | Out-Null
foreach ($item in @(@{name="lazy-ssd";cfg="configs\engine\llama-iq4xs-lazy-ssd.yaml"}, @{name="resident-ram";cfg="configs\engine\llama-iq4xs-resident-ram.yaml"})) {
  if (Start-Engine $item.cfg) {
    $before = curl.exe -s -m 5 http://127.0.0.1:9105/metrics
    & $py -u -m eval_harness.cli run --base-url http://127.0.0.1:18555 --arm baseline --engine $item.cfg --task DT-001 --seeds 1 --limit 1 --max-tokens 512 --model qwen4-35b-a3b-iq4xs --experiment ("C-" + $item.name) --out (Join-Path $croot $item.name) 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
    $after = curl.exe -s -m 5 http://127.0.0.1:9105/metrics
    Set-Content -Path (Join-Path $croot ($item.name + "-host-before.txt")) -Value $before -Encoding UTF8
    Set-Content -Path (Join-Path $croot ($item.name + "-host-after.txt")) -Value $after -Encoding UTF8
    Set-Content -Path (Join-Path $croot ($item.name + "-engine-metrics.txt")) -Value (curl.exe -s -m 5 http://127.0.0.1:18555/metrics) -Encoding UTF8
    & $py -m eval_harness.cli engine stop --config $item.cfg 2>&1 | Select-Object -Last 1 | Out-Null
    Start-Sleep -Seconds 8
  }
}
if ($exporter -and -not $exporter.HasExited) { Stop-Process -Id $exporter.Id -Force -ErrorAction SilentlyContinue }
& $py (Join-Path $repo "scripts\_summarize_missing.py") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
Log "===== concurrency + C done ====="
