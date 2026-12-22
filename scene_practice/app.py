"""
app.py - the web API.

    POST /learners                     {"learner_id"}                         create a learner (idempotent)
    POST /learners/{id}/entries        {"entries": ["coffee", "here you go"]} add known words or phrases
    GET  /learners/{id}/entries                                               the learner's dictionary
    POST /learners/{id}/material       {"text", "scene_id"}  study material -> the words to learn (its "syllabus");
                                       replaces the learner's targets. The text is read, never stored nor sent on.
    GET  /learners/{id}/targets                                               the words the learner is learning now
    POST /learners/{id}/targets        {"keep": [...]}  keeps only these of the current targets (the page's "x")
    GET  /scenes                                                              the scenes: id, language, place, partner
    POST /talk                         {"learner_id", "scene_id", "conversation": [{"who", "text"}]}
                                       -> the partner's next line, its new words (and which are targets), their
                                          meanings in the learner's language (meanings.py), the targets the
                                          learner just used (now known), whether the scene ended, and the race report
    POST /learners/{id}/hear?language=en|zh   body: the learner's spoken line, a 16 kHz mono 16-bit WAV (at most 15 s)
                                       -> {"text", "seconds", "asr_ms"}. Speech recognition on our GPU (hearing.py);
                                       the audio is used for this request only: never stored, never logged.
    POST /learners/{id}/turn           a whole SPOKEN turn in one request (hear + talk + the partner's voice), body
                                       (application/x-scene-turn): one JSON line {"scene_id", "conversation"} (so far),
                                       "\\n", then the WAV. Answers a stream: JSON lines {"heard"}, {"turn"} (as /talk)
                                       or {"error"}, {"audio": {"rate"} | null, "why"}, then the voice as raw PCM.
                                       The voice is asked server to server (voicing.py); the line spoken is exactly the
                                       one /talk would return, after all its checks.
    GET  /model-metrics                                                       vLLM's counters (Prometheus text)
    GET  /health                                                              the only route without the token

Every route but /health needs "Authorization: Bearer <SCENE_API_TOKEN>": the API spends GPU time.
Run:  SCENE_MODEL_URL=… SCENE_MODEL_TOKEN=… SCENE_API_TOKEN=… uvicorn scene_practice.app:app_from_env --factory
"""

import asyncio
import json
import os
import secrets
import time
from dataclasses import asdict, replace
from pathlib import Path
from typing import Annotated, AsyncIterator, Literal

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Path as PathParam, Query, Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from scene_practice.hearing import (AUDIO_TYPES, MAX_BYTES, BadAudio, Hearing, HearingUnavailable, VllmHearing,
                                    check_wav)
from scene_practice.dictionary import MAX_TARGETS, Dictionary, UnknownLearner, learn, open_dictionary
from scene_practice.material import MAX_MATERIAL_CHARACTERS, MAX_TARGETS as SYLLABUS_WORDS, syllabus_of
from scene_practice.meanings import meanings_for, warm as warm_meanings
from scene_practice.model import Model, VllmModel
from scene_practice.race import RaceSettings, Turn, prompt_for, race
from scene_practice.rules import stage_of
from scene_practice.scene import load_scene
from scene_practice.voicing import Unvoiced, Voicing
from scene_practice.words import make_scope, plain_words

MAX_TURNS = 40
MAX_LINE_CHARACTERS = 300
TURN_TYPE = "application/x-scene-turn"
# The JSON line of a spoken turn: 39 lines of at most 300 characters, at most 6 bytes each in JSON ("\uXXXX"), plus keys.
MAX_TURN_JSON = 80_000
# Where this server runs, from whatever region/cloud variables the platform sets (Modal does not document the name in
# its library, so every MODAL_* name mentioning REGION or CLOUD is reported). Empty when run elsewhere.
SERVER_WHERE = {k: v for k, v in os.environ.items() if k.startswith("MODAL_") and ("REGION" in k or "CLOUD" in k)}


class NewLearner(BaseModel):
    learner_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")


class Entries(BaseModel):
    entries: list[Annotated[str, Field(max_length=100)]] = Field(max_length=5000)


class Material(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_MATERIAL_CHARACTERS)
    scene_id: str = Field(pattern=r"^[a-z0-9_]{1,40}$")


class Keep(BaseModel):
    keep: list[Annotated[str, Field(max_length=100)]] = Field(max_length=MAX_TARGETS)


