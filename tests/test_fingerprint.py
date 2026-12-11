"""Tests for fingerprint collection (no GPU, no model downloads, no network)."""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
from pathlib import Path
from subprocess import CompletedProcess

import httpx
import pytest

from eval_harness import fingerprint
from eval_harness import metrics as metrics_module
from eval_harness.fingerprint import (
    collect_fingerprint,
    engine_version,
    file_sha256,
    host_fingerprint,
    nvidia_smi_sample,
    parse_engine_version,
    parse_wslconfig,
    write_fingerprint,
)
from eval_harness.models import Fingerprint


def test_parse_engine_version_named_commit() -> None:
    assert parse_engine_version("version: 1.1.1-dev (build 12977, commit 1579b0254)") == (
        "1.1.1-dev",
        "1579b0254",
    )


def test_parse_engine_version_llama_cpp_style() -> None:
    assert parse_engine_version("version: 9580 (b4e3dc613)\n") == ("9580", "b4e3dc613")
    assert parse_engine_version("llama-server version: 9580 (b4e3dc613)") == ("9580", "b4e3dc613")
    assert parse_engine_version("vLLM 0.6.3") == ("0.6.3", None)
    assert parse_engine_version("unparseable text") == ("", None)
    assert parse_engine_version("") == ("", None)


def test_engine_version_parses_real_interpreter_and_missing_binary() -> None:
    version, commit = engine_version(sys.executable)

    assert version.startswith("3.")
    assert commit is None
    assert engine_version("") == ("", None)
    assert engine_version("definitely-not-a-real-binary-agx") == ("", None)


def test_engine_version_queries_binary_with_version_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake_run(argv, timeout_s: float = 10.0):
        calls.append(list(argv))
        return CompletedProcess(argv, 0, "version: 9580 (b4e3dc613)\n", "")

    monkeypatch.setattr(fingerprint, "_run", fake_run)

    assert engine_version("C:\\AI\\llama-server.exe") == ("9580", "b4e3dc613")
    assert calls == [["C:\\AI\\llama-server.exe", "--version"]]


def test_file_sha256_full_matches_hashlib(tmp_path: Path) -> None:
    data = b"agenticgate-model-bytes" * 37
    path = tmp_path / "model.gguf"
    path.write_bytes(data)

    digest, mode = file_sha256(path, mode="full")

    assert digest == hashlib.sha256(data).hexdigest()
    assert mode == "full"


def test_file_sha256_small_file_upgrades_partial_to_full(tmp_path: Path) -> None:
    data = b"x" * 100
    path = tmp_path / "small.gguf"
    path.write_bytes(data)

    digest, mode = file_sha256(path, mode="partial", partial_bytes=1 << 20)

    assert mode == "full"
    assert digest == hashlib.sha256(data).hexdigest()


def test_file_sha256_partial_hashes_first_and_last_chunks(tmp_path: Path) -> None:
    data = bytes(range(100))
    path = tmp_path / "large.gguf"
    path.write_bytes(data)
    expected = hashlib.sha256()
    expected.update(f"agx-partial:{len(data)}:".encode("ascii"))
    expected.update(data[:16])
    expected.update(data[-16:])

    digest, mode = file_sha256(path, mode="partial", partial_bytes=32)

    assert mode == "partial"
    assert digest == expected.hexdigest()
    assert digest != hashlib.sha256(data).hexdigest()
    assert file_sha256(path, mode="partial", partial_bytes=32) == (digest, mode)


def test_file_sha256_none_mode_and_errors(tmp_path: Path) -> None:
    path = tmp_path / "model.gguf"
    path.write_bytes(b"abc")

    assert file_sha256(path, mode="none") == ("", "none")
    with pytest.raises(ValueError, match="unknown sha256 mode"):
        file_sha256(path, mode="bogus")
    with pytest.raises(FileNotFoundError):
        file_sha256(tmp_path / "missing.gguf")


def _nvidia_run(output: str, returncode: int = 0):
    def fake_run(argv, timeout_s: float = 10.0):
        return CompletedProcess(argv, returncode, output, "")

    return fake_run


