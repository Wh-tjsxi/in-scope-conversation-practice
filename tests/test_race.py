"""test_race.py - one partner turn with a stand-in model: what wins, what dies, and that the hard stop always holds."""

import asyncio
import time
from dataclasses import replace
from pathlib import Path

import pytest

from fakes import FakeModel, Script
from scene_practice.race import JOBS, RaceSettings, prompt_for, race
from scene_practice.rules import stage_of
from scene_practice.scene import load_scene
from scene_practice.words import make_scope, new_words, plain_words

SCENES = Path(__file__).resolve().parent.parent / "scenes"
KNOWN = {"hi", "hello", "thanks", "thank you", "good", "okay", "great", "you", "your", "is", "it", "a", "the", "i",
         "am", "and", "fine", "how", "are", "here", "nice", "have", "day", "bye"}
FAST = RaceSettings(hard_stop_seconds=0.5, extra_wait_seconds=0.05)


def run_turn(model, conversation, known=KNOWN, settings=FAST, max_new_words=0, max_new_percent=100):
    scene = replace(load_scene(SCENES, "coffee"), max_new_words=max_new_words, max_new_percent=max_new_percent)
    stage = stage_of(scene, conversation)
    scope = make_scope(set(known) | set(scene.scene_words) | set(plain_words(stage.learner_line)))
    system, user = prompt_for(scene, set(known), conversation, stage)
    return asyncio.run(race(model, scene, stage, scope, system, user, settings))


OPENING = [{"who": "partner", "text": "Here is your coffee."}, {"who": "learner", "text": "Thanks! How are you?"}]


def test_learners_in_a_scene_share_the_whole_prompt_up_to_their_own_words():
    """vLLM reuses a cached prompt only up to the first different token, so the learner's words must come last."""
    scene = load_scene(SCENES, "coffee")
    stage = stage_of(scene, OPENING)
    first, _ = prompt_for(scene, KNOWN, OPENING, stage)
    second, _ = prompt_for(scene, KNOWN | {"apple"}, OPENING, stage)
    shared = next(i for i, (a, b) in enumerate(zip(first, second)) if a != b)
    assert '"learner_knows": [' in first[:shared]            # they differ only inside the word list...
    assert first.rstrip().endswith("]}")                      # ...which is the last thing in the prompt
    assert first.index('"learner_knows"') > first.index('"scene_words"') > 0


@pytest.mark.parametrize("scene_id", ["coffee", "coffee_zh"])
def test_every_backup_line_uses_only_the_scenes_own_words(scene_id):
    """A backup line is the last resort when no attempt fits: it must fit even a learner who knows nothing, or the
    server serves new words past the allowance (found by the browser end-to-end run, 2026-12-22)."""
    scene = load_scene(SCENES, scene_id)
    scope = make_scope(set(scene.scene_words))
    for stage, lines in scene.backup_lines.items():
        for line in lines:
            assert new_words(plain_words(line), scope, 0, finished=True) == [], (scene_id, stage, line)


def test_a_clean_line_wins():
    model = FakeModel({0: Script(["I'm ", "good, ", "thanks!"]), 1: Script(["Great!"]), 2: Script(["Okay."])})
    turn = run_turn(model, OPENING)
    assert turn.source == "race"
    assert turn.line in ("I'm good, thanks!", "Great!", "Okay.")
    assert turn.new_words == []


def test_an_out_of_scope_attempt_dies_and_its_connection_closes():
    model = FakeModel({0: Script(["Splendid ", "magnificent ", "weather"], delay_seconds=0.01),
                       1: Script(["I'm good, thanks!"]), 2: Script(["Okay."])})
    turn = run_turn(model, OPENING)
    assert turn.attempts[0].died_on == "out of scope"
    assert 0 in model.closed
    assert "splendid" not in turn.line.lower()


def test_with_no_allowance_not_one_word_outside_the_dictionary_is_allowed():
    model = FakeModel({0: Script(["I'm ", "great, ", "really!"]), 1: Script([]), 2: Script([])})
    turn = run_turn(model, OPENING)
    assert turn.attempts[0].died_on == "out of scope"
    assert "really" not in turn.line.lower()


def test_a_scene_may_allow_new_words_and_each_is_reported():
    model = FakeModel({0: Script(["I'm ", "great, ", "really!"]), 1: Script([]), 2: Script([])})
    turn = run_turn(model, OPENING, max_new_words=1)
    assert turn.line == "I'm great, really!"
    assert turn.new_words == ["really"]


