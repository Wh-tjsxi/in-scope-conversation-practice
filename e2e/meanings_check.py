"""
meanings_check.py - real partner lines for learners who know few words, so new words actually appear: does every new
word (and lesson word) come with a meaning, and does every line keep to the allowance (scope_check.py, the project's
own scope code)?

    .venv/bin/python e2e/meanings_check.py [--site http://127.0.0.1:8080] [--out DIR] [--conversations 4]

Talks through the local site (web/dev_server.py adds the token), like the page. Per language: half of the learners know
only greetings (the scene's own words are always allowed), half also have a lesson (POST /material). Each conversation
is the opening line, five learner lines and a goodbye: 7 partner lines, so 4 conversations give 28 per language.
Writes meanings-check-<time>.json (every line, its words, meanings and verdict) and prints the totals.
"""

import argparse
import asyncio
import json
import time
from pathlib import Path

import httpx

from scope_check import judge

LEARNERS = {   # (scene, greetings the learner knows, lesson text or None, what the learner says)
    "en": ("coffee", ["hi", "hello", "bye"],
           "Lesson 4: At the café. Vocabulary: napkin, receipt, straw, spoon, croissant. "
           "Can I have a napkin, please? Here is your receipt. Would you like a croissant?",
           ["Hi!", "I want a coffee, please.", "Some milk, please.", "How much is it?", "Thank you!", "Bye!"]),
    "zh": ("coffee_zh", ["你好", "再见"],
           "第四课：在咖啡店。生词：纸巾、收据、吸管、勺子、蛋糕。请给我一张纸巾。这是你的收据。你要不要蛋糕？",
           ["你好！", "我要一杯咖啡。", "一点牛奶。", "多少钱？", "谢谢！", "再见！"]),
}


async def call(http: httpx.AsyncClient, method: str, path: str, body: dict | None = None) -> dict:
    for attempt in range(8):                 # 429 (busy) and a 502 while the GPU wakes: wait and retry, as the page does
        answer = await http.request(method, f"/api{path}", json=body)
        if answer.status_code not in (429, 502, 503):
            answer.raise_for_status()
            return answer.json()
        await asyncio.sleep(1 + attempt)
    answer.raise_for_status()
    return {}


async def conversation(http: httpx.AsyncClient, language: str, number: int, stamp: str) -> list[dict]:
    scene_id, greetings, lesson, says = LEARNERS[language]
    with_lesson = number % 2 == 1
    learner = f"words-{stamp}-{language}{number}"
    await call(http, "POST", "/learners", {"learner_id": learner})
    await call(http, "POST", f"/learners/{learner}/entries", {"entries": greetings})
    if with_lesson:
        await call(http, "POST", f"/learners/{learner}/material", {"text": lesson, "scene_id": scene_id})
    talk, lines = [], []
    for said in [None, *says]:
        if said:
            talk.append({"who": "learner", "text": said})
        entries = (await call(http, "GET", f"/learners/{learner}/entries"))["entries"]
        turn = await call(http, "POST", "/talk", {"learner_id": learner, "scene_id": scene_id, "conversation": talk})
        verdict = judge({"scene_id": scene_id, "entries": entries, "conversation": talk, "line": turn["line"],
                         "reported_new_words": turn["new_words"]})
        labelled = list(dict.fromkeys(turn["new_words"] + turn.get("target_words", [])))
        lines.append({"language": language, "learner": learner, "with_lesson": with_lesson, "after": said,
                      "line": turn["line"], "source": turn["source"], "new_words": turn["new_words"],
                      "target_words": turn.get("target_words", []), "meanings": turn.get("meanings", {}),
                      "labels": len(labelled), "labels_without_meaning": [w for w in labelled
                                                                          if not turn.get("meanings", {}).get(w)],
                      "within_allowance": verdict["within_allowance"], "matches_server": verdict["matches_server"],
                      "outside_scope": verdict["outside_scope"], "allowed": verdict["allowed"]})
        talk.append({"who": "partner", "text": turn["line"]})
    return lines


def totals(lines: list[dict]) -> dict:
    return {"partner_lines": len(lines),
            "lines_with_labelled_words": sum(1 for x in lines if x["labels"]),
            "labels": sum(x["labels"] for x in lines),
            "labels_with_meaning": sum(x["labels"] - len(x["labels_without_meaning"]) for x in lines),
            "lesson_word_labels": sum(len(x["target_words"]) for x in lines),
            "lines_within_allowance": sum(1 for x in lines if x["within_allowance"]),
            "server_and_checker_agree": sum(1 for x in lines if x["matches_server"]),
            "backup_lines": sum(1 for x in lines if x["source"] == "backup"),
            "words_without_meaning": sorted({w for x in lines for w in x["labels_without_meaning"]})}


async def main(site: str, out: Path, conversations: int) -> None:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    async with httpx.AsyncClient(base_url=site, timeout=900) as http:
        jobs = [conversation(http, language, number, stamp) for language in LEARNERS for number in range(conversations)]
        lines = [line for one in await asyncio.gather(*jobs) for line in one]
    report = {"stamp": stamp, "site": site,
              "totals": {language: totals([x for x in lines if x["language"] == language]) for language in LEARNERS},
              "lines": lines}
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"meanings-check-{stamp}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report["totals"], ensure_ascii=False, indent=1))
    print(f"lines: {path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--site", default="http://127.0.0.1:8080")
    parser.add_argument("--out", type=Path, default=Path("e2e-out"))
    parser.add_argument("--conversations", type=int, default=4)
    arguments = parser.parse_args()
    asyncio.run(main(arguments.site, arguments.out, arguments.conversations))
