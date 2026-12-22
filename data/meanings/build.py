"""
build.py - makes the two small meaning tables scene_practice/meanings.py reads, from two open dictionaries.

    python -I data/meanings/build.py <cedict_1_0_ts_utf-8_mdbg.txt.gz> <ecdict.csv>

Sources (licenses checked 2026-12-22, see NOTICE):
  zh -> en: CC-CEDICT, https://www.mdbg.net/chinese/dictionary?page=cc-cedict (release 2026-12-21, 125,610 entries),
            CC BY-SA 4.0. zh-en.tsv.gz is a derived work: it is shared under CC BY-SA 4.0 too.
  en -> zh: ECDICT, https://github.com/skywind3000/ECDICT at commit 39cfb9672c0906b63569e0453c2e6abfb9ab182a
            (ecdict.csv), MIT License.

Only words a partner line can produce are kept: scene_practice/words.py plain_words gives single English words
([a-z']+) and jieba's words or single Chinese characters, so phrases, proper nouns and hyphenated entries are left out.
Each gloss keeps the first senses only (at most MAX_GLOSS characters), so the files stay small.

Output (UTF-8, tab-separated, gzip, sorted, no timestamps so a rebuild gives the same bytes):
  zh-en.tsv.gz  word <TAB> pinyin with tone marks <TAB> English gloss
  en-zh.tsv.gz  word <TAB> Chinese gloss
"""

import csv
import gzip
import re
import sys
from pathlib import Path

import jieba
from wordfreq import zipf_frequency

HERE = Path(__file__).resolve().parent
MAX_GLOSS = 40
EN_ZIPF_MIN = 1.5            # English words the word lists see at least ~30 times per billion words, plus inflections
HAN_ONLY = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")
EN_WORD = re.compile(r"[a-z']+")

# ---------- CC-CEDICT ----------
_LINE = re.compile(r"^(\S+) (\S+) \[([^\]]*)\] /(.*)/$")
_REFERENCE = re.compile(r"(?:[^\s\[\]|/]+\|)?([^\s\[\]|/]+)\[[A-Za-z0-9: ,·]+\]")     # 嗎啡|吗啡[ma3 fei1] -> 吗啡
_NOT_A_MEANING = re.compile(r"^(CL:|variant of|old variant|unofficial variant|see |used in |surname |also pr\.|"
                            r"abbr\. for |Taiwan pr\.|erhua variant|archaic variant|Japanese variant)", re.I)
_MEASURE_WORD = re.compile(r"\s*\(CL:[^)]*\)")         # "spoon; ladle (CL:把[ba3])": the measure word, mid-sense
_RARE = re.compile(r"^\((bound form|literary|dialect|archaic|old|Tw|Cantonese|classical|onom\.|coll\.)\)", re.I)
_TONES = {"a": "āáǎà", "e": "ēéěè", "i": "īíǐì", "o": "ōóǒò", "u": "ūúǔù", "ü": "ǖǘǚǜ"}


def pinyin_marks(numbered: str) -> str:
    """'na2 tie3' -> 'ná tiě'; 'lu:4' -> 'lǜ'; tone 5 (neutral) has no mark."""
    out = []
    for syllable in numbered.split():
        syllable = syllable.replace("u:", "ü").replace("U:", "Ü")
        if not syllable[-1:].isdigit():
            out.append(syllable)
            continue
        tone, body = int(syllable[-1]), syllable[:-1]
        if tone in (1, 2, 3, 4):
            lower = body.lower()
            if "a" in lower:
                at = lower.index("a")
            elif "e" in lower:
                at = lower.index("e")
            elif "ou" in lower:
                at = lower.index("o")
            else:
                at = max((i for i, c in enumerate(lower) if c in "aeiouü"), default=-1)
            if at >= 0:
                marked = _TONES[lower[at]][tone - 1]
                body = body[:at] + (marked.upper() if body[at].isupper() else marked) + body[at + 1:]
        out.append(body)
    return " ".join(out)


def short_gloss(senses: list[str], limit: int = MAX_GLOSS, most: int = 2) -> str:
    """The first `most` senses joined with '; ', cut at a sense boundary to fit `limit` (a single too-long sense is
    cut at its last ';' or ',' that fits, else at the limit with '…')."""
    kept = []
    for sense in senses:
        sense = sense.strip()
        if not sense or sense in kept:
            continue
        candidate = "; ".join(kept + [sense])
        if len(candidate) <= limit:
            kept.append(sense)
        elif not kept:
            for mark in (";", ",", "；", "，"):
                cut = sense[:limit].rfind(mark)
                if cut > 0:
                    return sense[:cut].strip()
            return sense[:limit - 1].rstrip() + "…"
        if len(kept) == most or len(candidate) > limit:
            break
    return "; ".join(kept)


