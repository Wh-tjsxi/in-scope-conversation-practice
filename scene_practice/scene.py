"""
scene.py - a practice scene as data (scenes/<id>.json), validated when it is loaded.

Everything scene-specific lives in the file: who the partner is, the phrases this scene may use, the facts the
partner must give when asked, how a goodbye and a handover are worded, and the backup lines for each stage. A new
scene is a new file, never new code.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

_SCENE_ID = re.compile(r"[a-z0-9_]{1,40}")
BACKUP_STAGES = ("after_goodbye", "after_question", "before_handover", "otherwise")
LANGUAGES = ("en", "zh")       # the language the partner speaks; the learner is learning it
TEACH_SLOT = "___"             # where the lesson word goes in a teach frame


@dataclass(frozen=True)
class Fact:
    when: str      # the learner says this ("how much") ...
    say: str       # ... so the partner's line must contain this ("three dollars")


@dataclass(frozen=True)
class Scene:
    id: str
    language: str                # "en" or "zh"
    place: str
    partner: str
    partner_name: str
    situation: str
    max_words: int
    max_new_words: int           # at most this many words outside the learner's dictionary in a line ...
    max_new_percent: int         # ... and at most this share of the line's words (0-100)
    scene_words: tuple[str, ...]
    facts: tuple[Fact, ...]
    goodbye_phrases: tuple[str, ...]
    handover_phrases: tuple[str, ...]
    item_words: tuple[str, ...]
    backup_lines: dict[str, tuple[str, ...]]
    style_examples: tuple[str, ...]
    # Optional: ways a partner here offers or asks about a thing, "___" standing for one lesson word ("Would you like
    # one ___?"). Shown to the attempts that teach (race.py). Each must stay within the allowance with only the scene's
    # own words around the lesson word (tests/test_teach.py), so it fits every learner.
    teach_frames: tuple[str, ...] = ()


def load_scene(folder: Path, scene_id: str) -> Scene:
    """Reads scenes/<scene_id>.json. Raises FileNotFoundError for an unknown id and ValueError for a bad file."""
    if _SCENE_ID.fullmatch(scene_id) is None:
        raise FileNotFoundError(scene_id)
    path = folder / f"{scene_id}.json"
    if not path.is_file():
        raise FileNotFoundError(scene_id)
    raw = json.loads(path.read_text(encoding="utf-8"))
    try:
        scene = Scene(
            id=scene_id,
            language=raw.get("language", "en"),
            place=_text(raw, "place"),
            partner=_text(raw, "partner"),
            partner_name=_text(raw, "partner_name"),
            situation=_text(raw, "situation"),
            max_words=_count(raw, "max_words", 1, 30),
            max_new_words=_count(raw, "max_new_words", 0, 5),
            max_new_percent=_count(raw, "max_new_percent", 0, 100),
            scene_words=_texts(raw, "scene_words"),
            facts=tuple(Fact(_text(f, "when"), _text(f, "say")) for f in raw.get("facts", [])),
            goodbye_phrases=_texts(raw, "goodbye_phrases"),
            handover_phrases=_texts(raw, "handover_phrases"),
            item_words=_texts(raw, "item_words"),
            backup_lines={stage: _texts(raw["backup_lines"], stage) for stage in BACKUP_STAGES},
            style_examples=_texts(raw, "style_examples"),
            teach_frames=_texts(raw, "teach_frames") if "teach_frames" in raw else (),
        )
    except (KeyError, TypeError) as problem:
        raise ValueError(f"scene {scene_id}: missing or wrong field {problem}") from None
    if scene.language not in LANGUAGES:
        raise ValueError(f"scene {scene_id}: language must be one of {LANGUAGES}")
    for stage in BACKUP_STAGES:
        if not scene.backup_lines[stage]:
            raise ValueError(f"scene {scene_id}: backup_lines.{stage} is empty")
    for frame in scene.teach_frames:
        if frame.count(TEACH_SLOT) != 1:
            raise ValueError(f"scene {scene_id}: each teach frame holds {TEACH_SLOT} once")
    return scene


def _text(raw: dict, key: str) -> str:
    value = raw[key]
    if not isinstance(value, str) or not value.strip():
        raise TypeError(key)
    return value


def _texts(raw: dict, key: str) -> tuple[str, ...]:
    values = raw[key]
    if not isinstance(values, list):
        raise TypeError(key)
    for value in values:
        if not isinstance(value, str) or not value.strip():
            raise TypeError(key)
    return tuple(values)


def _count(raw: dict, key: str, low: int, high: int) -> int:
    value = raw[key]
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise TypeError(f"{key} must be a whole number from {low} to {high}")
    return value