def test_nvidia_smi_sample_parses_csv(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake_run(argv, timeout_s: float = 10.0):
        calls.append(list(argv))
        return CompletedProcess(
            argv, 0,
            "2026/12/09 16:00:00.000, 55, 1800, 9500, 120.50, 130.00, 4096, 42\n", "",
        )

    monkeypatch.setattr(fingerprint, "_run", fake_run)

    sample = nvidia_smi_sample()

    assert sample is not None
    assert sample.temp_c == 55.0
    assert sample.sm_clock_mhz == 1800
    assert sample.mem_clock_mhz == 9500
    assert sample.power_w == 120.5
    assert sample.power_limit_w == 130.0
    assert sample.mem_used_mib == 4096
    assert sample.utilization_pct == 42.0
    assert calls and calls[0][1].startswith("--query-gpu=")
    assert "--format=csv,noheader,nounits" in calls[0]


def test_nvidia_smi_sample_handles_na_and_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        fingerprint, "_run",
        _nvidia_run("t, [N/A], [N/A], 9500, [N/A], [N/A], 4096, [N/A]\n"),
    )
    sample = nvidia_smi_sample()
    assert sample is not None
    assert sample.temp_c is None
    assert sample.sm_clock_mhz is None
    assert sample.power_w is None
    assert sample.mem_clock_mhz == 9500

    monkeypatch.setattr(fingerprint, "_run", _nvidia_run("", returncode=1))
    assert nvidia_smi_sample() is None


def test_parse_wslconfig_reads_ini_sections(tmp_path: Path) -> None:
    config = tmp_path / ".wslconfig"
    config.write_text(
        "[wsl2]\nmemory=32GB\nprocessors=16\nnestedVirtualization=true\n",
        encoding="utf-8",
    )

    parsed = parse_wslconfig(config)

    assert parsed == {
        "wsl2": {"memory": "32GB", "processors": "16", "nestedvirtualization": "true"}
    }


def test_parse_wslconfig_missing_file_and_bare_keys(tmp_path: Path) -> None:
    assert parse_wslconfig(tmp_path / "absent") == {}

    bare = tmp_path / "bare.wslconfig"
    bare.write_text("memory=8GB\n", encoding="utf-8")
    assert parse_wslconfig(bare) == {"defaults": {"memory": "8GB"}}


def test_host_fingerprint_reports_host_fields() -> None:
    host = host_fingerprint()

    assert host.hostname
    assert host.logical_cpus >= 1
    assert host.ram_gb > 0
    assert isinstance(host.gpu, list)
    assert isinstance(host.wslconfig, dict)
    assert host.free_disk_gb
    assert all(isinstance(value, float) for value in host.free_disk_gb.values())


def _fake_run(argv, timeout_s: float = 10.0):
    command = str(argv[0]).lower()
    if command.endswith("llama-server.exe"):
        return CompletedProcess(argv, 0, "version: 9580 (b4e3dc613)\n", "")
    if "nvidia-smi" in command:
        if any(str(argument).startswith("--query-gpu=timestamp") for argument in argv):
            return CompletedProcess(
                argv, 0,
                "2026/12/09 16:00:00.000, 55, 1800, 9500, 120.50, 130.00, 4096, 42\n", "",
            )
        if any(str(argument).startswith("--query-gpu=name") for argument in argv):
            return CompletedProcess(
                argv, 0, "NVIDIA GeForce RTX 3080 Laptop GPU, 610.47, 16384 MiB, 8.6\n", "",
            )
        return CompletedProcess(
            argv, 0, "| NVIDIA-SMI 610.47  Driver Version: 610.47  CUDA Version: 13.3 |\n", "",
        )
    return CompletedProcess(argv, 1, "", "")


