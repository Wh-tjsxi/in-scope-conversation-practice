"""fakes.py - a stand-in model for tests: each attempt streams scripted pieces with set delays, offline and exact."""

import asyncio
from dataclasses import dataclass, field

from scene_practice.race import JOBS, OFFER_JOB, USE_JOB


@dataclass
class Script:
    pieces: list[str]
    delay_seconds: float = 0.0          # before each piece
    finished: bool = True               # False: the model was cut by max_tokens
    fail: Exception | None = None       # raised when the stream opens


@dataclass
class FakeModel:
    scripts: dict[int, Script]          # attempt index (its job) -> what that attempt streams
    opened: list[int] = field(default_factory=list)
    closed: list[int] = field(default_factory=list)
    seen: list[tuple[str, str]] = field(default_factory=list)
    many: list[int] = field(default_factory=list)   # n of each shared request
    regexes: list[str | None] = field(default_factory=list)   # the scope pattern each own-request attempt was sent

    def stream_many(self, system: str, user: str, max_tokens: int, n: int) -> "FakeManyStream":
        """Reply i plays scripts[i]; all replies share one request."""
        self.seen.append((system, user))
        self.many.append(n)
        return FakeManyStream(self, [self.scripts.get(i, Script([], finished=True)) for i in range(n)])

    def stream(self, system: str, user: str, max_tokens: int, regex: str | None = None) -> "FakeStream":
        self.regexes.append(regex)
        index = None
        for number, job in enumerate(JOBS):
            if user.endswith(job):
                index = number
        if USE_JOB in user:                 # with lesson words, 3 attempts: 1 uses a lesson word, 2 offers one
            index = 1
        if OFFER_JOB in user:               # the offer job is followed by the scene's frames
            index = 2
        self.seen.append((system, user))
        return FakeStream(self, index, self.scripts.get(index, Script([], finished=True)))


class FakeStream:
    def __init__(self, model: FakeModel, index: int, script: Script) -> None:
        self._model, self._index, self._script = model, index, script
        self.finished = False
        self.prompt_tokens = 0
        self.completion_tokens = 0

    async def __aenter__(self) -> "FakeStream":
        if self._script.fail is not None:
            raise self._script.fail
        self._model.opened.append(self._index)
        return self

    async def __aexit__(self, *problem) -> None:
        self._model.closed.append(self._index)

    async def pieces(self):
        for piece in self._script.pieces:
            await asyncio.sleep(self._script.delay_seconds)
            yield piece
        self.finished = self._script.finished


class FakeManyStream:
    def __init__(self, model: FakeModel, scripts: list[Script]) -> None:
        self._model, self._scripts, self._players = model, scripts, []

    async def __aenter__(self) -> "FakeManyStream":
        for script in self._scripts:
            if script.fail is not None:
                raise script.fail
        self._model.opened.append("many")
        return self

    async def __aexit__(self, *problem) -> None:
        for player in self._players:
            player.cancel()
        self._model.closed.append("many")

    async def choices(self):
        queue: asyncio.Queue = asyncio.Queue()

        async def play(index: int, script: Script) -> None:
            for piece in script.pieces:
                await asyncio.sleep(script.delay_seconds)
                await queue.put((index, piece, False))
            await queue.put((index, None, script.finished))

        self._players = [asyncio.create_task(play(i, s)) for i, s in enumerate(self._scripts)]
        ended = 0
        while ended < len(self._scripts):
            item = await queue.get()
            ended += item[1] is None
            yield item
