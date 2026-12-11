param(
  [Parameter(Mandatory = $true)][string]$Include,
  [Parameter(Mandatory = $true)][string]$LocalDir
)
$ErrorActionPreference = "Continue"
$env:HF_HUB_DISABLE_XET = "1"
$env:HF_ENDPOINT = "https://hf-mirror.com"
$hf = (Join-Path $PSScriptRoot "..\.venv\Scripts\hf.exe")
New-Item -ItemType Directory -Force -Path $LocalDir | Out-Null
$log = Join-Path $LocalDir ("hf-" + ($Include -replace '[^A-Za-z0-9]', '_') + ".log")
for ($attempt = 1; $attempt -le 30; $attempt++) {
  "[{0}] attempt {1}: {2}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $attempt, $Include | Tee-Object -FilePath $log -Append | Out-Host
  & $hf download unsloth/Qwen4-35B-A3B-GGUF --include $Include --local-dir $LocalDir --max-workers 4 2>&1 | Tee-Object -FilePath $log -Append | Out-Host
  if ($LASTEXITCODE -eq 0) { "[{0}] OK {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Include | Tee-Object -FilePath $log -Append | Out-Host; exit 0 }
  Start-Sleep -Seconds 10
}
exit 1
