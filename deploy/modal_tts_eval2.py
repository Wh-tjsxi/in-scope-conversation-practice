"""
modal_tts_eval2.py - round 2 of the partner-voice comparison (same lines, same scorer as modal_tts_eval.py).

    modal run deploy/modal_tts_eval2.py --step synth --only qwen17fast,qwen17fp8,kokoro,cosyvoice3
    modal run deploy/modal_tts_eval2.py --step score     # Whisper-large-v3 (en) / Paraformer-zh (zh), as round 1

Arms: Qwen3-TTS 1.7B CustomVoice with CUDA graphs on (no enforce_eager), the same with fp8 weights on the
talker stage, Kokoro-82M (af_heart / zf_xiaobei) and Fun-CosyVoice3-0.5B (zero-shot, the repo's own prompt wav).
The Qwen speak()/warm-up/8-concurrent loop and asr() are copied from modal_tts_eval.py so the numbers compare.
Clips: VOICE_DIR/<arm>/<id>.wav. Results: bench/results/tts2-*. L4 only; every function has a timeout.
"""

import collections
import io
import json
import time
import wave
from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parent.parent
VOICE_DIR = Path("/Users/hongdingkun/Desktop/inference-side-project/voice-samples/round2")
L4_PER_S = 0.000206
QWEN17 = "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"
QWEN_VOICE = {"en": ("ryan", "English"), "zh": ("vivian", "Chinese")}      # same speakers as round 1
QWEN_ARGS = {"qwen17fast": None,                                             # CUDA graphs on: no enforce_eager
             "qwen17fp8": '{"0":{"quantization":"fp8"}}'}                    # stage 0 = talker LM
KOKORO_VOICE = {"en": ("a", "af_heart"), "zh": ("z", "zf_xiaobei")}
COSY_DIR = "/opt/CosyVoice"
COSY_MODEL = "/opt/CosyVoice/pretrained_models/Fun-CosyVoice3-0.5B"
COSY_PROMPT = "You are a helpful assistant.<|endofprompt|>希望你以后能够做的比我还好呦。"   # example.py's prompt

app = modal.App("scene-practice-tts-eval2")

qwen_image = (
    modal.Image.from_registry("vllm/vllm-omni:v0.34.0").entrypoint([])
    .run_commands(f"python3 -c \"from huggingface_hub import snapshot_download as d; d('{QWEN17}')\"")
    .pip_install("httpx")
    .env({"HF_HUB_OFFLINE": "1"})
)
kokoro_image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("espeak-ng")
    .pip_install("torch==2.5.1", "transformers<5", "kokoro>=0.9.4", "misaki[zh]", "soundfile")  # newest torch lacks torch.jit.script used by spaCy's curated-transformers
    .run_commands("python -c \"from kokoro import KPipeline as P; "
                  "[list(P(lang_code=l, device='cpu')(t, voice=v)) for l, v, t in "
                  "(('a', 'af_heart', 'Hello there.'), ('z', 'zf_xiaobei', '你好。'))]\"")
)
cosy_image = (
    modal.Image.debian_slim(python_version="3.11")          # Modal 1.7 rejects 3.10 (README asks for 3.10)
    .apt_install("git", "git-lfs", "sox", "libsox-dev", "ffmpeg", "build-essential")
    .run_commands(f"git clone --recursive https://github.com/FunAudioLLM/CosyVoice.git {COSY_DIR}",
                  "pip install 'setuptools<70' wheel numpy==1.26.4 cython",   # old setup.py files import pkg_resources / numpy
                  # tensorrt (optional speed-up), deepspeed (training) and gradio (web UI) are not needed to synthesise
                  f"cd {COSY_DIR} && grep -v -E 'tensorrt|deepspeed|gradio' requirements.txt > /tmp/req.txt "
                  "&& pip install --no-build-isolation -r /tmp/req.txt",
                  f"python -c \"from huggingface_hub import snapshot_download; "
                  f"snapshot_download('FunAudioLLM/Fun-CosyVoice3-0.5B-2512', local_dir='{COSY_MODEL}')\"")
    .env({"TTS2_COSY": "1"})
)
asr_image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("ffmpeg")
    .pip_install("torch", "torchaudio", "transformers", "funasr", "modelscope", "jiwer", "soundfile", "soxr", "zhconv")
    .run_commands("python -c \"from huggingface_hub import snapshot_download; snapshot_download('openai/whisper-large-v3', "
                  "allow_patterns=['*.json','*.safetensors','*.txt'])\"",
                  "python -c \"from funasr import AutoModel; AutoModel(model='paraformer-zh', disable_update=True)\"")
)


