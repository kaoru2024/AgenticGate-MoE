"""Sandbox + tool-dispatcher tests: isolation, path safety, output cap, timeout, pytest."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from eval_harness import sandbox as sandbox_module
from eval_harness.sandbox import MAX_OUTPUT_BYTES, Sandbox, SandboxUnavailable, cap_output
from eval_harness.tools import TOOL_SCHEMAS, ToolDispatcher


@pytest.fixture()
def fixture_dir(tmp_path: Path) -> Path:
    root = tmp_path / "fixture"
    (root / "data").mkdir(parents=True)
    (root / "data" / "rows.csv").write_text("id,amount\n1,2\n", encoding="utf-8")
    (root / "README.md").write_text("fixture readme", encoding="utf-8")
    return root


@pytest.fixture()
def box(tmp_path: Path, fixture_dir: Path):
    sandbox = Sandbox.create(fixture_dir, tmp_path / "root")
    yield sandbox
    sandbox.cleanup()


def test_create_copies_fixture(box: Sandbox, fixture_dir: Path) -> None:
    assert box.workspace == (box.root / "work").resolve()
    assert (box.workspace / "data" / "rows.csv").read_text(encoding="utf-8").startswith("id,amount")
    assert box.fixture == fixture_dir.resolve()
    assert box.backend == "local"


def test_missing_fixture_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        Sandbox.create(tmp_path / "nope", tmp_path / "root")


def test_unknown_backend_raises(tmp_path: Path, fixture_dir: Path) -> None:
    with pytest.raises(ValueError):
        Sandbox.create(fixture_dir, tmp_path / "root", backend="quantum")


def test_path_escape_rejected(box: Sandbox, tmp_path: Path) -> None:
    for bad in ["../outside.txt", "data/../../outside.txt", str(tmp_path / "abs.txt"), "C:/Windows/win.ini"]:
        result = box.read_file(bad)
        assert result.ok is False
        assert result.error_kind == "denied"
    assert box.write_file("../escape.txt", "x").ok is False
    assert not (tmp_path / "escape.txt").exists()


def test_write_read_roundtrip_and_listing(box: Sandbox) -> None:
    written = box.write_file("nested/deeper/answer.json", '{"ok": true}')
    assert written.ok is True
    assert "wrote" in written.stdout
    assert box.read_file("nested/deeper/answer.json").stdout == '{"ok": true}'
    listing = box.list_files(".", depth=3)
    assert listing.ok is True
    assert "nested/deeper/answer.json" in listing.stdout
    missing = box.read_file("missing.txt")
    assert missing.ok is False
    assert missing.error_kind == "missing"


def test_read_file_max_bytes(box: Sandbox) -> None:
    box.write_file("big.txt", "a" * 1000)
    result = box.read_file("big.txt", max_bytes=100)
    assert result.ok is True
    assert "[truncated at 100 bytes]" in result.stdout


def test_exec_python_success_and_failure(box: Sandbox) -> None:
    ok = box.exec_python("print(6 * 7)")
    assert ok.ok is True and ok.returncode == 0
    assert ok.stdout.strip() == "42"
    assert ok.duration_ms >= 0
    bad = box.exec_python("raise SystemExit(3)")
    assert bad.ok is False
    assert bad.returncode == 3
    assert bad.error_kind == "non_zero_exit"


def test_exec_python_timeout_returns_fast(box: Sandbox) -> None:
    started = time.perf_counter()
    result = box.exec_python("import time; time.sleep(10)", timeout_s=0.5)
    elapsed = time.perf_counter() - started
    assert result.ok is False
    assert result.error_kind == "timeout"
    assert "timeout" in result.stderr.lower()
    assert elapsed < 8


def test_output_cap() -> None:
    assert cap_output("short") == "short"
    capped = cap_output("x" * (MAX_OUTPUT_BYTES + 5000))
    assert len(capped.encode("utf-8")) < MAX_OUTPUT_BYTES + 100
    assert "[truncated" in capped


def test_exec_output_capped(box: Sandbox) -> None:
    result = box.exec_python("print('x' * 200000)")
    assert result.ok is True
    assert len(result.stdout.encode("utf-8")) <= MAX_OUTPUT_BYTES + 100


def test_run_command_maps_python_and_env(box: Sandbox) -> None:
    result = box.run_command(["python", "-c", "import os,sys; print(os.environ.get('AGX_TEST_ENV')); print(sys.version_info[0])"], env={"AGX_TEST_ENV": "hello"})
    assert result.ok is True
    assert "hello" in result.stdout
    assert "3" in result.stdout
    empty = box.run_command([])
    assert empty.ok is False


def test_run_pytest(box: Sandbox) -> None:
    (box.workspace / "tests").mkdir()
    (box.workspace / "tests" / "test_ok.py").write_text(
        "def test_ok():\n    assert 1 + 1 == 2\n", encoding="utf-8"
    )
    result = box.run_pytest("tests", timeout_s=120)
    assert result.ok is True, result.stdout + result.stderr
    assert "1 passed" in result.stdout


def test_cleanup_removes_root(tmp_path: Path, fixture_dir: Path) -> None:
    sandbox = Sandbox.create(fixture_dir, tmp_path / "clean-root")
    root = sandbox.root
    assert root.exists()
    sandbox.cleanup()
    assert not root.exists()


def test_docker_backend_unavailable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fixture_dir: Path) -> None:
    monkeypatch.setattr(sandbox_module, "docker_daemon_problem", lambda: "Cannot connect to the Docker daemon")
    with pytest.raises(SandboxUnavailable) as excinfo:
        Sandbox.create(fixture_dir, tmp_path / "docker-root", backend="docker")
    message = str(excinfo.value)
    assert "docker" in message.lower()
    assert "daemon" in message.lower()


def test_tool_dispatcher(box: Sandbox) -> None:
    assert set(TOOL_SCHEMAS) == {"exec_python", "read_file", "write_file", "list_files", "run_pytest"}
    for schema in TOOL_SCHEMAS.values():
        assert schema["type"] == "function"
        assert schema["function"]["name"]
        assert schema["function"]["parameters"]["type"] == "object"
    dispatcher = ToolDispatcher(box)
    assert len(dispatcher.available(["exec_python", "nope"])) == 1
    wrote = dispatcher.dispatch("write_file", {"path": "answer.json", "content": '{"total": 42}'})
    assert wrote.ok is True and wrote.name == "write_file"
    read = dispatcher.dispatch("read_file", '{"path": "answer.json"}')
    assert read.ok is True
    assert '{"total": 42}' in read.content
    executed = dispatcher.dispatch("exec_python", {"code": "print('tool-ok')"})
    assert executed.ok is True and "tool-ok" in executed.content
    unknown = dispatcher.dispatch("shell", {"cmd": "dir"})
    assert unknown.ok is False and unknown.error_kind == "denied"
    escaped = dispatcher.dispatch("read_file", {"path": "../secret.txt"})
    assert escaped.ok is False and escaped.error_kind == "denied"
    bad_json = dispatcher.dispatch("exec_python", "{not json")
    assert bad_json.ok is False and bad_json.error_kind == "exception"
    missing_arg = dispatcher.dispatch("write_file", {"path": "x.txt"})
    assert missing_arg.ok is True  # content defaults to empty string
    listed = dispatcher.dispatch("list_files", {"path": ".", "depth": 1})
    assert listed.ok is True
