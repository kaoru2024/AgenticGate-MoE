"""Tests for the shared config/path utilities (lead-owned)."""

from __future__ import annotations

import pytest

from common import config as cfg
from common.jsonl import append_jsonl, read_jsonl


def test_expand_env(monkeypatch):
    monkeypatch.setenv("AGX_TEST_ROOT", "D:/models")
    assert cfg.expand_env("${AGX_TEST_ROOT}/x") == "D:/models/x"
    assert cfg.expand_env("${AGX_TEST_MISSING:-fallback}") == "fallback"
    assert cfg.expand_env({"a": ["${AGX_TEST_ROOT}"]}) == {"a": ["D:/models"]}


def test_load_yaml_missing(tmp_path):
    with pytest.raises(FileNotFoundError):
        cfg.load_yaml(tmp_path / "nope.yaml")


def test_deep_merge():
    base = {"a": 1, "b": {"c": 2, "d": 3}}
    over = {"b": {"c": 9}, "e": 5}
    merged = cfg.deep_merge(base, over)
    assert merged == {"a": 1, "b": {"c": 9, "d": 3}, "e": 5}
    assert base["b"]["c"] == 2  # not mutated


def test_env_helpers(monkeypatch):
    monkeypatch.setenv("AGX_BOOL", "yes")
    monkeypatch.setenv("AGX_INT", "7")
    assert cfg.env_bool("AGX_BOOL") is True
    assert cfg.env_bool("AGX_UNSET", True) is True
    assert cfg.env_int("AGX_INT", 0) == 7
    assert cfg.env_int("AGX_UNSET_INT", 3) == 3


def test_jsonl_roundtrip(tmp_path):
    path = tmp_path / "x.jsonl"
    append_jsonl(path, {"a": 1})
    append_jsonl(path, {"b": [1, 2]})
    assert read_jsonl(path) == [{"a": 1}, {"b": [1, 2]}]
    path.write_text(path.read_text(encoding="utf-8") + "not json\n{broken", encoding="utf-8")
    assert len(read_jsonl(path)) == 2
