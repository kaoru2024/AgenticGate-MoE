"""OpenAI function-tool schemas and the sandbox-backed dispatcher.

Five tools are exposed to the model: exec_python, read_file, write_file, list_files and
run_pytest. The dispatcher never raises: an unknown tool is reported as a denied ToolResultRec so a
bad tool call can never crash an episode.
"""

from __future__ import annotations

import json
import time
from typing import Any

from eval_harness.models import ToolResultRec
from eval_harness.sandbox import ExecResult, Sandbox, SandboxPathError

TOOL_SCHEMAS: dict[str, dict] = {
    "exec_python": {
        "type": "function",
        "function": {
            "name": "exec_python",
            "description": (
                "Execute Python code in the task workspace and return stdout/stderr. The workspace "
                "is the current working directory. Use print() to inspect values and write the final "
                "artifact (usually answer.json) exactly where the task instructions say."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "Python source code to execute."},
                    "timeout_s": {"type": "number", "description": "Optional timeout in seconds."},
                },
                "required": ["code"],
            },
        },
    },
    "read_file": {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a UTF-8 text file from the task workspace (relative path only).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Workspace-relative path."},
                    "max_bytes": {
                        "type": "integer",
                        "description": "Maximum number of bytes to return (default 200000).",
                    },
                },
                "required": ["path"],
            },
        },
    },
    "write_file": {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": (
                "Write (overwrite) a text file in the task workspace. Parent directories are created. "
                "Use this for answer.json and for source edits."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Workspace-relative path."},
                    "content": {"type": "string", "description": "Complete file content."},
                },
                "required": ["path", "content"],
            },
        },
    },
    "list_files": {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "List files and directories under a workspace-relative path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Workspace-relative directory (default '.')."},
                    "depth": {"type": "integer", "description": "Maximum depth, 1-6 (default 2)."},
                },
            },
        },
    },
    "run_pytest": {
        "type": "function",
        "function": {
            "name": "run_pytest",
            "description": "Run pytest inside the task workspace (code-repair tasks).",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "Test path or node id (default 'tests')."},
                    "timeout_s": {"type": "number", "description": "Optional timeout in seconds."},
                },
            },
        },
    },
}


def _opt_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_arguments(arguments: str | dict) -> dict[str, Any]:
    if isinstance(arguments, dict):
        return arguments
    raw = (arguments or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"arguments are not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("arguments must be a JSON object")
    return data


def _require_path(arguments: dict[str, Any]) -> str:
    path = arguments.get("path")
    if not isinstance(path, str) or not path.strip():
        raise ValueError("'path' is required")
    return path


def _render(result: ExecResult) -> str:
    parts: list[str] = []
    if result.stdout:
        parts.append(result.stdout.rstrip("\n"))
    if result.stderr:
        parts.append(result.stderr.rstrip("\n"))
    content = "\n".join(part for part in parts if part)
    if result.error_kind == "timeout":
        content = (content + "\n" if content else "") + "[timeout]"
    elif not result.ok:
        content = (content + "\n" if content else "") + f"[exit code: {result.returncode}]"
    return content or "(no output)"


def _to_result(name: str, result: ExecResult) -> ToolResultRec:
    return ToolResultRec(
        call_id="",
        name=name,
        ok=result.ok,
        content=_render(result),
        duration_ms=result.duration_ms,
        error_kind=None if result.ok else (result.error_kind or "non_zero_exit"),
    )


class ToolDispatcher:
    """Translates model tool calls into sandbox operations."""

    def __init__(self, sandbox: Sandbox) -> None:
        self.sandbox = sandbox

    def available(self, names: list[str]) -> list[dict]:
        return [TOOL_SCHEMAS[name] for name in names if name in TOOL_SCHEMAS]

    def dispatch(self, name: str, arguments: str | dict) -> ToolResultRec:
        started = time.perf_counter()
        tool_name = (name or "").strip()
        if tool_name not in TOOL_SCHEMAS:
            return ToolResultRec(
                call_id="",
                name=tool_name,
                ok=False,
                content=f"unknown tool: {name!r}",
                duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
                error_kind="denied",
            )
        try:
            parsed = _parse_arguments(arguments)
        except ValueError as exc:
            return ToolResultRec(
                call_id="",
                name=tool_name,
                ok=False,
                content=f"invalid tool arguments: {exc}",
                duration_ms=round((time.perf_counter() - started) * 1000.0, 2),
                error_kind="exception",
            )
        try:
            result = self._execute(tool_name, parsed)
        except SandboxPathError as exc:
            result = ExecResult(False, -1, "", str(exc), 0.0, "denied")
        except (ValueError, TypeError) as exc:
            result = ExecResult(False, -1, "", str(exc), 0.0, "exception")
        except Exception as exc:  # tool execution must never crash the episode
            result = ExecResult(False, -1, "", f"{type(exc).__name__}: {exc}", 0.0, "exception")
        return _to_result(tool_name, result)

    def _execute(self, name: str, arguments: dict[str, Any]) -> ExecResult:
        if name == "exec_python":
            code = arguments.get("code")
            if not isinstance(code, str):
                raise ValueError("'code' must be a string")
            return self.sandbox.exec_python(code, timeout_s=_opt_float(arguments.get("timeout_s")))
        if name == "read_file":
            path = _require_path(arguments)
            max_bytes = arguments.get("max_bytes", 200_000)
            try:
                max_bytes = int(max_bytes)
            except (TypeError, ValueError):
                max_bytes = 200_000
            return self.sandbox.read_file(path, max_bytes=max(1, min(max_bytes, 1_000_000)))
        if name == "write_file":
            path = _require_path(arguments)
            content = arguments.get("content", "")
            if not isinstance(content, str):
                content = json.dumps(content, ensure_ascii=False)
            return self.sandbox.write_file(path, content)
        if name == "list_files":
            path = str(arguments.get("path") or ".")
            try:
                depth = int(arguments.get("depth", 2))
            except (TypeError, ValueError):
                depth = 2
            return self.sandbox.list_files(path, depth=depth)
        if name == "run_pytest":
            target = str(arguments.get("target") or "tests")
            return self.sandbox.run_pytest(target, timeout_s=_opt_float(arguments.get("timeout_s")))
        raise ValueError(f"tool not implemented: {name}")
