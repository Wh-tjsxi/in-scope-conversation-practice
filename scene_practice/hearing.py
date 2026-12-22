"""
hearing.py - the learner's spoken line -> text, on our own GPU (founder, 2026-12-22: "Our GPU via vLLM (server)").

    check_wav(body) -> seconds        what the page sends: 16 kHz, mono, 16-bit PCM WAV, at most MAX_SECONDS; else
                                      BadAudio (the route answers 413 / 415 / 422)
    Hearing.transcribe(wav, language) -> text           the interface; any speech recognizer can stand behind it
    VllmHearing(url, token)            vLLM's OpenAI-compatible POST /v1/audio/transcriptions (deploy/modal_vllm.py
                                      serves openai/whisper-large-v3-turbo there, on the chat GPU, as "hearing")

Why one strict format: the page decodes and resamples whatever the browser records (Safari and Chrome differ) to 16 kHz
mono PCM itself (web/static/speak/record.js), which is exactly what Whisper takes, so the server parses one simple
format and never runs a decoder on uploaded bytes. Audio is held in memory for the one request: never stored, never
logged (the API runs with --no-access-log, and no error message carries any of it).
"""

import asyncio
import struct
from typing import Protocol

import httpx

MAX_SECONDS = 15.0
RATE = 16000
HEADER_ROOM = 1024                     # a WAV may carry small extra chunks (e.g. LIST) before its data
MAX_BYTES = int(MAX_SECONDS * RATE * 2) + HEADER_ROOM
MIN_SECONDS = 0.2
AUDIO_TYPES = ("audio/wav", "audio/x-wav", "audio/wave")
# Whisper writes Mandarin in traditional or simplified characters; a simplified-character prompt steers it to
# simplified, which is what the scene and the learner's words use (checked with the measured clips, docs/RESULTS.md "Speaking").
PROMPTS = {"zh": "以下是普通话的句子。", "en": ""}


class BadAudio(ValueError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class HearingUnavailable(RuntimeError):
    """The recognizer is not up (yet): starting after a wake, or gone. The route answers 503 with Retry-After."""


class Hearing(Protocol):
    async def transcribe(self, wav: bytes, language: str) -> str: ...


def check_wav(body: bytes) -> float:
    """The clip's length in seconds if body is a 16 kHz mono 16-bit PCM WAV of MIN_SECONDS..MAX_SECONDS; else BadAudio."""
    if len(body) > MAX_BYTES:
        raise BadAudio(413, f"at most {MAX_SECONDS:g} seconds of audio")
    if len(body) < 12 or body[:4] != b"RIFF" or body[8:12] != b"WAVE":
        raise BadAudio(415, "send a WAV file (16 kHz, mono, 16-bit)")
    at, fmt, data = 12, None, None
    while at + 8 <= len(body):
        kind, size = body[at:at + 4], struct.unpack_from("<I", body, at + 4)[0]
        if kind == b"fmt " and size >= 16 and at + 8 + 16 <= len(body):
            fmt = struct.unpack_from("<HHIIHH", body, at + 8)
        elif kind == b"data":
            data = min(size, len(body) - at - 8)
            break
        at += 8 + size + (size % 2)
    if fmt is None or data is None:
        raise BadAudio(415, "send a WAV file (16 kHz, mono, 16-bit)")
    audio_format, channels, rate, _, _, bits = fmt
    if (audio_format, channels, rate, bits) != (1, 1, RATE, 16):
        raise BadAudio(415, "the WAV must be 16 kHz, mono, 16-bit PCM")
    seconds = data / (RATE * 2)
    if seconds > MAX_SECONDS:
        raise BadAudio(413, f"at most {MAX_SECONDS:g} seconds of audio")
    if seconds < MIN_SECONDS:
        raise BadAudio(422, "too short to hear anything")
    return seconds


class VllmHearing:
    """vLLM's transcription endpoint. model: the --served-model-name of the speech model."""

    def __init__(self, url: str, token: str, model: str = "hearing", timeout: float = 30, startup_wait: float = 45,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        """startup_wait: right after a wake the speech model starts a little after the chat (deploy/modal_vllm.py); a
        line spoken then waits here for it (one request) rather than being refused and retried by the page, which on
        the public site would count every retry against the learner's per-minute limit."""
        self._http = httpx.AsyncClient(base_url=url.rstrip("/"), headers={"Authorization": f"Bearer {token}"},
                                       timeout=timeout, transport=transport)
        self.model, self.startup_wait = model, startup_wait

    async def transcribe(self, wav: bytes, language: str) -> str:
        form = {"model": self.model, "language": language, "temperature": "0", "response_format": "json"}
        if PROMPTS.get(language):
            form["prompt"] = PROMPTS[language]
        deadline = asyncio.get_running_loop().time() + self.startup_wait
        while True:
            try:
                answer = await self._http.post("/v1/audio/transcriptions", data=form,
                                               files={"file": ("line.wav", wav, "audio/wav")})
                if answer.status_code not in (502, 503, 504):
                    break
                problem = f"speech model answered {answer.status_code}"
            except httpx.TransportError as error:    # not listening yet (starting after a wake) or gone
                problem = type(error).__name__
            if asyncio.get_running_loop().time() >= deadline:
                raise HearingUnavailable(problem)
            await asyncio.sleep(0.5)
        if answer.status_code != 200:
            raise RuntimeError(f"speech model answered {answer.status_code}")
        return str(answer.json().get("text", "")).strip()
