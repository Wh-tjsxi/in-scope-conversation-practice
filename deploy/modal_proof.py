"""
modal_proof.py - a temporary copy of the scene GPU app (deploy/modal_vllm.py: same image, model, settings and start-up)
for proof runs of code that is not deployed yet. Its own name, one L4, asleep after 60 s, and its learners in a SQLite
file inside the container, so the real learners (the Modal Dict) are never touched.

    modal serve deploy/modal_proof.py          # prints the URL; runs until stopped (Ctrl-C)
    SCENE_API_URL=<that URL> .venv/bin/uvicorn web.dev_server:site_from_env --factory --port 8080
    modal app list; modal app stop --yes <its app id>     # afterwards: confirm 0 tasks

Same token as the real app (the scene-model-token secret).
"""

import sys
from pathlib import Path

import modal

sys.path.insert(0, str(Path(__file__).resolve().parent))
import modal_vllm as base  # noqa: E402

app = modal.App("scene-practice-words-proof")
image = base.image.add_local_file(Path(base.__file__).resolve(), "/root/modal_vllm.py")
SECRETS = [modal.Secret.from_name("scene-model-token"),
           modal.Secret.from_dict({**base.SWITCHES, "SCENE_DICTIONARY": "/tmp/proof-learners.sqlite3"})]


@app.function(gpu="L4", image=image, secrets=SECRETS, volumes={base.CACHE_DIR: base.build_cache},
              scaledown_window=60, max_containers=1, timeout=60 * 60)
@modal.concurrent(max_inputs=base.MAX_CONCURRENT_TURNS)
@modal.web_server(port=base.API_PORT, startup_timeout=15 * 60)
def serve() -> None:
    base.start_everything()
