# Capacity per L4: verdict (2026-12-22)

One Modal L4, vLLM 0.35.0, Qwen3-4B-Instruct-2507 fp8, sharing the GPU with Whisper (memory 0.75 / 0.15).
Load from `bench/run.py` in Modal's cloud, coffee scene, **every learner with their own word list** (`--unique-words`).
Pass rule: whole line p95 ≤ 1.0 s as the learner's app waits (`client_ms`, retries included) AND ≥ 90% of lines from
the model AND 0 scope violations. Temporary test apps only (`SCENE_TEST_NAME=cap`); production untouched.

## Before / after

| | Learners per L4, non-stop | Learners per L4, real pace (one line ~every 10 s) | p95 at that load | Model lines | Scope violations |
|---|---|---|---|---|---|
| **Before** (3 attempts, 2 when busy, admission 16) | **< 16** (16: p95 1018 ms) | **96** (128: p95 1082 ms, fail) | 719 ms (96, real pace) | 98.9% | 0 |
| **After** (1 attempt + scope-constrained decoding + fp8 KV cache, admission 32) | **32** (p95 947 ms) | **192 measured** (p95 909 ms, without fp8 KV); 224 with fp8 KV misses by 65 ms (p95 1065) | 947 ms (32 non-stop) / 909 ms (192 real pace) | 96.2% / 96.9% | 0 |

- Non-stop: **2x** (16 → 32). Model lines per second at saturation: ~21 → 43.6 (`final-nonstop-32`).
- Real pace: **2x** (96 → 192). At 224 the GPU side passes with fp8 KV (server p95 641 ms, 96.3% model lines) but the
  front door's travel (p95 458 ms) pushes the learner's wait to 1065 ms. See "Next limit".
- Today's "16 non-stop at p95 830 ms" was measured with 2 shared word lists. With a word list per learner and today's
  scene the same settings measure p95 1018 ms (`base-nonstop-16`).

## Real pace: why think 9 s

Scripted spoken runs sent a new learner line every 7.8–11.6 s, median ~9.4 s (22 gaps,
`proofs/speak/fast/results-20261222-192500.json`). A script never hesitates, so a real beginner is slower. `--think 9`
pauses 4.5–13.5 s after each reply (+ ~0.5 s turn) ≈ one line every ~10 s: slightly *more* load per learner than the
recorded runs. `--stagger` spreads first lines over 0–13.5 s. Without it all learners send their first line in the
same instant, and admission answers 429 (96 learners: p95 2817 ms unstaggered vs 719 ms staggered). Files for both are
kept.

## Each lever alone (same load: 32 non-stop learners, admission and busy switch off, 60 s)

| Arm | Model lines / s | Model lines | Full replies | Client p95 | Attempts died "out of scope" |
|---|---|---|---|---|---|
| 3 attempts (today) | 13.8 | 48.3% | 5.1% | 1223 ms | 0 (all cut by the hard stop) |
| (c) 3 attempts, max_tokens 24 | 18.5 | 69.9% | 13.9% | 1358 ms | 1 |
| (b) 2 attempts | 27.2 | 94.7% | 65.9% | 1311 ms | 72 |
| (b) 1 attempt | 40.5 | 93.9% | 86.4% | 956 ms | 94 |
| **(a) 1 attempt, scope-constrained** | **41.7** | **97.1%** | **90.3%** | 962 ms | **0** |
| (a) 2 attempts, scope-constrained | 28.6 | 94.4% | 55.7% | 1191 ms | 0 |

(c) A shorter prompt was not tried: max_tokens alone was measured.

(d) vLLM settings, measured separately on the 1-attempt constrained setting:

| | Real pace 224: model lines / server p95 / prefix-cache hits / first word p95 | Non-stop 28: server p95 |
|---|---|---|
| default KV (16-bit) | 87.9% / 1001 ms / 77.7% / 602 ms | 825 ms |
| `--kv-cache-dtype fp8` | 96.0% / 792 ms / 84.4% / 358 ms (GPU landed in us-west); final us-east run 96.3% / 641 ms / 85.3% / 256 ms | 596 ms |

Why fp8 KV: with hundreds of learners, each with their own word list and ~10 s between turns, their cached prompts no
longer fit in KV memory. Prefix-cache hits fall 93% → 86% → 75% at 32 → 192 → 256 learners, and the misses become
prefill (`con1-pace-256`: 55% model lines). fp8 halves the bytes per cached token (vLLM 0.35.0
`docs/features/quantization/quantized_kvcache.md`; scales uncalibrated = 1.0).
Not changed: `max_num_seqs` (0.35.0 default 256 on a 24 GB GPU, `vllm/engine/arg_utils.py` `get_batch_defaults`; we
peak at 96 running) and chunked prefill (on by default for Qwen3). `--max-num-batched-tokens` (default 2048) was **not
measured**. The engine log showed "Waiting: 0 reqs" when sampled.

## How the constraint works

