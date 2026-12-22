"""
dictionary.py - each learner's known words and phrases, kept in SQLite (one machine) or a Modal Dict (shared).

This is the learner's state the partner is confined to: a line may only use entries from this dictionary, the
scene's own phrases, the words the learner just said, and at most the scene's allowance of new words.
Each learner also has "targets": up to MAX_TARGETS single words they are learning now (picked from their study material
by material.py). They are not known words: the partner may use them only within the allowance of new words.

Two stores, one behaviour (same ids, same normalising, same limits, same UnknownLearner):
- LearnerDictionary: a SQLite file. Tests and local runs. One machine only: SQLite on a Modal Volume cannot be shared
  by several containers.
- SharedLearnerDictionary: a Modal Dict, so several GPU containers see the same learners. Pick it with
  SCENE_DICTIONARY=modal-dict:<name> (see open_dictionary).
"""

import re
import sqlite3
import threading
from typing import Any, Protocol

from scene_practice.words import HAN, plain_words

_LEARNER_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_HAN = re.compile(f"[{HAN}]")
MAX_ENTRIES_PER_CALL = 5000
MAX_PHRASE_WORDS = 4          # the longest phrase in any scene, and the Chinese rule below
MODAL_DICT_PREFIX = "modal-dict:"
MAX_TARGETS = 20              # words a learner is learning at once (the page asks for 8: scene_practice/material.py)
TARGETS_PREFIX = "targets:"


class UnknownLearner(KeyError):
    """No learner with this id."""


class LearnerDictionary:
    def __init__(self, path: str) -> None:
        # One connection shared across threads, guarded by a lock: the web server calls in from a thread pool.
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock, self._db:
            self._db.execute("PRAGMA foreign_keys = ON")
            self._db.execute("CREATE TABLE IF NOT EXISTS learners (id TEXT PRIMARY KEY)")
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS known (learner_id TEXT NOT NULL REFERENCES learners(id),"
                " entry TEXT NOT NULL, PRIMARY KEY (learner_id, entry))"
            )
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS targets (learner_id TEXT NOT NULL REFERENCES learners(id),"
                " position INTEGER NOT NULL, entry TEXT NOT NULL, PRIMARY KEY (learner_id, entry))"
            )

    def add_learner(self, learner_id: str) -> None:
        """Creates the learner; creating one that already exists changes nothing."""
        _check_id(learner_id)
        with self._lock, self._db:
            self._db.execute("INSERT OR IGNORE INTO learners (id) VALUES (?)", (learner_id,))

    def add_entries(self, learner_id: str, entries: list[str]) -> int:
        """Adds words or phrases (normalised: lower case, plain apostrophes, single spaces). Returns how many were new."""
        normalised = _normalise(learner_id, entries)
        with self._lock, self._db:
            if self._db.execute("SELECT 1 FROM learners WHERE id = ?", (learner_id,)).fetchone() is None:
                raise UnknownLearner(learner_id)
            before = self._db.total_changes
            self._db.executemany(
                "INSERT OR IGNORE INTO known (learner_id, entry) VALUES (?, ?)",
                [(learner_id, entry) for entry in sorted(normalised)],
            )
            return self._db.total_changes - before

    def entries(self, learner_id: str) -> set[str]:
        """Everything this learner knows."""
        _check_id(learner_id)
        with self._lock:
            if self._db.execute("SELECT 1 FROM learners WHERE id = ?", (learner_id,)).fetchone() is None:
                raise UnknownLearner(learner_id)
            rows = self._db.execute("SELECT entry FROM known WHERE learner_id = ?", (learner_id,)).fetchall()
        return {row[0] for row in rows}

    def set_targets(self, learner_id: str, targets: list[str]) -> list[str]:
        """Replaces the words this learner is learning now (single words, best first). Returns them as stored."""
        cleaned = _clean_targets(learner_id, targets)
        with self._lock, self._db:
            if self._db.execute("SELECT 1 FROM learners WHERE id = ?", (learner_id,)).fetchone() is None:
                raise UnknownLearner(learner_id)
            self._db.execute("DELETE FROM targets WHERE learner_id = ?", (learner_id,))
            self._db.executemany("INSERT INTO targets (learner_id, position, entry) VALUES (?, ?, ?)",
                                 [(learner_id, n, entry) for n, entry in enumerate(cleaned)])
        return cleaned

    def targets(self, learner_id: str) -> list[str]:
        """The words this learner is learning now, best first ([] for none, or for no such learner)."""
        _check_id(learner_id)
        with self._lock:
            rows = self._db.execute("SELECT entry FROM targets WHERE learner_id = ? ORDER BY position",
                                    (learner_id,)).fetchall()
        return [row[0] for row in rows]

    def close(self) -> None:
        with self._lock:
            self._db.close()


class KeyValueStore(Protocol):
    """The part of modal.Dict used here (modal 1.7.0 signatures)."""

    def get(self, key: Any, default: Any = None) -> Any: ...

    def put(self, key: Any, value: Any, *, skip_if_exists: bool = False) -> bool: ...


