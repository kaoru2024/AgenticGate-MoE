$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing\expC"
$log = Join-Path $root "expc-v2.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }
if ((curl.exe -s -o NUL -w "%{http_code}" -m 2 http://127.0.0.1:9105/metrics) -ne "200") {
  Start-Process -FilePath $py -ArgumentList @("-m","host_exporter","--port","9105") -WindowStyle Hidden | Out-Null
  Start-Sleep -Seconds 3
}
$arms = @(
  @{ cfg="configs\engine\expc\iq4xs-16k-lazyon.yaml";   label="iq4xs-16k-lazyOn";   target="14000" },
  @{ cfg="configs\engine\expc\iq4xs-16k-lazyoff.yaml";  label="iq4xs-16k-lazyOff";  target="14000" },
  @{ cfg="configs\engine\expc\iq4xs-32k-lazyon.yaml";   label="iq4xs-32k-lazyOn";   target="29000" },
  @{ cfg="configs\engine\expc\iq4xs-32k-lazyoff.yaml";  label="iq4xs-32k-lazyOff";  target="29000" },
  @{ cfg="configs\engine\expc\iq4xs-64k-lazyon.yaml";   label="iq4xs-64k-lazyOn";   target="58000" },
  @{ cfg="configs\engine\expc\iq4xs-64k-lazyoff.yaml";  label="iq4xs-64k-lazyOff";  target="58000" },
  @{ cfg="configs\engine\expc\iq4xs-128k-lazyon.yaml";  label="iq4xs-128k-lazyOn";  target="58000" }
)
foreach ($arm in $arms) {
  Log ("arm " + $arm.label)
  & $py -m eval_harness.cli engine start --config $arm.cfg 2>&1 | Select-Object -Last 2 | Tee-Object -FilePath $log -Append | Out-Host
  if ((curl.exe -s -o NUL -w "%{http_code}" -m 5 http://127.0.0.1:18555/health) -ne "200") {
    Log ("engine failed " + $arm.label); & $py -m eval_harness.cli engine stop --config $arm.cfg 2>&1 | Out-Null; continue
  }
  & $py scripts\bench_context.py --base-url http://127.0.0.1:18555 --model qwen4-35b-a3b-iq4xs --engine llama.cpp --label $arm.label --targets $arm.target --reps 2 --out (Join-Path $root "bench2.csv") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
  & $py -m eval_harness.cli engine stop --config $arm.cfg 2>&1 | Select-Object -Last 1 | Out-Null
  Start-Sleep -Seconds 8
}
Log "===== expC v2 done ====="
