"""
rules.py - the scene rules beyond word scope, checked while a line streams and again when it is whole.

Ported from the race that passed the 96-turn test (scene_tests/run_race3.py), with every scene-specific value moved
into the scene file. Each check returns a short reason ("repeat") or None.
"""

import re
from dataclasses import dataclass

from scene_practice.scene import Scene
from scene_practice.words import HAN, Scope, contains_phrase, new_words, plain_words, sentences_of

# A spoken line never holds digits, labels, quotes, markdown or a second paragraph (full-width forms too).
NOT_SPOKEN = re.compile(r'[\d:"\n*()#_\[\]{}<>：“”（）【】《》]')
# Letters the scene's language does not use. The word check only sees a-z and Chinese characters, so any other
# letter (or Chinese in an English scene) would slip past it: such a line is rejected, never counted as "new words".
_FOREIGN = {"en": re.compile(r"[^\W\d_A-Za-z]"), "zh": re.compile(rf"[^\W\d_A-Za-z{HAN}]")}
QUESTION_MARKS = ("?", "？")
# Words too common to count as "reusing what the learner said" when ranking lines.
_TOO_COMMON = frozenset({"i", "you", "a", "the", "is", "it", "my", "me", "do", "am", "are", "can", "to", "and",
                         "this", "okay", "hi", "hello", "我", "你", "是", "的", "了", "吗", "好", "要", "这", "一"})


@dataclass(frozen=True)
class Stage:
    learner_line: str          # what the learner just said ("" when the partner opens)
    learner_goodbye: bool      # the learner just said goodbye
    learner_asked: bool        # the learner just asked something
    handed_over: bool          # the partner already handed the item over
    said_before: tuple[str, ...]   # the partner's earlier sentences, as plain words


def stage_of(scene: Scene, conversation: list[dict]) -> Stage:
    """What has happened so far, worked out by code from the talk."""
    handed_over = False
    said_before = []
    for turn in conversation:
        if turn["who"] != "partner":
            continue
        said_before.extend(sentences_of(turn["text"]))
        for phrase in scene.handover_phrases:
            if contains_phrase(turn["text"], phrase):
                handed_over = True
    learner_line = ""
    if conversation and conversation[-1]["who"] == "learner":
        learner_line = conversation[-1]["text"]
    return Stage(
        learner_line=learner_line,
        learner_goodbye=_has_any(learner_line, scene.goodbye_phrases),
        learner_asked=_asks(learner_line),
        handed_over=handed_over,
        said_before=tuple(said_before),
    )


def problem_so_far(text: str, scene: Scene, stage: Stage) -> str | None:
    """Checked on every new piece of a streaming line."""
    if NOT_SPOKEN.search(text.strip()):
        return "not a spoken line"
    if _FOREIGN[scene.language].search(text):
        return "wrong language"
    if not stage.learner_goodbye and _has_any(text, scene.goodbye_phrases):
        return "early goodbye"
    for sentence in sentences_of(text):
        if sentence in stage.said_before:
            return "repeat"
    if stage.handed_over and not _has_any(stage.learner_line, scene.item_words):
        if _has_any(text, scene.handover_phrases):
            return "second handover"
    if stage.learner_goodbye and _asks(text):
        return "question after goodbye"
    return None


def problem_when_whole(text: str, scene: Scene, stage: Stage) -> str | None:
    """Checked once the line is finished: an asked-for fact must be in the answer."""
    if not plain_words(text):
        return "empty"
    for fact in scene.facts:
        if contains_phrase(stage.learner_line, fact.when) and not contains_phrase(text, fact.say):
            return "fact not given"
    return None


def score(line: str, stage: Stage, max_words: int, new_word_count: int) -> int:
    """Higher is better: reuses the learner's own content words, keeps to the length, and needs no new words."""
    points = 0
    line_words = set(plain_words(line))
    for word in set(plain_words(stage.learner_line)):
        if word not in _TOO_COMMON and word in line_words:
            points += 2
    if len(plain_words(line)) <= max_words:
        points += 1
    return points - 10 * new_word_count


def backup_line(scene: Scene, stage: Stage, scope: Scope) -> str:
    """A line from the scene file for this stage; never suggests the learner was wrong.

    Preference: inside the learner's words and not said yet > inside their words > not said yet > the last one.
    The scope comes first: a repeated line is a small flaw, a word the learner never learned breaks the lock.
    """
    if stage.learner_goodbye:
        choices = scene.backup_lines["after_goodbye"]
    elif stage.learner_asked:
        choices = scene.backup_lines["after_question"]
    elif not stage.handed_over:
        choices = scene.backup_lines["before_handover"]
    else:
        choices = scene.backup_lines["otherwise"]
    in_scope = [choice for choice in choices if new_words(plain_words(choice), scope, 0, finished=True) == []]
    fresh = [choice for choice in choices
             if not any(sentence in stage.said_before for sentence in sentences_of(choice))]
    for group in ([choice for choice in in_scope if choice in fresh], in_scope, fresh):
        if group:
            return group[0]
    return choices[-1]


def _asks(text: str) -> bool:
    return any(mark in text for mark in QUESTION_MARKS)


def _has_any(text: str, phrases: tuple[str, ...]) -> bool:
    for phrase in phrases:
        if contains_phrase(text, phrase):
            return True
    return False
