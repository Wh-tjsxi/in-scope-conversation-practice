"""
scope_check.py - judges one partner line with the project's own scope code (scene_practice), not by eye.

Input (a JSON file named on the command line):
  {"scene_id": "coffee_zh", "entries": [...the learner's words when the line was asked for...],
   "conversation": [...what the page sent to /talk...], "line": "...", "reported_new_words": [...]}
Output (one JSON line): the words outside the scope, the allowance, and whether the line keeps to it.

The scope is built exactly as scene_practice/app.py partner_turn builds it: the learner's entries, the scene's words
and what the learner just said. The allowance is race.py's: at most max_new_words (0 after a goodbye) and at most
max_new_percent of the line's words, rounded down.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scene_practice.rules import stage_of  # noqa: E402
from scene_practice.scene import load_scene  # noqa: E402
from scene_practice.words import make_scope, new_words, plain_words  # noqa: E402


def judge(case: dict) -> dict:
    scene = load_scene(ROOT / "scenes", case["scene_id"])
    stage = stage_of(scene, case["conversation"])
    scope = make_scope(set(case["entries"]) | set(scene.scene_words) | set(plain_words(stage.learner_line)))
    words = plain_words(case["line"])
    outside = new_words(words, scope, 10_000, finished=True) or []
    limit = 0 if stage.learner_goodbye else scene.max_new_words
    allowed = min(limit, scene.max_new_percent * len(words) // 100)
    reported = case["reported_new_words"]
    return {
        "words": words,
        "outside_scope": outside,
        "allowed": allowed,
        "after_goodbye": stage.learner_goodbye,
        "within_allowance": len(outside) <= allowed,
        "matches_server": sorted(outside) == sorted(reported),
    }


if __name__ == "__main__":
    print(json.dumps(judge(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))), ensure_ascii=False))
