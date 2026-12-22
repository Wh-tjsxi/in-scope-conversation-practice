"""
audit_scope.py - re-checks every served partner line in saved bench results against the learner's scope, offline.

Uses the server's own code: the scope is built as in app.partner_turn (learner's entries + scene words + the learner's
own line), the allowance is race._few_enough (max_new_words AND max_new_percent, whole numbers) with the limit set to 0
after the learner said goodbye, exactly as race.race does.

Rows do not record which learner spoke. A --unique-words run gave each learner 5 extra words from run.EXTRA_WORDS, so
every line is checked twice: against the level list alone ("strict") and against the level list + all EXTRA_WORDS
("lenient"). A violation is a line that fails the lenient check (it fails for every possible learner).

    python bench/audit_scope.py --out ../inference-side-project/proofs/load
"""

import argparse
import json
import random
import re
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

from run import EXTRA_WORDS                                       # noqa: E402
from scene_practice.race import _few_enough                       # noqa: E402
from scene_practice.rules import stage_of                         # noqa: E402
from scene_practice.scene import load_scene                       # noqa: E402
from scene_practice.words import make_scope, new_words, plain_words  # noqa: E402

# scene_words added to scenes/coffee.json on 2026-12-22 (23:10 local). Runs deployed before that did not have them, so
# they count as scene words only for result files stamped at or after --new-scene-words-from.
ADDED_SCENE_WORDS = ("okay", "great", "sorry", "your", "take your time", "bye", "goodbye", "see you")


def check(line: str, learner_said: str, entries: set[str], scene) -> dict:
    """The server's own verdict on one served line for a learner with these entries."""
    conversation = [{"who": "learner", "text": learner_said}] if learner_said else []
    stage = stage_of(scene, conversation)
    scope = make_scope(entries | set(scene.scene_words) | set(plain_words(stage.learner_line)))
    limit = 0 if stage.learner_goodbye else scene.max_new_words
    found = new_words(plain_words(line), scope, 1_000, finished=True) or []
    return {"new": found, "limit": limit, "ok": _few_enough(line, scope, limit, scene) is not None,
            "words": len(plain_words(line))}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--new-scene-words-from", type=int, default=10**12,
                        help="first result-file stamp whose run was deployed with ADDED_SCENE_WORDS")
    parser.add_argument("--glob", default="**/*.jsonl", help="which result files under bench/results (e.g. 'capacity/*')")
    args = parser.parse_args()
    current = load_scene(HERE.parent / "scenes", "coffee")
    before = replace(current, scene_words=tuple(w for w in current.scene_words if w not in ADDED_SCENE_WORDS))
    learners = {level: set(entries) for level, entries in
                json.loads((HERE / "learners.json").read_text(encoding="utf-8")).items()}
    files = sorted(p for p in (HERE / "results").glob(args.glob) if p.suffix == ".jsonl" and not p.name.startswith("tts-"))

    by_source = Counter()
    report = {"scene": {"max_new_words": current.max_new_words, "max_new_percent": current.max_new_percent,
                        "added_scene_words": list(ADDED_SCENE_WORDS),
                        "added_scene_words_from_stamp": args.new_scene_words_from},
              "files": [], "violations": [], "explained_by_extra_words": [], "with_new_words": []}
    totals = Counter()
    for path in files:
        stamp = path.stem.rsplit("-", 1)[-1]          # no stamp (a named file, e.g. capacity/*): today's scene
        scene = current if not stamp.isdigit() or int(stamp) >= args.new_scene_words_from else before
        counts = Counter()
        for number, text in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            row = json.loads(text)
            if "summary" in row or "error" in row or "line" not in row:
                continue
            source = row.get("source", "?")
            base = {line.lower().replace("\u2019", "'") for line in learners[row["level"]]}
            own = re.fullmatch(r"bench-[a-z]+-(\d+)", row.get("learner_id", ""))
            if own:                 # rows that name their learner: that learner's exact list (bench/run.py own_words)
                base |= set(random.Random(int(own.group(1))).sample(EXTRA_WORDS, 5))
            strict = check(row["line"], row.get("learner_said", ""), base, scene)
            lenient = strict if own else check(row["line"], row.get("learner_said", ""), base | set(EXTRA_WORDS), scene)
            where = {"file": str(path.relative_to(HERE.parent)), "row": number, "source": source,
                     "level": row["level"], "learner_said": row.get("learner_said", ""), "line": row["line"]}
            counts[f"{source}:checked"] += 1
            by_source[f"{source}:checked"] += 1
            if strict["new"]:
                counts["with_new_words"] += 1
                report["with_new_words"].append({**where, "new": strict["new"], "limit": strict["limit"],
                                                 "words": strict["words"], "within_allowance": strict["ok"]})
            if not lenient["ok"]:
                counts[f"{source}:violations"] += 1
                by_source[f"{source}:violations"] += 1
                report["violations"].append({**where, "new": lenient["new"], "limit": lenient["limit"],
                                             "words": lenient["words"]})
            elif not strict["ok"]:
                counts["explained_by_extra_words"] += 1
                report["explained_by_extra_words"].append({**where, "new_vs_level_list": strict["new"]})
        report["files"].append({"file": str(path.relative_to(HERE.parent)), **counts})
        totals.update(counts)
    report["by_source"] = dict(by_source)
    report["totals"] = dict(totals)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "scope-audit.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"by_source": report["by_source"], "totals": report["totals"],
                      "violations": len(report["violations"])}, indent=1))


if __name__ == "__main__":
    main()
