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

import os
import secrets
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Literal

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from scene_practice.dictionary import LearnerDictionary, UnknownLearner
from scene_practice.model import Model, VllmModel
from scene_practice.race import RaceSettings, Turn, prompt_for, race
from scene_practice.rules import stage_of
from scene_practice.scene import load_scene
from scene_practice.words import make_scope, plain_words

MAX_TURNS = 40
MAX_LINE_CHARACTERS = 300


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


def create_app(model: Model, dictionary: LearnerDictionary, scenes_dir: Path, token: str,
               settings: RaceSettings = RaceSettings(), metrics_url: str | None = None) -> FastAPI:
    if not token:
        raise ValueError("an API token is required: the API spends GPU time")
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
        conversation = [said.model_dump() for said in body.conversation]
        try:
            turn = await partner_turn(model, dictionary, scenes_dir, body.learner_id, body.scene_id, conversation,
                                      settings)
        except FileNotFoundError:
            raise HTTPException(404, "unknown scene") from None
        except UnknownLearner:
            raise HTTPException(404, "unknown learner") from None
        except ValueError as problem:
            raise HTTPException(422, str(problem)) from None
        return asdict(turn)

    return app


async def partner_turn(model: Model, dictionary: LearnerDictionary, scenes_dir: Path, learner_id: str, scene_id: str,
                       conversation: list[dict], settings: RaceSettings = RaceSettings()) -> Turn:
    """The partner's next line for this learner in this scene. The benchmark calls this too, so it measures this path."""
    scene = load_scene(scenes_dir, scene_id)
    known = dictionary.entries(learner_id)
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
    dictionary = LearnerDictionary(os.environ.get("SCENE_DICTIONARY_PATH", "learners.sqlite3"))
    scenes_dir = Path(os.environ.get("SCENE_SCENES_DIR", Path(__file__).resolve().parent.parent / "scenes"))
    return create_app(model, dictionary, scenes_dir, os.environ["SCENE_API_TOKEN"], metrics_url=f"{model_url}/metrics")
