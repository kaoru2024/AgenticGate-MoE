
"""Prometheus metrics, JSONL traces and optional Langfuse export (CONTRACT 4.6).

Traces are redacted to role + digest + length; raw prompt/completion text is never persisted.
Langfuse export is fire-and-forget and swallows every error so it can never block or crash a request.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from pathlib import Path
from typing import Any

import httpx
from prometheus_client import CollectorRegistry, Counter as PromCounter, Histogram, generate_latest

from common.jsonl import append_jsonl

from .config import LangfuseConfig, TelemetryConfig

logger = logging.getLogger(__name__)


def iso_utc(ts: float | None = None) -> str:
    stamp = time.time() if ts is None else ts
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(stamp)) + "Z"


def digest_text(text: str, chars: int = 12) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:chars]


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts)
    return ""


def redact_messages(messages: list[dict[str, Any]], digest_chars: int = 12) -> list[dict[str, Any]]:
    """Replace message text with a digest + character count and keep structural metadata."""
    redacted: list[dict[str, Any]] = []
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        text = _content_text(message.get("content"))
        entry: dict[str, Any] = {
            "role": message.get("role", ""),
            "digest": digest_text(text, digest_chars),
            "chars": len(text),
        }
        tool_calls = message.get("tool_calls")
        if isinstance(tool_calls, list):
            entry["tool_calls"] = len(tool_calls)
        if message.get("tool_call_id"):
            entry["tool_call_id"] = message.get("tool_call_id")
        redacted.append(entry)
    return redacted


def _response_digest(response: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(response, dict):
        return None
    choices = response.get("choices")
    choice: dict[str, Any] = {}
    if isinstance(choices, list) and choices and isinstance(choices[0], dict):
        choice = choices[0]
    message = choice.get("message")
    message = message if isinstance(message, dict) else {}
    content = _content_text(message.get("content"))
    return {
        "answer_digest": digest_text(content),
        "answer_chars": len(content),
        "finish_reason": choice.get("finish_reason"),
        "tool_calls": len(message.get("tool_calls") or []),
    }


def build_trace_record(
    *,
    request_id: str,
    arm: str,
    stream: bool,
    status: str,
    model: Any,
    effort: Any,
    messages: list[dict[str, Any]],
    guard_actions: dict[str, Any],
    trips: list[dict[str, Any]],
    schema_retries: int,
    usage: dict[str, Any],
    timings: dict[str, Any],
    response: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "schema": "agx-gateway-trace/1",
        "ts": iso_utc(),
        "ts_epoch": time.time(),
        "request_id": request_id,
        "arm": arm,
        "stream": stream,
        "status": status,
        "model": model,
        "effort": effort,
        "messages": redact_messages(messages),
        "guards": guard_actions,
        "trips": trips,
        "schema_retries": schema_retries,
        "usage": usage,
        "timings": timings,
        "response": _response_digest(response),
    }


class LangfuseExporter:
    """Optional Langfuse REST ingestion; fire-and-forget, never raises into the request path."""

    def __init__(self, cfg: LangfuseConfig, *, client: httpx.AsyncClient | None = None) -> None:
        self.cfg = cfg
        self._client = client

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.enabled and self.cfg.public_key and self.cfg.secret_key)

    def schedule(self, record: dict[str, Any]) -> None:
        if not self.enabled:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        try:
            loop.create_task(self._safe_export(record))
        except Exception:
            logger.debug("could not schedule langfuse export", exc_info=True)

    async def _safe_export(self, record: dict[str, Any]) -> None:
        try:
            await self.export(record)
        except Exception:
            logger.debug("langfuse export failed", exc_info=True)

    def _batch(self, record: dict[str, Any]) -> dict[str, Any]:
        trace_id = record.get("request_id") or digest_text(str(time.time()))
        return {
            "batch": [
                {
                    "id": trace_id,
                    "type": "trace-create",
                    "timestamp": iso_utc(),
                    "body": {
                        "id": trace_id,
                        "name": "agenticgate.chat",
                        "metadata": {
                            "arm": record.get("arm"),
                            "status": record.get("status"),
                            "stream": record.get("stream"),
                            "trips": record.get("trips"),
                            "schema_retries": record.get("schema_retries"),
                            "guards": record.get("guards"),
                        },
                        "input": record.get("messages"),
                        "output": record.get("response"),
                    },
                }
            ]
        }

    async def export(self, record: dict[str, Any]) -> None:
        client = self._client or httpx.AsyncClient(timeout=httpx.Timeout(2.0, connect=1.0))
        try:
            await client.post(
                f"{self.cfg.host.rstrip('/')}/api/public/ingestion",
                json=self._batch(record),
                auth=(self.cfg.public_key, self.cfg.secret_key),
            )
        finally:
            if self._client is None:
                await client.aclose()

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None


class Telemetry:
    """Per-app metric registry plus in-process counters for /v1/agx/status."""

    def __init__(
        self, cfg: TelemetryConfig | None = None, *, registry: CollectorRegistry | None = None
    ) -> None:
        self.cfg = cfg or TelemetryConfig()
        self.registry = registry or CollectorRegistry()
        self.requests_total = PromCounter(
            "agx_requests_total",
            "Gateway chat completion requests",
            ["arm", "stream", "status"],
            registry=self.registry,
        )
        self.guard_actions_total = PromCounter(
            "agx_guard_actions_total",
            "Guard actions taken",
            ["guard", "action"],
            registry=self.registry,
        )
        self.loop_trips_total = PromCounter(
            "agx_loop_trips_total", "Loop breaker trips", ["reason"], registry=self.registry
        )
        self.schema_retries_total = PromCounter(
            "agx_schema_retries_total",
            "Schema validation retries",
            registry=self.registry,
        )
        self.tokens_total = PromCounter(
            "agx_tokens_total", "Upstream tokens", ["kind"], registry=self.registry
        )
        self.request_duration = Histogram(
            "agx_request_duration_seconds",
            "End-to-end request duration",
            ["arm", "stream"],
            registry=self.registry,
        )
        self.ttft_seconds = Histogram(
            "agx_ttft_seconds",
            "Time to first streamed token",
            ["arm", "stream"],
            registry=self.registry,
        )
        self.exporter = LangfuseExporter(self.cfg.langfuse)
        self._started_at = time.time()
        self._requests = 0
        self._status_counts: dict[str, int] = {}
        self._guard_counts: dict[str, int] = {}
        self._trip_counts: dict[str, int] = {}
        self._schema_retries = 0
        self._tokens: dict[str, int] = {}
        self._trips: list[dict[str, Any]] = []

    # ------------------------------------------------------------------ recording
    def record_request(
        self,
        *,
        arm: str,
        stream: bool,
        status: str,
        duration_s: float,
        ttft_s: float | None = None,
        usage: dict[str, Any] | None = None,
    ) -> None:
        stream_label = "true" if stream else "false"
        self.requests_total.labels(arm=arm, stream=stream_label, status=status).inc()
        self.request_duration.labels(arm=arm, stream=stream_label).observe(max(0.0, duration_s))
        if ttft_s is not None:
            self.ttft_seconds.labels(arm=arm, stream=stream_label).observe(max(0.0, ttft_s))
        self._requests += 1
        self._status_counts[status] = self._status_counts.get(status, 0) + 1
        for kind in ("prompt_tokens", "completion_tokens", "total_tokens"):
            value = (usage or {}).get(kind)
            if isinstance(value, (int, float)) and value > 0:
                label = "prompt" if kind == "prompt_tokens" else (
                    "completion" if kind == "completion_tokens" else "total"
                )
                self.tokens_total.labels(kind=label).inc(value)
                self._tokens[label] = self._tokens.get(label, 0) + int(value)

    def record_guard(self, guard: str, action: str, count: int = 1) -> None:
        self.guard_actions_total.labels(guard=guard, action=action).inc(count)
        key = f"{guard}:{action}"
        self._guard_counts[key] = self._guard_counts.get(key, 0) + count

    def record_trip(self, trip: dict[str, Any], request_id: str = "") -> None:
        reason = str(trip.get("reason", "unknown"))
        self.loop_trips_total.labels(reason=reason).inc()
        self._trip_counts[reason] = self._trip_counts.get(reason, 0) + 1
        entry = {
            "ts": iso_utc(),
            "ts_epoch": time.time(),
            "request_id": request_id,
            "reason": reason,
            "channel": trip.get("channel"),
            "offset_chars": trip.get("offset_chars"),
            "ngram": trip.get("ngram", ""),
            "count": trip.get("count", 0),
        }
        self._trips.append(entry)
        if len(self._trips) > 50:
            del self._trips[:-50]

    def record_schema_retry(self) -> None:
        self.schema_retries_total.inc()
        self._schema_retries += 1

    # ------------------------------------------------------------------ output
    def render(self) -> bytes:
        return generate_latest(self.registry)

    def status(self) -> dict[str, Any]:
        return {
            "service": "agenticgate-moe-gateway",
            "version": "0.1.0",
            "uptime_s": round(time.time() - self._started_at, 3),
            "counters": {
                "requests": self._requests,
                "status": dict(self._status_counts),
                "guard_actions": dict(self._guard_counts),
                "loop_trips": dict(self._trip_counts),
                "schema_retries": self._schema_retries,
                "tokens": dict(self._tokens),
            },
            "recent_trips": list(self._trips),
        }

    def reset(self) -> None:
        """Reset the in-memory status counters (Prometheus counters stay monotonic by design)."""
        self._requests = 0
        self._status_counts.clear()
        self._guard_counts.clear()
        self._trip_counts.clear()
        self._schema_retries = 0
        self._tokens.clear()
        self._trips.clear()

    # ------------------------------------------------------------------ traces
    def write_trace(self, record: dict[str, Any]) -> Path | None:
        if not self.cfg.trace_dir:
            return None
        try:
            directory = Path(self.cfg.trace_dir)
            directory.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y-%m-%d", time.gmtime())
            path = directory / f"gateway-{stamp}.jsonl"
            append_jsonl(path, record)
            return path
        except Exception:
            logger.warning("failed to write gateway trace", exc_info=True)
            return None

    def export_trace(self, record: dict[str, Any]) -> None:
        self.exporter.schedule(record)

    async def aclose(self) -> None:
        await self.exporter.aclose()
