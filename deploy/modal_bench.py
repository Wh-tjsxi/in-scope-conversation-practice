"""
modal_bench.py - runs bench/run.py inside Modal's cloud, next to the GPU, instead of on a laptop.

    modal run deploy/modal_bench.py --args "load --learners 32 --seconds 60"

Why: from a laptop, home internet adds its own delay (~230 ms per request to reach Modal, measured). Run from Modal's
cloud, the numbers show the service itself. Runs on a CPU container (no GPU billed here); prints the summary.
"""

import os
import shlex
import subprocess
from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parent.parent
SERVER_URL = "https://wh-tjsxi--scene-practice-vllm-serve.us-east.modal.run"

image = (
    modal.Image.debian_slim(python_version="3.12")
    .uv_pip_install("httpx==0.29.0")
    .add_local_dir(ROOT / "bench", "/repo/bench", ignore=["results"])
)
app = modal.App("scene-practice-bench")


@app.function(image=image, secrets=[modal.Secret.from_name("scene-model-token")], cpu=4, timeout=30 * 60)
def bench(args: str) -> tuple[str, str, str]:
    """Returns (printed output, results file name, results file text)."""
    environment = dict(os.environ, SCENE_API_URL=SERVER_URL, SCENE_API_TOKEN=os.environ["SCENE_MODEL_TOKEN"])
    done = subprocess.run(["python", "bench/run.py", *shlex.split(args)], cwd="/repo", env=environment,
                          capture_output=True, text=True)
    written = sorted(Path("/repo/bench/results").glob("*.jsonl"))
    if done.returncode != 0 or not written:
        return done.stdout + done.stderr[-2000:], "", ""
    return done.stdout, written[-1].name, written[-1].read_text(encoding="utf-8")


@app.local_entrypoint()
def main(args: str = "replay") -> None:
    printed, name, text = bench.remote(args)
    print(printed)
    if name:
        out = ROOT / "bench" / "results" / f"cloud-{name}"       # saved next to the code, as the proof
        out.parent.mkdir(exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print("saved:", out.relative_to(ROOT))
