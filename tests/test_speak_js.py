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