class Said(BaseModel):
    who: Literal["learner", "partner"]
    text: str = Field(min_length=1, max_length=MAX_LINE_CHARACTERS)


class TalkRequest(BaseModel):
    learner_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    scene_id: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    conversation: list[Said] = Field(default_factory=list, max_length=MAX_TURNS)


class SpokenTurn(BaseModel):
    """The JSON line of POST /learners/{id}/turn: the conversation before the spoken line (which is added here)."""
    scene_id: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    conversation: list[Said] = Field(default_factory=list, max_length=MAX_TURNS - 1)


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
               busy: Busy | None = None, max_turns: int = 0, hearing: Hearing | None = None,
               voicing: Voicing | None = None, test_knobs: bool = False) -> FastAPI:
    """max_turns: admission control. With that many turns in progress, a new turn is answered 429 at once (Retry-After
    1 s) instead of joining work the GPU cannot finish within the hard stop. 0 switches it off.
    hearing: speech recognition for POST /learners/{id}/hear and /turn (None: those routes answer 404).
    voicing: the partner's voice for POST /learners/{id}/turn (None: its turns come without audio, "why": "off").
    test_knobs: POST /test-settings changes the race settings, busy switch and admission limit while running, so one
    temporary test GPU can measure several settings without a redeploy (SCENE_TEST_KNOBS=1; never on the live app)."""
    if not token:
        raise ValueError("an API token is required: the API spends GPU time")
    busy = busy or Busy(metrics_url, at=0, attempts=settings.attempts)
    in_progress = [0]
    live = {"settings": settings, "max_turns": max_turns}
    app = FastAPI(title="Scene practice")

    def check_token(authorization: str = Header(default="")) -> None:
        if not secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "missing or wrong token")

    guarded = [Depends(check_token)]

    if test_knobs:
        @app.post("/test-settings", dependencies=guarded)
        async def test_settings(body: dict) -> dict:
            fields = {name: body[name] for name in ("attempts", "max_tokens", "constrain", "shared_prompt",
                                                     "hard_stop_seconds", "extra_wait_seconds") if name in body}
            live["settings"] = replace(live["settings"], **fields)
            live["max_turns"] = int(body.get("max_turns", live["max_turns"]))
            busy.at = int(body.get("busy_running", busy.at))
            busy.attempts = int(body.get("busy_attempts", busy.attempts))
            return {"settings": asdict(live["settings"]), "max_turns": live["max_turns"], "busy_running": busy.at,
                    "busy_attempts": busy.attempts}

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

    @app.get("/scenes", dependencies=guarded)
    def scenes() -> dict:
        found = []
        for path in sorted(scenes_dir.glob("*.json")):
            try:
                scene = load_scene(scenes_dir, path.stem)
            except (FileNotFoundError, ValueError):
                continue                    # a bad scene file is left out, never shown
            found.append({"id": scene.id, "language": scene.language, "place": scene.place,
                          "partner_name": scene.partner_name, "situation": scene.situation})
        return {"scenes": found}

    @app.post("/learners/{learner_id}/material", dependencies=guarded)
    def material(learner_id: str, body: Material) -> dict:
        """Only single real words come out of the material (material.py); they replace the learner's targets."""
        try:
            scene = load_scene(scenes_dir, body.scene_id)
            known = dictionary.entries(learner_id)
            plan = syllabus_of(body.text, scene.language, known, scene.scene_words, SYLLABUS_WORDS)
            targets = dictionary.set_targets(learner_id, plan.targets)
        except FileNotFoundError:
            raise HTTPException(404, "unknown scene") from None
        except UnknownLearner:
            raise HTTPException(404, "unknown learner") from None
        except ValueError as problem:
            raise HTTPException(422, str(problem)) from None
        return {"scene_id": scene.id, "targets": targets, "found": plan.found, "real": plan.real,
                "already_known": plan.known, "dropped": plan.dropped, "known_total": len(known)}

    @app.get("/learners/{learner_id}/targets", dependencies=guarded)
    def get_targets(learner_id: str) -> dict:
        try:
            dictionary.entries(learner_id)          # 404 for an unknown learner
            return {"targets": dictionary.targets(learner_id)}
        except UnknownLearner:
            raise HTTPException(404, "unknown learner") from None
        except ValueError as problem:
            raise HTTPException(422, str(problem)) from None

    @app.post("/learners/{learner_id}/targets", dependencies=guarded)
    def keep_targets(learner_id: str, body: Keep) -> dict:
        """Only removes: what is kept must already be a target, so nothing new can enter the prompt this way."""
        try:
            keep = {" ".join(plain_words(word)) for word in body.keep}
            current = dictionary.targets(learner_id)
            return {"targets": dictionary.set_targets(learner_id, [word for word in current if word in keep])}
        except UnknownLearner:
            raise HTTPException(404, "unknown learner") from None
        except ValueError as problem:
            raise HTTPException(422, str(problem)) from None

    @app.post("/learners/{learner_id}/hear", dependencies=guarded)
    async def hear(request: Request, learner_id: Annotated[str, PathParam(pattern=r"^[A-Za-z0-9_-]{1,64}$")],
                   language: Literal["en", "zh"] = Query()) -> dict:
        """The learner's spoken line as text. Not a partner line: the learner id is for the site's owner check and
        counts; it is not looked up here (that would add a storage round trip to every spoken line)."""
        received = time.monotonic()
        if hearing is None:
            raise HTTPException(404, "no speech recognition here")
        if request.headers.get("content-type", "").split(";")[0].strip().lower() not in AUDIO_TYPES:
            raise HTTPException(415, "send audio/wav")
        if int(request.headers.get("content-length") or 0) > MAX_BYTES:
            raise HTTPException(413, "at most 15 seconds of audio")
        body = bytearray()
        async for part in request.stream():         # never more than MAX_BYTES in memory, whatever the header said
            body += part
            if len(body) > MAX_BYTES:
                raise HTTPException(413, "at most 15 seconds of audio")
        try:
            seconds = check_wav(bytes(body))
            started = time.monotonic()
            text = await hearing.transcribe(bytes(body), language)
        except BadAudio as problem:
            raise HTTPException(problem.status, str(problem)) from None
        except HearingUnavailable:
            raise HTTPException(503, "speech recognition is starting: try again in a moment",
                                headers={"Retry-After": "2"}) from None
        except RuntimeError:
            raise HTTPException(502, "speech recognition failed") from None
        finally:
            body.clear()
        done = time.monotonic()
        return {"text": text[:MAX_LINE_CHARACTERS], "seconds": round(seconds, 2),
                "asr_ms": int((done - started) * 1000), "api_ms": int((done - received) * 1000)}

    @app.post("/talk", dependencies=guarded)
    async def talk(body: TalkRequest) -> dict:
        received = time.monotonic()
        if live["max_turns"] and in_progress[0] >= live["max_turns"]:
            raise HTTPException(429, "busy: try again in a moment", headers={"Retry-After": "1"})
        conversation = [said.model_dump() for said in body.conversation]
        in_progress[0] += 1
        try:
            turn = await partner_turn(model, dictionary, scenes_dir, body.learner_id, body.scene_id, conversation,
                                      busy.settings_for(live["settings"]))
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

    @app.post("/learners/{learner_id}/turn", dependencies=guarded)
    async def spoken_turn(request: Request,
                          learner_id: Annotated[str, PathParam(pattern=r"^[A-Za-z0-9_-]{1,64}$")]) -> StreamingResponse:
        """hear + talk + the partner's voice in one request: the page's two other round trips (and the voice's own)
        are gone. The learner's words are read while the speech is heard, and the voice connection is warmed then."""
        received = time.monotonic()
        if hearing is None:
            raise HTTPException(404, "no speech recognition here")
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != TURN_TYPE:
            raise HTTPException(415, f"send {TURN_TYPE}")
        limit = MAX_BYTES + MAX_TURN_JSON
        if int(request.headers.get("content-length") or 0) > limit:
            raise HTTPException(413, "at most 15 seconds of audio")
        body = bytearray()
        async for part in request.stream():
            body += part
            if len(body) > limit:
                raise HTTPException(413, "at most 15 seconds of audio")
        head, _, wav = bytes(body).partition(b"\n")
        body.clear()
        try:
            spoken = SpokenTurn.model_validate_json(head) if len(head) <= MAX_TURN_JSON else None
        except ValidationError:
            spoken = None
        if spoken is None:
            raise HTTPException(422, "need one JSON line {scene_id, conversation}, then the WAV")
        try:
            seconds = check_wav(wav)
            scene = load_scene(scenes_dir, spoken.scene_id)
        except BadAudio as problem:
            raise HTTPException(problem.status, str(problem)) from None
        except FileNotFoundError:
            raise HTTPException(404, "unknown scene") from None
        if live["max_turns"] and in_progress[0] >= live["max_turns"]:
            raise HTTPException(429, "busy: try again in a moment", headers={"Retry-After": "1"})
        words = asyncio.gather(asyncio.to_thread(dictionary.entries, learner_id),
                               asyncio.to_thread(dictionary.targets, learner_id))
        words.add_done_callback(lambda done: done.cancelled() or done.exception())    # read even if never awaited
        warm = asyncio.create_task(voicing.prewarm()) if voicing else None
        try:
            started = time.monotonic()
            text = (await hearing.transcribe(wav, scene.language)).strip()[:MAX_LINE_CHARACTERS]
        except HearingUnavailable:
            raise HTTPException(503, "speech recognition is starting: try again in a moment",
                                headers={"Retry-After": "2"}) from None
        except RuntimeError:
            raise HTTPException(502, "speech recognition failed") from None
        finally:
            wav = b""
        heard = {"heard": text, "seconds": round(seconds, 2), "asr_ms": int((time.monotonic() - started) * 1000),
                 "api_ms": int((time.monotonic() - received) * 1000)}
        conversation = [said.model_dump() for said in spoken.conversation] + [{"who": "learner", "text": text}]

        async def stream() -> AsyncIterator[bytes]:
            yield _line(heard)
            if not text:
                return
            in_progress[0] += 1
            try:
                turn = await partner_turn(model, dictionary, scenes_dir, learner_id, scene.id, conversation,
                                          busy.settings_for(live["settings"]), words=await words)
            except UnknownLearner:
                yield _line({"error": {"status": 404, "detail": "unknown learner"}})
                return
            except ValueError as problem:
                yield _line({"error": {"status": 422, "detail": str(problem)}})
                return
            finally:
                in_progress[0] -= 1
            yield _line({"turn": {**asdict(turn), "api_ms": int((time.monotonic() - received) * 1000),
                                  "server_where": SERVER_WHERE}})
            if voicing is None:
                yield _line({"audio": None, "why": "off"})
                return
            voiced = await voicing.open(turn.line, scene.language)     # `warm` has had the whole race to run
            if isinstance(voiced, Unvoiced):
                yield _line({"audio": None, "why": voiced.why})
                return
            try:
                yield _line({"audio": {"rate": voiced.rate, "first_ms": voiced.first_ms,
                                       "api_ms": int((time.monotonic() - received) * 1000)}})
                yield voiced.first
                async for chunk in voiced.rest:
                    yield chunk
            finally:
                await voiced.rest.aclose()

        return StreamingResponse(stream(), media_type=TURN_TYPE, headers={"cache-control": "no-store"})

    return app


