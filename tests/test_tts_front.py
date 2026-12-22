"""test_tts_front.py - the voice GPU's front (deploy/tts_front.py): token, request to vLLM-Omni, and the runaway guard."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from deploy.tts_front import (EXTRA_SECONDS, MARGIN, audio_cap_seconds, create_front, estimated_seconds,
                              max_new_tokens)

TOKEN = "voice-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class Chunks(httpx.AsyncByteStream):
    def __init__(self, chunks, on_chunk=None):
        self.chunks, self.on_chunk, self.closed = chunks, on_chunk, False

    async def __aiter__(self):
        for c in self.chunks:
            if self.on_chunk:
                self.on_chunk()
            yield c

    async def aclose(self):
        self.closed = True


def front_with(chunks=(b"\x01\x02" * 10,), status=200, clock=None, on_chunk=None):
    seen, streams = [], []

    def handler(request):
        seen.append(request)
        stream = Chunks(list(chunks), on_chunk)
        streams.append(stream)
        return httpx.Response(status, headers={"x-audio-sample-rate": "24000"}, stream=stream)

    kwargs = {"clock": clock} if clock else {}
    front = create_front("http://tts", TOKEN, {"en": "ryan", "zh": "vivian"}, transport=httpx.MockTransport(handler),
                         **kwargs)
    return TestClient(front), seen, streams


def test_it_needs_the_token():
    client, seen, _ = front_with()
    assert client.post("/speak", json={"text": "Hi", "language": "en"}).status_code == 401
    assert client.post("/speak", json={"text": "Hi", "language": "en"},
                       headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/health").status_code == 401
    assert seen == []
    assert client.get("/health", headers=AUTH).json() == {"ok": True}
    assert {(r.method, r.url.path) for r in seen} == {("GET", "/health")}


@pytest.mark.parametrize("language, voice, name", [("en", "ryan", "English"), ("zh", "vivian", "Chinese")])
def test_a_line_becomes_one_streaming_pcm_request_with_a_length_cap(language, voice, name):
    client, seen, _ = front_with()
    answer = client.post("/speak", json={"text": "Here's your coffee.", "language": language}, headers=AUTH)
    assert answer.status_code == 200
    assert answer.headers["content-type"] == "audio/pcm" and answer.headers["x-audio-sample-rate"] == "24000"
    assert answer.content == b"\x01\x02" * 10
    body = json.loads(seen[0].content)
    assert seen[0].url.path == "/v1/audio/speech"
    assert body == {"input": "Here's your coffee.", "voice": voice, "language": name, "response_format": "pcm",
                    "stream": True, "stream_format": "audio", "max_new_tokens": max_new_tokens("Here's your coffee.")}


@pytest.mark.parametrize("body", [{"text": "", "language": "en"}, {"text": "hi", "language": "fr"},
                                  {"text": "x" * 501, "language": "en"}, {"language": "en"}, ["hi"]])
def test_bad_requests_never_reach_the_model(body):
    client, seen, _ = front_with()
    assert client.post("/speak", json=body, headers=AUTH).status_code == 422
    assert seen == []


def test_the_cap_grows_with_the_text_and_stays_within_vllm_omnis_bounds():
    assert estimated_seconds("你好！") == pytest.approx(0.27 * 2 + 0.15)
    assert estimated_seconds("Hello, Lin.") == pytest.approx(0.42 * 2 + 0.15 * 2)
    assert audio_cap_seconds("") == EXTRA_SECONDS
    assert max_new_tokens("Hello.") == 47                     # ceil(12.5 * ((0.42 + 0.15) * 3 + 2))
    assert max_new_tokens("word " * 2000) == 4096
    # The longest measured clip was 2.13x the estimate (en18, 6.32 s): the cap leaves room above it.
    en18 = 2.97
    assert en18 * MARGIN + EXTRA_SECONDS > 6.32


def test_the_stream_is_cut_at_the_audio_cap_and_the_upstream_closed():
    text = "Hello."                                            # cap: 3.71 s -> 3.71 * 24000 * 2 bytes
    cap_bytes = int(audio_cap_seconds(text) * 24000) * 2
    client, _, streams = front_with(chunks=[b"\x00" * 48000] * 20)   # 20 s of audio: a runaway
    answer = client.post("/speak", json={"text": text, "language": "en"}, headers=AUTH)
    assert len(answer.content) == cap_bytes
    assert streams[0].closed


def test_the_stream_is_cut_after_the_wall_time_limit():
    now = [0.0]

    def tick():
        now[0] += 10                                           # each chunk arrives 10 s after the last

    client, _, streams = front_with(chunks=[b"\x00\x00"] * 10, clock=lambda: now[0], on_chunk=tick)
    answer = client.post("/speak", json={"text": "Hello.", "language": "en"}, headers=AUTH)
    assert len(answer.content) == 4                            # cap 3.71 s + 10 s: stops after the 2nd chunk
    assert streams[0].closed


def test_chunks_go_out_in_whole_samples_and_a_wav_header_is_dropped():
    client, _, _ = front_with(chunks=[b"RIFF" + b"h" * 40 + b"\x01", b"\x02\x03", b"\x04"])
    answer = client.post("/speak", json={"text": "Hi", "language": "en"}, headers=AUTH)
    assert answer.content == b"\x01\x02\x03\x04"


def test_model_errors_become_502():
    client, _, _ = front_with(status=400, chunks=[b'{"error": "bad voice"}'])
    answer = client.post("/speak", json={"text": "Hi", "language": "en"}, headers=AUTH)
    assert answer.status_code == 502 and "bad voice" in answer.json()["detail"]

    def down(request):
        raise httpx.ConnectError("down")
    client = TestClient(create_front("http://tts", TOKEN, {"en": "a", "zh": "b"}, transport=httpx.MockTransport(down)))
    assert client.post("/speak", json={"text": "Hi", "language": "en"}, headers=AUTH).status_code == 502


def test_a_kokoro_voice_routes_that_language_to_the_kokoro_worker():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, headers={"x-audio-sample-rate": "24000"}, stream=Chunks([b"\x01\x02"]))

    front = create_front("http://qwen", TOKEN, {"en": "kokoro:af_heart", "zh": "vivian"},
                         transport=httpx.MockTransport(handler), kokoro_upstream="http://kokoro")
    client = TestClient(front)
    assert client.post("/speak", json={"text": "Hi there.", "language": "en"}, headers=AUTH).content == b"\x01\x02"
    assert client.post("/speak", json={"text": "你好。", "language": "zh"}, headers=AUTH).content == b"\x01\x02"
    assert (seen[0].url.host, seen[0].url.path) == ("kokoro", "/speak")
    assert json.loads(seen[0].content) == {"text": "Hi there.", "voice": "af_heart", "lang_code": "a"}
    assert (seen[1].url.host, seen[1].url.path) == ("qwen", "/v1/audio/speech")
    assert json.loads(seen[1].content)["voice"] == "vivian"


def test_health_is_503_until_every_engine_in_use_is_ready():
    def handler(request):
        return httpx.Response(503 if request.url.host == "kokoro" else 200)

    front = create_front("http://qwen", TOKEN, {"en": "kokoro:af_heart", "zh": "vivian"},
                         transport=httpx.MockTransport(handler), kokoro_upstream="http://kokoro")
    answer = TestClient(front).get("/health", headers=AUTH)
    assert answer.status_code == 503 and answer.json()["ready"] == {"en": False, "zh": True}


def test_the_kokoro_trimmer_drops_outer_silence_and_keeps_pauses_between_sentences():
    from array import array

    from deploy.kokoro_worker import SilenceTrimmer

    def pcm(*xs):
        return array("h", xs).tobytes()

    t = SilenceTrimmer()
    assert t.push(pcm(0, 0, 5, 1000, -1000, 5, 0)) == pcm(1000, -1000)     # 5 and 5 are below peak - 40 dB (10)
    assert t.push(pcm(0, 0)) == b""                                       # an all-silent segment is held
    assert t.push(pcm(0, 2000, 0)) == pcm(5, 0, 0, 0, 0, 2000)            # the held pause is sent before speech
    assert t.held == pcm(0)                                               # the last tail is never sent


def test_kokoro_pipelines_are_built_once_and_shared_by_every_connection_thread():
    import threading

    from deploy.kokoro_worker import PipelinePool

    built = []
    pool = PipelinePool(lambda code: built.append(code) or f"{code}{len(built)}")
    used = []

    def speak():                                           # each connection is its own thread in the worker
        with pool.lend("a") as pipeline:
            used.append(pipeline)
    for _ in range(3):
        thread = threading.Thread(target=speak)
        thread.start()
        thread.join()
    assert built == ["a"] and used == ["a1"] * 3           # one line after another: the same pipeline, built once
    with pool.lend("a") as first, pool.lend("a") as second:
        assert (first, second) == ("a1", "a2")             # two lines at once: a second one is built
    with pool.lend("z") as other:
        assert other == "z3"                               # per language
    with pool.lend("a") as again:
        assert again in ("a1", "a2") and built == ["a", "a", "z"]