def test_collect_fingerprint_assembles_engine_model_and_gpu(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fingerprint, "_run", _fake_run)
    model_path = tmp_path / "model.gguf"
    model_data = b"gguf" * 250
    model_path.write_bytes(model_data)

    fp = collect_fingerprint(
        run_id="run-1",
        experiment="A",
        engines=[{
            "name": "llama-iq4xs",
            "binary": "C:\\AI\\llama.cpp\\llama-server.exe",
            "args": ["--ctx-size", "2048", "--n-gpu-layers", "99"],
            "port": 8080,
            "backend": "llama_server",
            "host": "127.0.0.1",
        }],
        models=[{"name": "smoke", "path": str(model_path), "quant": "Q4_K_M"}],
        task_bank_hash="bank123",
        notes=["interleaved runs"],
        samples=2,
        sample_interval_s=0,
        hash_mode="full",
    )

    assert isinstance(fp, Fingerprint)
    assert fp.run_id == "run-1"
    assert fp.experiment == "A"
    assert fp.task_bank_hash == "bank123"
    assert "interleaved runs" in fp.notes
    assert len(fp.engines) == 1
    engine = fp.engines[0]
    assert engine.name == "llama-iq4xs"
    assert engine.version == "9580"
    assert engine.commit == "b4e3dc613"
    assert engine.flags == ["--ctx-size", "2048", "--n-gpu-layers", "99"]
    assert engine.port == 8080
    assert engine.backend == "llama_server"
    assert len(fp.models) == 1
    model = fp.models[0]
    assert model.path == str(model_path)
    assert model.size_bytes == len(model_data)
    assert model.quant == "Q4_K_M"
    assert model.sha256 == hashlib.sha256(model_data).hexdigest()
    assert model.sha256_mode == "full"
    assert len(fp.gpu_samples) == 2
    assert fp.gpu_samples[0].temp_c == 55.0
    assert fp.host.driver == "610.47"
    assert fp.host.cuda == "13.3"
    assert fp.host.gpu and fp.host.gpu[0]["name"].startswith("NVIDIA")


def test_collect_fingerprint_records_missing_model_and_partial_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fingerprint, "_run", _fake_run)

    fp = collect_fingerprint(
        models=[{"name": "missing", "path": str(tmp_path / "nope.gguf"), "quant": "Q4_K_M"}],
        samples=0,
        hash_mode="partial",
    )

    assert fp.models[0].sha256 is None
    assert fp.models[0].sha256_mode == "none"
    assert fp.models[0].size_bytes == 0
    assert any("file not found" in note for note in fp.notes)
    assert any("sha256_mode=partial" in note for note in fp.notes)
    assert fp.gpu_samples == []


def test_collect_fingerprint_unknown_backend_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fingerprint, "_run", _fake_run)

    fp = collect_fingerprint(
        engines=[{"name": "odd", "binary": "C:\\AI\\other.exe", "backend": "tensorrt"}],
        samples=0,
    )

    assert fp.engines[0].backend == "llama_server"
    assert any("unknown backend" in note for note in fp.notes)
    with pytest.raises(ValueError, match="unknown hash_mode"):
        collect_fingerprint(hash_mode="bogus", samples=0)


def test_write_fingerprint_round_trips_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fingerprint, "_run", _fake_run)
    fp = collect_fingerprint(run_id="run-2", samples=0, hash_mode="none")
    out = tmp_path / "nested" / "fingerprint.json"

    returned = write_fingerprint(fp, out)

    assert returned == out
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "agx-fingerprint/1"
    assert payload["run_id"] == "run-2"
    reloaded = Fingerprint.model_validate(payload)
    assert reloaded.run_id == fp.run_id
    assert reloaded.host.hostname == fp.host.hostname

# --------------------------------------------------------------------------- metrics.py
# metrics.py belongs to this workstream but tests/test_metrics.py is not within this task's file
# scope, so its contract surface (Prometheus parsing, scrape, HostSampler) is covered here.


def test_parse_prometheus_text_handles_help_type_labels_and_noise() -> None:
    text = (
        "# HELP agx_requests_total total requests\n"
        "# TYPE agx_requests_total counter\n"
        'agx_requests_total{status="ok",arm="baseline"} 3\n'
        'agx_requests_total{arm="gateway",status="error"} 1\n'
        "up 1\n"
        "llamacpp:prompt_tokens_total 4096\n"
        'agx_ttft_seconds_bucket{le="0.1"} 5\n'
        "nan_metric NaN\n"
        "inf_metric +Inf\n"
        "metric_with_timestamp 7 1700000000\n"
        "broken line without value\n"
        "\n"
    )

    parsed = metrics_module.parse_prometheus_text(text)

    assert parsed['agx_requests_total{arm="baseline",status="ok"}'] == 3.0
    assert parsed['agx_requests_total{arm="gateway",status="error"}'] == 1.0
    assert parsed["up"] == 1.0
    assert parsed["llamacpp:prompt_tokens_total"] == 4096.0
    assert parsed['agx_ttft_seconds_bucket{le="0.1"}'] == 5.0
    assert parsed["metric_with_timestamp"] == 7.0
    assert math.isnan(parsed["nan_metric"])
    assert parsed["inf_metric"] == math.inf
    assert "broken" not in parsed
    assert metrics_module.parse_prometheus_text("") == {}


