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
Only the standard library is needed to import this file (the trimmer is tested locally); kokoro/numpy load in main().
"""

import argparse
import json
import math
import sys
import threading
from array import array
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8092)
    args = parser.parse_args()

    import numpy as np
    import torch
    from kokoro import KModel, KPipeline

    model = KModel(repo_id="hexgrad/Kokoro-82M").to("cuda" if torch.cuda.is_available() else "cpu").eval()
    local = threading.local()                             # one text pipeline per thread, one shared model

    def pipeline(lang_code: str):
        pipes = local.__dict__.setdefault("pipes", {})
        if lang_code not in pipes:
            pipes[lang_code] = KPipeline(lang_code=lang_code, repo_id="hexgrad/Kokoro-82M", model=model)
        return pipes[lang_code]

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
                segments = pipeline(lang_code)(text, voice=voice)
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
