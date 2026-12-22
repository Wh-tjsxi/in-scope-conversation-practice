"""test_dev_server.py - the prototype website's server: passes only the page's routes on, adds the token itself."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from web.dev_server import create_site

TOKEN = "test-token"


def site_with(handler):
    seen = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    client = TestClient(create_site("https://api.example", TOKEN, transport=httpx.MockTransport(record)))
    return client, seen


def test_the_page_is_served():
    client, _ = site_with(lambda request: httpx.Response(200))
    answer = client.get("/")
    assert answer.status_code == 200
    assert "Scene practice" in answer.text


@pytest.mark.parametrize("method, path, body", [
    ("POST", "/api/learners", {"learner_id": "lin"}),
    ("POST", "/api/learners/lin/entries", {"entries": ["hello"]}),
    ("GET", "/api/learners/lin/entries", None),
    ("POST", "/api/talk", {"learner_id": "lin", "scene_id": "coffee", "conversation": []}),
    ("GET", "/api/health", None),
])
def test_the_pages_routes_are_passed_on_with_the_token(method, path, body):
    client, seen = site_with(lambda request: httpx.Response(200, json={"ok": True}))
    answer = client.request(method, path, json=body)
    assert answer.status_code == 200 and answer.json() == {"ok": True}
    assert seen[0].method == method
    assert seen[0].url.path == path.removeprefix("/api")
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"


@pytest.mark.parametrize("method, path", [
    ("GET", "/api/model-metrics"), ("POST", "/api/health"), ("GET", "/api/talk"),
    ("GET", "/api/learners/a.b/entries"), ("GET", "/api/learners/a b/entries"),
])
def test_anything_else_is_refused_and_never_reaches_the_api(method, path):
    client, seen = site_with(lambda request: httpx.Response(200))
    assert client.request(method, path).status_code == 404
    assert seen == []


def test_the_apis_errors_are_passed_back():
    client, _ = site_with(lambda request: httpx.Response(404, json={"detail": "unknown learner"}))
    answer = client.get("/api/learners/nobody/entries")
    assert (answer.status_code, answer.json()) == (404, {"detail": "unknown learner"})


def test_an_unreachable_api_gives_a_clear_502():
    def down(request):
        raise httpx.ConnectError("down")
    client, _ = site_with(down)
    answer = client.post("/api/talk", json={})
    assert answer.status_code == 502
    assert "could not be reached" in answer.json()["detail"]


def test_it_refuses_to_start_without_a_token():
    with pytest.raises(ValueError):
        create_site("https://api.example", "")


@pytest.mark.parametrize("region, host", [("eu", "eu.example"), ("ap", "api.example"), ("mars", "api.example"),
                                          (None, "api.example")])
def test_a_learner_goes_to_their_home_regions_server_once_it_has_one(region, host):
    seen = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    site = create_site("https://api.example", TOKEN, transport=httpx.MockTransport(record),
                       region_urls={"eu": "https://eu.example", "ap": ""})
    headers = {} if region is None else {"X-Scene-Region": region}
    assert TestClient(site).get("/api/health", headers=headers).status_code == 200
    assert seen[0].url.host == host
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"


# --- the partner's voice: POST /api/speak -----------------------------------------------------------------------------

class Pcm(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks, self.closed = chunks, False

    async def __aiter__(self):
        for c in self.chunks:
            yield c

    async def aclose(self):
        self.closed = True


def voice_site(handler, limits=None, tts_url="https://tts.example"):
    seen = []

    def record(request):
        seen.append(request)
        return handler(request)

    site = create_site("https://api.example", TOKEN, transport=httpx.MockTransport(record), limits=limits,
                       tts_url=tts_url)
    return TestClient(site), seen


def test_speak_streams_the_voice_servers_pcm_through_with_the_token():
    stream = Pcm([b"\x01\x02", b"\x03\x04"])
    client, seen = voice_site(lambda r: httpx.Response(200, headers={"x-audio-sample-rate": "24000"}, stream=stream))
    answer = client.post("/api/speak", json={"text": "Hello!", "language": "en", "extra": 1})
    assert answer.status_code == 200 and answer.content == b"\x01\x02\x03\x04"
    assert answer.headers["content-type"] == "audio/pcm" and answer.headers["x-audio-sample-rate"] == "24000"
    assert seen[0].url == "https://tts.example/speak" and seen[0].headers["authorization"] == f"Bearer {TOKEN}"
    assert json.loads(seen[0].content) == {"text": "Hello!", "language": "en"}     # only the two fields go on
    assert stream.closed


@pytest.mark.parametrize("body", [{"text": "", "language": "en"}, {"text": "hi", "language": "de"},
                                  {"text": "x" * 501, "language": "zh"}, {"text": 5, "language": "en"}, "hi"])
def test_speak_refuses_bad_requests_without_calling_the_voice_server(body):
    client, seen = voice_site(lambda r: httpx.Response(200))
    assert client.post("/api/speak", json=body).status_code == 422
    assert seen == []


def test_speak_is_404_when_no_voice_server_is_set_and_502_when_unreachable():
    client, seen = voice_site(lambda r: httpx.Response(200), tts_url="")
    assert client.post("/api/speak", json={"text": "hi", "language": "en"}).status_code == 404
    assert seen == []

    def down(request):
        raise httpx.ConnectError("down")
    client, _ = voice_site(down)
    answer = client.post("/api/speak", json={"text": "hi", "language": "en"})
    assert answer.status_code == 502 and "voice server" in answer.json()["detail"]


def test_speak_passes_the_voice_servers_errors_back():
    client, _ = voice_site(lambda r: httpx.Response(422, json={"detail": "need text"}))
    answer = client.post("/api/speak", json={"text": "hi", "language": "en"})
    assert (answer.status_code, answer.json()) == (422, {"detail": "need text"})


def test_speak_counts_per_minute_and_on_the_voice_gpu_but_not_toward_the_days_lines():
    from web.limits import Limits, MemoryStore
    store = MemoryStore()
    limits = Limits(store, guest=(3, 1), signed_in=(100, 100), pool_minutes=1000)
    client, seen = voice_site(lambda r: httpx.Response(200, json={"line": "hi"}) if r.url.path == "/talk"
                              else httpx.Response(200, stream=Pcm([b"\x00\x00"])), limits=limits)
    assert client.post("/api/talk", json={}).status_code == 200            # the day's one partner line
    assert client.post("/api/speak", json={"text": "hi", "language": "en"}).status_code == 200
    assert client.post("/api/speak", json={"text": "hi", "language": "en"}).status_code == 200
    refused = client.post("/api/speak", json={"text": "hi", "language": "en"})
    assert refused.status_code == 429 and refused.json()["limit"] == "minute" and "Retry-After" in refused.headers
    pool = next(iter(store.data.values()))
    assert "until_voice" in pool and "until" in pool                         # both GPUs counted in the one pool
    assert len(seen) == 3


# --- study material and target words --------------------------------------------------------------------------------

@pytest.mark.parametrize("method, path, body", [
    ("POST", "/api/learners/lin/material", {"text": "A napkin.", "scene_id": "coffee"}),
    ("GET", "/api/learners/lin/targets", None),
    ("POST", "/api/learners/lin/targets", {"keep": ["napkin"]}),
    ("GET", "/api/scenes", None),
])
def test_the_material_routes_are_passed_on_with_the_token(method, path, body):
    client, seen = site_with(lambda request: httpx.Response(200, json={"ok": True}))
    assert client.request(method, path, json=body).status_code == 200
    assert seen[0].url.path == path.removeprefix("/api") and seen[0].headers["authorization"] == f"Bearer {TOKEN}"


@pytest.mark.parametrize("method, path", [("GET", "/api/learners/lin/material"), ("POST", "/api/scenes"),
                                          ("GET", "/api/learners/a.b/targets"), ("POST", "/api/learners/lin/other")])
def test_other_material_shapes_never_reach_the_api(method, path):
    client, seen = site_with(lambda request: httpx.Response(200))
    assert client.request(method, path).status_code == 404 and seen == []


def test_too_much_material_is_refused_before_the_api():
    from web.dev_server import MAX_MATERIAL_BYTES
    client, seen = site_with(lambda request: httpx.Response(200))
    answer = client.post("/api/learners/lin/material",
                         content=json.dumps({"text": "x" * MAX_MATERIAL_BYTES, "scene_id": "coffee"}),
                         headers={"Content-Type": "application/json"})
    assert answer.status_code == 413 and "20,000" in answer.json()["detail"] and seen == []
    twenty_thousand = json.dumps({"text": "纸" * 20_000, "scene_id": "coffee_zh"}, ensure_ascii=True)
    assert client.post("/api/learners/lin/material", content=twenty_thousand,
                       headers={"Content-Type": "application/json"}).status_code == 200   # the most the page sends


def test_material_counts_like_saving_words_not_like_a_partner_line():
    from web.limits import Limits, MemoryStore
    limits = Limits(MemoryStore(), guest=(100, 1), signed_in=(100, 100), pool_minutes=1000)
    client, seen = voice_site(lambda r: httpx.Response(200, json={"ok": True}), limits=limits)
    for _ in range(3):
        assert client.post("/api/learners/lin/material", json={"text": "napkin", "scene_id": "coffee"}).status_code == 200
    assert client.post("/api/talk", json={}).status_code == 200              # the day's one line is still there
    assert client.post("/api/talk", json={}).json()["limit"] == "visitor_day"
