"""Reproducibility fingerprint: engine versions, model hashes, GPU samples, host inventory.

Everything here is best-effort and must never require a GPU or a model file to exist: missing
tools produce empty fields plus an explanatory entry in 'Fingerprint.notes'.  The resulting JSON
is the provenance anchor referenced from run reports.

Partial hashing (default) digests the first and last 32 MiB of a model file plus a size header so
the value is stable across runs, cheap for multi-GB GGUF files, and still changes when a file is
replaced by a different size.  'sha256_mode' records which scheme produced the hash.
"""

from __future__ import annotations

import hashlib
import json
import platform
import re
import shutil
import subprocess
import time
from configparser import ConfigParser
from configparser import Error as ConfigParserError
from pathlib import Path
from typing import Any

import psutil

from common.paths import REPO_ROOT, model_root
from eval_harness.models import (
    EngineFingerprint,
    Fingerprint,
    GpuSample,
    HostFingerprint,
    ModelFingerprint,
)

PARTIAL_BYTES = 64 << 20  # 64 MiB total => first 32 MiB + last 32 MiB
VALID_BACKENDS = ("llama_server", "vllm", "openai_compat", "strata", "mock")
_HASH_MODES = ("full", "partial", "none")

NVIDIA_QUERY = ("timestamp,temperature.gpu,clocks.sm,clocks.mem,power.draw,power.limit,"
                "memory.used,utilization.gpu")
NVIDIA_INVENTORY_QUERY = "name,driver_version,memory.total,compute_cap"

_VERSION_RE = re.compile(r"version\s*[:\s]\s*([0-9][0-9A-Za-z._+\-]*)", re.IGNORECASE)
_COMMIT_RE = re.compile(r"\(([0-9a-f]{7,40})\)", re.IGNORECASE)
_COMMIT_NAMED_RE = re.compile(r"commit[\s:=]+([0-9a-f]{7,40})", re.IGNORECASE)
_SEMVER_RE = re.compile(r"\b(\d+\.\d+(?:\.\d+)?(?:[-+][0-9A-Za-z.\-]+)?)\b")
_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")


# --------------------------------------------------------------------------- process helpers


def _run(argv: list[str], timeout_s: float = 10.0) -> subprocess.CompletedProcess[str] | None:
    """Run a command; return None for missing binaries, timeouts or OS errors."""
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


