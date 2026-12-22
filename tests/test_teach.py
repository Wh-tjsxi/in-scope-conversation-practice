"""test_teach.py - with lesson words: which attempts teach, the scene's offer frames fit every learner, and the race
waits a little longer only for an attempt that is already saying a lesson word."""

import asyncio
import time
from pathlib import Path

import pytest

from fakes import FakeModel, Script
from scene_practice.race import JOBS, OFFER_JOB, USE_JOB, RaceSettings, _few_enough, jobs_for, prompt_for, race
from scene_practice.rules import stage_of
from scene_practice.scene import TEACH_SLOT, load_scene
from scene_practice.words import make_scope, plain_words

SCENES = Path(__file__).resolve().parent.parent / "scenes"
LESSON = {"coffee": ["napkin", "croissant", "spoon", "receipt", "straw"],
          "coffee_zh": ["纸巾", "蛋糕", "勺子", "收据", "吸管"]}
SETTINGS = RaceSettings(hard_stop_seconds=1.0, extra_wait_seconds=0.1, teach_wait_seconds=0.3)


@pytest.mark.parametrize("scene_id", sorted(LESSON))
def test_every_offer_frame_fits_a_learner_who_knows_nothing_yet(scene_id):
    """Only the scene's own words around the lesson word: the lesson word is the line's one new word, within the
    allowance (count and share), so a frame fits every learner."""
    scene = load_scene(SCENES, scene_id)
    assert scene.teach_frames
    scope = make_scope(set(scene.scene_words))
    for frame in scene.teach_frames:
        for word in LESSON[scene_id]:
            assert _few_enough(frame.replace(TEACH_SLOT, word), scope, scene.max_new_words, scene) == [word]


def test_which_attempts_teach():
    scene = load_scene(SCENES, "coffee")
    hello, bye = stage_of(scene, []), stage_of(scene, [{"who": "learner", "text": "Bye!"}])
    lesson = {"napkin"}
    assert jobs_for(scene, hello, set(), SETTINGS) == list(JOBS)                        # no lesson: as before
    assert jobs_for(scene, hello, lesson, SETTINGS) == [JOBS[0], USE_JOB, OFFER_JOB]
    two = RaceSettings(attempts=2)                                                      # fewer attempts when busy
    assert jobs_for(scene, hello, lesson, two) == [JOBS[0], OFFER_JOB]
    assert jobs_for(scene, hello, lesson, RaceSettings(attempts=1)) == [JOBS[0]]        # one always just answers
    assert jobs_for(scene, hello, lesson, RaceSettings(teach_attempts=0)) == list(JOBS)
    assert jobs_for(scene, bye, lesson, SETTINGS) == list(JOBS)                         # nothing new after goodbye


def run(model, targets=frozenset({"napkin"}), settings=SETTINGS):
    scene = load_scene(SCENES, "coffee")
    stage = stage_of(scene, [])
    known = {"hi", "okay", "great"}
    scope = make_scope(known | set(scene.scene_words))
    system, user = prompt_for(scene, known, [], stage, sorted(targets))
    started = time.monotonic()
    turn = asyncio.run(race(model, scene, stage, scope, system, user, settings, frozenset(targets)))
    return turn, time.monotonic() - started


def test_only_the_offer_job_shows_the_frames():
    model = FakeModel({})
    run(model)
    with_frames = [user for _, user in model.seen if "Would you like one ___?" in user]
    assert len(with_frames) == 1 and OFFER_JOB in with_frames[0]


SAID_EARLY = ["Okay! ", "One ", "napkin", ", ", "would ", "you ", "like ", "one", "?"]   # "napkin" at 0.06 s
OFFER = ["Okay! ", "Would ", "you ", "like ", "one ", "napkin", "?"]                     # "napkin" at the end


def test_the_race_waits_for_an_attempt_already_saying_a_lesson_word():
    """The plain line is clean first; the offer has said "napkin" and ends after the usual extra wait: it still wins."""
    model = FakeModel({0: Script(["Okay!"]), 2: Script(SAID_EARLY, delay_seconds=0.02)})
    turn, _ = run(model)
    assert turn.line == "Okay! One napkin, would you like one?" and turn.target_words == ["napkin"]
    assert [a.teach for a in turn.attempts] == [False, True, True]


def test_no_lesson_word_yet_means_no_longer_wait():
    """An attempt that has not said a lesson word is cut at the usual extra wait, as before."""
    model = FakeModel({0: Script(["Okay!"]), 2: Script(OFFER, delay_seconds=0.04)})
    turn, took = run(model)
    assert turn.line == "Okay!" and took < 0.2
    assert turn.attempts[2].died_on == "cut off by the hard stop"


def test_with_unsaid_the_race_also_waits_for_a_teaching_attempt_still_on_its_way():
    model = FakeModel({0: Script(["Okay!"]), 2: Script(OFFER, delay_seconds=0.04)})
    turn, _ = run(model, settings=RaceSettings(hard_stop_seconds=1.0, extra_wait_seconds=0.1, teach_wait_seconds=0.4,
                                               teach_wait_unsaid=True))
    assert turn.line == "Okay! Would you like one napkin?" and turn.target_words == ["napkin"]


def test_the_longer_wait_never_passes_its_own_limit():
    model = FakeModel({0: Script(["Okay!"]), 2: Script(["Napkin"] + [" "] * 60, delay_seconds=0.02)})
    turn, took = run(model)
    assert turn.line == "Okay!" and 0.25 < took < 0.45


def test_no_lesson_means_no_longer_wait_even_for_a_slow_attempt():
    model = FakeModel({0: Script(["Okay!"]),
                       2: Script(["Would ", "you ", "like ", "one ", "napkin", "?"], delay_seconds=0.04)})
    turn, took = run(model, targets=frozenset())
    assert turn.line == "Okay!" and took < 0.2
    assert plain_words(turn.line) == ["okay"]
