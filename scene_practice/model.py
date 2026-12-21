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


class Model(Protocol):
    def stream(self, system: str, user: str, max_tokens: int) -> Stream: ...


class VllmModel:
    def __init__(self, url: str, token: str, served_name: str = "partner", timeout_seconds: float = 10.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._url = url.rstrip("/") + "/v1/chat/completions"
        self._headers = {"Authorization": f"Bearer {token}"}
        self._served_name = served_name
        # One client, many connections: the race opens its attempts at the same moment.
        self._http = httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds), transport=transport,
                                       limits=httpx.Limits(max_connections=256, max_keepalive_connections=64))

    def stream(self, system: str, user: str, max_tokens: int) -> "VllmStream":
        body = {
            "model": self._served_name,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        return VllmStream(self._http, self._url, self._headers, body)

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
        # Server-sent events: one "data: {json}" line per piece, "data: [DONE]" at the end.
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
                if choice.get("finish_reason") == "stop":
                    self.finished = True
                piece = (choice.get("delta") or {}).get("content")
                if piece:
                    yield piece


class ModelError(RuntimeError):
    """The model server refused or failed the request."""
