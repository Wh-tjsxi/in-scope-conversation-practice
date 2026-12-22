"""test_meanings.py - a short meaning for each new word, from the shipped tables (CC-CEDICT, ECDICT), and /talk
sending them with the partner's line."""

import gzip
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fakes import FakeModel, Script
from scene_practice import meanings
from scene_practice.app import create_app
from scene_practice.dictionary import LearnerDictionary
from scene_practice.meanings import MAX_CHARACTERS, meaning, meanings_for
from scene_practice.race import RaceSettings
from scene_practice.scene import load_scene
from scene_practice.words import plain_words

ROOT = Path(__file__).resolve().parent.parent
SCENES = ROOT / "scenes"
TOKEN = "test-token"


@pytest.mark.parametrize("word, expected", [
    ("纸巾", "zhǐ jīn · paper towel; napkin"),
    ("你好", "nǐ hǎo · hello; hi"),
    ("要", "yào · to want; to need; to ask for"),            # the everyday reading, not yāo "to coerce"
    ("冰", "bīng · ice; to chill sth"),                       # no measure-word note ("CL:块")
    ("一杯", "yī bēi · one + cup"),                           # not listed: put together from its characters
])
def test_chinese_to_english(word, expected):
    assert meaning(word, "zh", "en") == expected


@pytest.mark.parametrize("word, expected", [
    ("napkin", "餐巾; 餐巾纸; 尿布"),
    ("Napkin", "餐巾; 餐巾纸; 尿布"),                         # any case
    ("napkins", "餐巾; 餐巾纸（napkin）"),                    # an inflection: its lemma's meaning, then the lemma
    ("went", "去; 走（go）"),
    ("i'm", "我是"),
    ("i\u2019m", "我是"),                                     # a curly apostrophe
    ("here's", "在这里 + 是（here is）"),
])
def test_english_to_chinese(word, expected):
    assert meaning(word, "en", "zh") == expected


@pytest.mark.parametrize("word, languages", [
    ("qzxv", ("en", "zh")), ("", ("en", "zh")), ("鿿鿿", ("zh", "en")), ("纸巾", ("zh", "fr")), ("napkin", ("en", "en")),
])
def test_nothing_found_is_none(word, languages):
    assert meaning(word, *languages) is None


def test_every_meaning_is_short():
    """Every entry of both tables, as meaning() gives it, fits MAX_CHARACTERS."""
    for (source, target), name in meanings.TABLES.items():
        with gzip.open(ROOT / "data" / "meanings" / name, "rt", encoding="utf-8") as lines:
            words = [line.split("\t", 1)[0] for line in lines]
        assert len(words) > 50_000
        assert all(len(meaning(word, source, target) or "x" * 99) <= MAX_CHARACTERS for word in words)


@pytest.mark.parametrize("scene_id", ["coffee", "coffee_zh"])
def test_every_scene_word_has_a_meaning(scene_id):
    """The scene's own words are what a partner line is made of: each single word has a meaning."""
    scene = load_scene(SCENES, scene_id)
    words = {word for phrase in scene.scene_words for word in plain_words(phrase)}
    missing = [word for word in words if meaning(word, scene.language, meanings.NATIVE[scene.language]) is None]
    assert missing == []


def test_meanings_for_is_in_the_learners_language_and_skips_unknown_words():
    assert meanings_for(["napkin", "napkin", "qzxv"], "en") == {"napkin": "餐巾; 餐巾纸; 尿布"}
    assert meanings_for(["纸巾"], "zh") == {"纸巾": "zhǐ jīn · paper towel; napkin"}
    assert meanings_for(["napkin"], "fr") == {}


def test_a_missing_table_gives_no_meanings_not_an_error(tmp_path, monkeypatch):
    monkeypatch.setenv("SCENE_MEANINGS_DIR", str(tmp_path))
    meanings._table.cache_clear()
    try:
        with pytest.warns(UserWarning, match="no meanings"):
            assert meaning("napkin", "en", "zh") is None
    finally:
        monkeypatch.delenv("SCENE_MEANINGS_DIR")
        meanings._table.cache_clear()


def _client(tmp_path, line):
    model = FakeModel({i: Script([line]) for i in range(3)})
    dictionary = LearnerDictionary(str(tmp_path / "learners.sqlite3"))
    app = create_app(model, dictionary, SCENES, TOKEN, RaceSettings(hard_stop_seconds=0.5, extra_wait_seconds=0.05))
    return TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})


def test_talk_sends_a_meaning_for_each_new_word_and_lesson_word(tmp_path):
    with _client(tmp_path, "Hi! Here is your napkin and your receipt.") as client:
        client.post("/learners", json={"learner_id": "lin"})
        client.post("/learners/lin/entries", json={"entries": ["hi", "and"]})
        client.post("/learners/lin/material", json={"text": "napkin napkin", "scene_id": "coffee"})
        body = client.post("/talk", json={"learner_id": "lin", "scene_id": "coffee", "conversation": []}).json()
    assert body["line"] == "Hi! Here is your napkin and your receipt."
    assert sorted(body["new_words"]) == ["napkin", "receipt"] and body["target_words"] == ["napkin"]
    assert body["meanings"] == {"napkin": "餐巾; 餐巾纸; 尿布", "receipt": meaning("receipt", "en", "zh")}
    assert body["meanings"]["receipt"]


def test_talk_in_chinese_sends_english_meanings(tmp_path):
    with _client(tmp_path, "这是你的纸巾。") as client:
        client.post("/learners", json={"learner_id": "lin"})
        body = client.post("/talk", json={"learner_id": "lin", "scene_id": "coffee_zh", "conversation": []}).json()
    assert body["new_words"] == ["纸巾"]
    assert body["meanings"] == {"纸巾": "zhǐ jīn · paper towel; napkin"}


def test_a_line_with_no_new_word_has_no_meanings(tmp_path):
    with _client(tmp_path, "Here is your coffee.") as client:
        client.post("/learners", json={"learner_id": "lin"})
        body = client.post("/talk", json={"learner_id": "lin", "scene_id": "coffee", "conversation": []}).json()
    assert body["new_words"] == [] and body["meanings"] == {}
