"""
tts_front.py - the small web front of the partner's voice (deploy/modal_tts.py): checks the token, turns
POST /speak {text, language} into one vLLM-Omni /v1/audio/speech request and streams the raw PCM back.

    POST /speak {"text": "...", "language": "en" | "zh"}  ->  audio/pcm (s16le, mono), header x-audio-sample-rate
    GET  /health                                          ->  {"ok": true}

Runaway guard (a TTS model can rarely loop and never reach its end token):
- max_new_tokens from the text's length: FRAMES_PER_SECOND x (estimated seconds x MARGIN + EXTRA_SECONDS). Measured
  on the 80 lines of bench/tts_lines.json (bench/results/tts-synth-qwen17-20261221-223824.json), the longest clip was
  2.13x estimated_seconds(text) (en18: 6.32 s for 2.97 s), so MARGIN = 3 leaves room. vLLM-Omni takes the field per
  request (protocol/audio.py: max_new_tokens, 1..4096) and an explicit value replaces its own text-scaled ceiling
  (tts_adapters/qwen3_tts.py), which for CustomVoice is 40 frames per text token, at least 400 frames (32 s).
- a hard stop here as well: never more audio bytes than that cap allows, never longer than its seconds + WALL_EXTRA_S
  of wall time; the stream is cut and the upstream request closed.
"""

import hmac
import math
import re
import time
from typing import AsyncIterator, Callable

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

FRAMES_PER_SECOND = 12.5          # Qwen3-TTS-12Hz codec frames per second of audio
MARGIN = 3.0
EXTRA_SECONDS = 2.0
WALL_EXTRA_S = 10.0               # generation runs faster than real time; this is only a backstop
MAX_TEXT = 500                    # characters; partner lines are one or two sentences
SAMPLE_RATE = 24000
LANGUAGES = {"en": "English", "zh": "Chinese"}

_HANZI = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_WORD = re.compile(r"[A-Za-z0-9'\u2019]+")
_PAUSE = re.compile(r"[.!?,;:。！？，；：、]")


def estimated_seconds(text: str) -> float:
    """A rough spoken length: 0.27 s per Chinese character, 0.42 s per English word or number, 0.15 s per pause."""
    return 0.27 * len(_HANZI.findall(text)) + 0.42 * len(_WORD.findall(text)) + 0.15 * len(_PAUSE.findall(text))


def audio_cap_seconds(text: str) -> float:
    return estimated_seconds(text) * MARGIN + EXTRA_SECONDS


def max_new_tokens(text: str) -> int:
    return min(4096, math.ceil(FRAMES_PER_SECOND * audio_cap_seconds(text)))


def create_front(upstream: str, token: str, voices: dict[str, str],
                 transport: httpx.AsyncBaseTransport | None = None,
                 clock: Callable[[], float] = time.monotonic) -> FastAPI:
    """upstream: the vLLM-Omni server (http://127.0.0.1:8091 in the container). voices: {"en": "ryan", "zh": "vivian"}."""
    if not token:
        raise ValueError("a token is required")
    client = httpx.AsyncClient(base_url=upstream, timeout=httpx.Timeout(60, connect=5), transport=transport)
    front = FastAPI(title="Scene practice voice")

    def allowed(request: Request) -> bool:
        given = request.headers.get("authorization", "")
        return hmac.compare_digest(given.encode(), f"Bearer {token}".encode())

    @front.get("/health")
    async def health(request: Request) -> Response:
        if not allowed(request):
            return JSONResponse({"detail": "unauthorized"}, 401)
        return JSONResponse({"ok": True})

    @front.post("/speak")
    async def speak(request: Request) -> Response:
        if not allowed(request):
            return JSONResponse({"detail": "unauthorized"}, 401)
        try:
            data = await request.json()
        except ValueError:
            data = None
        text = data.get("text") if isinstance(data, dict) else None
        language = data.get("language") if isinstance(data, dict) else None
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT or language not in LANGUAGES:
            return JSONResponse({"detail": f"need text (1-{MAX_TEXT} characters) and language en or zh"}, 422)
        body = {"input": text, "voice": voices[language], "language": LANGUAGES[language], "response_format": "pcm",
                "stream": True, "stream_format": "audio", "max_new_tokens": max_new_tokens(text)}
        try:
            answer = await client.send(client.build_request("POST", "/v1/audio/speech", json=body), stream=True)
        except httpx.HTTPError as problem:
            return JSONResponse({"detail": f"voice model unreachable: {type(problem).__name__}"}, 502)
        if answer.status_code != 200:
            detail = (await answer.aread())[:300].decode(errors="replace")
            await answer.aclose()
            return JSONResponse({"detail": f"voice model answered {answer.status_code}: {detail}"}, 502)
        rate = int(answer.headers.get("x-audio-sample-rate", SAMPLE_RATE))
        cap_s = audio_cap_seconds(text)
        return StreamingResponse(_guarded(answer, int(cap_s * rate) * 2, cap_s + WALL_EXTRA_S, clock),
                                 media_type="audio/pcm", headers={"x-audio-sample-rate": str(rate),
                                                                  "cache-control": "no-store"})

    return front


async def _guarded(answer: httpx.Response, max_bytes: int, max_wall_s: float,
                   clock: Callable[[], float]) -> AsyncIterator[bytes]:
    """The upstream PCM, in whole 16-bit samples, cut at max_bytes or after max_wall_s; a WAV header is dropped."""
    start, sent, carry, first = clock(), 0, b"", True
    try:
        async for chunk in answer.aiter_raw():
            if first and (carry + chunk)[:4] == b"RIFF":
                if len(carry + chunk) < 44:
                    carry += chunk
                    continue
                chunk, carry = (carry + chunk)[44:], b""
            first = False
            chunk, carry = carry + chunk, b""
            if len(chunk) % 2:
                chunk, carry = chunk[:-1], chunk[-1:]
            chunk = chunk[:max(0, max_bytes - sent)]
            if chunk:
                sent += len(chunk)
                yield chunk
            if sent >= max_bytes or clock() - start > max_wall_s:
                print(f"voice guard: stream cut at {sent} bytes, {clock() - start:.1f} s", flush=True)
                break
    finally:
        await answer.aclose()
