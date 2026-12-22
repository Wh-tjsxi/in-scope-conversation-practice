"""
wordlist.py - how common a word is in a language: the one thing material.py needs to tell real words from typos.

The interface is a single function, zipf(word, language) -> Zipf frequency (log10 of uses per billion words; 0 for a
word the list does not know). Another dictionary can replace wordfreq by passing any such function to
material.syllabus_of(..., wordlist=...).

Today's list: wordfreq 3.1.1 (Apache-2.0 code, CC BY-SA 4.0 data; see NOTICE).
"""

from typing import Callable

from wordfreq import zipf_frequency

WordList = Callable[[str, str], float]


def wordfreq_zipf(word: str, language: str) -> float:
    return zipf_frequency(word, language)


wordfreq_zipf("咖啡", "zh")     # loads both lists now (~0.5 s), not inside the first learner's request
wordfreq_zipf("coffee", "en")
