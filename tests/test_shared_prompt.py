"""test_shared_prompt.py - the n=3 switch: one request, three replies sharing one read of the prompt, same checks."""

import asyncio
import json
import time

import httpx

from fakes import FakeModel, Script
from scene_practice.model import VllmModel
from scene_practice.race import JOBS, RaceSettings
from test_chinese import run_zh
from test_race import OPENING, run_turn

SHARED = RaceSettings(hard_stop_seconds=0.5, extra_wait_seconds=0.05, shared_prompt=True)


def test_the_client_asks_for_n_replies_and_splits_them_by_index():
    sent = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        events = [{"choices": [{"index": 0, "delta": {"content": "Hi"}, "finish_reason": None}]},
                  {"choices": [{"index": 1, "delta": {"content": "Okay"}, "finish_reason": None}]},
                  {"choices": [{"index": 1, "delta": {"content": "!"}, "finish_reason": "stop"}]},
                  {"choices": [{"index": 0, "delta": {}, "finish_reason": "length"}]}]
        body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
        return httpx.Response(200, text=body)

    async def go():
        model = VllmModel("http://x", "t", transport=httpx.MockTransport(answer))
        async with model.stream_many("system", "user", 20, 3) as stream:
            got = [item async for item in stream.choices()]
        await model.close()
        return got

    assert asyncio.run(go()) == [(0, "Hi", False), (1, "Okay", False), (1, "!", False), (1, None, True),
                                 (0, None, False)]
    assert sent[0]["n"] == 3


def test_one_request_carries_all_three_attempts_and_a_clean_reply_wins():
    model = FakeModel({0: Script(["I'm ", "good, ", "thanks!"]), 1: Script(["Great!"]), 2: Script(["Okay."])})
    turn = run_turn(model, OPENING, settings=SHARED)
    assert model.many == [3] and model.opened == ["many"] and model.closed == ["many"]
    assert model.seen[0][1].endswith(JOBS[0])
    assert turn.source == "race" and turn.line in ("I'm good, thanks!", "Great!", "Okay.")


def test_a_reply_that_breaks_scope_dies_while_the_others_go_on():
    model = FakeModel({0: Script(["Splendid ", "magnificent ", "weather"], delay_seconds=0.01),
                       1: Script(["I'm good, ", "thanks!"], delay_seconds=0.02), 2: Script([])})
    turn = run_turn(model, OPENING, settings=SHARED)
    assert turn.attempts[0].died_on == "out of scope"
    assert turn.line == "I'm good, thanks!"


def test_a_reply_cut_by_max_tokens_never_wins_whole():
    model = FakeModel({0: Script(["Okay, I am fine and you"], finished=False), 1: Script([]), 2: Script([])})
    turn = run_turn(model, OPENING, settings=SHARED)
    assert turn.attempts[0].died_on == "too long"


def test_the_hard_stop_holds_against_a_slow_shared_request():
    model = FakeModel({i: Script(["Okay ", "you ", "have ", "a ", "nice ", "day."], delay_seconds=0.2)
                       for i in range(3)})
    started = time.monotonic()
    turn = run_turn(model, OPENING, settings=SHARED)
    assert time.monotonic() - started < 0.7
    assert all(a.died_on == "cut off by the hard stop" for a in turn.attempts)


def test_a_failed_shared_request_falls_back_to_the_backup_line():
    model = FakeModel({0: Script([], fail=RuntimeError("down")), 1: Script([]), 2: Script([])})
    turn = run_turn(model, OPENING, settings=SHARED)
    assert turn.source == "backup"
    assert all(a.died_on == "error: RuntimeError" for a in turn.attempts)


def test_a_finished_chinese_sentence_is_kept_when_the_rest_breaks_scope():
    model = FakeModel({0: Script(["好的！", "天气非常晴朗温暖舒适美丽"], finished=False), 1: Script([]), 2: Script([])})
    turn = run_zh(model, [{"who": "learner", "text": "你好！"}])
    assert (turn.source, turn.line) == ("clean start", "好的！")
