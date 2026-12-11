"""Experiment matrix expansion (one plan item per block x arm x engine x seeds x task subset)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def _as_list(value: Any) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _as_int_list(value: Any, default: list[int] | None = None) -> list[int]:
    items = _as_list(value)
    result: list[int] = []
    for item in items:
        try:
            result.append(int(item))
        except (TypeError, ValueError):
            continue
    return result or list(default if default is not None else [1])


def _default_engine_config(engine_id: str) -> str:
    """Map an engine id to configs/engine/<id>.yaml when that file exists."""
    if not engine_id:
        return ""
    try:
        from common.paths import repo_path

        candidate = repo_path("configs", "engine", f"{engine_id}.yaml")
        if candidate.exists():
            return str(candidate)
    except Exception:
        pass
    return ""


def _engine_fields(engine: Any) -> tuple[str, str, str | None]:
    """Return (engine_id, engine_config_path, base_url_override)."""
    if isinstance(engine, dict):
        engine_id = str(engine.get("id") or engine.get("name") or engine.get("engine_id") or "")
        config = engine.get("config") or engine.get("path") or engine.get("engine_config") or ""
        base_url = engine.get("base_url") or engine.get("url")
        if not engine_id:
            engine_id = Path(str(config)).stem if config else "engine"
        if not config:
            config = _default_engine_config(engine_id)
        return engine_id, str(config), (str(base_url) if base_url else None)
    text = str(engine or "")
    if not text:
        return "engine", "", None
    if text.endswith(".yaml") or "/" in text or "\\" in text:
        return Path(text).stem, text, None
    return text, _default_engine_config(text), None


def _task_subset(block: dict, fallback: dict) -> list[dict]:
    """Normalize block task selection into a list of {name, task_ids, suite, limit}."""
    raw = block.get("subsets", block.get("tasks", fallback.get("tasks", fallback.get("task_ids"))))
    if isinstance(raw, list) and raw and all(isinstance(item, dict) for item in raw):
        subsets = []
        for index, item in enumerate(raw):
            subsets.append(
                {
                    "name": str(item.get("name") or item.get("id") or f"subset{index + 1}"),
                    "task_ids": [str(x) for x in _as_list(item.get("task_ids") or item.get("ids") or item.get("tasks"))],
                    "suite": item.get("suite"),
                    "limit": item.get("limit"),
                }
            )
        return subsets
    if isinstance(raw, list):
        return [
            {
                "name": str(block.get("subset") or "all"),
                "task_ids": [str(item) for item in raw if isinstance(item, (str, int))],
                "suite": block.get("suite", fallback.get("suite")),
                "limit": block.get("limit", fallback.get("limit")),
            }
        ]
    if isinstance(raw, dict):
        return [
            {
                "name": str(raw.get("name") or "all"),
                "task_ids": [str(x) for x in _as_list(raw.get("task_ids") or raw.get("ids"))],
                "suite": raw.get("suite", block.get("suite", fallback.get("suite"))),
                "limit": raw.get("limit", block.get("limit", fallback.get("limit"))),
            }
        ]
    suite = block.get("suite", fallback.get("suite"))
    if not suite:
        suites = [str(item) for item in _as_list(block.get("suites") or fallback.get("suites")) if item]
        suite = suites[0] if len(suites) == 1 else None
    return [
        {
            "name": "all",
            "task_ids": [],
            "suite": suite,
            "limit": block.get("limit", fallback.get("limit")),
        }
    ]


def _interleave(items: list[dict]) -> list[dict]:
    """Order items so arm labels alternate in time (thermal control)."""
    grouped: dict[tuple[str, str], list[dict]] = {}
    order: list[tuple[str, str]] = []
    for item in items:
        key = (item["engine_config"], item["_subset"])
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(item)
    result: list[dict] = []
    flip = False
    for key in order:
        bucket = grouped[key]
        bucket = list(reversed(bucket)) if flip else bucket
        result.extend(bucket)
        flip = not flip
    return result


def expand_matrix(config: dict) -> list[dict]:
    """Expand a matrix YAML config into a flat list of executable plan items."""
    if not isinstance(config, dict):
        raise ValueError("matrix config must be a mapping")
    experiment = str(config.get("experiment") or config.get("id") or config.get("name") or "experiment")
    default_gateway_url = str(config.get("gateway_url") or "http://127.0.0.1:7070")
    default_seeds = _as_int_list(config.get("seeds"), [1])
    default_arms = [str(arm) for arm in _as_list(config.get("arms"))] or ["baseline"]
    default_engines = config.get("engines")
    if default_engines is None and config.get("engine"):
        default_engines = [config["engine"]]
    default_engines = _as_list(default_engines)
    blocks = config.get("blocks")
    if not blocks:
        blocks = [config]
    plan: list[dict] = []
    for block_index, block in enumerate(_as_list(blocks)):
        block = block if isinstance(block, dict) else {}
        block_name = str(block.get("id") or block.get("name") or f"block{block_index + 1}")
        arms = [str(arm) for arm in _as_list(block.get("arms"))] or default_arms
        seeds = _as_int_list(block.get("seeds"), default_seeds)
        engines = block.get("engines")
        if engines is None and block.get("engine") is not None:
            engines = [block["engine"]]
        engines = _as_list(engines) or default_engines
        gateway_url = str(block.get("gateway_url") or default_gateway_url)
        notes = str(block.get("notes") or "")
        subsets = _task_subset(block, config)
        block_items: list[dict] = []
        for subset in subsets:
            task_ids = list(subset["task_ids"])
            subset_name = str(subset["name"])
            for engine in engines:
                engine_id, engine_config, base_url = _engine_fields(engine)
                for arm in arms:
                    item = {
                        "experiment": experiment,
                        "block": block_name,
                        "arm": arm,
                        "engine_id": engine_id,
                        "engine_config": engine_config,
                        "seeds": list(seeds),
                        "task_ids": list(task_ids),
                        "gateway_url": gateway_url,
                        "notes": notes,
                        "suite": subset["suite"],
                        "limit": subset["limit"],
                        "subset": subset_name,
                        "engine_base_url": base_url,
                        "_subset": subset_name,
                    }
                    block_items.append(item)
        ordered = _interleave(block_items)
        for position, item in enumerate(ordered):
            item["index"] = len(plan) + 1
            item["block_index"] = position + 1
            item.pop("_subset", None)
            plan.append(item)
    return plan


def matrix_hash(plan: list[dict]) -> str:
    """Stable sha256 over the executable plan (volatile runtime fields ignored)."""
    payload = [
        {
            key: item.get(key)
            for key in (
                "experiment",
                "block",
                "arm",
                "engine_id",
                "engine_config",
                "seeds",
                "task_ids",
                "gateway_url",
                "suite",
                "limit",
                "subset",
            )
        }
        for item in plan
    ]
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
