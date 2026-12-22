<p align="center"><a href="README.md"><img src="https://img.shields.io/badge/English-c0521c?style=for-the-badge" alt="English (this page)"></a> <a href="README.zh-CN.md"><img src="https://img.shields.io/badge/%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87-8a8a8a?style=for-the-badge" alt="简体中文"></a></p>

<p align="center">
  <a href="https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run"><img src="docs/brand/banner.png" alt="Scene practice: speak a new language from your very first words" width="100%"></a>
</p>

<p align="center">
  <a href="https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run"><b>▶&nbsp; Start talking now: free, no sign-up</b></a>
  &nbsp;·&nbsp; English ⇄ 中文 &nbsp;·&nbsp; <a href="README.zh-CN.md">中文版</a>
  &nbsp;·&nbsp; <a href="#for-engineers-how-its-built">How it's built</a> &nbsp;·&nbsp; <a href="#how-many-learners-it-supports">Capacity</a> &nbsp;·&nbsp; <a href="#how-to-scale-out-and-up">Scaling</a> &nbsp;·&nbsp; <a href="#run-it-yourself">Run it yourself</a>
</p>

---

## You know hundreds of words. So why do you freeze when someone talks to you?

Because apps teach you words, and conversation takes **practice**: out loud, with someone patient, who never talks
over your head.

**Meet Mia.** She runs a little coffee shop. You walk in and order out loud. She answers out loud, and she only uses
**words you already know**. When she slips in a new one, its meaning is right under it. Tap it, and it's yours.

<p align="center"><img src="docs/brand/demo.gif" alt="A spoken turn on the live site: the learner taps and speaks, the words appear, Mia answers out loud" width="100%"></p>
<p align="center"><sub>Recorded on the live site: tap, speak, and Mia answers out loud.</sub></p>

<p align="center"><b>⭐ If this is the kind of language practice you wish you'd had, star the repo: it helps other learners find it.</b></p>

## Why it works

- 🎙️ **Speak, don't type.** Tap, say your line, tap again. Mia hears you and answers in her own voice.
- 🎯 **Never over your head.** Every word Mia says is checked against *your* word list before you hear it. In
  7,772 test turns, she used a word outside the learner's list **zero times**.
- 📖 **Learn while you talk.** New words come with their meaning underneath: Chinese for English learners, pinyin
  and English for Chinese learners. **Tap a word to keep it**; Mia can use it with you from then on.
- 📝 **Bring your own lesson.** Paste your textbook text, or drop in a PDF or a photo of the page. Pick what you want
  to practise, and Mia works those words into the conversation.
- ⚡ **No awkward silences.** Her reply is written in under half a second (median 0.30–0.47 s in our tests) and spoken
  a moment later.
- 🔒 **Your voice stays yours.** Your recording is turned into text and then discarded: never stored, never logged.
- 💸 **Free.** 30 lines a day, no account, no card.

## Three steps, about a minute

1. **Pick your language**: learning English from Chinese, or Chinese from English.
2. **Tell Mia what you know**: paste a word list, any text you've studied, or your lesson.
3. **Tap the big button and talk.** That's it.

<p align="center">
  <a href="https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run"><b>▶&nbsp; Walk into the coffee shop</b></a>
</p>

## Questions

**Is it really free?** Yes: 30 lines a day without an account. There's no paid plan.

**Which languages?** English for Chinese speakers, and Chinese (Mandarin) for English speakers. One scene today: the
coffee shop.

**What do I need?** A microphone and Chrome or Edge on a computer. Phones and Safari are still being tested. You can
always type instead.