def cedict_rows(path: Path, words_we_need) -> dict[str, tuple[str, str]]:
    """simplified word -> (pinyin, gloss), the reading with the most everyday senses."""
    best: dict[str, tuple[int, int, str, str]] = {}
    with gzip.open(path, "rt", encoding="utf-8") as lines:
        for order, line in enumerate(lines):
            match = _LINE.match(line.strip())
            if not match:
                continue
            _, simplified, numbered, senses = match.groups()
            if not HAN_ONLY.fullmatch(simplified) or not words_we_need(simplified):
                continue
            if numbered[:1].isupper():          # proper nouns (Zhong1 'China', Huan2 'surname Huan')
                continue
            meaning = [_REFERENCE.sub(r"\1", _MEASURE_WORD.sub("", s)).strip() for s in senses.split("/")
                       if s and not _NOT_A_MEANING.match(s)]
            everyday = [s for s in meaning if not _RARE.match(s)]
            if not meaning:
                continue
            # the reading with more everyday senses; ties: the first in the file
            score = len(everyday)
            shown = [re.sub(r"^\((bound form)\)\s*", "", s) for s in (everyday or meaning)]
            gloss = short_gloss(shown)
            if gloss and (simplified not in best or score > best[simplified][0]):
                best[simplified] = (score, order, pinyin_marks(numbered), gloss)
    return {word: (row[2], row[3]) for word, row in best.items()}


# ---------- ECDICT ----------
_POS = re.compile(r"^(n|v|vt|vi|a|adj|adv|pron|prep|conj|int|interj|art|aux|num|abbr|pl|det|modal|link-v)\.\s*", re.I)
_DOMAIN = re.compile(r"^\[[^\]]+\]")                    # [网络] [医] [计] ... specialist or web senses: left out
_NOTE = re.compile(r"\(=[^)]*\)|（(等于|=)[^）]*）|（缩写）|^abbr\.\s*|缩写$")
_INFLECTION = re.compile(r"([a-z']*)\s*的(过去式|过去分词|现在分词|复数|第三人称单数|比较级|最高级|变形)")


def ecdict_senses(translation: str) -> list[str]:
    senses = []
    for line in translation.replace("\\r", "").replace("\\n", "\n").splitlines():
        line = _POS.sub("", line.strip())
        if not line or _DOMAIN.match(line):
            continue
        line = _NOTE.sub("", line)
        senses.extend(s.strip() for s in re.split(r"[,，;；]", line))
    return [s for s in senses if s and "字母" not in s]       # "第一个字母 A": the letter, not the word


def ecdict_rows(path: Path) -> dict[str, str]:
    """English word -> Chinese gloss. Inflected forms ('went', 'napkins') get their lemma's gloss, then the form."""
    csv.field_size_limit(10 ** 9)
    entries: dict[str, tuple[str, str]] = {}            # word -> (translation, exchange)
    with path.open(encoding="utf-8", newline="") as rows:
        for row in csv.DictReader(rows):
            word = row["word"].strip()
            lower = word.lower()                # a line is matched in lower case ("I'm" -> "i'm")
            if not EN_WORD.fullmatch(lower) or not row["translation"].strip():
                continue
            if lower not in entries or word == lower:       # the lower-case entry wins over "Will", "May"
                entries[lower] = (row["translation"], row["exchange"])
    glosses: dict[str, str] = {}
    for word, (translation, exchange) in entries.items():
        senses = ecdict_senses(translation)
        if not senses:
            continue
        gloss = short_gloss(senses, most=3)
        named = _INFLECTION.search(translation)         # "uphold的过去式" names its lemma
        lemma = (named.group(1) if named and named.group(1) else
                 dict(part.split(":", 1) for part in exchange.split("/") if ":" in part).get("0", ""))
        if lemma != word and lemma in entries and (named or not gloss):
            base = short_gloss(ecdict_senses(entries[lemma][0]), limit=MAX_GLOSS - len(lemma) - 2, most=2)
            if base:
                gloss = f"{base}（{lemma}）"
        if gloss:
            glosses[word] = gloss
    # inflections ECDICT lists only under their lemma (exchange s:/p:/d:/i:/3:/r:/t:)
    for word, (translation, exchange) in entries.items():
        if word not in glosses:
            continue
        for part in exchange.split("/"):
            kind, _, form = part.partition(":")
            if kind in ("s", "p", "d", "i", "3", "r", "t") and EN_WORD.fullmatch(form) and form not in glosses:
                base = short_gloss(ecdict_senses(translation), limit=MAX_GLOSS - len(word) - 2, most=2)
                if base:
                    glosses[form] = f"{base}（{word}）"
    # "here's", "that's": ECDICT's own entries are idioms ("Here's to you! 干杯"); the base word + 是 says what it is
    for word in list(glosses):
        base = word[:-2]
        if word.endswith("'s") and base in glosses and base != "let":
            glosses[word] = short_gloss([glosses[base].split("; ")[0] + " + 是"], limit=MAX_GLOSS - len(base) - 5) + \
                f"（{base} is）"
    return {word: gloss for word, gloss in glosses.items()
            if zipf_frequency(word, "en") >= EN_ZIPF_MIN or "'" in word}


def write(path: Path, rows: list[tuple[str, ...]]) -> None:
    body = "".join("\t".join(fields) + "\n" for fields in sorted(rows)).encode("utf-8")
    with path.open("wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as out:
        out.write(body)
    print(f"{path.name}: {len(rows)} words, {path.stat().st_size / 1e6:.2f} MB")


def main(cedict: Path, ecdict: Path) -> None:
    jieba.initialize()
    known_to_jieba = jieba.dt.FREQ                          # every word jieba can split a line into
    zh = cedict_rows(cedict, lambda word: len(word) == 1 or known_to_jieba.get(word, 0) > 0)
    write(HERE / "zh-en.tsv.gz", [(word, pinyin, gloss) for word, (pinyin, gloss) in zh.items()])
    write(HERE / "en-zh.tsv.gz", list(ecdict_rows(ecdict).items()))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]), Path(sys.argv[2]))
