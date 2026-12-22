"""
modal_site.py - the PUBLIC practice website on Modal: CPU only, in front of the GPU scene API (deploy/modal_vllm.py).

    modal secret create scene-site ...        # once: sign-in settings, see docs/SITE.md
    modal deploy deploy/modal_site.py         # prints the site's URL
    modal app stop scene-practice-site        # take the site down (the GPU app is separate)

What it adds to the website you run locally (web/dev_server.py):
- Cost limits (web/limits.py), all chosen by the owner except the per-minute values:
    shared pool   POOL_MINUTES of estimated GPU-awake time per UTC day for everyone together; then "come back tomorrow"
    per day       GUEST / SIGNED_IN partner lines (POST /talk) per visitor; a guest is an internet address
    per minute    every /api request counts: saving words and loading the list are requests too, so the guest value
                  leaves room for sign-in + save + load + a line or two in the same minute
- Sign-in with Google or GitHub (web/auth.py); a signed-in learner can use only their own word list.

max_containers=1: the limiter keeps per-visitor counts in this one container's memory and serializes pool updates.
The pool itself lives in a Modal Dict, so a restart does not reset it; per-visitor counts do reset when the container
scales down (SCALEDOWN_SECONDS without visitors). The pool, not the per-visitor count, is the cost cap.
"""

import os
from pathlib import Path

import modal

# SCENE_TEST_NAME=<name>: a temporary copy for measurements ("scene-practice-site-<name>") with its OWN pool store and
# visitor counts, so a test never uses or resets the live site's limits. Same GPUs as the live site. Stop it with:
# modal app stop --yes scene-practice-site-<name>
TEST_NAME = os.environ.get("SCENE_TEST_NAME", "")
SUFFIX = f"-{TEST_NAME}" if TEST_NAME else ""
APP_NAME = "scene-practice-site" + SUFFIX
API_URL = "https://wh-tjsxi--scene-practice-vllm-us-serve.us-east.modal.run"
# The partner's voice (deploy/modal_tts.py), its own GPU; "" turns POST /api/speak off (the page uses the browser voice).
# Its wakes and idle tails draw on the same daily pool as the scene GPU (web/limits.py GPUS).
SCENE_TTS_URL = "https://wh-tjsxi--scene-practice-tts-us-voice-web.us-east.modal.run"
POOL_STORE = "scene-practice-site-limits" + SUFFIX  # a Modal Dict: today's pool estimate
POOL_MINUTES = 809                                  # founder, 2026-12-22: $10/day (809 min x 60 x $0.000206/s L4), replaces the $10 project cap
GUEST = (6, 30)                                     # (requests per minute, partner lines per day)
if TEST_NAME:                                       # a test copy only: room for a measurement run (its own counts)
    GUEST = (600, 200)
SIGNED_IN = (12, 60)
SCALEDOWN_SECONDS = 300
# The same region as the GPUs (deploy/modal_tts.py REGION, the scene app "scene-practice-vllm-us"). Unpinned, Modal
# placed site containers in eu-south and eu-west (2026-12-22), so every spoken turn crossed the Atlantic twice.
REGION = "us"
ROOT = Path(__file__).resolve().parent.parent

image = modal.Image.debian_slim(python_version="3.12").uv_pip_install("fastapi==0.168.3", "httpx==0.29.0")  # pyproject pins
if TEST_NAME:       # this file runs again INSIDE the container: without this a test copy would use the live pool store
    image = image.env({"SCENE_TEST_NAME": TEST_NAME})
# The website package (Python + the page and its art). face_src is the face's TypeScript source, already built into
# web/static/face.
image = image.add_local_dir(ROOT / "web", "/root/web", ignore=["face_src", "**/__pycache__"])
app = modal.App(APP_NAME)


@app.function(image=image, secrets=[modal.Secret.from_name("scene-site"), modal.Secret.from_name("scene-model-token")],
              max_containers=1, scaledown_window=SCALEDOWN_SECONDS, timeout=20 * 60, region=REGION)
@modal.concurrent(max_inputs=200)       # one container serves everyone; a 2-minute GPU wake must not block others
@modal.asgi_app()
def serve():
    import os

    from web.auth import auth_from_env
    from web.dev_server import create_site
    from web.limits import Limits, ModalDictStore

    limits = Limits(ModalDictStore(POOL_STORE), guest=GUEST, signed_in=SIGNED_IN, pool_minutes=POOL_MINUTES)
    return create_site(API_URL, os.environ["SCENE_MODEL_TOKEN"], limits=limits, auth=auth_from_env(),
                       tts_url=SCENE_TTS_URL)
