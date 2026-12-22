"""
dev_server.py - the practice website: on your own computer as below, and in public via deploy/modal_site.py (which
adds rate limits, the daily GPU pool, and Google/GitHub sign-in: web/limits.py, web/auth.py).

    .venv/bin/uvicorn web.dev_server:site_from_env --factory --port 8080       # then open http://127.0.0.1:8080

The browser never sees the API token. This server serves the page from web/static/ and passes only the routes the
page needs on to the scene API, adding the token itself. Settings: SCENE_API_URL (default: the Modal deployment);
the token from SCENE_API_TOKEN, else SCENE_MODEL_TOKEN in .env (the deployment uses that value for both);
SCENE_TTS_URL, the partner's voice (deploy/modal_tts.py), for POST /api/speak (unset: the page uses the browser's voice).
POST /api/learners/{id}/hear (the learner's spoken line -> text) goes to the scene API, which runs speech recognition.
"""

import json
import os
import re
from pathlib import Path

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask

from web.auth import ACCOUNT_PREFIXES, Auth, account_of, add_auth_routes, auth_from_env
from web.limits import Limits

HERE = Path(__file__).resolve().parent
DEFAULT_API_URL = "https://wh-tjsxi--scene-practice-vllm-serve.us-east.modal.run"
WAKE_SECONDS = 900                  # a sleeping GPU takes about 2 minutes to wake; Modal redirects meanwhile
LEARNER = r"[A-Za-z0-9_-]{1,64}"
PASSED_ON = re.compile(rf"GET /health|GET /scenes|POST /learners|POST /learners/{LEARNER}/(entries|material|targets)|"
                       rf"GET /learners/{LEARNER}/(entries|targets)|POST /talk")
# Study material: the page sends at most 20,000 characters of text (scene_practice/material.py); in JSON that is at
# most 6 bytes a character ("\uXXXX"), so anything bigger is refused here, before it is read on.
MAX_MATERIAL_BYTES = 20_000 * 6 + 1_000
TOO_MUCH_TEXT = "That's too much text at once: 20,000 characters at most. 文字太多：一次最多 20,000 个字符。"
# A spoken line (POST /api/learners/{id}/hear): the same limits as the API's (scene_practice/hearing.py; a test keeps
# them equal). Copied, not imported: the public site's image ships web/ only (deploy/modal_site.py).
AUDIO_TYPES = ("audio/wav", "audio/x-wav", "audio/wave")
MAX_AUDIO_BYTES = 15 * 16000 * 2 + 1024        # 15 s of 16 kHz mono 16-bit, plus room for the WAV header
TOO_LONG_AUDIO = "That's too long: 15 seconds at most. 太长了：最多 15 秒。"
# A whole spoken turn (POST /api/learners/{id}/turn): one JSON line (the conversation so far), then the WAV. The same
# limits as the API's (scene_practice/app.py TURN_TYPE, MAX_TURN_JSON; a test keeps them equal).
TURN_TYPE = "application/x-scene-turn"
MAX_TURN_JSON = 80_000
# Connections to the GPUs stay open between lines (httpx closes idle ones after 5 s; a learner speaks every ~10 s), so
# a line does not pay a new TLS handshake.
KEEPALIVE_S = 300.0
# A spoken turn's answer must reach the page piece by piece (heard, line, then the voice as it is made). Modal's web
# proxy zstd-compresses this content type for browsers and holds the stream until it ends (measured 2026-12-22, Chrome
# and WebKit: all pieces in one chunk at the end; with "identity" each piece arrives as sent). "identity" = sent as is.
STREAM_HEADERS = {"cache-control": "no-store", "content-encoding": "identity"}


REGIONS = ("us", "eu", "ap")
REFUSALS = {   # (reason, signed in) -> the message shown on the page; both languages, the page shows it as is
    "minute": "Too many requests in a minute: please wait a little. 请求太频繁，请稍等片刻。",
    "visitor_day": "That's today's guest allowance: sign in for more, or come back tomorrow. "
                   "今天的访客额度已用完：登录可获得更多，或明天再来。",
    "visitor_day_account": "That's today's practice allowance: come back tomorrow. 今天的练习额度已用完，明天再来吧。",
    "pool_day": "The practice site has used today's shared time: come back tomorrow (it resets at midnight UTC). "
                "今天的共享练习时间已用完，明天再来吧（UTC 午夜重置）。",
}


