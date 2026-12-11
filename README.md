# AgenticGate-MoE

A local agent gateway and deterministic evaluation suite built on a single 16 GB consumer GPU
(RTX 3080 Laptop), with 50 deterministic multi-turn tasks and systematic measurements of concurrency,
quality, and memory/VRAM offloading for a hybrid MoE model (Qwen4-35B-A3B) and a dense 8B model (vLLM).

## Project overview

| Item | Value |
|---|---|
| Hardware | RTX 3080 Laptop (16 GB, sm_86), 8-thread CPU / 64 GB RAM (52 GB for WSL2), Windows 11 + Docker Desktop (WSL2), CUDA 13.5 |
| Inference engines | llama.cpp b12977 (1.1.1-dev, commit 1579b0254); vLLM 0.11.0 (WSL Ubuntu 22.04 venv, torch 2.8.0+cu128); Strata 0.1.73 (q4-lite 0.1.77, Control 0.1.78) |
| Evaluation models | Qwen4-35B-A3B (UD-IQ2_XXS / UD-IQ4_XS / Strata Compact); Qwen3-8B-AWQ (vLLM reference) |
| Task scale | 50 deterministic multi-turn tasks (25 data traps DT-001..025 + 25 code repairs CR-001..025), per-task graders, 3 seeds |
| VRAM constraint | At most one inference engine resident at a time on the single 16 GB card |

## Baseline load calibration

- **IQ2_XXS**: 13.5 / 16 GB VRAM, 13.0 GB private host memory, 8.7 s load, 388 ms TTFT (33-token prompt), 59.5 tok/s decode, GPU 61 °C / 1665 MHz / 146 W.
- **IQ4_XS hybrid**: 5.2 GB VRAM + 4.7 GB private host memory, 4.4 s load, 1822 ms TTFT, 17.3 tok/s decode.

## Repository structure

```text
AgenticGate-MoE/
├── gateway/            # FastAPI + OpenAI-compatible gateway (four guards, Prometheus, JSONL trace, optional Langfuse)
├── eval_harness/       # local/Docker sandbox, tool dispatch, multi-turn runner, independent graders, simulated GRPO (G=4), fingerprinting and reports
├── tasks/              # 25 data traps + 25 code repairs (fixtures, verify/ graders, gold/anti-gold, selftest 50/50)
├── deploy/             # Docker Compose (gateway/Prometheus/Grafana/Langfuse), Grafana dashboards, Helm chart (HPA + GPU limits)
└── host_exporter/      # Windows Prometheus exporter (Cached, MemAvailable, hard faults, GPU temp/power/SM clock)
```

The gateway (`gateway/`) contains four policy modules:

- **History-Loss Guard**: anchor re-injection.
- **Streaming Loop Breaker**: n-gram repetition detection + degraded retry.
- **Thinking-Aware Schema Guard**: validates only the answer segment, retries with feedback, and repairs upstream 5xx tool-JSON failures.
- **Adaptive Effort Router**: adjusts `reasoning_effort` by task or retry state.

## Getting started

Requirements: Python 3.12, a single 16 GB NVIDIA card, llama.cpp b12977, and model weights outside the
repository. No machine paths are committed.

```powershell
uv venv .venv
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
$env:AGX_MODEL_ROOT = "<path-to-models>"
$env:AGX_LLAMA_BIN  = "<path-to-llama-server>"

.venv\Scripts\python.exe -m eval_harness.cli doctor
.venv\Scripts\python.exe -m eval_harness.cli bank validate
.venv\Scripts\python.exe -m eval_harness.cli bank selftest
```

## Related work

The main public reference baselines are:

- **gshell.dev (2026-12-05)**: llama.cpp / vLLM / Strata comparison on two RTX 5060 Ti 16 GB cards, covering MTP depth, four thinking levels, and six agent tasks.
- **Strata issue #7953**: Balanced mode at ~10 tok/s on a 16 GB card vs 48–63 tok/s for llama.cpp on the same hardware.
- **Strata issue #8992**: UD-IQ4_XS vs .strata Compact on an RX 9060 XT 16 GB.
- **llm-bench.io**: public entry for `qwen4-35b-a3b-compact`.

