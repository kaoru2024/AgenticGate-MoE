"""Gateway configuration models (CONTRACT section 4.2).

load_config(path) merges a YAML file (env-expanded through common.config) over the defaults below.
load_config(None) returns the defaults unchanged, so create_app() works without a config file.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from common.config import deep_merge, load_yaml


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ServerConfig(_Model):
    host: str = "127.0.0.1"
    port: int = Field(default=7070, ge=1, le=65535)
    log_level: str = "INFO"


class UpstreamConfig(_Model):
    base_url: str = "http://127.0.0.1:18080"
    api_key: str = ""
    timeout_s: float = Field(default=600.0, gt=0)
    connect_timeout_s: float = Field(default=10.0, gt=0)


class HistoryLossConfig(_Model):
    enabled: bool = True
    min_turns: int = Field(default=3, ge=0)
    reanchor_tool_results: bool = True
    max_anchor_chars: int = Field(default=6000, ge=200)
    effort_off_values: list[str] = Field(default_factory=lambda: ["off", "none", "false", "0"])
    marker: str = "[AGX-STATE-ANCHOR]"
    last_tool_results: int = Field(default=6, ge=0)
    tool_snippet_chars: int = Field(default=160, ge=0)


class DegradedRetryConfig(_Model):
    enabled: bool = True
    min_p: float = 0.01
    presence_penalty: float = 1.5


class LoopBreakerConfig(_Model):
    enabled: bool = True
    ngram_size: int = Field(default=12, ge=1)
    repeat_threshold: int = Field(default=6, ge=2)
    window_chars: int = Field(default=20000, ge=1)
    thinking_budget_chars: int = Field(default=8000, ge=0)
    max_chars: int = Field(default=60000, ge=0)
    abort: bool = True
    degraded_retry: DegradedRetryConfig = Field(default_factory=DegradedRetryConfig)


class SchemaGuardConfig(_Model):
    enabled: bool = True
    strip_upstream_grammar: bool = True
    max_retries: int = Field(default=1, ge=0)
    escalate_on_retry: bool = True


class EffortRouterConfig(_Model):
    enabled: bool = True
    default_effort: str = "low"
    escalate_to: str = "high"
    escalate_after_tool_errors: int = Field(default=2, ge=0)
    override_explicit: bool = False


class GuardsConfig(_Model):
    history_loss: HistoryLossConfig = Field(default_factory=HistoryLossConfig)
    loop_breaker: LoopBreakerConfig = Field(default_factory=LoopBreakerConfig)
    schema_guard: SchemaGuardConfig = Field(default_factory=SchemaGuardConfig)
    effort_router: EffortRouterConfig = Field(default_factory=EffortRouterConfig)


class LangfuseConfig(_Model):
    enabled: bool = False
    host: str = "http://localhost:3030"
    public_key: str = ""
    secret_key: str = ""


class TelemetryConfig(_Model):
    prometheus: bool = True
    trace_dir: str = "results/traces"
    langfuse: LangfuseConfig = Field(default_factory=LangfuseConfig)


class GatewayConfig(_Model):
    server: ServerConfig = Field(default_factory=ServerConfig)
    upstream: UpstreamConfig = Field(default_factory=UpstreamConfig)
    model_alias: str = "qwen4-35b-a3b-iq4xs"
    guards: GuardsConfig = Field(default_factory=GuardsConfig)
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)


def default_config() -> GatewayConfig:
    return GatewayConfig()


def load_config(path: str | Path | None = None) -> GatewayConfig:
    """Load a YAML config merged over the defaults; None returns the defaults."""
    if path is None:
        return GatewayConfig()
    raw = load_yaml(path)
    merged = deep_merge(GatewayConfig().model_dump(mode="python"), raw)
    return GatewayConfig.model_validate(merged)
