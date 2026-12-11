"""Multi-turn episode runner: model loop + tools + verification + trace persistence."""

from __future__ import annotations

import json
import tempfile
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

from eval_harness.bank import fixture_dir
from eval_harness.models import EpisodeRecord, TaskSpec, TurnRecord, VerifyResult
from eval_harness.sandbox import Sandbox
from eval_harness.tools import ToolDispatcher
from eval_harness.verifier import run_verification

if TYPE_CHECKING:  # pragma: no cover - typing only
    from eval_harness.client import ChatClient


def _slug(value: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in str(value))
    return cleaned.strip("-") or "episode"


class EpisodeRunner:
    """Runs one deterministic multi-turn episode and verifies the resulting workspace."""

    def __init__(
        self,
        client: ChatClient,
        task: TaskSpec,
        run_id: str,
        arm: str = "baseline",
        seed: int = 0,
        engine: str = "",
        model: str = "",
        group_id: str | None = None,
        sandbox_root: Path | None = None,
        sandbox_backend: str = "local",
        temperature: float = 0.2,
        max_tokens: int = 2048,
        request_extra: dict | None = None,
        start_barrier=None,
        trace_dir: Path | None = None,
        out_dir: Path | None = None,
        do_verify: bool = True,
    ) -> None:
        self.client = client
        self.task = task
        self.run_id = run_id
        self.arm = arm
        self.seed = int(seed)
        self.engine = engine
        self.model = model
        self.group_id = group_id
        self.sandbox_root = Path(sandbox_root) if sandbox_root else None
        self.sandbox_backend = sandbox_backend
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.request_extra = dict(request_extra) if request_extra else None
        self.start_barrier = start_barrier
        self.trace_dir = Path(trace_dir) if trace_dir else None
        self.out_dir = Path(out_dir) if out_dir else None
        self.do_verify = do_verify

    # ------------------------------------------------------------------ helpers

    def _episode_id(self) -> str:
        return f"{_slug(self.run_id)}-{_slug(self.task.id)}-s{self.seed}-{uuid.uuid4().hex[:8]}"

    def _sandbox_root(self, episode_id: str) -> Path:
        if self.sandbox_root is not None:
            return self.sandbox_root / episode_id
        return Path(tempfile.mkdtemp(prefix="agx-episode-"))

    def _trace(self, path: Path | None, payload: dict[str, Any]) -> None:
        if path is None:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")

    # ------------------------------------------------------------------ main loop

    async def run(self) -> EpisodeRecord:
        started_at = time.time()
        episode_id = self._episode_id()
        trace_path = (self.trace_dir / f"{episode_id}.jsonl") if self.trace_dir else None
        sandbox = Sandbox.create(
            fixture_dir(self.task),
            self._sandbox_root(episode_id),
            backend=self.sandbox_backend,
            timeout_s=max(30, min(int(self.task.time_budget_s), 900)),
        )
        dispatcher = ToolDispatcher(sandbox)
        tool_schemas = dispatcher.available(list(self.task.tools)) or None
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.task.system_prompt},
            {"role": "user", "content": self.task.user_prompt},
        ]
        turns: list[TurnRecord] = []
        error: str | None = None
        tags: dict[str, Any] = {}
        verify = VerifyResult(passed=False, command=list(self.task.verify.command), returncode=-1)
        self._trace(
            trace_path,
            {"type": "episode_start", "episode_id": episode_id, "task_id": self.task.id, "seed": self.seed,
             "arm": self.arm, "group_id": self.group_id, "started_at": started_at},
        )
        try:
            for turn_number in range(1, int(self.task.max_turns) + 1):
                if turn_number == 1 and self.start_barrier is not None:
                    await self.start_barrier.wait()
                request_started_at = time.time()
                try:
                    response = await self.client.chat(
                        messages,
                        tool_schemas,
                        temperature=self.temperature,
                        seed=self.seed,
                        max_tokens=self.max_tokens,
                        stream=True,
                        include_usage=True,
                        extra=self.request_extra,
                    )
                except Exception as exc:  # client errors end the episode but still verify
                    error = f"{type(exc).__name__}: {exc}"
                    turns.append(
                        TurnRecord(
                            turn=turn_number,
                            request_started_at=request_started_at,
                            finished_at=time.time(),
                            finish_reason="client_error",
                        )
                    )
                    self._trace(trace_path, {"type": "client_error", "turn": turn_number, "error": error})
                    break
                turn = TurnRecord(
                    turn=turn_number,
                    request_started_at=request_started_at,
                    first_token_at=response.first_token_at,
                    finished_at=response.finished_at,
                    text=response.text,
                    think=response.think,
                    tool_calls=list(response.tool_calls),
                    finish_reason=response.finish_reason,
                    usage=dict(response.usage or {}),
                )
                usage = response.usage or {}
                turn.prompt_tokens = usage.get("prompt_tokens")
                turn.completion_tokens = usage.get("completion_tokens")
                assistant_message: dict[str, Any] = {"role": "assistant", "content": response.text or ""}
                if response.think:
                    assistant_message["reasoning_content"] = response.think
                if response.tool_calls:
                    assistant_message["tool_calls"] = [
                        {
                            "id": call.id,
                            "type": "function",
                            "function": {"name": call.name, "arguments": call.arguments},
                        }
                        for call in response.tool_calls
                    ]
                messages.append(assistant_message)
                self._trace(trace_path, {"type": "message", "turn": turn_number, "message": assistant_message})
                if not response.tool_calls:
                    turns.append(turn)
                    self._trace(trace_path, {"type": "turn", "turn": turn.model_dump(mode="json")})
                    break
                for call in response.tool_calls:
                    result = dispatcher.dispatch(call.name, call.arguments)
                    result.call_id = call.id
                    turn.tool_results.append(result)
                    tool_message = {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "name": call.name,
                        "content": result.content,
                    }
                    messages.append(tool_message)
                    self._trace(trace_path, {"type": "message", "turn": turn_number, "message": tool_message})
                turns.append(turn)
                self._trace(trace_path, {"type": "turn", "turn": turn.model_dump(mode="json")})
            else:
                tags["turn_budget_exhausted"] = True
            if self.do_verify:
                verify = run_verification(sandbox, self.task)
            else:
                verify = VerifyResult(
                    passed=False,
                    command=list(self.task.verify.command),
                    returncode=-1,
                    detail={"skipped": True},
                )
            if turns and turns[-1].finish_reason == "client_error":
                tags["client_error"] = True
        finally:
            self._trace(trace_path, {"type": "verify", "passed": verify.passed, "command": list(verify.command)})
            sandbox.cleanup()
        finished_at = time.time()
        record = EpisodeRecord(
            episode_id=episode_id,
            run_id=self.run_id,
            task_id=self.task.id,
            suite=self.task.suite,
            arm=self.arm,
            engine=self.engine,
            model=self.model,
            seed=self.seed,
            group_id=self.group_id,
            started_at=started_at,
            finished_at=finished_at,
            turns=turns,
            verify=verify,
            error=error,
            trace_path=str(trace_path) if trace_path else "",
            tags=tags,
        )
        if self.out_dir is not None:
            episodes_dir = self.out_dir / "episodes"
            episodes_dir.mkdir(parents=True, exist_ok=True)
            (episodes_dir / f"{episode_id}.json").write_text(
                json.dumps(record.model_dump(mode="json"), indent=2, ensure_ascii=False, default=str) + "\n",
                encoding="utf-8",
            )
        self._trace(
            trace_path,
            {"type": "episode_end", "episode_id": episode_id, "duration_s": record.duration_s,
             "passed": record.verify.passed, "error": record.error},
        )
        return record
