"""agx command line interface for the AgenticGate-MoE harness.

Optional modules (fingerprint, metrics, report, dsh_adapter, bank) are imported lazily inside the
handlers so a partially-landed tree never breaks import or --help. Every command returns 0 on
success and 2 on a handled error.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import subprocess
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any


def _slug(value: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "._-" else "-" for ch in str(value))
    return cleaned.strip("-") or "x"


def _utc_stamp() -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())


def _json_dump(path: Path, data: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    return path


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False, default=str))


def _parse_int_list(raw: str | None, default: list[int] | None = None) -> list[int]:
    if not raw:
        return list(default or [1])
    values: list[int] = []
    for token in str(raw).replace(" ", ",").split(","):
        token = token.strip()
        if not token:
            continue
        if "-" in token and not token.startswith("-"):
            start, _, end = token.partition("-")
            try:
                values.extend(range(int(start), int(end) + 1))
                continue
            except ValueError:
                pass
        try:
            values.append(int(token))
        except ValueError:
            continue
    return values or list(default or [1])

def _request_extra(args) -> dict | None:
    # Extra request-body fields shared by every episode.
    import json

    extra: dict = {}
    effort = getattr(args, "reasoning_effort", "")
    if effort:
        extra["reasoning_effort"] = effort
    raw = getattr(args, "chat_template_kwargs", "")
    if raw:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise SystemExit("--chat-template-kwargs must be a JSON object")
        extra["chat_template_kwargs"] = parsed
    return extra or None


# --------------------------------------------------------------------------- tasks


def _resolve_tasks(args) -> list:
    from eval_harness.bank import load_bank

    suite = getattr(args, "suite", None)
    suites = [suite] if suite else None
    ids = [item for item in (getattr(args, "task", None) or []) if item]
    tasks = load_bank(suites=suites, ids=ids or None)
    limit = getattr(args, "limit", None)
    if limit:
        tasks = tasks[: int(limit)]
    return tasks


# --------------------------------------------------------------------------- run plumbing


def _local_aggregates(run) -> dict:
    episodes = run.episodes
    count = len(episodes)
    passed = sum(1 for episode in episodes if episode.verify.passed)
    return {
        "episodes": count,
        "verified_passes": passed,
        "pass_rate": round(passed / count, 4) if count else 0.0,
        "turns": sum(len(episode.turns) for episode in episodes),
        "tool_calls": sum(episode.tool_calls for episode in episodes),
        "tool_errors": sum(episode.tool_errors for episode in episodes),
        "errors": sum(1 for episode in episodes if episode.error),
    }


def _summarize(run) -> dict:
    try:
        from eval_harness.report import summarize_run  # type: ignore

        summary = summarize_run(run)
        if isinstance(summary, dict):
            return summary
    except Exception:
        pass
    return _local_aggregates(run)


def _write_fingerprint(run_dir: Path, run_id: str, experiment: str, engines: list[dict], models: list[dict]) -> tuple[str, str]:
    """Best-effort fingerprint artifact. Returns (path, error)."""
    path = run_dir / "fingerprint.json"
    try:
        from eval_harness.fingerprint import collect_fingerprint, write_fingerprint  # type: ignore

        fingerprint = collect_fingerprint(run_id=run_id, experiment=experiment, engines=engines, models=models)
        written = write_fingerprint(fingerprint, path)
        return str(written), ""
    except Exception as exc:  # fingerprint module may not be landed yet
        _json_dump(path, {"error": f"fingerprint unavailable: {type(exc).__name__}: {exc}"})
        return str(path), f"{type(exc).__name__}: {exc}"


def _write_report(run, run_dir: Path) -> tuple[str, str]:
    path = run_dir / "report.md"
    try:
        from eval_harness.report import write_markdown  # type: ignore

        return str(write_markdown(run, path)), ""
    except Exception as exc:
        return "", f"{type(exc).__name__}: {exc}"


async def _run_batch(
    *,
    tasks: list,
    arm: str,
    base_url: str,
    model: str,
    seeds: list[int],
    run_id: str,
    experiment: str,
    out_dir: Path,
    do_verify: bool = True,
    temperature: float = 0.2,
    max_tokens: int = 2048,
    engine_id: str = "",
    engine_config: str = "",
    sandbox_backend: str = "local",
    request_extra: dict | None = None,
) -> Any:
    from eval_harness.client import ChatClient, reset_gateway
    from eval_harness.models import RunRecord, iso
    from eval_harness.runner import EpisodeRunner

    if arm == "gateway":
        await reset_gateway(base_url)

    client = ChatClient(base_url, model)
    episodes = []
    started_iso = iso()
    try:
        for seed in seeds:
            for task in tasks:
                runner = EpisodeRunner(
                    client,
                    task,
                    run_id,
                    arm=arm,
                    seed=seed,
                    engine=engine_id,
                    model=model,
                    sandbox_root=out_dir / "sandboxes",
                    sandbox_backend=sandbox_backend,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    request_extra=request_extra,
                    trace_dir=out_dir / "traces",
                    out_dir=out_dir,
                    do_verify=do_verify,
                )
                record = await runner.run()
                episodes.append(record)
                print(
                    f"  episode {record.episode_id} task={record.task_id} seed={record.seed} turns={len(record.turns)} passed={record.verify.passed} {record.duration_s:.1f}s",
                    flush=True,
                )
    finally:
        await client.aclose()
    run = RunRecord(
        run_id=run_id,
        experiment=experiment,
        arm=arm,
        engine=engine_id,
        model=model,
        started_at=started_iso,
        finished_at=iso(),
        episodes=episodes,
        config={
            "base_url": base_url,
            "seeds": list(seeds),
            "task_ids": [task.id for task in tasks],
            "engine_config": engine_config,
            "do_verify": do_verify,
            "temperature": temperature,
            "max_tokens": max_tokens,
        },
    )
    run.aggregates = _summarize(run)
    return run


def _persist_run(run, run_dir: Path, engines: list[dict], models: list[dict]) -> dict:
    run_dir.mkdir(parents=True, exist_ok=True)
    episodes_dir = run_dir / "episodes"
    episodes_dir.mkdir(parents=True, exist_ok=True)
    for episode in run.episodes:
        _json_dump(episodes_dir / f"{episode.episode_id}.json", episode.model_dump(mode="json"))
    fingerprint_path, fingerprint_error = _write_fingerprint(run_dir, run.run_id, run.experiment, engines, models)
    run.fingerprint_path = fingerprint_path
    _json_dump(run_dir / "run.json", run.model_dump(mode="json"))
    report_path, report_error = _write_report(run, run_dir)
    return {
        "run_dir": str(run_dir),
        "run_json": str(run_dir / "run.json"),
        "fingerprint": fingerprint_path,
        "fingerprint_error": fingerprint_error,
        "report": report_path,
        "report_error": report_error,
        "aggregates": run.aggregates,
    }


def _engine_artifacts(manager) -> tuple[list[dict], list[dict]]:
    """Describe an engine for the fingerprint artifact; never spawns or restarts it."""
    if manager is None:
        return [], []
    version, commit = "", None
    try:
        version, commit = manager.probe_version()
    except Exception:
        pass
    engines = [
        {
            "name": manager.engine_id,
            "backend": manager.backend,
            "binary": manager.binary,
            "host": manager.host,
            "port": manager.port,
            "flags": manager.build_argv(),
            "version": version,
            "commit": commit,
        }
    ]
    models = []
    if getattr(manager, "model_path", ""):
        models.append(
            {
                "name": manager.model_alias,
                "path": manager.model_path,
                "quant": str((manager.model or {}).get("quant") or ""),
                "mmproj": (manager.model or {}).get("mmproj"),
            }
        )
    return engines, models


def _default_model() -> str:
    return os.environ.get("AGX_MODEL_ALIAS", "qwen4-35b-a3b-iqxs")


# --------------------------------------------------------------------------- commands


def cmd_doctor(args) -> int:
    from common.paths import model_root, repo_path, results_root, tasks_root
    from eval_harness.sandbox import docker_daemon_problem

    report: dict[str, Any] = {
        "python": {"version": platform.python_version(), "executable": sys.executable},
        "platform": {"system": platform.platform(), "machine": platform.machine()},
        "repo": str(repo_path()),
        "tasks": {},
        "model_root": str(model_root()),
        "model_root_exists": model_root().exists(),
        "results_root": str(results_root()),
        "llama_binary": "",
        "llama_binary_exists": False,
        "gpu": [],
        "docker": docker_daemon_problem() or "ok",
        "gateway": {},
        "warnings": [],
    }
    try:
        from eval_harness.bank import discover_task_files, integrity_issues, load_task

        files = discover_task_files(tasks_root())
        report["tasks"]["files"] = len(files)
        counts: dict[str, int] = {}
        parsed = []
        for path in files:
            try:
                task = load_task(path)
            except Exception as exc:
                report["warnings"].append(f"task {path.name} invalid: {exc}")
                continue
            parsed.append(task)
            counts[task.suite] = counts.get(task.suite, 0) + 1
        report["tasks"]["by_suite"] = counts
        report["tasks"]["integrity_issues"] = integrity_issues(parsed)[:20]
        if not files:
            report["warnings"].append("task bank is empty: no tasks/*/*.yaml found")
    except Exception as exc:
        report["warnings"].append(f"task bank unavailable: {type(exc).__name__}: {exc}")

    binary = os.environ.get("AGX_LLAMA_BIN", "llama-server")
    report["llama_binary"] = binary
    report["llama_binary_exists"] = Path(binary).exists()
    if not report["llama_binary_exists"]:
        report["warnings"].append(f"llama.cpp binary not found at {binary}")

    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
        rows = [line.strip() for line in (proc.stdout or "").splitlines() if line.strip()]
        report["gpu"] = rows
        if proc.returncode != 0:
            report["warnings"].append(f"nvidia-smi returned {proc.returncode}")
    except (OSError, subprocess.SubprocessError) as exc:
        report["warnings"].append(f"nvidia-smi unavailable: {exc}")

    gateway = os.environ.get("AGX_GATEWAY_URL", "http://127.0.0.1:7070")
    try:
        import httpx

        with httpx.Client(timeout=2.0) as client:
            response = client.get(gateway.rstrip("/") + "/healthz")
        report["gateway"] = {"url": gateway, "status": response.status_code}
    except Exception as exc:
        report["gateway"] = {"url": gateway, "error": f"{type(exc).__name__}: {exc}"}

    print("agx doctor")
    print("  python        {} ({})".format(report["python"]["version"], report["python"]["executable"]))
    print("  platform      {}".format(report["platform"]["system"]))
    print("  repo          {}".format(report["repo"]))
    print("  tasks         {} file(s) {}".format(report["tasks"].get("files", 0), report["tasks"].get("by_suite", {})))
    print("  model root    {} exists={}".format(report["model_root"], report["model_root_exists"]))
    print("  results       {}".format(report["results_root"]))
    print("  llama binary  {} exists={}".format(report["llama_binary"], report["llama_binary_exists"]))
    print("  gpu           {}".format("; ".join(report["gpu"]) if report["gpu"] else "n/a"))
    print("  docker        {}".format(report["docker"]))
    print("  gateway       {}".format(report["gateway"]))
    if report["warnings"]:
        print("  warnings:")
        for warning in report["warnings"]:
            print(f"    - {warning}")
    print("  status        honest local report; no results are fabricated")
    return 0


def cmd_bank_validate(args) -> int:
    from eval_harness.bank import integrity_issues, load_bank

    root = Path(args.root) if args.root else None
    try:
        tasks = load_bank(root=root)
    except Exception as exc:
        print(f"bank invalid: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if not tasks:
        print(
            "bank validate FAILED: no tasks found under {} (expected tasks/data_traps and tasks/code_repair)".format(
                root or "tasks"
            ),
            file=sys.stderr,
        )
        return 2
    issues = integrity_issues(tasks)
    counts: dict[str, int] = {}
    for task in tasks:
        counts[task.suite] = counts.get(task.suite, 0) + 1
    print(f"tasks: {len(tasks)} ({counts})")
    if issues:
        for issue in issues:
            print(f"  - {issue}", file=sys.stderr)
        print(f"bank validate FAILED: {len(issues)} issue(s)", file=sys.stderr)
        return 2
    print("bank validate OK")
    return 0


def cmd_bank_selftest(args) -> int:
    from eval_harness.bank import load_bank
    from eval_harness.verifier import selftest_task

    ids = _parse_ids(args.ids)
    try:
        tasks = load_bank(ids=ids or None)
    except Exception as exc:
        print(f"bank selftest failed to load tasks: {exc}", file=sys.stderr)
        return 2
    if not tasks:
        print("bank selftest FAILED: no tasks found", file=sys.stderr)
        return 2
    results = []
    failures = 0
    for task in tasks:
        result = selftest_task(task)
        results.append(result)
        ok = result["gold_passed"] and result["anti_gold_rejected"]
        if not ok:
            failures += 1
        print(
            "  {} gold={} anti_gold_rejected={}".format(
                task.id, result["gold_passed"], result["anti_gold_rejected"]
            )
        )
    if args.json:
        _json_dump(Path(args.json), {"results": results, "failures": failures, "total": len(results)})
    print(f"bank selftest: {len(results) - failures}/{len(results)} passed")
    return 0 if failures == 0 else 2


def _parse_ids(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [token.strip() for token in raw.replace(" ", ",").split(",") if token.strip()]


def cmd_run(args) -> int:
    return asyncio.run(_cmd_run_async(args))


async def _cmd_run_async(args) -> int:
    from common.paths import results_root
    from eval_harness.engine import EngineManager

    tasks = _resolve_tasks(args)
    if not tasks:
        print("no tasks matched (use --task DT-001 or --suite data_trap); run 'agx bank validate'", file=sys.stderr)
        return 2
    arm = args.arm
    seeds = _parse_int_list(args.seeds)
    extra = _request_extra(args)
    manager = None
    started_engine = False
    base_url = args.base_url
    engine_id = ""
    engine_config = args.engine or ""
    engines: list[dict] = []
    models: list[dict] = []
    try:
        if not base_url:
            if not args.engine:
                print("either --engine <yaml> or --base-url <url> is required", file=sys.stderr)
                return 2
            manager = EngineManager(args.engine)
            engine_id = manager.engine_id
            fingerprint = manager.start()
            engines.append(fingerprint.model_dump(mode="json"))
            started_engine = True
            base_url = manager.url
        else:
            engine_id = Path(args.engine).stem if args.engine else ""
            if args.engine:
                manager = EngineManager(args.engine)
                engines, models = _engine_artifacts(manager)
        model = args.model or (manager.model_alias if manager is not None else _default_model())
        experiment = args.experiment or (manager.engine_id if manager is not None else arm)
        run_id = f"{_slug(experiment)}-{_slug(arm)}-{_utc_stamp()}"
        out_base = Path(args.out) if args.out else results_root() / _slug(experiment)
        run_dir = out_base / run_id
        print(f"agx run experiment={experiment} arm={arm} model={model} base_url={base_url}")
        run = await _run_batch(
            tasks=tasks,
            arm=arm,
            base_url=base_url,
            model=model,
            seeds=seeds,
            run_id=run_id,
            experiment=experiment,
            out_dir=run_dir,
            do_verify=not args.no_verify,
            temperature=args.temperature,
            max_tokens=args.max_tokens,
            engine_id=engine_id,
            engine_config=engine_config,
            request_extra=extra,
        )
        if not models and manager is not None:
            models = [
                {
                    "name": manager.model_alias,
                    "path": manager.model_path,
                    "quant": str((manager.model or {}).get("quant") or ""),
                }
            ]
        info = _persist_run(run, run_dir, engines, models)
        print(json.dumps({"run_id": run_id, **info}, indent=2, ensure_ascii=False, default=str))
        return 0
    finally:
        if manager is not None and started_engine:
            try:
                manager.stop()
            except Exception as exc:
                print(f"warning: engine stop failed: {exc}", file=sys.stderr)


def cmd_grpo(args) -> int:
    return asyncio.run(_cmd_grpo_async(args))


async def _cmd_grpo_async(args) -> int:
    from common.paths import results_root
    from eval_harness.client import ChatClient
    from eval_harness.engine import EngineManager
    from eval_harness.grpo import GrpoGroupRunner
    from eval_harness.models import RunRecord, iso
    from eval_harness.runner import EpisodeRunner

    tasks = _resolve_tasks(args)
    if not tasks:
        print("no task matched for grpo (--task required)", file=sys.stderr)
        return 2
    task = tasks[0]
    raw_seeds = (args.seeds or "").strip()
    if not raw_seeds:
        groups_requested = 4
    elif raw_seeds.isdigit():
        groups_requested = max(1, int(raw_seeds))
    else:
        groups_requested = max(1, len(_parse_int_list(raw_seeds)))
    group_size = int(args.group_size)
    manager = None
    started_engine = False
    base_url = args.base_url
    engines: list[dict] = []
    models: list[dict] = []
    extra = _request_extra(args)
    try:
        if not base_url:
            if not args.engine:
                print("either --engine <yaml> or --base-url <url> is required", file=sys.stderr)
                return 2
            manager = EngineManager(args.engine)
            fingerprint = manager.start()
            engines.append(fingerprint.model_dump(mode="json"))
            started_engine = True
            base_url = manager.url
        elif args.engine:
            manager = EngineManager(args.engine)
            engines, models = _engine_artifacts(manager)
        model = args.model or (manager.model_alias if manager is not None else _default_model())
        experiment = args.experiment or f"{manager.engine_id if manager else task.id}-grpo"
        run_id = f"{_slug(experiment)}-grpo-{_utc_stamp()}"
        out_base = Path(args.out) if args.out else results_root() / _slug(experiment)
        run_dir = out_base / run_id
        client = ChatClient(base_url, model)
        records = []
        episodes = []
        try:
            for group_index in range(groups_requested):
                group_id = f"{_slug(task.id)}-g{group_index + 1}"
                seed_base = group_index * group_size

                def make_runner(seed: int, barrier, _group_id=group_id):
                    return EpisodeRunner(
                        client,
                        task,
                        run_id,
                        arm=args.arm,
                        seed=seed,
                        engine=args.engine or "",
                        model=model,
                        group_id=_group_id,
                        sandbox_root=run_dir / "sandboxes",
                        sandbox_backend=args.sandbox,
                        temperature=args.temperature,
                        max_tokens=args.max_tokens,
                        request_extra=extra,
                        start_barrier=barrier,
                        trace_dir=run_dir / "traces",
                        out_dir=run_dir,
                        do_verify=not args.no_verify,
                    )

                group_runner = GrpoGroupRunner(
                    make_runner, task, group_size=group_size, seed_base=seed_base,
                    group_id=group_id, out_dir=run_dir,
                )
                record, group_episodes = await group_runner.run()
                records.append(record)
                episodes.extend(group_episodes)
                print(
                    f"  group {record.group_id} success_rate={record.group_success_rate:.2f} mixed={record.mixed_outcome} makespan={record.makespan_s:.2f}s straggler={record.straggler_episode_id}",
                    flush=True,
                )
        finally:
            await client.aclose()
        run = RunRecord(
            run_id=run_id,
            experiment=experiment,
            arm=args.arm,
            engine=args.engine or "",
            model=model,
            started_at=iso(),
            finished_at=iso(),
            episodes=episodes,
            config={
                "group_size": group_size,
                "groups": groups_requested,
                "task_id": task.id,
                "base_url": base_url,
            },
        )
        run.aggregates = _local_aggregates(run)
        run.aggregates["groups"] = [record.model_dump(mode="json") for record in records]
        run.aggregates["mean_group_success_rate"] = (
            sum(record.group_success_rate for record in records) / len(records) if records else 0.0
        )
        info = _persist_run(run, run_dir, engines, models)
        print(json.dumps({"run_id": run_id, "groups": len(records), **info}, indent=2, ensure_ascii=False, default=str))
        return 0
    finally:
        if manager is not None and started_engine:
            try:
                manager.stop()
            except Exception as exc:
                print(f"warning: engine stop failed: {exc}", file=sys.stderr)


def cmd_matrix(args) -> int:
    return asyncio.run(_cmd_matrix_async(args))


async def _cmd_matrix_async(args) -> int:
    from common.config import load_yaml
    from common.paths import results_root
    from eval_harness.engine import EngineManager
    from eval_harness.experiment import expand_matrix, matrix_hash

    config = load_yaml(args.config)
    extra = _request_extra(args)
    plan = expand_matrix(config)
    digest = matrix_hash(plan)
    if args.limit:
        plan = plan[: int(args.limit)]
    document = {"config": str(args.config), "matrix_hash": digest, "items": plan}
    _print_json(document)
    if args.dry_run:
        return 0
    cooldown_s = float(config.get("cooldown_s") or 0)
    out_base = Path(args.out) if args.out else results_root() / "matrix" / _slug(digest[:12])
    manager = None
    started_engine = False
    current_config: str | None = None
    runs: list[dict] = []
    try:
        for item in plan:
            engine_config = item.get("engine_config") or ""
            if engine_config and engine_config != current_config:
                if manager is not None:
                    manager.stop()
                    manager = None
                    if cooldown_s > 0:
                        print(f"  cooldown {cooldown_s:.0f}s between engines (16 GB rule)")
                        time.sleep(cooldown_s)
                manager = EngineManager(engine_config)
                manager.start()
                started_engine = True
                current_config = engine_config
            if manager is not None:
                direct_url = manager.url
                engine_id = manager.engine_id
                model = args.model or manager.model_alias
            else:
                direct_url = item.get("engine_base_url") or ""
                engine_id = item.get("engine_id") or ""
                model = args.model or _default_model()
            base_url = item.get("gateway_url") if item.get("arm") == "gateway" else direct_url
            if not base_url:
                print("  skipping item {}: no base url".format(item.get("index")), file=sys.stderr)
                continue
            tasks = _resolve_item_tasks(item)
            if not tasks:
                print("  skipping item {}: no tasks".format(item.get("index")), file=sys.stderr)
                continue
            run_id = "{}-{}-{}-{}".format(
                _slug(item["experiment"]), _slug(item["block"]), _slug(item["arm"]), _utc_stamp()
            )
            run_dir = out_base / "items" / "{:03d}".format(int(item.get("index") or 0)) / run_id
            print(
                "  item {}/{} block={} arm={} engine={} tasks={} seeds={}".format(
                    item.get("index"), len(plan), item["block"], item["arm"], engine_id,
                    len(tasks), item["seeds"],
                )
            )
            run = await _run_batch(
                tasks=tasks,
                arm=item["arm"],
                base_url=base_url,
                model=model,
                seeds=list(item["seeds"]),
                run_id=run_id,
                experiment=item["experiment"],
                out_dir=run_dir,
                do_verify=not args.no_verify,
                temperature=args.temperature,
                max_tokens=args.max_tokens,
                engine_id=engine_id,
                engine_config=engine_config,
                request_extra=extra,
            )
            engines = []
            models = []
            if manager is not None:
                engines, models = _engine_artifacts(manager)
            info = _persist_run(run, run_dir, engines, models)
            runs.append(
                {
                    "index": item.get("index"),
                    "block": item["block"],
                    "arm": item["arm"],
                    "engine_id": engine_id,
                    "run_dir": info["run_dir"],
                    "aggregates": run.aggregates,
                }
            )
    finally:
        if manager is not None and started_engine:
            try:
                manager.stop()
            except Exception as exc:
                print(f"warning: engine stop failed: {exc}", file=sys.stderr)
    summary_path = _json_dump(out_base / "matrix.json", {"matrix_hash": digest, "runs": runs})
    print(json.dumps({"matrix_hash": digest, "runs": runs, "summary": str(summary_path)}, indent=2, ensure_ascii=False, default=str))
    return 0


def _resolve_item_tasks(item: dict) -> list:
    from eval_harness.bank import load_bank

    ids = item.get("task_ids") or None
    suite = item.get("suite") or None
    tasks = load_bank(suites=[suite] if suite else None, ids=ids)
    limit = item.get("limit")
    if limit:
        tasks = tasks[: int(limit)]
    return tasks


def _model_payloads(requested: str) -> list[dict]:
    """Resolve --models all|name against configs/models.yaml into fingerprint specs."""
    try:
        from common.config import load_yaml
        from common.paths import repo_path

        registry_path = repo_path("configs", "models.yaml")
        if not registry_path.exists():
            print(f"warning: model registry not found: {registry_path}", file=sys.stderr)
            return []
        registry = load_yaml(registry_path)
    except Exception as exc:
        print(f"warning: cannot load model registry: {type(exc).__name__}: {exc}", file=sys.stderr)
        return []
    registry_models = registry.get("models") or {}
    raw = (requested or "all").strip()
    if raw.lower() in {"", "all", "*"}:
        wanted = list(registry_models)
    else:
        wanted = [token.strip() for token in raw.replace(" ", ",").split(",") if token.strip()]
    payloads: list[dict] = []
    for name in wanted:
        entry = registry_models.get(name)
        if not isinstance(entry, dict):
            print(f"warning: model {name!r} is not in configs/models.yaml", file=sys.stderr)
            continue
        base = Path(str(entry.get("dir") or ""))
        shards = entry.get("shards") or entry.get("files") or []
        path = str(base / str(shards[0])) if shards else (str(base) if base.exists() else "")
        payloads.append({"name": name, "path": path, "quant": str(entry.get("quant") or "")})
    return payloads


def cmd_fingerprint(args) -> int:
    from common.paths import results_root

    try:
        from eval_harness.fingerprint import collect_fingerprint, write_fingerprint
    except Exception as exc:
        print(f"fingerprint module unavailable: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    engine_payloads: list[dict] = []
    for engine_path in args.engine or []:
        from eval_harness.engine import EngineManager

        manager = EngineManager(engine_path)
        engine_payloads.append(
            {
                "name": manager.engine_id,
                "backend": manager.backend,
                "binary": manager.binary,
                "host": manager.host,
                "port": manager.port,
                "flags": manager.build_argv(),
            }
        )
    outer = Path(args.out) if args.out else results_root() / "fingerprints" / f"{_utc_stamp()}"
    if outer.suffix.lower() == ".json":
        target = outer
    else:
        target = outer / "fingerprint.json"
    model_payloads = _model_payloads(args.models)
    fingerprint = collect_fingerprint(
        engines=engine_payloads or None,
        models=model_payloads or None,
        hash_mode=args.hash_mode,
        notes=["agx fingerprint cli"],
    )
    written = write_fingerprint(fingerprint, target)
    print(str(written))
    return 0


def cmd_replay_dsh(args) -> int:
    from common.paths import results_root

    try:
        from eval_harness.dsh_adapter import analyze, export_openai_messages, parse_session, push_langfuse
    except Exception as exc:
        print(f"dsh_adapter unavailable: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    path = Path(args.path)
    if not path.is_absolute():
        base = Path(args.session_dir) if args.session_dir else Path.cwd()
        candidate = base / args.path
        path = candidate if candidate.exists() else path
    if not path.exists():
        print(f"session file not found: {path}", file=sys.stderr)
        return 2
    episodes = parse_session(path)
    analysis = analyze(episodes)
    out_base = Path(args.out) if args.out else results_root() / "dsh"
    out_base.mkdir(parents=True, exist_ok=True)
    corpus = export_openai_messages(episodes, out_base / f"{_slug(path.stem)}.messages.jsonl")
    payload: dict[str, Any] = {"episodes": len(episodes), "analysis": analysis, "corpus": str(corpus)}
    if args.langfuse:
        host = os.environ.get("LANGFUSE_HOST", "http://localhost:3030")
        public_key = os.environ.get("LANGFUSE_PUBLIC_KEY", "")
        secret_key = os.environ.get("LANGFUSE_SECRET_KEY", "")
        if not public_key or not secret_key:
            print("LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY are required for --langfuse", file=sys.stderr)
            return 2
        payload["langfuse"] = push_langfuse(episodes, host, public_key, secret_key)
    print(json.dumps(payload, indent=2, ensure_ascii=False, default=str))
    return 0


def _find_run_json(target: Path) -> Path | None:
    if target.is_file():
        return target
    if target.is_dir():
        candidates = sorted(target.rglob("run.json"), key=lambda path: path.stat().st_mtime, reverse=True)
        return candidates[0] if candidates else None
    return None


def cmd_report(args) -> int:
    from eval_harness.models import RunRecord

    run_path = _find_run_json(Path(args.run))
    if run_path is None:
        print(f"run.json not found under {args.run}", file=sys.stderr)
        return 2
    try:
        run = RunRecord.model_validate(json.loads(run_path.read_text(encoding="utf-8")))
    except Exception as exc:
        print(f"cannot load run record: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    summary = _summarize(run)
    out = Path(args.out) if args.out else run_path.parent / "report.md"
    if out.suffix.lower() != ".md":
        out = out / "report.md"
    try:
        from eval_harness.report import write_markdown  # type: ignore

        written = write_markdown(run, out)
        path = str(written)
        error = ""
    except Exception as exc:
        path = ""
        error = f"{type(exc).__name__}: {exc}"
    print(json.dumps({"run": str(run_path), "report": path, "error": error, "summary": summary}, indent=2, ensure_ascii=False, default=str))
    return 0 if not error else 2


def cmd_engine(args) -> int:
    from eval_harness.engine import EngineManager

    manager = EngineManager(args.config)
    if args.action == "start":
        fingerprint = manager.start()
        _print_json(fingerprint.model_dump(mode="json"))
        return 0
    if args.action == "stop":
        manager.stop()
        print(f"stopped {manager.engine_id} (port {manager.port})")
        return 0
    _print_json(manager.status())
    return 0


def cmd_export_langfuse(args) -> int:
    from eval_harness.models import RunRecord

    try:
        from eval_harness.dsh_adapter import push_langfuse
    except Exception as exc:
        print(f"dsh_adapter unavailable: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    run_path = _find_run_json(Path(args.run))
    if run_path is None:
        print(f"run.json not found under {args.run}", file=sys.stderr)
        return 2
    run = RunRecord.model_validate(json.loads(run_path.read_text(encoding="utf-8")))
    host = args.host or os.environ.get("LANGFUSE_HOST", "http://localhost:3030")
    public_key = os.environ.get("LANGFUSE_PUBLIC_KEY", "")
    secret_key = os.environ.get("LANGFUSE_SECRET_KEY", "")
    if not public_key or not secret_key:
        print("LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY are required", file=sys.stderr)
        return 2
    result = push_langfuse(run.episodes, host, public_key, secret_key)
    print(json.dumps({"run": str(run_path), "host": host, "result": result}, indent=2, ensure_ascii=False, default=str))
    return 0


# --------------------------------------------------------------------------- parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agx", description="AgenticGate-MoE eval harness CLI")
    parser.add_argument("--version", action="version", version="agx 0.1.0")
    subparsers = parser.add_subparsers(dest="command", metavar="<command>")

    doctor = subparsers.add_parser("doctor", help="honest environment report")
    doctor.set_defaults(handler=cmd_doctor)

    bank = subparsers.add_parser("bank", help="task-bank validation and selftest")
    bank_sub = bank.add_subparsers(dest="bank_command", metavar="<action>")
    validate = bank_sub.add_parser("validate", help="validate task YAML + fixtures + graders")
    validate.add_argument("--root", default=None, help="tasks root (default tasks/)")
    validate.set_defaults(handler=cmd_bank_validate)
    selftest = bank_sub.add_parser("selftest", help="gold->pass / anti_gold->fail for each task")
    selftest.add_argument("--ids", default="", help="comma separated task ids")
    selftest.add_argument("--json", default="", help="write JSON report to this path")
    selftest.set_defaults(handler=cmd_bank_selftest)
    bank.set_defaults(handler=lambda args: _print_help(bank))

    run = subparsers.add_parser("run", help="run episodes for one arm")
    run.add_argument("--engine", default="", help="configs/engine/*.yaml")
    run.add_argument("--base-url", default="", help="existing OpenAI-compatible base url")
    run.add_argument("--arm", default="baseline", choices=["baseline", "gateway"])
    run.add_argument("--task", action="append", default=[], help="task id (repeatable)")
    run.add_argument("--suite", default="", choices=["", "data_trap", "code_repair"])
    run.add_argument("--seeds", default="1", help="comma separated seeds, e.g. 1,2,3")
    run.add_argument("--limit", type=int, default=0)
    run.add_argument("--out", default="", help="results base directory")
    run.add_argument("--model", default="")
    run.add_argument("--experiment", default="")
    run.add_argument("--temperature", type=float, default=0.2)
    run.add_argument("--max-tokens", type=int, default=2048)
    run.add_argument("--sandbox", default="local", choices=["local", "docker"])
    run.add_argument("--reasoning-effort", default="", help="inject reasoning_effort into every request (e.g. off, low, high)")
    run.add_argument("--chat-template-kwargs", default="", help="JSON merged into every request body (e.g. enable_thinking false)")
    run.add_argument("--no-verify", action="store_true")
    run.set_defaults(handler=cmd_run)

    grpo = subparsers.add_parser("grpo", help="simulated GRPO rollout groups")
    grpo.add_argument("--engine", default="")
    grpo.add_argument("--base-url", default="")
    grpo.add_argument("--task", action="append", default=[])
    grpo.add_argument("--suite", default="", choices=["", "data_trap", "code_repair"])
    grpo.add_argument("--group-size", type=int, default=4)
    grpo.add_argument("--seeds", default="", help="number of rollout groups (default 4; seeds advance by group_size)")
    grpo.add_argument("--arm", default="baseline", choices=["baseline", "gateway"])
    grpo.add_argument("--out", default="")
    grpo.add_argument("--model", default="")
    grpo.add_argument("--experiment", default="")
    grpo.add_argument("--temperature", type=float, default=0.2)
    grpo.add_argument("--max-tokens", type=int, default=2048)
    grpo.add_argument("--sandbox", default="local", choices=["local", "docker"])
    grpo.add_argument("--reasoning-effort", default="")
    grpo.add_argument("--chat-template-kwargs", default="")
    grpo.add_argument("--no-verify", action="store_true")
    grpo.add_argument("--limit", type=int, default=0)
    grpo.set_defaults(handler=cmd_grpo)

    matrix = subparsers.add_parser("matrix", help="expand and execute an experiment matrix")
    matrix.add_argument("--config", required=True, help="configs/experiments/*.yaml")
    matrix.add_argument("--dry-run", action="store_true")
    matrix.add_argument("--limit", type=int, default=0)
    matrix.add_argument("--out", default="")
    matrix.add_argument("--model", default="")
    matrix.add_argument("--temperature", type=float, default=0.2)
    matrix.add_argument("--max-tokens", type=int, default=2048)
    matrix.add_argument("--reasoning-effort", default="")
    matrix.add_argument("--chat-template-kwargs", default="")
    matrix.add_argument("--no-verify", action="store_true")
    matrix.set_defaults(handler=cmd_matrix)

    fingerprint = subparsers.add_parser("fingerprint", help="collect a host/engine/model fingerprint")
    fingerprint.add_argument("--engine", action="append", default=[], help="engine config (repeatable)")
    fingerprint.add_argument("--models", default="all")
    fingerprint.add_argument("--hash-mode", default="partial", choices=["partial", "full"])
    fingerprint.add_argument("--out", default="")
    fingerprint.set_defaults(handler=cmd_fingerprint)

    replay = subparsers.add_parser("replay", help="replay data sources")
    replay_sub = replay.add_subparsers(dest="replay_command", metavar="<source>")
    dsh = replay_sub.add_parser("dsh", help="parse a dsh session.v4.jsonl.zstd trace")
    dsh.add_argument("--path", required=True)
    dsh.add_argument("--session-dir", default="")
    dsh.add_argument("--out", default="")
    dsh.add_argument("--langfuse", action="store_true")
    dsh.set_defaults(handler=cmd_replay_dsh)
    replay.set_defaults(handler=lambda args: _print_help(replay))

    report = subparsers.add_parser("report", help="summarize a run and write markdown")
    report.add_argument("--run", required=True, help="run.json or a results directory")
    report.add_argument("--out", default="")
    report.set_defaults(handler=cmd_report)

    engine = subparsers.add_parser("engine", help="engine start/stop/status")
    engine.add_argument("action", choices=["start", "stop", "status"])
    engine.add_argument("--config", required=True)
    engine.set_defaults(handler=cmd_engine)

    export = subparsers.add_parser("export", help="export artifacts")
    export_sub = export.add_subparsers(dest="export_command", metavar="<target>")
    langfuse = export_sub.add_parser("langfuse", help="push a run's episodes to Langfuse")
    langfuse.add_argument("--run", required=True)
    langfuse.add_argument("--host", default="")
    langfuse.set_defaults(handler=cmd_export_langfuse)
    export.set_defaults(handler=lambda args: _print_help(export))

    return parser


def _print_help(parser: argparse.ArgumentParser) -> int:
    parser.print_help()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return 0
    try:
        return int(handler(args))
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except SystemExit:
        raise
    except Exception as exc:
        print(f"agx {args.command}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
