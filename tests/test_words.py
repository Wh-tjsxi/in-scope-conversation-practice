"""test_words.py - splitting words and the scope check (longest match, phrases, streaming tails, the new-word limit)."""

from scene_practice.words import contains_phrase, make_scope, new_words, plain_words, sentences_of


def test_plain_words_lowers_and_straightens_apostrophes():
    assert plain_words("Here\u2019s your Coffee!") == ["here's", "your", "coffee"]


def test_sentences_of_keeps_only_finished_sentences():
    assert sentences_of("Hi there! Here is your") == ["hi there"]


def test_contains_phrase_matches_whole_words_only():
    assert contains_phrase("Have a nice day!", "nice day")
    assert not contains_phrase("Nicely done", "nice")


def test_a_line_inside_the_scope_has_no_new_words():
    scope = make_scope(["hi", "here you go", "coffee"])
    assert new_words(plain_words("Hi! Here you go, coffee."), scope, 0, finished=True) == []


def test_a_phrase_counts_as_one_entry_even_when_its_words_are_unknown_alone():
    scope = make_scope(["here you go"])
    assert new_words(["here", "you", "go"], scope, 0, finished=True) == []
    assert new_words(["you"], scope, 0, finished=True) is None


def test_new_words_are_listed_up_to_the_limit_then_the_line_fails():
    scope = make_scope(["the", "coffee"])
    assert new_words(["the", "hot", "coffee"], scope, 1, finished=True) == ["hot"]
    assert new_words(["the", "hot", "black", "coffee"], scope, 1, finished=True) is None


def test_a_streaming_tail_that_may_become_a_phrase_is_not_judged_yet():
    scope = make_scope(["here you go"])
    assert new_words(["here", "you"], scope, 0, finished=False) == []
    assert new_words(["here", "you"], scope, 0, finished=True) is None


def test_an_empty_scope_entry_is_ignored():
    scope = make_scope(["", "...", "ok"])
    assert scope.entries == frozenset({"ok"})
