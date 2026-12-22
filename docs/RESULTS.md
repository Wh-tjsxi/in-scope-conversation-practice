# Results

> **About this document:** what was measured, how, and what it shows, including what failed. Every number comes from a
> file in `bench/results/` (the first line of each is its summary) or from a log quoted below. Measured 2026-12-21 on one
> Modal L4 GPU, vLLM 0.35.0, Qwen3-4B-Instruct-2507 with 8-bit weights.

## Headline

Measured from a machine in Modal's cloud (`deploy/modal_bench.py`), through the public URL, one HTTP request per turn:
what a learner's app near the server waits. Learners talk **non-stop** (the next line is sent as soon as the partner
answers), so this is a worst case for load.

| Learners at once | Turns | Wait for the whole line p50 / p95 | First word p50 | Lines from the model | Model lines / s | Words outside the learner's dictionary | Errors |
|---|---|---|---|---|---|---|---|
| 1 (the 96-turn test) | 96 | **381 / 431 ms** | **65 ms** | 91 (95%) | 2.6 | **0** | 0 |
| 8 | 996 | **490 / 582 ms** | 103 ms | 941 (94%) | 15.3 | **0** | 0 |
| 16 | 1440 | **686 / 830 ms** | 162 ms | 1359 (94%) | 21.9 | **0** | 0 |
| 32 | 1908 | 1050 / 1223 ms | 357 ms | 1388 (72%) | 22.0 | **0** | 0 |
| 64 | 3332 | 1154 / 1281 ms | 741 ms | 361 (10%) | 5.8 | **0** | 0 |

Files: `bench/results/cloud-replay-1-*.jsonl`, `cloud-load-{8,16,32,64}-*.jsonl`.

**Reading it:**
- **Latency:** one learner waits 0.3–0.5 s for the partner's whole line; the first word is ready in 65 ms. The same
  96 turns on a hosted model (Claude Haiku, earlier lab test) took 810 / 942 ms.
- **Capacity:** one L4 keeps 16 non-stop learners under 0.85 s at p95 with 94% of lines from the model. From 32 on,
  the GPU is full (about 22 model lines a second): the 1.0 s hard stop holds, but more lines are cut short ("clean
  start") or replaced by the backup line. At 64 it is overloaded.
- **Scope:** across all 7,772 turns, not one line used a word outside the learner's dictionary (the coffee scene
  allowed 0 new words in these runs; it now allows up to 3 and 25% of a line, not yet measured on the GPU).
- **Cost:** an L4 is about $0.80 an hour on Modal (price page, read 2026-12-18): about **$0.05 per learner-hour** at
  16 non-stop learners. Asleep it costs nothing.