def create_site(api_url: str, token: str, transport: httpx.AsyncBaseTransport | None = None,
                region_urls: dict[str, str] | None = None, limits: Limits | None = None, auth: Auth | None = None,
                auth_transport: httpx.AsyncBaseTransport | None = None, tts_url: str = "") -> FastAPI:
    """region_urls: a deployed region's address ({"eu": "https://…"}). The page names its learner's home region in the
    X-Scene-Region header; a region with no address yet (or none named) goes to api_url.
    limits: the public site's rate limits and daily pool (None: no limits, as on your own computer).
    auth: Google/GitHub sign-in (None: guests only). A signed-in learner may touch only their own learner id.
    tts_url: the partner's voice (deploy/modal_tts.py); "" = no /api/speak (the page then uses the browser's voice)."""
    if not token:
        raise ValueError("an API token is required")
    urls = {"": api_url, **{name: url for name, url in (region_urls or {}).items() if name in REGIONS and url}}
    keep = httpx.Limits(keepalive_expiry=KEEPALIVE_S)
    clients = {name: httpx.AsyncClient(base_url=url.rstrip("/"), headers={"Authorization": f"Bearer {token}"},
                                       timeout=WAKE_SECONDS, follow_redirects=True, transport=transport, limits=keep)
               for name, url in urls.items()}
    voice = httpx.AsyncClient(base_url=tts_url.rstrip("/"), headers={"Authorization": f"Bearer {token}"},
                              timeout=WAKE_SECONDS, follow_redirects=True, transport=transport,
                              limits=keep) if tts_url else None
    site = FastAPI(title="Scene practice")
    allowance = {"guest": limits.tiers[False][1], "signed_in": limits.tiers[True][1]} if limits else None
    add_auth_routes(site, auth, httpx.AsyncClient(timeout=15, transport=auth_transport), allowance)

    @site.post("/api/speak")
    async def speak(request: Request) -> Response:
        """The partner's line as audio: raw PCM (s16le, mono) streamed through, sample rate in x-audio-sample-rate.
        Counts per minute and toward the daily pool (on the voice GPU), not toward the day's partner lines."""
        if voice is None:
            return JSONResponse({"detail": "no voice server here"}, 404)
        try:
            data = json.loads(await request.body())
        except ValueError:
            data = None
        if (not isinstance(data, dict) or not isinstance(data.get("text"), str) or not 0 < len(data["text"]) <= 500
                or data.get("language") not in ("en", "zh")):
            return JSONResponse({"detail": "need text (1-500 characters) and language en or zh"}, 422)
        who = account_of(request, auth)
        if limits is not None:
            refused = await limits.refuse(who["account"] if who else _address(request), who is not None,
                                          turn=False, gpu="voice")
            if refused:
                reason, seconds = refused
                return JSONResponse({"detail": REFUSALS[reason], "limit": reason}, 429,
                                    headers={"Retry-After": str(seconds)})
        try:
            answer = await voice.send(voice.build_request("POST", "/speak",
                                                          json={"text": data["text"], "language": data["language"]}),
                                      stream=True)
        except httpx.HTTPError as problem:
            return JSONResponse({"detail": f"the voice server could not be reached: {type(problem).__name__}"}, 502)
        if answer.status_code != 200:
            content = await answer.aread()
            await answer.aclose()
            return Response(content, answer.status_code, media_type=answer.headers.get("content-type"))
        return StreamingResponse(answer.aiter_raw(), media_type="audio/pcm", background=BackgroundTask(answer.aclose),
                                 headers={"x-audio-sample-rate": answer.headers.get("x-audio-sample-rate", "24000"),
                                          "cache-control": "no-store"})

    @site.post("/api/learners/{learner_id}/hear")
    async def hear(learner_id: str, request: Request) -> Response:
        """The learner's spoken line -> text (speech recognition on the scene GPU, scene_practice/hearing.py). Body: a
        16 kHz mono 16-bit WAV, at most 15 s (the page records and converts it). Only this learner's own id; counts per
        minute and toward the daily pool on the scene GPU (already awake for the conversation), not as a partner line.
        The audio is passed on in memory and never kept."""
        if re.fullmatch(LEARNER, learner_id) is None or request.query_params.get("language") not in ("en", "zh"):
            return JSONResponse({"detail": "need a learner id and language en or zh"}, 422)
        if request.headers.get("content-type", "").split(";")[0].strip().lower() not in AUDIO_TYPES:
            return JSONResponse({"detail": "send audio/wav"}, 415)
        if int(request.headers.get("content-length") or 0) > MAX_AUDIO_BYTES:
            return JSONResponse({"detail": TOO_LONG_AUDIO}, 413)
        body = bytearray()
        async for part in request.stream():
            body += part
            if len(body) > MAX_AUDIO_BYTES:
                return JSONResponse({"detail": TOO_LONG_AUDIO}, 413)
        who = account_of(request, auth)
        _, problem = _check_owner(f"learners/{learner_id}/hear", b"", who, reserve=auth is not None)
        if problem:
            return JSONResponse({"detail": problem}, 403)
        if limits is not None:
            refused = await limits.refuse(who["account"] if who else _address(request), who is not None,
                                          turn=False, gpu="scene")
            if refused:
                reason, seconds = refused
                key = "visitor_day_account" if reason == "visitor_day" and who else reason
                return JSONResponse({"detail": REFUSALS[key], "limit": reason}, 429, headers={"Retry-After": str(seconds)})
        api = clients.get(request.headers.get("x-scene-region", ""), clients[""])
        try:
            answer = await api.post(f"/learners/{learner_id}/hear", params={"language": request.query_params["language"]},
                                    content=bytes(body), headers={"Content-Type": "audio/wav"})
        except httpx.HTTPError as problem:
            return JSONResponse({"detail": f"the practice server could not be reached: {type(problem).__name__}"}, 502)
        finally:
            body.clear()
        headers = {"Retry-After": answer.headers["retry-after"]} if "retry-after" in answer.headers else None
        return Response(answer.content, answer.status_code, media_type=answer.headers.get("content-type"), headers=headers)

    @site.post("/api/learners/{learner_id}/turn")
    async def spoken_turn(learner_id: str, request: Request) -> Response:
        """A whole spoken turn in ONE request (scene_practice/app.py POST /learners/{id}/turn): the clip and the
        conversation so far go to the scene GPU, which hears it, answers, and asks the voice GPU itself; the answer
        (JSON lines, then the voice as PCM) streams back through here. Only this learner's own id; counts as one
        partner line, per minute, and toward the daily pool on both GPUs. The audio is passed on in memory, never kept."""
        if re.fullmatch(LEARNER, learner_id) is None:
            return JSONResponse({"detail": "need a learner id"}, 422)
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != TURN_TYPE:
            return JSONResponse({"detail": f"send {TURN_TYPE}"}, 415)
        limit = MAX_AUDIO_BYTES + MAX_TURN_JSON
        if int(request.headers.get("content-length") or 0) > limit:
            return JSONResponse({"detail": TOO_LONG_AUDIO}, 413)
        body = bytearray()
        async for part in request.stream():
            body += part
            if len(body) > limit:
                return JSONResponse({"detail": TOO_LONG_AUDIO}, 413)
        who = account_of(request, auth)
        _, problem = _check_owner(f"learners/{learner_id}/turn", b"", who, reserve=auth is not None)
        if problem:
            return JSONResponse({"detail": problem}, 403)
        if limits is not None:
            refused = await limits.refuse(who["account"] if who else _address(request), who is not None,
                                          turn=True, gpu=("scene", "voice") if voice is not None else "scene")
            if refused:
                reason, seconds = refused
                key = "visitor_day_account" if reason == "visitor_day" and who else reason
                return JSONResponse({"detail": REFUSALS[key], "limit": reason}, 429, headers={"Retry-After": str(seconds)})
        api = clients.get(request.headers.get("x-scene-region", ""), clients[""])
        try:
            answer = await api.send(api.build_request("POST", f"/learners/{learner_id}/turn", content=bytes(body),
                                                      headers={"Content-Type": TURN_TYPE}), stream=True)
        except httpx.HTTPError as problem:
            return JSONResponse({"detail": f"the practice server could not be reached: {type(problem).__name__}"}, 502)
        finally:
            body.clear()
        if answer.status_code != 200:
            content = await answer.aread()
            await answer.aclose()
            headers = {"Retry-After": answer.headers["retry-after"]} if "retry-after" in answer.headers else None
            return Response(content, answer.status_code, media_type=answer.headers.get("content-type"), headers=headers)
        return StreamingResponse(answer.aiter_raw(), media_type=TURN_TYPE, background=BackgroundTask(answer.aclose),
                                 headers=STREAM_HEADERS)

    @site.api_route("/api/{path:path}", methods=["GET", "POST"])
    async def pass_on(path: str, request: Request) -> Response:
        route = f"{request.method} /{path}"
        if PASSED_ON.fullmatch(route) is None:
            return Response(status_code=404)
        material = path.endswith("/material")
        if material and int(request.headers.get("content-length") or 0) > MAX_MATERIAL_BYTES:
            return JSONResponse({"detail": TOO_MUCH_TEXT}, 413)
        body = await request.body()
        if material and len(body) > MAX_MATERIAL_BYTES:
            return JSONResponse({"detail": TOO_MUCH_TEXT}, 413)
        who = account_of(request, auth)
        body, problem = _check_owner(path, body, who, reserve=auth is not None)
        if problem:
            return JSONResponse({"detail": problem}, 403)
        if limits is not None:
            refused = await limits.refuse(who["account"] if who else _address(request), who is not None,
                                          turn=route == "POST /talk")
            if refused:
                reason, seconds = refused
                key = "visitor_day_account" if reason == "visitor_day" and who else reason
                return JSONResponse({"detail": REFUSALS[key], "limit": reason}, 429,
                                    headers={"Retry-After": str(seconds)})
        api = clients.get(request.headers.get("x-scene-region", ""), clients[""])
        try:
            answer = await api.request(request.method, f"/{path}", content=body,
                                       headers={"Content-Type": "application/json"})
        except httpx.HTTPError as problem:
            return Response(f'{{"detail": "the practice server could not be reached: {type(problem).__name__}"}}',
                            502, media_type="application/json")
        return Response(answer.content, answer.status_code, media_type=answer.headers.get("content-type"))

    site.mount("/", StaticFiles(directory=HERE / "static", html=True))
    return site


