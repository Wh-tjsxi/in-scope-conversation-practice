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
from scene_practice.scene import TEACH_SLOT, Scene
from scene_practice.scope_grammar import scope_regex
from scene_practice.words import HAN, Scope, new_words, plain_words

# Scene language -> (the language spoken, the learner's own language). English keeps the exact measured wording.
SPEAKERS = {"en": ("English", "a Mandarin"), "zh": ("Mandarin Chinese", "an English")}
_UNFINISHED = re.compile(rf"[A-Za-z'\u2019{HAN}]$")     # the last word (or Chinese run) may still be arriving

RULES = """You play the other person in a short spoken {spoken} scene with {native}-speaking adult beginner.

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


# With lesson words (targets), the last attempts' jobs are to teach one: on the real GPU (2026-12-22, 68 lines) the rule
# alone gave 0 lines with a lesson word, the model kept to the known words; one teaching attempt gave 2 of 34 lines.
# The natural offers ("Would you like a croissant too?", "你还要勺子吗？") break a beginner's allowance ("a", "too" and
# "还要" are new words too), so the offer job shows the scene's own frames, which fit every learner (scene.py
# teach_frames). Still the LAST part of the prompt, so the shared start is unchanged.
_OTHER_WORDS = "Every other word must be in `learner_knows`, `scene_words` or `learner_just_said`."
OFFER_JOB = ("Your job on this attempt: answer the learner, then offer or ask about ONE thing from "
             "`learner_is_learning` that a real person here would offer, in a line of four or more words. "
             f"{_OTHER_WORDS}")
USE_JOB = ("Your job on this attempt: use exactly one word from `learner_is_learning` that fits the scene, "
           f"in a line of four or more words. {_OTHER_WORDS}")
TEACH_JOBS = (OFFER_JOB, USE_JOB)          # given to the last attempts, in this order from the last one
TARGET_BONUS = 3             # per lesson word, when clean lines are compared (rules.score: a reused word is +2)


@dataclass(frozen=True)
class RaceSettings:
    attempts: int = 3
    hard_stop_seconds: float = 1.0
    extra_wait_seconds: float = 0.12
    max_tokens: int = 60
    # True: ONE request asks for `attempts` replies (n=attempts), so the model server reads the prompt once and the
    # replies share it; they then differ only by sampling, not by job. False: one request per attempt, each with a job.
    shared_prompt: bool = False
    # With lesson words: how many attempts teach (from the last; at least one attempt always just answers), and how
    # long after the first clean line the race still waits for an attempt that has ALREADY said a lesson word and is
    # still streaming (never past the hard stop). Other turns end exactly as before.
    teach_attempts: int = 2
    teach_wait_seconds: float = 0.3
    teach_wait_unsaid: bool = False      # True: also wait for a teaching attempt that has not said one yet
    # True: each attempt (own-request mode) asks vLLM to write only allowed entries (scope_grammar.py), so one attempt
    # is in scope by construction and fewer attempts are needed. The word-by-word check below still judges every line.
    constrain: bool = False


@dataclass
class Attempt:
    index: int
    text: str = ""
    first_word_ms: int | None = None
    ended_ms: int | None = None
    died_on: str | None = None
    clean: bool = False
    new_words: list[str] = field(default_factory=list)
    teach: bool = False          # this attempt was asked to teach a lesson word


@dataclass
class Turn:
    line: str
    source: str                  # "race", "clean start" or "backup"
    new_words: list[str]         # words in the line that are outside the learner's scope
    turn_ms: int
    attempts: list[Attempt]
    target_words: list[str] = field(default_factory=list)   # of the new words, those the learner is learning now
    ended: bool = False          # the learner said goodbye, so this line closes the scene
    learned: list[str] = field(default_factory=list)        # targets the learner used in their line: now known
    meanings: dict[str, str] = field(default_factory=dict)  # new word -> short meaning in the learner's language

# Only when the learner has target words; it goes AFTER the scene and learner data, so the shared start is unchanged.
TARGETS_RULE = """`learner_is_learning` lists words this learner is learning now. When one fits what you say, use it:
at most two in a line, only in a line of four or more words, and never once the learner says goodbye.
Use no other word outside `learner_knows` and `scene_words`."""


def prompt_for(scene: Scene, learner_entries: set[str], conversation: list[dict], stage: Stage,
               targets: list[str] | tuple[str, ...] = ()) -> tuple[str, str]:
    """(system, user) without the job. The system part is fixed for a learner in a scene, so it is cached across turns.
    targets: single words the learner is learning (dictionary.py), passed as data, never as instructions."""
    shared = {
        "place": scene.place, "partner": scene.partner, "partner_name": scene.partner_name,
        "situation": scene.situation, "max_words": scene.max_words, "scene_words": list(scene.scene_words),
        "scene_facts": [{"learner_says": fact.when, "you_say": fact.say} for fact in scene.facts],
    }
    # The learner's words go LAST: vLLM reuses a cached prompt only up to the first token that differs, so everything
    # the scene's learners share comes first. With the words in the middle, a load test with a word list per learner
    # (bench/run.py --unique-words) did ~1.8x the prompt work and wrote half the reply words (2026-12-22).
    fixed = {**dict(sorted(shared.items())), "learner_knows": sorted(learner_entries)}
    if targets:
        fixed["learner_is_learning"] = list(targets)
    examples = "\n".join(scene.style_examples)
    spoken, native = SPEAKERS[scene.language]
    rules = RULES.format(spoken=spoken, native=native)
    if scene.language == "zh":
        rules += "\nWrite simplified Chinese characters only. `max_words` counts words, not characters."
    system = (f"{rules}\n\nExamples of the style, not lines to copy:\n{examples}\n\n"
              f"This scene and the learner's words:\n{json.dumps(fixed, ensure_ascii=False)}")
    if targets:
        system += f"\n\n{TARGETS_RULE}"
    turn = {
        "conversation": conversation,
        "learner_just_said": stage.learner_line,
        "scene_so_far": {"item_handed_over": stage.handed_over, "learner_said_goodbye": stage.learner_goodbye},
    }
    return system, json.dumps(turn, ensure_ascii=False, sort_keys=True)


async def race(model: Model, scene: Scene, stage: Stage, scope: Scope, system: str, user: str,
               settings: RaceSettings = RaceSettings(), targets: frozenset[str] = frozenset()) -> Turn:
    """targets: words the learner is learning. They still count as new words (same allowance); when clean lines are
    compared, a target word costs nothing, any other new word costs as before."""
    started = time.monotonic()
    limit = scene.max_new_words
    if stage.learner_goodbye:
        limit = 0                    # a goodbye line brings in nothing new
    jobs = jobs_for(scene, stage, targets, settings)
    if settings.shared_prompt:
        jobs = [JOBS[0]] * settings.attempts        # one request: every reply has the same job
    attempts = [Attempt(index, teach=jobs[index] in TEACH_JOBS) for index in range(settings.attempts)]
    clean = asyncio.Event()                 # set when any attempt finishes clean
    check = _Check(scene, stage, scope, limit, started, clean)
    if settings.shared_prompt:
        tasks = [asyncio.create_task(_run_shared(model, attempts, system, f"{user}\n\n{jobs[0]}", settings, check))]
        hosts = {tasks[0]: attempts}
    else:
        regex = None
        if settings.constrain:          # lesson words may be said too, except in a goodbye line (limit 0)
            regex = scope_regex(scope.entries | (targets if limit else frozenset()), scene.max_words, scene.language)
        tasks = [asyncio.create_task(_run(model, attempt, system, f"{user}\n\n{_with_frames(job, scene)}", settings,
                                          check, regex))
                 for attempt, job in zip(attempts, jobs)]
        hosts = {task: [attempt] for task, attempt in zip(tasks, attempts)}

    # Wait for the first clean line plus a short extra wait, never past the hard stop. Then, once, a little longer for
    # an attempt that has already said a lesson word, if no clean line has one yet.
    hard_stop = started + settings.hard_stop_seconds
    stop_at = hard_stop
    clean_at = None
    waiting = set(tasks)
    first_clean = asyncio.create_task(clean.wait())
    while waiting:
        left = stop_at - time.monotonic()
        if left <= 0:
            if clean_at is None or stop_at >= hard_stop:
                break
            teaching = {task for task in waiting if _may_teach(hosts[task], targets, settings.teach_wait_unsaid)}
            if not teaching or any(a.clean and set(a.new_words) & targets for a in attempts):
                break
            for task in waiting - teaching:
                task.cancel()
            waiting = teaching
            stop_at = min(hard_stop, clean_at + settings.teach_wait_seconds)
            if stop_at <= time.monotonic():
                break
            hard_stop = stop_at                 # only once
            continue
        watched = waiting | ({first_clean} if not first_clean.done() else set())
        done, _ = await asyncio.wait(watched, timeout=left, return_when=asyncio.FIRST_COMPLETED)
        waiting -= done
        if first_clean in done:
            clean_at = time.monotonic()
            stop_at = min(stop_at, clean_at + settings.extra_wait_seconds)
    first_clean.cancel()
    for task in waiting:
        task.cancel()
    await asyncio.gather(first_clean, *tasks, return_exceptions=True)

    line, source, chosen_new = _choose(attempts, scene, stage, scope, limit, targets)
    return Turn(line, source, chosen_new, _ms_since(started), attempts,
                target_words=[word for word in chosen_new if word in targets], ended=stage.learner_goodbye)


def jobs_for(scene: Scene, stage: Stage, targets: frozenset[str] | set[str], settings: RaceSettings) -> list[str]:
    """Each attempt's job. With lesson words, the last `teach_attempts` attempts teach (OFFER_JOB on the last), but
    attempt 0 always just answers. A goodbye line may hold no new word, so then nobody is asked to teach."""
    jobs = [JOBS[index % len(JOBS)] for index in range(settings.attempts)]
    if targets and not stage.learner_goodbye:
        for n in range(min(settings.teach_attempts, settings.attempts - 1, len(TEACH_JOBS))):
            jobs[settings.attempts - 1 - n] = TEACH_JOBS[n]
    return jobs


def _with_frames(job: str, scene: Scene) -> str:
    """The offer job shows the scene's own ways of offering a thing, "___" standing for the lesson word."""
    if job != OFFER_JOB or not scene.teach_frames:
        return job
    return f"{job} For example: {' / '.join(scene.teach_frames)} ({TEACH_SLOT} is the word)."


