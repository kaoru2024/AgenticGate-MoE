"""Chat pipeline: guard orchestration for streaming and non-streaming requests (CONTRACT 4.5).

Order: history-loss anchor -> effort routing -> thinking-aware schema stripping -> upstream call
-> live loop breaker over think/answer channels -> schema validation retries on the answer segment
only -> one degraded retry (min_p / presence_penalty) when the breaker trips.
"""

from __future__ import annotations

import copy
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

from .config import GatewayConfig
from .engine import EngineError, EngineProtocol
from .guards.effort_router import EffortRouter, count_tool_errors
from .guards.history_loss import HistoryLossGuard
from .guards.loop_breaker import LoopBreaker, Trip
from .guards.schema_guard import SchemaGuard
from .guards.think_split import ThinkStreamSplitter
from .telemetry import Telemetry, build_trace_record
from .types import (
    SSE_DONE,
    CompletionView,
    extract_completion,
    parse_stream_chunk,
    sse_data,
    sse_event,
)


@dataclass
class PreparedRequest:
    """A request after guard preparation; payload is what goes upstream."""

    request_id: str
    original: dict[str, Any]
    payload: dict[str, Any]
    messages: list[dict[str, Any]]
    response_format: dict[str, Any] | None = None
    tools: list[dict[str, Any]] = field(default_factory=list)
    effort: str | None = None
    actions: dict[str, Any] = field(default_factory=dict)
    arm: str = "gateway"
    stream: bool = False
    explicit_effort: Any = None


@dataclass
class RequestOutcome:
    """Everything the HTTP layer needs to answer one request."""

    response: dict[str, Any] | None = None
    sse_body: str | None = None
    trips: list[dict[str, Any]] = field(default_factory=list)
    schema_retries: int = 0
    effort: str | None = None
    actions: dict[str, Any] = field(default_factory=dict)
    usage: dict[str, Any] = field(default_factory=dict)
    timings: dict[str, Any] = field(default_factory=dict)
    status: str = "ok"


@dataclass
class _CallState:
    started_at: float
    first_token_at: float | None = None
    trips: list[dict[str, Any]] = field(default_factory=list)
    schema_retries: int = 0
    usage: dict[str, Any] = field(default_factory=dict)
    status: str = "ok"


