#Requires -Version 5.1
<#
.SYNOPSIS
    AgenticGate-MoE observability helper: host exporter lifecycle, port checks, URLs,
    Prometheus scrape targets and offline validation of the deploy/ tree.

.DESCRIPTION
    Windows PowerShell 5.1 compatible (no ternary, no null-coalescing, no bash).

    Actions:
      start     start host_exporter (python -m host_exporter --port 9105) in the background
      stop      stop the exporter found through the PID file or its command line
      status    exporter state, TCP port table, URLs, scrape targets, compose state
      urls      print endpoint URLs and Prometheus scrape targets only
      validate  offline checks: docker compose config, YAML/JSON parse, helm lint/template

    The exporter is a plain user process: no admin rights, no service registration.
    Logs: logs/host_exporter.out.log, logs/host_exporter.err.log
    PID:  .runtime/host_exporter.pid

.PARAMETER Action
    start | stop | status | urls | validate   (default: status)

.PARAMETER Port
    host exporter port (default 9105, must match deploy/prometheus/prometheus.yml)

.PARAMETER Python
    interpreter to use; defaults to .venv\Scripts\python.exe, then python on PATH

.PARAMETER Interval
    minimum seconds between exporter samples (default 10)

.PARAMETER TimeoutSeconds
    how long to wait for the exporter port to open (default 20)

.EXAMPLE
    .\scripts\observability.ps1 -Action start
    .\scripts\observability.ps1 -Action status
    .\scripts\observability.ps1 -Action validate
