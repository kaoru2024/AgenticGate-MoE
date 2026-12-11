"""AgenticGate-MoE OpenAI-compatible local gateway (CONTRACT section 4)."""

from __future__ import annotations

from typing import Any

__version__ = "0.1.0"

__all__ = ["__version__", "create_app"]


def create_app(config: Any = None, engine: Any = None) -> Any:
    """Create the FastAPI app lazily so importing the package stays cheap."""
    from .app import create_app as _create_app

    return _create_app(config=config, engine=engine)
