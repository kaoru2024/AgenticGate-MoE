param(
  [string]$Root = $(if ($env:AGX_MODEL_ROOT) { $env:AGX_MODEL_ROOT } else { Join-Path (Split-Path -Parent $PSScriptRoot) "models" }),
  [string]$Endpoint = "https://hf-mirror.com"
)
$ErrorActionPreference = "Continue"
$env:HF_ENDPOINT = $Endpoint
$hf = Join-Path $PSScriptRoot "..\.venv\Scripts\hf.exe"
New-Item -ItemType Directory -Force -Path $Root | Out-Null
$log = Join-Path $Root "download.log"

function Log($m) { $line = "[{0}] {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $m; $line | Tee-Object -FilePath $log -Append }

$jobs = @(
  @{ Repo = "unsloth/Qwen3-1.7B-GGUF"; Include = "Q4_K_M/*"; Dir = Join-Path $Root "smoke" },
  @{ Repo = "Qwen/Qwen3-8B-AWQ"; Include = "*"; Dir = Join-Path $Root "qwen3-8b-awq" },
  @{ Repo = "unsloth/Qwen4-35B-A3B-GGUF"; Include = "UD-IQ4_XS/*"; Dir = Join-Path $Root "qwen4-35b-a3b" },
  @{ Repo = "unsloth/Qwen4-35B-A3B-GGUF"; Include = "UD-IQ2_XXS/*"; Dir = Join-Path $Root "qwen4-35b-a3b" }
)

foreach ($j in $jobs) {
  New-Item -ItemType Directory -Force -Path $j.Dir | Out-Null
  Log ("START {0} include={1} -> {2}" -f $j.Repo, $j.Include, $j.Dir)
  $attempt = 0
  while ($attempt -lt 10) {
    $attempt++
    & $hf download $j.Repo --include $j.Include --local-dir $j.Dir --max-workers 4 2>&1 | Tee-Object -FilePath $log -Append
    if ($LASTEXITCODE -eq 0) { Log ("OK {0} {1}" -f $j.Repo, $j.Include); break }
    Log ("RETRY {0} attempt {1} exit {2}" -f $j.Repo, $attempt, $LASTEXITCODE)
    Start-Sleep -Seconds 15
  }
}
Log "ALL DONE"
Get-ChildItem $Root -Recurse -File | Where-Object { $_.Length -gt 1MB } | ForEach-Object { "{0} {1:N2} GB" -f $_.FullName, ($_.Length/1GB) } | Tee-Object -FilePath $log -Append