- **Prefix cache:** 96.7–97.1% of prompt tokens were already computed (vLLM's own counters): the 3 attempts of a turn
  share all but their last line.

## How it got there

| Step | What changed | Result | Evidence |
|---|---|---|---|
| 1 | 16-bit weights, attempts sent from a laptop | p95 1004 ms, 25 tokens/s per stream | earlier trial |
| 2 | 8-bit weights (fp8) | p95 780 ms, 43 tokens/s per stream | earlier trial |
| 3 | this repo: strict scope, new prompt; laptop → vLLM | 96 turns p50 / p95 517 / 588 ms | `before-colocation/replay-1-*` |
| 4 | load from the laptop, 3 attempts per turn through Modal's proxy | 8 learners fine; **32: 1903 of 1920 lines were backups** | `before-colocation/load-*` |
| 5 | diagnosis | vLLM was **idle** under that load (0 requests running, sampled each second for 15 s); a raw probe showed the trip to Modal took 232 ms (1 request) to 1010 ms (96 at once) while vLLM answered in 20–70 ms | below |
| 6 | load run from Modal's cloud instead | 1 learner p50 381 ms; 8 learners p95 695 ms; still collapsed at 32 (11 of 1920 lines from the model) → the proxy, not home internet alone | summaries only: the files stayed in the cloud container (since fixed: `modal_bench.py` now brings them back) |
| 7 | **API and vLLM in one container**: 1 request per turn crosses the proxy, attempts go over localhost | the headline table | `cloud-*` |

Probe (step 5): C raw streams at once, from the laptop.

| C | until response headers, p50 | until first token, p50 |
|---|---|---|
| 1 | 232 ms | 253 ms |
| 8 | 290 ms | 339 ms |
| 32 | 412 ms | 485 ms |
| 96 | 1010 ms | 1081 ms |

## Where the limit is at 32 learners: the GPU, not the API's Python

`deploy/load_sampler.py` (on with `SCENE_SAMPLE_LOAD=1` at deploy time) logged, once a second, each process group's CPU
use (100% = one core) and `nvidia-smi`'s GPU utilization. One 32-learner run from Modal's cloud, 2026-12-22: 19.2 model
lines/s, 451 generated tokens/s, 0 lines with words outside the dictionary (`cloud-load-32-1797900109.jsonl`; the 79
samples in `cloud-load-32-1797900109-samples.txt`).

| Part | CPU, median (max) |
|---|---|
| scene API (uvicorn, Python) | 36% (54%) of one core |
| vLLM's HTTP front end | 56% (75%) |
| vLLM's engine process | 132% (163%) |
| cores visible | 17 |
| **GPU utilization** | **median 100%; ≥ 90% in 62 of 79 samples** |

Reading it: the API is never near a full core while the GPU is busy almost every second, so a faster API (e.g. Rust)
would not raise throughput. Limits: one run; "utilization" only says a kernel was running, not whether memory
bandwidth or compute is the limit; the samples include a few idle seconds at the edges.

## Cold start (the server wakes after sleeping)

| Wake | Seconds | What changed |
|---|---|---|
| baseline | 280.7 | — (63 s torch.compile, 110 s FlashInfer JIT sampler build) |
| 2 | 206.1 | torch.compile output kept on a Modal Volume: 62.2 → 4.5 s |
| 3 | 177.5 | FlashInfer sampler off (`VLLM_USE_FLASHINFER_SAMPLER=0`); the changed setting forced one more compile |
| 4 | **121.1** | both caches warm: engine start-up 57.6 s, of which compile 9.3 s |

From vLLM's logs, measured on the earlier trial app with the same image and settings.

## Known issues

- **A partner line in the customer's voice.** In the "card" talk the partner opened with "Hi, how much is it?" (the
  customer's line). Seen in 1 of 12 lines read by hand; not yet counted across all turns. A prompt fix, not yet tested.
- **One 502 Bad Gateway** from Modal's proxy in a 32-learner run (about 1 in 3,800 turns over two runs). Not
  reproduced; the app logged no error. The benchmark now counts errors instead of stopping (0 in the re-run).
- **Variation between runs:** three runs of the 96-turn test measured p50 303, 381 and 472 ms (p95 356, 431, 536 ms); the 472 ms run came right after a cold start. Cause not known. The table shows the middle run. The 381 and 472 ms runs are saved in `bench/results/`; the 303 ms run only as its printed summary (it ran before the benchmark saved its files).
- **Not measured yet:** real learners (who pause to listen and speak); a learner's own device far from the server;
  where exactly the GPU tops out at ~22 lines a second (GPU or the API's Python process).
- **Cold start is still about 2 minutes.** Next lever: Modal's GPU memory snapshots.

## Speaking (2026-12-22): speech recognition on the chat GPU

Whisper large-v3-turbo (MIT) served by vLLM 0.35.0 as a 2nd process in the chat container (`SCENE_ASR=1`: chat
`--gpu-memory-utilization 0.75`, speech 0.15). Temporary test apps (`scene-practice-vllm-speak`, 1 L4), measured from
a laptop in the US east. Raw: `bench/results/load-32-1797920589.jsonl` (baseline), `-1797921145` (A), `-1797921298` (B);
`proofs/speak/hear-latency.json`; `proofs/speak/e2e/run-20261222-063546.log`.

**Start:** chat model up after 98.2 s of the container start; Whisper loads in 3.6 s (1.51 GiB) but its compile and
graph capture end about 90 s after the chat model is up. `/hear` waits for it (up to 45 s), then answers 503.

**Speech recognition alone, warm, one clip at a time** (12 clips per language, macOS voices, 1.9–4.1 s, 2 rounds):

| | ASR in vLLM p50 / p90 | laptop round trip p50 / p90 | exact transcripts | char error rate |
|---|---|---|---|---|
| English | 118 / 127 ms | 451 / 673 ms | 24 / 24 | 0.000 |
| Mandarin | 123 / 131 ms | 508 / 666 ms | 20 / 24 (茶→啥, 坐→做) | 0.047 |

Mandarin comes back in simplified characters (with the simplified-character prompt; not tested without it).

**Effect on the chat, 32 learners, 60 s, no think time, own word lists** (`bench/run.py load --unique-words`):

| run | turns/s | full replies | client p50 / p95 | server turn p50 / p95 | ASR p50 under load |
|---|---|---|---|---|---|
| chat alone (memory 0.9) | 19.4 | 92.1% | 1261 / 3787 ms | 659 / 932 ms | — |
| A: Whisper loaded, idle (0.75 + 0.15) | 11.9 | 91.2% | 1744 / 7202 ms | 628 / 927 ms | — |
| B: every learner line spoken first (`--hear`) | 3.9 | 54.3% | 1541 / 15615 ms | 931 / 1003 ms | 1630 ms (p95 2864) |

- A: the memory split costs the chat nothing measurable on the GPU (same server turn time, 0 preemptions in both). Its
  lower turn rate comes from time outside the turn (`last_try_ms` p95 6162 vs 1557 ms); one run each, cause not known.
- B: at full load the two vLLM processes fight for the GPU: speech recognition goes from 118 ms to 1.6 s and full replies
  fall to 54%. This is the worst case (32 learners speaking with no pause, ~4 spoken lines a second). Not measured: a
  realistic speaking pace (`--think`), the voice container as the alternative host, or a separate speech GPU.

**Real spoken turns through the page** (local site, real chat+speech GPU, 5 English turns before the run was stopped):
upload + ASR + back 468–1191 ms (p50 783), ASR 115–197 ms (p50 131), page work 2–9 ms, /talk 521–755 ms (p50 602).
"Stops speaking -> partner's first sound" could NOT be measured: the temporary voice app restarted during its start
(model loaded at 06:42, 16 min after the first request) and never answered within the budget ($0.50); stopped.
