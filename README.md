<p align="center"><a href="README.md"><img src="https://img.shields.io/badge/English-c0521c?style=for-the-badge" alt="English (this page)"></a> <a href="README.zh-CN.md"><img src="https://img.shields.io/badge/%E7%AE%80%E4%BD%93%E4%B8%AD%E6%96%87-8a8a8a?style=for-the-badge" alt="简体中文"></a></p>

<h1 align="center">Speak What You Know</h1>

<p align="center"><b>Talk out loud with an AI partner who only uses words you already know.</b><br>
Every line is checked against your word list before you hear it.</p>

<p align="center">
  <a href="https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run"><img src="docs/brand/banner.png" alt="Speak a new language from your very first words" width="100%"></a>
</p>

<p align="center">
  <a href="https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run"><b>Start talking now: free, no sign-up</b></a>
  &nbsp;·&nbsp; <a href="#for-engineers-how-its-built">How it stays in scope</a>
  &nbsp;·&nbsp; <a href="#run-it-yourself">Run it yourself</a>
</p>

---

## Every word she says is one you know

You know hundreds of words, yet you freeze when someone talks to you: one unknown word and the conversation is gone.

**Meet Mia.** She runs a little coffee shop. You walk in and order out loud. She answers out loud, and she stays
**inside the words you know**.

<p align="center"><img src="docs/brand/demo.gif" alt="A spoken turn on the live site: the learner taps and speaks, the words appear, Mia answers out loud" width="100%"></p>
<p align="center"><sub>Recorded on the live site: tap, speak, and Mia answers out loud.</sub></p>

<p align="center"><img src="docs/brand/scope-lock-en.png" alt="How Mia stays inside your words: your word list; three replies written at once, each word checked as it is written, one dropped at a word you don't know; you hear the first reply that stays inside your words, with a lesson word's meaning under it" width="100%"></p>

- **In scope, by construction.** Your words live in a dictionary. Every word Mia writes is checked against it as
  it streams, and a line that steps outside is dropped before you hear it. **0 out-of-scope lines in 54,183 test
  lines.**
- **New words only on purpose.** The words you're learning come with their meaning underneath. **Tap one to keep
  it**, and it's in scope from then on.
- **Your lesson sets the scope.** Paste your textbook text, or drop in a PDF or a photo of the page.
- **Speak, don't type.** Tap, talk, and she answers in her own voice.

<p align="center"><b>If this is the practice you wish you'd had, star the repo: it helps other learners find it.</b></p>

## Try it in a minute

1. **Pick your language**: learning English from Chinese, or Chinese from English.
2. **Tell Mia what you know**: paste a word list, any text you've studied, or your lesson.
3. **Tap the big button and talk.**

<p align="center">
  <a href="https://wh-tjsxi--scene-practice-site-serve.us-east.modal.run"><b>Walk into the coffee shop</b></a>
</p>

Free: 30 lines a day, no account. One scene today, the coffee shop. Chrome or Edge on a computer with a microphone
(phones and Safari are still being tested). Your recording becomes text for one reply and is thrown away.

## For engineers: how it's built

**The scope lock runs on one $0.74/hour GPU.** Mia is Qwen3-4B-Instruct-2507 (fp8) on vLLM, on one L4 on Modal.
Three attempts stream at once; each is checked word by word against the learner's dictionary; the first clean line
wins; nobody waits past 1.0 s.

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

| | Measured ([RESULTS.md](docs/RESULTS.md)) |
|---|---|
| Lines using a word outside the learner's dictionary | **0 of 54,183** ([audit](bench/results/capacity/VERDICT.md)) |
| Partner's whole line, 1 learner | **p50 0.30–0.47 s** over 3 runs |
| Throughput, one L4 | **≈ 22 lines a second**, every one checked |
| Prompt shared by the 3 attempts (vLLM prefix cache hits) | **96.7–97.1%** |

**Capacity, scaling, every optimization with its before and after, and today's limits:
[docs/ENGINEERING.md](docs/ENGINEERING.md).** The scope lock and the test behind each rule:
[docs/DESIGN.md](docs/DESIGN.md).

## Run it yourself

```bash
git clone https://github.com/Wh-tjsxi/in-scope-conversation-practice && cd in-scope-conversation-practice
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest -q                    # 378 tests, no GPU: the scope lock against a stand-in model
```

Your own GPUs on Modal: [docs/ENGINEERING.md](docs/ENGINEERING.md#run-it-yourself).

## License

Source-available under the [PolyForm Noncommercial License 1.0.0](LICENSE): free for personal, research and
educational use. Commercial use needs a separate license: open an issue or contact
[@Wh-tjsxi](https://github.com/Wh-tjsxi). Third-party parts keep their own licenses ([NOTICE](NOTICE)).

---

<p align="center"><b>Star the repo to follow along as it grows.</b></p>
