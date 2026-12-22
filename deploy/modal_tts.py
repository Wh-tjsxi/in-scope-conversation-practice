"""
modal_tts.py - the partner's voice on its own L4 (founder, 2026-12-21), separate from the scene GPU
(deploy/modal_vllm.py), so a voice wake never slows a partner line. One container serves both languages.

    modal deploy deploy/modal_tts.py          # prints the URL; the website reads it from SCENE_TTS_URL
    modal app stop scene-practice-tts-us      # stop paying

    website /api/speak --Bearer token--> [Modal proxy] --> front :8000 (deploy/tts_front.py: token, length cap, hard stop)
                                                             --> English: Kokoro-82M  :8092 (deploy/kokoro_worker.py)
                                                             --> Mandarin: vLLM-Omni  :8091 /v1/audio/speech (Qwen3-TTS)

Voices (founder's pick after round 2, proofs/voice/round2.md): SCENE_VOICE_EN = "kokoro:af_heart",
SCENE_VOICE_ZH = "vivian" (Qwen3-TTS 1.7B CustomVoice, CUDA graphs on: no enforce_eager). Read at deploy time;
rollback to the Qwen English voice is one env change: SCENE_VOICE_EN=ryan modal deploy deploy/modal_tts.py.
An engine no voice uses is not started.

Kokoro needs torch 2.5.1 (newer torch broke its spaCy text processing, deploy/modal_tts_eval2.py), which the
vLLM-Omni image cannot share, so it lives in its own uv venv (/opt/kokoro) and runs as a separate local process on
the same GPU (82M parameters, ~1 GB with its CUDA context; started after Qwen has reserved its share).
Each container start launches the engines, then warms them (1 request, then 8 at once, through a copy of the front)
before taking traffic; GET /health answers 200 only when every engine in use is up.
"""

import os
import subprocess
import time
from pathlib import Path

import modal

# SCENE_TEST_NAME=<name>: a temporary copy for measurements ("scene-practice-tts-us-<name>"), never the live app.
APP_NAME = "scene-practice-tts-us" + (f"-{os.environ['SCENE_TEST_NAME']}" if os.environ.get("SCENE_TEST_NAME") else "")
REGION = "us"
MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
SCALEDOWN_SECONDS = 120
TTS_PORT = 8091                                     # inside the container only
KOKORO_PORT = 8092                                  # inside the container only
KOKORO_PY = "/opt/kokoro/bin/python"
VOICES = {"en": os.environ.get("SCENE_VOICE_EN", "kokoro:af_heart"), "zh": os.environ.get("SCENE_VOICE_ZH", "vivian")}
# Qwen's audio chunk sizes, in 80 ms codec frames. The stock config sends 1 frame, then 25 (2 s): the page's player
# needs 0.25 s buffered, so sound waited for the 2nd chunk (~350 ms, Mandarin sound start 514 ms vs first byte 167 ms,
# proofs/voice/production-v2.json). vLLM-Omni's opt-in ramp (its qwen3_tts.yaml: "eliminate the IC->steady cliff
# (1->25)"; example [4, 4, 8, 16, 25]) makes the first chunk 0.32 s, enough to start at once. "" = the stock config.
QWEN_RAMP = os.environ.get("SCENE_QWEN_RAMP", "4,4,8,16,25")
WARM_LINES = {"en": "Hello! What would you like to drink today? It's a lovely morning.", "zh": "你好！今天想喝点什么？"}
ROOT = Path(__file__).resolve().parent.parent

image = (
    modal.Image.from_registry("vllm/vllm-omni:v0.34.0").entrypoint([])
    .apt_install("espeak-ng")                        # Kokoro's English fallback for words not in its dictionary
    .run_commands(f"python3 -c \"from huggingface_hub import snapshot_download as d; d('{MODEL}')\"")
    .pip_install("httpx", "uv")
    .run_commands(
        "uv venv --seed --python 3.11 /opt/kokoro",
        f"uv pip install --python {KOKORO_PY} torch==2.5.1 'transformers<5' 'kokoro>=0.9.4' 'misaki[en]' numpy",
        # downloads the weights, the af_heart voice and spaCy's English model into the image, and fails the build
        # (on CPU) if Kokoro cannot speak
        f"{KOKORO_PY} -c \"from kokoro import KPipeline as P; "
        "print(sum(len(r.audio) for r in P(lang_code='a', repo_id='hexgrad/Kokoro-82M', device='cpu')"
        "('Hello there. Nice to see you.', voice='af_heart')))\"")
    .env({"HF_HUB_OFFLINE": "1"})                    # weights are in the image: a wake downloads nothing
    .add_local_file(ROOT / "deploy" / "tts_front.py", "/root/tts_front.py")
    .add_local_file(ROOT / "deploy" / "kokoro_worker.py", "/root/kokoro_worker.py")
)
app = modal.App(APP_NAME)
SECRETS = [modal.Secret.from_name("scene-model-token"),
           modal.Secret.from_dict({"SCENE_VOICE_EN": VOICES["en"], "SCENE_VOICE_ZH": VOICES["zh"],
                                   "SCENE_QWEN_RAMP": QWEN_RAMP})]


