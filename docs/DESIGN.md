# Design

> **About this document:** how one partner turn works, how the partner is kept inside each learner's words, and which
> test proves each rule. Measurements are in [RESULTS.md](RESULTS.md).

## What it is

A learner practises a short spoken scene (here: picking up a coffee). The partner (Mia, the barista) answers every
line, and **may only use words the learner already knows**: the learner's own dictionary, the scene's few fixed phrases,
and the words the learner just said. The model is an open model (Qwen3-4B-Instruct-2507) served by vLLM on one GPU.

## One turn

```mermaid
sequenceDiagram
    participant L as Learner app
    box One Modal container with one L4 GPU
    participant A as Scene API :8001 (public)
    participant D as Dictionary (SQLite)
    participant V as vLLM :8000 (localhost only)
    end
    L->>A: POST /talk {learner_id, scene_id, conversation} + token (1 request per turn)
    A->>D: the learner's known words
    A->>A: stage of the scene + scope = known ∪ scene words ∪ learner's last line
    par 3 attempts, same prompt, different last line ("job")
        A->>V: stream attempt 1
        A->>V: stream attempt 2
        A->>V: stream attempt 3
    end
    V-->>A: words as they are written
    A->>A: check every piece: scope, scene rules; a failing attempt is closed at once
    A-->>L: first clean line (+0.12 s for a better one), never later than 1.0 s
```

**Fallbacks, in order:** the best clean line → the longest clean *start* of an attempt (whole sentences only) → the
scene's backup line for this stage. The learner always gets a line inside the hard stop.

## The scope lock

| Layer | What it does | Where |
|---|---|---|
| Prompt | the model sees the learner's words and the scene's phrases, and is told to use only those | `race.prompt_for` |
| Stream check | every piece is checked as it arrives; the first word outside the scope ends the attempt and closes its connection, so vLLM stops writing it | `race._run`, `words.new_words` |
| Phrases | longest match: "here you go" is one known entry even when "go" alone is not known; a tail that may still grow into a phrase is not judged until it is finished | `words.new_words` |
| Backup line | chosen from the scene file's lines for this stage, preferring one inside the learner's words over one not yet said; any outside word is still reported in `new_words` | `rules.backup_line`, `test_the_backup_line_stays_inside_the_learners_words` |
| Allowance | per scene, `max_new_words` AND `max_new_percent` of the line (coffee: at most **3 and 25%**: an 8-word line may have 2, a 3-word line none); every unknown word is returned in `new_words` so the app can label it, and lines with fewer win; after the learner says goodbye it is always 0 | `scenes/coffee.json`, `race.race` |

Planned next: **constrained decoding inside vLLM** (`structured_outputs` grammar built from the learner's dictionary),
so the model *cannot* write an outside word instead of being stopped after writing one.

## Scene rules (beyond words)

Each rule is a test in `tests/test_scene_rules.py` or `tests/test_race.py`.

| Rule | Why |
|---|---|
| No goodbye before the learner's | the scene would end on the partner |
| No sentence said twice | repeats sound robotic |
| No second handover unless the learner asks for an item | the coffee is handed over once |
| No question after the learner's goodbye | the learner is leaving |
| Asked the price → the line must say it | `facts` in the scene file |
| No digits, labels, quotes, markdown | the line is spoken aloud |
| A line cut off by `max_tokens` never wins whole | half sentences |

## Robustness

| Case | Behaviour | Test |
|---|---|---|
| model slow | hard stop at 1.0 s, then clean start or backup | `test_the_hard_stop_holds_against_a_slow_model` |
| model down / 401 / 500 | each attempt fails alone; backup line | `test_when_every_attempt_fails_the_backup_line_is_used`, `test_model.py` |
| bad learner or scene id (`../x`) | refused before any file or query | `test_bad_talks_are_refused`, `test_a_bad_learner_id_is_refused` |
| huge requests | 40 turns, 300 characters a line, 5000 entries a call | `test_bad_talks_are_refused` |
| restart | dictionary is on disk | `test_words_survive_a_restart` |
| no or wrong token | every API route but `/health` answers 401; the app refuses to start without a token (the API spends GPU time) | `test_every_route_but_health_needs_the_token`, `test_the_app_refuses_to_start_without_a_token` |
| model reachable from outside | no: vLLM listens on localhost inside the container, and still checks the token; its counters are served only through the guarded `/model-metrics` (in the first deploy `/metrics` was public: found, measured, closed) | `deploy/modal_vllm.py` |
| half-started model | the API opens its port only after vLLM's `/health` answers | `deploy/modal_vllm.py` |

**Known limit:** the dictionary is one SQLite file on a Modal Volume, which is right for one container
(`max_containers=1`). More than one container would need a shared database.

## Serving choices

| Choice | Why | Evidence |
|---|---|---|
| 4B model, 8-bit weights (fp8) | decoding is memory-bound: half the bytes, about twice the tokens per second | RESULTS.md: p95 1004 → 780 ms |
| 3 attempts per turn | the first clean one wins; vLLM batches them on one GPU | RESULTS.md |
| shared prompt, job last | the 3 attempts share every token but the last line, so the prefix cache computes it once | `test_every_attempt_shares_the_prompt_and_only_the_job_differs` |
| caches on a Volume, FlashInfer sampler off | cold start 280.7 → 121.1 s | RESULTS.md |
| scale to zero after 120 s | asleep costs nothing | `deploy/modal_vllm.py` |
| API and vLLM in one container | with the 3 attempts crossing Modal's public proxy, 32 learners got almost only backup lines while vLLM sat idle; now 1 request per turn crosses it | RESULTS.md |
