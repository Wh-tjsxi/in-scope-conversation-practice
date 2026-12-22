"""test_hear.py - speaking: the learner's spoken line -> text. The WAV check, the API's /learners/{id}/hear with a
stand-in recognizer, the vLLM client against a mocked /v1/audio/transcriptions, and the website's proxy (owner check,
limits, size and type refused before anything is passed on)."""

import asyncio
import struct
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from fakes import FakeModel
from scene_practice.app import create_app
from scene_practice.dictionary import LearnerDictionary
from scene_practice.hearing import (AUDIO_TYPES, MAX_BYTES, BadAudio, HearingUnavailable, VllmHearing, check_wav)
from web.auth import learner_id_for
from web.dev_server import AUDIO_TYPES as SITE_AUDIO_TYPES, MAX_AUDIO_BYTES, create_site
from web.limits import Limits, MemoryStore

SCENES = Path(__file__).resolve().parent.parent / "scenes"
TOKEN = "test-token"


def wav(seconds=1.0, rate=16000, channels=1, bits=16, audio_format=1, extra=b""):
    frames = int(seconds * rate)
    data = b"\x01\x00" * frames * channels * (bits // 16)
    fmt = struct.pack("<HHIIHH", audio_format, channels, rate, rate * channels * bits // 8, channels * bits // 8, bits)
    body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + extra + b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


# --- the WAV check ----------------------------------------------------------------------------------------------------

def test_a_16k_mono_16bit_wav_is_accepted_with_its_length():
    assert check_wav(wav(2.5)) == 2.5
    assert check_wav(wav(1.0, extra=b"LIST" + struct.pack("<I", 4) + b"INFO")) == 1.0     # extra chunks are skipped


@pytest.mark.parametrize("body, status", [
    (wav(15.5), 413), (b"x" * (MAX_BYTES + 1), 413), (wav(0.1), 422),
    (b"not audio at all", 415), (b"", 415), (wav(1, rate=44100), 415), (wav(1, channels=2), 415),
    (wav(1, audio_format=3), 415), (b"RIFF\x00\x00\x00\x00WAVE", 415),
])
def test_anything_else_is_refused(body, status):
    with pytest.raises(BadAudio) as problem:
        check_wav(body)
    assert problem.value.status == status


def test_the_site_and_the_api_agree_on_the_limits():
    assert (MAX_AUDIO_BYTES, SITE_AUDIO_TYPES) == (MAX_BYTES, AUDIO_TYPES)


# --- the API's route --------------------------------------------------------------------------------------------------

class FakeHearing:
    def __init__(self, text="I want a latte, please.", problem=None):
        self.text, self.problem, self.heard = text, problem, []

    async def transcribe(self, wav_bytes, language):
        if self.problem:
            raise self.problem
        self.heard.append((len(wav_bytes), language))
        return self.text


@pytest.fixture
def api(tmp_path):
    def make(hearing):
        dictionary = LearnerDictionary(str(tmp_path / "learners.sqlite3"))
        app = create_app(FakeModel({}), dictionary, SCENES, TOKEN, hearing=hearing)
        return TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})
    return make


def post(client, body, language="en", content_type="audio/wav", learner="lin", **headers):
    return client.post(f"/learners/{learner}/hear?language={language}", content=body,
                       headers={"Content-Type": content_type, **headers})


def test_hear_returns_the_text_and_timings(api):
    hearing = FakeHearing()
    answer = post(api(hearing), wav(2.0), language="zh")
    assert answer.status_code == 200
    data = answer.json()
    assert data["text"] == "I want a latte, please." and data["seconds"] == 2.0
    assert data["asr_ms"] >= 0 and data["api_ms"] >= data["asr_ms"]
    assert hearing.heard == [(len(wav(2.0)), "zh")]


def test_hear_needs_the_token(api):
    assert post(api(FakeHearing()), wav(), Authorization="Bearer wrong").status_code == 401


@pytest.mark.parametrize("body, language, content_type, learner, status", [
    (wav(16), "en", "audio/wav", "lin", 413), (wav(), "en", "audio/webm", "lin", 415),
    (wav(), "fr", "audio/wav", "lin", 422), (wav(), "en", "audio/wav", "a.b", 422),
    (wav(1, rate=48000), "en", "audio/wav", "lin", 415), (wav(0.05), "en", "audio/wav", "lin", 422),
])
def test_bad_requests_never_reach_the_recognizer(api, body, language, content_type, learner, status):
    hearing = FakeHearing()
    assert post(api(hearing), body, language, content_type, learner).status_code == status
    assert hearing.heard == []


def test_without_a_recognizer_hear_is_404(api):
    assert post(api(None), wav()).status_code == 404


def test_a_recognizer_that_is_still_starting_is_503_with_retry_after_and_a_failure_is_502(api):
    starting = post(api(FakeHearing(problem=HearingUnavailable("ConnectError"))), wav())
    assert starting.status_code == 503 and starting.headers["retry-after"] == "2"
    assert post(api(FakeHearing(problem=RuntimeError("boom"))), wav()).status_code == 502


def test_a_long_transcript_is_cut_to_a_line(api):
    assert len(post(api(FakeHearing(text="a" * 1000)), wav()).json()["text"]) == 300


# --- the vLLM client --------------------------------------------------------------------------------------------------

def hearing_with(handler, startup_wait=0.0):
    seen = []

    def record(request):
        seen.append(request)
        return handler(request)
    return VllmHearing("http://asr.local", "secret", startup_wait=startup_wait,
                       transport=httpx.MockTransport(record)), seen


