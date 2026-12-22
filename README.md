<p align="center">
  <a href="https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run"><img src="docs/brand/banner.png" alt="Scene practice: speak a new language from your very first words" width="100%"></a>
</p>

<p align="center">
  <a href="https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run"><b>▶&nbsp; Start talking now: free, no sign-up</b></a>
  &nbsp;·&nbsp; English ⇄ 中文 &nbsp;·&nbsp; <a href="#中文简介">中文简介</a>
</p>

---

## You know hundreds of words. So why do you freeze when someone talks to you?

Because apps teach you words, and conversation takes **practice**: out loud, with someone patient, who never talks
over your head.

**Meet Mia.** She runs a little coffee shop. You walk in and order out loud. She answers out loud, and she only uses
**words you already know**. When she slips in a new one, its meaning is right under it. Tap it, and it's yours.

<p align="center"><img src="docs/brand/screenshot.png" alt="The practice screen: Mia at the coffee shop, the conversation, and the big speak button" width="100%"></p>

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

**会背单词，却开不了口？** 走进 Mia 的咖啡店，开口点一杯咖啡。她用声音回答你，而且**只用你已经认识的词**。遇到新词，
意思就写在下面，**点一下就加入你的单词本**。也可以上传课本的文字、PDF 或照片，她会用你这一课的词和你练习。
免费，不用注册，每天 30 句。

<p align="center">
  <a href="https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run"><b>▶&nbsp; 现在开口练习</b></a>
</p>

---

# For engineers: how it's built

Mia is an open model, **Qwen3-4B-Instruct-2507 (fp8), served by vLLM on one L4 GPU** on Modal. Each learner's known
words are kept in a dictionary, and every line is checked word by word as the model writes it. Speech recognition is
Whisper large-v3-turbo on vLLM, on the same GPU. Her voice (Kokoro for English, Qwen3-TTS for Chinese) runs on its
own L4.

| | Measured ([RESULTS.md](docs/RESULTS.md)) |
|---|---|
| Wait for the partner's whole line, 1 learner | **p50 303–472 ms · p95 356–536 ms** over 3 runs (first word: 65–70 ms) |
| Same 96 turns on a hosted model (Claude Haiku) | p50 810 ms · p95 942 ms |
| Learners at once on one L4, p95 under 0.85 s | **16**, talking non-stop, 94% of lines from the model |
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

## Run it

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest -q                    # 375 tests, no GPU: the model is a stand-in

modal secret create scene-model-token SCENE_MODEL_TOKEN=<a long random string>
modal deploy deploy/modal_vllm.py                # the API and vLLM in one GPU container; prints the URL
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
| `docs/brand/` | the icon, banner and social card |