`scene_practice/scope_grammar.py` turns the turn's scope (the learner's entries, whole phrases kept whole, + scene
words + what the learner just said + their lesson words, not after goodbye) into a regex. A line is 1–2 sentences of
allowed entries, separated by " " or ", ", ending in . ! or ?. `race.py` sends it as
`{"structured_outputs": {"regex": ...}}` (vLLM 0.35.0 `docs/features/structured_outputs.md`; backend auto, xgrammar
0.2.9 pinned). The word-by-word check still judges every line. Locally (Mac CPU) one learner's regex compiles in
12–13 ms and costs 0.11 ms per token. English scenes only (Chinese: no regex, unconstrained as before).

## Quality guard

- Scope, under **today's** scene settings (up to 3 new words and 25% of a line, 0 after goodbye), each line checked
  against that learner's exact list (`bench/audit_scope.py --glob 'capacity/*.jsonl' --new-scene-words-from 0`,
  2026-12-22). **Lines checked: 54,183 across 25 runs. Violations: 0.** Baseline non-stop run: 1,312 lines, 0. All
  baseline runs: 9,375 lines, 0. Final runs: 8,004 lines, 0. Report: `scope-audit.json`.
- Model lines ≥ 90% in every passing "after" run (96.2–97.1%).
- Naturalness, read by hand, 20 lines each (`naturalness-sample.md`): baseline 18–19 of 20 natural; constrained 17 of
  20; final (fp8 KV) 17 of 20. Weak ones: answers that dodge ("Good coffee." → "I'm so sorry, I don't know."), or echo
  the question back. One reader, n = 20: a reading, not a measurement.
- **Trade-off for you to decide:** constrained lines almost never carry an incidental new word. 4 of 2,672 lines did,
  against 185 of 2,676 unconstrained (6.9%) and 73 of 1,312 at baseline (5.6%). Lesson words (targets) are still allowed
  by the grammar.
- **Not measured:** learners WITH lesson words. With 1 attempt, `jobs_for` keeps attempt 0 for answering, so no
  attempt gets the teaching job: lessons rely on the prompt rule alone. Earlier measurement (race.py comment,
  2026-12-22): the rule alone gave 0 lesson-word lines out of 68.

## Recommended settings (deploy/modal_vllm.py environment)

```
SCENE_ATTEMPTS=1  SCENE_CONSTRAIN=1  SCENE_BUSY_RUNNING=0  SCENE_MAX_TURNS=32  SCENE_VLLM_ARGS="--kv-cache-dtype fp8"
```

- `SCENE_BUSY_RUNNING=0` is required: the busy switch otherwise *raises* attempts to 2 under load.
- Admission 32: at 32 non-stop it never refused (p95 947 ms). At 40 non-stop it refused 376 turns and held served
  lines at 96.5%.
- Per L4: **32 non-stop, 192 at real pace** (both measured). 224 at real pace is GPU-ready but front-door-limited.

## Next limit: the front door, and where the GPU lands

`client_ms − api_ms` ("travel": Modal's web proxy + network) grows with connected learners: p50 43 ms (96 learners,
baseline) → 180–237 ms (192–224) → p95 458–601 ms (224–256). The API's own work stays at 26–48 ms. `SCENE_REGION=us`
let one test container land in **us-west** while the web endpoint's ingress is `*.us-east.modal.run`, which added ~300 ms
to every turn (`kvfp8-*`, `west-*` vs `final-*`). Pinning `us-east` (now accepted by `SCENE_REGION`) fixes that but
bills 1.75x instead of 1.15x (modal.com/docs/guide/region-selection). Your call. Not measured: `SCENE_ENTRY=server`
(Modal Servers skip the web endpoint's queueing layer), the likely next lever.

## Cost

Price used: L4 $0.000206/s base = **$0.74/h**. Broad region pin ("us") ×1.15 = $0.000237/s ≈ **$0.85/h**. Narrow
("us-east") ×1.75 = $0.000361/s ≈ $1.30/h. (README says $0.74, RESULTS.md says ~$0.80: the first is the base rate, the
second the old price-page reading. This study used the numbers above.)
GPU: "us" test app ~15:52–16:54 ≈ 3,730 s ≈ $0.88. "us-east" app 16:54:25–17:06:13 = 708 s ≈ $0.26. **Total ≈ $1.14**
(budget $1.50). Bench CPU containers are not included. Both apps stopped, 0 tasks (17:06).

At the new numbers: 192 real-pace learners on one $0.85/h L4 ≈ $0.0044 per learner-hour (before: 96 ≈ $0.0089).

## Files

`results/*.jsonl` (in the repo: `bench/results/capacity/`): every run, first line = summary (`applied_settings` =
what /test-settings set). `all-runs-table.txt`: one row per run. `scope-audit.json`. `naturalness-sample.md`.

---
Raw files in this folder are gzip-compressed (`*.json.gz`, `*.jsonl.gz`; 37 MB -> 2.3 MB). Read one with `gzip -dc <file>.gz`.