def _num(value: Any) -> float | None:
    """Parse the first number out of an nvidia-smi CSV cell ('55', '120.50 W', '[N/A]')."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.startswith("["):
        return None
    match = _NUM_RE.search(text.replace(",", ""))
    return float(match.group(0)) if match else None


def _int_or_none(value: Any) -> int | None:
    number = _num(value)
    return int(round(number)) if number is not None else None


# --------------------------------------------------------------------------- engine version


def parse_engine_version(text: str) -> tuple[str, str | None]:
    """Extract (version, commit) from 'llama-server --version' style output.

    Handles 'version: 9580 (b4e3dc613)', 'llama-server version: 9580 (b4e3dc613)',
    vLLM-style '0.6.3' and plain semantic versions.
    """
    text = text or ""
    commit_match = _COMMIT_RE.search(text) or _COMMIT_NAMED_RE.search(text)
    commit = commit_match.group(1) if commit_match else None
    version_match = _VERSION_RE.search(text)
    if version_match:
        return version_match.group(1).rstrip(".,;:)"), commit
    semver_match = _SEMVER_RE.search(text)
    if semver_match:
        return semver_match.group(1), commit
    return "", commit


def engine_version(binary: str) -> tuple[str, str | None]:
    """Return (version, commit) for an engine binary, or ('', None) when unavailable."""
    if not binary:
        return "", None
    process = _run([binary, "--version"], timeout_s=10.0)
    if process is None:
        return "", None
    text = (process.stdout or "") + "\n" + (process.stderr or "")
    return parse_engine_version(text)


# --------------------------------------------------------------------------- GPU


def nvidia_smi_sample() -> GpuSample | None:
    """Sample the first GPU via nvidia-smi CSV query; None when nvidia-smi is unavailable."""
    output = _run_text(
        ["nvidia-smi", "--query-gpu=" + NVIDIA_QUERY, "--format=csv,noheader,nounits"]
    )
    if not output:
        return None
    line = next((candidate for candidate in output.splitlines() if candidate.strip()), "")
    parts = [part.strip() for part in line.split(",")]
    if len(parts) < len(NVIDIA_QUERY.split(",")):
        return None
    return GpuSample(
        timestamp=time.time(),
        temp_c=_num(parts[1]),
        sm_clock_mhz=_int_or_none(parts[2]),
        mem_clock_mhz=_int_or_none(parts[3]),
        power_w=_num(parts[4]),
        power_limit_w=_num(parts[5]),
        mem_used_mib=_int_or_none(parts[6]),
        utilization_pct=_num(parts[7]),
    )


def _gpu_inventory() -> tuple[list[dict], str, str]:
    gpus: list[dict] = []
    driver = ""
    output = _run_text(
        ["nvidia-smi", "--query-gpu=" + NVIDIA_INVENTORY_QUERY, "--format=csv,noheader"]
    )
    if output:
        for line in output.splitlines():
            parts = [part.strip() for part in line.split(",")]
            if len(parts) < 4:
                continue
            gpus.append(
                {
                    "name": parts[0],
                    "driver_version": parts[1],
                    "memory_mib": _num(parts[2]),
                    "compute_cap": parts[3],
                }
            )
            if not driver:
                driver = parts[1]
    cuda = ""
    banner = _run_text(["nvidia-smi"], timeout_s=10.0)
    if banner:
        match = re.search(r"CUDA Version:\s*([0-9.]+)", banner)
        if match:
            cuda = match.group(1)
    return gpus, driver, cuda


# --------------------------------------------------------------------------- hashing


def file_sha256(path: str | Path, mode: str = "partial",
                partial_bytes: int = PARTIAL_BYTES) -> tuple[str, str]:
    """Hash a file; returns (hexdigest, sha256_mode actually used).

    mode='full' hashes the whole file. mode='partial' hashes a size-tagged header plus the first
    and last halves of 'partial_bytes' (default 64 MiB => first + last 32 MiB) and returns
    mode 'partial'. mode='none' skips hashing and returns ('', 'none').
    """
    path = Path(path)
    normalized = (mode or "partial").strip().lower()
    if normalized not in _HASH_MODES:
        raise ValueError(f"unknown sha256 mode: {mode!r} (expected one of {_HASH_MODES})")
    if normalized == "none":
        return "", "none"
    size = path.stat().st_size
    digest = hashlib.sha256()
    if normalized == "full" or size <= partial_bytes:
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
        return digest.hexdigest(), "full"
    half = max(partial_bytes // 2, 1)
    digest.update(f"agx-partial:{size}:".encode("ascii"))
    with path.open("rb") as handle:
        digest.update(handle.read(half))
        handle.seek(max(0, size - half))
        digest.update(handle.read(half))
    return digest.hexdigest(), "partial"


# --------------------------------------------------------------------------- host


def parse_wslconfig(path: Path | None = None) -> dict[str, Any]:
    """Parse %USERPROFILE%\\.wslconfig (INI style) into {'section': {'key': 'value'}}.

    Returns {} when the file is absent or unreadable.  Section and key names are lower-cased;
    values are kept as written so 'memory=32GB' survives verbatim.
    """
    target = Path(path) if path is not None else Path.home() / ".wslconfig"
    try:
        text = target.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return {}
    if not any(line.strip().startswith("[") for line in text.splitlines()):
        text = "[defaults]\n" + text
    parser = ConfigParser(interpolation=None, strict=False, allow_no_value=True)
    try:
        parser.read_string(text)
    except ConfigParserError:
        return {}
    result: dict[str, Any] = {}
    for section in parser.sections():
        values: dict[str, Any] = {}
        for key, value in parser.items(section):
            if value is not None:
                values[key.lower()] = value.strip()
        result[section.lower()] = values
    return result


def _disk_free_gb(anchors: list[str]) -> dict[str, float]:
    free: dict[str, float] = {}
    for anchor in anchors:
        if not anchor:
            continue
        key = anchor.rstrip("\\/") or anchor
        if key in free:
            continue
        try:
            usage = shutil.disk_usage(anchor)
        except OSError:
            continue
        free[key] = round(usage.free / float(1 << 30), 2)
    return free


def _powershell_version() -> str:
    process = _run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         "$PSVersionTable.PSVersion.ToString()"],
        timeout_s=10.0,
    )
    if process is None or process.returncode != 0:
        return ""
    output = (process.stdout or "").strip()
    return output.splitlines()[0].strip() if output else ""


def host_fingerprint() -> HostFingerprint:
    """Collect host inventory (CPU/RAM/GPU/driver/CUDA/.wslconfig/PowerShell/free disk)."""
    try:
        os_name = (platform.system() + " " + platform.release()).strip()
        if platform.version():
            os_name = os_name + " (" + platform.version() + ")"
    except Exception:  # pragma: no cover - platform introspection is effectively infallible
        os_name = ""
    try:
        cpu = platform.processor() or platform.machine()
    except Exception:  # pragma: no cover
        cpu = ""
    try:
        logical_cpus = psutil.cpu_count(logical=True) or 0
    except Exception:  # pragma: no cover
        logical_cpus = 0
    try:
        ram_gb = round(psutil.virtual_memory().total / float(1 << 30), 2)
    except Exception:  # pragma: no cover
        ram_gb = 0.0
    try:
        gpus, driver, cuda = _gpu_inventory()
    except Exception:  # pragma: no cover
        gpus, driver, cuda = [], "", ""
    try:
        wslconfig = parse_wslconfig()
    except Exception:  # pragma: no cover
        wslconfig = {}
    try:
        powershell = _powershell_version()
    except Exception:  # pragma: no cover
        powershell = ""
    try:
        anchors = [REPO_ROOT.anchor, model_root().anchor, Path.home().anchor]
        free_disk = _disk_free_gb(anchors)
    except Exception:  # pragma: no cover
        free_disk = {}
    try:
        hostname = platform.node()
    except Exception:  # pragma: no cover
        hostname = ""
    return HostFingerprint(
        hostname=hostname,
        os=os_name,
        cpu=cpu,
        logical_cpus=int(logical_cpus),
        ram_gb=float(ram_gb),
        gpu=gpus,
        driver=driver,
        cuda=cuda,
        wslconfig=wslconfig,
        powershell=powershell,
        free_disk_gb=free_disk,
    )


# --------------------------------------------------------------------------- fingerprint


def collect_fingerprint(*, run_id: str = "", experiment: str = "",
                        engines: list[dict] | None = None,
                        models: list[dict] | None = None, task_bank_hash: str = "",
                        notes: list[str] | None = None, samples: int = 2,
                        sample_interval_s: float = 1.0,
                        hash_mode: str = "partial") -> Fingerprint:
    """Build the run Fingerprint from engine/model descriptor dicts.

    Engine dicts: {name, binary, args, port, backend, host}; a pre-computed 'flags' list and
    'version'/'commit' strings are accepted too (that is what an EngineFingerprint dump looks
    like).  Model dicts: {name, path, quant} (optionally mmproj / extra keys).  Missing binaries
    and model files are recorded in 'notes' instead of raising, so a fingerprint can always be
    written.
    """
    normalized_mode = (hash_mode or "partial").strip().lower()
    if normalized_mode not in _HASH_MODES:
        raise ValueError(f"unknown hash_mode: {hash_mode!r} (expected one of {_HASH_MODES})")

    note_list: list[str] = []

    def add_note(message: str) -> None:
        if message and message not in note_list:
            note_list.append(message)

    for note in notes or []:
        add_note(str(note))
    if normalized_mode == "partial":
        add_note(
            f"model sha256_mode=partial: first+last {PARTIAL_BYTES // 2 // (1 << 20)} MiB "
            f"for files larger than {PARTIAL_BYTES // (1 << 20)} MiB "
            "(smaller files are hashed fully)"
        )

    host = host_fingerprint()

    engine_fingerprints: list[EngineFingerprint] = []
    for spec in engines or []:
        spec = dict(spec)
        name = str(spec.get("name") or Path(str(spec.get("binary") or "")).stem or "engine")
        binary = str(spec.get("binary") or "")
        backend = str(spec.get("backend") or "llama_server")
        if backend not in VALID_BACKENDS:
            add_note(f"engine {name}: unknown backend {backend!r} recorded as llama_server")
            backend = "llama_server"
        provided_version = str(spec.get("version") or "")
        provided_commit = str(spec.get("commit")) if spec.get("commit") else None
        if provided_version:
            version, commit = provided_version, provided_commit
        else:
            version, commit = engine_version(binary) if binary else ("", None)
        if binary and not version:
            add_note(f"engine {name}: version unavailable from {binary}")
        raw_flags = spec.get("args")
        if raw_flags is None:
            raw_flags = spec.get("flags")
        engine_fingerprints.append(
            EngineFingerprint(
                name=name,
                backend=backend,
                binary=binary,
                version=version,
                commit=commit,
                flags=[str(argument) for argument in (raw_flags or [])],
                host=str(spec.get("host") or ""),
                port=_int_or_none(spec.get("port")),
            )
        )

    model_fingerprints: list[ModelFingerprint] = []
    for spec in models or []:
        spec = dict(spec)
        raw_path = str(spec.get("path") or "")
        path = Path(raw_path)
        name = str(spec.get("name") or path.stem or "model")
        size = 0
        try:
            if path.is_file():
                size = path.stat().st_size
        except OSError:
            size = 0
        digest: str | None = None
        used_mode = "none"
        if normalized_mode != "none" and raw_path:
            try:
                digest_value, used_mode = file_sha256(path, mode=normalized_mode)
                digest = digest_value or None
            except (OSError, ValueError) as exc:
                add_note(f"model {name}: sha256 unavailable ({type(exc).__name__}: {exc})")
                digest = None
                used_mode = "none"
        if not path.is_file():
            add_note("model {}: file not found: {}".format(name, raw_path or "<empty path>"))
        extra = {
            key: value
            for key, value in spec.items()
            if key not in {"name", "path", "quant", "mmproj"}
        }
        model_fingerprints.append(
            ModelFingerprint(
                name=name,
                path=raw_path,
                size_bytes=size,
                quant=str(spec.get("quant") or ""),
                sha256=digest,
                sha256_mode=used_mode,
                mmproj=spec.get("mmproj") or None,
                extra=extra,
            )
        )

    gpu_samples: list[GpuSample] = []
    sample_count = max(0, int(samples))
    for index in range(sample_count):
        sample = nvidia_smi_sample()
        if sample is not None:
            gpu_samples.append(sample)
        if index + 1 < sample_count and sample_interval_s > 0:
            time.sleep(float(sample_interval_s))
    if sample_count and not gpu_samples:
        add_note("nvidia-smi unavailable: no GPU samples captured")

    return Fingerprint(
        run_id=run_id,
        experiment=experiment,
        task_bank_hash=task_bank_hash,
        host=host,
        engines=engine_fingerprints,
        models=model_fingerprints,
        gpu_samples=gpu_samples,
        notes=note_list,
    )


def write_fingerprint(fp: Fingerprint, path: Path) -> Path:
    """Write the fingerprint JSON (UTF-8, indented) and return the path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(fp.model_dump(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return path
