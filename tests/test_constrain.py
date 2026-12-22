"""test_constrain.py - scope-constrained decoding: the learner's scope as a pattern, sent to vLLM, and the test switch."""

import asyncio
import json
import re
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from fakes import FakeModel, Script
from scene_practice.app import create_app
from scene_practice.dictionary import LearnerDictionary
from scene_practice.model import VllmModel
from scene_practice.race import RaceSettings
from scene_practice.scope_grammar import scope_regex
from test_race import FAST, run_turn

SCENES = Path(__file__).resolve().parent.parent / "scenes"
TOKEN = "test-token"
ENTRIES = {"hi", "here is your", "coffee", "enjoy", "i'm", "good", "thanks", "and you", "good, thanks"}


def matches(line: str) -> bool:
    return re.fullmatch(scope_regex(ENTRIES, max_words=8), line) is not None   # Python re reads this subset alike


def test_allowed_lines_match():
    for line in ("Hi! Here is your coffee.", "Here is your coffee. Enjoy!", "I'm good, thanks. And you?",
                 "Good, thanks!"):
        assert matches(line), line


def test_out_of_scope_or_unspoken_lines_do_not_match():
    # a new word; a word that is known only inside a phrase ("here"); digits; no end mark; three sentences
    for line in ("Here is your tea.", "Here!", "Hi 3 coffee.", "Hi coffee", "Hi. Hi. Hi."):
        assert not matches(line), line


def test_no_pattern_for_chinese_or_nothing_allowed():
    assert scope_regex({"你好"}, 8, "zh") is None
    assert scope_regex(set(), 8) is None


def test_vllm_gets_the_pattern_as_structured_outputs():
    seen = {}

    def answer(request):
        seen.update(json.loads(request.content))
        return httpx.Response(200, text='data: {"choices": [{"delta": {"content": "Hi."}, "finish_reason": "stop"}]}\n\n'
                                        "data: [DONE]\n\n")

    async def go():
        model = VllmModel("http://x", "t", transport=httpx.MockTransport(answer))
        async with model.stream("s", "u", 20, regex="Hi[.]") as stream:
            [p async for p in stream.pieces()]
        await model.close()

    asyncio.run(go())
    assert seen["structured_outputs"] == {"regex": "Hi[.]"}


def test_the_race_sends_the_pattern_only_when_constrained():
    conversation = [{"who": "learner", "text": "Hi!"}]
    plain = FakeModel({0: Script(["Hi!"])})
    run_turn(plain, conversation, settings=FAST)
    assert plain.regexes and all(regex is None for regex in plain.regexes)

    constrained = FakeModel({0: Script(["Hi!"])})
    turn = run_turn(constrained, conversation, settings=RaceSettings(hard_stop_seconds=0.5, extra_wait_seconds=0.05,
                                                                     attempts=1, constrain=True))
    assert len(constrained.regexes) == 1 and constrained.regexes[0]
    assert turn.line == "Hi!" and turn.source == "race"


def test_test_settings_exists_only_when_switched_on(tmp_path):
    model = FakeModel({0: Script(["Hi!"])})
    for knobs, status in ((False, 404), (True, 200)):
        dictionary = LearnerDictionary(str(tmp_path / f"{knobs}.sqlite3"))
        app = create_app(model, dictionary, SCENES, TOKEN, FAST, test_knobs=knobs)
        with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
            answer = client.post("/test-settings", json={"attempts": 1, "constrain": True, "max_turns": 24})
            assert answer.status_code == status
            if knobs:
                assert answer.json()["settings"]["attempts"] == 1 and answer.json()["max_turns"] == 24
        dictionary.close()
