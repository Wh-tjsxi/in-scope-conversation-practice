"""
modal_tts.py - the partner's voice: Qwen3-TTS 1.7B CustomVoice served by vLLM-Omni on its own L4 (founder, 2026-12-21),
separate from the scene GPU (deploy/modal_vllm.py), so a voice wake never slows a partner line.

    modal deploy deploy/modal_tts.py          # prints the URL; the website reads it from SCENE_TTS_URL
    modal app stop scene-practice-tts-us      # stop paying

    website /api/speak --Bearer token--> [Modal proxy] --> front :8000 (deploy/tts_front.py: token, length cap, hard stop)
                                                             --> vLLM-Omni :8091 (localhost only) /v1/audio/speech

POST /speak {text, language: "en" | "zh"} streams raw PCM (s16le, mono, 24 kHz). Each container start launches the
server, then warms it (1 request, then 8 at once: the first request compiles, ~30 s, measured in
deploy/modal_tts_eval.py) before taking traffic, so no learner waits on the compile.

Voices: SCENE_VOICE_EN (default "ryan") and SCENE_VOICE_ZH (default "vivian"), read at deploy time. Not chosen yet:
the founder's listening test is pending. The CustomVoice English speakers (ryan, aiden) are both male.
"""

import os
import subprocess
import time
from pathlib import Path

import modal

APP_NAME = "scene-practice-tts-us"
REGION = "us"
MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
SCALEDOWN_SECONDS = 120
TTS_PORT = 8091                                     # inside the container only
VOICES = {"en": os.environ.get("SCENE_VOICE_EN", "ryan"), "zh": os.environ.get("SCENE_VOICE_ZH", "vivian")}
WARM_LINES = [("en", "Hello! What would you like to drink today?"), ("zh", "你好！今天想喝点什么？")]
ROOT = Path(__file__).resolve().parent.parent

image = (
    modal.Image.from_registry("vllm/vllm-omni:v0.34.0").entrypoint([])
    .run_commands(f"python3 -c \"from huggingface_hub import snapshot_download as d; d('{MODEL}')\"")
    .pip_install("httpx")
    .env({"HF_HUB_OFFLINE": "1"})                    # weights are in the image: a wake downloads nothing
    .add_local_file(ROOT / "deploy" / "tts_front.py", "/root/tts_front.py")
)
app = modal.App(APP_NAME)
SECRETS = [modal.Secret.from_name("scene-model-token"),
           modal.Secret.from_dict({"SCENE_VOICE_EN": VOICES["en"], "SCENE_VOICE_ZH": VOICES["zh"]})]


@app.cls(gpu="L4", image=image, secrets=SECRETS, region=REGION, scaledown_window=SCALEDOWN_SECONDS, max_containers=1,
         timeout=60 * 60, startup_timeout=15 * 60)
@modal.concurrent(max_inputs=32)
class Voice:
    @modal.enter()
    def start(self) -> None:
        import importlib.util

        import httpx

        t0 = time.monotonic()
        # The deploy config ships inside the installed package; found through the package, never by searching files.
        config = Path(importlib.util.find_spec("vllm_omni").origin).parent / "deploy" / "qwen3_tts.yaml"
        command = ["vllm", "serve", MODEL, "--omni", "--host", "127.0.0.1", "--port", str(TTS_PORT),
                   "--trust-remote-code", "--stage-overrides", '{"0":{"enforce_eager":true},"1":{"enforce_eager":true}}',
                   "--deploy-config", str(config)]
        self.server = subprocess.Popen(command)
        url = f"http://127.0.0.1:{TTS_PORT}"
        while True:
            if self.server.poll() is not None:
                raise RuntimeError("vLLM-Omni exited during start")
            if time.monotonic() - t0 > 12 * 60:
                raise RuntimeError("vLLM-Omni did not start in 12 minutes")
            try:
                if httpx.get(url + "/health", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            time.sleep(1)
        print(f"voice: server up after {time.monotonic() - t0:.1f} s", flush=True)

        def one(language: str, text: str, read_timeout: float) -> None:
            body = {"input": text, "voice": VOICES[language], "language": {"en": "English", "zh": "Chinese"}[language],
                    "response_format": "pcm", "stream": True, "stream_format": "audio"}
            with httpx.stream("POST", url + "/v1/audio/speech", json=body,
                              timeout=httpx.Timeout(read_timeout, connect=5)) as answer:
                answer.raise_for_status()
                for _ in answer.iter_bytes():
                    pass

        from concurrent.futures import ThreadPoolExecutor
        one(*WARM_LINES[0], 240)                      # compiles; at least 60 s read timeout
        with ThreadPoolExecutor(8) as pool:
            list(pool.map(lambda i: one(*WARM_LINES[i % 2], 120), range(8)))
        print(f"voice: warm after {time.monotonic() - t0:.1f} s", flush=True)

    @modal.asgi_app()
    def web(self):
        import sys
        sys.path.insert(0, "/root")
        from tts_front import create_front
        return create_front(f"http://127.0.0.1:{TTS_PORT}", os.environ["SCENE_MODEL_TOKEN"],
                            {"en": os.environ["SCENE_VOICE_EN"], "zh": os.environ["SCENE_VOICE_ZH"]})

    @modal.exit()
    def stop(self) -> None:
        self.server.terminate()
