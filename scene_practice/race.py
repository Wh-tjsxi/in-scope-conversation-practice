"""
race.py - one partner turn: several attempts at once, each checked word by word as it streams; the best clean line
wins, and a hard stop means the learner never waits past the limit.

Order of fallbacks: the best clean line -> the longest clean start of an attempt (finished sentences only) -> the
scene's backup line for this stage. Every attempt's outcome and timing is reported, so each turn is its own proof.
"""

import asyncio
import json
import re
import time
from dataclasses import dataclass, field

from scene_practice.model import Model
from scene_practice.rules import (NOT_SPOKEN, Stage, backup_line, problem_so_far, problem_when_whole, score)
from scene_practice.scene import Scene
from scene_practice.words import Scope, new_words, plain_words

RULES = """You play the other person in a short spoken English scene with a Mandarin-speaking adult beginner.

Speak as `partner`. `partner_name` is your name. `place` and `situation` are only the background.
Say ONE short line of at most `max_words` words, natural and friendly, as a real person there would.
Answer what the learner just said first. If you cannot follow it, or it is off topic, answer kindly and stay in the scene.
Words: use only the words in `learner_knows` and the words and phrases in `scene_words`. You may also use any word in
`learner_just_said`. If the learner says something named in `scene_facts`, answer with what it gives.
Never teach, correct, translate or explain; never praise or judge the learner.
`scene_so_far` says what has already happened: do not do it again. Never say the same line twice.
Do not say goodbye until the learner does. If you do not know something, say so simply and stay in the scene.
Answer with only the line, as plain text. Write only the words you say aloud: no name label, no notes, no reasoning."""

# Each attempt gets its own job, so they do not all make the same mistake. It goes LAST in the prompt, so everything
# before it is identical across attempts and the model server computes that shared start once (prefix caching).
JOBS = (
    "Your job on this attempt: answer the learner's last line directly.",
    "Your job on this attempt: react warmly to what the learner said, in a few words.",
    "Your job on this attempt: use the simplest, most common words in `learner_knows`.",
)


@dataclass(frozen=True)
class RaceSettings:
    attempts: int = 3
    hard_stop_seconds: float = 1.0
    extra_wait_seconds: float = 0.12
    max_tokens: int = 60


@dataclass
class Attempt:
    index: int
    text: str = ""
    first_word_ms: int | None = None
    ended_ms: int | None = None
    died_on: str | None = None
    clean: bool = False
    new_words: list[str] = field(default_factory=list)


@dataclass
class Turn:
    line: str
    source: str                  # "race", "clean start" or "backup"
    new_words: list[str]         # words in the line that are outside the learner's scope
    turn_ms: int
    attempts: list[Attempt]


def prompt_for(scene: Scene, learner_entries: set[str], conversation: list[dict], stage: Stage) -> tuple[str, str]:
    """(system, user) without the job. The system part is fixed for a learner in a scene, so it is cached across turns."""
    fixed = {
        "place": scene.place, "partner": scene.partner, "partner_name": scene.partner_name,
        "situation": scene.situation, "max_words": scene.max_words,
        "learner_knows": sorted(learner_entries), "scene_words": list(scene.scene_words),
        "scene_facts": [{"learner_says": fact.when, "you_say": fact.say} for fact in scene.facts],
    }
    examples = "\n".join(scene.style_examples)
    system = (f"{RULES}\n\nExamples of the style, not lines to copy:\n{examples}\n\n"
              f"This scene and the learner's words:\n{json.dumps(fixed, ensure_ascii=False, sort_keys=True)}")
    turn = {
        "conversation": conversation,
        "learner_just_said": stage.learner_line,
        "scene_so_far": {"item_handed_over": stage.handed_over, "learner_said_goodbye": stage.learner_goodbye},
    }
    return system, json.dumps(turn, ensure_ascii=False, sort_keys=True)