class ChatPipeline:
    """Applies the self-healing guards around one OpenAI-compatible engine."""

    def __init__(
        self,
        config: GatewayConfig,
        engine: EngineProtocol,
        telemetry: Telemetry | None = None,
    ) -> None:
        self.config = config
        self.engine = engine
        self.telemetry = telemetry or Telemetry(config.telemetry)
        guards = config.guards
        self.history_guard = HistoryLossGuard(guards.history_loss)
        self.effort_router = EffortRouter(guards.effort_router)
        self.schema_guard = SchemaGuard(guards.schema_guard)

    # ------------------------------------------------------------------ prepare

    def prepare(
        self,
        payload: dict[str, Any],
        *,
        request_id: str | None = None,
        arm: str = "gateway",
        stream: bool | None = None,
    ) -> PreparedRequest:
        guards = self.config.guards
        request_id = request_id or uuid.uuid4().hex
        original = copy.deepcopy(payload)
        is_stream = bool(payload.get("stream")) if stream is None else stream

        raw_messages = payload.get("messages")
        messages = (
            [dict(item) for item in raw_messages if isinstance(item, dict)]
            if isinstance(raw_messages, list)
            else []
        )
        anchored, history_actions = self.history_guard.apply(messages, payload)
        if history_actions.get("anchor_injected"):
            self.telemetry.record_guard("history_loss", "anchor_injected")

        upstream = copy.deepcopy(payload)
        upstream["messages"] = anchored

        explicit = payload.get("reasoning_effort")
        routed = self.effort_router.initial(payload)
        if routed is not None:
            upstream["reasoning_effort"] = routed
        base_effort = str(explicit) if explicit is not None else guards.effort_router.default_effort
        escalated = bool(
            guards.effort_router.enabled
            and guards.effort_router.escalate_after_tool_errors > 0
            and count_tool_errors(messages) >= guards.effort_router.escalate_after_tool_errors
            and routed is not None
            and str(routed) != base_effort
        )
        if escalated:
            self.telemetry.record_guard("effort_router", "escalated")

        raw_format = payload.get("response_format")
        response_format = raw_format if isinstance(raw_format, dict) else None
        stripped = False
        if guards.schema_guard.enabled:
            upstream, stripped = self.schema_guard.strip_grammar(upstream)
            if stripped:
                self.telemetry.record_guard("schema_guard", "grammar_stripped")

        raw_tools = payload.get("tools")
        tools = [item for item in raw_tools if isinstance(item, dict)] if isinstance(raw_tools, list) else []

        actions: dict[str, Any] = {
            "history_loss": history_actions,
            "effort_router": {
                "effort": routed,
                "explicit": explicit,
                "tool_errors": count_tool_errors(messages),
                "escalated": escalated,
            },
            "schema_guard": {
                "enabled": guards.schema_guard.enabled,
                "grammar_stripped": stripped,
                "response_format": response_format is not None,
            },
            "loop_breaker": {"enabled": guards.loop_breaker.enabled},
        }
        return PreparedRequest(
            request_id=request_id,
            original=original,
            payload=upstream,
            messages=anchored,
            response_format=response_format,
            tools=tools,
            effort=routed,
            actions=actions,
            arm=arm,
            stream=is_stream,
            explicit_effort=explicit,
        )

    # ------------------------------------------------------------------ non-stream

    async def complete_prepared(self, prepared: PreparedRequest) -> RequestOutcome:
        state = _CallState(started_at=time.time())
        try:
            response = await self._run_completion(prepared, state)
        except Exception:
            state.status = "error"
            self._finish_request(prepared, state, response=None)
            raise
        timings = self._finish_request(prepared, state, response=response)
        return RequestOutcome(
            response=response,
            trips=list(state.trips),
            schema_retries=state.schema_retries,
            effort=prepared.effort,
            actions=prepared.actions,
            usage=dict(state.usage),
            timings=timings,
            status=state.status,
        )

    async def complete(self, payload: dict[str, Any]) -> dict[str, Any]:
        prepared = self.prepare(payload, stream=False)
        prepared.payload["stream"] = False
        outcome = await self.complete_prepared(prepared)
        return outcome.response or {}

    async def _run_completion(self, prepared: PreparedRequest, state: _CallState) -> dict[str, Any]:
        try:
            response = await self.engine.complete(prepared.payload)
        except EngineError as exc:
            if not self._can_repair_upstream(exc):
                raise
            self.telemetry.record_guard("schema_guard", "upstream_repair")
            prepared.actions.setdefault("schema_guard", {})["upstream_repair"] = True
            response = await self.engine.complete(self._repair_payload(prepared, exc))
        view = extract_completion(response)
        trips = self._detect_trip(view)
        for trip in trips:
            self._register_trip(prepared, state, trip)
        breaker_cfg = self.config.guards.loop_breaker
        if trips and breaker_cfg.degraded_retry.enabled:
            self.telemetry.record_guard("loop_breaker", "degraded_retry")
            prepared.actions.setdefault("loop_breaker", {})["degraded_retry"] = True
            response = await self.engine.complete(self._degraded_payload(prepared.payload))
            view = extract_completion(response)
            for trip in self._detect_trip(view):
                self._register_trip(prepared, state, trip)

        errors = self._validation_errors(view, prepared)
        schema_cfg = self.config.guards.schema_guard
        while errors and state.schema_retries < schema_cfg.max_retries:
            state.schema_retries += 1
            self.telemetry.record_schema_retry()
            self.telemetry.record_guard("schema_guard", "retry")
            retry_payload = copy.deepcopy(prepared.payload)
            retry_payload["messages"] = self.schema_guard.retry_messages(
                prepared.messages, errors, view.raw_content
            )
            if schema_cfg.escalate_on_retry:
                before = retry_payload.get("reasoning_effort")
                candidate = copy.deepcopy(retry_payload)
                if prepared.explicit_effort is None:
                    # The routed effort is not a user choice: let the router escalate it.
                    candidate.pop("reasoning_effort", None)
                escalated_payload = self.effort_router.escalate(candidate, "schema-retry")
                after = escalated_payload.get("reasoning_effort", before)
                if after is not None:
                    retry_payload["reasoning_effort"] = after
                if after != before:
                    prepared.effort = after
                    router_actions = prepared.actions.setdefault("effort_router", {})
                    router_actions["effort"] = after
                    router_actions["escalated"] = True
                    self.telemetry.record_guard("effort_router", "escalated")
            response = await self.engine.complete(retry_payload)
            view = extract_completion(response)
            errors = self._validation_errors(view, prepared)
        if errors:
            prepared.actions.setdefault("schema_guard", {})["last_errors"] = errors[:5]
        if view.usage:
            state.usage.update(view.usage)
        return response

    def _validation_errors(self, view: CompletionView, prepared: PreparedRequest) -> list[str]:
        if not self.config.guards.schema_guard.enabled:
            return []
        errors: list[str] = []
        if prepared.tools:
            errors.extend(self.schema_guard.validate_tool_calls(view.tool_calls, prepared.tools))
        if prepared.response_format is not None and (view.answer.strip() or not view.tool_calls):
            errors.extend(self.schema_guard.validate_payload(view.answer, prepared.response_format))
        return errors

    def _detect_trip(self, view: CompletionView) -> list[Trip]:
        cfg = self.config.guards.loop_breaker
        if not cfg.enabled:
            return []
        breaker = LoopBreaker(cfg)
        trip: Trip | None = None
        if view.think:
            trip = breaker.feed(view.think, "think")
        if trip is None and view.answer:
            trip = breaker.feed(view.answer, "answer")
        return [trip] if trip is not None else []

    def _can_repair_upstream(self, exc: EngineError) -> bool:
        cfg = self.config.guards.schema_guard
        status = exc.status_code
        return bool(cfg.enabled and cfg.max_retries > 0 and status is not None and int(status) >= 500)

    def _repair_payload(self, prepared: PreparedRequest, exc: EngineError) -> dict[str, Any]:
        detail = (exc.body or str(exc))[:300].replace("\n", " ")
        repaired = copy.deepcopy(prepared.payload)
        messages = [dict(message) for message in prepared.messages]
        messages.append(
            {
                "role": "user",
                "content": (
                    "[AGX-UPSTREAM-REPAIR] The engine rejected the previous response: "
                    + detail
                    + " Re-send the tool call with strictly valid JSON arguments (a single object with "
                    "escaped strings), or continue the task without that call."
                ),
            }
        )
        repaired["messages"] = messages
        return repaired

    def _degraded_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        updated = copy.deepcopy(payload)
        retry = self.config.guards.loop_breaker.degraded_retry
        updated["min_p"] = retry.min_p
        updated["presence_penalty"] = retry.presence_penalty
        return updated

    def _register_trip(self, prepared: PreparedRequest, state: _CallState, trip: Trip) -> None:
        record = {
            "reason": trip.reason,
            "channel": trip.channel,
            "offset_chars": trip.offset_chars,
            "ngram": trip.ngram,
            "count": trip.count,
        }
        state.trips.append(record)
        state.status = "trip"
        self.telemetry.record_trip(record, prepared.request_id)
        self.telemetry.record_guard("loop_breaker", trip.reason)

    # ------------------------------------------------------------------ streaming

    async def stream_prepared(self, prepared: PreparedRequest) -> AsyncIterator[str]:
        state = _CallState(started_at=time.time())
        try:
            async for line in self._stream_events(prepared, state):
                yield line
        except Exception as exc:  # keep the SSE contract even when upstream dies mid-stream
            state.status = "error"
            if isinstance(exc, EngineError):
                error_payload = {
                    "error": {"message": str(exc), "type": "upstream_error", "code": exc.status_code}
                }
            else:
                error_payload = {"error": {"message": str(exc), "type": "gateway_error"}}
            yield sse_event("agx.error", error_payload)
        finally:
            self._finish_request(prepared, state, response=None)
        yield SSE_DONE

    async def stream_buffered(self, prepared: PreparedRequest) -> RequestOutcome:
        """Schema-guarded stream: complete upstream, validate, then emit one SSE chunk."""
        prepared.payload["stream"] = False
        outcome = await self.complete_prepared(prepared)
        outcome.sse_body = self._response_sse(outcome.response or {}, prepared)
        return outcome

    async def stream(self, payload: dict[str, Any]) -> AsyncIterator[str]:
        prepared = self.prepare(payload, stream=True)
        prepared.payload["stream"] = True
        if prepared.response_format is not None and self.config.guards.schema_guard.enabled:
            outcome = await self.stream_buffered(prepared)
            if outcome.sse_body:
                yield outcome.sse_body
            return
        async for line in self.stream_prepared(prepared):
            yield line

    async def _stream_events(self, prepared: PreparedRequest, state: _CallState) -> AsyncIterator[str]:
        cfg = self.config.guards.loop_breaker
        breaker = LoopBreaker(cfg) if cfg.enabled else None
        splitter = ThinkStreamSplitter()
        attempt = 0
        payload = prepared.payload
        upstream_repairs = 0
        while True:
            trip_fired = False
            try:
                stream = self.engine.stream_chat(payload)
                iterator = stream.__aiter__() if hasattr(stream, "__aiter__") else stream
                try:
                    while True:
                        try:
                            chunk = await anext(iterator)
                        except StopAsyncIteration:
                            break
                        data = getattr(chunk, "data", None)
                        if data is None:
                            data = str(chunk)
                        if data.strip() == "[DONE]":
                            break
                        delta = parse_stream_chunk(data)
                        if delta is not None and delta.usage:
                            state.usage.update(delta.usage)
                        if (
                            state.first_token_at is None
                            and delta is not None
                            and (delta.content or delta.reasoning or delta.has_tool_calls)
                        ):
                            state.first_token_at = time.time()
                        trip: Trip | None = None
                        if breaker is not None and delta is not None:
                            for channel, text in self._segments(splitter, delta):
                                trip = breaker.feed(text, channel)
                                if trip is not None:
                                    break
                        if trip is not None:
                            trip_fired = True
                            self._register_trip(prepared, state, trip)
                            yield sse_event("agx.trip", state.trips[-1])
                            if cfg.abort:
                                break
                        yield sse_data(data)
                finally:
                    closer = getattr(iterator, "aclose", None)
                    if closer is not None:
                        try:
                            await closer()
                        except Exception:
                            pass
            except EngineError as exc:
                if upstream_repairs < self.config.guards.schema_guard.max_retries and self._can_repair_upstream(exc):
                    upstream_repairs += 1
                    self.telemetry.record_guard("schema_guard", "upstream_repair")
                    prepared.actions.setdefault("schema_guard", {})["upstream_repair"] = True
                    payload = self._repair_payload(prepared, exc)
                    breaker = LoopBreaker(cfg) if cfg.enabled else None
                    splitter = ThinkStreamSplitter()
                    continue
                state.status = "error"
                yield sse_event(
                    "agx.error",
                    {"error": {"message": str(exc), "type": "upstream_error", "code": exc.status_code}},
                )
                return
            if trip_fired and cfg.abort:
                if cfg.degraded_retry.enabled and attempt == 0:
                    attempt = 1
                    prepared.actions.setdefault("loop_breaker", {})["degraded_retry"] = True
                    self.telemetry.record_guard("loop_breaker", "degraded_retry")
                    payload = self._degraded_payload(prepared.payload)
                    breaker = LoopBreaker(cfg)
                    splitter = ThinkStreamSplitter()
                    continue
                return
            return

    @staticmethod
    def _segments(
        splitter: ThinkStreamSplitter, delta: Any
    ) -> list[tuple[str, str]]:
        segments: list[tuple[str, str]] = []
        if delta.reasoning:
            segments.append(("think", delta.reasoning))
        if delta.content:
            segments.extend(splitter.feed(delta.content))
        return segments

    def _response_sse(self, response: dict[str, Any], prepared: PreparedRequest) -> str:
        choices = response.get("choices")
        choice: dict[str, Any] = {}
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            choice = choices[0]
        message = choice.get("message")
        message = message if isinstance(message, dict) else {}
        delta: dict[str, Any] = {"role": message.get("role") or "assistant"}
        for key in ("content", "reasoning_content", "reasoning", "tool_calls"):
            if key in message:
                delta[key] = message[key]
        chunk = {
            "id": response.get("id") or "chatcmpl-" + prepared.request_id,
            "object": "chat.completion.chunk",
            "created": response.get("created") or int(time.time()),
            "model": response.get("model") or self.config.model_alias,
            "choices": [{"index": 0, "delta": delta, "finish_reason": choice.get("finish_reason")}],
        }
        usage = response.get("usage")
        if isinstance(usage, dict):
            chunk["usage"] = usage
        return sse_data(chunk) + SSE_DONE

    # ------------------------------------------------------------------ telemetry

    def _finish_request(
        self,
        prepared: PreparedRequest,
        state: _CallState,
        *,
        response: dict[str, Any] | None,
    ) -> dict[str, Any]:
        finished_at = time.time()
        duration = max(0.0, finished_at - state.started_at)
        ttft_s = None
        if state.first_token_at is not None:
            ttft_s = max(0.0, state.first_token_at - state.started_at)
        self.telemetry.record_request(
            arm=prepared.arm,
            stream=prepared.stream,
            status=state.status,
            duration_s=duration,
            ttft_s=ttft_s,
            usage=state.usage,
        )
        timings = {
            "started_at": state.started_at,
            "finished_at": finished_at,
            "duration_s": round(duration, 6),
            "ttft_s": None if ttft_s is None else round(ttft_s, 6),
        }
        record = build_trace_record(
            request_id=prepared.request_id,
            arm=prepared.arm,
            stream=prepared.stream,
            status=state.status,
            model=str(prepared.original.get("model") or self.config.model_alias),
            effort=prepared.effort,
            messages=prepared.messages,
            guard_actions=prepared.actions,
            trips=state.trips,
            schema_retries=state.schema_retries,
            usage=state.usage,
            timings=timings,
            response=response,
        )
        self.telemetry.write_trace(record)
        self.telemetry.export_trace(record)
        return timings
