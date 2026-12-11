"""Summarize the 'missing experiments' batch runs into results/missing/SUMMARY.md."""

from __future__ import annotations

import json
import pathlib
import statistics as st


def summarize(path: pathlib.Path) -> dict:
    run = json.loads(path.read_text(encoding="utf-8"))
    episodes = run.get("episodes", [])
    durations = [e["finished_at"] - e["started_at"] for e in episodes]
    ttfts = [
        t["first_token_at"] - t["request_started_at"]
        for e in episodes
        for t in e.get("turns", [])
        if t.get("first_token_at")
    ]
    agg = run.get("aggregates", {})
    failed = [e["task_id"] for e in episodes if not e["verify"]["passed"]]
    return {
        "run": run.get("run_id", path.parent.name),
        "arm": run.get("arm", "?"),
        "experiment": run.get("experiment", "?"),
        "n": len(episodes),
        "passed": sum(1 for e in episodes if e["verify"]["passed"]),
        "tsr": round(agg.get("tsr", 0.0), 3),
        "p50_s": round(st.median(durations), 1) if durations else 0.0,
        "p95_s": round(sorted(durations)[max(0, int(len(durations) * 0.95) - 1)], 1) if durations else 0.0,
        "p50_ttft_ms": round(st.median(ttfts) * 1000, 0) if ttfts else 0,
        "vph": round(agg.get("verified_passes_per_hour", 0.0), 1),
        "tool_errors": agg.get("tool_errors", 0),
        "trips": agg.get("trips", 0),
        "failed": failed,
    }


def main() -> int:
    root = pathlib.Path(__file__).resolve().parents[1] / "results" / "missing"
    root.mkdir(parents=True, exist_ok=True)
    rows = [summarize(p) for p in sorted(root.glob("**/run.json"))]
    lines = ["# Missing-experiments batch summary", ""]
    if not rows:
        lines.append("No runs found yet.")
    else:
        lines += [
            "| block | arm | n | passed | TSR | p50 s | p95 s | TTFT ms | passes/hour | tool errors | trips |",
            "|---|---|---|---|---|---|---|---|---|---|---|",
        ]
        for row in rows:
            block = row["experiment"]
            lines.append(
                "| {block} | {arm} | {n} | {passed} | {tsr} | {p50_s} | {p95_s} | {p50_ttft_ms} | {vph} | {te} | {trips} |".format(
                    block=block,
                    arm=row["arm"],
                    n=row["n"],
                    passed=row["passed"],
                    tsr=row["tsr"],
                    p50_s=row["p50_s"],
                    p95_s=row["p95_s"],
                    p50_ttft_ms=row["p50_ttft_ms"],
                    vph=row["vph"],
                    te=row["tool_errors"],
                    trips=row["trips"],
                )
            )
        lines += ["", "## Failures", ""]
        for row in rows:
            lines.append("- {block}/{arm}: {failed}".format(block=row["experiment"], arm=row["arm"], failed=", ".join(row["failed"]) or "none"))
    text = "\n".join(lines) + "\n"
    out = root / "SUMMARY.md"
    out.write_text(text, encoding="utf-8")
    print(text)
    print("written:", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
