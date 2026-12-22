"""test_turn.py - a whole spoken turn in one request (POST /learners/{id}/turn): the API hears the clip, answers with the
same checked line /talk would, and streams the partner's voice from the voice GPU (scene_practice/voicing.py); the
website passes it through with its owner check and limits (web/dev_server.py)."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from fakes import FakeModel, Script
from test_hear import FakeHearing, wav
from test_tts_front import Chunks
from scene_practice.app import MAX_TURN_JSON, TURN_TYPE, create_app
from scene_practice.dictionary import LearnerDictionary
from scene_practice.race import RaceSettings
from scene_practice.voicing import Unvoiced, Voiced, Voicing
from web.dev_server import MAX_TURN_JSON as SITE_MAX_TURN_JSON, TURN_TYPE as SITE_TURN_TYPE, create_site
from web.limits import Limits, MemoryStore

SCENES = Path(__file__).resolve().parent.parent / "scenes"
TOKEN = "test-token"
PCM = b"\x01\x02\x03\x04"
SETTINGS = RaceSettings(hard_stop_seconds=0.5, extra_wait_seconds=0.05)


def body(conversation=(), scene_id="coffee", audio=None):
    return json.dumps({"scene_id": scene_id, "conversation": list(conversation)}).encode() + b"\n" + (audio or wav(1.5))


def parts(content):
    """The JSON lines at the start of a turn's answer, and the audio after them."""
    lines = []
    while content.startswith(b"{"):
        line, _, content = content.partition(b"\n")
        lines.append(json.loads(line))
    return lines, content


class FakeVoice:
    """The voice GPU's front, as the API's Voicing client sees it."""

    def __init__(self, status=200, delay=0.0):
        self.status, self.delay, self.asked = status, delay, []

    async def __call__(self, request):
        if request.url.path == "/health":
            return httpx.Response(200, json={"ok": True})
        self.asked.append(json.loads(request.content))
        await asyncio.sleep(self.delay)
        return httpx.Response(self.status, headers={"x-audio-sample-rate": "24000"}, stream=Chunks([PCM]))


@pytest.fixture
def api(tmp_path):
    made = []

    def make(model=None, hearing=None, voice=None, entries=("hi", "okay", "great"), learner=True):
        dictionary = LearnerDictionary(str(tmp_path / f"learners{len(made)}.sqlite3"))
        if learner:
            dictionary.add_learner("lin")
            dictionary.add_entries("lin", list(entries))
        model = model or FakeModel({0: Script(["Hi! ", "Here is your coffee."]), 1: Script(["Okay."]),
                                    2: Script(["Great!"])})
        voicing = Voicing("https://voice.example", TOKEN, transport=httpx.MockTransport(voice)) if voice else None
        app = create_app(model, dictionary, SCENES, TOKEN, SETTINGS, hearing=hearing or FakeHearing("Hi, a coffee please."),
                         voicing=voicing)
        client = TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
        made.append(dictionary)
        return client, model
    yield make
    for dictionary in made:
        dictionary.close()


def turn(client, content=None, learner="lin", content_type=TURN_TYPE, **headers):
    return client.post(f"/learners/{learner}/turn", content=body() if content is None else content,
                       headers={"Content-Type": content_type, **headers})


def test_one_request_hears_answers_and_speaks_the_checked_line(api):
    voice = FakeVoice()
    client, _ = api(voice=voice)
    answer = turn(client, body([{"who": "partner", "text": "Hi!"}]))
    assert answer.status_code == 200 and answer.headers["content-type"] == TURN_TYPE
    (heard, said, audio), pcm = parts(answer.content)
    assert heard["heard"] == "Hi, a coffee please." and heard["seconds"] == 1.5 and heard["asr_ms"] >= 0
    line = said["turn"]["line"]
    assert line in ("Hi! Here is your coffee.", "Okay.", "Great!") and said["turn"]["source"] == "race"
    assert said["turn"]["api_ms"] >= said["turn"]["turn_ms"]
    assert audio["audio"]["rate"] == 24000 and audio["audio"]["first_ms"] >= 0
    assert pcm == PCM
    assert voice.asked == [{"text": line, "language": "en"}]          # exactly the line shown, in the scene's language


def test_the_voice_never_speaks_a_line_the_checks_rejected(api):
    wild = Script(["Zebras juggle quantum xylophones beautifully tonight."])
    voice = FakeVoice()
    client, _ = api(model=FakeModel({0: wild, 1: wild, 2: wild}), voice=voice)
    (_, said, _), _ = parts(turn(client).content)
    assert said["turn"]["source"] != "race" and "Zebras" not in said["turn"]["line"]     # the scene's backup line
    assert voice.asked == [{"text": said["turn"]["line"], "language": "en"}]


