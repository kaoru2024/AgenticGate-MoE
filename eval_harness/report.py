"""Run reporting: aggregates, comparisons and deterministic artifacts.

Everything in this module is derived exclusively from the recorded 'RunRecord' (episodes, turns,
verify results and engine/model metadata) - there is deliberately no synthetic or imputed number.
'write_markdown' and 'gantt_svg' are deterministic: the same run artifact always produces the same
bytes (no wall-clock timestamps, no set iteration order).
"""

from __future__ import annotations

import csv
import hashlib
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from eval_harness.models import EpisodeRecord, GroupRecord, RunRecord

# --------------------------------------------------------------------------- helpers


def _percentile(values: list[float], pct: float) -> float:
    """Linear-interpolated percentile (numpy default method); 0.0 for empty input."""
    if not values:
        return 0.0
    ordered = sorted(float(value) for value in values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    position = (len(ordered) - 1) * (pct / 100.0)
    low = int(math.floor(position))
    high = int(math.ceil(position))
    if low == high:
        return round(ordered[low], 3)
    fraction = position - low
    return round(ordered[low] + (ordered[high] - ordered[low]) * fraction, 3)


def _ratio(numerator: float, denominator: float) -> float:
    return round(numerator / denominator, 4) if denominator else 0.0


def _parse_iso(value: str | None) -> float | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _wall_seconds(run: RunRecord) -> float:
    """Run wall time from ISO run bounds, falling back to the episode span."""
    start = _parse_iso(run.started_at)
    finish = _parse_iso(run.finished_at)
    if start is not None and finish is not None and finish > start:
        return round(finish - start, 3)
    episodes = run.episodes
    if episodes:
        first = min(episode.started_at for episode in episodes)
        last = max(episode.finished_at for episode in episodes)
        if last > first:
            return round(last - first, 3)
    return 0.0


def _episode_seconds(episodes: list[EpisodeRecord]) -> list[float]:
    return [episode.duration_s for episode in episodes]


def _ttft_ms(episodes: list[EpisodeRecord]) -> list[float]:
    return [value for episode in episodes for value in episode.ttfts_ms]


def _tool_results(episodes: list[EpisodeRecord]) -> int:
    return sum(len(turn.tool_results) for episode in episodes for turn in episode.turns)


def _tool_errors(episodes: list[EpisodeRecord]) -> int:
    return sum(episode.tool_errors for episode in episodes)


def _trips(episodes: list[EpisodeRecord]) -> int:
    return sum(len(episode.trips) for episode in episodes)


def _completion_tokens(episodes: list[EpisodeRecord]) -> int:
    return sum(
        turn.completion_tokens or 0 for episode in episodes for turn in episode.turns
    )


def _prompt_tokens(episodes: list[EpisodeRecord]) -> int:
    return sum(turn.prompt_tokens or 0 for episode in episodes for turn in episode.turns)


def _generation_seconds(episodes: list[EpisodeRecord]) -> float:
    total_ms = sum(turn.total_ms for episode in episodes for turn in episode.turns)
    return round(total_ms / 1000.0, 3)


def _summary_block(episodes: list[EpisodeRecord]) -> dict:
    total = len(episodes)
    passed = sum(1 for episode in episodes if episode.verify.passed)
    results = _tool_results(episodes)
    errors = _tool_errors(episodes)
    trips = _trips(episodes)
    completion = _completion_tokens(episodes)
    generation_s = _generation_seconds(episodes)
    return {
        "episodes": total,
        "passed": passed,
        "tsr": _ratio(passed, total),
        "tool_calls": sum(episode.tool_calls for episode in episodes),
        "tool_results": results,
        "tool_errors": errors,
        "tool_error_rate": _ratio(errors, results),
        "trips": trips,
        "trips_per_episode": _ratio(trips, total),
        "p50_episode_s": _percentile(_episode_seconds(episodes), 50),
        "p95_episode_s": _percentile(_episode_seconds(episodes), 95),
        "p50_ttft_ms": _percentile(_ttft_ms(episodes), 50),
        "p95_ttft_ms": _percentile(_ttft_ms(episodes), 95),
        "prompt_tokens": _prompt_tokens(episodes),
        "completion_tokens": completion,
        "generation_s": generation_s,
        "tokens_per_second": round(completion / generation_s, 3) if generation_s > 0 else 0.0,
        "avg_turns": round(
            sum(len(episode.turns) for episode in episodes) / total, 3
        ) if total else 0.0,
        "error_episodes": sum(1 for episode in episodes if episode.error),
    }


# --------------------------------------------------------------------------- aggregates


def summarize_run(run: RunRecord) -> dict:
    """Aggregate a run into report-ready metrics (all values derived from the artifact)."""
    episodes = list(run.episodes)
    total = len(episodes)
    passed = sum(1 for episode in episodes if episode.verify.passed)
    wall_s = _wall_seconds(run)
    base = _summary_block(episodes)

    by_suite: dict[str, dict] = {}
    grouped_suites: dict[str, list[EpisodeRecord]] = {}
    for episode in episodes:
        grouped_suites.setdefault(str(episode.suite), []).append(episode)
    for suite in sorted(grouped_suites):
        by_suite[suite] = _summary_block(grouped_suites[suite])
        by_suite[suite]["suite"] = suite

    by_task: dict[str, dict] = {}
    grouped_tasks: dict[str, list[EpisodeRecord]] = {}
    for episode in episodes:
        grouped_tasks.setdefault(str(episode.task_id), []).append(episode)
    for task_id in sorted(grouped_tasks):
        group = grouped_tasks[task_id]
        block = _summary_block(group)
        block["task_id"] = task_id
        block["suite"] = str(group[0].suite)
        by_task[task_id] = block

    return {
        "run_id": run.run_id,
        "experiment": run.experiment,
        "arm": run.arm,
        "engine": run.engine,
        "model": run.model,
        "episodes": total,
        "passed": passed,
        "failed": total - passed,
        "tsr": _ratio(passed, total),
        "wall_s": wall_s,
        "wall_hours": round(wall_s / 3600.0, 6),
        "verified_passes_per_hour": (
            round(passed / (wall_s / 3600.0), 3) if wall_s > 0 else 0.0
        ),
        "tool_calls": base["tool_calls"],
        "tool_results": base["tool_results"],
        "tool_errors": base["tool_errors"],
        "tool_error_rate": base["tool_error_rate"],
        "trips": base["trips"],
        "trips_per_episode": base["trips_per_episode"],
        "p50_episode_s": base["p50_episode_s"],
        "p95_episode_s": base["p95_episode_s"],
        "p50_ttft_ms": base["p50_ttft_ms"],
        "p95_ttft_ms": base["p95_ttft_ms"],
        "prompt_tokens": base["prompt_tokens"],
        "completion_tokens": base["completion_tokens"],
        "generation_s": base["generation_s"],
        "tokens_per_second": base["tokens_per_second"],
        "avg_turns": base["avg_turns"],
        "error_episodes": base["error_episodes"],
        "by_suite": by_suite,
        "by_task": by_task,
    }


COMPARE_COLUMNS = (
    "run_id",
    "experiment",
    "arm",
    "engine",
    "model",
    "episodes",
    "tsr",
    "verified_passes_per_hour",
    "tool_error_rate",
    "trips_per_episode",
    "p50_episode_s",
    "p95_episode_s",
    "p50_ttft_ms",
    "p95_ttft_ms",
    "tokens_per_second",
)


def compare_runs(runs: list[RunRecord]) -> list[dict]:
    """Markdown-ready comparison rows, one per run, in input order."""
    rows: list[dict] = []
    for run in runs:
        summary = summarize_run(run)
        rows.append({column: summary[column] for column in COMPARE_COLUMNS})
    return rows


# --------------------------------------------------------------------------- markdown


def _md(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _fingerprint_digest(fingerprint_path: str) -> str:
    if not fingerprint_path:
        return ""
    try:
        payload = Path(fingerprint_path).read_bytes()
    except OSError:
        return ""
    return hashlib.sha256(payload).hexdigest()


def _fmt(value: float, digits: int = 2) -> str:
    return f"{float(value):.{digits}f}"


def _fmt_ratio(value: float) -> str:
    return _fmt(value, 4)


def write_markdown(run: RunRecord, path: Path) -> Path:
    """Write the run report with header, aggregates, per-task table and provenance footer."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    summary = summarize_run(run)
    digest = _fingerprint_digest(run.fingerprint_path)
    lines: list[str] = []

    lines.append("# Run report: " + _md(run.run_id or "<unnamed>"))
    lines.append("")
    lines.append("| field | value |")
    lines.append("|---|---|")
    header_rows = [
        ("experiment", run.experiment or "-"),
        ("arm", run.arm or "-"),
        ("engine", run.engine or "-"),
        ("model", run.model or "-"),
        (
            "fingerprint",
            ("sha256:" + digest[:16]) if digest else "n/a",
        ),
        ("fingerprint_path", run.fingerprint_path or "-"),
        ("started_at", run.started_at or "-"),
        ("finished_at", run.finished_at or "-"),
        ("episodes", summary["episodes"]),
    ]
    for label, value in header_rows:
        lines.append(f"| {label} | {_md(value)} |")
    lines.append("")

    lines.append("## Aggregates")
    lines.append("")
    lines.append("| metric | value |")
    lines.append("|---|---|")
    aggregate_rows = [
        ("tsr", f"{summary['tsr'] * 100.0:.1f}%"),
        ("verified passes / hour", _fmt(summary["verified_passes_per_hour"], 3)),
        ("wall time (s)", _fmt(summary["wall_s"], 1)),
        ("tool error rate", _fmt_ratio(summary["tool_error_rate"])),
        ("tool calls / results", f"{summary['tool_calls']} / {summary['tool_results']}"),
        ("trips / episode", _fmt_ratio(summary["trips_per_episode"])),
        ("p50 episode (s)", _fmt(summary["p50_episode_s"], 3)),
        ("p95 episode (s)", _fmt(summary["p95_episode_s"], 3)),
        ("p50 ttft (ms)", _fmt(summary["p50_ttft_ms"], 1)),
        ("p95 ttft (ms)", _fmt(summary["p95_ttft_ms"], 1)),
        ("tokens / second (est.)", _fmt(summary["tokens_per_second"], 2)),
        (
            "prompt / completion tokens",
            f"{summary['prompt_tokens']} / {summary['completion_tokens']}",
        ),
        ("episodes with error", summary["error_episodes"]),
    ]
    for label, value in aggregate_rows:
        lines.append(f"| {label} | {_md(value)} |")
    lines.append("")

    lines.append("## Per task")
    lines.append("")
    lines.append("| task | suite | result | passes | turns | tool errors | trips | p50 s | p95 s |")
    lines.append("|---|---|---|---|---|---|---|---|---|")
    for task_id in sorted(summary["by_task"]):
        row = summary["by_task"][task_id]
        result = "\u2713" if row["passed"] == row["episodes"] and row["episodes"] else "\u2717"
        lines.append(
            f"| {_md(task_id)} | {_md(row['suite'])} | {result} | "
            f"{row['passed']}/{row['episodes']} | {_fmt(row['avg_turns'], 2)} | "
            f"{row['tool_errors']} | {row['trips']} | "
            f"{_fmt(row['p50_episode_s'], 3)} | {_fmt(row['p95_episode_s'], 3)} |"
        )
    lines.append("")

    lines.append("## Data provenance")
    lines.append("")
    fingerprint_label = "sha256:" + digest if digest else "not recorded"
    lines.append(
        f"- Source artifact: run {_md(run.run_id or '<unnamed>')} "
        f"({summary['episodes']} episodes, {summary['passed']} verified passes) "
        "as recorded by the harness."
    )
    lines.append(
        f"- Engine / model: {_md(run.engine or '-')} / {_md(run.model or '-')}; "
        f"fingerprint artifact: {fingerprint_label}."
    )
    lines.append(
        "- Every number above is derived from recorded episode turns and verifier results; "
        "no value is simulated, imputed or estimated for an arm that was not executed on this host."
    )
    lines.append(
        "- A value of 0.0 means no recorded sample for that field (for example no TTFT or token "
        "usage was reported by the engine), not a measured zero."
    )
    if run.notes:
        lines.append("- Run notes: " + _md(run.notes))
    lines.append("- Generated deterministically by eval_harness.report.write_markdown.")
    lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8")
    return path


# --------------------------------------------------------------------------- csv


CSV_COLUMNS = (
    "task_id",
    "suite",
    "episodes",
    "passed",
    "tsr",
    "avg_turns",
    "tool_calls",
    "tool_errors",
    "trips",
    "p50_episode_s",
    "p95_episode_s",
    "p50_ttft_ms",
    "p95_ttft_ms",
    "completion_tokens",
    "tokens_per_second",
)


def write_csv(run: RunRecord, path: Path) -> Path:
    """Write one per-task aggregate row per task (sorted, UTF-8, deterministic)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    summary = summarize_run(run)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(CSV_COLUMNS))
        writer.writeheader()
        for task_id in sorted(summary["by_task"]):
            row = dict(summary["by_task"][task_id])
            row["task_id"] = task_id
            writer.writerow({column: row.get(column, "") for column in CSV_COLUMNS})
    return path


# --------------------------------------------------------------------------- gantt svg


CHANNEL_COLORS = {
    "think": "#7c6cf0",
    "answer": "#2f9e6e",
    "tool": "#d08a2e",
    "other": "#6b7280",
}


def _xml(value: Any) -> str:
    text = str(value)
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )


def _fmt_coord(value: float) -> str:
    return f"{value:.2f}"


def _turn_key(value: Any) -> tuple[int, float]:
    number = _as_float(value)
    return (1, 0.0) if number is None else (0, number)


def _timeline_rows(groups: list[GroupRecord]) -> list[dict]:
    rows: list[dict] = []
    for group in groups:
        episode_fallback = group.episode_ids[0] if group.episode_ids else ""
        for raw in group.turn_timeline or []:
            if not isinstance(raw, dict):
                continue
            start = _as_float(raw.get("start"))
            end = _as_float(raw.get("end"))
            if start is None or end is None:
                continue
            episode_id = raw.get("episode_id")
            rows.append(
                {
                    "group_id": str(group.group_id),
                    "episode_id": str(episode_id if episode_id is not None else episode_fallback),
                    "turn": raw.get("turn"),
                    "channel": str(raw.get("channel") or "other"),
                    "start": start,
                    "end": max(end, start),
                    "ttft_ms": _as_float(raw.get("ttft_ms")),
                }
            )
    rows.sort(
        key=lambda row: (
            row["group_id"],
            row["episode_id"],
            _turn_key(row["turn"]),
            row["channel"],
            row["start"],
        )
    )
    return rows


def gantt_svg(groups: list[GroupRecord], path: Path) -> Path:
    """Render a self-contained SVG Gantt chart of group turn timelines (no matplotlib)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = _timeline_rows(groups)

    width = 960
    label_width = 250
    chart_x = label_width + 20
    chart_width = width - chart_x - 20
    header_height = 48
    group_header_height = 20
    row_height = 18
    bar_height = 12
    group_gap = 14
    legend_height = 30

    lines: list[str] = []
    title = "AgenticGate-MoE GRPO group timelines"
    if not rows:
        height = 120
        lines.append(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" font-family="Segoe UI, Arial, sans-serif">'
        )
        lines.append(f"<title>{_xml(title)}</title>")
        lines.append(
            f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>'
        )
        lines.append(
            '<text x="16" y="28" font-size="14" font-weight="600">'
            f"{_xml(title)}</text>"
        )
        lines.append(
            '<text x="16" y="60" font-size="12" fill="#6b7280">no timeline data</text>'
        )
        lines.append("</svg>")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    group_rows: dict[str, list[dict]] = {}
    for row in rows:
        group_rows.setdefault(row["group_id"], []).append(row)
    group_ids = sorted(group_rows)
    height = header_height
    for group_id in group_ids:
        height += group_header_height + len(group_rows[group_id]) * row_height + group_gap
    height += legend_height

    t0 = min(row["start"] for row in rows)
    t1 = max(row["end"] for row in rows)
    span = max(t1 - t0, 1.0)

    def x_of(timestamp: float) -> float:
        return chart_x + (timestamp - t0) / span * chart_width

    lines.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" font-family="Segoe UI, Arial, sans-serif">'
    )
    lines.append(f"<title>{_xml(title)}</title>")
    lines.append(f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>')
    lines.append(
        f'<text x="16" y="28" font-size="14" font-weight="600">{_xml(title)}</text>'
    )

    # axis
    for tick in range(5):
        fraction = tick / 4.0
        x = chart_x + fraction * chart_width
        lines.append(
            f'<line x1="{_fmt_coord(x)}" y1="{header_height - 8}" '
            f'x2="{_fmt_coord(x)}" y2="{height - legend_height + 4}" '
            'stroke="#e5e7eb" stroke-width="1"/>'
        )
        label = f"{fraction * span:.1f}s"
        lines.append(
            f'<text x="{_fmt_coord(x)}" y="{header_height - 14}" font-size="10" '
            f'fill="#6b7280" text-anchor="middle">{_xml(label)}</text>'
        )

    y = header_height
    for group_id in group_ids:
        group = group_rows[group_id]
        lines.append(
            f'<text x="16" y="{y + 13}" font-size="11" font-weight="600" '
            f'fill="#111827">{_xml("group " + group_id)}</text>'
        )
        y += group_header_height
        for position, row in enumerate(group):
            x0 = x_of(row["start"])
            x1 = x_of(row["end"])
            bar_width = max(x1 - x0, 1.0)
            color = CHANNEL_COLORS.get(row["channel"], CHANNEL_COLORS["other"])
            label = f"{row['episode_id']}  t{row['turn']}  {row['channel']}"
            if len(label) > 42:
                label = label[:41] + "\u2026"
            tooltip = (
                f"{row['episode_id']} | turn {row['turn']} | {row['channel']} | "
                f"{row['end'] - row['start']:.2f}s"
            )
            lines.append(
                f'<text x="24" y="{y + position * row_height + 12}" font-size="10" '
                f'fill="#374151">{_xml(label)}</text>'
            )
            lines.append(
                f'<rect x="{_fmt_coord(x0)}" y="{y + position * row_height + 2}" '
                f'width="{_fmt_coord(bar_width)}" height="{bar_height}" rx="2" '
                f'fill="{color}"><title>{_xml(tooltip)}</title></rect>'
            )
        y += len(group) * row_height + group_gap

    # legend
    legend_y = height - 14
    legend_x = 16
    for channel in ("think", "answer", "tool", "other"):
        lines.append(
            f'<rect x="{legend_x}" y="{legend_y - 9}" width="10" height="10" rx="2" '
            f'fill="{CHANNEL_COLORS[channel]}"/>'
        )
        lines.append(
            f'<text x="{legend_x + 14}" y="{legend_y}" font-size="10" '
            f'fill="#374151">{_xml(channel)}</text>'
        )
        legend_x += 90
    lines.append(
        f'<text x="{width - 16}" y="{legend_y}" font-size="10" fill="#6b7280" '
        'text-anchor="end">bars are relative to the first turn start</text>'
    )
    lines.append("</svg>")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
