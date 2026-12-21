"""
modal_vllm.py - the scene API and its open model in ONE Modal GPU container.

    modal secret create scene-model-token SCENE_MODEL_TOKEN=<a long random string>   # once
    modal deploy deploy/modal_vllm.py                                                # prints the public URL
    modal app stop scene-practice-vllm                                               # stop paying

    learner app --1 request per turn--> [Modal proxy] --> scene API :8001 --3 attempts, localhost--> vLLM :8000

Why one container: measured, the public proxy, not the GPU, was the limit. With the 3 attempts going through it, 32
learners at once got almost only backup lines while vLLM sat idle (0 requests running); vLLM itself answered in 20-70 ms.
Here only one request per turn crosses the proxy, and vLLM is reachable only inside the container.

Serving choices, each measured (docs/RESULTS.md):
- Qwen3-4B-Instruct-2507 (Apache 2.0), pinned and baked into the image: a wake downloads nothing.
- 8-bit weights (fp8_per_tensor): decoding is memory-bound, so half the bytes is about twice the speed on an L4.
- torch.compile output on a Volume + FlashInfer's JIT sampler off: cold start 280.7 s -> 121.1 s.
- Prefix caching: a turn's 3 attempts share all but their last line, so the shared part is computed once.
- Scales to zero after SCALEDOWN_SECONDS: asleep costs nothing; the price is a cold start.
"""

import os
import subprocess
import time
import urllib.request
from pathlib import Path

import modal

APP_NAME = "scene-practice-vllm"
GPU = os.environ.get("SCENE_GPU", "L4,A10G").split(",")          # an A10G when no L4 is free
SCALEDOWN_SECONDS = int(os.environ.get("SCENE_SCALEDOWN_SECONDS", "120"))
QUANT = os.environ.get("SCENE_QUANT", "fp8_per_tensor")          # "" serves the 16-bit weights
MODEL = "Qwen/Qwen3-4B-Instruct-2507"
MODEL_REVISION = "cdbee75f17c01a7cc42f958dc650907174af0554"
MODEL_DIR = "/model"
VLLM_VERSION = "0.35.0"
MODEL_PORT = 8000                       # inside the container only
API_PORT = 8001                         # the public URL
MAX_MODEL_LEN = 8192                    # rules + the learner's words + the talk: a few thousand tokens at most
MAX_CONCURRENT_TURNS = 128              # requests the proxy hands this container at once; each is one turn
CACHE_DIR = "/cache"
ROOT = Path(__file__).resolve().parent.parent

if QUANT not in ("", "fp8_per_tensor"):
    raise SystemExit('SCENE_QUANT must be "" or "fp8_per_tensor"')

build_cache = modal.Volume.from_name("scene-practice-vllm-cache", create_if_missing=True)

image = (
    # CUDA's developer image: vLLM may compile small kernels on first use.
    modal.Image.from_registry("nvidia/cuda:12.8.1-devel-ubuntu22.04", add_python="3.12")
    .entrypoint([])
    .uv_pip_install(f"vllm=={VLLM_VERSION}")       # also brings fastapi, uvicorn, httpx and pydantic for the API
    .run_commands(f"python -c \"from huggingface_hub import snapshot_download; "
                  f"snapshot_download('{MODEL}', revision='{MODEL_REVISION}', local_dir='{MODEL_DIR}')\"")
    .env({
        "VLLM_CACHE_ROOT": f"{CACHE_DIR}/vllm",      # torch.compile output survives sleeps (vllm/envs.py)
        "VLLM_USE_FLASHINFER_SAMPLER": "0",          # no 110 s JIT build of FlashInfer's sampler at each wake
    })
    .add_local_python_source("scene_practice")
    .add_local_dir(ROOT / "scenes", "/app/scenes")
)
app = modal.App(APP_NAME)


@app.function(gpu=GPU, image=image, secrets=[modal.Secret.from_name("scene-model-token")],
              volumes={CACHE_DIR: build_cache}, scaledown_window=SCALEDOWN_SECONDS, max_containers=1,
              timeout=24 * 60 * 60)
@modal.concurrent(max_inputs=MAX_CONCURRENT_TURNS)
@modal.web_server(port=API_PORT, startup_timeout=15 * 60)
def serve() -> None:
    """Starts vLLM, waits until it answers, then starts the API. Tokens go through the environment, never argv."""
    token = os.environ["SCENE_MODEL_TOKEN"]
    model_env = dict(os.environ, VLLM_API_KEY=token)
    command = ["vllm", "serve", MODEL_DIR, "--served-model-name", "partner", "--host", "127.0.0.1",
               "--port", str(MODEL_PORT), "--max-model-len", str(MAX_MODEL_LEN), "--enable-prefix-caching"]
    if QUANT:
        command += ["--quantization", QUANT]
    subprocess.Popen(command, env=model_env)

    # The API opens its port only once the model answers, so no request ever meets a half-started model.
    deadline = time.monotonic() + 14 * 60
    while True:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{MODEL_PORT}/health", timeout=2) as answer:
                if answer.status == 200:
                    break
        except OSError:
            pass
        if time.monotonic() > deadline:
            raise RuntimeError("vLLM did not start")
        time.sleep(1)

    api_env = dict(os.environ, SCENE_MODEL_URL=f"http://127.0.0.1:{MODEL_PORT}", SCENE_API_TOKEN=token,
                   SCENE_SCENES_DIR="/app/scenes", SCENE_DICTIONARY_PATH=f"{CACHE_DIR}/learners.sqlite3")
    subprocess.Popen(["uvicorn", "scene_practice.app:app_from_env", "--factory", "--host", "0.0.0.0",
                      "--port", str(API_PORT), "--no-access-log"], env=api_env)
