$ErrorActionPreference = "Continue"
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$py = Join-Path $repo ".venv\Scripts\python.exe"
$root = Join-Path $repo "results\missing"
New-Item -ItemType Directory -Force -Path $root | Out-Null
$log = Join-Path $root "batch.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }

function Stop-Gateway {
  Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -like "*-m gateway*--port 7070*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
  Start-Sleep -Seconds 2
}

function Start-Gateway {
  Stop-Gateway
  $env:AGX_UPSTREAM = "http://127.0.0.1:18555"
  $proc = Start-Process -FilePath $py -ArgumentList @("-m", "gateway", "--config", "configs\gateway.yaml", "--port", "7070") -PassThru -WindowStyle Hidden
  for ($i = 0; $i -lt 40; $i++) {
    Start-Sleep -Seconds 2
    if ((curl.exe -s -o NUL -w "%{http_code}" -m 3 http://127.0.0.1:7070/readyz) -eq "200") { Log "gateway ready"; return $true }
  }
  Log "gateway NOT ready"
  return $false
}

function Start-Engine([string]$cfg) {
  for ($attempt = 1; $attempt -le 3; $attempt++) {
    Log ("engine start {0} (attempt {1})" -f $cfg, $attempt)
    & $py -m eval_harness.cli engine start --config $cfg 2>&1 | Select-Object -Last 3 | Tee-Object -FilePath $log -Append | Out-Host
    if ($LASTEXITCODE -eq 0) {
      if ((curl.exe -s -o NUL -w "%{http_code}" -m 5 http://127.0.0.1:18555/health) -eq "200") { Log "engine ready"; return $true }
    }
    & $py -m eval_harness.cli engine stop --config $cfg 2>&1 | Select-Object -Last 1 | Out-Null
    Start-Sleep -Seconds 20
  }
  Log "engine FAILED: $cfg"
  return $false
}

function Stop-Engine([string]$cfg) {
  & $py -m eval_harness.cli engine stop --config $cfg 2>&1 | Select-Object -Last 1 | Tee-Object -FilePath $log -Append | Out-Host
  Start-Sleep -Seconds 5
}

function Invoke-Run($label, [string]$url, [string]$arm, [string]$engineCfg, [string]$suite, [string]$seeds, [string]$out, [string]$experiment, [int]$limit = 0) {
  $runArgs = @("-u", "-m", "eval_harness.cli", "run", "--base-url", $url, "--arm", $arm,
               "--engine", $engineCfg, "--suite", $suite, "--seeds", $seeds,
               "--max-tokens", "1024", "--experiment", $experiment, "--out", $out)
  if ($limit -gt 0) { $runArgs += @("--limit", "$limit") }
  if ($engineCfg -like "*iq2xxs*") { $runArgs += @("--model", "qwen4-35b-a3b-iq2xxs") } else { $runArgs += @("--model", "qwen4-35b-a3b-iq4xs") }
  Log ("RUN {0}" -f $label)
  & $py @runArgs 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
  Log ("{0} exit={1}" -f $label, $LASTEXITCODE)
}

Log "===== missing-experiments batch start ====="

# ---------------------------------------------------------------- phase 0: dsh replay
Log "phase 0: replay the finished PagedFlashKV dsh session"
if ($env:AGX_DSH_SESSION) {
  & $py -u -m eval_harness.cli replay dsh --path $env:AGX_DSH_SESSION --out (Join-Path $root "dsh-replay") 2>&1 | Select-Object -Last 8 | Tee-Object -FilePath $log -Append | Out-Host
} else {
  Log "phase 0 skipped: set AGX_DSH_SESSION to a dsh session path"
}

# ---------------------------------------------------------------- phase 1: reasoning off arm (highest value)
$offCfg = "configs\engine\llama-iq2xxs-fullvram-off.yaml"
if (Start-Engine $offCfg) {
  Invoke-Run "off-baseline" "http://127.0.0.1:18555" "baseline" $offCfg "data_trap" "1" (Join-Path $root "off-baseline") "A-off"
  if (Start-Gateway) {
    Invoke-Run "off-gateway" "http://127.0.0.1:7070" "gateway" $offCfg "data_trap" "1" (Join-Path $root "off-gateway") "A-off"
    Stop-Gateway
  }
  Stop-Engine $offCfg
}

# ---------------------------------------------------------------- phase 2: seeds 2-3, data traps
$base = "configs\engine\llama-iq2xxs-fullvram.yaml"
if (Start-Engine $base) {
  if (Start-Gateway) {
    Invoke-Run "seeds-baseline" "http://127.0.0.1:18555" "baseline" $base "data_trap" "2,3" (Join-Path $root "seeds-baseline") "A-seeds"
    Invoke-Run "seeds-gateway" "http://127.0.0.1:7070" "gateway" $base "data_trap" "2,3" (Join-Path $root "seeds-gateway") "A-seeds"
    Stop-Gateway
  }
  Stop-Engine $base
}

# ---------------------------------------------------------------- phase 3: concurrency cc=2,4 (IQ2)
function Ensure-ParallelConfig([int]$n) {
  $dst = "configs\engine\llama-iq2xxs-parallel$n.yaml"
  if (Test-Path $dst) { return $dst }
  $text = Get-Content "configs\engine\llama-iq2xxs-fullvram.yaml" -Raw
  $text = $text -replace "id: llama-iq2xxs-fullvram", ("id: llama-iq2xxs-parallel{0}" -f $n)
  $pattern = "(--parallel\s*\r?\n\s*)" + '"1"'
  $replacement = '$1"' + $n + '"'
  $text = $text -replace $pattern, $replacement
  Set-Content -Path $dst -Value $text -NoNewline -Encoding UTF8
  Log ("created " + $dst)
  return $dst
}

foreach ($n in @(2, 4)) {
  $cfg = Ensure-ParallelConfig $n
  if (Start-Engine $cfg) {
    Invoke-Run ("cc{0}-baseline" -f $n) "http://127.0.0.1:18555" "baseline" $cfg "data_trap" "1" (Join-Path $root ("cc{0}-baseline" -f $n)) ("B-cc{0}" -f $n) 10
    Stop-Engine $cfg
  }
}

# ---------------------------------------------------------------- phase 4: code-repair suite (slow, last)
if (Start-Engine $base) {
  if (Start-Gateway) {
    Invoke-Run "cr-baseline" "http://127.0.0.1:18555" "baseline" $base "code_repair" "1" (Join-Path $root "cr-baseline") "A-cr"
    Invoke-Run "cr-gateway" "http://127.0.0.1:7070" "gateway" $base "code_repair" "1" (Join-Path $root "cr-gateway") "A-cr"
    Stop-Gateway
  }
  Stop-Engine $base
}

Log "phase 5: summarize"
& $py (Join-Path $repo "scripts\_summarize_missing.py") 2>&1 | Tee-Object -FilePath $log -Append | Out-Host

Log "===== missing-experiments batch done ====="
