"""FastAPI application for the AgenticGate-MoE gateway (CONTRACT 4.3)."""

from __future__ import annotations

import argparse
import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

from .config import GatewayConfig, load_config
from .engine import EngineClient, EngineError
from .pipeline import ChatPipeline, PreparedRequest, RequestOutcome
from .telemetry import Telemetry
from .types import SSE_DONE

logger = logging.getLogger("gateway.app")
PROMETHEUS_CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def _headers(prepared: PreparedRequest, outcome: RequestOutcome | None = None) -> dict[str, str]:
    trips = len(outcome.trips) if outcome is not None else 0
    retries = outcome.schema_retries if outcome is not None else 0
    effort = outcome.effort if outcome is not None else prepared.effort
    actions = outcome.actions if outcome is not None else prepared.actions
    try:
        encoded = quote(json.dumps(actions, ensure_ascii=False, sort_keys=True, default=str), safe="")
    except (TypeError, ValueError):
        encoded = ""
    return {
        "x-agx-request-id": prepared.request_id,
        "x-agx-trips": str(trips),
        "x-agx-schema-retries": str(retries),
        "x-agx-effort": "" if effort is None else str(effort),
        "x-agx-guard-actions": encoded,
    }


def _public_config(config: GatewayConfig) -> dict[str, Any]:
    return {
        "model_alias": config.model_alias,
        "server": {
            "host": config.server.host,
            "port": config.server.port,
            "log_level": config.server.log_level,
        },
        "upstream": {
            "base_url": config.upstream.base_url,
            "timeout_s": config.upstream.timeout_s,
            "connect_timeout_s": config.upstream.connect_timeout_s,
        },
        "guards": config.guards.model_dump(),
        "telemetry": {
            "prometheus": config.telemetry.prometheus,
            "trace_dir": config.telemetry.trace_dir,
            "langfuse": {
                "enabled": config.telemetry.langfuse.enabled,
                "host": config.telemetry.langfuse.host,
            },
        },
    }


def _engine_error(exc: EngineError, prepared: PreparedRequest) -> JSONResponse:
    body = {
        "error": {
            "message": str(exc),
            "type": "upstream_error",
            "code": exc.status_code or "upstream_unavailable",
        }
    }
    return JSONResponse(body, status_code=502, headers=_headers(prepared))


def create_app(config: GatewayConfig | dict[str, Any] | None = None, engine: Any = None) -> FastAPI:
    if config is None:
        cfg = load_config(None)
    elif isinstance(config, GatewayConfig):
        cfg = config
    elif isinstance(config, dict):
        cfg = GatewayConfig.model_validate(config)
    else:
        raise TypeError("config must be a GatewayConfig, a dict or None")
    telemetry = Telemetry(cfg.telemetry)
    engine_client = engine if engine is not None else EngineClient(cfg.upstream)
    pipeline = ChatPipeline(cfg, engine_client, telemetry)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        opener = getattr(app.state.engine, "open", None)
        if callable(opener):
            try:
                await opener()
            except Exception:  # never block startup on an unreachable upstream
                logger.warning("engine open() failed", exc_info=True)
        try:
            yield
        finally:
            try:
                await app.state.engine.aclose()
            except Exception:
                logger.warning("engine close failed", exc_info=True)
            try:
                await telemetry.aclose()
            except Exception:
                logger.warning("telemetry close failed", exc_info=True)

    app = FastAPI(title="AgenticGate-MoE gateway", version="0.1.0", lifespan=lifespan)
    app.state.config = cfg
    app.state.engine = engine_client
    app.state.pipeline = pipeline
    app.state.telemetry = telemetry
    app.state.started_at = time.time()

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request):
        request_id = request.headers.get("x-agx-request-id") or uuid.uuid4().hex
        arm = request.headers.get("x-agx-arm") or "gateway"
        try:
            payload = await request.json()
        except Exception:
            return JSONResponse(
                {"error": {"message": "request body must be valid JSON", "type": "invalid_request_error"}},
                status_code=400,
            )
        if not isinstance(payload, dict):
            return JSONResponse(
                {"error": {"message": "request body must be a JSON object", "type": "invalid_request_error"}},
                status_code=400,
            )
        messages = payload.get("messages")
        if not isinstance(messages, list) or not messages:
            return JSONResponse(
                {"error": {"message": "messages must be a non-empty list", "type": "invalid_request_error"}},
                status_code=400,
            )
        prepared = pipeline.prepare(payload, request_id=request_id, arm=arm)
        if prepared.stream:
            if prepared.response_format is not None and cfg.guards.schema_guard.enabled:
                try:
                    outcome = await pipeline.stream_buffered(prepared)
                except EngineError as exc:
                    return _engine_error(exc, prepared)
                return Response(
                    content=outcome.sse_body or SSE_DONE,
                    media_type="text/event-stream",
                    headers=_headers(prepared, outcome),
                )
            return StreamingResponse(
                pipeline.stream_prepared(prepared),
                media_type="text/event-stream",
                headers={**_headers(prepared), "cache-control": "no-cache"},
            )
        try:
            outcome = await pipeline.complete_prepared(prepared)
        except EngineError as exc:
            return _engine_error(exc, prepared)
        return JSONResponse(outcome.response or {}, headers=_headers(prepared, outcome))

    @app.get("/v1/models")
    async def models():
        try:
            data = await engine_client.models()
            return JSONResponse(data)
        except Exception:
            return JSONResponse(
                {
                    "object": "list",
                    "data": [
                        {"id": cfg.model_alias, "object": "model", "created": 0, "owned_by": "local"}
                    ],
                }
            )

    @app.get("/healthz")
    async def healthz():
        return JSONResponse({"status": "ok", "service": "agenticgate-moe-gateway"})

    @app.get("/readyz")
    async def readyz():
        try:
            ready = await engine_client.health()
        except Exception:
            ready = False
        if ready:
            return JSONResponse({"status": "ready", "upstream": cfg.upstream.base_url})
        return JSONResponse(
            {"status": "not_ready", "upstream": cfg.upstream.base_url}, status_code=503
        )

    @app.get("/metrics")
    async def metrics():
        return Response(content=telemetry.render(), media_type=PROMETHEUS_CONTENT_TYPE)

    @app.get("/v1/agx/status")
    async def agx_status(request: Request):
        status = telemetry.status()
        status["config"] = _public_config(cfg)
        status["request_id"] = request.headers.get("x-agx-request-id", "")
        return JSONResponse(status)

    @app.post("/v1/agx/reset")
    async def agx_reset():
        telemetry.reset()
        return JSONResponse(
            {"status": "ok", "reset": True, "counters": telemetry.status()["counters"]}
        )

    return app


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agx-gateway", description="AgenticGate-MoE OpenAI-compatible gateway"
    )
    parser.add_argument("--config", default=None, help="YAML config path (defaults when omitted)")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    if args.host:
        cfg.server.host = args.host
    if args.port:
        cfg.server.port = args.port
    import uvicorn

    uvicorn.run(
        create_app(cfg),
        host=cfg.server.host,
        port=cfg.server.port,
        log_level=cfg.server.log_level.lower(),
    )
    return 0
