"""
voicing.py - the partner's line -> its voice, asked by the scene API itself (server to server), so a spoken turn is ONE
request from the page (POST /learners/{id}/turn in app.py): the voice GPU (deploy/modal_tts.py, front: deploy/tts_front.py)
streams raw PCM back through this container to the page.

    Voicing(url, token).open(text, language) -> Voiced | Unvoiced     waits at most first_audio_s for the first audio
    Voicing.prewarm()            GET /health while the learner's speech is being heard: the connection is open (and a
                                 sleeping voice GPU starts waking) by the time the line is ready

Not waited for: a voice GPU that sends no audio within first_audio_s (asleep: waking takes minutes; or a stall). The
turn goes on without audio (the page uses the browser's voice) and that request keeps going in the background (it is the
wake-up). While it runs, later lines skip the voice at once ("warming"), but for at most warming_max_s: one hung request
never silences the voice for the rest of the conversation. Audio passes through in memory, never stored nor logged.
"""

import asyncio
import time
from dataclasses import dataclass
from typing import AsyncIterator, Callable

import httpx

FIRST_AUDIO_S = 1.2        # measured warm first audio is ~0.1-0.3 s; above this the GPU is asleep or stuck
WARMING_MAX_S = 30.0
KEEPALIVE_S = 300.0        # httpx closes idle connections after 5 s by default; lines are ~10 s apart


@dataclass
class Voiced:
    rate: int
    first: bytes                    # the first audio bytes (whole 16-bit samples, from the voice front)
    rest: AsyncIterator[bytes]      # the remaining audio; closing it closes the request to the voice GPU
    first_ms: int                   # from asking to the first audio bytes, measured here


@dataclass
class Unvoiced:
    why: str                        # "slow" | "warming" | "error"


class Voicing:
    def __init__(self, url: str, token: str, first_audio_s: float = FIRST_AUDIO_S, warming_max_s: float = WARMING_MAX_S,
                 transport: httpx.AsyncBaseTransport | None = None, clock: Callable[[], float] = time.monotonic):
        # A long read timeout: a request to a sleeping voice GPU is held by Modal while it wakes (the background one).
        self._http = httpx.AsyncClient(base_url=url.rstrip("/"), headers={"Authorization": f"Bearer {token}"},
                                       timeout=httpx.Timeout(900, connect=10), follow_redirects=True,
                                       limits=httpx.Limits(keepalive_expiry=KEEPALIVE_S), transport=transport)
        self.first_audio_s, self.warming_max_s, self.clock = first_audio_s, warming_max_s, clock
        self._warming_since: float | None = None
        self._background: set[asyncio.Task] = set()

    def warming(self) -> bool:
        return self._warming_since is not None and self.clock() - self._warming_since < self.warming_max_s

    async def prewarm(self) -> None:
        try:
            await self._http.get("/health", timeout=self.first_audio_s)
        except httpx.HTTPError:
            pass                    # only a head start; open() decides

    async def _first_audio(self, text: str, language: str):
        answer = await self._http.send(self._http.build_request("POST", "/speak",
                                                                json={"text": text, "language": language}), stream=True)
        if answer.status_code != 200:
            await answer.aclose()
            raise RuntimeError(f"voice answered {answer.status_code}")
        chunks = answer.aiter_raw()
        async for chunk in chunks:
            if chunk:
                return answer, chunks, chunk
        await answer.aclose()
        raise RuntimeError("voice sent no audio")

    async def open(self, text: str, language: str) -> Voiced | Unvoiced:
        if self.warming():
            return Unvoiced("warming")
        started = self.clock()
        task = asyncio.create_task(self._first_audio(text, language))
        done, _ = await asyncio.wait({task}, timeout=self.first_audio_s)
        if not done:
            self._warming_since = self.clock()
            background = asyncio.create_task(self._finish(task))
            self._background.add(background)
            background.add_done_callback(self._background.discard)
            return Unvoiced("slow")
        try:
            answer, chunks, first = task.result()
        except (httpx.HTTPError, RuntimeError):
            return Unvoiced("error")
        first_ms = int((self.clock() - started) * 1000)

        async def rest() -> AsyncIterator[bytes]:
            try:
                async for chunk in chunks:
                    yield chunk
            finally:
                await answer.aclose()
        return Voiced(int(answer.headers.get("x-audio-sample-rate", 24000)), first, rest(), first_ms)

    async def _finish(self, task: asyncio.Task) -> None:
        """A request that was too slow: let it finish (it wakes the voice GPU), drop its audio, end the warming."""
        try:
            answer, chunks, _ = await task
            try:
                async for _ in chunks:
                    pass
            finally:
                await answer.aclose()
        except Exception:           # noqa: BLE001 - background only: nothing waits for it
            pass
        finally:
            self._warming_since = None