async def test_scrape_metrics_fetches_and_parses(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(200, text="agx_host_up 1\n")

    monkeypatch.setattr(metrics_module, "_TRANSPORT", httpx.MockTransport(handler))

    parsed = await metrics_module.scrape_metrics("http://engine.local:8080/", path="metrics")

    assert captured["url"] == "http://engine.local:8080/metrics"
    assert parsed == {"agx_host_up": 1.0}


async def test_scrape_metrics_raises_on_http_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="unavailable")

    monkeypatch.setattr(metrics_module, "_TRANSPORT", httpx.MockTransport(handler))

    with pytest.raises(httpx.HTTPStatusError):
        await metrics_module.scrape_metrics("http://engine.local:8080")


class _FakeMemory:
    total = 64 * 1024 ** 3
    available = 32 * 1024 ** 3
    cached = None  # Windows psutil has no cached counter


def test_host_sampler_returns_contract_gauges(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(argv, timeout_s: float = 10.0):
        if any("PagesInputPersec" in str(argument) for argument in argv):
            return CompletedProcess(argv, 0, "123456\r\n", "")
        return CompletedProcess(argv, 0, "55, 120.50, 1800\n", "")

    monkeypatch.setattr(metrics_module, "_run", fake_run)
    monkeypatch.setattr(metrics_module.psutil, "virtual_memory", lambda: _FakeMemory())

    values = metrics_module.HostSampler().sample()

    assert set(values) == set(metrics_module.HOST_METRIC_NAMES)
    assert all(isinstance(value, float) for value in values.values())
    assert values["agx_host_mem_available_bytes"] == float(32 * 1024 ** 3)
    assert values["agx_host_mem_cached_bytes"] == 0.0
    assert values["agx_gpu_temp_celsius"] == 55.0
    assert values["agx_gpu_power_watts"] == 120.5
    assert values["agx_gpu_sm_clock_mhz"] == 1800.0
    assert values["agx_host_pgmajfault_total"] == (123456.0 if os.name == "nt" else 0.0)


def test_host_sampler_degrades_to_zeros_without_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args, **kwargs):
        raise RuntimeError("probe unavailable")

    monkeypatch.setattr(metrics_module, "_run", boom)
    monkeypatch.setattr(metrics_module.psutil, "virtual_memory", boom)

    values = metrics_module.HostSampler().sample()

    assert values == {name: 0.0 for name in metrics_module.HOST_METRIC_NAMES}

def test_collect_fingerprint_accepts_engine_fingerprint_dump(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """cli._engine_artifacts passes an EngineFingerprint dump (flags/version/commit keys)."""
    monkeypatch.setattr(fingerprint, "_run", _fake_run)

    fp = collect_fingerprint(
        engines=[{
            "name": "llama-iq4xs",
            "backend": "llama_server",
            "binary": "C:\\AI\\llama.cpp\\llama-server.exe",
            "version": "9580",
            "commit": "b4e3dc613",
            "flags": ["--ctx-size", "32768", "--n-gpu-layers", "99"],
            "host": "127.0.0.1",
            "port": 8080,
            "started_at": 1700000000.0,
            "startup_s": 12.5,
        }],
        samples=0,
        hash_mode="none",
    )

    engine = fp.engines[0]
    assert engine.version == "9580"
    assert engine.commit == "b4e3dc613"
    assert engine.flags == ["--ctx-size", "32768", "--n-gpu-layers", "99"]
    assert engine.port == 8080
    assert engine.backend == "llama_server"
    assert not any("version unavailable" in note for note in fp.notes)