def _may_teach(attempts: list[Attempt], targets: frozenset[str], unsaid: bool) -> bool:
    """Some attempt is still streaming and has already said a lesson word (or, with `unsaid`, was asked to teach)."""
    return bool(targets) and any(
        attempt.died_on is None and not attempt.clean
        and (bool(set(plain_words(attempt.text)) & targets) or (unsaid and attempt.teach))
        for attempt in attempts)


@dataclass(frozen=True)
class _Check:
    """The checks every attempt goes through, the same whether it has its own request or shares one."""
    scene: Scene
    stage: Stage
    scope: Scope
    limit: int
    started: float
    clean: asyncio.Event

    def piece(self, attempt: Attempt, piece: str) -> bool:
        """Adds a streamed piece; False (with died_on set) as soon as the line breaks a rule."""
        if attempt.first_word_ms is None:
            attempt.first_word_ms = _ms_since(self.started)
        attempt.text += piece
        words = plain_words(attempt.text)
        # The last word may still be arriving unless something follows it. A Chinese run has no spaces, so its whole
        # last run is held back: its split can change as more characters arrive.
        if words and _UNFINISHED.search(attempt.text):
            tail = re.search(rf"[{HAN}]+$", attempt.text)
            words = plain_words(attempt.text[:tail.start()]) if tail else words[:-1]
        if new_words(words, self.scope, self.limit, finished=False) is None:
            attempt.died_on = "out of scope"
            return False
        problem = problem_so_far(attempt.text, self.scene, self.stage)
        if problem:
            attempt.died_on = problem
            return False
        return True

    def end(self, attempt: Attempt, finished: bool) -> None:
        """The whole line: clean (and the race told) or died_on set."""
        attempt.ended_ms = _ms_since(self.started)
        if not finished:
            attempt.died_on = "too long"
            return
        found = _few_enough(attempt.text, self.scope, self.limit, self.scene)
        if found is None:
            attempt.died_on = "out of scope"
            return
        problem = (problem_so_far(attempt.text, self.scene, self.stage)
                   or problem_when_whole(attempt.text, self.scene, self.stage))
        if problem:
            attempt.died_on = problem
            return
        attempt.new_words = found
        attempt.clean = True
        self.clean.set()


