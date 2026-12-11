
"""Async upstream engine client for llama.cpp / vLLM OpenAI-compatible servers (CONTRACT 4.4/4.6).

The gateway talks HTTP only; tests inject a FakeEngine implementing EngineProtocol, so no network,
model or GPU is ever required for the test suite.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, AsyncIterator, Protocol, runtime_checkable

import httpx

from .config import GatewayConfig, UpstreamConfig


class EngineError(RuntimeError):
    """Raised when the upstream engine cannot be reached or returns an error response."""

    def __init__(self, message: str, *, status_code: int | None = None, body: str = "") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.body = body


@dataclass(frozen=True, slots=True)
class UpstreamChunk:
    """One parsed SSE chunk from the upstream server (data payload plus optional event name)."""

    data: str
    event: str | None = None

    @property
    def is_done(self) -> bool:
        return self.data.strip() == "[DONE]"


@runtime_checkable
class EngineProtocol(Protocol):
    """Minimal surface the pipeline needs; a FakeEngine can implement just these methods."""

    async def aclose(self) -> None: ...

    async def health(self) -> bool: ...

    async def models(self) -> dict[str, Any]: ...

    async def complete(self, payload: dict[str, Any]) -> dict[str, Any]: ...

    def stream_chat(self, payload: dict[str, Any]) -> AsyncIterator[UpstreamChunk]: ...


async def parse_sse_lines(lines: AsyncIterator[str]) -> AsyncIterator[UpstreamChunk]:
    """Parse an async line iterator into SSE chunks (blank line terminates an event)."""
    event: str | None = None
    data_lines: list[str] = []
    async for raw in lines:
        line = raw.rstrip("\r")
        if line == "":
            if data_lines:
                data = "\n".join(data_lines)
                yield UpstreamChunk(data=data, event=event)
                if data.strip() == "[DONE]":
                    return
            event = None
            data_lines = []
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if field == "event":
            event = value
        elif field == "data":
            data_lines.append(value)
    if data_lines:
        yield UpstreamChunk(data="\n".join(data_lines), event=event)


class EngineClient:
    """Small async httpx client for an OpenAI-compatible engine endpoint."""

    def __init__(
        self, config: UpstreamConfig | GatewayConfig, *, client: httpx.AsyncClient | None = None
    ) -> None:
        if isinstance(config, GatewayConfig):
            config = config.upstream
        self.config = config
        self.base_url = config.base_url.rstrip("/")
        self._client = client
        self._owns_client = client is None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            timeout = httpx.Timeout(self.config.timeout_s, connect=self.config.connect_timeout_s)
            self._client = httpx.AsyncClient(timeout=timeout)
        return self._client

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        return headers

    async def open(self) -> None:
        """Eagerly create the underlying httpx client (called from the app lifespan)."""
        self._get_client()

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    async def health(self) -> bool:
        try:
            response = await self._get_client().get(f"{self.base_url}/health", headers=self._headers())
        except httpx.HTTPError:
            return False
        return response.status_code == 200

    async def models(self) -> dict[str, Any]:
        response = await self._request("GET", "/v1/models")
        try:
            data = response.json()
        except ValueError as exc:
            raise EngineError(
                "upstream returned a non-JSON /v1/models response", body=response.text[:2000]
            ) from exc
        if not isinstance(data, dict):
            raise EngineError("upstream /v1/models response is not a JSON object")
        return data

    async def complete(self, payload: dict[str, Any]) -> dict[str, Any]:
        body = dict(payload)
        body["stream"] = False
        response = await self._request("POST", "/v1/chat/completions", body)
        try:
            data = response.json()
        except ValueError as exc:
            raise EngineError(
                "upstream returned a non-JSON completion", body=response.text[:2000]
            ) from exc
        if not isinstance(data, dict):
            raise EngineError("upstream completion is not a JSON object")
        return data

    async def stream_chat(self, payload: dict[str, Any]) -> AsyncIterator[UpstreamChunk]:
        body = dict(payload)
        body["stream"] = True
        client = self._get_client()
        url = f"{self.base_url}/v1/chat/completions"
        try:
            async with client.stream(
                "POST", url, json=body, headers=self._headers()
            ) as response:
                if response.status_code >= 400:
                    raw = await response.aread()
                    text = raw.decode("utf-8", errors="replace")[:2000]
                    raise EngineError(
                        f"upstream returned HTTP {response.status_code}",
                        status_code=response.status_code,
                        body=text,
                    )
                async for chunk in parse_sse_lines(response.aiter_lines()):
                    yield chunk
        except EngineError:
            raise
        except httpx.HTTPError as exc:
            raise EngineError(f"upstream stream failed: {exc}") from exc

    async def _request(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> httpx.Response:
        url = f"{self.base_url}{path}"
        try:
            response = await self._get_client().request(
                method, url, json=payload, headers=self._headers()
            )
        except httpx.HTTPError as exc:
            raise EngineError(f"upstream request failed: {exc}") from exc
        if response.status_code >= 400:
            raise EngineError(
                f"upstream returned HTTP {response.status_code}",
                status_code=response.status_code,
                body=response.text[:2000],
            )
        return response


def encode_json_line(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)
