"""
dashboard_data.py - one table of every saved cloud load/replay run, read from each file's summary row and its turns.

    python bench/dashboard_data.py --out ../inference-side-project/proofs/load

Limit (SCENE_MAX_TURNS) and --unique-words are not stored in result files. Rows do not carry learner ids either, so
they cannot be inferred from them: they come from <out>/run-notes.json ({"<file name>": {"limit": 20,
"unique_words": true, "test_machine": "us-east"}}) when a run was noted there, and are null otherwise.
"""

import argparse
import json
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROMPT_FIX_FROM = 1797910337            # first run with the prompt-order fix (race.py) and the Modal Dict, 2026-12-22
L4_DOLLARS_PER_HOUR = 0.74


def row_for(path: Path, notes: dict) -> dict:
    lines = path.read_text(encoding="utf-8").splitlines()
    summary = json.loads(lines[0])["summary"]
    turns = [json.loads(line) for line in lines[1:]]
    served = [turn for turn in turns if "error" not in turn]
    seconds = summary["seconds"]
    full = summary["source"].get("race", 0)
    full_per_second = summary.get("full_replies_per_second") or round(full / seconds, 2)
    stamp = int(path.stem.rsplit("-", 1)[-1])
    server = summary["server"]
    hit = server.get("prefix_cache_hit_rate")
    first_word = summary.get("first_word_ms", {})
    note = notes.get(path.name, {})
    regions = Counter(turn["server_where"].get("MODAL_REGION") for turn in served if "server_where" in turn)
    return {
        "file": path.name, "mode": summary["mode"], "learners": summary["learners"], "think": summary.get("think"),
        "unique_words": note.get("unique_words"), "limit": note.get("limit"),
        "server_region": dict(regions) or None, "test_machine_region": note.get("test_machine"),
        "settings_from": note.get("from"),
        "prompt_fix": stamp >= PROMPT_FIX_FROM,
        "seconds": seconds, "turns": summary["turns"],
        "full_share": round(full / summary["turns"], 3) if summary["turns"] else None,
        "source": summary["source"],
        "full_per_second": full_per_second, "turns_per_second": summary["turns_per_second"],
        "client_ms": summary.get("client_ms"), "retry_wait_ms": summary.get("retry_wait_ms"),
        "last_try_ms": summary.get("last_try_ms"),
        "race_ms": summary.get("server_turn_ms") or summary.get("turn_ms"),
        "first_word_ms": first_word,
        "prefix_cache_hit_rate": hit,
        "prompt_tokens": server.get("prompt_tokens"),
        "fresh_prompt_tokens": round(server["prompt_tokens"] * (1 - hit)) if hit is not None else None,
        "generated_tokens_per_second": server.get("generated_tokens_per_second"),
        "errors": summary.get("errors", {}), "error_rate": summary.get("error_rate"),
        "turns_told_busy": summary.get("turns_told_busy"),
        # One L4 for the run's length; a run on 2 GPUs would cost up to twice this.
        "dollars_per_1000_full_replies": round(L4_DOLLARS_PER_HOUR / 3600 / full_per_second * 1000, 4)
        if full_per_second else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    notes_file = args.out / "run-notes.json"
    notes = json.loads(notes_file.read_text(encoding="utf-8")) if notes_file.exists() else {}
    files = sorted((HERE / "results").glob("cloud-load-*.jsonl")) + sorted((HERE / "results").glob("cloud-replay-*.jsonl"))
    runs = [row_for(path, notes) for path in files]
    runs.sort(key=lambda run: int(run["file"].rsplit("-", 1)[-1].split(".")[0]))
    data = {
        "comparable": "Runs with prompt_fix=true share the code era (prompt-order fix + Modal Dict, 2026-12-22). Among "
                      "them, compare only runs with the same learners, think, unique_words and limit.",
        "cost_basis": f"${L4_DOLLARS_PER_HOUR}/h per L4, one GPU for the run's length",
        "runs": runs,
    }
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "dashboard-data.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    for run in runs:
        print(run["file"], run["learners"], run["limit"], run["full_share"], run["full_per_second"],
              (run["client_ms"] or {}).get("p95"), run["prompt_fix"])


if __name__ == "__main__":
    main()