def test_the_learner_line_heard_is_added_to_the_conversation_and_chinese_is_heard_as_chinese(api):
    hearing = FakeHearing("你好")
    client, model = api(hearing=hearing, voice=FakeVoice())
    (heard, said, _), _ = parts(turn(client, body(scene_id="coffee_zh")).content)
    assert heard["heard"] == "你好" and hearing.heard[0][1] == "zh"
    assert "你好" in model.seen[0][1]                                 # the prompt has the learner's spoken line


def test_nothing_heard_ends_the_turn_there(api):
    voice = FakeVoice()
    client, model = api(hearing=FakeHearing("  "), voice=voice)
    lines, pcm = parts(turn(client).content)
    assert lines == [{"heard": "", "seconds": 1.5, "asr_ms": lines[0]["asr_ms"], "api_ms": lines[0]["api_ms"]}]
    assert pcm == b"" and model.opened == [] and voice.asked == []


def test_an_unknown_learner_is_an_error_line_and_nothing_is_spoken(api):
    voice = FakeVoice()
    client, _ = api(voice=voice, learner=False)
    (heard, error), _ = parts(turn(client).content)
    assert error == {"error": {"status": 404, "detail": "unknown learner"}} and voice.asked == []


@pytest.mark.parametrize("content, content_type, status", [
    (body(), "audio/wav", 415),
    (wav(1.5), TURN_TYPE, 422),                                                   # no JSON line
    (b'{"scene_id": "coffee"' + b"\n" + wav(1.5), TURN_TYPE, 422),                # broken JSON
    (body([{"who": "robot", "text": "hi"}]), TURN_TYPE, 422),
    (body([{"who": "learner", "text": "hi"}] * 40), TURN_TYPE, 422),             # 40 + the spoken line: too long
    (body(scene_id="../coffee"), TURN_TYPE, 422),
    (body(audio=wav(1, rate=48000)), TURN_TYPE, 415),
    (body(audio=wav(16)), TURN_TYPE, 413),
    (body(scene_id="airport"), TURN_TYPE, 404),
])
def test_bad_turns_never_reach_the_recognizer(api, content, content_type, status):
    hearing = FakeHearing()
    client, _ = api(hearing=hearing, voice=FakeVoice())
    assert turn(client, content, content_type=content_type).status_code == status
    assert hearing.heard == []


def test_a_turn_needs_the_token(api):
    client, _ = api()
    assert turn(client, Authorization="Bearer wrong").status_code == 401


def test_without_a_voice_the_turn_comes_without_audio(api):
    client, _ = api(voice=None)
    (_, said, audio), pcm = parts(turn(client).content)
    assert said["turn"]["line"] and audio == {"audio": None, "why": "off"} and pcm == b""


def test_a_voice_error_is_told_not_raised(api):
    client, _ = api(voice=FakeVoice(status=502))
    (_, said, audio), pcm = parts(turn(client).content)
    assert said["turn"]["line"] and audio == {"audio": None, "why": "error"} and pcm == b""


def test_recognizer_starting_is_503_and_failing_is_502(api):
    from scene_practice.hearing import HearingUnavailable
    client, _ = api(hearing=FakeHearing(problem=HearingUnavailable("starting")))
    starting = turn(client)
    assert starting.status_code == 503 and starting.headers["retry-after"] == "2"
    client, _ = api(hearing=FakeHearing(problem=RuntimeError("boom")))
    assert turn(client).status_code == 502


# --- the voice client --------------------------------------------------------------------------------------------------

def test_a_slow_voice_is_not_waited_for_and_later_lines_skip_it_only_for_a_while():
    now = [0.0]
    gate, asked = None, []

    async def voice(request):
        asked.append(request.url.path)
        if len(asked) == 1:
            await gate.wait()                                 # the first request hangs (a waking or stuck GPU)
        return httpx.Response(200, headers={"x-audio-sample-rate": "24000"}, stream=Chunks([PCM]))

    async def run():
        nonlocal gate
        gate = asyncio.Event()
        voicing = Voicing("https://voice.example", TOKEN, first_audio_s=0.05, warming_max_s=30,
                          transport=httpx.MockTransport(voice), clock=lambda: now[0])
        first = await voicing.open("Hello.", "en")
        second = await voicing.open("Hello.", "en")
        now[0] += 31                                          # the hung request is still hanging, 31 s later
        third = await voicing.open("Hello.", "en")
        third_audio = third.first + b"".join([c async for c in third.rest])
        gate.set()
        for _ in range(50):
            await asyncio.sleep(0.01)
        return first, second, third, third_audio, voicing.warming(), voicing._warming_since
    first, second, third, audio, warming, since = asyncio.run(run())
    assert first == Unvoiced("slow") and second == Unvoiced("warming")
    assert isinstance(third, Voiced) and audio == PCM and third.rate == 24000
    assert asked == ["/speak", "/speak"]                      # "warming" asked nothing
    assert not warming and since is None                      # the slow one finished: warming over


