"""
app.py - the web API.

    POST /learners                     {"learner_id"}                         create a learner (idempotent)
    POST /learners/{id}/entries        {"entries": ["coffee", "here you go"]} add known words or phrases
    GET  /learners/{id}/entries                                               the learner's dictionary
    POST /talk                         {"learner_id", "scene_id", "conversation": [{"who", "text"}]}
                                       -> the partner's next line, its new words and the race report
    GET  /model-metrics                                                       vLLM's counters (Prometheus text)
    GET  /health                                                              the only route without the token

Every route but /health needs "Authorization: Bearer <SCENE_API_TOKEN>": the API spends GPU time.
Run:  SCENE_MODEL_URL=… SCENE_MODEL_TOKEN=… SCENE_API_TOKEN=… uvicorn scene_practice.app:app_from_env --factory
"""

import asyncio
import os
import secrets
import time
from dataclasses import asdict, replace
from pathlib import Path
from typing import Annotated, Literal

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from scene_practice.dictionary import Dictionary, UnknownLearner, open_dictionary
from scene_practice.model import Model, VllmModel
from scene_practice.race import RaceSettings, Turn, prompt_for, race
from scene_practice.rules import stage_of
from scene_practice.scene import load_scene
from scene_practice.words import make_scope, plain_words

MAX_TURNS = 40
MAX_LINE_CHARACTERS = 300
# Where this server runs, from whatever region/cloud variables the platform sets (Modal does not document the name in
# its library, so every MODAL_* name mentioning REGION or CLOUD is reported). Empty when run elsewhere.
SERVER_WHERE = {k: v for k, v in os.environ.items() if k.startswith("MODAL_") and ("REGION" in k or "CLOUD" in k)}


class NewLearner(BaseModel):
    learner_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")


class Entries(BaseModel):
    entries: list[Annotated[str, Field(max_length=100)]] = Field(max_length=5000)


class Said(BaseModel):
    who: Literal["learner", "partner"]
    text: str = Field(min_length=1, max_length=MAX_LINE_CHARACTERS)


class TalkRequest(BaseModel):
    learner_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    scene_id: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    conversation: list[Said] = Field(default_factory=list, max_length=MAX_TURNS)


class Busy:
    """vLLM's running requests, read every half second. At `at` or more, a turn sends `attempts` attempts instead of
    the usual number, so a full GPU is not handed work that mostly ends in the backup line. at=0 switches it off.
    With shared_prompt on, one turn is one running request (not one per attempt): set `at` with that in mind."""

    def __init__(self, metrics_url: str | None, at: int, attempts: int,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.url, self.at, self.attempts, self._transport = metrics_url, at, attempts, transport
        self.running = 0
        self._poller: asyncio.Task | None = None

    def settings_for(self, settings: RaceSettings) -> RaceSettings:
        if not self.at or self.url is None:
            return settings
        if self._poller is None:
            self._poller = asyncio.create_task(self._poll())
        return replace(settings, attempts=self.attempts) if self.running >= self.at else settings

    async def _poll(self) -> None:
        async with httpx.AsyncClient(timeout=2, transport=self._transport) as http:
            while True:
                try:
                    self.running = running_requests((await http.get(self.url)).text)
                except (httpx.HTTPError, ValueError):
                    pass                    # keep the last reading; the turn itself never waits on this
                await asyncio.sleep(0.5)


def running_requests(metrics: str) -> int:
    """The sum of vllm:num_requests_running in vLLM's Prometheus text."""
    total = 0.0
    for line in metrics.splitlines():
        if line.startswith("vllm:num_requests_running"):
            total += float(line.rsplit(" ", 1)[1])
    return int(total)


def create_app(model: Model, dictionary: Dictionary, scenes_dir: Path, token: str,
               settings: RaceSettings = RaceSettings(), metrics_url: str | None = None,
               busy: Busy | None = None, max_turns: int = 0) -> FastAPI:
    """max_turns: admission control. With that many turns in progress, a new turn is answered 429 at once (Retry-After
    1 s) instead of joining work the GPU cannot finish within the hard stop. 0 switches it off."""
    if not token:
        raise ValueError("an API token is required: the API spends GPU time")
    busy = busy or Busy(metrics_url, at=0, attempts=settings.attempts)
    in_progress = [0]
    app = FastAPI(title="Scene practice")

    def check_token(authorization: str = Header(default="")) -> None:
        if not secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "missing or wrong token")

    guarded = [Depends(check_token)]

    @app.get("/health")
    async def health() -> dict:
        return {"ok": True}

    @app.get("/model-metrics", dependencies=guarded, response_class=PlainTextResponse)
    async def model_metrics() -> str:
        """vLLM's own counters (tokens, prefix-cache hits, queue), passed through behind the token."""
        if metrics_url is None:
            raise HTTPException(404, "no model metrics here")
        async with httpx.AsyncClient(timeout=10) as http:
            return (await http.get(metrics_url)).text

    @app.post("/learners", status_code=201, dependencies=guarded)
    def add_learner(body: NewLearner) -> dict:
        dictionary.add_learner(body.learner_id)
        return {"learner_id": body.learner_id}

    @app.post("/learners/{learner_id}/entries", dependencies=guarded)
    def add_entries(learner_id: str, body: Entries) -> dict:
        try:
            added = dictionary.add_entries(learner_id, body.entries)
            total = len(dictionary.entries(learner_id))
        except UnknownLearner:
            raise HTTPException(404, "unknown learner") from None
        except ValueError as problem:
            raise HTTPException(422, str(problem)) from None
        return {"added": added, "total": total}

    @app.get("/learners/{learner_id}/entries", dependencies=guarded)
    def get_entries(learner_id: str) -> dict:
        try:
            return {"entries": sorted(dictionary.entries(learner_id))}
        except UnknownLearner:
            raise HTTPException(404, "unknown learner") from None
        except ValueError as problem:
            raise HTTPException(422, str(problem)) from None

    @app.post("/talk", dependencies=guarded)
    async def talk(body: TalkRequest) -> dict:
        received = time.monotonic()
        if max_turns and in_progress[0] >= max_turns:
            raise HTTPException(429, "busy: try again in a moment", headers={"Retry-After": "1"})
        conversation = [said.model_dump() for said in body.conversation]
        in_progress[0] += 1
        try:
            turn = await partner_turn(model, dictionary, scenes_dir, body.learner_id, body.scene_id, conversation,
                                      busy.settings_for(settings))
        except FileNotFoundError:
            raise HTTPException(404, "unknown scene") from None
        except UnknownLearner:
            raise HTTPException(404, "unknown learner") from None
        except ValueError as problem:
            raise HTTPException(422, str(problem)) from None
        finally:
            in_progress[0] -= 1
        # turn_ms is the race alone; api_ms adds our own work around it (reading the learner's words, building the
        # prompt, packaging). A client's wait minus api_ms is travel: network and the platform's front door.
        return {**asdict(turn), "api_ms": int((time.monotonic() - received) * 1000), "server_where": SERVER_WHERE}

    return app


