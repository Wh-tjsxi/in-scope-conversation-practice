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
import re
import time
from collections import Counter
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
COUNTERS = ("vllm:prompt_tokens_total", "vllm:generation_tokens_total", "vllm:prefix_cache_queries_total",
            "vllm:prefix_cache_hits_total", "vllm:num_preemptions_total")


async def play_talk(http: httpx.AsyncClient, learner_id: str, talk: dict) -> list[dict]:
    """The partner opens, then answers each of the learner's three lines: 4 timed turns."""
    conversation, rows = [], []
    for learner_line in [None] + talk["lines"]:
        if learner_line is not None:
            conversation.append({"who": "learner", "text": learner_line})
        sent = time.monotonic()
        answer = await http.post("/talk", json={"learner_id": learner_id, "scene_id": "coffee",
                                                "conversation": conversation})
        if answer.status_code != 200:
            # A load test counts failures instead of stopping at the first one; this talk ends here.
            rows.append({"talk": talk["name"], "level": talk["level"], "learner_said": learner_line or "",
                         "error": answer.status_code, "client_ms": int((time.monotonic() - sent) * 1000)})
            return rows
        turn = answer.json()
        turn["client_ms"] = int((time.monotonic() - sent) * 1000)        # what the learner's app waited
        conversation = conversation + [{"who": "partner", "text": turn["line"]}]
        rows.append({"talk": talk["name"], "level": talk["level"], "learner_said": learner_line or "", **turn})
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
        "server_turn_ms": spread([row["turn_ms"] for row in rows]),
        "first_word_ms": spread(first_word),
        "source": dict(Counter(row["source"] for row in rows)),
        "attempts_died_on": dict(Counter(a["died_on"] or "clean" for row in rows for a in row["attempts"])),
        "lines_with_new_words": sum(1 for row in rows if row["new_words"]),
        "turns_per_second": round(len(rows) / seconds, 2),
        "model_lines_per_second": round(sum(1 for row in rows if row["source"] != "backup") / seconds, 2),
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
    args = parser.parse_args()
    talks = json.loads((HERE / "talks.json").read_text(encoding="utf-8"))["talks"]
    learners = json.loads((HERE / "learners.json").read_text(encoding="utf-8"))

    headers = {"Authorization": f"Bearer {os.environ['SCENE_API_TOKEN']}"}
    async with httpx.AsyncClient(base_url=os.environ["SCENE_API_URL"].rstrip("/"), headers=headers,
                                 follow_redirects=True, timeout=httpx.Timeout(30, connect=900),
                                 limits=httpx.Limits(max_connections=512, max_keepalive_connections=512)) as http:
        # Wake the server (a cold start is measured separately), create the two learners, warm the prefix cache.
        (await http.get("/health", timeout=900)).raise_for_status()      # a cold start answers only when ready
        for level, entries in learners.items():
            (await http.post("/learners", json={"learner_id": f"bench-{level}"})).raise_for_status()
            (await http.post(f"/learners/bench-{level}/entries", json={"entries": entries})).raise_for_status()
        await play_talk(http, f"bench-{talks[0]['level']}", talks[0])

        before = await read_counters(http)
        started = time.monotonic()
        rows: list[dict] = []
        if args.mode == "replay":
            for talk in talks:
                rows += await play_talk(http, f"bench-{talk['level']}", talk)
        else:
            stop_at = started + args.seconds

            async def learner(number: int) -> None:
                index = number
                while time.monotonic() < stop_at:
                    talk = talks[index % len(talks)]
                    rows.extend(await play_talk(http, f"bench-{talk['level']}", talk))
                    index += args.learners

            await asyncio.gather(*(learner(number) for number in range(args.learners)))
        seconds = time.monotonic() - started
        after = await read_counters(http)

    learner_count = 1
    if args.mode == "load":
        learner_count = args.learners
    summary = summarise(rows, seconds, before, after)
    summary.update({"mode": args.mode, "learners": learner_count, "seconds": round(seconds, 1)})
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