This repository focuses on the single 16 GB card: a 50-task deterministic agent evaluation, gateway ablations, end-to-end MTP task throughput, PagedFlashKV/system page-fault linkage, and a deployable monitoring and Helm skeleton.

## Experimental results

### 1. Gateway ablation: data traps (DT, 25 tasks x 3 seeds)

| Scope | baseline | gateway |
|---|---|---|
| seed 1 | 21/25 (TSR 0.840, 104.3 passes/hour, p50 29.8 s) | 23/25 (TSR 0.920, 169.7 passes/hour, p50 19.2 s) |
| seeds 2–3 | 42/50 (TSR 0.840) | 43/50 (TSR 0.860, 144.4/hour vs 86.7/hour) |
| **3-seed total** | **63/75 (0.840)** | **66/75 (0.880)** |

The seed-1 gain comes mainly from effort routing and tool discipline (it avoided the 41k-context overflow on DT-008); the Loop Breaker and Schema Guard almost never fire on real traffic.

### 2. Thinking-off arm (25 tasks)

| Arm | Passed | TSR | p50 | TTFT | passes/hour | tool errors |
|---|---|---|---|---|---|---|
| baseline | 22/25 | 0.88 | 31.4 s | 329 ms | 93.0 | 8 |
| gateway | 19/25 | 0.76 | 24.1 s | 713 ms | 111.8 | 12 |

The gateway speeds up the flow, but tool-argument errors increase and net accuracy drops: a speed/accuracy trade-off.

### 3. Code repair (CR, 25 tasks x 3 seeds)

| Scope | baseline | gateway |
|---|---|---|
| seed 1 | 24/25 (187.0/hour) | 24/25 (234.1/hour) |
| seeds 2–3 | 47/50 (250.7/hour) | 48/50 (189.9/hour) |
| **3-seed total** | **71/75 (0.947)** | **72/75 (0.960)** |

Accuracy changes very little (+1/75), and throughput reverses on seeds 2–3 (189.9 vs 250.7). CR-008 fails because the engine returns HTTP 500 on a malformed tool call; the gateway retries once but cannot recover it.

### 4. Four thinking levels and MTP speculative decoding (25 CR tasks, IQ2_XXS)

| Arm | Passed | TSR | p50 | passes/hour | avg completion | truncated turns | tool errors |
|---|---|---|---|---|---|---|---|
| base off | 25/25 | 1.000 | 10.6 s | 324.9 | 95 | 0 | 17 |
| base low | 25/25 | 1.000 | 12.5 s | 245.9 | 155 | 0 | 13 |
| base high | 24/25 | 0.960 | 11.8 s | 232.9 | 158 | 1 | 13 |
| base xhigh | 21/25 | 0.840 | 19.8 s | 132.2 | 225 | 4 | 20 |
| MTP off | 25/25 | 1.000 | 6.9 s | 459.2 | 100 | 0 | 18 |

More thinking is not better: `off` dominates the Pareto frontier, while `xhigh` is 87% slower, loses 4 tasks, and truncates 4 turns.

MTP (`--spec-type draft-mtp --spec-draft-n-max 3`): single-request draft acceptance is 10/12 = 83.3% (81.65 tok/s decode vs 59.5 tok/s). On the 25-task agent run it keeps 25/25 accuracy, cuts p50 to 6.9 s (1.54x), and raises throughput to 459.2 passes/hour (1.41x).

### 5. Concurrency inflection and cross-architecture quality

**llama.cpp 35B hybrid MoE (G=4 groups)**

| Slots | Groups | Mean group success | Mean makespan | Straggler slowdown |
|---|---|---|---|---|
| parallel=1 | 1 | 0.25 | 201.0 s | 1.21x |
| parallel=2 | 2 | 0.50 | 292.8 s | 1.07x |
| parallel=4 | 2 | 0.25 | 304.0 s | 1.08x |

Adding concurrency slots does not reduce makespan; CPU-side expert computation is the shared bottleneck.

**vLLM 8B dense (native WSL)**

| Concurrency | TTFT | Per-stream decode | Aggregate decode | 1024-token makespan |
|---|---|---|---|---|
| cc=1 | 178 ms | 8.8 tok/s | 8.8 | 117 s |
| G=4 | 553 ms | ~8.4 | ~34 | 121.6 s |
| G=8 | 633 ms | ~8.4 | 67.2 | 123.5 s |