async def partner_turn(model: Model, dictionary: Dictionary, scenes_dir: Path, learner_id: str, scene_id: str,
                       conversation: list[dict], settings: RaceSettings = RaceSettings()) -> Turn:
    """The partner's next line for this learner in this scene. The benchmark calls this too, so it measures this path."""
    scene = load_scene(scenes_dir, scene_id)
    # Off the event loop: with a Modal Dict this read is a network call (a few dozen ms, modal.com/docs/guide/dicts)
    # and must not hold up the other turns in progress.
    known = await asyncio.to_thread(dictionary.entries, learner_id)
    if conversation and conversation[-1]["who"] != "learner":
        raise ValueError("the partner speaks after the learner: the last turn must be the learner's")
    stage = stage_of(scene, conversation)
    # The scope: the learner's dictionary, the scene's own phrases, and what the learner just said.
    scope = make_scope(known | set(scene.scene_words) | set(plain_words(stage.learner_line)))
    system, user = prompt_for(scene, known, conversation, stage)
    return await race(model, scene, stage, scope, system, user, settings)


def app_from_env() -> FastAPI:
    """The app as deployed: model, token and storage from environment variables, never from code."""
    model_url = os.environ["SCENE_MODEL_URL"].rstrip("/")
    model = VllmModel(model_url, os.environ["SCENE_MODEL_TOKEN"])
    # SCENE_DICTIONARY=modal-dict:<name> shares learners across containers; otherwise a SQLite file.
    dictionary = open_dictionary(os.environ.get("SCENE_DICTIONARY")
                                 or os.environ.get("SCENE_DICTIONARY_PATH", "learners.sqlite3"))
    scenes_dir = Path(os.environ.get("SCENE_SCENES_DIR", Path(__file__).resolve().parent.parent / "scenes"))
    # Experiment switches, all off unless set: SCENE_SHARED_PROMPT=1 (n=3 in one request); SCENE_BUSY_RUNNING=<n>
    # with SCENE_BUSY_ATTEMPTS=<k> (k attempts while vLLM runs n or more requests).
    settings = RaceSettings(shared_prompt=os.environ.get("SCENE_SHARED_PROMPT") == "1")
    busy = Busy(f"{model_url}/metrics", at=int(os.environ.get("SCENE_BUSY_RUNNING", "0")),
                attempts=int(os.environ.get("SCENE_BUSY_ATTEMPTS", "2")))
    return create_app(model, dictionary, scenes_dir, os.environ["SCENE_API_TOKEN"], settings=settings,
                      metrics_url=f"{model_url}/metrics", busy=busy,
                      max_turns=int(os.environ.get("SCENE_MAX_TURNS", "0")))
