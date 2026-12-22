"""
run.py - the proof: latency (replay) and throughput (load), measured the way a learner's app feels it: one HTTP request
per turn to the deployed scene API.

    export SCENE_API_URL=https://…modal.run SCENE_API_TOKEN=…
    python bench/run.py replay                      # the 96-turn test, one turn at a time
    python bench/run.py load --learners 32 --seconds 60

Every turn is written to bench/results/<mode>-<learners>-<time>.jsonl (line, source, per-attempt timings and why each
died) and a summary is printed. vLLM's own counters (/model-metrics) are read before and after, so tokens and
prefix-cache hits come from the server, not from estimates.
"""

import argparse
import asyncio
import json
import os
import random
import re
import time
from collections import Counter
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
RETRY_ON = (429, 502, 503)              # busy (admission control) or a front-door hiccup: the page retries these too
MAX_RETRIES = 8
EXTRA_WORDS = ("red", "blue", "green", "black", "white", "one", "two", "three", "four", "five", "six", "seven", "eight",
               "nine", "ten", "apple", "bread", "cake", "milk", "tea", "juice", "water", "egg", "rice", "soup", "cat",
               "dog", "car", "bus", "book", "phone", "bag", "hat", "shoe", "chair", "table", "door", "window", "sun",
               "rain", "big", "small", "hot", "cold", "new", "old", "happy", "tired", "today", "tomorrow", "morning",
               "night", "friend", "mother", "father", "school", "work", "home", "park", "music")


def retry_pause(retry: int) -> float:
    """Seconds before retry number `retry` (1, 2, ...): 0.3 s, then doubling up to 2 s, +-20% so learners spread out.
    The page (web/static/index.html) uses the same schedule."""
    return min(2.0, 0.3 * 2 ** (retry - 1)) * (0.8 + random.random() * 0.4)
COUNTERS = ("vllm:prompt_tokens_total", "vllm:generation_tokens_total", "vllm:prefix_cache_queries_total",
            "vllm:prefix_cache_hits_total", "vllm:num_preemptions_total")


async def hear_once(http: httpx.AsyncClient, learner_id: str, clip: bytes) -> dict:
    """--hear: the learner SAYS the line first, as on the page (a clip to /hear, timed), then it is sent as text."""
    sent = time.monotonic()
    try:
        answer = await http.post(f"/learners/{learner_id}/hear", params={"language": "en"}, content=clip,
                                 headers={"Content-Type": "audio/wav"})
    except httpx.HTTPError as problem:
        return {"hear_error": type(problem).__name__, "hear_ms": int((time.monotonic() - sent) * 1000)}
    row = {"hear_ms": int((time.monotonic() - sent) * 1000)}
    if answer.status_code != 200:
        row["hear_error"] = answer.status_code
    else:
        row["asr_ms"] = answer.json()["asr_ms"]
    return row


async def play_talk(http: httpx.AsyncClient, learner_id: str, talk: dict, think: float = 0.0,
                    clips: list[bytes] | None = None) -> list[dict]:
    """The partner opens, then answers each of the learner's three lines: 4 timed turns."""
    conversation, rows = [], []
    for learner_line in [None] + talk["lines"]:
        heard = {}
        if learner_line is not None:
            if clips:
                heard = await hear_once(http, learner_id, random.choice(clips))
            conversation.append({"who": "learner", "text": learner_line})
        sent = time.monotonic()
        retries, waited = 0, 0.0
        while True:                     # like the page: busy or a front-door hiccup -> wait a moment, try again
            tried = time.monotonic()
            try:
                answer = await http.post("/talk", json={"learner_id": learner_id, "scene_id": "coffee",
                                                        "conversation": conversation})
            except httpx.HTTPError as problem:   # a timeout is a failed turn, not the end of the whole run
                rows.append({"talk": talk["name"], "level": talk["level"], "learner_said": learner_line or "",
                             "error": type(problem).__name__, "retries": retries,
                             "client_ms": int((time.monotonic() - sent) * 1000)})
                return rows
            if answer.status_code not in RETRY_ON or retries == MAX_RETRIES:
                break
            retries += 1
            pause = retry_pause(retries)
            waited += pause
            await asyncio.sleep(pause)
        if answer.status_code != 200:
            # A load test counts failures instead of stopping at the first one; this talk ends here.
            rows.append({"talk": talk["name"], "level": talk["level"], "learner_said": learner_line or "",
                         "error": answer.status_code, "retries": retries,
                         "client_ms": int((time.monotonic() - sent) * 1000)})
            return rows
        turn = answer.json()
        turn["client_ms"] = int((time.monotonic() - sent) * 1000)        # what the learner's app waited, retries too
        turn["retries"] = retries
        turn["retry_wait_ms"] = int(waited * 1000)                         # time spent waiting to try again
        turn["last_try_ms"] = int((time.monotonic() - tried) * 1000)      # the attempt that got in: travel + API
        conversation = conversation + [{"who": "partner", "text": turn["line"]}]
        rows.append({"talk": talk["name"], "level": talk["level"], "learner_id": learner_id,
                     "learner_said": learner_line or "", **turn, **heard})
        if think:                       # a real person hears the reply, then answers (spoken or typed)
            await asyncio.sleep(think * (0.5 + random.random()))
    return rows