async def _run(model: Model, attempt: Attempt, system: str, user: str, settings: RaceSettings, check: _Check,
               regex: str | None = None) -> None:
    try:
        async with model.stream(system, user, settings.max_tokens, **({"regex": regex} if regex else {})) as stream:
            async for piece in stream.pieces():
                if not check.piece(attempt, piece):
                    return                  # leaving closes the connection, and the model server stops this line
            finished = stream.finished
        check.end(attempt, finished)
    except asyncio.CancelledError:
        if attempt.died_on is None:
            attempt.died_on = "cut off by the hard stop"
        raise
    except Exception as error:          # a failed attempt must never fail the turn: the others and the backup remain
        attempt.died_on = f"error: {type(error).__name__}"
    finally:
        if attempt.ended_ms is None:
            attempt.ended_ms = _ms_since(check.started)


async def _run_shared(model: Model, attempts: list[Attempt], system: str, user: str, settings: RaceSettings,
                      check: _Check) -> None:
    """All attempts as the replies of ONE request: each reply is checked as it streams, and judged when it ends."""
    live = {attempt.index for attempt in attempts}
    try:
        async with model.stream_many(system, user, settings.max_tokens, len(attempts)) as stream:
            async for index, piece, stopped in stream.choices():
                if index not in live:
                    continue                # this reply already died: the others keep streaming
                attempt = attempts[index]
                if piece is None:           # this reply ended
                    check.end(attempt, stopped)
                    live.discard(index)
                elif not check.piece(attempt, piece):
                    attempt.ended_ms = _ms_since(check.started)
                    live.discard(index)
                if not live:
                    return
        for index in live:                  # the stream ended without saying how these replies ended
            check.end(attempts[index], False)
        live.clear()
    except asyncio.CancelledError:
        _mark(attempts, live, "cut off by the hard stop", check.started)
        raise
    except Exception as error:          # a failed request must never fail the turn: the backup remains
        _mark(attempts, live, f"error: {type(error).__name__}", check.started)