Continuous batching scales aggregate 8B throughput by 7.6x while per-stream latency stays flat. But in a 6-task quality probe (32K context):

- vLLM 8B-AWQ (cc=1): 1/6 (TSR 0.167, p50 62.1 s, 10.3 passes/hour). Failures are wrong numbers or a missing answer, not truncation.
- llama.cpp 35B (auto): 3/6 (TSR 0.50, p50 ~30 s, ~104 passes/hour).
- llama.cpp 35B (off): 4/6 (TSR 0.67, p50 ~31 s, ~93 passes/hour).

### 6. Long context, lazy-mode, and Strata (IQ4_XS)

| Engine / config | prompt | Cold TTFT | prefill | decode | page-fault delta |
|---|---|---|---|---|---|
| llama 16K lazy on | 14,034 | 37.5 s | 375 tok/s | 30.6 | 1,309 |
| llama 16K lazy off | 14,034 | 36.8 s | 382 | 29.0 | 68 |
| llama 32K lazy on | 29,034 | 72.1 s | 403 | 28.8 | 1,709 |
| llama 32K lazy off | 29,032 | 72.4 s | 401 | 28.6 | 119 |
| llama 64K lazy on | 58,036 | 135.8 s | 427 | 26.6 | 12,210 |
| llama 64K lazy off | 58,036 | 136.2 s | 426 | 26.1 | 5,802 |
| llama 128K lazy on | 58,037 | 137.0 s | 424 | 26.5 | 2,113 |
| Strata 16K | 13,062 | 18.8 s | 699 | 31.9 | 3,062 |
| Strata 32K | 27,018 | 18.5 s | 1,462 | 61.7 | 10 |
| Strata 64K | 54,008 | 36.6 s | 1,475 | 86.0 | 86 |

llama.cpp prefill is limited by CPU expert computation: TTFT grows linearly with prompt tokens (~400 tok/s). `--lazy-mode on` raises page faults by up to 20x but changes TTFT by less than 2%, showing that storage I/O is not on the critical path.

**PagedFlashKV linkage**: its lookahead k=0→2 cuts latency from 75.6 to 48.4 ms (1.56x) in the IO-bound small preset and from 345.5 to 287.9 ms (1.20x) in the compute-bound large preset — overlapped prefetch only pays when the storage wait is exposed.

**Strata Compact** (23.4 GB download; 8.0 GiB experts in VRAM, 2.11 GiB trunk, 20.3 GiB PLE Q8_0 locked in RAM): prefill ~1,475 tok/s and decode 86 tok/s, about 3.4x and 2.5–3x faster than llama.cpp. With MTP enabled it measured 1,434 tok/s prefill (26.8k prompt → 36.4 s) and 95.3 tok/s decode; a 2-task agent test passed 1/2 at p50 311 s, still prefill-bound by 26–35k-token prompts per turn.

128K context is usable; 256K is not feasible.

## Deployment, observability, and engineering validation

- **Langfuse v2 demo**: synthetic ingestion returns HTTP 201; a real gateway run produced 10 traces, the first being `agenticgate.chat` (2026-12-10T07:04:07Z), with redacted message digests, guard actions, and usage.
- **Prometheus**: measured `up{job="llama.cpp"}=1`, host exporter = 1, `llamacpp:tokens_predicted_total=2579`, `agx_host_mem_cached_bytes≈0.99 GB`, `MemAvailable≈38.4 GB`, `pgmajfault=19.7M`.
- **Grafana**: both dashboards and their panel definitions verified via the API.
- **Helm**: `gpu.enabled=true` renders `nvidia.com/gpu: "1"`; helm lint reports 0 failed; kubeconform reports 1 valid / 0 invalid.
- **Provenance and CI**: every run writes `fingerprint.json` (engine version/commit, model size + partial SHA-256, CLI flags, GPU samples). Full pytest, `bank validate`, and `bank selftest` (50/50) pass; CI covers pytest / bank / compose config / helm lint / kubeconform. The code is released under the MIT License.