def qwen_config(stock: str, ramp: str) -> str:
    """The stock vLLM-Omni deploy config (YAML text) with codec_chunk_ramp set from "4,4,8,16,25"; "" = unchanged."""
    import yaml
    if not ramp.strip():
        return stock
    config = yaml.safe_load(stock)
    config["connectors"]["connector_of_shared_memory"]["extra"]["codec_chunk_ramp"] = [int(x) for x in ramp.split(",")]
    return yaml.safe_dump(config, sort_keys=False)


def _wait_healthy(name: str, process: subprocess.Popen, url: str, t0: float, limit_s: float) -> None:
    import httpx
    while True:
        if process.poll() is not None:
            raise RuntimeError(f"{name} exited during start")
        if time.monotonic() - t0 > limit_s:
            raise RuntimeError(f"{name} did not start in {limit_s:.0f} s")
        try:
            if httpx.get(url + "/health", timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(1)


@app.cls(gpu="L4", image=image, secrets=SECRETS, region=REGION, scaledown_window=SCALEDOWN_SECONDS, max_containers=1,
         timeout=60 * 60, startup_timeout=15 * 60)
@modal.concurrent(max_inputs=32)
class Voice:
    @modal.enter()
    def start(self) -> None:
        import importlib.util
        import sys
        sys.path.insert(0, "/root")
        from tts_front import uses_kokoro, uses_qwen

        voices = {"en": os.environ["SCENE_VOICE_EN"], "zh": os.environ["SCENE_VOICE_ZH"]}
        self.processes = []
        t0 = time.monotonic()
        if uses_qwen(voices):
            # The deploy config ships inside the installed package; found through the package, never by searching.
            config = Path(importlib.util.find_spec("vllm_omni").origin).parent / "deploy" / "qwen3_tts.yaml"
            if os.environ.get("SCENE_QWEN_RAMP", "").strip():
                tuned = Path("/tmp/qwen3_tts.yaml")
                tuned.write_text(qwen_config(config.read_text(), os.environ["SCENE_QWEN_RAMP"]))
                print(f"voice: qwen chunk ramp {os.environ['SCENE_QWEN_RAMP']}", flush=True)
                config = tuned
            qwen = subprocess.Popen(["vllm", "serve", MODEL, "--omni", "--host", "127.0.0.1", "--port", str(TTS_PORT),
                                     "--trust-remote-code", "--deploy-config", str(config)])   # CUDA graphs on
            self.processes.append(qwen)
            _wait_healthy("vLLM-Omni", qwen, f"http://127.0.0.1:{TTS_PORT}", t0, 12 * 60)
            print(f"voice: qwen up after {time.monotonic() - t0:.1f} s", flush=True)
        if uses_kokoro(voices):                       # after Qwen, which sizes its memory from what is free
            kokoro = subprocess.Popen([KOKORO_PY, "/root/kokoro_worker.py", "--port", str(KOKORO_PORT)])
            self.processes.append(kokoro)
            _wait_healthy("Kokoro", kokoro, f"http://127.0.0.1:{KOKORO_PORT}", time.monotonic(), 3 * 60)
            print(f"voice: kokoro up after {time.monotonic() - t0:.1f} s", flush=True)
        self._warm(voices)
        print(f"voice: warm after {time.monotonic() - t0:.1f} s", flush=True)

    def _warm(self, voices: dict) -> None:
        """1 line per language (compiles / loads), then 8 at once, through a throwaway copy of the real front."""
        import asyncio

        import httpx
        from tts_front import create_front

        token = "warm-up"
        front = create_front(f"http://127.0.0.1:{TTS_PORT}", token, voices,
                             kokoro_upstream=f"http://127.0.0.1:{KOKORO_PORT}")

        async def run() -> None:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=front), base_url="http://front",
                                         headers={"Authorization": f"Bearer {token}"}, timeout=240) as client:
                async def one(language: str) -> None:
                    answer = await client.post("/speak", json={"text": WARM_LINES[language], "language": language})
                    if answer.status_code != 200 or not answer.content:
                        raise RuntimeError(f"warm-up {language}: {answer.status_code} {answer.text[:300]}")
                for language in WARM_LINES:
                    await one(language)
                await asyncio.gather(*(one(list(WARM_LINES)[i % 2]) for i in range(8)))
                health = await client.get("/health")
                if health.status_code != 200:
                    raise RuntimeError(f"not healthy after warm-up: {health.text[:300]}")
        asyncio.run(run())

    @modal.asgi_app()
    def web(self):
        from tts_front import create_front
        return create_front(f"http://127.0.0.1:{TTS_PORT}", os.environ["SCENE_MODEL_TOKEN"],
                            {"en": os.environ["SCENE_VOICE_EN"], "zh": os.environ["SCENE_VOICE_ZH"]},
                            kokoro_upstream=f"http://127.0.0.1:{KOKORO_PORT}")

    @modal.exit()
    def stop(self) -> None:
        for process in self.processes:
            process.terminate()
