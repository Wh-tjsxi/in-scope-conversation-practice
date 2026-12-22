"""
limits.py - crude cost control for the public website: a per-visitor rate limit and one shared daily pool.

WHY a pool of GPU-awake time, not of turns: the GPU is billed while it is awake, and it stays awake IDLE_SECONDS after
the last request (deploy/modal_vllm.py SCALEDOWN_SECONDS). One visitor sending a line every two minutes would keep it
awake all day, so a turn count cannot bound the bill. The pool estimates awake time instead: a request to a sleeping
GPU adds a cold start plus the idle tail; a request while awake extends the tail. When today's estimate reaches the
budget, every request is refused until midnight UTC.

The pool is kept in a store that outlives the website's container (a Modal Dict when deployed), so a restart cannot
reset it. Per-visitor counts are only for fairness and live in memory. The visitor is the first X-Forwarded-For address;
it can be faked, which is why the pool, not the visitor limit, is the cost cap. Outside it all: Modal's workspace
budget (set by the owner in Usage & Billing).
"""

import asyncio
import time
from collections import defaultdict, deque
from typing import Any, Callable, Protocol

IDLE_SECONDS = 120          # the GPU stays awake this long after the last request (SCALEDOWN_SECONDS)
WAKE_SECONDS = 121          # a measured cold start (docs/RESULTS.md)
# The partner's voice runs on its own GPU (deploy/modal_tts.py), with its own wake and idle tail. Both are L4s billed
# the same per second, so they share ONE daily budget: "awake" in the pool is the sum of both GPUs' estimated awake
# time; each GPU keeps its own "awake until" ("until" for the scene GPU, "until_voice" for the voice GPU).
VOICE_IDLE_SECONDS = 120    # deploy/modal_tts.py SCALEDOWN_SECONDS
VOICE_WAKE_SECONDS = 400    # measured 2026-12-22 (voice v2: Qwen with CUDA graphs + Kokoro): 375-379 s to ready in the container, ~6.5 min from the request (proofs/voice/production-v2.md)
GPUS = {"scene": ("until", WAKE_SECONDS, IDLE_SECONDS), "voice": ("until_voice", VOICE_WAKE_SECONDS, VOICE_IDLE_SECONDS)}


class Store(Protocol):
    async def get(self, key: str) -> Any: ...
    async def put(self, key: str, value: Any) -> None: ...


class MemoryStore:
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    async def get(self, key: str) -> Any:
        return self.data.get(key)

    async def put(self, key: str, value: Any) -> None:
        self.data[key] = value


class ModalDictStore:
    def __init__(self, name: str) -> None:
        import modal                                   # only where Modal runs the site
        self._dict = modal.Dict.from_name(name, create_if_missing=True)

    async def get(self, key: str) -> Any:
        return await self._dict.get.aio(key)

    async def put(self, key: str, value: Any) -> None:
        await self._dict.put.aio(key, value)


class Limits:
    """guest and signed_in: (requests per minute, requests per day) for one visitor. A guest is counted by address,
    a signed-in learner by account; both draw on the same daily pool."""

    def __init__(self, store: Store, guest: tuple[int, int], signed_in: tuple[int, int], pool_minutes: float,
                 clock: Callable[[], float] = time.time) -> None:
        self.store, self.tiers = store, {False: guest, True: signed_in}
        self.pool_seconds, self.clock = pool_minutes * 60, clock
        self._recent: dict[str, deque] = defaultdict(deque)
        self._today: dict[tuple[str, str], int] = defaultdict(int)
        self._lock = asyncio.Lock()
        # Today's pool, read from the store once per container and day, then kept here: the site runs ONE container
        # (deploy/modal_site.py max_containers=1), so it is the only writer. Writes go to the store in the background,
        # in order, latest value last: a Modal Dict get + put took 210-330 ms (measured 2026-12-22), on every line.
        self._pools: dict[str, dict] = {}
        self._unsaved: dict[str, dict] = {}
        self._saver: asyncio.Task | None = None

    async def flush(self) -> None:
        """Wait until every pool update is in the store."""
        while self._saver is not None and not self._saver.done():
            await self._saver

    def _save(self, key: str, pool: dict) -> None:
        self._unsaved[key] = pool
        if self._saver is None or self._saver.done():
            self._saver = asyncio.create_task(self._save_all())

    async def _save_all(self) -> None:
        while self._unsaved:
            key, pool = next(iter(self._unsaved.items()))
            try:
                await self.store.put(key, pool)
            except Exception as problem:                # kept in _unsaved: the next request tries again
                print(f"limits: the pool could not be saved ({type(problem).__name__}); trying again later")
                return
            if self._unsaved.get(key) is pool:          # not replaced by a newer value meanwhile
                del self._unsaved[key]

    def _day(self, now: float) -> str:
        return time.strftime("%Y-%m-%d", time.gmtime(now))

    async def refuse(self, visitor: str, signed_in: bool = False, turn: bool = True,
                     gpu: str | tuple[str, ...] = "scene") -> tuple[str, int] | None:
        """None to let the request through (and count it); else (reason, seconds to wait). turn=False (a request that
        is not a partner line, e.g. saving words): counts per minute and toward the pool, not toward the day's turns.
        gpu: which GPU(s) the request wakes or keeps awake ("scene", "voice", or both for a spoken turn, which uses
        both); all draw on the same pool."""
        now = self.clock()
        day = self._day(now)
        if any(key[0] != day for key in self._today):  # a new UTC day: forget yesterday's counts
            self._today = defaultdict(int, {key: n for key, n in self._today.items() if key[0] == day})
        per_minute, per_day = self.tiers[signed_in]
        visitor = f"{'account' if signed_in else 'guest'}:{visitor}"
        recent = self._recent[visitor]
        while recent and now - recent[0] >= 60:
            recent.popleft()
        if len(recent) >= per_minute:
            return "minute", int(60 - (now - recent[0])) + 1
        if turn and self._today[(day, visitor)] >= per_day:
            return "visitor_day", _to_midnight(now)
        async with self._lock:                         # one website container: no two requests update the pool at once
            key = f"pool-{day}"
            if key not in self._pools:                 # first request today in this container: continue the stored pool
                self._pools = {key: await self.store.get(key) or {"awake": 0.0, "until": 0.0}}
            pool = self._pools[key]
            if pool["awake"] >= self.pool_seconds:
                return "pool_day", _to_midnight(now)
            for name in (gpu,) if isinstance(gpu, str) else gpu:
                field, wake, idle = GPUS[name]
                until = pool.get(field, 0.0)
                if now >= until:                       # this GPU is asleep: this request wakes it
                    added, until = wake + idle, now + wake + idle
                else:                                  # awake: the idle tail moves on
                    end = now + idle
                    added, until = max(0.0, end - until), max(end, until)
                pool = {**pool, "awake": pool["awake"] + added, field: until}
            self._pools[key] = pool
            self._save(key, pool)
        recent.append(now)
        if turn:
            self._today[(day, visitor)] += 1
        return None


def _to_midnight(now: float) -> int:
    return int(86400 - now % 86400) + 1