#>
[CmdletBinding()]
param(
    [ValidateSet('start', 'stop', 'status', 'urls', 'validate')]
    [string]$Action = 'status',

    [int]$Port = 9105,

    [string]$Python = '',

    [int]$Interval = 10,

    [int]$TimeoutSeconds = 20
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$RepoRoot = Split-Path -Parent $PSScriptRoot
$RuntimeDir = Join-Path $RepoRoot '.runtime'
$LogDir = Join-Path $RepoRoot 'logs'
$PidFile = Join-Path $RuntimeDir 'host_exporter.pid'
$OutLog = Join-Path $LogDir 'host_exporter.out.log'
$ErrLog = Join-Path $LogDir 'host_exporter.err.log'
$ComposeFile = Join-Path $RepoRoot 'deploy\compose\docker-compose.yml'
$ComposeEnvFile = Join-Path $RepoRoot 'deploy\compose\.env.example'
$ChartPath = Join-Path $RepoRoot 'deploy\helm\agenticgate'

# name, port, url, note
$Endpoints = @(
    @{ Name = 'gateway';       Port = 7070; Url = 'http://127.0.0.1:7070/healthz';           Note = 'OpenAI-compatible gateway (compose service)' },
    @{ Name = 'prometheus';    Port = 9090; Url = 'http://127.0.0.1:9090/-/healthy';         Note = 'scrape + rules, /targets and /alerts' },
    @{ Name = 'grafana';       Port = 3000; Url = 'http://127.0.0.1:3000/api/health';        Note = 'dashboards (admin/admin dev default)' },
    @{ Name = 'langfuse-web';  Port = 3030; Url = 'http://127.0.0.1:3030/api/public/health'; Note = 'trace UI (auto-provisioned project)' },
    @{ Name = 'llama.cpp';     Port = 18555; Url = 'http://127.0.0.1:18555/health';            Note = 'host engine, one at a time (16 GB rule)' },
    @{ Name = 'vllm';          Port = 8000; Url = 'http://127.0.0.1:8000/health';            Note = 'optional profile: vllm' },
    @{ Name = 'host_exporter'; Port = 9105; Url = 'http://127.0.0.1:9105/metrics';           Note = 'agx_host_* / agx_gpu_* (this script)' },
    @{ Name = 'dcgm';          Port = 9400; Url = 'http://127.0.0.1:9400/metrics';           Note = 'optional profile: dcgm' },
    @{ Name = 'postgres';      Port = 5432; Url = '';                                        Note = 'Langfuse metadata (loopback)' },
    @{ Name = 'redis';         Port = 6379; Url = '';                                        Note = 'Langfuse queue (loopback)' },
    @{ Name = 'minio-s3';      Port = 9190; Url = 'http://127.0.0.1:9190/minio/health/live'; Note = 'Langfuse blob storage (loopback)' },
    @{ Name = 'minio-ui';      Port = 9191; Url = '';                                        Note = 'MinIO console (loopback)' }
)

$ScrapeTargets = @(
    @{ Job = 'prometheus';    Target = '127.0.0.1:9090';           Path = '/metrics'; Note = 'self' },
    @{ Job = 'llama.cpp';     Target = 'host.docker.internal:18555'; Path = '/metrics'; Note = 'needs llama-server --metrics --host 0.0.0.0' },
    @{ Job = 'gateway';       Target = 'gateway:7070';              Path = '/metrics'; Note = 'native gateway: host.docker.internal:7070' },
    @{ Job = 'host-exporter'; Target = 'host.docker.internal:9105'; Path = '/metrics'; Note = 'agx_host_* / agx_gpu_*' },
    @{ Job = 'vllm';          Target = 'host.docker.internal:8000'; Path = '/metrics'; Note = 'DOWN unless --profile vllm runs' }
)

function Write-Section {
    param([string]$Title)
    Write-Host ''
    Write-Host ('== ' + $Title + ' ==') -ForegroundColor Cyan
}

function Test-Port {
    param(
        [int]$TargetPort,
        [string]$TargetHost = '127.0.0.1',
        [int]$TimeoutMs = 500
    )
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $task = $client.ConnectAsync($TargetHost, $TargetPort)
        if (-not $task.Wait($TimeoutMs)) { return $false }
        return $client.Connected
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

function Wait-Port {
    param([int]$TargetPort, [int]$TimeoutSec = 20)
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if (Test-Port -TargetPort $TargetPort) { return $true }
        Start-Sleep -Milliseconds 300
    }
    return $false
}

function Resolve-PythonInterpreter {
    if ($Python) {
        if (-not (Test-Path -LiteralPath $Python)) { throw ('python interpreter not found: ' + $Python) }
        return (Resolve-Path -LiteralPath $Python).Path
    }
    $venvPython = Join-Path $RepoRoot '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venvPython) { return $venvPython }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    throw 'no python found (expected .venv\Scripts\python.exe or python on PATH)'
}

function Get-ExporterPid {
    $found = 0
    if (Test-Path -LiteralPath $PidFile) {
        $raw = Get-Content -LiteralPath $PidFile -TotalCount 1
        if ($raw) {
            $candidate = 0
            if ([int]::TryParse($raw.Trim(), [ref]$candidate)) {
                $proc = Get-Process -Id $candidate -ErrorAction SilentlyContinue
                if ($proc) { $found = $candidate }
            }
        }
    }
    if ($found -gt 0) { return $found }
    $match = Get-CimInstance -ClassName Win32_Process -Filter "Name = 'python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and ($_.CommandLine -match 'host_exporter') } |
        Select-Object -First 1
    if ($match) { return [int]$match.ProcessId }
    return 0
}

function Show-Ports {
    Write-Section 'ports'
    foreach ($item in $Endpoints) {
        $open = Test-Port -TargetPort ([int]$item.Port)
        if ($open) {
            Write-Host ('  up    ' + $item.Port.ToString().PadRight(6) + $item.Name.PadRight(14) + $item.Note)
        } else {
            Write-Host ('  down  ' + $item.Port.ToString().PadRight(6) + $item.Name.PadRight(14) + $item.Note) -ForegroundColor DarkGray
        }
    }
}

function Show-Urls {
    Write-Section 'urls'
    foreach ($item in $Endpoints) {
        if ($item.Url) {
            Write-Host ('  ' + $item.Name.PadRight(14) + $item.Url)
        }
    }
    Write-Host ('  ' + 'langfuse-keys'.PadRight(14) + 'set LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY in .env')
}

function Show-ScrapeTargets {
    Write-Section 'prometheus scrape targets (deploy/prometheus/prometheus.yml)'
    foreach ($item in $ScrapeTargets) {
        Write-Host ('  ' + $item.Job.PadRight(14) + ($item.Target + $item.Path).PadRight(38) + $item.Note)
    }
    Write-Host ('  ' + 'node_exporter'.PadRight(14) + 'host.docker.internal:9100/metrics'.PadRight(38) + 'commented out: Linux/WSL2 only, see CONTRACT.md section 8')
}

function Show-ComposeState {
    Write-Section 'docker compose'
    $docker = Get-Command docker -ErrorAction SilentlyContinue
    if (-not $docker) {
        Write-Host '  docker CLI not installed: compose stack state unknown' -ForegroundColor Yellow
        return
    }
    # no 2>&1 here: with $ErrorActionPreference = Stop, merging native stderr into the
    # output stream would turn a "daemon down" message into a terminating error
    & docker compose -f $ComposeFile ps | ForEach-Object { Write-Host ('  ' + $_) }
    if ($LASTEXITCODE -eq 0) {
        Write-Host '  compose stack reachable (up = containers listed above)'
    } else {
        Write-Host '  docker compose ps failed - the Docker daemon is probably down' -ForegroundColor Yellow
        Write-Host '  (the compose file can still be validated offline: -Action validate)' -ForegroundColor Yellow
    }
}

function Start-Exporter {
    $pythonExe = Resolve-PythonInterpreter
    New-Item -ItemType Directory -Force -Path $RuntimeDir | Out-Null
    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    $existing = Get-ExporterPid
    if ($existing -gt 0) {
        Write-Host ('host exporter already running (PID ' + $existing + ')') -ForegroundColor Yellow
        return
    }
    if (Test-Port -TargetPort $Port) {
        Write-Host ('port ' + $Port + ' is already in use by another process; not starting') -ForegroundColor Yellow
        return
    }
    $exporterArgs = @('-m', 'host_exporter', '--port', "$Port", '--interval', "$Interval")
    $proc = Start-Process -FilePath $pythonExe -ArgumentList $exporterArgs -WorkingDirectory $RepoRoot -RedirectStandardOutput $OutLog -RedirectStandardError $ErrLog -PassThru -WindowStyle Hidden
    Set-Content -LiteralPath $PidFile -Value $proc.Id -Encoding ASCII
    Write-Host ('started host exporter: PID ' + $proc.Id + ' via ' + $pythonExe)
    if (-not (Wait-Port -TargetPort $Port -TimeoutSec $TimeoutSeconds)) {
        Write-Host ('port ' + $Port + ' did not open within ' + $TimeoutSeconds + ' s; see ' + $ErrLog) -ForegroundColor Red
        exit 1
    }
    Write-Host ('listening on http://127.0.0.1:' + $Port + '/metrics') -ForegroundColor Green
    try {
        $response = Invoke-WebRequest -Uri ('http://127.0.0.1:' + $Port + '/metrics') -UseBasicParsing -TimeoutSec 10
        $lines = @($response.Content -split "\r?\n" | Where-Object { $_ -match '^agx_' })
        Write-Host ('scrape check: HTTP ' + [int]$response.StatusCode + ', ' + $lines.Count + ' agx_ series') -ForegroundColor Green
        foreach ($line in ($lines | Select-Object -First 6)) { Write-Host ('  ' + $line) }
    } catch {
        Write-Host ('scrape check failed: ' + $_.Exception.Message) -ForegroundColor Yellow
    }
}

function Stop-Exporter {
    $exporterPid = Get-ExporterPid
    if ($exporterPid -le 0) {
        if (Test-Port -TargetPort $Port) {
            Write-Host ('port ' + $Port + ' is open but no python host_exporter process was found; stop it manually') -ForegroundColor Yellow
        } else {
            Write-Host 'host exporter is not running'
        }
        Remove-Item -LiteralPath $PidFile -ErrorAction SilentlyContinue
        return
    }
    Stop-Process -Id $exporterPid -Force -ErrorAction SilentlyContinue
    $deadline = (Get-Date).AddSeconds(10)
    while ((Get-Date) -lt $deadline) {
        if (-not (Test-Port -TargetPort $Port)) { break }
        Start-Sleep -Milliseconds 250
    }
    Remove-Item -LiteralPath $PidFile -ErrorAction SilentlyContinue
    if (Test-Port -TargetPort $Port) {
        Write-Host ('port ' + $Port + ' is still open after stopping PID ' + $exporterPid) -ForegroundColor Red
        exit 1
    }
    Write-Host ('stopped host exporter (PID ' + $exporterPid + ')') -ForegroundColor Green
}

function Show-Status {
    Write-Section 'environment'
    Write-Host ('  repo       : ' + $RepoRoot)
    Write-Host ('  powershell : ' + $PSVersionTable.PSVersion.ToString())
    try {
        Write-Host ('  python     : ' + (Resolve-PythonInterpreter))
    } catch {
        Write-Host ('  python     : ' + $_.Exception.Message) -ForegroundColor Yellow
    }
    $exporterPid = Get-ExporterPid
    if ($exporterPid -gt 0) {
        Write-Host ('  exporter   : PID ' + $exporterPid + ' running (logs in ' + $LogDir + ')')
    } else {
        Write-Host '  exporter   : not running - start it with -Action start' -ForegroundColor Yellow
    }
    $lastError = Get-Content -LiteralPath $ErrLog -Tail 3 -ErrorAction SilentlyContinue
    if ($lastError) {
        Write-Host '  exporter stderr (tail):'
        $lastError | ForEach-Object { Write-Host ('    ' + $_) }
    }
    Show-Ports
    Show-Urls
    Show-ScrapeTargets
    Show-ComposeState
}

function Invoke-Validate {
    $failures = 0
    Write-Section 'docker compose config'
    $docker = Get-Command docker -ErrorAction SilentlyContinue
    if (-not $docker) {
        Write-Host '  SKIP: docker CLI not installed' -ForegroundColor Yellow
    } else {
        & docker compose -f $ComposeFile --env-file $ComposeEnvFile config -q
        if ($LASTEXITCODE -eq 0) {
            Write-Host '  PASS: compose config is valid (daemon not required)' -ForegroundColor Green
        } else {
            Write-Host '  FAIL: compose config invalid' -ForegroundColor Red
            $failures = $failures + 1
        }
    }

    Write-Section 'yaml + dashboard json parse'
    $pythonExe = Resolve-PythonInterpreter
    # Helm templates are Go templates, not YAML: they are validated by helm lint/template
    # below, so they are excluded from the YAML parse instead of being force-fitted.
    $parseCode = @'
import glob, json, sys, yaml
templates = [p for p in glob.glob('deploy/**/*.y*ml', recursive=True) if '/templates/' in p.replace('\\', '/')]
yaml_files = [p for p in glob.glob('deploy/**/*.y*ml', recursive=True) if p not in templates]
bad = []
for path in sorted(yaml_files):
    try:
        yaml.safe_load(open(path, encoding='utf-8'))
    except Exception as exc:
        bad.append(path + ': ' + str(exc))
dashboards = sorted(glob.glob('deploy/grafana/dashboards/*.json'))
for path in dashboards:
    try:
        data = json.load(open(path, encoding='utf-8'))
    except Exception as exc:
        bad.append(path + ': ' + str(exc))
        continue
    if data.get('schemaVersion') != 39:
        bad.append(path + ': schemaVersion ' + str(data.get('schemaVersion')) + ' (expected 39)')
    if not data.get('panels'):
        bad.append(path + ': no panels')
print('parsed ' + str(len(yaml_files)) + ' YAML files, ' + str(len(dashboards)) + ' dashboard JSON files')
print('skipped ' + str(len(templates)) + ' helm templates (validated by helm lint/template)')
if bad:
    print('FAIL: ' + '; '.join(bad))
    sys.exit(1)
print('OK')
'@
    & $pythonExe -c $parseCode | ForEach-Object { Write-Host ('  ' + $_) }
    if ($LASTEXITCODE -eq 0) {
        Write-Host '  PASS: all deploy YAML/JSON files parse' -ForegroundColor Green
    } else {
        Write-Host '  FAIL: a deploy YAML/JSON file does not parse' -ForegroundColor Red
        $failures = $failures + 1
    }

    Write-Section 'helm lint + template'
    $helmExe = $null
    $helmCmd = Get-Command helm -ErrorAction SilentlyContinue
    if ($helmCmd) {
        $helmExe = $helmCmd.Source
    } elseif ($env:AGX_HELM) {
        if (Test-Path -LiteralPath $env:AGX_HELM) { $helmExe = $env:AGX_HELM }
    }
    if (-not $helmExe) {
        Write-Host '  SKIP: helm not on PATH; set AGX_HELM to the binary (download helm-v3.16.3-windows-amd64.zip from get.helm.sh into a temp dir)' -ForegroundColor Yellow
    } else {
        & $helmExe lint $ChartPath | ForEach-Object { Write-Host ('  ' + $_) }
        if ($LASTEXITCODE -eq 0) {
            Write-Host '  PASS: helm lint' -ForegroundColor Green
        } else {
            Write-Host '  FAIL: helm lint' -ForegroundColor Red
            $failures = $failures + 1
        }
        & $helmExe template agenticgate $ChartPath | Out-Null
        if ($LASTEXITCODE -eq 0) {
            Write-Host '  PASS: helm template' -ForegroundColor Green
        } else {
            Write-Host '  FAIL: helm template' -ForegroundColor Red
            $failures = $failures + 1
        }
    }

    Write-Section 'result'
    if ($failures -eq 0) {
        Write-Host '  all validations passed' -ForegroundColor Green
        return [int]0
    }
    Write-Host ('  ' + $failures + ' validation step(s) failed') -ForegroundColor Red
    return [int]1
}

switch ($Action) {
    'start'    { Start-Exporter }
    'stop'     { Stop-Exporter }
    'status'   { Show-Status }
    'urls'     { Show-Urls; Show-ScrapeTargets }
    'validate' {
        $exitCode = Invoke-Validate
        exit $exitCode
    }
}
