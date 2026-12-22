"""
modal_vllm.py - the scene API and its open model together in each Modal GPU container (up to SCENE_MAX_GPUS, default 2 (founder, 2026-12-22);
learners are in a Modal Dict, so every container sees the same ones).

    modal secret create scene-model-token SCENE_MODEL_TOKEN=<a long random string>   # once
    modal deploy deploy/modal_vllm.py                                                # prints the public URL
    modal app stop scene-practice-vllm                                               # stop paying

    learner app --1 request per turn--> [Modal proxy] --> scene API :8001 --3 attempts, localhost--> vLLM :8000

Why API and model share a container: measured, the public proxy, not the GPU, was the limit. With the 3 attempts going through it, 32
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
import threading
import time
import urllib.request
from pathlib import Path

import modal

# "" = Modal places it (today's app). "us", "eu" or "ap" pins a region (Modal bills 1.15x) and gives that region its
# own app, its own Volume and its own learners (a Modal Dict, shared by all of that app's containers).
REGION = os.environ.get("SCENE_REGION", "")
# SCENE_TEST_NAME=<name>: a temporary copy for measurements ("scene-practice-vllm-<name>", its own Volume, its own
# learners), so a test never touches the live app. Stop it with: modal app stop --yes scene-practice-vllm-<name>
TEST_NAME = os.environ.get("SCENE_TEST_NAME", "")
SUFFIX = (f"-{REGION}" if REGION else "") + (f"-{TEST_NAME}" if TEST_NAME else "")
APP_NAME = "scene-practice-vllm" + SUFFIX
LEARNERS = f"modal-dict:scene-practice-learners{SUFFIX}"   # read by scene_practice/dictionary.py:open_dictionary
# GPU containers at most. Each awake one is billed; 1 keeps today's cost ceiling. The user picks the number.
MAX_GPUS = int(os.environ.get("SCENE_MAX_GPUS", "2"))
# L4 only: Modal's fallback ("A10G", billed as A10) costs 34% more and has no 8-bit math, and it changed GPUs between runs.
GPU = os.environ.get("SCENE_GPU", "L4").split(",")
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
# The learner's speech -> text (POST /learners/{id}/hear), on THIS GPU, as a second vLLM process: the chat container
# is awake whenever a learner is talking, so a spoken line never waits for another GPU to wake (docs/RESULTS.md,
# "Speaking"). Whisper large-v3-turbo: MIT licence, 809M parameters (1.6 GB in 16-bit); vLLM 0.35.0 lists it as a
# supported transcription model (docs/models/supported_models.md, docs/serving/online_serving/speech_to_text.md).
ASR = os.environ.get("SCENE_ASR", "1") == "1"
ASR_MODEL = "openai/whisper-large-v3-turbo"
ASR_REVISION = "41f01f3fe87f28c78e2fbf8b568835947dd65ed9"
ASR_DIR = "/asr-model"
ASR_PORT = 8002                         # inside the container only
# Each vLLM process takes a share of the GPU's memory (vLLM's --gpu-memory-utilization; 0.9 is its default, used when
# the chat model is alone). With speech recognition: chat 0.75 + speech 0.15, measured in docs/RESULTS.md.
CHAT_MEMORY = os.environ.get("SCENE_CHAT_MEMORY", "0.75" if ASR else "0.9")
ASR_MEMORY = os.environ.get("SCENE_ASR_MEMORY", "0.15")
# The partner's voice (deploy/modal_tts.py), asked from HERE for a spoken turn (POST /learners/{id}/turn,
# scene_practice/voicing.py), so the page makes one request per turn. A test copy talks to the test copy of the voice
# app with the same SCENE_TEST_NAME. "" = spoken turns come without audio (the page then asks /api/speak).
TTS_URL = os.environ.get("SCENE_TTS_URL", "https://wh-tjsxi--scene-practice-tts-us"
                         + (f"-{TEST_NAME}" if TEST_NAME else "") + "-voice-web.us-east.modal.run")
SAMPLE_LOAD = os.environ.get("SCENE_SAMPLE_LOAD", "0")              # "1": log CPU and GPU use each busy second
# Settings passed to the API (scene_practice/app.py:app_from_env). Fewer tries when busy is ON by default (2 tries
# from 40 running requests; 2026-12-22 test: backups 21% -> 5% at 32 learners); the others are off unless set.
SWITCHES = {name: os.environ.get(name, default) for name, default in
            (("SCENE_SAMPLE_LOAD", "0"), ("SCENE_SHARED_PROMPT", "0"), ("SCENE_BUSY_RUNNING", "40"),
             ("SCENE_BUSY_ATTEMPTS", "2"),
             # Admission control: 16 turns in progress, then 429. "0" switches it off. First set to 24 by Little's law
             # with shared word lists (25.7 turns/s x 0.853 s = 22); with each learner's own words (2026-12-22, 64
             # learners, 1 L4) full replies were 90-92% at 16 vs 83% at 20 and 71% at 24, so 16.
             ("SCENE_MAX_TURNS", "16"),
             # Attempts per turn, tokens per attempt, scope-constrained decoding (scene_practice/scope_grammar.py) and
             # extra `vllm serve` flags (space-separated). Defaults = today's behaviour.
             ("SCENE_ATTEMPTS", "3"), ("SCENE_MAX_TOKENS", "60"), ("SCENE_CONSTRAIN", "0"), ("SCENE_VLLM_ARGS", ""))}
# A test copy may change its race settings while running (POST /test-settings); the live app never can.
SWITCHES["SCENE_TEST_KNOBS"] = "1" if TEST_NAME and os.environ.get("SCENE_TEST_KNOBS") == "1" else "0"

if QUANT not in ("", "fp8_per_tensor"):
    raise SystemExit('SCENE_QUANT must be "" or "fp8_per_tensor"')
# "us-east" is a narrow region (Modal bills 1.75x, not 1.15x; modal.com/docs/guide/region-selection): the GPU then sits
# by the web endpoint's ingress (*.us-east.modal.run). With "us", a test copy landed in us-west on 2026-12-22 and every
# turn paid ~300 ms more travel (proofs/capacity/VERDICT.md).
if REGION not in ("", "us", "eu", "ap", "us-east"):
    raise SystemExit('SCENE_REGION must be "", "us", "eu", "ap" or "us-east"')
if MAX_GPUS < 1:
    raise SystemExit("SCENE_MAX_GPUS must be 1 or more")
# Autoscaling. Our own admission control (SCENE_MAX_TURNS) answers 429 within milliseconds once that many turns are in
# progress, so a container never holds more than about SCENE_MAX_TURNS inputs: far below max_inputs (128), which is
# what Modal scales on by default, so Modal would never add a container by itself. target_inputs = SCENE_MAX_TURNS
# makes Modal add one as a container reaches the number at which we start saying "busy". Docs: "When set, Modal's
# autoscaler will aim for this target as it provisions resources", and containers may "burst above the target up to
# the max_inputs limit" (https://modal.com/docs/guide/concurrent-inputs). None (admission control off) keeps the default.
TARGET_TURNS = int(SWITCHES["SCENE_MAX_TURNS"]) or None

build_cache = modal.Volume.from_name("scene-practice-vllm-cache" + SUFFIX, create_if_missing=True)

image = (
    # CUDA's developer image: vLLM may compile small kernels on first use.
    modal.Image.from_registry("nvidia/cuda:12.8.1-devel-ubuntu22.04", add_python="3.12")
    .entrypoint([])
    .uv_pip_install(f"vllm=={VLLM_VERSION}", "jieba==0.42.1")   # vllm also brings fastapi, uvicorn, httpx, pydantic
                                                                # jieba splits Chinese lines into words
    .run_commands(f"python -c \"from huggingface_hub import snapshot_download; "
                  f"snapshot_download('{MODEL}', revision='{MODEL_REVISION}', local_dir='{MODEL_DIR}')\"")
    .env({
        "VLLM_CACHE_ROOT": f"{CACHE_DIR}/vllm",      # torch.compile output survives sleeps (vllm/envs.py)
        "VLLM_USE_FLASHINFER_SAMPLER": "0",          # no 110 s JIT build of FlashInfer's sampler at each wake
    })
    # Real-word check for study material (scene_practice/material.py). Its own last layer, so the vLLM and model
    # layers above stay as built.
    .uv_pip_install("wordfreq==3.1.1")
    # Speech recognition: vLLM's audio extras (decoding and resampling for /v1/audio/transcriptions) and Whisper's
    # weights, pinned, in the image (a wake downloads nothing). Own layers, after the ones above.
    .uv_pip_install(f"vllm[audio]=={VLLM_VERSION}")
    .run_commands(f"python -c \"from huggingface_hub import snapshot_download; "
                  f"snapshot_download('{ASR_MODEL}', revision='{ASR_REVISION}', local_dir='{ASR_DIR}')\"")
    .add_local_python_source("scene_practice")
    .add_local_dir(ROOT / "scenes", "/app/scenes")
    # The meaning tables for new words (scene_practice/meanings.py; 3 MB, built by data/meanings/build.py)
    .add_local_dir(ROOT / "data" / "meanings", "/app/meanings", ignore=["*.py", "**/__pycache__"])
    .add_local_file(ROOT / "deploy" / "load_sampler.py", "/app/load_sampler.py")
)
app = modal.App(APP_NAME)


# SCENE_DICTIONARY goes in as an environment variable: inside the container this file is imported again without
# SCENE_REGION, so LEARNERS must not be recomputed there.
SECRETS = [modal.Secret.from_name("scene-model-token"),
           modal.Secret.from_dict({**SWITCHES, "SCENE_DICTIONARY": LEARNERS, "SCENE_ASR": "1" if ASR else "0",
                                   "SCENE_CHAT_MEMORY": CHAT_MEMORY, "SCENE_ASR_MEMORY": ASR_MEMORY,
                                   "SCENE_TTS_URL": TTS_URL})]
# "web": Modal's web endpoint (today's, measured). "server": Modal's newer Servers (@app.server), which skip the web
# endpoint's queueing layer; an A/B experiment, not yet measured. Above max_concurrency a Server answers 429.
ENTRY = os.environ.get("SCENE_ENTRY", "web")
if ENTRY not in ("web", "server"):
    raise SystemExit('SCENE_ENTRY must be "web" or "server"')

if ENTRY == "web":
    @app.function(gpu=GPU, image=image, secrets=SECRETS, volumes={CACHE_DIR: build_cache},
                  scaledown_window=SCALEDOWN_SECONDS, max_containers=MAX_GPUS, timeout=24 * 60 * 60,
                  region=REGION or None)
    @modal.concurrent(max_inputs=MAX_CONCURRENT_TURNS, target_inputs=TARGET_TURNS)
    @modal.web_server(port=API_PORT, startup_timeout=15 * 60)
    def serve() -> None:
        start_everything()
else:
    if REGION:
        raise SystemExit("SCENE_ENTRY=server does not take SCENE_REGION yet: its region setting is not verified")

    # unauthenticated=True: our API checks its own Bearer token, as with the web endpoint.
    @app.server(gpu=GPU, image=image, secrets=SECRETS, volumes={CACHE_DIR: build_cache},
                scaledown_window=SCALEDOWN_SECONDS, max_containers=MAX_GPUS, max_concurrency=MAX_CONCURRENT_TURNS,
                target_concurrency=TARGET_TURNS,
                port=API_PORT, startup_timeout=15 * 60, unauthenticated=True, name="serve")
    class Serve:
        @modal.enter()
        def start(self) -> None:
            start_everything()


def start_everything() -> None:
    """Starts vLLM, waits until it answers, then starts the API and waits for it. Tokens go through the environment,
    never argv."""
    token = os.environ["SCENE_MODEL_TOKEN"]
    if os.environ.get("SCENE_SAMPLE_LOAD") == "1":
        subprocess.Popen(["python", "/app/load_sampler.py"])
    model_env = dict(os.environ, VLLM_API_KEY=token)
    asr = os.environ.get("SCENE_ASR") == "1"         # from SECRETS: this file is re-imported here without local env
    command = ["vllm", "serve", MODEL_DIR, "--served-model-name", "partner", "--host", "127.0.0.1",
               "--port", str(MODEL_PORT), "--max-model-len", str(MAX_MODEL_LEN), "--enable-prefix-caching",
               "--gpu-memory-utilization", os.environ.get("SCENE_CHAT_MEMORY", "0.9")]
    if QUANT:
        command += ["--quantization", QUANT]
    command += os.environ.get("SCENE_VLLM_ARGS", "").split()     # from SECRETS, e.g. "--max-num-seqs 128"
    started = time.monotonic()
    subprocess.Popen(command, env=model_env)

    # The API opens its port only once the model answers, so no request ever meets a half-started model.
    deadline = time.monotonic() + 14 * 60
    _wait_for(f"http://127.0.0.1:{MODEL_PORT}/health", deadline, "vLLM did not start")
    print(f"start: chat model up after {time.monotonic() - started:.1f} s", flush=True)
    if asr:
        # Started only now: each vLLM process sizes itself from the memory it sees free, so they start one after the
        # other. The chat (and the API) does not wait for it: the scene's first line is the partner's, and /hear
        # answers 503 + Retry-After (the page retries) for the few seconds until this one is up.
        subprocess.Popen(["vllm", "serve", ASR_DIR, "--served-model-name", "hearing", "--host", "127.0.0.1",
                          "--port", str(ASR_PORT), "--gpu-memory-utilization", os.environ.get("SCENE_ASR_MEMORY", "0.15"),
                          "--max-num-seqs", "32"],
                         env=dict(model_env, VLLM_MAX_AUDIO_CLIP_FILESIZE_MB="1"))
        threading.Thread(target=_report_ready, args=(f"http://127.0.0.1:{ASR_PORT}/health", started), daemon=True).start()

    api_env = dict(os.environ, SCENE_MODEL_URL=f"http://127.0.0.1:{MODEL_PORT}", SCENE_API_TOKEN=token,
                   SCENE_SCENES_DIR="/app/scenes", SCENE_MEANINGS_DIR="/app/meanings")   # SCENE_DICTIONARY: SECRETS
    if asr:
        api_env["SCENE_ASR_URL"] = f"http://127.0.0.1:{ASR_PORT}"
    subprocess.Popen(["uvicorn", "scene_practice.app:app_from_env", "--factory", "--host", "0.0.0.0",
                      "--port", str(API_PORT), "--no-access-log"], env=api_env)
    # A Server counts as started when this returns, so it returns only once the API answers.
    _wait_for(f"http://127.0.0.1:{API_PORT}/health", deadline, "the API did not start")


def _report_ready(url: str, started: float) -> None:
    """Logs when speech recognition answers (its start time, for docs/RESULTS.md); never raises."""
    try:
        _wait_for(url, time.monotonic() + 10 * 60, "speech recognition did not start")
        print(f"start: speech recognition up after {time.monotonic() - started:.1f} s", flush=True)
    except RuntimeError as problem:
        print(f"start: {problem}", flush=True)


def _wait_for(url: str, deadline: float, failure: str) -> None:
    while True:
        try:
            with urllib.request.urlopen(url, timeout=2) as answer:
                if answer.status == 200:
                    return
        except OSError:
            pass
        if time.monotonic() > deadline:
            raise RuntimeError(failure)
        time.sleep(1)
