<#
.SYNOPSIS
  Run the dense vLLM control arm (Qwen3-8B-AWQ) in Docker with GPU passthrough.
.DESCRIPTION
  Never run this at the same time as llama-server on the 16 GB card. The script refuses to start
  when another process already holds GPU memory (best effort: checks nvidia-smi).
.EXAMPLE
  powershell -File scripts/vllm.ps1 start
  powershell -File scripts/vllm.ps1 status
  powershell -File scripts/vllm.ps1 stop
#>
param(
  [Parameter(Mandatory = $true)][ValidateSet("start", "stop", "status")][string]$Action,
  [string]$Image = "vllm/vllm-openai:v0.11.0",
  [string]$ModelDir = $(if ($env:AGX_MODEL_ROOT) { Join-Path $env:AGX_MODEL_ROOT "qwen3-8b-awq" } else { Join-Path (Split-Path -Parent $PSScriptRoot) "models\qwen3-8b-awq" }),
  [string]$Name = "agx-vllm",
  [int]$Port = 8000,
  [int]$MaxModelLen = 16384,
  [double]$GpuMemoryUtilization = 0.85,
  [int]$MaxNumSeqs = 8
)
$ErrorActionPreference = "Stop"

function Require-Docker {
  if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw "docker CLI not found" }
  docker info --format "{{.ServerVersion}}" 2>$null | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "Docker daemon is not running; start Docker Desktop first" }
}

switch ($Action) {
  "start" {
    Require-Docker
    if (-not (Test-Path $ModelDir)) { throw "model dir not found: $ModelDir (run scripts/download_models.ps1)" }
    $used = (nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits) -replace "[^0-9]", ""
    if ([int]$used -gt 4096) {
      throw "refusing to start: $used MiB already used on the GPU; stop llama-server first (16 GB rule)"
    }
    $existing = docker ps -aq --filter ("name=" + $Name)
    if ($existing) { docker rm -f $Name | Out-Null }
    $publish = ("{0}:8000" -f $Port)
    $mount = ("{0}:/models/qwen3-8b-awq" -f $ModelDir)
    $dockerArgs = @(
      "run", "-d", "--name", $Name, "--gpus", "all", "-p", $publish,
      "-v", $mount, $Image,
      "--model", "/models/qwen3-8b-awq", "--served-model-name", "qwen3-8b-awq",
      "--quantization", "awq", "--enable-prefix-caching",
      "--max-model-len", "$MaxModelLen",
      "--gpu-memory-utilization", "$GpuMemoryUtilization",
      "--max-num-seqs", "$MaxNumSeqs"
    )
    docker @dockerArgs | Out-Null
    Write-Host "container $Name started; waiting for http://127.0.0.1:$Port/v1/models ..."
    for ($i = 0; $i -lt 120; $i++) {
      Start-Sleep -Seconds 3
      $code = curl.exe -s -o NUL -w "%{http_code}" -m 3 "http://127.0.0.1:$Port/v1/models"
      if ($code -eq "200") { Write-Host "ready"; exit 0 }
      if (-not (docker ps --filter "name=$Name" --format "{{.Names}}")) {
        docker logs --tail 40 $Name
        throw "vLLM container exited before becoming ready"
      }
    }
    throw "vLLM did not become ready within 6 minutes"
  }
  "stop" {
    Require-Docker
    $existing = docker ps -aq --filter ("name=" + $Name)
    if ($existing) { docker rm -f $Name | Out-Null }
    Write-Host "stopped $Name"
  }
  "status" {
    Require-Docker
    docker ps --filter "name=$Name" --format "{{.Names}} {{.Status}} {{.Ports}}"
    $code = curl.exe -s -o NUL -w "%{http_code}" -m 3 "http://127.0.0.1:$Port/v1/models"
    Write-Host "http://127.0.0.1:$Port/v1/models -> $code"
  }
}
