"""
kokoro_worker.py - Kokoro-82M as a tiny local HTTP server inside the voice container (deploy/modal_tts.py).

It runs with its own Python (/opt/kokoro, torch 2.5.1: newer torch breaks the spaCy text processing Kokoro uses,
deploy/modal_tts_eval2.py), so it cannot share the vLLM-Omni interpreter; the front (deploy/tts_front.py) reaches it
over 127.0.0.1 like the Qwen server.

    /opt/kokoro/bin/python kokoro_worker.py --port 8092
    GET  /health                                       -> 200 once the model is loaded
    POST /speak {"text", "voice": "af_heart", "lang_code": "a"}
                                                       -> chunked raw PCM (s16le, mono, 24 kHz), one piece per segment

Kokoro yields one segment per sentence chunk and pads each with silence (~0.7 s per English clip, proofs/voice/round2.md):
each segment is sent as soon as it is ready, the silence before the first and after the last is dropped (40 dB below
the segment's peak), and the silence between segments is kept (a natural pause).
Text pipelines (Kokoro's G2P + spaCy, ~1 s to build) are kept in ONE pool shared by every connection (PipelinePool):
the server starts a thread per connection, and the front's connections come and go, so a pipeline per thread was rebuilt
on almost every line spoken after a pause (2026-12-22: first byte ~270 ms back to back, 1.2-1.5 s in the page).
Only the standard library is needed to import this file (the trimmer and the pool are tested locally); kokoro/numpy
load in main().
"""

import argparse
import json
import math
import queue
import sys
import threading
from array import array
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Iterator

RATE = 24000
THRESHOLD_DB = -40.0


class SilenceTrimmer:
    """Feed s16le segments in order; get back audio without the leading silence of the stream, holding each segment's
    trailing silence until the next segment shows it was a pause (the held tail of the last segment is never sent)."""

    def __init__(self, threshold_db: float = THRESHOLD_DB):
        self.factor = 10 ** (threshold_db / 20)
        self.started, self.held = False, b""

    def push(self, pcm: bytes) -> bytes:
        samples = array("h")
        samples.frombytes(pcm[:len(pcm) // 2 * 2])
        if sys.byteorder == "big":
            samples.byteswap()
        peak = max((abs(s) for s in samples), default=0)
        if peak == 0:                                     # an all-silent segment: only a pause, if anything follows
            if self.started:
                self.held += pcm
            return b""
        level = max(1, math.ceil(peak * self.factor))
        loud = [i for i, s in enumerate(samples) if abs(s) >= level]
        first, last = loud[0], loud[-1]
        out = self.held if self.started else b""
        if not self.started:
            self.started = True
        else:
            first = 0
        out += pcm[first * 2:(last + 1) * 2]
        self.held = pcm[(last + 1) * 2:len(samples) * 2]
        return out


class PipelinePool:
    """Built pipelines per language code, shared by all threads; one is lent to one request at a time (a pipeline's
    text processing is not known to be thread-safe) and comes back for the next. A new one is built only when every
    built one is busy, so the pool grows to the most lines ever spoken at once and stays that size."""

    def __init__(self, build: Callable[[str], Any]):
        self.build, self.idle, self.lock = build, {}, threading.Lock()

    @contextmanager
    def lend(self, lang_code: str) -> Iterator[Any]:
        with self.lock:
            idle = self.idle.setdefault(lang_code, queue.SimpleQueue())
        try:
            pipeline = idle.get_nowait()
        except queue.Empty:
            pipeline = self.build(lang_code)
        try:
            yield pipeline
        finally:
            idle.put(pipeline)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8092)
    args = parser.parse_args()

    import numpy as np
    import torch
    from kokoro import KModel, KPipeline

    model = KModel(repo_id="hexgrad/Kokoro-82M").to("cuda" if torch.cuda.is_available() else "cpu").eval()
    pipelines = PipelinePool(lambda lang_code: KPipeline(lang_code=lang_code, repo_id="hexgrad/Kokoro-82M", model=model))

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):                        # no per-request access log
            pass

        def _reply(self, status: int, body: dict) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._reply(200, {"ok": True}) if self.path == "/health" else self._reply(404, {"detail": "not found"})

        def do_POST(self):
            if self.path != "/speak":
                return self._reply(404, {"detail": "not found"})
            try:
                data = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))))
                text, voice, lang_code = data["text"], data["voice"], data["lang_code"]
            except Exception as problem:                  # noqa: BLE001 - a bad request is answered, not fatal
                return self._reply(400, {"detail": f"{type(problem).__name__}: {problem}"[:300]})
            lent = pipelines.lend(lang_code)
            try:
                pipeline = lent.__enter__()
            except Exception as problem:                  # noqa: BLE001 - e.g. an unknown language code
                return self._reply(400, {"detail": f"{type(problem).__name__}: {problem}"[:300]})
            try:
                self._stream(pipeline, text, voice)
            finally:
                lent.__exit__(None, None, None)

        def _stream(self, pipeline, text: str, voice: str) -> None:
            try:
                segments = pipeline(text, voice=voice)
            except Exception as problem:                  # noqa: BLE001 - a bad request is answered, not fatal
                return self._reply(400, {"detail": f"{type(problem).__name__}: {problem}"[:300]})
            self.send_response(200)
            self.send_header("content-type", "audio/pcm")
            self.send_header("x-audio-sample-rate", str(RATE))
            self.send_header("transfer-encoding", "chunked")
            self.end_headers()
            trimmer = SilenceTrimmer()
            try:
                for result in segments:
                    if result.audio is None:
                        continue
                    x = result.audio.detach().cpu().numpy() if hasattr(result.audio, "detach") else result.audio
                    piece = trimmer.push((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
                    if piece:
                        self.wfile.write(f"{len(piece):x}\r\n".encode() + piece + b"\r\n")
                        self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
            except (BrokenPipeError, ConnectionResetError):  # the front cut the stream (runaway guard) or the caller left
                self.close_connection = True

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    server.daemon_threads = True
    print(f"kokoro: listening on 127.0.0.1:{args.port}, device {next(model.parameters()).device}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
