"""
model.py - streaming one line from a vLLM server (its OpenAI-compatible /v1/chat/completions).

    async with model.stream(system, user, max_tokens) as stream:
        async for piece in stream.pieces():
            ...                      # leaving early closes the connection, and vLLM stops writing
    stream.finished                  # True when the model ended the line itself, False when max_tokens cut it

Anything a test or another provider needs is the same two methods, so the race never knows which model it talks to.
"""

import json
from collections.abc import AsyncIterator
from typing import Protocol

import httpx


class Stream(Protocol):
    finished: bool
    prompt_tokens: int
    completion_tokens: int

    async def __aenter__(self) -> "Stream": ...
    async def __aexit__(self, *problem) -> None: ...
    def pieces(self) -> AsyncIterator[str]: ...


class ManyStream(Protocol):
    async def __aenter__(self) -> "ManyStream": ...
    async def __aexit__(self, *problem) -> None: ...
    def choices(self) -> AsyncIterator[tuple[int, str | None, bool]]: ...
    # (reply number, piece, _) while a reply streams; (reply number, None, stopped) once it ends: stopped is True when
    # the model ended it itself, False when max_tokens cut it.


class Model(Protocol):
    def stream(self, system: str, user: str, max_tokens: int, regex: str | None = None) -> Stream: ...
    def stream_many(self, system: str, user: str, max_tokens: int, n: int) -> ManyStream: ...


class VllmModel:
    def __init__(self, url: str, token: str, served_name: str = "partner", timeout_seconds: float = 10.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._url = url.rstrip("/") + "/v1/chat/completions"
        self._headers = {"Authorization": f"Bearer {token}"}
        self._served_name = served_name
        # One client, many connections: the race opens its attempts at the same moment.
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds), transport=transport,
                                       limits=httpx.Limits(max_connections=256, max_keepalive_connections=64))

    def stream(self, system: str, user: str, max_tokens: int, regex: str | None = None) -> "VllmStream":
        """regex: the line must match it (vLLM structured outputs, docs/features/structured_outputs.md in 0.35.0)."""
        body = self._body(system, user, max_tokens)
        if regex:
            body["structured_outputs"] = {"regex": regex}
        return VllmStream(self._http, self._url, self._headers, body)

    def stream_many(self, system: str, user: str, max_tokens: int, n: int) -> "VllmStream":
        """n replies to ONE prompt: vLLM reads the prompt once and the n replies share it."""
        return VllmStream(self._http, self._url, self._headers, dict(self._body(system, user, max_tokens), n=n))

    def _body(self, system: str, user: str, max_tokens: int) -> dict:
        return {
            "model": self._served_name,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }

    async def close(self) -> None:
        await self._http.aclose()


class VllmStream:
    def __init__(self, http: httpx.AsyncClient, url: str, headers: dict, body: dict) -> None:
        self._request = http.stream("POST", url, headers=headers, json=body)
        self._response: httpx.Response | None = None
        self.finished = False
        self.prompt_tokens = 0
        self.completion_tokens = 0

    async def __aenter__(self) -> "VllmStream":
        self._response = await self._request.__aenter__()
        if self._response.status_code != 200:
            await self._response.aread()
            status = self._response.status_code
            await self._request.__aexit__(None, None, None)
            raise ModelError(f"model server answered {status}")
        return self

    async def __aexit__(self, *problem) -> None:
        await self._request.__aexit__(*problem)

    async def pieces(self) -> AsyncIterator[str]:
        async for _index, piece, _stopped in self.choices():
            if piece is not None:
                yield piece

    async def choices(self) -> AsyncIterator[tuple[int, str | None, bool]]:
        # Server-sent events: one "data: {json}" line per piece, "data: [DONE]" at the end. With n replies each
        # choice carries its reply's index, and a reply's last event carries its finish_reason.
        async for line in self._response.aiter_lines():
            if not line.startswith("data: "):
                continue
            data = line[len("data: "):]
            if data == "[DONE]":
                return
            event = json.loads(data)
            usage = event.get("usage")
            if usage:
                self.prompt_tokens = usage.get("prompt_tokens", 0)
                self.completion_tokens = usage.get("completion_tokens", 0)
            for choice in event.get("choices", []):
                index = choice.get("index", 0)
                piece = (choice.get("delta") or {}).get("content")
                if piece:
                    yield index, piece, False
                reason = choice.get("finish_reason")
                if reason:
                    if reason == "stop":
                        self.finished = True
                    yield index, None, reason == "stop"


class ModelError(RuntimeError):
    """The model server refused or failed the request."""
