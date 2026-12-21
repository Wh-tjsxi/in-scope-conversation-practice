"""test_model.py - reading vLLM's streamed answer (server-sent events) through a fake HTTP transport."""

import asyncio
import json

import httpx
import pytest

from scene_practice.model import ModelError, VllmModel


def sse(*events):
    lines = [f"data: {json.dumps(event)}\n\n" for event in events]
    return "".join(lines) + "data: [DONE]\n\n"


def piece(text, finish=None):
    return {"choices": [{"delta": {"content": text}, "finish_reason": finish}]}


def collect(model):
    async def go():
        async with model.stream("system", "user", 20) as stream:
            got = [p async for p in stream.pieces()]
        await model.close()
        return got, stream
    return asyncio.run(go())


def test_pieces_usage_and_a_finished_line_are_read():
    body = sse(piece("Hi "), piece("there!", "stop"), {"choices": [], "usage": {"prompt_tokens": 9,
                                                                                    "completion_tokens": 3}})
    seen = {}

    def answer(request):
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, text=body)

    got, stream = collect(VllmModel("http://x", "secret", transport=httpx.MockTransport(answer)))
    assert got == ["Hi ", "there!"]
    assert stream.finished and (stream.prompt_tokens, stream.completion_tokens) == (9, 3)
    assert seen["auth"] == "Bearer secret"
    assert seen["body"]["stream"] is True and seen["body"]["max_tokens"] == 20


def test_a_line_cut_by_max_tokens_is_not_finished():
    body = sse(piece("Hi "), piece("there", "length"))
    _, stream = collect(VllmModel("http://x", "t", transport=httpx.MockTransport(lambda r: httpx.Response(200, text=body))))
    assert stream.finished is False


@pytest.mark.parametrize("status", [401, 500, 503])
def test_a_refused_request_raises(status):
    model = VllmModel("http://x", "t", transport=httpx.MockTransport(lambda r: httpx.Response(status, text="no")))
    with pytest.raises(ModelError):
        collect(model)
