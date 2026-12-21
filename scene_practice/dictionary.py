"""
dictionary.py - each learner's known words and phrases, kept in SQLite.

This is the learner's state the partner is confined to: a line may only use entries from this dictionary, the
scene's own phrases, the words the learner just said, and at most the scene's allowance of new words.
"""

import re
import sqlite3
import threading

from scene_practice.words import plain_words

_LEARNER_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
MAX_ENTRIES_PER_CALL = 5000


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

    def add_learner(self, learner_id: str) -> None:
        """Creates the learner; creating one that already exists changes nothing."""
        _check_id(learner_id)
        with self._lock, self._db:
            self._db.execute("INSERT OR IGNORE INTO learners (id) VALUES (?)", (learner_id,))

    def add_entries(self, learner_id: str, entries: list[str]) -> int:
        """Adds words or phrases (normalised: lower case, plain apostrophes, single spaces). Returns how many were new."""
        _check_id(learner_id)
        if len(entries) > MAX_ENTRIES_PER_CALL:
            raise ValueError(f"at most {MAX_ENTRIES_PER_CALL} entries per call")
        normalised = set()
        for entry in entries:
            words = plain_words(entry)
            if words:
                normalised.add(" ".join(words))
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

    def close(self) -> None:
        with self._lock:
            self._db.close()


def _check_id(learner_id: str) -> None:
    if not isinstance(learner_id, str) or _LEARNER_ID.fullmatch(learner_id) is None:
        raise ValueError("a learner id is 1-64 letters, digits, '-' or '_'")