async def read_counters(http: httpx.AsyncClient) -> dict[str, float]:
    text = (await http.get("/model-metrics")).text
    found = {}
    for name in COUNTERS:
        total = 0.0
        for match in re.finditer(rf"^{re.escape(name)}(?:{{[^}}]*}})? ([0-9.e+]+)$", text, re.M):
            total += float(match.group(1))
        found[name] = total
    return found


def percentile(values: list[float], share: float) -> float | None:
    """Nearest-rank percentile; None when nothing was measured (e.g. no attempt wrote a word before the hard stop)."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


def spread(values: list[float]) -> dict:
    return {"p50": percentile(values, 0.5), "p95": percentile(values, 0.95), "p99": percentile(values, 0.99)}


def summarise(all_rows: list[dict], seconds: float, before: dict, after: dict) -> dict:
    errors = [row for row in all_rows if "error" in row]
    rows = [row for row in all_rows if "error" not in row]
    first_word = [a["first_word_ms"] for row in rows for a in row["attempts"] if a["first_word_ms"] is not None]
    used = {name: after[name] - before[name] for name in COUNTERS}
    queries = used["vllm:prefix_cache_queries_total"]
    return {
        "turns": len(rows),
        "errors": dict(Counter(row["error"] for row in errors)),
        "error_rate": round(len(errors) / len(all_rows), 4) if all_rows else None,
        "client_ms": spread([row["client_ms"] for row in rows]),
        "retry_wait_ms": spread([row.get("retry_wait_ms", 0) for row in rows]),
        "last_try_ms": spread([row["last_try_ms"] for row in rows if "last_try_ms" in row]),
        "server_turn_ms": spread([row["turn_ms"] for row in rows]),
        "first_word_ms": spread(first_word),
        "source": dict(Counter(row["source"] for row in rows)),
        "attempts_died_on": dict(Counter(a["died_on"] or "clean" for row in rows for a in row["attempts"])),
        "lines_with_new_words": sum(1 for row in rows if row["new_words"]),
        "turns_per_second": round(len(rows) / seconds, 2),
        "model_lines_per_second": round(sum(1 for row in rows if row["source"] != "backup") / seconds, 2),
        "full_replies_per_second": round(sum(1 for row in rows if row["source"] == "race") / seconds, 2),
        "hear_ms": spread([row["hear_ms"] for row in all_rows if "hear_ms" in row and "hear_error" not in row]),
        "asr_ms": spread([row["asr_ms"] for row in all_rows if "asr_ms" in row]),
        "hear_errors": dict(Counter(str(row["hear_error"]) for row in all_rows if "hear_error" in row)),
        "turns_told_busy": sum(1 for row in all_rows if row.get("retries")),
        "busy_retries": sum(row.get("retries", 0) for row in all_rows),
        "server": {
            "prompt_tokens": int(used["vllm:prompt_tokens_total"]),
            "generated_tokens": int(used["vllm:generation_tokens_total"]),
            "generated_tokens_per_second": round(used["vllm:generation_tokens_total"] / seconds, 1),
            "prefix_cache_hit_rate": round(used["vllm:prefix_cache_hits_total"] / queries, 3) if queries else None,
            "preemptions": int(used["vllm:num_preemptions_total"]),
        },
    }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["replay", "load"])
    parser.add_argument("--learners", type=int, default=8, help="load: learners talking at the same moment")
    parser.add_argument("--seconds", type=float, default=60, help="load: how long to keep them talking")
    parser.add_argument("--think", type=float, default=0, help="load: average pause after each reply, seconds")
    parser.add_argument("--unique-words", action="store_true",
                        help="load: each learner has their own word list (level list + 5 extra words), as real users "
                             "do, so prompts differ and the prefix cache is not flattered by two shared lists")
    parser.add_argument("--hear", type=Path, help="load/replay: a folder of clips (bench/speak_clips.py); each learner "
                        "line is first spoken: an English clip to /learners/{id}/hear, timed, then the line to /talk")
    parser.add_argument("--stagger", action="store_true", help="load with --think: each learner starts after a random "
                        "0-1.5x think pause, so they do not all send their first line at the same instant")
    parser.add_argument("--settings", default="", help="a test copy only (SCENE_TEST_KNOBS=1): JSON for POST "
                        "/test-settings before the run, e.g. '{\"attempts\": 1, \"constrain\": true, \"max_turns\": 24}'")
    args = parser.parse_args()
    clips = ([path.read_bytes() for path in sorted(args.hear.glob("en-*.wav"))] if args.hear else None)
    talks = json.loads((HERE / "talks.json").read_text(encoding="utf-8"))["talks"]
    learners = json.loads((HERE / "learners.json").read_text(encoding="utf-8"))

    headers = {"Authorization": f"Bearer {os.environ['SCENE_API_TOKEN']}"}
    async with httpx.AsyncClient(base_url=os.environ["SCENE_API_URL"].rstrip("/"), headers=headers,
                                 follow_redirects=True, timeout=httpx.Timeout(30, connect=900),
                                 limits=httpx.Limits(max_connections=512, max_keepalive_connections=512)) as http:
        # Wake the server (a cold start is measured separately), create the two learners, warm the prefix cache.
        (await http.get("/health", timeout=900)).raise_for_status()      # a cold start answers only when ready
        applied = None
        if args.settings:
            answer = await http.post("/test-settings", json=json.loads(args.settings))
            answer.raise_for_status()
            applied = answer.json()
        for level, entries in learners.items():
            (await http.post("/learners", json={"learner_id": f"bench-{level}"}, timeout=900)).raise_for_status()
            (await http.post(f"/learners/bench-{level}/entries", json={"entries": entries}, timeout=900)).raise_for_status()
        await play_talk(http, f"bench-{talks[0]['level']}", talks[0])

        before = await read_counters(http)
        started = time.monotonic()
        rows: list[dict] = []
        if args.mode == "replay":
            for talk in talks:
                rows += await play_talk(http, f"bench-{talk['level']}", talk, clips=clips)
        else:
            stop_at = started + args.seconds

            def learner_id(level: str, number: int) -> str:
                return f"bench-{level}-{number}" if args.unique_words else f"bench-{level}"

            if args.unique_words:                # set up before the clock starts, so setup is not measured
                async def own_words(level: str, number: int) -> None:
                    extra = random.Random(number).sample(EXTRA_WORDS, 5)
                    (await http.post("/learners", json={"learner_id": learner_id(level, number)}, timeout=900)).raise_for_status()
                    (await http.post(f"/learners/{learner_id(level, number)}/entries",
                                     json={"entries": learners[level] + extra}, timeout=900)).raise_for_status()
                await asyncio.gather(*(own_words(level, number) for level in learners for number in range(args.learners)))
                started = time.monotonic()
                stop_at = started + args.seconds

            async def learner(number: int) -> None:
                index = number
                if args.stagger:         # arrive spread out, as real learners do, not all in the same instant
                    await asyncio.sleep(random.random() * args.think * 1.5)
                while time.monotonic() < stop_at:
                    talk = talks[index % len(talks)]
                    rows.extend(await play_talk(http, learner_id(talk["level"], number), talk, args.think, clips))
                    index += args.learners

            await asyncio.gather(*(learner(number) for number in range(args.learners)))
        seconds = time.monotonic() - started
        after = await read_counters(http)

    learner_count = 1
    if args.mode == "load":
        learner_count = args.learners
    summary = summarise(rows, seconds, before, after)
    summary.update({"mode": args.mode, "learners": learner_count, "seconds": round(seconds, 1), "think": args.think,
                    "hear": bool(clips), "unique_words": args.unique_words, "stagger": args.stagger, "applied_settings": applied})
    out = HERE / "results" / f"{args.mode}-{learner_count}-{int(time.time())}.jsonl"
    out.parent.mkdir(exist_ok=True)
    with out.open("w", encoding="utf-8") as file:
        file.write(json.dumps({"summary": summary}) + "\n")
        for row in rows:
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(json.dumps(summary, indent=1))
    print("written:", out.name)


if __name__ == "__main__":
    asyncio.run(main())