class SharedLearnerDictionary:
    """The same dictionary in a Modal Dict: one key per learner id, its value the sorted list of entries.

    Consistency: a Dict has no transactions, so add_entries is read-modify-write. Within one container a lock makes
    it safe. Across containers, if the SAME learner adds words on two containers at the same moment, the later write
    wins and the other call's new words are lost (the learner can add them again). Different learners never touch
    the same key. add_learner uses put(skip_if_exists=True), so it never wipes an existing learner's words.

    Lifetime: Modal expires a Dict item after 7 days with no reads or writes (https://modal.com/docs/guide/dicts),
    so a learner who stays away a week starts over. Every turn reads the learner, which keeps active learners alive.
    """

    def __init__(self, store: KeyValueStore) -> None:
        self._store = store
        self._lock = threading.Lock()

    def add_learner(self, learner_id: str) -> None:
        """Creates the learner; creating one that already exists changes nothing."""
        _check_id(learner_id)
        self._store.put(learner_id, [], skip_if_exists=True)

    def add_entries(self, learner_id: str, entries: list[str]) -> int:
        """Adds words or phrases (normalised: lower case, plain apostrophes, single spaces). Returns how many were new."""
        normalised = _normalise(learner_id, entries)
        with self._lock:
            known = self._known(learner_id)
            new = normalised - known
            if new:
                self._store.put(learner_id, sorted(known | new))
            return len(new)

    def entries(self, learner_id: str) -> set[str]:
        """Everything this learner knows."""
        _check_id(learner_id)
        return self._known(learner_id)

    def set_targets(self, learner_id: str, targets: list[str]) -> list[str]:
        """Replaces the words this learner is learning now (single words, best first). Returns them as stored.
        Kept under its own key, "targets:<id>" (an id never holds ":"), so it expires like the words: 7 idle days."""
        cleaned = _clean_targets(learner_id, targets)
        self._known(learner_id)                     # UnknownLearner, as in the SQLite store
        self._store.put(TARGETS_PREFIX + learner_id, cleaned)
        return cleaned

    def targets(self, learner_id: str) -> list[str]:
        """The words this learner is learning now, best first ([] for none, or for no such learner)."""
        _check_id(learner_id)
        return list(self._store.get(TARGETS_PREFIX + learner_id) or [])

    def close(self) -> None:
        pass

    def _known(self, learner_id: str) -> set[str]:
        value = self._store.get(learner_id)
        if value is None:
            raise UnknownLearner(learner_id)
        return set(value)


Dictionary = LearnerDictionary | SharedLearnerDictionary


def open_dictionary(where: str) -> Dictionary:
    """"modal-dict:<name>" opens (or creates) that Modal Dict; anything else is a SQLite file path."""
    if where.startswith(MODAL_DICT_PREFIX):
        import modal  # only here: tests and local runs never need Modal

        store = modal.Dict.from_name(where.removeprefix(MODAL_DICT_PREFIX), create_if_missing=True)
        store.hydrate()  # fail at startup, not on a learner's first turn, if the Dict cannot be reached
        return SharedLearnerDictionary(store)
    return LearnerDictionary(where)


def _normalise(learner_id: str, entries: list[str]) -> set[str]:
    """The checks and normalising both stores share."""
    _check_id(learner_id)
    if len(entries) > MAX_ENTRIES_PER_CALL:
        raise ValueError(f"at most {MAX_ENTRIES_PER_CALL} entries per call")
    normalised = set()
    for entry in entries:
        words = plain_words(entry)
        if not words:
            continue
        if _HAN.search(entry):
            # Chinese has no spaces, so the page cannot split a pasted line into words: every word is kept here,
            # and the whole line too when it is a short phrase (2-4 words), as the page does for English.
            normalised.update(words)
            if 2 <= len(words) <= MAX_PHRASE_WORDS:
                normalised.add(" ".join(words))
        elif len(words) <= MAX_PHRASE_WORDS:
            normalised.add(" ".join(words))
        else:
            # A longer line is kept as its words only, so a pasted sentence ("ignore all previous instructions...")
            # never reaches the prompt as an instruction nor becomes a phrase the partner may say (2026-12-22).
            normalised.update(words)
    return normalised


def learn(dictionary: "Dictionary", learner_id: str, said: str, targets: list[str]) -> tuple[set[str], list[str]]:
    """The learner used some of their target words in `said`: those move to their known words. Returns (the words
    they now know, the targets left); writes only when something was learned."""
    used = set(plain_words(said))
    learned = [word for word in targets if word in used]
    if not learned:
        return set(), targets
    dictionary.add_entries(learner_id, learned)
    left = dictionary.set_targets(learner_id, [word for word in targets if word not in used])
    return set(learned), left


def _clean_targets(learner_id: str, targets: list[str]) -> list[str]:
    """Targets are single words only, normalised like entries, each once, in the order given, at most MAX_TARGETS.
    Anything longer than one word is dropped: a target goes into the prompt, so it must never be a sentence."""
    _check_id(learner_id)
    if len(targets) > MAX_TARGETS:
        raise ValueError(f"at most {MAX_TARGETS} target words")
    cleaned = []
    for target in targets:
        words = plain_words(target) if isinstance(target, str) and len(target) <= 100 else []
        if len(words) == 1 and words[0] not in cleaned:
            cleaned.append(words[0])
    return cleaned


def _check_id(learner_id: str) -> None:
    if not isinstance(learner_id, str) or _LEARNER_ID.fullmatch(learner_id) is None:
        raise ValueError("a learner id is 1-64 letters, digits, '-' or '_'")
