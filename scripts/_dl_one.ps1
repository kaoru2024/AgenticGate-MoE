param(
  [Parameter(Mandatory = $true)][string]$Url,
  [Parameter(Mandatory = $true)][string]$Dest,
  [Parameter(Mandatory = $true)][long]$ExpectedBytes
)
$ErrorActionPreference = "Continue"
$dir = Split-Path -Parent $Dest
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$log = "$Dest.download.log"
function Log($m) { "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m | Tee-Object -FilePath $log -Append | Out-Host }

for ($attempt = 1; $attempt -le 60; $attempt++) {
  $have = 0
  if (Test-Path $Dest) { $have = (Get-Item $Dest).Length }
  if ($have -ge $ExpectedBytes) { Log ("DONE {0} {1} bytes" -f $Dest, $have); exit 0 }
  Log ("ATTEMPT {0} resume from {1} bytes" -f $attempt, $have)
  & curl.exe -L --fail --retry 5 --retry-delay 3 --retry-all-errors --connect-timeout 30 --speed-time 120 --speed-limit 10240 -C - -o $Dest $Url 2>&1 | Out-Host
  Start-Sleep -Seconds 5
}
Log "GAVE UP"
exit 1