def _line(data: dict) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode() + b"\n"


async def partner_turn(model: Model, dictionary: Dictionary, scenes_dir: Path, learner_id: str, scene_id: str,
                       conversation: list[dict], settings: RaceSettings = RaceSettings(),
                       words: tuple[set[str], list[str]] | None = None) -> Turn:
    """The partner's next line for this learner in this scene. The benchmark calls this too, so it measures this path.
    words: the learner's (known, targets) if already read (a spoken turn reads them while the speech is heard)."""
    scene = load_scene(scenes_dir, scene_id)
    if conversation and conversation[-1]["who"] != "learner":
        raise ValueError("the partner speaks after the learner: the last turn must be the learner's")
    # Off the event loop: with a Modal Dict these reads are network calls (a few dozen ms, modal.com/docs/guide/dicts)
    # and must not hold up the other turns in progress. Both at once, so a turn waits for one round trip, not two.
    known, targets = words if words is not None else await asyncio.gather(
        asyncio.to_thread(dictionary.entries, learner_id), asyncio.to_thread(dictionary.targets, learner_id))
    stage = stage_of(scene, conversation)
    # A target word the learner just used is learned: it moves to their known words before this turn's prompt.
    learned: set[str] = set()
    if stage.learner_line and targets:
        learned, targets = await asyncio.to_thread(learn, dictionary, learner_id, stage.learner_line, targets)
        known = known | learned
    # The scope: the learner's dictionary, the scene's own phrases, and what the learner just said. Targets are NOT
    # in it: they count as new words, within the same allowance.
    scope = make_scope(known | set(scene.scene_words) | set(plain_words(stage.learner_line)))
    system, user = prompt_for(scene, known, conversation, stage, targets)
    turn = await race(model, scene, stage, scope, system, user, settings, frozenset(targets))
    turn.learned = sorted(learned)
    # A label for each new word in the line (lesson words are among them): a dictionary look-up, no model.
    turn.meanings = meanings_for(turn.new_words + turn.target_words, scene.language)
    return turn


