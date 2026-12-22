"""
scope_grammar.py - the learner's scope as a regular expression, so the model server can only write lines made of
allowed entries (vLLM structured outputs: {"structured_outputs": {"regex": ...}} on /v1/chat/completions; vLLM 0.35.0
docs/features/structured_outputs.md, Rust-style regex).

A line is 1-2 sentences; a sentence is allowed entries (whole words or whole phrases, as in words.py) separated by a
space or ", ", ending in . ! or ?. Every word may start upper- or lower-case. The race's word-by-word check still
runs on every line: this only makes an in-scope line the likely outcome of one attempt, it is not the proof.

English scenes only: Chinese has no spaces between words, so a word-level pattern does not apply (None).
"""

import re

from scene_practice.words import plain_words

SENTENCES = 2               # at most this many sentences in a constrained line


def scope_regex(entries: set[str] | frozenset[str], max_words: int, language: str = "en") -> str | None:
    """A regex any allowed line matches, or None when the scene's language is not supported or nothing is allowed."""
    if language != "en":
        return None
    phrases = sorted({" ".join(words) for words in (plain_words(entry) for entry in entries)
                      if words and all(re.fullmatch(r"[a-z']+", word) for word in words)})
    if not phrases:
        return None
    entry = "(?:" + "|".join(_phrase(phrase) for phrase in phrases) + ")"
    sentence = f"{entry}(?:,? {entry}){{0,{max(0, max_words - 1)}}}[.!?]"
    return f"{sentence}(?: {sentence}){{0,{SENTENCES - 1}}}"


def _phrase(phrase: str) -> str:
    return ",? ".join(_word(word) for word in phrase.split(" "))


def _word(word: str) -> str:
    first = word[0]
    head = f"[{first}{first.upper()}]" if first.isalpha() else re.escape(first)
    return head + re.escape(word[1:])
