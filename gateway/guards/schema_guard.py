"""Thinking-aware JSON / tool-call schema validation and retry construction (CONTRACT 4.4)."""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Mapping
from typing import Any

import jsonschema

from ..config import SchemaGuardConfig

RETRY_MARKER = "[AGX-SCHEMA-RETRY]"
_GRAMMAR_KEYS = ("response_format", "grammar", "json_schema")
_BACKTICKS = chr(96) * 3
_FENCE_RE = re.compile("^" + re.escape(_BACKTICKS) + r"[A-Za-z0-9_-]*\s*")


def _call_value(call: Any, name: str, default: Any = None) -> Any:
    if isinstance(call, Mapping):
        return call.get(name, default)
    return getattr(call, name, default)


def _path_text(path: Any) -> str:
    text = "$"
    for part in path:
        if isinstance(part, int):
            text += f"[{part}]"
        else:
            text += f".{part}"
    return text


def _sort_key(error: jsonschema.ValidationError) -> tuple[str, str]:
    return (_path_text(list(error.absolute_path)), error.message)


def _first_errors(errors: Any, limit: int = 5) -> list[jsonschema.ValidationError]:
    return sorted(errors, key=_sort_key)[:limit]


def _extract_json(text: str) -> tuple[Any, str | None]:
    stripped = (text or "").strip()
    if not stripped:
        return None, "empty answer"
    if stripped.startswith(_BACKTICKS):
        stripped = _FENCE_RE.sub("", stripped)
        if stripped.rstrip().endswith(_BACKTICKS):
            stripped = stripped.rstrip()[: -len(_BACKTICKS)]
        stripped = stripped.strip()
    try:
        return json.loads(stripped), None
    except json.JSONDecodeError as first_error:
        for opener, closer in (("{", "}"), ("[", "]")):
            start = stripped.find(opener)
            end = stripped.rfind(closer)
            if start >= 0 and end > start:
                try:
                    return json.loads(stripped[start : end + 1]), None
                except json.JSONDecodeError:
                    continue
        message = f"{first_error.msg} (line {first_error.lineno} column {first_error.colno})"
        return None, message


class SchemaGuard:
    """Validates the answer segment and tool arguments; never constrains the think block upstream."""

    partial_limit = 4000

    def __init__(self, cfg: SchemaGuardConfig) -> None:
        self.cfg = cfg

    def strip_grammar(self, payload: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        updated = copy.deepcopy(payload)
        if not self.cfg.enabled or not self.cfg.strip_upstream_grammar:
            return updated, False
        changed = False
        for key in _GRAMMAR_KEYS:
            if key in updated:
                updated.pop(key)
                changed = True
        return updated, changed

    def _tool_schemas(self, tools: list[dict[str, Any]] | None) -> dict[str, Any]:
        schemas: dict[str, Any] = {}
        for tool in tools or []:
            if not isinstance(tool, dict):
                continue
            function = tool.get("function")
            if isinstance(function, dict):
                name = function.get("name")
                parameters = function.get("parameters")
            else:
                name = tool.get("name")
                parameters = tool.get("parameters")
            if isinstance(name, str) and name:
                schemas[name] = parameters
        return schemas

    def validate_tool_calls(self, tool_calls: list[Any], tools: list[dict[str, Any]] | None) -> list[str]:
        if not tool_calls:
            return []
        schemas = self._tool_schemas(tools)
        if not schemas:
            return []
        errors: list[str] = []
        declared = ", ".join(sorted(schemas))
        for call in tool_calls:
            name = _call_value(call, "name") or ""
            if name not in schemas:
                errors.append(f"tool call references undeclared tool '{name}' (declared: {declared})")
                continue
            arguments = _call_value(call, "parsed_arguments")
            if arguments is None:
                raw = _call_value(call, "arguments")
                if isinstance(raw, dict):
                    arguments = raw
                elif isinstance(raw, str) and raw.strip():
                    try:
                        arguments = json.loads(raw)
                    except json.JSONDecodeError as exc:
                        errors.append(
                            f"tool call '{name}' arguments are not valid JSON: {exc.msg} "
                            f"(line {exc.lineno} column {exc.colno})"
                        )
                        continue
                else:
                    arguments = {}
            if not isinstance(arguments, dict):
                errors.append(f"tool call '{name}' arguments must be a JSON object")
                continue
            schema = schemas[name]
            if schema is None:
                continue
            try:
                validator = jsonschema.Draft202012Validator(schema)
            except jsonschema.SchemaError as exc:
                errors.append(f"tool '{name}' has an invalid JSON Schema: {exc.message}")
                continue
            for violation in _first_errors(validator.iter_errors(arguments)):
                errors.append(
                    f"tool call '{name}' argument schema violation at "
                    f"'{_path_text(list(violation.absolute_path))}': {violation.message}"
                )
        return errors

    def validate_payload(self, answer_text: str, response_format: dict[str, Any] | None) -> list[str]:
        if not response_format or not isinstance(response_format, dict):
            return []
        format_type = response_format.get("type")
        if format_type in (None, "", "text"):
            return []
        if format_type == "json_object":
            value, error = _extract_json(answer_text)
            if error is not None:
                return [f"final answer is not valid JSON: {error}"]
            if not isinstance(value, dict):
                return [f"final answer must be a JSON object, got {type(value).__name__}"]
            return []
        if format_type != "json_schema":
            return [f"unsupported response_format type '{format_type}'"]
        schema = self._schema_from_response_format(response_format)
        if schema is None:
            return ["response_format json_schema is missing a schema"]
        value, error = _extract_json(answer_text)
        if error is not None:
            return [f"final answer is not valid JSON: {error}"]
        try:
            validator = jsonschema.Draft202012Validator(schema)
        except jsonschema.SchemaError as exc:
            return [f"response_format schema is invalid: {exc.message}"]
        return [
            f"final answer schema violation at '{_path_text(list(violation.absolute_path))}': "
            f"{violation.message}"
            for violation in _first_errors(validator.iter_errors(value))
        ]

    @staticmethod
    def _schema_from_response_format(response_format: dict[str, Any]) -> dict[str, Any] | None:
        nested = response_format.get("json_schema")
        if isinstance(nested, dict):
            candidate = nested.get("schema", nested)
            if isinstance(candidate, dict):
                return candidate
        candidate = response_format.get("schema")
        if isinstance(candidate, dict):
            return candidate
        return None

    def retry_messages(
        self, messages: list[dict[str, Any]], errors: list[str], partial: str = ""
    ) -> list[dict[str, Any]]:
        updated = [dict(message) for message in messages if isinstance(message, dict)]
        snippet = (partial or "").strip()
        if snippet:
            if len(snippet) > self.partial_limit:
                snippet = "..." + snippet[-self.partial_limit :]
            updated.append({"role": "assistant", "content": snippet})
        lines = "\n".join(f"- {error}" for error in errors) or "- (no validation errors were provided)"
        instruction = (
            f"{RETRY_MARKER} Your previous response failed schema validation. Fix exactly these "
            "errors and return only the corrected final answer (one JSON value when JSON was "
            f"requested):\n{lines}"
        )
        updated.append({"role": "user", "content": instruction})
        return updated