**Why did the first reply take a while?** If nobody has practised for a few minutes, Mia needs a minute or two to
wake up (she runs on a GPU that sleeps when it's idle, so the service stays free). Her voice can take longer; until
it's ready, your browser reads her lines. After that, replies are quick.

**Who hears my recording?** Nobody. It's turned into text for that one reply and thrown away.

<a id="中文简介"></a>
## 中文简介

完整中文版 README：[README.zh-CN.md](README.zh-CN.md)。

---

# For engineers: how it's built

**One $0.74/hour GPU: replies in 0.38 s (p50), about 22 lines a second, and not one word outside the learner's
vocabulary in 7,772 lines.**

Mia is an open model, **Qwen3-4B-Instruct-2507 (fp8), served by vLLM on one L4 GPU** on Modal. Each learner's known
words are kept in a dictionary, and every line is checked word by word as the model writes it. Speech recognition is
Whisper large-v3-turbo on vLLM, on the same GPU. Her voice (Kokoro for English, Qwen3-TTS for Chinese) runs on its
own L4.

| | Measured ([RESULTS.md](docs/RESULTS.md)) |
|---|---|
| Wait for the partner's whole line, 1 learner | **p50 303–472 ms · p95 356–536 ms** over 3 runs (first word: 65–70 ms) |
| Same 96 turns on a hosted model (Claude Haiku) | p50 810 ms · p95 942 ms |
| Throughput, one L4 | **≈ 22 partner lines a second**, every one checked word by word against its learner's words |
| Stress test, one L4 | **16 learners each sending a line every ~0.7 s**: p95 830 ms, 94% of lines from the model |
| Lines using a word outside the learner's dictionary | **0 of 7,772** |
| Cold start | 280.7 s → **121.1 s** |
| Cost | ≈ $0.05 per learner-hour at 16 learners; nothing while asleep |

```mermaid
xychart-beta
    title "Wait per turn, p95 (ms) vs learners talking at once - one L4"
    x-axis "learners" [1, 8, 16, 32, 64]
    y-axis "ms" 0 --> 1400
    bar [431, 582, 830, 1223, 1281]
    line [1000, 1000, 1000, 1000, 1000]
```

The line at 1000 ms is the hard stop: no learner ever waits longer than that for the server, whatever the load.

## How many learners it supports

**Measured** (load tests from Modal's cloud, learners talking **non-stop**: the next line goes out the moment the
partner answers, a worst case; [RESULTS.md](docs/RESULTS.md)):

| Learners talking at once, one L4 | Whole line p95 | Lines from the model | Verdict |
|---|---|---|---|
| 1 | 431 ms | 95% | |
| 8 | 582 ms | 94% | comfortable |
| **16** | **830 ms** | **94%** | **the design point** |
| 32 | 1,223 ms | 72% | GPU full; the 1.0 s hard stop holds, more backup lines |
| 64 | 1,281 ms | 10% | overloaded |

- **Admission control at 16 turns in progress per GPU**, then "busy, try again" (HTTP 429, answered in
  milliseconds). With every learner on their own word list, full replies were 90–92% at 16, against 83% at 20 and
  71% at 24, so 16 it is (`deploy/modal_vllm.py`).
- **Up to 2 chat GPUs** (`SCENE_MAX_GPUS`): about **32 non-stop learners at once**. *Estimate:* scaling to the
  second GPU has not been load-tested.
- **Real learners pause** to listen, think and speak, so each one uses a fraction of a non-stop learner's GPU time.
  *Not measured yet*: the number of real learners per GPU is the next test to run.
- **Daily ceiling, set on purpose:** all visitors share **$10 of GPU time a day** (809 L4-minutes, counted across the
  chat and voice GPUs), then the site says "come back tomorrow". Per visitor: 30 partner lines a day and 6 requests a
  minute for guests, 60 a day for signed-in learners (`deploy/modal_site.py`).

## How to scale out and up

An L4 costs about **$0.74 an hour** on Modal ($0.000206/s; 1.15× when pinned to a region), billed only while awake.
One L4 serves the design point of **16 learners talking non-stop** (measured above).

**Scale out (more GPUs of the same kind):**

| Lever | How | What it buys | Cost | Status |
|---|---|---|---|---|
| More chat GPUs | `SCENE_MAX_GPUS=N` (default 2); Modal adds a GPU when one holds 16 turns | about 16 non-stop learners per extra GPU | +$0.74/h per GPU, only while busy | one setting; scaling past 1 GPU not yet load-tested |
| Speech recognition on its own GPU | `SCENE_ASR=0` on the chat app + a Whisper-only app | removes the 92% → 54% contention in a speaking flood | +1 L4 while awake, and one more wake | small build |
| More voice GPUs | raise `max_containers` in `deploy/modal_tts.py` (now 1) | voice for many learners at once | +$0.74/h per GPU | one setting; voice load not yet measured |
| More regions | `SCENE_REGION=eu` / `ap` deploys a copy near learners there | less network time for far-away learners | per region | supported; each region keeps its own learners today |
| Bigger daily budget | `POOL_MINUTES` in `deploy/modal_site.py` (809 = $10/day) | more learner-hours a day | $10/day per 809 GPU-minutes | one setting |

**Scale up (more from each GPU, or a bigger GPU):**

| Lever | What it buys | Status |
|---|---|---|
| Fewer attempts per turn when busy (3 → 2; `SCENE_BUSY_ATTEMPTS`) | a third fewer attempts per turn under load (GPU saving not measured separately) | built, on by default when busy |
| A bigger GPU (L40S, A100, H100) | more memory for more turns in flight, faster decoding | *not measured*; one-line `gpu=` change, check Modal's price page per hour |
| Speculative decoding in vLLM | faster lines on the same GPU | *not tried* |
| Modal GPU memory snapshots | cold start from ~2 min toward seconds, so fewer learners ever wait | *not tried*; the next lever in [RESULTS.md](docs/RESULTS.md) |
| Keep GPUs warm in busy hours (`min_containers=1` on a schedule) | no cold start in those hours | $0.74/h per GPU kept warm (~$36/day for chat + voice all day) |

**Where the next bottleneck is:** at 32 non-stop learners on one L4, the GPU is busy almost every second while the
API's Python process stays far from a full core ([RESULTS.md](docs/RESULTS.md)), so more or faster GPUs come before
any rewrite of the API.

## Optimizations, and what each bought

| What | Before → after | Evidence |
|---|---|---|
| API runs **next to vLLM** in the GPU container (localhost instead of Modal's proxy) | 32 learners: 1,903 of 1,920 lines were backups → 1,388 lines from the model | [RESULTS.md](docs/RESULTS.md) "How it got there" |
| **3 attempts race**, each checked word by word as it streams; the first clean line wins; hard stop at 1.0 s | 0 of 7,772 lines outside the learner's words; no learner waits past 1.0 s | [DESIGN.md](docs/DESIGN.md) |
| **Prefix caching**: the learner's own line goes last, so the 3 attempts share everything before it | 96.7–97.1% of prompt tokens already computed (vLLM's counters) | [RESULTS.md](docs/RESULTS.md) |
| **fp8 weights** for Qwen3-4B on the L4 | fits the chat model, Whisper and the KV cache on one 24 GB GPU | `deploy/modal_vllm.py` |
| **Admission control** at 16 turns per GPU | full replies 71% → 90–92% under 64-learner load | `deploy/modal_vllm.py` |
| **Cold start**: torch.compile output kept on a Volume, FlashInfer sampler off | 280.7 s → 121.1 s | [RESULTS.md](docs/RESULTS.md) "Cold start" |
| **Speech recognition on vLLM** (Whisper large-v3-turbo), sharing the chat GPU | 118–123 ms per line, no second GPU to wake | [RESULTS.md](docs/RESULTS.md) "Speaking" |
| **Voice v2**: Kokoro (English), Qwen3-TTS with CUDA graphs (Mandarin) | first sound: v1 ≈ 2.2 s measured in the page → v2 0.30 s p50 measured at the voice server (English) | commit 86615ce |
| **Kokoro kept its text pipeline** instead of rebuilding it after each pause | first byte after a 12 s pause 1.2–1.5 s → 0.31 s | PR #8 |
| **Mandarin voice starts on small chunks** (vLLM-Omni `codec_chunk_ramp`) | first audio 53–78 ms in the voice server | PR #8 |
| **One request per spoken turn**: hear → reply → voice in one stream, GPU-to-GPU | stop tap → first sound 2,137 → 926 ms (English, test apps + local website) | PR #8 |
| **Scale to zero** + the daily pool | $0 while nobody practises | `web/limits.py` |

## Limits today

Honest list, measured unless marked.

- **Voice speed on the live site is not yet under 1 s.** An independent check measured stop tap → first sound at
  **1.28 s (English) and 2.17 s (Mandarin)** p50 on the live site (3 turns each); 1.15 s / 1.03 s through a local
  website with the same GPUs. The live website ran in Europe while the GPUs run in the US, and its stream arrives
  in one lump. A fix is in progress.
- **Cold starts.** After about 2 minutes without anyone practising, the GPUs sleep. The next learner waits about
  **1.5–2.5 min** for the chat GPU (speech recognition can take longer), and about **6.5 min** for the voice GPU;
  the browser's own voice reads her lines until then.
- **One voice GPU.** Voice under many learners at once has not been load-tested.
- **Speech recognition shares the chat GPU.** At normal pace this costs nothing measurable; in a flood of 32
  learners speaking with no pause, full replies fell from 92% to 54%.
- **Recognition mistakes.** English: 24 of 24 test clips exact. Mandarin: 20 of 24 exact (character error rate
  4.7%), mostly sound-alikes (茶 → 啥, 坐 → 做).
- **Staying in scope has a price.** With very few known words, Mia sometimes repeats the learner's line or falls
  back to a safe line ("Sorry, I don't know.").
- **Meanings come from open dictionaries** (CC-CEDICT, ECDICT): short and sometimes odd (napkin → 餐巾; 餐巾纸; 尿布).
- **Browsers.** Tested in Chrome on a computer, and Safari's engine (WebKit) in a lab test. Real Safari, iPhone and
  Android are not tested yet.
- **Sign-in is not switched on yet** (Google and GitHub apps not configured), so everyone is a guest. Guests are
  counted by internet address, so people on one Wi-Fi share 30 lines a day.
- **One scene** (the coffee shop) and two language pairs (Chinese → English, English → Chinese).

## How a turn works

```mermaid
flowchart LR
    L[Learner app] -->|1 request per turn| A[Scene API]
    subgraph C [One Modal container, one L4 GPU]
        A --> D[(Learner dictionary)]
        A -->|3 attempts at once, localhost| V[vLLM<br/>Qwen3-4B fp8]
        V -->|words as written| A
    end
    A -->|first clean line, ≤ 1.0 s| L
```

1. The scope is the learner's dictionary, the scene's few fixed phrases, and the words the learner just said.
2. Three attempts stream at once from vLLM; they share the whole prompt but its last line, so vLLM's prefix cache
   computes it once (97% of prompt tokens were cache hits).
3. Each piece is checked as it arrives: the first word outside the scope, a repeat, an early goodbye or another scene
   rule ends that attempt and closes its stream.
4. The first clean line wins (plus 0.12 s for a better one). At 1.0 s: the longest clean start of an attempt, else the
   scene's backup line.

More in [docs/DESIGN.md](docs/DESIGN.md): the scope lock, every scene rule, and the test that proves each.

## Run it yourself

**1. Just try it (0 minutes):** [open the live site](https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run).
No sign-up.

**2. On your laptop, no GPU (about a minute):** the scope lock, the race and every scene rule run against a stand-in
model.

```bash
git clone https://github.com/Wh-tjsxi/in-scope-conversation-practice && cd in-scope-conversation-practice
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest -q                    # 378 tests, no GPU
```

**3. Your own GPUs on [Modal](https://modal.com)** (an L4 is about $0.74 an hour while awake; nothing while asleep):

```bash
pip install modal && modal setup                 # log in to your Modal account
modal secret create scene-model-token SCENE_MODEL_TOKEN=<a long random string>

modal deploy deploy/modal_tts.py                 # her voice (one L4); prints its URL
SCENE_TTS_URL=<that URL> modal deploy deploy/modal_vllm.py   # chat + speech recognition (one L4); prints the API URL

SCENE_API_URL=<the API URL> SCENE_API_TOKEN=<your string> \
  .venv/bin/uvicorn web.dev_server:site_from_env --factory --port 8080   # then open http://127.0.0.1:8080
```

The first visit wakes the GPUs: allow 2–7 minutes. Measure it on your own GPU:

```bash
modal run deploy/modal_bench.py --args "replay"  # the 96-turn test, from Modal's cloud
modal run deploy/modal_bench.py --args "load --learners 16 --seconds 60"
```

```bash
curl -X POST $URL/learners -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"learner_id": "lin"}'
curl -X POST $URL/learners/lin/entries -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"entries": ["hi", "thank you", "good", "how are you"]}'
curl -X POST $URL/talk -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"learner_id": "lin", "scene_id": "coffee", "conversation": []}'
```

The public website, its limits and sign-in: [docs/SITE.md](docs/SITE.md).

## Layout

| Path | What |
|---|---|
| `scene_practice/words.py` | the scope check: longest-match over known words and phrases, streaming-aware |
| `scene_practice/dictionary.py` | each learner's known words |
| `scene_practice/scene.py`, `scenes/coffee.json` | a scene as data: partner, phrases, facts, backup lines |
| `scene_practice/rules.py` | scene rules beyond words |
| `scene_practice/race.py` | one turn: 3 streamed attempts, checks, hard stop, fallbacks |
| `scene_practice/model.py` | streaming client for vLLM's OpenAI-compatible API |
| `scene_practice/material.py` | a learner's lesson text -> the words to learn (single real words only; the text never reaches the model) |
| `scene_practice/wordlist.py` | how common a word is (wordfreq behind one function, replaceable) |
| `scene_practice/meanings.py`, `data/meanings/` | a short meaning for each new word in the learner's language (CC-CEDICT, ECDICT; a look-up, no model); `/talk` sends them as `meanings` |
| `scene_practice/hearing.py` | speaking: the learner's spoken line (16 kHz WAV, ≤ 15 s) -> text, behind one `Hearing` interface; today Whisper large-v3-turbo on vLLM, on the chat GPU |
| `scene_practice/voicing.py` | one request per spoken turn: hear, reply, then her voice from the voice GPU, streamed back together |
| `web/static/words/` | labels each new word in the partner's line with its meaning under it; lesson words get a ★ goal mark; tap a word to save it |
| `web/static/lesson/` | reads a lesson file IN the browser: text, PDF (pdf.js), photo (Tesseract.js), one module each |
| `web/static/speak/` | speaking first on the page: `record.js` (mic -> 16 kHz WAV, any browser), `turn.js` (one request per spoken turn), `server.js` / `device.js` (two `transcribe(blob, language)` implementations) |
| `web/static/signup/` | asks a guest to sign up once, after their first conversation ends |
| `scene_practice/app.py` | the web API (token on every route but `/health`) |
| `deploy/modal_vllm.py`, `deploy/modal_tts.py`, `deploy/modal_site.py` | the deployments: chat + speech recognition GPU, voice GPU, public website |
| `bench/` | the 96-turn test, the load test, raw results |
| `docs/brand/` | the icon, banner, social card and demo GIF |

## License

**Source-available under the [PolyForm Noncommercial License 1.0.0](LICENSE).** Free to read, run, learn from and
change for personal, research, educational and other non-commercial use. **Commercial use** (selling it, running it
as a paid service, or building it into a product) needs a separate license: open an issue or contact
[@Wh-tjsxi](https://github.com/Wh-tjsxi).

Third-party software, data and models keep their own licenses ([NOTICE](NOTICE)); the Chinese meanings table
adapted from CC-CEDICT stays under CC BY-SA 4.0.

---

<p align="center"><b>⭐ Star the repo to follow along as it grows.</b></p>