def app_from_env() -> FastAPI:
    """The app as deployed: model, token and storage from environment variables, never from code."""
    warm_meanings()
    model_url = os.environ["SCENE_MODEL_URL"].rstrip("/")
    model = VllmModel(model_url, os.environ["SCENE_MODEL_TOKEN"])
    # SCENE_DICTIONARY=modal-dict:<name> shares learners across containers; otherwise a SQLite file.
    dictionary = open_dictionary(os.environ.get("SCENE_DICTIONARY")
                                 or os.environ.get("SCENE_DICTIONARY_PATH", "learners.sqlite3"))
    scenes_dir = Path(os.environ.get("SCENE_SCENES_DIR", Path(__file__).resolve().parent.parent / "scenes"))
    # Experiment switches, all off unless set: SCENE_SHARED_PROMPT=1 (n=3 in one request); SCENE_BUSY_RUNNING=<n>
    # with SCENE_BUSY_ATTEMPTS=<k> (k attempts while vLLM runs n or more requests).
    # SCENE_TEACH_ATTEMPTS / SCENE_TEACH_WAIT_SECONDS: with lesson words, attempts that teach and the extra wait for
    # one already saying a lesson word (race.py RaceSettings; unset = its defaults).
    teach = {"teach_attempts": int(os.environ.get("SCENE_TEACH_ATTEMPTS", RaceSettings.teach_attempts)),
             "teach_wait_seconds": float(os.environ.get("SCENE_TEACH_WAIT_SECONDS", RaceSettings.teach_wait_seconds)),
             "teach_wait_unsaid": os.environ.get("SCENE_TEACH_WAIT_UNSAID", "1" if RaceSettings.teach_wait_unsaid
                                                 else "0") == "1"}
    # SCENE_ATTEMPTS / SCENE_MAX_TOKENS: attempts per turn and tokens per attempt; SCENE_CONSTRAIN=1: each attempt
    # may write only the learner's allowed entries (race.py RaceSettings.constrain). Unset = RaceSettings' defaults.
    settings = RaceSettings(shared_prompt=os.environ.get("SCENE_SHARED_PROMPT") == "1",
                            attempts=int(os.environ.get("SCENE_ATTEMPTS", RaceSettings.attempts)),
                            max_tokens=int(os.environ.get("SCENE_MAX_TOKENS", RaceSettings.max_tokens)),
                            constrain=os.environ.get("SCENE_CONSTRAIN") == "1", **teach)
    busy = Busy(f"{model_url}/metrics", at=int(os.environ.get("SCENE_BUSY_RUNNING", "0")),
                attempts=int(os.environ.get("SCENE_BUSY_ATTEMPTS", "2")))
    # SCENE_ASR_URL: a vLLM server with a speech model (deploy/modal_vllm.py starts one when SCENE_ASR=1); unset = no
    # /hear. Same token as the chat model.
    asr_url = os.environ.get("SCENE_ASR_URL", "")
    hearing = VllmHearing(asr_url, os.environ["SCENE_MODEL_TOKEN"]) if asr_url else None
    # SCENE_TTS_URL: the partner's voice (deploy/modal_tts.py), for spoken turns (POST /learners/{id}/turn); same token.
    tts_url = os.environ.get("SCENE_TTS_URL", "")
    voicing = Voicing(tts_url, os.environ["SCENE_MODEL_TOKEN"]) if tts_url else None
    return create_app(model, dictionary, scenes_dir, os.environ["SCENE_API_TOKEN"], settings=settings,
                      metrics_url=f"{model_url}/metrics", busy=busy,
                      max_turns=int(os.environ.get("SCENE_MAX_TURNS", "0")), hearing=hearing, voicing=voicing,
                      test_knobs=os.environ.get("SCENE_TEST_KNOBS") == "1")
