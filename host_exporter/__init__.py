"""Tiny Prometheus exporter for the host that runs the model (contract §6.2).

The metric names are fixed by the contract:

    agx_host_mem_cached_bytes        file cache in bytes (Win32_PerfRawData_PerfOS_Memory CacheBytes)
    agx_host_mem_available_bytes     memory available for new allocations
    agx_host_pgmajfault_total        hard faults since boot (Windows PagesInputPersec raw counter)
    agx_gpu_temp_celsius             nvidia-smi temperature.gpu
    agx_gpu_power_watts              nvidia-smi power.draw
    agx_gpu_sm_clock_mhz             nvidia-smi clocks.sm
    agx_host_up                      1 while the exporter is serving
    agx_host_available               1 when host values were sampled, 0 when degraded
    agx_gpu_available                1 when nvidia-smi answered, 0 otherwise (additive, same prefix)

Degradation is explicit and never raises: when a source fails the matching
*_available flag goes to 0 and the values stay at 0, exactly as the contract asks
("returns zeros with agx_host_available 0 on error"). No admin rights, no network
calls, no GPU is required: psutil + subprocess only.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass

from prometheus_client import CollectorRegistry, generate_latest, start_http_server
from prometheus_client.core import GaugeMetricFamily

__all__ = [
    "DEFAULT_HOST",
    "DEFAULT_INTERVAL_S",
    "DEFAULT_PORT",
    "GpuSample",
    "HostCollector",
    "HostSample",
    "build_registry",
    "render_once",
    "sample_gpu",
    "sample_host",
    "serve",
]

__version__ = "0.1.0"

DEFAULT_PORT = 9105
# all interfaces by default: Prometheus runs in Docker and reaches the exporter through
# host.docker.internal, which is not loopback. Bind 127.0.0.1 explicitly to restrict it.
DEFAULT_HOST = "0.0.0.0"
DEFAULT_INTERVAL_S = 10.0

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
_NVIDIA_QUERY = "index,temperature.gpu,power.draw,clocks.sm"

# One round-trip for all three host counters. PagesInputPersec is a raw cumulative
# counter on Windows, so Prometheus rate() over agx_host_pgmajfault_total is meaningful.
_CIM_SCRIPT = (
    "$ErrorActionPreference='Stop';"
    "$m = Get-CimInstance -ClassName Win32_PerfRawData_PerfOS_Memory;"
    "Write-Output ('{0}|{1}|{2}' -f $m.CacheBytes, $m.AvailableBytes, $m.PagesInputPersec)"
)


@dataclass(frozen=True)
class HostSample:
    """One host sampling result; unavailable samples carry zeros and an error string."""

    available: bool
    mem_cached_bytes: float = 0.0
    mem_available_bytes: float = 0.0
    pgmajfault_total: float = 0.0
    error: str = ""


@dataclass(frozen=True)
class GpuSample:
    """One nvidia-smi result; unavailable samples carry zeros and an error string."""

    available: bool
    temp_celsius: float = 0.0
    power_watts: float = 0.0
    sm_clock_mhz: float = 0.0
    error: str = ""


def _run(argv: list[str], timeout_s: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        timeout=timeout_s,
        creationflags=_CREATE_NO_WINDOW,
        check=False,
    )


def _to_float(raw: str) -> float | None:
    """Parse one CSV field; nvidia-smi reports [N/A] for unsupported counters."""
    text = raw.strip()
    if not text or text.startswith("[") or text.lower() in {"n/a", "na", "not supported"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _powershell_exe() -> str | None:
    exe = shutil.which("powershell")
    if exe:
        return exe
    candidate = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return candidate if os.path.exists(candidate) else None


def _windows_perf_memory() -> tuple[float, float, float] | None:
    """(cached_bytes, available_bytes, pgmajfault_total) from the Windows perf counters."""
    exe = _powershell_exe()
    if exe is None:
        return None
    try:
        proc = _run([exe, "-NoProfile", "-NonInteractive", "-Command", _CIM_SCRIPT], timeout_s=8.0)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    for line in proc.stdout.splitlines():
        parts = line.strip().split("|")
        if len(parts) != 3:
            continue
        cached, available, faults = (_to_float(part) for part in parts)
        if cached is None or available is None or faults is None:
            continue
        return cached, available, faults
    return None


def _proc_value(path: str, key: str) -> float | None:
    """Read one /proc field (name or numeric) - Linux only, used for the WSL2 case."""
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                fields = line.split()
                if fields and fields[0].rstrip(":") == key.rstrip(":"):
                    if len(fields) >= 2 and fields[1].isdigit():
                        return float(fields[1])
                    return 0.0
    except OSError:
        return None
    return None


def sample_host() -> HostSample:
    """Sample host memory counters, degrading to zeros + available=False on any failure."""
    errors: list[str] = []
    available_bytes = 0.0
    cached_bytes = 0.0
    pgmajfault_total = 0.0

    try:
        import psutil  # imported lazily so --help works on a bare interpreter

        available_bytes = float(psutil.virtual_memory().available)
    except Exception as exc:  # noqa: BLE001 - psutil can fail per-platform, never abort a scrape
        errors.append(f"psutil.virtual_memory: {exc}")

    if os.name == "nt":
        perf = _windows_perf_memory()
        if perf is None:
            errors.append("Win32_PerfRawData_PerfOS_Memory query failed")
        else:
            cached_bytes, perf_available, pgmajfault_total = perf
            if available_bytes <= 0.0:
                available_bytes = perf_available
    else:
        cached = _proc_value("/proc/meminfo", "Cached")
        faults = _proc_value("/proc/vmstat", "pgmajfault")
        if cached is None:
            errors.append("/proc/meminfo Cached unavailable")
        if faults is None:
            errors.append("/proc/vmstat pgmajfault unavailable")
        cached_bytes = cached or 0.0
        pgmajfault_total = faults or 0.0

    if errors or available_bytes <= 0.0:
        message = "; ".join(errors) or "memory sampling returned 0 available bytes"
        return HostSample(available=False, error=message)
    return HostSample(
        available=True,
        mem_cached_bytes=max(cached_bytes, 0.0),
        mem_available_bytes=max(available_bytes, 0.0),
        pgmajfault_total=max(pgmajfault_total, 0.0),
    )


def sample_gpu() -> GpuSample:
    """Sample GPU 0 via nvidia-smi; a missing binary is a normal, non-fatal condition."""
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return GpuSample(available=False, error="nvidia-smi not found on PATH")
    try:
        proc = _run(
            [exe, f"--query-gpu={_NVIDIA_QUERY}", "--format=csv,noheader,nounits"],
            timeout_s=5.0,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return GpuSample(available=False, error=f"nvidia-smi failed: {exc}")
    if proc.returncode != 0:
        snippet = (proc.stderr or proc.stdout).strip().splitlines()[:1]
        return GpuSample(available=False, error=f"nvidia-smi exited {proc.returncode}: {' '.join(snippet)[:200]}")
    for line in proc.stdout.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 4:
            continue
        temp, power, clock = (_to_float(part) for part in parts[1:4])
        if temp is None and power is None and clock is None:
            continue
        return GpuSample(
            available=True,
            temp_celsius=temp or 0.0,
            power_watts=power or 0.0,
            sm_clock_mhz=clock or 0.0,
        )
    return GpuSample(available=False, error="nvidia-smi returned no numeric fields")


class HostCollector:
    """Prometheus collector that samples host + GPU on scrape, with a small TTL cache.

    A scrape costs one PowerShell/CIM round-trip and one nvidia-smi spawn (~0.5 s total),
    so repeating that for every scrape would be wasteful; the cache keeps it cheap while
    never serving values older than interval_s.
    """

    def __init__(self, interval_s: float = DEFAULT_INTERVAL_S) -> None:
        self.interval_s = max(float(interval_s), 0.0)
        self._sampled_at = 0.0
        self._host = HostSample(available=False, error="not sampled yet")
        self._gpu = GpuSample(available=False, error="not sampled yet")

    def _refresh(self) -> None:
        now = time.monotonic()
        if self._sampled_at and (now - self._sampled_at) < self.interval_s:
            return
        self._host = sample_host()
        self._gpu = sample_gpu()
        self._sampled_at = now

    def collect(self) -> Iterator[GaugeMetricFamily]:
        self._refresh()
        metrics = GaugeMetricFamily("agx_host_up", "1 while the host exporter is serving metrics.")
        metrics.add_metric([], 1)
        yield metrics

        available = GaugeMetricFamily(
            "agx_host_available",
            "1 when host counters were sampled successfully this scrape, 0 when degraded to zeros.",
        )
        available.add_metric([], 1 if self._host.available else 0)
        yield available

        cached = GaugeMetricFamily(
            "agx_host_mem_cached_bytes",
            "File cache size in bytes (Windows CacheBytes / Linux Cached).",
        )
        cached.add_metric([], self._host.mem_cached_bytes)
        yield cached

        mem = GaugeMetricFamily(
            "agx_host_mem_available_bytes",
            "Memory available for new allocations without paging, in bytes.",
        )
        mem.add_metric([], self._host.mem_available_bytes)
        yield mem

        faults = GaugeMetricFamily(
            "agx_host_pgmajfault_total",
            "Hard page faults since boot (Windows PagesInputPersec raw counter); apply rate().",
        )
        faults.add_metric([], self._host.pgmajfault_total)
        yield faults

        gpu_available = GaugeMetricFamily(
            "agx_gpu_available",
            "1 when nvidia-smi returned numeric values this scrape, 0 otherwise.",
        )
        gpu_available.add_metric([], 1 if self._gpu.available else 0)
        yield gpu_available

        temp = GaugeMetricFamily("agx_gpu_temp_celsius", "GPU temperature in degrees Celsius (nvidia-smi).")
        temp.add_metric([], self._gpu.temp_celsius)
        yield temp

        power = GaugeMetricFamily("agx_gpu_power_watts", "GPU board power draw in watts (nvidia-smi).")
        power.add_metric([], self._gpu.power_watts)
        yield power

        clock = GaugeMetricFamily("agx_gpu_sm_clock_mhz", "GPU SM clock in MHz (nvidia-smi).")
        clock.add_metric([], self._gpu.sm_clock_mhz)
        yield clock


def build_registry(interval_s: float = DEFAULT_INTERVAL_S) -> CollectorRegistry:
    """Fresh registry with only the agx_* families (no python_gc noise)."""
    registry = CollectorRegistry()
    registry.register(HostCollector(interval_s))
    return registry


def render_once(interval_s: float = DEFAULT_INTERVAL_S) -> str:
    """Render one exposition (used by --once and by the smoke test)."""
    return generate_latest(build_registry(interval_s)).decode("utf-8")


def serve(port: int = DEFAULT_PORT, host: str = DEFAULT_HOST, interval_s: float = DEFAULT_INTERVAL_S) -> None:
    """Serve /metrics until interrupted."""
    registry = build_registry(interval_s)
    started = start_http_server(port, addr=host, registry=registry)
    server = started[0] if isinstance(started, tuple) else None  # prometheus_client >= 0.13
    print(f"host_exporter {__version__} listening on http://{host}:{port}/metrics", flush=True)
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("host_exporter stopping", flush=True)
    finally:
        if server is not None:
            server.shutdown()