def _mark(attempts: list[Attempt], live: set[int], reason: str, started: float) -> None:
    for index in live:
        if attempts[index].died_on is None:
            attempts[index].died_on = reason
        if attempts[index].ended_ms is None:
            attempts[index].ended_ms = _ms_since(started)


def _choose(attempts: list[Attempt], scene: Scene, stage: Stage, scope: Scope, limit: int,
            targets: frozenset[str] = frozenset()) -> tuple[str, str, list[str]]:
    best = None
    best_points = None
    for attempt in attempts:
        if not attempt.clean:
            continue
        other_new = [word for word in attempt.new_words if word not in targets]
        taught = len(attempt.new_words) - len(other_new)
        points = score(attempt.text, stage, scene.max_words, len(other_new)) + TARGET_BONUS * taught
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
    for piece in re.findall(r"[^.!?。！？]+[.!?。！？]", text):
        candidate = kept + piece
        if NOT_SPOKEN.search(candidate.strip()):
            break
        found = _few_enough(candidate, scope, limit, scene)
        if found is None:
            break
        if problem_so_far(candidate, scene, stage) or problem_when_whole(candidate, scene, stage):
            break
        kept, kept_new = candidate, found
    return kept.strip(), kept_new


def _few_enough(text: str, scope: Scope, limit: int, scene: Scene) -> list[str] | None:
    """A whole line's new words, or None if there are more than `limit` or more than max_new_percent of its words.
    Whole numbers only: an 8-word line at 25% may have 2, a 4-word line 1, a 3-word line none."""
    words = plain_words(text)
    found = new_words(words, scope, limit, finished=True)
    if found is None or len(found) * 100 > scene.max_new_percent * len(words):
        return None
    return found


def _ms_since(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