def wav_bytes(samples_int16: bytes, sr: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(sr), w.writeframes(samples_int16)
    return buf.getvalue()


def run_conc8(speak, lines, deadline):
    """8 threads pull lines from one queue (as round 1); returns (results without pcm, wall seconds)."""
    import threading
    conc, lock, todo = [], threading.Lock(), list(lines) if time.perf_counter() < deadline - 120 else []

    def worker():
        while True:
            with lock:
                if not todo or time.perf_counter() > deadline:
                    return
                x = todo.pop(0)
            r = speak(x)
            r.pop("pcm")
            with lock:
                conc.append(r)

    start = time.perf_counter()
    threads = [threading.Thread(target=worker) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return conc, time.perf_counter() - start


# ---------------------------------------------------------------- synthesis


@app.function(image=qwen_image, gpu="L4", timeout=660)
def synth_qwen(arm: str, lines: list[dict]) -> dict:
    import importlib.util
    import subprocess
    import threading
    import httpx

    t0 = time.perf_counter()
    deadline = t0 + 600                               # stop sending requests here and return what was measured
    pkg = Path(importlib.util.find_spec("vllm_omni").origin).parent
    config = pkg / "deploy" / "qwen3_tts.yaml"
    cmd = ["vllm", "serve", QWEN17, "--omni", "--port", "8091", "--trust-remote-code"]
    if QWEN_ARGS[arm]:
        cmd += ["--stage-overrides", QWEN_ARGS[arm]]
    if config.exists():
        cmd += ["--deploy-config", str(config)]
    print("cmd:", " ".join(cmd), flush=True)
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    tail = collections.deque(maxlen=200)

    def tee():                                        # keep the log visible and keep its tail for the report
        for ln in proc.stdout:
            print(ln, end="", flush=True)
            tail.append(ln.rstrip())
    threading.Thread(target=tee, daemon=True).start()
    url = "http://127.0.0.1:8091"
    while True:
        if proc.poll() is not None or time.perf_counter() - t0 > 480:
            time.sleep(2)
            proc.kill()
            return {"error": "server did not start", "log": "\n".join(tail)}
        try:
            if httpx.get(url + "/health", timeout=2).status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(1)
    load_s = time.perf_counter() - t0
    quant_lines = [x for x in tail if "quant" in x.lower() or "fp8" in x.lower()]

    def speak(line: dict, read_timeout: float = 30) -> dict:
        voice, language = QWEN_VOICE[line["id"][:2]]
        body = {"input": line["text"], "voice": voice, "language": language, "response_format": "pcm",
                "stream": True, "stream_format": "audio"}
        start = time.perf_counter()
        first, audio, sr = None, bytearray(), 24000
        with httpx.stream("POST", url + "/v1/audio/speech", json=body, timeout=httpx.Timeout(read_timeout, connect=5)) as r:
            r.raise_for_status()
            sr = int(r.headers.get("x-audio-sample-rate", sr))
            for chunk in r.iter_bytes():
                if chunk and first is None:
                    first = time.perf_counter() - start
                audio += chunk
        total = time.perf_counter() - start
        if audio[:4] == b"RIFF":
            audio = audio[44:]
        dur = len(audio) / 2 / sr
        return {"id": line["id"], "first_audio_s": first, "total_s": total, "audio_s": dur, "sr": sr, "pcm": bytes(audio)}

    print(f"server ready after {load_s:.1f}s", flush=True)
    try:                                              # warm-ups, not counted
        w = time.perf_counter()
        speak(lines[0], 240)
        first_request_s = time.perf_counter() - w
        speak(lines[-1], 240)
    except Exception as e:                            # noqa: BLE001 - report the failure
        proc.kill()
        return {"error": f"warm-up failed: {e!r}", "log": "\n".join(tail)}
    single = []
    for x in lines:
        if time.perf_counter() > deadline:
            break
        single.append(speak(x))
    conc, conc_wall = run_conc8(speak, lines, deadline)
    proc.terminate()
    clips = {r["id"]: wav_bytes(r.pop("pcm"), r["sr"]) for r in single}
    return {"load_s": load_s, "first_request_s": first_request_s, "single": single, "conc8": conc,
            "conc8_wall_s": conc_wall, "clips": clips, "streaming": True, "cmd": cmd, "quant_log": quant_lines[-20:],
            "container_s": time.perf_counter() - t0}


@app.function(image=kokoro_image, gpu="L4", timeout=300)
def synth_kokoro(lines: list[dict]) -> dict:
    import threading
    import numpy as np
    import torch
    from kokoro import KModel, KPipeline

    t0 = time.perf_counter()
    model = KModel().to("cuda").eval()
    local = threading.local()                         # one G2P pipeline pair per thread, one shared model

    def pipes():
        if not hasattr(local, "p"):
            local.p = {lang: KPipeline(lang_code=code, model=model) for lang, (code, _) in KOKORO_VOICE.items()}
        return local.p
    load_s = time.perf_counter() - t0

    def speak(line):
        lang = line["id"][:2]
        start, first, parts = time.perf_counter(), None, []
        for res in pipes()[lang](line["text"], voice=KOKORO_VOICE[lang][1]):   # yields one segment per sentence chunk
            a = res.audio
            if a is None:
                continue
            if first is None:
                first = time.perf_counter() - start
            parts.append(a.detach().cpu().numpy() if hasattr(a, "detach") else np.asarray(a))
        total = time.perf_counter() - start
        x = np.concatenate(parts) if parts else np.zeros(1, dtype=np.float32)
        pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
        return {"id": line["id"], "first_audio_s": first, "total_s": total, "audio_s": len(x) / 24000, "sr": 24000,
                "pcm": pcm}

    speak(lines[0]), speak(lines[-1])                 # warm-ups, not counted
    single = [speak(x) for x in lines]
    conc, conc_wall = run_conc8(speak, lines, t0 + 280)
    clips = {r["id"]: wav_bytes(r.pop("pcm"), r["sr"]) for r in single}
    return {"load_s": load_s, "single": single, "conc8": conc, "conc8_wall_s": conc_wall, "clips": clips,
            "streaming": "sentence-level chunks (KPipeline generator)", "torch": str(torch.__version__),
            "container_s": time.perf_counter() - t0}


def _cosy_fn(fn):                                    # built only with TTS2_COSY=1, so its image can't block the others
    import os
    return app.function(image=cosy_image, gpu="L4", timeout=540)(fn) if os.environ.get("TTS2_COSY") else fn


@_cosy_fn
def synth_cosyvoice(lines: list[dict]) -> dict:
    import os
    import sys
    import numpy as np
    os.chdir(COSY_DIR)
    sys.path += [COSY_DIR, f"{COSY_DIR}/third_party/Matcha-TTS"]
    from cosyvoice.cli.cosyvoice import AutoModel

    t0 = time.perf_counter()
    deadline = t0 + 480
    try:
        model = AutoModel(model_dir=COSY_MODEL)
    except Exception as e:                            # noqa: BLE001
        return {"error": f"load failed: {e!r}", "log": ""}
    load_s = time.perf_counter() - t0
    prompt_wav = f"{COSY_DIR}/asset/zero_shot_prompt.wav"

    def speak(line):
        start, first, parts = time.perf_counter(), None, []
        for j in model.inference_zero_shot(line["text"], COSY_PROMPT, prompt_wav, stream=True):
            if first is None:
                first = time.perf_counter() - start
            parts.append(j["tts_speech"].squeeze(0).cpu().numpy())
        total = time.perf_counter() - start
        x = np.concatenate(parts)
        pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
        return {"id": line["id"], "first_audio_s": first, "total_s": total, "audio_s": len(x) / model.sample_rate,
                "sr": model.sample_rate, "pcm": pcm}

    try:
        speak(lines[0]), speak(lines[-1])             # warm-ups, not counted
    except Exception as e:                            # noqa: BLE001
        return {"error": f"warm-up failed: {e!r}", "log": ""}
    single = []
    for x in lines:
        if time.perf_counter() > deadline:
            break
        single.append(speak(x))
    clips = {r["id"]: wav_bytes(r.pop("pcm"), r["sr"]) for r in single}
    return {"load_s": load_s, "single": single, "conc8": [], "conc8_wall_s": None, "clips": clips,
            "streaming": True, "conc8_note": "not run: one AutoModel instance, thread safety not documented",
            "container_s": time.perf_counter() - t0}


# ---------------------------------------------------------------- scoring (copied from modal_tts_eval.py)


def norm_en(s: str) -> str:
    import re
    return " ".join(re.sub(r"[^a-z0-9' ]", " ", s.lower()).replace("'", "").split())


def norm_zh(s: str) -> str:
    import re
    digits = "零一二三四五六七八九"

    def num(m):
        n = int(m.group())
        if n < 10:
            return digits[n]
        if n < 100:
            return ("" if n // 10 == 1 else digits[n // 10]) + "十" + ("" if n % 10 == 0 else digits[n % 10])
        return m.group()
    s = re.sub(r"\d+", num, s)
    return "".join(ch for ch in s if "\u4e00" <= ch <= "\u9fff" or ch.isalnum())


@app.function(image=asr_image, gpu="L4", timeout=420)
def asr(clips: dict[str, bytes], texts: dict[str, str]) -> dict:
    import jiwer
    import numpy as np
    import soundfile as sf
    import soxr
    import torch
    import zhconv
    from funasr import AutoModel
    from transformers import WhisperForConditionalGeneration, WhisperProcessor

    def load16k(b):
        x, sr = sf.read(io.BytesIO(b), dtype="float32")
        x = x if x.ndim == 1 else x.mean(axis=1)
        return soxr.resample(x, sr, 16000) if sr != 16000 else x

    out = {}
    proc = WhisperProcessor.from_pretrained("openai/whisper-large-v3")
    wm = WhisperForConditionalGeneration.from_pretrained("openai/whisper-large-v3", torch_dtype=torch.float16).cuda()
    en = [k for k in clips if k.split("/")[1].startswith("en")]
    for i in range(0, len(en), 16):
        keys = en[i:i + 16]
        feats = proc([load16k(clips[k]) for k in keys], sampling_rate=16000, return_tensors="pt").input_features
        ids = wm.generate(feats.half().cuda(), language="en", task="transcribe")
        for k, t in zip(keys, proc.batch_decode(ids, skip_special_tokens=True)):
            ref, hyp = norm_en(texts[k.split("/")[1]]), norm_en(t)
            out[k] = {"asr": t.strip(), "err": jiwer.wer(ref, hyp) if hyp else 1.0, "metric": "WER"}
    del wm
    pm = AutoModel(model="paraformer-zh", disable_update=True)
    for k in [k for k in clips if k.split("/")[1].startswith("zh")]:
        t = pm.generate(input=load16k(clips[k]).astype(np.float32))[0]["text"]
        t = zhconv.convert(t, "zh-cn")
        ref, hyp = " ".join(norm_zh(texts[k.split("/")[1]])), " ".join(norm_zh(t))
        out[k] = {"asr": t, "err": jiwer.wer(ref, hyp) if hyp else 1.0, "metric": "CER"}
    return out


# ---------------------------------------------------------------- local driver


@app.local_entrypoint()
def main(step: str = "synth", only: str = "") -> None:
    lines_file = json.loads((ROOT / "bench" / "tts_lines.json").read_text(encoding="utf-8"))
    lines = lines_file["en"] + lines_file["zh"]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    res_dir = ROOT / "bench" / "results"
    if step == "synth":
        names = only.split(",") if only else list(QWEN_ARGS) + ["kokoro"]
        fns = {"kokoro": lambda: synth_kokoro.spawn(lines), "cosyvoice3": lambda: synth_cosyvoice.spawn(lines)}
        calls = {n: (fns[n]() if n in fns else synth_qwen.spawn(n, lines)) for n in names}
        for n, call in calls.items():
            try:
                r = call.get()
            except Exception as err:                  # noqa: BLE001 - e.g. timeout: report, keep the other arms
                r = {"error": repr(err)[:2000], "log": ""}
            if "error" in r:
                print(n, "FAILED:", r["error"], "\n", r.get("log", "")[-4000:])
                (res_dir / f"tts2-synth-{n}-{stamp}-error.json").write_text(json.dumps(r, indent=1, default=str))
                continue
            out = VOICE_DIR / n
            out.mkdir(parents=True, exist_ok=True)
            for i, b in r.pop("clips").items():
                (out / f"{i}.wav").write_bytes(b)
            (res_dir / f"tts2-synth-{n}-{stamp}.json").write_text(json.dumps(r, indent=1, default=str))
            print(n, f"load {r['load_s']:.1f}s, container {r.get('container_s', 0):.0f}s, {len(r['single'])} clips")
        return
    if step == "score":
        texts = {x["id"]: x["text"] for x in lines}
        clips = {f"{p.parent.name}/{p.stem}": p.read_bytes() for p in sorted(VOICE_DIR.glob("*/*.wav"))}
        print(len(clips), "clips")
        a = asr.remote(clips, texts)
        out = res_dir / f"tts2-asr-{stamp}.jsonl"
        with out.open("w", encoding="utf-8") as f:
            for k in clips:
                cand, i = k.split("/")
                f.write(json.dumps({"candidate": cand, "id": i, "lang": i[:2], "text": texts[i], **a.get(k, {})},
                                   ensure_ascii=False) + "\n")
        print("saved:", out.relative_to(ROOT))
