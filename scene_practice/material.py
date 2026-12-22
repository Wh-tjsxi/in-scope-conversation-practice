"""
material.py - a learner's study material -> the words to learn next (the syllabus).

The material itself NEVER reaches the model: it is split into words with the project's own plain_words, and only
single real words survive (and only those may enter a prompt, as data). A "real word" is one the wordfreq word lists
know at Zipf frequency >= ZIPF_MIN in the scene's language; typos, gibberish, made-up tokens and code are dropped.
The material is not stored: only the chosen words are.

Why ZIPF_MIN = 2.5 (measured 2026-12-22 with wordfreq 3.1.1; Zipf = log10 of uses per billion words):
  English, Wikipedia's "common misspellings" list (4,129 misspellings, 2,945 correct spellings) and 3,000 random
  3-8 letter strings: at 2.5, 1.2% of misspellings, 3.1% of random strings and 92.2% of correct words are kept
  (at 2.0: 5.0% / 5.7% / 97.0%; at 3.0: 0.3% / 1.7% / 82.4%, which loses "cappuccino", 2.87).
  Chinese, 2,000 words from jieba's own dictionary (count >= 50) and 2,000 random two-character strings: at 2.5,
  81.1% of the words and 2.3% of the random strings are kept.
Single English letters other than "a" and "i" are not words, though the lists score them high ("b" 5.35): dropped.

Order: "keyness", the words this material uses far more than everyday language does (uses in the material divided by
the word's everyday frequency), so a lesson's own vocabulary comes first, not "the" or "的". On two sample café lessons
(tests/test_material.py) it put 6 of the 9 listed English vocabulary words and 5 of the 7 Chinese ones in the top 8;
ordering by uses in the material (ties: the more common word) put 3 and 2. At most MAX_TARGETS.
Word lists: wordfreq (Apache-2.0 code, CC BY-SA 4.0 data; see NOTICE).
"""

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from scene_practice.wordlist import WordList, wordfreq_zipf
from scene_practice.words import HAN, make_scope, plain_words

ZIPF_MIN = 2.5
MAX_TARGETS = 8              # a lesson teaches at most 8 goal words (a teaching choice, not the guest limit in deploy/modal_site.py)
MAX_MATERIAL_CHARACTERS = 20_000
MAX_WORD_CHARACTERS = 30
# Words that label a lesson page rather than teach the scene: the e2e and teach runs (2026-12-22) made "vocabulary",
# "lesson", 第四课 and 生词 targets. Dropped before counting; any other heading word still counts.
LESSON_LABELS = {"en": frozenset({"vocabulary", "lesson", "lessons", "unit", "chapter", "exercise", "exercises",
                                  "worksheet", "homework", "quiz", "page", "textbook"}),
                 "zh": frozenset({"生词", "课文", "练习", "词汇", "单元", "作业", "课本", "第课"})}
_NUMBERED_LABEL = re.compile(r"第\s*[0-9一二三四五六七八九十百零〇两]+\s*[课單单元章页頁节節]")
_SINGLE_LETTER_WORDS = frozenset({"a", "i"})
_NON_ENGLISH_WORD = re.compile(r"[^\W\d_]*[^\W\d_A-Za-z][^\W\d_]*")   # a run of letters holding a non a-z letter



@dataclass(frozen=True)
class Syllabus:
    targets: list[str]       # the words to learn, best first
    found: int               # different words in the material
    real: int                # of those, real words in the scene's language
    known: int               # of the real words, ones the learner knows already (or the scene's own words)
    dropped: int             # found - real: typos, gibberish, other languages, code


def is_real_word(word: str, language: str, wordlist: WordList = wordfreq_zipf) -> bool:
    """One plain word (as plain_words gives it) that the word list knows in this language."""
    if not word or len(word) > MAX_WORD_CHARACTERS:
        return False
    if language == "en":
        if not all("a" <= c <= "z" or c == "'" for c in word) or not any(c != "'" for c in word):
            return False
        if len(word) == 1 and word not in _SINGLE_LETTER_WORDS:
            return False
    elif language == "zh":
        if not all(_is_han(c) for c in word):
            return False
    else:
        return False
    return wordlist(word, language) >= ZIPF_MIN


def syllabus_of(text: str, language: str, known: set[str], scene_words: tuple[str, ...] | list[str],
                limit: int = MAX_TARGETS, wordlist: WordList = wordfreq_zipf) -> Syllabus:
    """The words in `text` worth learning in this scene: real, single words the learner does not know yet.
    Pure: no storage, no network. wordlist: any zipf(word, language) function (wordlist.py)."""
    if len(text) > MAX_MATERIAL_CHARACTERS:
        raise ValueError(f"at most {MAX_MATERIAL_CHARACTERS} characters of material")
    # NFKC: PDFs made by Chrome give Kangxi radicals for some characters ("⽣词" for "生词", found by the e2e PDF run,
    # 2026-12-22) and full-width letters; NFKC maps them to the ordinary characters.
    text = unicodedata.normalize("NFKC", text)
    if language == "en":
        # plain_words keeps a-z only, so "café" would become the fragment "caf". A word with any other letter is not
        # one an English partner line may hold (rules.py "wrong language"), so it is left out whole.
        text = _NON_ENGLISH_WORD.sub(" ", text)
    text = _NUMBERED_LABEL.sub(" ", text)                          # 第四课, 第3单元, 第十页 ...
    counts = Counter(word.strip("'") for word in plain_words(text))
    counts.pop("", None)
    for label in LESSON_LABELS.get(language, ()):
        counts.pop(label, None)
    real = {word: n for word, n in counts.items() if is_real_word(word, language, wordlist)}
    # Known = covered on its own by the learner's scope, exactly as a partner line is checked (words.py new_words).
    scope = make_scope(set(known) | set(scene_words))
    fresh = [word for word in real if word not in scope.entries]
    # uses / 10^zipf, compared as logarithms: zipf - log10(uses), smallest first
    fresh.sort(key=lambda word: (wordlist(word, language) - math.log10(real[word]), word))
    return Syllabus(targets=fresh[:limit], found=len(counts), real=len(real), known=len(real) - len(fresh),
                    dropped=len(counts) - len(real))


_HAN_RANGES = [(HAN[i], HAN[i + 2]) for i in range(0, len(HAN), 3)]     # HAN is "a-b" ranges, as in a regex


def _is_han(character: str) -> bool:
    return any(low <= character <= high for low, high in _HAN_RANGES)