def test_new_words_may_be_at_most_the_scenes_share_of_the_line():
    allowed = Script(["Thanks, and you have a really lovely day!"])          # 8 words, 2 new: 25% exactly
    too_many = Script(["Thanks, and you have a really lovely sunny day!"])   # 9 words, 3 new: within 3, over 25%
    short = Script(["I'm great, really!"])                                   # 3 words, 1 new: over 25%
    turn = run_turn(FakeModel({0: allowed, 1: too_many, 2: short}), OPENING, max_new_words=3, max_new_percent=25)
    assert turn.line == "Thanks, and you have a really lovely day!"
    assert turn.new_words == ["really", "lovely"]
    assert turn.attempts[1].died_on == "out of scope"
    assert turn.attempts[2].died_on == "out of scope"


def test_the_coffee_scene_allows_three_new_words_and_a_quarter_of_the_line():
    scene = load_scene(SCENES, "coffee")
    assert (scene.max_new_words, scene.max_new_percent) == (3, 25)


def test_the_scope_is_the_learners_own_dictionary():
    line = Script(["Nice ", "day!"])
    knows_it = run_turn(FakeModel({0: line, 1: Script([]), 2: Script([])}), OPENING)
    knows_little = run_turn(FakeModel({0: line, 1: Script([]), 2: Script([])}), OPENING, known={"hi"})
    assert knows_it.line == "Nice day!"
    assert knows_little.line != "Nice day!" and knows_little.attempts[0].died_on == "out of scope"


def test_the_hard_stop_holds_against_a_slow_model():
    slow = Script(["I'm ", "good, ", "thanks", "!"], delay_seconds=0.4)
    model = FakeModel({0: slow, 1: slow, 2: slow})
    started = time.monotonic()
    turn = run_turn(model, OPENING)
    assert time.monotonic() - started < FAST.hard_stop_seconds + 0.3
    assert turn.source in ("clean start", "backup")
    assert all(a.died_on == "cut off by the hard stop" for a in turn.attempts)


def test_a_finished_sentence_is_kept_when_the_rest_dies():
    model = FakeModel({0: Script(["Okay! ", "Splendid ", "weather"]), 1: Script([]), 2: Script([])})
    turn = run_turn(model, OPENING)
    assert (turn.source, turn.line) == ("clean start", "Okay!")


def test_when_every_attempt_fails_the_backup_line_is_used():
    model = FakeModel({index: Script([], fail=ConnectionError("down")) for index in range(3)})
    turn = run_turn(model, OPENING)
    assert turn.source == "backup"
    assert turn.line == "Sorry, I don't know."     # the first backup line: every backup line uses only scene words
    assert turn.new_words == []
    assert all(a.died_on == "error: ConnectionError" for a in turn.attempts)


def test_a_line_cut_by_max_tokens_never_wins_whole():
    model = FakeModel({0: Script(["I'm good"], finished=False), 1: Script([]), 2: Script([])})
    turn = run_turn(model, OPENING)
    assert turn.attempts[0].died_on == "too long"
    assert turn.source != "race"


def test_a_repeat_is_refused():
    model = FakeModel({0: Script(["Here is your coffee."]), 1: Script(["Great!"]), 2: Script([])})
    turn = run_turn(model, OPENING)
    assert turn.line == "Great!"


def test_after_goodbye_no_new_words_are_allowed():
    goodbye = [{"who": "partner", "text": "Here is your coffee."}, {"who": "learner", "text": "Thanks, bye!"}]
    model = FakeModel({0: Script(["Bye, ", "friend!"]), 1: Script(["Bye! Have a nice day!"]), 2: Script([])})
    turn = run_turn(model, goodbye)
    assert turn.attempts[0].died_on == "out of scope"
    assert turn.line == "Bye! Have a nice day!"


def test_every_attempt_shares_the_prompt_and_only_the_job_differs():
    model = FakeModel({0: Script(["Okay."]), 1: Script(["Great!"]), 2: Script(["Good!"])})
    run_turn(model, OPENING)
    assert len({system for system, _ in model.seen}) == 1                     # one system prompt for all attempts
    shared, jobs = set(), set()
    for _, user in model.seen:
        start, job = user.rsplit("\n\n", 1)
        shared.add(start)
        jobs.add(job)
    assert len(shared) == 1                                                  # the same turn, word for word ...
    assert jobs == set(JOBS)                                                 # ... and only the last line differs


@pytest.mark.parametrize("bad", ["Mia: Hello", "It's 3 dollars."])
def test_unspoken_text_never_wins(bad):
    model = FakeModel({0: Script([bad]), 1: Script([]), 2: Script([])})
    turn = run_turn(model, OPENING)
    assert turn.line != bad
