"""Prometheus text parsing, engine metric scraping and ambient host sampling.

'exporter' itself is deploy scope (host_exporter/); this module only consumes the agreed metric
names so local runs can be annotated without an external exporter:

* agx_host_mem_cached_bytes      - page cache / standby bytes (0 when the platform has no counter)
* agx_host_mem_available_bytes   - psutil.virtual_memory().available
* agx_host_pgmajfault_total      - Windows hard-fault counter (PagesInputPersec raw, cumulative)
* agx_gpu_temp_celsius           - first GPU temperature
* agx_gpu_power_watts            - first GPU board power draw
* agx_gpu_sm_clock_mhz           - first GPU SM clock

HostSampler.sample() never raises: every probe degrades to 0.0 on error.
"""

from __future__ import annotations

import os
import re
import subprocess
from typing import Any

import httpx
import psutil

# Tests inject httpx.MockTransport here; production keeps None (default transport).
_TRANSPORT: Any = None

HOST_METRIC_NAMES = (
    "agx_host_mem_cached_bytes",
    "agx_host_mem_available_bytes",
    "agx_host_pgmajfault_total",
    "agx_gpu_temp_celsius",
    "agx_gpu_power_watts",
    "agx_gpu_sm_clock_mhz",
)

_METRIC_LINE_RE = re.compile(
    r"^(?P<name>[a-zA-Z_:][a-zA-Z0-9_:]*)"
    r"(?P<labels>\{[^}]*\})?"
    r"\s+(?P<value>\S+)(?:\s+\S+)?\s*$"
)
_LABEL_RE = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*"((?:[^"\\]|\\.)*)"')
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")

NVIDIA_QUERY = "temperature.gpu,power.draw,clocks.sm"
PAGES_INPUT_COMMAND = (
    "Get-CimInstance Win32_PerfRawData_PerfOS_Memory | "
    "Select-Object -ExpandProperty PagesInputPersec"
)


def _to_float(value: str) -> float | None:
    text = value.strip()
    if not text:
        return None
    lowered = text.lower()
    if lowered in {"+inf", "inf", "infinity"}:
        return float("inf")
    if lowered in {"-inf", "-infinity"}:
        return float("-inf")
    if lowered in {"nan", "+nan", "-nan"}:
        return float("nan")
    match = _NUM_RE.fullmatch(text)
    if match is None:
        return None
    try:
        return float(text)
    except ValueError:  # pragma: no cover - defensive
        return None


def _normalize_labels(labels: str) -> str:
    """Normalize a '{a="b", c="d"}' suffix to sorted, comma-joined 'a="b",c="d"'."""
    pairs = _LABEL_RE.findall(labels or "")
    if not pairs:
        return (labels or "").strip()
    pairs.sort(key=lambda pair: pair[0])
    return "{" + ",".join(f'{name}="{value}"' for name, value in pairs) + "}"


def parse_prometheus_text(text: str) -> dict[str, float]:
    """Parse Prometheus exposition text into {metric_name[labels]: value}.

    Comment/HELP/TYPE lines are skipped, labeled series keep their labels in a canonical
    (sorted) form, timestamps are ignored and malformed lines are dropped instead of raising.
    """
    metrics: dict[str, float] = {}
    if not text:
        return metrics
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _METRIC_LINE_RE.match(line)
        if match is None:
            continue
        value = _to_float(match.group("value"))
        if value is None:
            continue
        name = match.group("name")
        labels = match.group("labels")
        key = name + _normalize_labels(labels) if labels else name
        metrics[key] = value
    return metrics


async def scrape_metrics(base_url: str, path: str = "/metrics",
                         timeout_s: float = 5) -> dict[str, float]:
    """Fetch and parse a Prometheus endpoint (raises httpx errors on transport/HTTP failure)."""
    base = (base_url or "").rstrip("/")
    if not base:
        raise ValueError("base_url is required")
    suffix = path if path.startswith("/") else "/" + path
    async with httpx.AsyncClient(timeout=timeout_s, transport=_TRANSPORT) as client:
        response = await client.get(base + suffix)
        response.raise_for_status()
        return parse_prometheus_text(response.text)


# --------------------------------------------------------------------------- host sampler


def _run(argv: list[str], timeout_s: float = 10.0) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout_s, errors="replace"
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _run_text(argv: list[str], timeout_s: float = 10.0) -> str | None:
    process = _run(argv, timeout_s=timeout_s)
    if process is None or process.returncode != 0:
        return None
    return process.stdout or ""


def _first_number(text: str | None) -> float | None:
    if not text:
        return None
    match = _NUM_RE.search(text.replace(",", ""))
    return float(match.group(0)) if match else None


class HostSampler:
    """Collect the agx_host_* / agx_gpu_* gauges from psutil, PowerShell and nvidia-smi."""

    def __init__(self, *, nvidia_smi: str = "nvidia-smi",
                 powershell: str = "powershell") -> None:
        self.nvidia_smi = nvidia_smi
        self.powershell = powershell

    def _memory(self) -> tuple[float, float]:
        try:
            memory = psutil.virtual_memory()
        except Exception:  # pragma: no cover - psutil is stable, but sampling must never raise
            return 0.0, 0.0
        available = float(getattr(memory, "available", 0) or 0)
        cached = getattr(memory, "cached", None)
        if cached is None:
            cached = getattr(memory, "buffers", None)
        return float(cached or 0), available

    def _pgmajfault(self) -> float:
        if os.name != "nt":
            return 0.0
        output = _run_text(
            [self.powershell, "-NoProfile", "-NonInteractive", "-Command",
             PAGES_INPUT_COMMAND]
        )
        value = _first_number(output)
        return value if value is not None else 0.0

    def _gpu(self) -> tuple[float, float, float]:
        output = _run_text(
            [self.nvidia_smi, "--query-gpu=" + NVIDIA_QUERY, "--format=csv,noheader,nounits"]
        )
        if not output:
            return 0.0, 0.0, 0.0
        line = next((candidate for candidate in output.splitlines() if candidate.strip()), "")
        parts = [part.strip() for part in line.split(",")]
        if len(parts) < 3:
            return 0.0, 0.0, 0.0
        return _first_number(parts[0]) or 0.0, _first_number(parts[1]) or 0.0, _first_number(parts[2]) or 0.0

    def sample(self) -> dict[str, float]:
        """Return every HOST_METRIC_NAMES gauge; failures degrade to 0.0, never raise."""
        values = {name: 0.0 for name in HOST_METRIC_NAMES}
        try:
            cached, available = self._memory()
            values["agx_host_mem_cached_bytes"] = cached
            values["agx_host_mem_available_bytes"] = available
        except Exception:  # pragma: no cover
            pass
        try:
            values["agx_host_pgmajfault_total"] = self._pgmajfault()
        except Exception:  # pragma: no cover
            pass
        try:
            temp, power, clock = self._gpu()
            values["agx_gpu_temp_celsius"] = temp
            values["agx_gpu_power_watts"] = power
            values["agx_gpu_sm_clock_mhz"] = clock
        except Exception:  # pragma: no cover
            pass
        return values
