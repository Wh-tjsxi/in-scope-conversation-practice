"""
hear_latency.py - how fast and how well the learner's spoken line becomes text (POST /learners/{id}/hear on the scene
API), one clip at a time, warm, measured from this computer.

    SCENE_API_URL=https://… .venv/bin/python bench/hear_latency.py <clips dir> [--rounds 2] [--out file.json]

Clips: bench/speak_clips.py. The token comes from .env via web/dev_server._token_from_env and is never printed.
Per language: client_ms (send -> text back, what the page waits), asr_ms (the speech model alone, from the API),
exact (transcript equals the line, ignoring case, spaces and punctuation) and cer (character error rate).
"""

import argparse
import json
import os
import re
import statistics
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from web.dev_server import _token_from_env  # noqa: E402


def plain(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower())


def cer(truth: str, heard: str) -> float:
    a, b = plain(truth), plain(heard)
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        previous, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (x != y))
    return row[len(b)] / max(1, len(a))


def pct(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("clips", type=Path)
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    clips = json.loads((args.clips / "clips.json").read_text(encoding="utf-8"))
    url = os.environ["SCENE_API_URL"].rstrip("/")
    rows = []
    with httpx.Client(base_url=url, headers={"Authorization": f"Bearer {_token_from_env()}"}, timeout=900,
                      follow_redirects=True) as http:
        http.get("/health").raise_for_status()
        for _ in range(100):                     # speech recognition starts a little after the chat (deploy/modal_vllm.py)
            warm = http.post("/learners/bench-hear/hear", params={"language": "en"},
                             content=(args.clips / clips[0]["file"]).read_bytes(), headers={"Content-Type": "audio/wav"})
            if warm.status_code == 200:
                break
            time.sleep(3)
        warm.raise_for_status()
        for round_number in range(args.rounds):
            for clip in clips:
                body = (args.clips / clip["file"]).read_bytes()
                sent = time.monotonic()
                answer = http.post("/learners/bench-hear/hear", params={"language": clip["language"]}, content=body,
                                   headers={"Content-Type": "audio/wav"})
                client_ms = (time.monotonic() - sent) * 1000
                answer.raise_for_status()
                data = answer.json()
                rows.append({"round": round_number, **clip, "heard": data["text"], "client_ms": round(client_ms),
                             "asr_ms": data["asr_ms"], "api_ms": data["api_ms"], "exact": plain(data["text"]) == plain(clip["text"]),
                             "cer": round(cer(clip["text"], data["text"]), 3)})
                print(f'{clip["file"]} {client_ms:6.0f} ms (asr {data["asr_ms"]} ms)  {data["text"]}', flush=True)
    summary = {}
    for language in ("en", "zh"):
        mine = [row for row in rows if row["language"] == language]
        summary[language] = {
            "n": len(mine), "clip_seconds": [min(r["seconds"] for r in mine), max(r["seconds"] for r in mine)],
            "client_ms": {"p50": pct([r["client_ms"] for r in mine], 0.5), "p90": pct([r["client_ms"] for r in mine], 0.9)},
            "asr_ms": {"p50": pct([r["asr_ms"] for r in mine], 0.5), "p90": pct([r["asr_ms"] for r in mine], 0.9)},
            "exact_share": round(sum(r["exact"] for r in mine) / len(mine), 3),
            "mean_cer": round(statistics.mean(r["cer"] for r in mine), 3)}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    if args.out:
        args.out.write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
