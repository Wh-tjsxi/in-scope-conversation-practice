# Scene practice on vLLM: a conversation partner confined to each learner's words

A learner practises a short spoken English scene (picking up a coffee). The partner, Mia, answers every line, and
**only ever uses words this learner already knows**: each learner's known words are kept in a dictionary, and every
line is checked word by word as the open model writes it. The model is Qwen3-4B-Instruct-2507, served by
**vLLM on one L4 GPU** on Modal.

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

## A talk (from the 96-turn test)

| Learner | Mia | |
|---|---|---|
| | Hi, how can I help you? | 505 ms |
| Hi Mia, how are you today? | I'm good, thanks. And you? | 519 ms |
| My name is Lin. I am from China. | Nice to meet you, Lin. | 479 ms |
| Nice to meet you. Take care. | Goodbye! Have a nice day! | 486 ms |

(Measured from a laptop over home internet, before the API moved next to the GPU.)

## How a turn works

```mermaid
flowchart LR
    L[Learner app] -->|1 request per turn| A[Scene API]
    subgraph C [One Modal container, one L4 GPU]
        A --> D[(Learner dictionary<br/>SQLite)]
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
.venv/bin/python -m pytest -q                    # 164 tests, no GPU: the model is a stand-in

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

## Layout

| Path | What |
|---|---|
| `scene_practice/words.py` | the scope check: longest-match over known words and phrases, streaming-aware |
| `scene_practice/dictionary.py` | each learner's known words (SQLite) |
| `scene_practice/scene.py`, `scenes/coffee.json` | a scene as data: partner, phrases, facts, backup lines |
| `scene_practice/rules.py` | scene rules beyond words |
| `scene_practice/race.py` | one turn: 3 streamed attempts, checks, hard stop, fallbacks |
| `scene_practice/model.py` | streaming client for vLLM's OpenAI-compatible API |
| `scene_practice/material.py` | a learner's lesson text -> the words to learn (single real words only; the text never reaches the model) |
| `scene_practice/wordlist.py` | how common a word is (wordfreq behind one function, replaceable) |
| `scene_practice/meanings.py`, `data/meanings/` | a short meaning for each new word in the learner's language (CC-CEDICT, ECDICT; a look-up, no model); `/talk` sends them as `meanings` |
| `web/static/words/` | labels each new word in the partner's line with its meaning under it; lesson words get a ★ goal mark; tap to see it whole |
| `web/static/lesson/` | reads a lesson file IN the browser: text, PDF (pdf.js), photo (Tesseract.js), one module each |
| `web/static/signup/` | asks a guest to sign up once, after their first conversation ends |
| `scene_practice/hearing.py` | speaking: the learner's spoken line (16 kHz WAV, ≤ 15 s) -> text, behind one `Hearing` interface; today Whisper large-v3-turbo on vLLM, on the chat GPU |
| `web/static/speak/` | speaking first on the page: `record.js` (mic -> 16 kHz WAV, any browser), `server.js` / `device.js` (two `transcribe(blob, language)` implementations), `speak.js` (picks one: `?speech=device`) |
| `scene_practice/app.py` | the web API (token on every route but `/health`) |
| `deploy/modal_vllm.py` | the deployment |
| `bench/` | the 96-turn test, the load test, raw results |
