"""Shared pytest fixtures.

Keep these dependency-free: no GPU, no model, no Docker, no network.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


@pytest.fixture()
def repo_root() -> Path:
    return REPO_ROOT


@pytest.fixture()
def python_exe() -> str:
    return sys.executable


@pytest.fixture()
def tmp_results(tmp_path: Path) -> Path:
    out = tmp_path / "results"
    out.mkdir()
    return out
