"""test_app.py - the web API end to end with a stand-in model: a learner, their dictionary, a talk, and every refusal."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fakes import FakeModel, Script
from scene_practice.app import create_app
from scene_practice.dictionary import LearnerDictionary
from scene_practice.race import RaceSettings

SCENES = Path(__file__).resolve().parent.parent / "scenes"
TOKEN = "test-token"


@pytest.fixture
def client(tmp_path):
    model = FakeModel({0: Script(["Hi! ", "Here is your coffee."]), 1: Script(["Okay."]), 2: Script(["Great!"])})
    dictionary = LearnerDictionary(str(tmp_path / "learners.sqlite3"))
    app = create_app(model, dictionary, SCENES, TOKEN, RaceSettings(hard_stop_seconds=0.5, extra_wait_seconds=0.05))
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as test_client:
        yield test_client
    dictionary.close()


@pytest.mark.parametrize("method, path", [("get", "/learners/lin/entries"), ("post", "/learners"),
                                          ("post", "/learners/lin/entries"), ("post", "/talk"),
                                          ("get", "/model-metrics")])
@pytest.mark.parametrize("header", [None, "Bearer wrong", TOKEN])
def test_every_route_but_health_needs_the_token(client, method, path, header):
    headers = {"Authorization": header or ""}
    assert client.request(method.upper(), path, headers=headers, json={}).status_code == 401


def test_health_is_open(client):
    assert client.get("/health", headers={"Authorization": ""}).json() == {"ok": True}


def test_the_app_refuses_to_start_without_a_token(tmp_path):
    with pytest.raises(ValueError):
        create_app(FakeModel({}), LearnerDictionary(str(tmp_path / "x.sqlite3")), SCENES, "")


def make_learner(client, entries=("hi", "okay", "great")):
    assert client.post("/learners", json={"learner_id": "lin"}).status_code == 201
    client.post("/learners/lin/entries", json={"entries": list(entries)})


def test_a_learner_builds_a_dictionary(client):
    make_learner(client)
    added = client.post("/learners/lin/entries", json={"entries": ["Tea", "tea", "here you go"]}).json()
    assert added == {"added": 2, "total": 5}
    assert client.get("/learners/lin/entries").json()["entries"] == ["great", "here you go", "hi", "okay", "tea"]


def test_the_partner_opens_the_scene(client):
    make_learner(client)
    answer = client.post("/talk", json={"learner_id": "lin", "scene_id": "coffee", "conversation": []})
    assert answer.status_code == 200
    body = answer.json()
    assert body["source"] == "race"
    assert body["line"] in ("Hi! Here is your coffee.", "Okay.", "Great!")
    assert len(body["attempts"]) == 3 and body["turn_ms"] >= 0
    assert body["api_ms"] >= body["turn_ms"]          # the API's own time contains the race
    assert isinstance(body["server_where"], dict)


def test_a_turn_over_the_limit_is_told_busy_at_once(tmp_path):
    import asyncio

    import httpx

    model = FakeModel({i: Script(["Okay."], delay_seconds=0.2) for i in range(3)})
    dictionary = LearnerDictionary(str(tmp_path / "learners.sqlite3"))
    dictionary.add_learner("lin")
    app = create_app(model, dictionary, SCENES, TOKEN, RaceSettings(hard_stop_seconds=0.5, extra_wait_seconds=0.05),
                     max_turns=1)
    talk = {"learner_id": "lin", "scene_id": "coffee", "conversation": []}

    async def two_at_once():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test",
                                     headers={"Authorization": f"Bearer {TOKEN}"}) as http:
            return await asyncio.gather(http.post("/talk", json=talk), http.post("/talk", json=talk))

    answers = asyncio.run(two_at_once())
    dictionary.close()
    assert sorted(a.status_code for a in answers) == [200, 429]
    busy = next(a for a in answers if a.status_code == 429)
    assert busy.headers["retry-after"] == "1"


def test_unknown_learner_and_scene_are_404(client):
    assert client.get("/learners/nobody/entries").status_code == 404
    assert client.post("/learners/nobody/entries", json={"entries": ["x"]}).status_code == 404
    make_learner(client)
    talk = {"learner_id": "lin", "scene_id": "airport", "conversation": []}
    assert client.post("/talk", json=talk).status_code == 404
    talk = {"learner_id": "nobody", "scene_id": "coffee", "conversation": []}
    assert client.post("/talk", json=talk).status_code == 404


@pytest.mark.parametrize("talk", [
    {"learner_id": "lin", "scene_id": "coffee", "conversation": [{"who": "partner", "text": "Hi."}]},
    {"learner_id": "lin", "scene_id": "coffee", "conversation": [{"who": "robot", "text": "Hi."}]},
    {"learner_id": "lin", "scene_id": "coffee", "conversation": [{"who": "learner", "text": "x" * 301}]},
    {"learner_id": "lin", "scene_id": "coffee", "conversation": [{"who": "learner", "text": "hi"}] * 41},
    {"learner_id": "../lin", "scene_id": "coffee", "conversation": []},
    {"learner_id": "lin", "scene_id": "../coffee", "conversation": []},
])
def test_bad_talks_are_refused(client, talk):
    make_learner(client)
    assert client.post("/talk", json=talk).status_code == 422


def test_an_overlong_entry_is_refused(client):
    make_learner(client)
    assert client.post("/learners/lin/entries", json={"entries": ["x" * 101]}).status_code == 422


def test_a_bad_learner_id_is_refused(client):
    assert client.post("/learners", json={"learner_id": "a b"}).status_code == 422
