"""test_chinese.py - the scope lock in Chinese: words split by jieba, the wrong script refused, English unchanged."""

import asyncio
import json
from pathlib import Path

import pytest

from fakes import FakeModel, Script
from scene_practice.dictionary import LearnerDictionary
from scene_practice.race import prompt_for, race
from scene_practice.rules import stage_of
from scene_practice.scene import load_scene
from scene_practice.words import make_scope, plain_words

SCENES = Path(__file__).resolve().parent.parent / "scenes"
KNOWN_ZH = {"你好", "我", "你", "是", "的", "很", "好", "要", "多少", "钱", "谢谢"}


def run_zh(model, conversation, known=KNOWN_ZH, scene_id="coffee_zh"):
    scene = load_scene(SCENES, scene_id)
    stage = stage_of(scene, conversation)
    scope = make_scope(set(known) | set(scene.scene_words) | set(plain_words(stage.learner_line)))
    system, user = prompt_for(scene, set(known), conversation, stage)
    return asyncio.run(race(model, scene, stage, scope, system, user))


ASKS_HOW = [{"who": "partner", "text": "你好！"}, {"who": "learner", "text": "你好！你好吗？"}]


def test_chinese_is_split_into_words_and_english_is_unchanged():
    assert plain_words("你好，我要一杯拿铁。") == ["你好", "我", "要", "一杯", "拿", "铁"]
    assert plain_words("Here's your Coffee!") == ["here's", "your", "coffee"]
    assert plain_words("OK，三十块") == ["ok", "三十块"]


def test_scenes_say_which_language_the_partner_speaks(tmp_path):
    assert load_scene(SCENES, "coffee").language == "en"
    assert load_scene(SCENES, "coffee_zh").language == "zh"
    raw = json.loads((SCENES / "coffee.json").read_text(encoding="utf-8"))
    (tmp_path / "bad.json").write_text(json.dumps(dict(raw, language="fr")), encoding="utf-8")
    with pytest.raises(ValueError):
        load_scene(tmp_path, "bad")


def test_a_clean_chinese_line_wins():
    model = FakeModel({0: Script(["我很", "好，", "谢谢！"]), 1: Script([]), 2: Script([])})
    turn = run_zh(model, ASKS_HOW)
    assert (turn.source, turn.line, turn.new_words) == ("race", "我很好，谢谢！", [])


def test_more_than_three_new_chinese_words_die():
    model = FakeModel({0: Script(["天气", "非常", "晴朗", "温暖", "舒适。"]), 1: Script([]), 2: Script([])})
    turn = run_zh(model, ASKS_HOW)
    assert turn.attempts[0].died_on == "out of scope"
    assert "晴朗" not in turn.line


@pytest.mark.parametrize("scene_id, text", [("coffee", "好的, thanks!"), ("coffee_zh", "はい、谢谢！")])
def test_the_wrong_script_is_refused_not_counted_as_new_words(scene_id, text):
    model = FakeModel({0: Script([text]), 1: Script([]), 2: Script([])})
    conversation = [{"who": "learner", "text": "Hi!" if scene_id == "coffee" else "你好！"}]
    turn = run_zh(model, conversation, known={"thanks", "hi", "你好", "谢谢"}, scene_id=scene_id)
    assert turn.attempts[0].died_on == "wrong language"


def test_an_unfinished_chinese_run_is_not_judged_until_it_ends():
    # "咖" alone is not a known word; it only becomes 咖啡 (a scene word) when the next character arrives.
    model = FakeModel({0: Script(["这是你的咖", "啡。"], delay_seconds=0.01), 1: Script([]), 2: Script([])})
    turn = run_zh(model, [{"who": "learner", "text": "你好！"}], known={"你好"})
    assert turn.attempts[0].died_on is None
    assert turn.line == "这是你的咖啡。"


def test_the_price_must_be_given_when_asked_with_a_chinese_question_mark():
    model = FakeModel({0: Script(["好的！"]), 1: Script(["三十块。"]), 2: Script([])})
    turn = run_zh(model, [{"who": "learner", "text": "多少钱？"}])
    assert turn.line == "三十块。"


def test_a_pasted_chinese_line_is_saved_as_its_words_and_as_a_short_phrase(tmp_path):
    dictionary = LearnerDictionary(str(tmp_path / "d.sqlite3"))
    dictionary.add_learner("lin")
    dictionary.add_entries("lin", ["我要一杯拿铁", "Here you go"])
    assert dictionary.entries("lin") == {"我", "要", "一杯", "拿", "铁", "here you go"}


def test_the_english_prompt_keeps_its_measured_wording():
    scene = load_scene(SCENES, "coffee")
    system, _ = prompt_for(scene, set(), [], stage_of(scene, []))
    assert system.startswith("You play the other person in a short spoken English scene with a Mandarin-speaking "
                             "adult beginner.")
    zh = load_scene(SCENES, "coffee_zh")
    system_zh, _ = prompt_for(zh, set(), [], stage_of(zh, []))
    assert "spoken Mandarin Chinese scene with an English-speaking" in system_zh
    assert "simplified Chinese characters only" in system_zh
