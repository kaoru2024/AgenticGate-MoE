"""EngineManager tests: config parsing, argv construction, VRAM guard, health-only externals."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml

from eval_harness.engine import (
    EngineConflict,
    EngineManager,
    EngineUnavailable,
    _parse_prometheus_simple,
    parse_engine_version,
)


@pytest.fixture(autouse=True)
def isolated_results(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("AGX_RESULTS_DIR", str(tmp_path / "results"))
    return tmp_path / "results"


def make_config(tmp_path: Path, **overrides):
    config = {
        "id": "llama-test",
        "backend": "llama_server",
        "binary": str(tmp_path / "llama-server.exe"),
        "host": "127.0.0.1",
        "port": 18080,
        "model": {
            "path": str(tmp_path / "model.gguf"),
            "alias": "qwen-test-iq4xs",
            "quant": "UD-IQ4_XS",
        },
        "args": ["--ctx-size", "4096", "--n-gpu-layers", "99"],
        "metrics": {"enabled": True, "path": "/metrics"},
        "startup_timeout_s": 5,
        "env": {"AGX_GT": "1"},
        "tags": {"track": "A"},
    }
    config.update(overrides)
    return config


def test_build_argv_llama_server(tmp_path: Path) -> None:
    config = make_config(tmp_path)
    manager = EngineManager(config)
    argv = manager.build_argv()
    assert argv[0] == config["binary"]
    assert argv[1:1 + len(config["args"])] == config["args"]
    assert argv[1 + len(config["args"]):] == [
        "--model", config["model"]["path"],
        "--alias", "qwen-test-iq4xs",
        "--host", "127.0.0.1",
        "--port", "18080",
        "--metrics",
    ]
    assert manager.url == "http://127.0.0.1:18080"
    assert manager.engine_id == "llama-test"
    assert manager.model_alias == "qwen-test-iq4xs"


def test_build_argv_without_metrics_and_strata(tmp_path: Path) -> None:
    manager = EngineManager(make_config(tmp_path, metrics={"enabled": False}))
    assert "--metrics" not in manager.build_argv()
    strata = EngineManager({"id": "s", "backend": "strata", "args": ["run", "--flag", "x"]})
    assert strata.build_argv() == ["run", "--flag", "x"]


def test_config_from_yaml_with_env_expansion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGX_GT_MODEL", str(tmp_path / "models"))
    path = tmp_path / "engine.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "id": "yaml-engine",
                "backend": "llama_server",
                "binary": str(tmp_path / "bin" / "llama-server.exe"),
                "model": {"path": "${AGX_GT_MODEL}/qwen.gguf", "alias": "al"},
                "args": [],
            }
        ),
        encoding="utf-8",
    )
    manager = EngineManager(path)
    assert manager.engine_id == "yaml-engine"
    assert Path(manager.model_path) == tmp_path / "models" / "qwen.gguf"


def test_config_errors(tmp_path: Path) -> None:
    with pytest.raises(EngineUnavailable):
        EngineManager(tmp_path / "missing.yaml")
    with pytest.raises(EngineUnavailable):
        EngineManager({"id": "x", "backend": "quantum"})
    with pytest.raises(EngineUnavailable):
        EngineManager({})


def test_guard_passes_when_gpu_free(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = EngineManager(make_config(tmp_path))
    monkeypatch.setattr(manager, "_query_compute_apps", lambda: [])
    monkeypatch.setattr(manager, "_other_managed_pids", lambda: [])
    manager.guard()  # must not raise


def test_guard_refuses_foreign_vram(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = EngineManager(make_config(tmp_path))
    monkeypatch.setattr(manager, "_other_managed_pids", lambda: [])
    monkeypatch.setattr(manager, "_query_compute_apps", lambda: [(987654, 7000)])
    with pytest.raises(EngineConflict, match="VRAM"):
        manager.guard()
    manager.force = True
    manager.guard()  # force bypasses the guard
    monkeypatch.setattr(manager, "_query_compute_apps", lambda: [(987654, 4000)])
    manager.force = False
    manager.guard()  # 4000 MiB is below the 5120 MiB default threshold


def test_guard_ignores_own_pid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = EngineManager(make_config(tmp_path))
    manager._pid = os.getpid()
    monkeypatch.setattr(manager, "_other_managed_pids", lambda: [])
    monkeypatch.setattr(manager, "_query_compute_apps", lambda: [(os.getpid(), 9000)])
    manager.guard()


def test_guard_refuses_other_managed_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = EngineManager(make_config(tmp_path))
    monkeypatch.setattr(manager, "_other_managed_pids", lambda: [("other-engine", 1234)])
    monkeypatch.setattr(manager, "_query_compute_apps", lambda: [])
    with pytest.raises(EngineConflict, match="another managed engine"):
        manager.guard()


def test_start_refuses_occupied_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = make_config(tmp_path)
    Path(config["binary"]).write_bytes(b"stub")
    manager = EngineManager(config)
    monkeypatch.setattr(manager, "_query_compute_apps", lambda: [])
    monkeypatch.setattr(manager, "_port_open", lambda: True)
    with pytest.raises(EngineConflict) as error:
        manager.start()
    assert "already in use" in str(error.value)


def test_start_missing_binary_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = EngineManager(make_config(tmp_path))
    monkeypatch.setattr(manager, "_query_compute_apps", lambda: [])
    monkeypatch.setattr(manager, "_other_managed_pids", lambda: [])
    with pytest.raises(EngineUnavailable, match="binary"):
        manager.start()


def test_external_engine_is_health_checked_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = EngineManager(make_config(tmp_path, external=True))
    monkeypatch.setattr(manager, "_health_ok", lambda: True)
    monkeypatch.setattr(manager, "_probe_version", lambda: ("9580", "b4e3dc613"))
    fingerprint = manager.start()
    assert fingerprint.name == "llama-test"
    assert fingerprint.backend == "llama_server"
    assert fingerprint.version == "9580"
    assert fingerprint.commit == "b4e3dc613"
    status = manager.status()
    assert status["running"] is True
    assert status["external"] is True
    assert status["port"] == 18080
    monkeypatch.setattr(manager, "_health_ok", lambda: False)
    with pytest.raises(EngineUnavailable, match="not healthy"):
        manager.start()


def test_status_when_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = EngineManager(make_config(tmp_path))
    monkeypatch.setattr(manager, "_health_ok", lambda: False)
    status = manager.status()
    assert status["running"] is False
    assert status["pid"] is None
    assert status["port"] == 18080
    assert status["vram_mib"] is None
    assert status["uptime_s"] == 0.0
    assert status["model"] == "qwen-test-iq4xs"
    manager.stop()  # stopping a stopped engine is a no-op


def test_metrics_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = EngineManager(make_config(tmp_path))
    text = "# HELP llamacpp:prompt_tokens_total total\nllamacpp:prompt_tokens_total 10\nllamacpp:kv_cache_usage_ratio 0.5\n"
    monkeypatch.setattr(manager, "_fetch_metrics_text", lambda: text)
    assert manager.metrics_snapshot() == {
        "llamacpp:prompt_tokens_total": 10.0,
        "llamacpp:kv_cache_usage_ratio": 0.5,
    }


def test_metrics_snapshot_unreachable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manager = EngineManager(make_config(tmp_path))

    def boom() -> str:
        raise OSError("connection refused")

    monkeypatch.setattr(manager, "_fetch_metrics_text", boom)
    assert manager.metrics_snapshot() == {}


def test_parse_engine_version() -> None:
    assert parse_engine_version("version: 9580 (b4e3dc613)\nbuilt with gcc") == ("9580", "b4e3dc613")
    assert parse_engine_version("llama-server 9580") == ("9580", None)
    assert parse_engine_version("unknown") == ("", None)


def test_simple_prometheus_parser() -> None:
    parsed = _parse_prometheus_simple("# TYPE x gauge\nx 1.5\nbroken line without value\n")
    assert parsed == {"x": 1.5}
