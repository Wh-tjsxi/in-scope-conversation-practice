"""test_speak_js.py - runs the page's speaking tests (tests/js/, Node's own test runner) and checks that the WAV the
page makes passes the server's check (scene_practice/hearing.py check_wav). Skipped where Node is not installed."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from scene_practice.hearing import check_wav

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")
def test_the_pages_recorder_makes_wavs_the_server_accepts(tmp_path):
    out = tmp_path / "page.wav"
    run = subprocess.run(["node", "--test", str(ROOT / "tests" / "js" / "record.test.mjs")], capture_output=True, text=True,
                         env={**os.environ, "WAV_OUT": str(out)}, timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
    assert check_wav(out.read_bytes()) == 2.0


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")
def test_the_pages_spoken_turn_body_is_what_the_api_takes(tmp_path):
    import json

    from fastapi.testclient import TestClient

    from fakes import FakeModel, Script
    from scene_practice.app import TURN_TYPE, create_app
    from scene_practice.dictionary import LearnerDictionary
    from test_hear import FakeHearing

    out = tmp_path / "turn.bin"
    run = subprocess.run(["node", "--test", str(ROOT / "tests" / "js" / "turn.test.mjs")], capture_output=True, text=True,
                         env={**os.environ, "TURN_OUT": str(out)}, timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
    dictionary = LearnerDictionary(str(tmp_path / "learners.sqlite3"))
    dictionary.add_learner("lin")
    hearing = FakeHearing("Okay.")
    app = create_app(FakeModel({0: Script(["Okay."])}), dictionary, ROOT / "scenes", "t", hearing=hearing)
    answer = TestClient(app).post("/learners/lin/turn", content=out.read_bytes(),
                                  headers={"Content-Type": TURN_TYPE, "Authorization": "Bearer t"})
    dictionary.close()
    assert answer.status_code == 200, answer.text
    assert json.loads(answer.content.split(b"\n")[0])["seconds"] == 2.0 and hearing.heard[0][1] == "en"
