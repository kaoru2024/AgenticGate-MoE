"""Path resolution shared by the gateway, the eval harness and scripts.

Everything local-first: models live outside the repository (set AGX_MODEL_ROOT; default: models/),
results are written under results/ unless AGX_RESULTS_DIR says otherwise.
"""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_MODEL_ROOT = Path(os.environ.get("AGX_MODEL_ROOT", "../models"))


def repo_path(*parts: str) -> Path:
    """Resolve a path relative to the repository root."""
    return REPO_ROOT.joinpath(*parts)


def model_root() -> Path:
    """Directory that holds local model weights (default: D: drive)."""
    return Path(os.environ.get("AGX_MODEL_ROOT", str(DEFAULT_MODEL_ROOT)))


def results_root() -> Path:
    """Directory for run artifacts; created on demand."""
    path = Path(os.environ.get("AGX_RESULTS_DIR", str(REPO_ROOT / "results")))
    path.mkdir(parents=True, exist_ok=True)
    return path


def tasks_root() -> Path:
    return Path(os.environ.get("AGX_TASKS_DIR", str(REPO_ROOT / "tasks")))


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_dotenv(path: Path | None = None) -> None:
    """Tiny .env loader (no dependency): KEY=VALUE lines, '#' comments, no expansion."""
    env_file = path or REPO_ROOT / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key and key not in os.environ:
            os.environ[key] = value.strip().strip('"').strip("'")