def _address(request: Request) -> str:
    """The visitor's internet address: the first X-Forwarded-For entry (set by the hosting proxy), else the peer."""
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return forwarded or (request.client.host if request.client else "unknown")


def _check_owner(path: str, body: bytes, who: dict | None, reserve: bool) -> tuple[bytes, str | None]:
    """Every learner id the request names (in its path or its JSON body) must be the signed-in learner's own; a guest
    may not use an account's id (reserve: only when sign-in exists). Returns the body to send on (re-encoded when it
    was read, so the API sees exactly what was checked) and a problem, if any."""
    ids = []
    if match := re.fullmatch(rf"learners/({LEARNER})/(entries|material|targets|hear|turn)", path):
        ids.append(match[1])
    if path in ("learners", "talk"):
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        if isinstance(data, dict) and "learner_id" in data:
            ids.append(data["learner_id"])
            body = json.dumps(data).encode()
    for named in ids:
        if who is not None and named != who["learner_id"]:
            return body, "Signed-in learners can only use their own word list. 登录后只能使用自己的单词表。"
        if who is None and reserve and isinstance(named, str) and named.startswith(ACCOUNT_PREFIXES):
            return body, "That practice name belongs to a signed-in account: pick another. 这个练习名属于已登录账户，请换一个。"
    return body, None


def _token_from_env() -> str:
    token = os.environ.get("SCENE_API_TOKEN", "")
    env_file = HERE.parent / ".env"
    if not token and env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "SCENE_MODEL_TOKEN":
                token = value.strip().strip("'\"")
    return token


def site_from_env() -> FastAPI:
    regions = {name: os.environ.get(f"SCENE_API_URL_{name.upper()}", "") for name in REGIONS}
    return create_site(os.environ.get("SCENE_API_URL", DEFAULT_API_URL), _token_from_env(), region_urls=regions,
                       auth=auth_from_env(), tts_url=os.environ.get("SCENE_TTS_URL", ""))