def test_vllm_hearing_posts_the_wav_as_a_transcription_request():
    hearing, seen = hearing_with(lambda r: httpx.Response(200, json={"text": "  你好  "}))
    assert asyncio.run(hearing.transcribe(wav(), "zh")) == "你好"
    request = seen[0]
    assert request.url == "http://asr.local/v1/audio/transcriptions"
    assert request.headers["authorization"] == "Bearer secret"
    body = request.read()
    for part in (b'name="model"\r\n\r\nhearing', b'name="language"\r\n\r\nzh', b'name="temperature"\r\n\r\n0',
                 'name="prompt"\r\n\r\n以下是普通话的句子。'.encode(), b'filename="line.wav"', b"Content-Type: audio/wav"):
        assert part in body


def test_vllm_hearing_sends_no_prompt_for_english():
    hearing, seen = hearing_with(lambda r: httpx.Response(200, json={"text": "hi"}))
    asyncio.run(hearing.transcribe(wav(), "en"))
    assert b'name="prompt"' not in seen[0].read()


def test_vllm_hearing_not_up_is_unavailable_and_an_error_is_a_failure():
    def refuse(request):
        raise httpx.ConnectError("refused")
    with pytest.raises(HearingUnavailable):
        asyncio.run(hearing_with(refuse)[0].transcribe(wav(), "en"))
    with pytest.raises(HearingUnavailable):
        asyncio.run(hearing_with(lambda r: httpx.Response(503))[0].transcribe(wav(), "en"))
    with pytest.raises(RuntimeError):
        asyncio.run(hearing_with(lambda r: httpx.Response(400, json={"error": "x"}))[0].transcribe(wav(), "en"))


def test_a_line_spoken_while_the_speech_model_starts_waits_for_it_in_one_request():
    answers = iter([httpx.ConnectError("refused"), httpx.Response(503), httpx.Response(200, json={"text": "hi"})])

    def starting(request):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        return answer
    hearing, seen = hearing_with(starting, startup_wait=5)
    assert asyncio.run(hearing.transcribe(wav(), "en")) == "hi" and len(seen) == 3


# --- the website's proxy ----------------------------------------------------------------------------------------------

def site(handler=lambda r: httpx.Response(200, json={"text": "hi", "asr_ms": 5}), limits=None, auth=None):
    seen = []

    def record(request):
        seen.append(request)
        return handler(request)
    return TestClient(create_site("https://api.example", TOKEN, transport=httpx.MockTransport(record), limits=limits,
                                  auth=auth)), seen


def test_the_site_passes_the_audio_on_with_the_token_and_the_language():
    client, seen = site()
    answer = client.post("/api/learners/lin/hear?language=zh", content=wav(), headers={"Content-Type": "audio/wav"})
    assert answer.status_code == 200 and answer.json()["text"] == "hi"
    request = seen[0]
    assert (request.url.path, request.url.params["language"]) == ("/learners/lin/hear", "zh")
    assert request.headers["authorization"] == f"Bearer {TOKEN}" and request.headers["content-type"] == "audio/wav"
    assert request.read() == wav()


@pytest.mark.parametrize("path, body, content_type, status", [
    ("/api/learners/lin/hear?language=en", wav(16), "audio/wav", 413),
    ("/api/learners/lin/hear?language=en", wav(), "application/json", 415),
    ("/api/learners/lin/hear?language=de", wav(), "audio/wav", 422),
    ("/api/learners/lin/hear", wav(), "audio/wav", 422),
    ("/api/learners/a.b/hear?language=en", wav(), "audio/wav", 422),
])
def test_the_site_refuses_bad_audio_before_the_api(path, body, content_type, status):
    client, seen = site()
    assert client.post(path, content=body, headers={"Content-Type": content_type}).status_code == status
    assert seen == []


def test_the_site_passes_retry_after_back_while_speech_recognition_starts():
    client, _ = site(lambda r: httpx.Response(503, json={"detail": "starting"}, headers={"Retry-After": "2"}))
    answer = client.post("/api/learners/lin/hear?language=en", content=wav(), headers={"Content-Type": "audio/wav"})
    assert answer.status_code == 503 and answer.headers["retry-after"] == "2"


def test_hear_counts_per_minute_and_on_the_scene_gpu_but_not_as_a_partner_line():
    store = MemoryStore()
    client, seen = site(limits=Limits(store, guest=(3, 1), signed_in=(100, 100), pool_minutes=1000))
    assert client.post("/api/talk", json={}).status_code == 200                       # the day's one partner line
    for _ in range(2):
        assert client.post("/api/learners/lin/hear?language=en", content=wav(),
                           headers={"Content-Type": "audio/wav"}).status_code == 200
    refused = client.post("/api/learners/lin/hear?language=en", content=wav(), headers={"Content-Type": "audio/wav"})
    assert refused.status_code == 429 and refused.json()["limit"] == "minute"
    pool = next(iter(store.data.values()))
    assert "until" in pool and "until_voice" not in pool                              # the scene GPU only: no extra wake
    assert len(seen) == 3


def test_a_signed_in_learner_can_only_send_their_own_voice():
    from test_site_public import CLIENTS, SECRET, SITE, session_for
    from web.auth import Auth
    client, seen = site(auth=Auth(SECRET, SITE, dict(CLIENTS)))
    mine = learner_id_for("google:1")
    headers = {"Content-Type": "audio/wav", **session_for("google:1")}
    assert client.post("/api/learners/someone/hear?language=en", content=wav(), headers=headers).status_code == 403
    assert client.post(f"/api/learners/{mine}/hear?language=en", content=wav(), headers=headers).status_code == 200
    assert client.post(f"/api/learners/{mine}/hear?language=en", content=wav(),
                       headers={"Content-Type": "audio/wav"}).status_code == 403              # a guest using an account id
    assert len(seen) == 1
