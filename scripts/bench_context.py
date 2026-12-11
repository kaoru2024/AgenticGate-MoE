"""Context-scaling TTFT/decode bench for OpenAI-compatible local engines."""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import time
import uuid
from pathlib import Path

import httpx

SEED = (
    "The paged recovery engine keeps every cache block immutable, checksums each page on restore, "
    "and overlaps NVMe reads with the compute stream through a bounded lookahead window. A cold "
    "prefix is prefetched while the previous attention block runs, so the storage pipeline never "
    "sits on the token path. Tail latency is dominated by page-fault behaviour, not by raw "
    "bandwidth, which is why a fixed 4096-byte alignment and an asynchronous read pool matter more "
    "than the drive's peak throughput. "
)


def _words_text(words: int) -> str:
    base = SEED.split()
    reps = words // len(base) + 1
    return " ".join((base * reps)[:words])


def build_prompt(target_tokens: int) -> str:
    return _words_text(max(64, int(target_tokens / 1.35)))


async def count_tokens(client: httpx.AsyncClient, base: str, text: str) -> int | None:
    try:
        r = await client.post(base + "/tokenize", json={"content": text})
        if r.status_code == 200:
            tokens = r.json().get("tokens")
            if isinstance(tokens, list):
                return len(tokens)
    except Exception:
        pass
    return None


async def calibrate(client: httpx.AsyncClient, base: str, target: int) -> tuple[str, int | None]:
    words = max(64, int(target / 1.35))
    text = _words_text(words)
    n = await count_tokens(client, base, text)
    for _ in range(3):
        if not n or abs(n - target) / max(target, 1) < 0.03:
            break
        words = max(64, int(words * target / n))
        text = _words_text(words)
        n = await count_tokens(client, base, text)
    return text, n


async def host_metric(client: httpx.AsyncClient, url: str, name: str) -> float | None:
    try:
        r = await client.get(url + "/metrics")
        for line in r.text.splitlines():
            if line.startswith(name + " "):
                return float(line.split()[1])
    except Exception:
        return None
    return None


async def one(client: httpx.AsyncClient, base: str, model: str, text: str) -> dict:
    body = {
        "model": model,
        "messages": [{"role": "user", "content": text}],
        "max_tokens": 32,
        "temperature": 0.0,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    started = time.time()
    first = None
    content = []
    usage = {}
    async with client.stream("POST", base + "/v1/chat/completions", json=body) as resp:
        if resp.status_code >= 400:
            return {"error": (await resp.aread()).decode("utf-8", "replace")[:300]}
        async for line in resp.aiter_lines():
            if not line or not line.startswith("data:"):
                continue
            raw = line[5:].strip()
            if raw == "[DONE]":
                break
            try:
                chunk = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if chunk.get("usage"):
                usage = chunk["usage"]
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                if delta.get("content") or delta.get("reasoning_content"):
                    if first is None:
                        first = time.time()
                    content.append(delta.get("content") or "")
    total = time.time() - started
    ttft = (first - started) if first else None
    completion = int(usage.get("completion_tokens") or len(content) or 0)
    return {
        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
        "completion_tokens": completion,
        "ttft_ms": round(ttft * 1000, 1) if ttft else None,
        "total_s": round(total, 2),
        "decode_tps": round(completion / max(total - (ttft or 0), 0.001), 2) if completion else None,
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--engine", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--targets", default="16384,32768,65536")
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--out", required=True)
    ap.add_argument("--host-metrics", default="http://127.0.0.1:9105")
    args = ap.parse_args()
    base = args.base_url.rstrip("/")
    targets = [int(x) for x in args.targets.split(",") if x.strip()]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    new = not out.exists()
    async with httpx.AsyncClient(timeout=600.0) as client:
        with out.open("a", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(
                fh,
                fieldnames=[
                    "engine", "label", "target_tokens", "rep", "prompt_tokens", "completion_tokens",
                    "ttft_ms", "total_s", "decode_tps", "pgmajfault_delta", "error",
                ],
            )
            if new:
                writer.writeheader()
            warm = await one(client, base, args.model, "Reply with OK.")
            print("warmup", warm.get("ttft_ms"), flush=True)
            for target in targets:
                text, approx = await calibrate(client, base, target)
                print(f"target={target} approx_tokens={approx}", flush=True)
                for rep in range(args.reps):
                    before = await host_metric(client, args.host_metrics, "agx_host_pgmajfault_total")
                    nonce_text = "[run " + uuid.uuid4().hex[:8] + "] " + text
                    result = await one(client, base, args.model, nonce_text)
                    after = await host_metric(client, args.host_metrics, "agx_host_pgmajfault_total")
                    delta = (after - before) if (before is not None and after is not None) else None
                    row = {
                        "engine": args.engine,
                        "label": args.label,
                        "target_tokens": target,
                        "rep": rep,
                        "pgmajfault_delta": delta,
                        **result,
                    }
                    writer.writerow(row)
                    fh.flush()
                    print(json.dumps(row, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
