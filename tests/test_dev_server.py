"""test_dev_server.py - the prototype website's server: passes only the page's routes on, adds the token itself."""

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
