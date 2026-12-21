"""test_scene_rules.py - loading a scene file and the scene rules: stage, goodbyes, repeats, handovers, facts, backups."""

import json
from pathlib import Path

import pytest

from scene_practice.rules import backup_line, problem_so_far, problem_when_whole, stage_of
from scene_practice.scene import load_scene
from scene_practice.words import make_scope, plain_words

SCENES = Path(__file__).resolve().parent.parent / "scenes"


@pytest.fixture
def coffee():
    return load_scene(SCENES, "coffee")


def talk(*lines):
    """Alternating turns, partner first: talk("Here is your coffee.", "Thanks!")."""
    turns = []
    for number, text in enumerate(lines):
        turns.append({"who": "partner" if number % 2 == 0 else "learner", "text": text})
    return turns


def test_the_coffee_scene_loads(coffee):
    assert coffee.partner_name == "Mia"
    assert coffee.facts[0].say == "three dollars"


@pytest.mark.parametrize("scene_id", ["../coffee", "Coffee", "missing"])
def test_an_unknown_or_unsafe_scene_id_is_not_found(scene_id):
    with pytest.raises(FileNotFoundError):
        load_scene(SCENES, scene_id)


def test_a_scene_file_with_a_missing_field_is_refused(tmp_path):
    raw = json.loads((SCENES / "coffee.json").read_text(encoding="utf-8"))
    del raw["backup_lines"]["after_goodbye"]
    (tmp_path / "broken.json").write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError):
        load_scene(tmp_path, "broken")


def test_the_stage_follows_the_talk(coffee):
    stage = stage_of(coffee, talk("Here is your coffee.", "How much is it?"))
    assert stage.handed_over and stage.learner_asked and not stage.learner_goodbye
    assert stage.said_before == ("here is your coffee",)


def test_no_goodbye_before_the_learner_says_it(coffee):
    stage = stage_of(coffee, talk("Here is your coffee.", "Thanks!"))
    assert problem_so_far("Bye!", coffee, stage) == "early goodbye"
    stage = stage_of(coffee, talk("Here is your coffee.", "Thanks, bye!"))
    assert problem_so_far("Bye!", coffee, stage) is None


def test_no_line_said_twice(coffee):
    stage = stage_of(coffee, talk("Here is your coffee.", "Thanks!"))
    assert problem_so_far("Here is your coffee.", coffee, stage) in ("repeat", "second handover")
    assert problem_so_far("Enjoy!", coffee, stage) is None


def test_no_second_handover_unless_the_learner_mentions_an_item(coffee):
    stage = stage_of(coffee, talk("Here is your coffee.", "Thanks!"))
    assert problem_so_far("Here you go.", coffee, stage) == "second handover"
    stage = stage_of(coffee, talk("Here is your coffee.", "Can I get some milk?"))
    assert problem_so_far("Here you go.", coffee, stage) is None


def test_no_question_after_a_goodbye(coffee):
    stage = stage_of(coffee, talk("Here is your coffee.", "Bye!"))
    assert problem_so_far("Bye! Coming back?", coffee, stage) == "question after goodbye"


def test_text_that_is_not_spoken_is_refused(coffee):
    stage = stage_of(coffee, [])
    assert problem_so_far("Mia: Hello", coffee, stage) == "not a spoken line"
    assert problem_so_far("It's 3 dollars", coffee, stage) == "not a spoken line"


def test_an_asked_fact_must_be_given(coffee):
    stage = stage_of(coffee, talk("Here is your coffee.", "How much is it?"))
    assert problem_when_whole("Okay!", coffee, stage) == "fact not given"
    assert problem_when_whole("It's three dollars.", coffee, stage) is None


def test_the_backup_line_fits_the_stage_and_is_fresh(coffee):
    knows_everything = make_scope(plain_words(json.dumps(coffee.backup_lines)))
    assert backup_line(coffee, stage_of(coffee, []), knows_everything) == "Okay! Here is your coffee."
    stage = stage_of(coffee, talk("Here is your coffee.", "Bye!"))
    assert backup_line(coffee, stage, knows_everything) == "Bye! See you!"
    stage = stage_of(coffee, talk("Here is your coffee.", "Thanks!", "Bye! See you!", "See you!"))
    assert backup_line(coffee, stage, knows_everything) == "Goodbye!"


def test_the_backup_line_stays_inside_the_learners_words(coffee):
    stage = stage_of(coffee, talk("Here is your coffee.", "Bye!"))
    assert backup_line(coffee, stage, make_scope(["bye"])) == "Bye!"
