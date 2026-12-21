"""test_dictionary.py - each learner's known words: created, added, normalised, kept apart, and refused when invalid."""

import pytest

from scene_practice.dictionary import LearnerDictionary, UnknownLearner


@pytest.fixture
def dictionary(tmp_path):
    store = LearnerDictionary(str(tmp_path / "learners.sqlite3"))
    yield store
    store.close()


def test_a_new_learner_knows_nothing(dictionary):
    dictionary.add_learner("lin")
    assert dictionary.entries("lin") == set()


def test_entries_are_normalised_and_counted_once(dictionary):
    dictionary.add_learner("lin")
    assert dictionary.add_entries("lin", ["Coffee", "coffee ", "Here\u2019s  your", "", "!!"]) == 2
    assert dictionary.entries("lin") == {"coffee", "here's your"}
    assert dictionary.add_entries("lin", ["coffee"]) == 0


def test_learners_are_kept_apart(dictionary):
    dictionary.add_learner("lin")
    dictionary.add_learner("ana")
    dictionary.add_entries("lin", ["tea"])
    assert dictionary.entries("ana") == set()


def test_adding_a_learner_twice_keeps_their_words(dictionary):
    dictionary.add_learner("lin")
    dictionary.add_entries("lin", ["tea"])
    dictionary.add_learner("lin")
    assert dictionary.entries("lin") == {"tea"}


def test_an_unknown_learner_is_refused(dictionary):
    with pytest.raises(UnknownLearner):
        dictionary.entries("nobody")
    with pytest.raises(UnknownLearner):
        dictionary.add_entries("nobody", ["tea"])


@pytest.mark.parametrize("bad_id", ["", "a b", "../x", "x" * 65, "名字"])
def test_a_bad_learner_id_is_refused(dictionary, bad_id):
    with pytest.raises(ValueError):
        dictionary.add_learner(bad_id)


def test_words_survive_a_restart(tmp_path):
    path = str(tmp_path / "learners.sqlite3")
    first = LearnerDictionary(path)
    first.add_learner("lin")
    first.add_entries("lin", ["tea"])
    first.close()
    second = LearnerDictionary(path)
    assert second.entries("lin") == {"tea"}
    second.close()
