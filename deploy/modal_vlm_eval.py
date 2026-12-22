"""
modal_vlm_eval.py - MEASUREMENT ONLY (2026-12-22): does a vision-language model served by vLLM read learners' lesson
photos / scanned PDFs better than the app's in-browser readers? Not part of the product; nothing here is deployed.

    modal run deploy/modal_vlm_eval.py          # one L4 (region us), the whole test set, then the app exits
    modal app stop scene-vlm-eval               # always, afterwards: make sure no container is left running

Input: bench/vlm_eval/testset.json + bench/vlm_eval/files/ (made by make_testset.js and browser_read.js: images as
they are, PDFs as their pdf.js page render). Output: bench/results/vlm-vllm-<stamp>.json (same {id: {text, ms}} shape
as browser_read.js, so bench/vlm_eval/score.py scores any reader the same way).

Model: Qwen/Qwen3-VL-4B-Instruct-FP8 (Apache-2.0, Qwen's own FP8 checkpoint, ~6.0 GB with the vision encoder), listed
by vLLM as Qwen3VLForConditionalGeneration (https://docs.vllm.ai/en/latest/models/supported_models/). Serving recipe
copied from deploy/modal_vllm.py (same CUDA image, vLLM 0.35.0, weights baked into the image, FlashInfer sampler off).
Swap VLM_MODEL / VLM_REVISION (env) to measure another model with the same harness.
"""

import base64
import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path

import modal

MODEL = os.environ.get("VLM_MODEL", "Qwen/Qwen3-VL-4B-Instruct-FP8")
REVISION = os.environ.get("VLM_REVISION", "fefbb44cbcce8d1bb7e20b920b94f77432b3446d")
VLLM_VERSION = "0.35.0"                     # as deploy/modal_vllm.py
MODEL_DIR = "/model"
PORT = 8000
PROMPT = "Transcribe all text in the image exactly. Output only the text."
MAX_TOKENS = 1024                           # a lesson page is a few hundred tokens; the cap bounds a runaway answer
MAX_MODEL_LEN = 16384
SERVER_WAIT_S = 540                         # give up (and stop paying) if vLLM is not up by then
TIMEOUT_S = 780                             # hard stop: 780 s x $0.000206/s x 1.15 (pinned region) = $0.185
ROOT = Path(__file__).resolve().parent.parent

image = (
    modal.Image.from_registry("nvidia/cuda:12.8.1-devel-ubuntu22.04", add_python="3.12")
    .entrypoint([])
    .uv_pip_install(f"vllm=={VLLM_VERSION}")
    .run_commands(f"python -c \"from huggingface_hub import snapshot_download; "
                  f"snapshot_download('{MODEL}', revision='{REVISION}', local_dir='{MODEL_DIR}')\"")
    .env({"VLLM_USE_FLASHINFER_SAMPLER": "0"})
)
app = modal.App("scene-vlm-eval")


def _post(path: str, body: dict, timeout: float = 300) -> dict:
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _transcribe(b64: str, mime: str) -> dict:
    t = time.perf_counter()
    out = _post("/v1/chat/completions", {
        "model": MODEL_DIR, "temperature": 0, "max_tokens": MAX_TOKENS,
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
            {"type": "text", "text": PROMPT}]}]})
    ms = round(1000 * (time.perf_counter() - t))
    choice = out["choices"][0]
    return {"text": choice["message"]["content"] or "", "ms": ms, "finish_reason": choice.get("finish_reason"),
            "prompt_tokens": out["usage"]["prompt_tokens"], "completion_tokens": out["usage"]["completion_tokens"]}


@app.function(gpu="L4", image=image, region="us", timeout=TIMEOUT_S, scaledown_window=2, max_containers=1)
def evaluate(files: list[dict], called_at: float) -> dict:
    started = time.time()
    log = open("/tmp/vllm.log", "w")
    server = subprocess.Popen(
        ["vllm", "serve", MODEL_DIR, "--port", str(PORT), "--max-model-len", str(MAX_MODEL_LEN),
         "--gpu-memory-utilization", "0.90", "--limit-mm-per-prompt", json.dumps({"image": 1}),
         "--no-enable-prefix-caching"], stdout=log, stderr=subprocess.STDOUT)
    ready = None
    while time.time() - started < SERVER_WAIT_S:
        if server.poll() is not None:
            break
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=2)
            ready = time.time()
            break
        except Exception:
            time.sleep(1)
    result = {"model": MODEL, "revision": REVISION, "vllm": VLLM_VERSION, "gpu": "L4", "region": "us",
              "prompt": PROMPT, "max_tokens": MAX_TOKENS,
              "container_start_s": round(started - called_at, 1),     # call -> our code runs (Modal's part)
              "server_start_s": round(ready - started, 1) if ready else None}   # weights load + compile + warm-up
    if not ready:
        server.kill()
        result["error"] = "vLLM did not come up"
        result["log_tail"] = Path("/tmp/vllm.log").read_text()[-6000:]
        return result
    result["cold_start_s"] = round(ready - called_at, 1)
    # first request compiles/warms the vision path; timed but not counted as "warm"
    result["first_request"] = _transcribe(files[0]["b64"], files[0]["mime"])
    result["first_request"].pop("text")
    items = {}
    for f in files:                          # one at a time: each upload alone on a warm GPU
        items[f["id"]] = _transcribe(f["b64"], f["mime"])
        print(f["id"], items[f["id"]]["ms"], "ms", items[f["id"]]["completion_tokens"], "tokens", flush=True)
    result["items"] = items
    result["gpu_seconds_in_function"] = round(time.time() - started, 1)
    log.flush()
    result["log_tail"] = Path("/tmp/vllm.log").read_text()[-3000:]
    server.terminate()
    return result


@app.local_entrypoint()
def main():
    here = ROOT / "bench" / "vlm_eval"
    items = json.loads((here / "testset.json").read_text())["items"]
    manifest = json.loads((here / "files" / "manifest.json").read_text())["items"]
    files = []
    for item in items:
        name = manifest[item["id"]].get("page_png") if item["kind"] == "pdf" else manifest[item["id"]]["file"]
        if not name:
            raise SystemExit(f"{item['id']}: no page render; run bench/vlm_eval/browser_read.js first")
        mime = "image/jpeg" if name.endswith(".jpg") else "image/png"
        files.append({"id": item["id"], "mime": mime, "b64": base64.b64encode((here / "files" / name).read_bytes()).decode()})
    t = time.time()
    result = evaluate.remote(files, t)
    result["client_wall_s"] = round(time.time() - t, 1)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    out = ROOT / "bench" / "results" / f"vlm-vllm-{stamp}.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print("wrote", out, "cold start", result.get("cold_start_s"), "s", result.get("error", ""))
