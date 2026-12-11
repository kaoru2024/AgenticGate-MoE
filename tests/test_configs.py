"""Static validation of the shipped configs (lead-owned)."""

from __future__ import annotations

from pathlib import Path

import pytest

from common.config import load_yaml
from common.paths import repo_path

ENGINE_DIR = repo_path("configs", "engine")
EXPERIMENT_DIR = repo_path("configs", "experiments")


def _engine_configs() -> list[Path]:
    return sorted(ENGINE_DIR.glob("*.yaml"))


def test_engine_configs_exist():
    assert len(_engine_configs()) >= 8


@pytest.mark.parametrize("path", _engine_configs(), ids=lambda p: p.stem)
def test_engine_config_shape(path: Path):
    cfg = load_yaml(path)
    assert cfg["id"]
    assert cfg["backend"] in {"llama_server", "vllm", "strata", "openai_compat"}
    assert isinstance(cfg["host"], str) and cfg["host"]
    assert 1 <= int(cfg["port"]) <= 65535
    assert cfg["model"]["alias"]
    if cfg["backend"] == "llama_server":
        assert not cfg.get("external"), "llama_server configs are managed locally"
        assert "VAULT" not in cfg["model"]["path"]
        assert cfg["model"]["path"].startswith("../models") or "$" in cfg["model"]["path"]
        for forbidden in ("--mmap",):
            assert forbidden not in cfg.get("args", [])
    if cfg.get("external"):
        assert cfg["backend"] in {"vllm", "strata", "openai_compat"}


def test_any_llamacpp_config_has_metrics():
    managed = [load_yaml(p) for p in _engine_configs() if load_yaml(p)["backend"] == "llama_server"]
    assert managed
    assert all(cfg.get("metrics", {}).get("enabled") for cfg in managed)


def test_experiment_matrices_are_well_formed():
    files = sorted(EXPERIMENT_DIR.glob("*.yaml"))
    assert {p.stem[0] for p in files} >= {"a", "b", "c"}
    for path in files:
        cfg = load_yaml(path)
        assert cfg["id"] in {"A", "B", "C"}
        assert cfg["blocks"], f"{path} has no blocks"
        assert cfg["seeds"], f"{path} has no seeds"
        for block in cfg["blocks"]:
            assert block["engines"], f"{path}:{block['name']} has no engines"
            assert block["arms"], f"{path}:{block['name']} has no arms"


def test_models_registry_paths_are_off_repo():
    cfg = load_yaml(repo_path("configs", "models.yaml"))
    assert cfg["schema"] == "agx-models/1"
    assert cfg["root"].startswith("../") or "$" in str(cfg["root"])
    for name, entry in cfg["models"].items():
        assert entry["repo"].count("/") == 1, name
        assert entry["quant"], name
        assert "dir" in entry and entry["dir"].startswith(cfg["root"]), name


def test_gateway_config_loads():
    cfg = load_yaml(repo_path("configs", "gateway.yaml"))
    assert cfg["model_alias"]
    for guard in ("history_loss", "loop_breaker", "schema_guard", "effort_router"):
        assert guard in cfg["guards"]
    assert cfg["guards"]["schema_guard"]["strip_upstream_grammar"] is True
