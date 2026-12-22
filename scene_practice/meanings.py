"""
meanings.py - a short meaning for a word, in the learner's own language: meaning(word, from_language, to_language).

Only a dictionary look-up, no model: /talk adds one for each new word and lesson word in the partner's line
(app.py partner_turn), so the page can label them.

  zh -> en: CC-CEDICT (CC BY-SA 4.0), as "pinyin · gloss":  meaning("纸巾", "zh", "en") == "zhǐ jīn · paper towel; napkin"
  en -> zh: ECDICT (MIT):                                    meaning("napkin", "en", "zh") == "餐巾; 餐巾纸; 尿布"

The tables are small derived files (data/meanings/, made by data/meanings/build.py; sources and licenses in NOTICE).
A meaning is at most MAX_CHARACTERS long. A Chinese word the dictionary does not list ("一杯") is put together from
its characters ("yī bēi · one + cup"), only when every character is listed. None when nothing is found.
SCENE_MEANINGS_DIR moves the tables (the deployment copies them next to the app).
"""

import gzip
import os
import warnings
from functools import cache
from pathlib import Path

MAX_CHARACTERS = 40
TABLES = {("zh", "en"): "zh-en.tsv.gz", ("en", "zh"): "en-zh.tsv.gz"}
# The learner's own language for a scene's language: the other side of the page's language pair (PAIRS in index.html).
NATIVE = {"en": "zh", "zh": "en"}
_SEPARATOR = " · "


def _directory() -> Path:
    default = Path(__file__).resolve().parent.parent / "data" / "meanings"
    return Path(os.environ.get("SCENE_MEANINGS_DIR") or default)


@cache
def _table(from_language: str, to_language: str) -> dict[str, tuple[str, ...]]:
    """word -> its fields after the word (zh: pinyin, gloss; en: gloss). Read once, on first use (~0.3 s).
    A missing or broken table gives no meanings (and one warning), never a failed turn."""
    path = _directory() / TABLES[(from_language, to_language)]
    try:
        with gzip.open(path, "rt", encoding="utf-8") as lines:
            return {word: tuple(rest) for word, *rest in (line.rstrip("\n").split("\t") for line in lines) if rest}
    except (OSError, EOFError, UnicodeDecodeError) as problem:
        warnings.warn(f"no meanings from {path}: {problem}", stacklevel=2)
        return {}


def _fit(text: str) -> str:
    return text if len(text) <= MAX_CHARACTERS else text[:MAX_CHARACTERS - 1].rstrip("; ") + "…"


def meaning(word: str, from_language: str, to_language: str) -> str | None:
    """A short meaning of `word` (one plain word, as words.plain_words gives it) in `to_language`, or None."""
    if (from_language, to_language) not in TABLES or not word:
        return None
    table = _table(from_language, to_language)
    key = word.strip().lower().replace("\u2019", "'")
    if from_language == "en":
        found = table.get(key) or table.get(key.strip("'"))
        return _fit(found[0]) if found else None
    if key in table:
        pinyin, gloss = table[key]
        return _fit(pinyin + _SEPARATOR + gloss)
    parts = [table.get(character) for character in key]
    if len(key) < 2 or not all(parts):
        return None
    pinyin = " ".join(part[0] for part in parts)
    gloss = " + ".join(part[1].split("; ")[0] for part in parts)
    return _fit(pinyin + _SEPARATOR + gloss)


def warm() -> None:
    """Reads both tables now (at server start), not inside the first learner's turn."""
    for pair in TABLES:
        _table(*pair)


def meanings_for(words: list[str], scene_language: str) -> dict[str, str]:
    """{word: meaning} for the words that have one, in the learner's own language (NATIVE of the scene's language)."""
    to_language = NATIVE.get(scene_language, "")
    found = {}
    for word in dict.fromkeys(words):
        text = meaning(word, scene_language, to_language)
        if text:
            found[word] = text
    return found
