"""
words.py - splitting text into words and checking a line against what a learner knows (the "context scope").

A learner's scope is a set of entries: single words ("coffee") and whole phrases ("here you go"). A line is walked
left to right, taking the longest known entry at each position; every word no entry covers is "new". While a line is
still streaming, its last words may be the start of a longer phrase that has not finished arriving, so they are not
counted yet.
"""

import re
from dataclasses import dataclass

import jieba

jieba.setLogLevel(60)          # silent
jieba.initialize()             # ~0.3 s once at start, not inside the first learner's turn

HAN = "\u3400-\u4dbf\u4e00-\u9fff"                    # Chinese characters
_WORD = re.compile(rf"[a-z']+|[{HAN}]+")
_SENTENCE = re.compile(r"[^.!?。！？]+[.!?。！？]")


def plain_words(text: str) -> list[str]:
    """Lower-case words, curly apostrophes made straight: "Here's your Coffee!" -> ["here's", "your", "coffee"].
    A run of Chinese characters is split into words by jieba's dictionary (HMM off, so the same text always splits
    the same way): "一杯拿铁" -> ["一杯", "拿", "铁"]."""
    words = []
    for piece in _WORD.findall(text.lower().replace("\u2019", "'")):
        if piece[0] in "'abcdefghijklmnopqrstuvwxyz":
            words.append(piece)
        else:
            words.extend(jieba.lcut(piece, HMM=False))
    return words


def sentences_of(text: str) -> list[str]:
    """The finished sentences of a text, each as plain words joined by spaces (used to spot repeated lines)."""
    found = []
    for piece in _SENTENCE.findall(text):
        words = plain_words(piece)
        if words:
            found.append(" ".join(words))
    return found


def contains_phrase(text: str, phrase: str) -> bool:
    """True when the phrase appears in the text as whole words."""
    return f" {' '.join(plain_words(phrase))} " in f" {' '.join(plain_words(text))} "


@dataclass(frozen=True)
class Scope:
    """What a learner may hear: known entries, every beginning of a multi-word entry, and the longest entry's length."""
    entries: frozenset[str]
    beginnings: frozenset[str]
    longest: int


def make_scope(entries: list[str] | set[str]) -> Scope:
    """Builds a Scope from words and phrases in any case or spelling of apostrophes."""
    known = set()
    beginnings = set()
    longest = 1
    for entry in entries:
        words = plain_words(entry)
        if not words:
            continue
        known.add(" ".join(words))
        longest = max(longest, len(words))
        for size in range(1, len(words)):
            beginnings.add(" ".join(words[:size]))
    return Scope(frozenset(known), frozenset(beginnings), longest)


def new_words(words: list[str], scope: Scope, limit: int, finished: bool) -> list[str] | None:
    """The words outside the scope so far, or None as soon as there are more than `limit` of them.

    finished=False: the line is still streaming, so a tail that could grow into a known phrase is not judged yet.
    """
    outside = []
    position = 0
    while position < len(words):
        if not finished and " ".join(words[position:]) in scope.beginnings:
            return outside
        step = 0
        for size in range(min(scope.longest, len(words) - position), 0, -1):
            if " ".join(words[position:position + size]) in scope.entries:
                step = size
                break
        if step == 0:
            if len(outside) >= limit:
                return None
            outside.append(words[position])
            step = 1
        position += step
    return outside
