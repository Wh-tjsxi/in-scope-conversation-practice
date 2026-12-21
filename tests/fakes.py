"""fakes.py - a stand-in model for tests: each attempt streams scripted pieces with set delays, offline and exact."""

import asyncio
from dataclasses import dataclass, field

from scene_practice.race import JOBS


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

    def stream(self, system: str, user: str, max_tokens: int) -> "FakeStream":
        index = None
        for number, job in enumerate(JOBS):
            if user.endswith(job):
                index = number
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