def test_the_voice_client_asks_with_the_token():
    seen = []

    async def voice(request):
        seen.append(request)
        return httpx.Response(200, stream=Chunks([PCM]))

    voicing = Voicing("https://voice.example/", TOKEN, transport=httpx.MockTransport(voice))

    async def run():
        await voicing.prewarm()
        voiced = await voicing.open("Hi.", "zh")
        return voiced.first + b"".join([c async for c in voiced.rest])
    assert asyncio.run(run()) == PCM
    assert [(r.method, r.url.path) for r in seen] == [("GET", "/health"), ("POST", "/speak")]
    assert all(r.headers["authorization"] == f"Bearer {TOKEN}" for r in seen)


# --- the website ---------------------------------------------------------------------------------------------------------

def site(handler=None, limits=None, auth=None, tts_url="https://voice.example"):
    seen = []

    def record(request):
        seen.append(request)
        return handler(request) if handler else httpx.Response(200, headers={"content-type": TURN_TYPE},
                                                               stream=Chunks([b'{"heard": "hi"}\n', PCM]))
    return TestClient(create_site("https://api.example", TOKEN, transport=httpx.MockTransport(record), limits=limits,
                                  auth=auth, tts_url=tts_url)), seen


def site_turn(client, content=None, learner="lin", content_type=TURN_TYPE, **headers):
    return client.post(f"/api/learners/{learner}/turn", content=body() if content is None else content,
                       headers={"Content-Type": content_type, **headers})


def test_the_site_and_the_api_agree_on_the_turn_format():
    assert (SITE_TURN_TYPE, SITE_MAX_TURN_JSON) == (TURN_TYPE, MAX_TURN_JSON)


def test_the_site_passes_a_turn_on_with_the_token_and_streams_the_answer_back():
    client, seen = site()
    answer = site_turn(client)
    assert answer.status_code == 200 and answer.content == b'{"heard": "hi"}\n' + PCM
    request = seen[0]
    assert request.url.path == "/learners/lin/turn" and request.headers["authorization"] == f"Bearer {TOKEN}"
    assert request.headers["content-type"] == TURN_TYPE and request.read() == body()


def test_the_site_asks_the_hosting_proxy_not_to_compress_the_turn_so_it_arrives_piece_by_piece():
    answer = site_turn(site()[0])           # Modal's proxy zstd-compresses this type and holds the stream to its end
    assert answer.headers["content-encoding"] == "identity" and answer.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("learner, content, content_type, status", [
    ("lin", body(audio=wav(18)), TURN_TYPE, 413),                    # over the site's cap (16 s: the API's 413)
    ("lin", body(), "audio/wav", 415),
    ("a.b", body(), TURN_TYPE, 422),
])
def test_the_site_refuses_bad_turns_before_the_api(learner, content, content_type, status):
    client, seen = site()
    assert site_turn(client, content, learner, content_type).status_code == status
    assert seen == []


def test_the_site_passes_api_refusals_back_with_retry_after():
    client, _ = site(lambda r: httpx.Response(503, json={"detail": "starting"}, headers={"Retry-After": "2"}))
    answer = site_turn(client)
    assert answer.status_code == 503 and answer.headers["retry-after"] == "2"


def test_a_turn_counts_as_one_partner_line_and_keeps_both_gpus_awake_in_the_pool():
    store = MemoryStore()
    client, seen = site(limits=Limits(store, guest=(100, 1), signed_in=(100, 100), pool_minutes=1000))
    assert site_turn(client).status_code == 200
    refused = site_turn(client)
    assert refused.status_code == 429 and refused.json()["limit"] == "visitor_day"     # the day's one partner line
    pool = next(iter(store.data.values()))
    assert pool["until"] > 0 and pool["until_voice"] > 0 and len(seen) == 1


def test_a_signed_in_learner_can_only_take_turns_as_themselves():
    from test_site_public import CLIENTS, SECRET, SITE, session_for
    from web.auth import Auth, learner_id_for
    client, seen = site(auth=Auth(SECRET, SITE, dict(CLIENTS)))
    mine = learner_id_for("google:1")
    assert site_turn(client, learner="someone", **session_for("google:1")).status_code == 403
    assert site_turn(client, learner=mine, **session_for("google:1")).status_code == 200
    assert site_turn(client, learner=mine).status_code == 403                 # a guest using an account id
    assert len(seen) == 1
