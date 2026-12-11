param(
  [string]$SessionFile = $env:AGX_DSH_SESSION,
  [int]$QuietMinutes = 8,
  [int]$PollSeconds = 60
)
$ErrorActionPreference = "Continue"
if (-not $SessionFile) { throw "Pass -SessionFile or set AGX_DSH_SESSION (path to a dsh session .jsonl.zstd)." }
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
$outDir = Join-Path $repo "results\missing"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null
$log = Join-Path $outDir "wait.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }

Log ("watching {0} (quiet >= {1} min)" -f $SessionFile, $QuietMinutes)
$lastSize = -1
$lastChange = Get-Date
$started = Get-Date
$lastHeartbeat = Get-Date
while ($true) {
  if (-not (Test-Path $SessionFile)) {
    Log "session file not found; waiting"
    Start-Sleep -Seconds $PollSeconds
    continue
  }
  $file = Get-Item $SessionFile
  if ($file.Length -ne $lastSize) {
    $lastSize = $file.Length
    $lastChange = Get-Date
  }
  $quiet = ((Get-Date) - $lastChange).TotalMinutes
  if ($quiet -ge $QuietMinutes) {
    Log ("session quiet for {0:N1} min (size {1}); starting batch" -f $quiet, $lastSize)
    break
  }
  if (((Get-Date) - $lastHeartbeat).TotalMinutes -ge 10) {
    $lastHeartbeat = Get-Date
    Log ("still active: size {0}, quiet {1:N1} min" -f $file.Length, $quiet)
  }
  Start-Sleep -Seconds $PollSeconds
}

Log "launching missing-experiments batch"
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repo "scripts\_run_missing_batch.ps1")
Log ("batch exit=" + $LASTEXITCODE)
Set-Content -Path (Join-Path $outDir "COMPLETE.txt") -Value ("finished " + (Get-Date -Format "s")) -Encoding UTF8
Log "watcher done"