async def race(model: Model, scene: Scene, stage: Stage, scope: Scope, system: str, user: str,
               settings: RaceSettings = RaceSettings()) -> Turn:
    started = time.monotonic()
    limit = scene.max_new_words
    if stage.learner_goodbye:
        limit = 0                    # a goodbye line brings in nothing new
    attempts = [Attempt(index) for index in range(settings.attempts)]
    tasks = []
    for attempt in attempts:
        job = JOBS[attempt.index % len(JOBS)]
        tasks.append(asyncio.create_task(
            _run(model, attempt, system, f"{user}\n\n{job}", scene, stage, scope, limit, settings, started)))

    # Wait for the first clean line plus a short extra wait, never past the hard stop.
    stop_at = started + settings.hard_stop_seconds
    waiting = set(tasks)
    seen_clean = False
    while waiting:
        left = stop_at - time.monotonic()
        if left <= 0:
            break
        _done, waiting = await asyncio.wait(waiting, timeout=left, return_when=asyncio.FIRST_COMPLETED)
        if not seen_clean and any(attempt.clean for attempt in attempts):
            seen_clean = True
            stop_at = min(stop_at, time.monotonic() + settings.extra_wait_seconds)
    for task in waiting:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)

    line, source, chosen_new = _choose(attempts, scene, stage, scope, limit)
    return Turn(line, source, chosen_new, _ms_since(started), attempts)


async def _run(model: Model, attempt: Attempt, system: str, user: str, scene: Scene, stage: Stage, scope: Scope,
               limit: int, settings: RaceSettings, started: float) -> None:
    try:
        async with model.stream(system, user, settings.max_tokens) as stream:
            async for piece in stream.pieces():
                if attempt.first_word_ms is None:
                    attempt.first_word_ms = _ms_since(started)
                attempt.text += piece
                words = plain_words(attempt.text)
                # The last word may still be arriving unless something follows it.
                if words and re.search(r"[A-Za-z'\u2019]$", attempt.text):
                    words = words[:-1]
                if new_words(words, scope, limit, finished=False) is None:
                    attempt.died_on = "out of scope"
                    return
                problem = problem_so_far(attempt.text, scene, stage)
                if problem:
                    attempt.died_on = problem
                    return
            finished = stream.finished
        if not finished:
            attempt.died_on = "too long"
            return
        found = new_words(plain_words(attempt.text), scope, limit, finished=True)
        if found is None:
            attempt.died_on = "out of scope"
            return
        problem = problem_so_far(attempt.text, scene, stage) or problem_when_whole(attempt.text, scene, stage)
        if problem:
            attempt.died_on = problem
            return
        attempt.new_words = found
        attempt.clean = True
    except asyncio.CancelledError:
        if attempt.died_on is None:
            attempt.died_on = "cut off by the hard stop"
        raise
    except Exception as error:          # a failed attempt must never fail the turn: the others and the backup remain
        attempt.died_on = f"error: {type(error).__name__}"
    finally:
        attempt.ended_ms = _ms_since(started)


def _choose(attempts: list[Attempt], scene: Scene, stage: Stage, scope: Scope, limit: int) -> tuple[str, str, list[str]]:
    best = None
    best_points = None
    for attempt in attempts:
        if not attempt.clean:
            continue
        points = score(attempt.text, stage, scene.max_words, len(attempt.new_words))
        if best_points is None or points > best_points:
            best, best_points = attempt, points
    if best is not None:
        return best.text.strip(), "race", best.new_words

    kept, kept_new = "", []
    for attempt in attempts:
        start, start_new = _clean_start(attempt.text, scene, stage, scope, limit)
        if len(start) > len(kept):
            kept, kept_new = start, start_new
    if kept:
        return kept, "clean start", kept_new

    line = backup_line(scene, stage, scope)
    return line, "backup", new_words(plain_words(line), scope, 1_000, finished=True) or []


def _clean_start(text: str, scene: Scene, stage: Stage, scope: Scope, limit: int) -> tuple[str, list[str]]:
    """The longest run of finished sentences at the start of an attempt that passes every check."""
    kept, kept_new = "", []
    for piece in re.findall(r"[^.!?]+[.!?]", text):
        candidate = kept + piece
        if NOT_SPOKEN.search(candidate.strip()):
            break
        found = new_words(plain_words(candidate), scope, limit, finished=True)
        if found is None:
            break
        if problem_so_far(candidate, scene, stage) or problem_when_whole(candidate, scene, stage):
            break
        kept, kept_new = candidate, found
    return kept.strip(), kept_new


def _ms_since(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
