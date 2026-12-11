"""Data models shared by the harness, the gateway traces and the report layer.

The JSONL/JSON files produced here are the contract between experiment runs, the report
generator and the Langfuse exporter, so field names are stable and additive-only.
"""

from __future__ import annotations

import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Arm = Literal["baseline", "gateway", "gateway-noschema", "gateway-noloop"]
Suite = Literal["data_trap", "code_repair"]
Backend = Literal["llama_server", "vllm", "openai_compat", "strata", "mock"]


def now() -> float:
    return time.time()


def iso(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ts if ts is not None else now())) + "Z"


# --------------------------------------------------------------------------- tasks


class VerifySpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command: list[str]
    timeout_s: int = 120
    env: dict[str, str] = Field(default_factory=dict)


class TaskSpec(BaseModel):
    """One deterministic trap task (see tasks/schema/task.schema.json)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    suite: Suite
    title: str
    difficulty: Literal["easy", "medium", "hard"] = "hard"
    tags: list[str] = Field(default_factory=list)
    system_prompt: str
    user_prompt: str
    tools: list[str] = Field(default_factory=lambda: ["exec_python", "read_file", "write_file", "list_files"])
    max_turns: int = 8
    time_budget_s: int = 900
    fixture: str
    verify: VerifySpec
    gold: str | None = None
    anti_gold: str | None = None
    expected_failure_modes: list[str] = Field(default_factory=list)
    notes: str = ""
    task_dir: str = ""

    @property
    def short_title(self) -> str:
        return self.title if len(self.title) <= 64 else self.title[:61] + "..."


# --------------------------------------------------------------------------- episodes


class ToolCallRec(BaseModel):
    id: str
    name: str
    arguments: str = "{}"
    parsed_arguments: dict[str, Any] | None = None


class ToolResultRec(BaseModel):
    call_id: str
    name: str = ""
    ok: bool = True
    content: str = ""
    duration_ms: float = 0.0
    error_kind: str | None = None  # timeout | exception | denied | non_zero_exit


class TurnRecord(BaseModel):
    turn: int
    request_started_at: float = Field(default_factory=now)
    first_token_at: float | None = None
    finished_at: float = Field(default_factory=now)
    text: str = ""
    think: str = ""
    tool_calls: list[ToolCallRec] = Field(default_factory=list)
    tool_results: list[ToolResultRec] = Field(default_factory=list)
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    finish_reason: str | None = None
    trips: list[str] = Field(default_factory=list)
    schema_retries: int = 0
    effort: str | None = None
    usage: dict[str, Any] = Field(default_factory=dict)

    @property
    def ttft_ms(self) -> float | None:
        if self.first_token_at is None:
            return None
        return round((self.first_token_at - self.request_started_at) * 1000.0, 2)

    @property
    def total_ms(self) -> float:
        return round((self.finished_at - self.request_started_at) * 1000.0, 2)


class VerifyResult(BaseModel):
    passed: bool = False
    score: float = 0.0
    command: list[str] = Field(default_factory=list)
    returncode: int = -1
    stdout: str = ""
    stderr: str = ""
    duration_ms: float = 0.0
    detail: dict[str, Any] = Field(default_factory=dict)


class EpisodeRecord(BaseModel):
    episode_id: str
    run_id: str = ""
    task_id: str
    suite: Suite
    arm: str = "baseline"
    engine: str = ""
    model: str = ""
    seed: int = 0
    group_id: str | None = None
    started_at: float = Field(default_factory=now)
    finished_at: float = Field(default_factory=now)
    turns: list[TurnRecord] = Field(default_factory=list)
    verify: VerifyResult = Field(default_factory=VerifyResult)
    error: str | None = None
    trace_path: str = ""
    tags: dict[str, Any] = Field(default_factory=dict)

    @property
    def duration_s(self) -> float:
        return round(self.finished_at - self.started_at, 3)

    @property
    def tool_calls(self) -> int:
        return sum(len(t.tool_calls) for t in self.turns)

    @property
    def tool_errors(self) -> int:
        return sum(1 for t in self.turns for r in t.tool_results if not r.ok)

    @property
    def trips(self) -> list[str]:
        return [trip for t in self.turns for trip in t.trips]

    @property
    def ttfts_ms(self) -> list[float]:
        return [t.ttft_ms for t in self.turns if t.ttft_ms is not None]

    @property
    def complexity(self) -> dict[str, Any]:
        return {
            "turns": len(self.turns),
            "tool_calls": self.tool_calls,
            "tool_errors": self.tool_errors,
            "trips": len(self.trips),
            "duration_s": self.duration_s,
        }


class RunRecord(BaseModel):
    run_id: str
    experiment: str = ""
    arm: str = ""
    engine: str = ""
    model: str = ""
    fingerprint_path: str = ""
    started_at: str = Field(default_factory=iso)
    finished_at: str = ""
    episodes: list[EpisodeRecord] = Field(default_factory=list)
    aggregates: dict[str, Any] = Field(default_factory=dict)
    config: dict[str, Any] = Field(default_factory=dict)
    notes: str = ""


# --------------------------------------------------------------------------- fingerprint


class GpuSample(BaseModel):
    timestamp: float = Field(default_factory=now)
    temp_c: float | None = None
    sm_clock_mhz: int | None = None
    mem_clock_mhz: int | None = None
    power_w: float | None = None
    power_limit_w: float | None = None
    mem_used_mib: int | None = None
    utilization_pct: float | None = None


class EngineFingerprint(BaseModel):
    name: str
    backend: Backend = "llama_server"
    binary: str = ""
    version: str = ""
    commit: str | None = None
    flags: list[str] = Field(default_factory=list)
    host: str = ""
    port: int | None = None
    started_at: float | None = None
    startup_s: float | None = None


class ModelFingerprint(BaseModel):
    name: str
    path: str
    size_bytes: int = 0
    quant: str = ""
    sha256: str | None = None
    sha256_mode: Literal["full", "partial", "none"] = "none"
    mmproj: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict)


class HostFingerprint(BaseModel):
    hostname: str = ""
    os: str = ""
    cpu: str = ""
    logical_cpus: int = 0
    ram_gb: float = 0.0
    gpu: list[dict[str, Any]] = Field(default_factory=list)
    driver: str = ""
    cuda: str = ""
    wslconfig: dict[str, Any] = Field(default_factory=dict)
    powershell: str = ""
    free_disk_gb: dict[str, float] = Field(default_factory=dict)


class Fingerprint(BaseModel):
    schema_version: Literal["agx-fingerprint/1"] = "agx-fingerprint/1"
    created_at: str = Field(default_factory=iso)
    run_id: str = ""
    experiment: str = ""
    task_bank_hash: str = ""
    host: HostFingerprint = Field(default_factory=HostFingerprint)
    engines: list[EngineFingerprint] = Field(default_factory=list)
    models: list[ModelFingerprint] = Field(default_factory=list)
    gpu_samples: list[GpuSample] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- GRPO


class GroupRecord(BaseModel):
    """Simulated GRPO rollout group (G samples of the same prompt)."""

    group_id: str
    task_id: str
    seed_base: int = 0
    group_size: int = 4
    started_at: float = Field(default_factory=now)
    finished_at: float = Field(default_factory=now)
    episode_ids: list[str] = Field(default_factory=list)
    outcomes: list[bool] = Field(default_factory=list)
    mixed_outcome: bool = False
    group_success_rate: float = 0.0
    makespan_s: float = 0.0
    median_episode_s: float = 0.0
    straggler_slowdown: float = 1.0
    straggler_episode_id: str | None = None
    turn_timeline: list[dict[str, Any]] = Field(default_factory=list)
