"""
modal_tts_eval.py - measures open text-to-speech models for the partner's spoken lines (English and Mandarin).

    modal run deploy/modal_tts_eval.py --step synth     # make the clips on L4 GPUs, time them
    modal run deploy/modal_tts_eval.py --step score     # transcribe + score every clip (incl. macOS baseline)

Candidates: Qwen3-TTS 0.6B and 1.7B CustomVoice served by vLLM-Omni (streaming), Chatterbox Multilingual (chatterbox-tts),
and the macOS voices (Samantha / Tingting, made locally with `say`, scored here).
Metrics follow Seed-TTS-eval (github.com/BytedanceSpeech/seed-tts-eval): round-trip WER with Whisper-large-v3 (English),
CER with Paraformer-zh (Mandarin), averaged per line; UTMOSv2 for naturalness; Audiobox Aesthetics if it runs.
Lines: bench/tts_lines.json. Clips: VOICE_DIR/all/<candidate>/<id>.wav. Results: bench/results/tts-eval-<time>.jsonl.
Every function has a timeout; L4 only.
"""

import io
import json
import time
import wave
from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parent.parent
VOICE_DIR = Path("/Users/hongdingkun/Desktop/inference-side-project/voice-samples")
L4_PER_S = 0.000206
QWEN_MODELS = {"qwen06": "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice", "qwen17": "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice"}
# CustomVoice speakers: Ryan and Aiden are the English ones (both male); Vivian is a Chinese female voice.
QWEN_VOICE = {"en": ("ryan", "English"), "zh": ("vivian", "Chinese")}

app = modal.App("scene-practice-tts-eval")

qwen_image = (
    modal.Image.from_registry("vllm/vllm-omni:v0.34.0").entrypoint([])
    .run_commands("python3 -c \"from huggingface_hub import snapshot_download as d; "
                  + "; ".join(f"d('{m}')" for m in QWEN_MODELS.values()) + "\"")
    .pip_install("httpx")
    .env({"HF_HUB_OFFLINE": "1"})
)
chatterbox_image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("chatterbox-tts")
    .run_commands("python -c \"from chatterbox.mtl_tts import ChatterboxMultilingualTTS as M; M.from_pretrained(device='cpu')\"")
)
asr_image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("ffmpeg")
    .pip_install("torch", "torchaudio", "transformers", "funasr", "modelscope", "jiwer", "soundfile", "soxr", "zhconv")
    .run_commands("python -c \"from huggingface_hub import snapshot_download; snapshot_download('openai/whisper-large-v3', "
                  "allow_patterns=['*.json','*.safetensors','*.txt'])\"",
                  "python -c \"from funasr import AutoModel; AutoModel(model='paraformer-zh', disable_update=True)\"")
)
mos_image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("git", "wget")
    .pip_install("git+https://github.com/sarulab-speech/UTMOSv2.git", "soundfile")
)
aes_image = modal.Image.debian_slim(python_version="3.11").pip_install("audiobox_aesthetics", "soundfile", "requests")


def wav_bytes(samples_int16: bytes, sr: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(sr), w.writeframes(samples_int16)
    return buf.getvalue()


# ---------------------------------------------------------------- synthesis


@app.function(image=qwen_image, gpu="L4", timeout=900)
def synth_qwen(name: str, lines: list[dict]) -> dict:
    import importlib.util
    import subprocess
    import threading
    import httpx

    t0 = time.perf_counter()
    deadline = t0 + 780                               # stop sending requests here and return what was measured
    pkg = Path(importlib.util.find_spec("vllm_omni").origin).parent
    config = pkg / "deploy" / "qwen3_tts.yaml"
    print("deploy config:", config, config.exists(), flush=True)
    cmd = ["vllm", "serve", QWEN_MODELS[name], "--omni", "--port", "8091", "--trust-remote-code",
           "--stage-overrides", '{"0":{"enforce_eager":true},"1":{"enforce_eager":true}}']
    if config.exists():
        cmd += ["--deploy-config", str(config)]
    proc = subprocess.Popen(cmd)                      # its log goes to the run's output
    url = "http://127.0.0.1:8091"
    while True:
        if proc.poll() is not None or time.perf_counter() - t0 > 480:
            return {"error": "server did not start", "log": ""}
        try:
            if httpx.get(url + "/health", timeout=2).status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(1)
    load_s = time.perf_counter() - t0

    def speak(line: dict, read_timeout: float = 30) -> dict:
        voice, language = QWEN_VOICE[line["id"][:2]]
        body = {"input": line["text"], "voice": voice, "language": language, "response_format": "pcm",
                "stream": True, "stream_format": "audio"}
        start = time.perf_counter()
        first, audio, sr = None, bytearray(), 24000
        with httpx.stream("POST", url + "/v1/audio/speech", json=body, timeout=httpx.Timeout(read_timeout, connect=5)) as r:
            r.raise_for_status()
            sr = int(r.headers.get("x-audio-sample-rate", sr))
            kind = r.headers.get("content-type", "")
            for chunk in r.iter_bytes():
                if chunk and first is None:
                    first = time.perf_counter() - start
                audio += chunk
        total = time.perf_counter() - start
        if audio[:4] == b"RIFF":                     # server sent a WAV, not raw PCM: drop the 44-byte header
            audio = audio[44:]
        dur = len(audio) / 2 / sr
        print(json.dumps({"id": line["id"], "first": first, "total": round(total, 3), "audio_s": round(dur, 2),
                          "type": kind}), flush=True)
        return {"id": line["id"], "first_audio_s": first, "total_s": total, "audio_s": dur, "sr": sr,
                "content_type": kind, "pcm": bytes(audio)}

    print(f"server ready after {load_s:.1f}s", flush=True)
    try:                                             # warm-ups, not counted: the 1st request torch.compiles (~30 s)
        w = time.perf_counter()
        speak(lines[0], 240)
        first_request_s = time.perf_counter() - w
        speak(lines[-1], 240)
    except Exception as e:                           # noqa: BLE001 - report the failure
        return {"error": f"warm-up failed: {e!r}", "log": ""}
    single = []
    for x in lines:
        if time.perf_counter() > deadline:
            break
        single.append(speak(x))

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
    conc_wall = time.perf_counter() - start
    proc.terminate()
    clips = {r["id"]: wav_bytes(r.pop("pcm"), r["sr"]) for r in single}
    return {"load_s": load_s, "first_request_s": first_request_s, "single": single, "conc8": conc, "conc8_wall_s": conc_wall, "clips": clips,
            "streaming": True, "deploy_config": str(config)}


@app.function(image=chatterbox_image, gpu="L4", timeout=900)
def synth_chatterbox(lines: list[dict]) -> dict:
    import numpy as np
    import torch
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS

    t0 = time.perf_counter()
    model = ChatterboxMultilingualTTS.from_pretrained(device="cuda")
    load_s = time.perf_counter() - t0

    def speak(line):
        torch.cuda.synchronize()
        start = time.perf_counter()
        wav = model.generate(line["text"], language_id=line["id"][:2])
        torch.cuda.synchronize()
        total = time.perf_counter() - start
        x = wav.squeeze().detach().cpu().numpy()
        pcm = (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
        print(json.dumps({"id": line["id"], "total": round(total, 3), "audio_s": round(len(x) / model.sr, 2)}),
              flush=True)
        return {"id": line["id"], "first_audio_s": None, "total_s": total, "audio_s": len(x) / model.sr,
                "sr": model.sr, "pcm": pcm}

    print(f"model loaded after {load_s:.1f}s", flush=True)
    speak(lines[0]), speak(lines[-1])                # warm-ups, not counted
    single = []
    for x in lines:
        if time.perf_counter() > t0 + 800:           # return what was measured before the 900 s timeout
            break
        single.append(speak(x))
    clips = {r["id"]: wav_bytes(r.pop("pcm"), r["sr"]) for r in single}
    return {"load_s": load_s, "single": single, "clips": clips, "streaming": False}


# ---------------------------------------------------------------- scoring


def norm_en(s: str) -> str:
    import re
    return " ".join(re.sub(r"[^a-z0-9' ]", " ", s.lower()).replace("'", "").split())


def norm_zh(s: str) -> str:
    import re
    digits = "零一二三四五六七八九"

    def num(m):                                       # 30 -> 三十 (only 0-99; the lines use 三十)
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


@app.function(image=mos_image, gpu="L4", timeout=420)
def mos(clips: dict[str, bytes]) -> dict:
    import inspect
    import utmosv2

    d = Path("/tmp/clips")
    d.mkdir()
    for k, b in clips.items():
        (d / (k.replace("/", "__") + ".wav")).write_bytes(b)
    model = utmosv2.create_model(pretrained=True)
    want = {"device": "cuda", "num_workers": 4, "batch_size": 16, "num_repetitions": 1, "verbose": False}
    ok = inspect.signature(model.predict).parameters
    res = model.predict(input_dir=str(d), **{k: v for k, v in want.items() if k in ok})
    return {Path(r["file_path"]).stem.replace("__", "/"): float(r["predicted_mos"]) for r in res}


@app.function(image=aes_image, gpu="L4", timeout=240)
def aesthetics(clips: dict[str, bytes]) -> dict:
    try:
        from audiobox_aesthetics.infer import initialize_predictor
        d = Path("/tmp/clips")
        d.mkdir()
        keys = list(clips)
        for i, k in enumerate(keys):
            (d / f"{i}.wav").write_bytes(clips[k])
        pred = initialize_predictor()
        res = pred.forward([{"path": str(d / f"{i}.wav")} for i in range(len(keys))])
        return {k: r for k, r in zip(keys, res)}
    except Exception as e:                           # noqa: BLE001 - optional metric: report, don't fail the run
        return {"_error": repr(e)}


# ---------------------------------------------------------------- local driver


@app.local_entrypoint()
def main(step: str = "synth", only: str = "") -> None:
    lines_file = json.loads((ROOT / "bench" / "tts_lines.json").read_text(encoding="utf-8"))
    lines = lines_file["en"] + lines_file["zh"]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    res_dir = ROOT / "bench" / "results"
    if step == "synth":
        names = only.split(",") if only else ["qwen06", "qwen17", "chatterbox"]
        calls = {n: (synth_chatterbox.spawn(lines) if n == "chatterbox" else synth_qwen.spawn(n, lines)) for n in names}
        for n, call in calls.items():
            r = call.get()
            if "error" in r:
                print(n, "FAILED:", r["error"], "\n", r.get("log", ""))
                (res_dir / f"tts-synth-{n}-{stamp}-error.json").write_text(json.dumps(r, indent=1, default=str))
                continue
            out = VOICE_DIR / "all" / n
            out.mkdir(parents=True, exist_ok=True)
            for i, b in r.pop("clips").items():
                (out / f"{i}.wav").write_bytes(b)
            (res_dir / f"tts-synth-{n}-{stamp}.json").write_text(json.dumps(r, indent=1, default=str))
            s = r["single"]
            print(n, f"load {r['load_s']:.1f}s, {len(s)} clips, mean total {sum(x['total_s'] for x in s) / len(s):.3f}s")
        return
    if step == "score":
        texts = {x["id"]: x["text"] for x in lines}
        clips = {f"{p.parent.name}/{p.stem}": p.read_bytes()
                 for p in sorted((VOICE_DIR / "all").glob("*/*.wav"))}
        print(len(clips), "clips")
        a, m, e = asr.spawn(clips, texts), mos.spawn(clips), aesthetics.spawn(clips)
        got = []
        for name, call in (("asr", a), ("mos", m), ("aesthetics", e)):
            try:                                      # one failed scorer must not throw away the others
                got.append(call.get())
            except Exception as err:                  # noqa: BLE001
                print(name, "FAILED:", repr(err)[:500])
                got.append({"_error": repr(err)[:500]})
        a, m, e = got
        (res_dir / f"tts-scores-raw-{stamp}.json").write_text(json.dumps(got, ensure_ascii=False, default=str))
        out = res_dir / f"tts-eval-{stamp}.jsonl"
        with out.open("w", encoding="utf-8") as f:
            for k in clips:
                cand, i = k.split("/")
                f.write(json.dumps({"candidate": cand, "id": i, "lang": i[:2], "text": texts[i], **a.get(k, {}),
                                    "utmosv2": m.get(k), "aesthetics": e.get(k), "aes_error": e.get("_error")},
                                   ensure_ascii=False) + "\n")
        print("saved:", out.relative_to(ROOT))
        return
    if step == "aes":                                 # re-run only Audiobox Aesthetics, merged into a new results file
        rows = [json.loads(x) for x in sorted(res_dir.glob("tts-eval-*.jsonl"))[-1].read_text().splitlines()]
        clips = {f"{p.parent.name}/{p.stem}": p.read_bytes() for p in sorted((VOICE_DIR / "all").glob("*/*.wav"))}
        e = aesthetics.remote(clips)
        print("aesthetics error:", e.get("_error"))
        out = res_dir / f"tts-eval-{stamp}.jsonl"
        out.write_text("".join(json.dumps({**r, "aesthetics": e.get(f"{r['candidate']}/{r['id']}"),
                                           "aes_error": e.get("_error")}, ensure_ascii=False) + "\n" for r in rows),
                       encoding="utf-8")
        print("saved:", out.relative_to(ROOT))
        return
    if step == "report":
        report(res_dir, lines, stamp)


def report(res_dir: Path, lines: list[dict], stamp: str) -> None:
    """Local only (no Modal): summary JSON from the newest results, plus the blind listening pack."""
    import random
    import shutil
    import statistics as st

    def pct(xs, p):
        xs = sorted(xs)
        return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))] if xs else None

    def r3(x):
        return None if x is None else round(x, 3)

    rows = [json.loads(x) for x in sorted(res_dir.glob("tts-eval-*.jsonl"))[-1].read_text().splitlines()]
    synth = {}
    for n in ("qwen06", "qwen17", "chatterbox"):
        files = sorted(res_dir.glob(f"tts-synth-{n}-2*[0-9].json"))
        if files:
            synth[n] = json.loads(files[-1].read_text())
    summary = {"price_l4_per_s": L4_PER_S, "eval_file": sorted(res_dir.glob("tts-eval-*.jsonl"))[-1].name, "by": {}}
    for cand in sorted({r["candidate"] for r in rows}):
        for lang in ("en", "zh"):
            rs = [r for r in rows if r["candidate"] == cand and r["lang"] == lang]
            errs = [r["err"] for r in rs if r.get("err") is not None]
            mos = [r["utmosv2"] for r in rs if r.get("utmosv2") is not None]
            aes = [r["aesthetics"] for r in rs if isinstance(r.get("aesthetics"), dict)]
            s = {"n": len(rs), "err_metric": "WER" if lang == "en" else "CER",
                 "err_mean": r3(st.mean(errs)) if errs else None,
                 "lines_with_any_error": sum(e > 0 for e in errs),
                 "worst5": [{"id": r["id"], "text": r["text"], "asr": r.get("asr"), "err": r3(r.get("err"))}
                            for r in sorted(rs, key=lambda r: -(r.get("err") or 0))[:5]],
                 "utmosv2_mean": r3(st.mean(mos)) if mos else None, "utmosv2_sd": r3(st.pstdev(mos)) if mos else None,
                 "utmosv2_min": r3(min(mos)) if mos else None}
            if aes:
                s["aesthetics_mean"] = {k: r3(st.mean(a[k] for a in aes)) for k in aes[0]}
            if cand in synth:
                one = [x for x in synth[cand]["single"] if x["id"].startswith(lang)]
                tot = [x["total_s"] for x in one]
                first = [x["first_audio_s"] for x in one if x.get("first_audio_s") is not None]
                s.update({"streaming": synth[cand]["streaming"],
                          "first_audio_ms_p50": r3(pct(first, 50) * 1000) if first else None,
                          "first_audio_ms_p90": r3(pct(first, 90) * 1000) if first else None,
                          "total_ms_p50": r3(pct(tot, 50) * 1000), "total_ms_p90": r3(pct(tot, 90) * 1000),
                          "audio_s_mean": r3(st.mean(x["audio_s"] for x in one)),
                          "rtf": r3(sum(tot) / sum(x["audio_s"] for x in one)),
                          "usd_per_1000_lines_one_at_a_time": r3(st.mean(tot) * 1000 * L4_PER_S)})
                conc = [x for x in synth[cand].get("conc8", []) if x["id"].startswith(lang)]
                if conc:
                    cf = [x["first_audio_s"] for x in conc if x.get("first_audio_s") is not None]
                    s.update({"conc8_first_audio_ms_p50": r3(pct(cf, 50) * 1000),
                              "conc8_first_audio_ms_p90": r3(pct(cf, 90) * 1000),
                              "conc8_total_ms_p50": r3(pct([x["total_s"] for x in conc], 50) * 1000)})
            summary["by"][f"{cand}/{lang}"] = s
    for n, r in synth.items():
        c = r.get("conc8", [])
        summary["by"][f"{n}/load"] = {
            "server_or_model_load_s": r3(r["load_s"]), "first_request_s (compile)": r3(r.get("first_request_s")),
            "conc8_lines": len(c), "conc8_wall_s": r3(r.get("conc8_wall_s")),
            "usd_per_1000_lines_at_conc8": r3(r["conc8_wall_s"] / len(c) * 1000 * L4_PER_S) if c else None,
            "conc8_audio_seconds_per_second": r3(sum(x["audio_s"] for x in c) / r["conc8_wall_s"]) if c else None}
    out = res_dir / f"tts-eval-summary-{stamp}.json"
    out.write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    print("saved:", out.relative_to(ROOT))

    # Blind pack: every 4th line per language; per line, the candidates get shuffled letters (seeded).
    pack = VOICE_DIR / "blind-pack"
    shutil.rmtree(pack, ignore_errors=True)
    cands = sorted(p.name for p in (VOICE_DIR / "all").iterdir() if p.is_dir())
    rng, key = random.Random(20261221), {}
    sheet = ["line,text," + ",".join(f"{c} vs A (-3..+3)" for c in "BCDEF"[:len(cands) - 1]) + ",notes"]
    for x in [x for x in lines if int(x["id"][2:]) % 4 == 1]:
        order = cands[:]
        rng.shuffle(order)
        (pack / x["id"]).mkdir(parents=True)
        key[x["id"]] = {}
        for letter, c in zip("ABCDEF", order):
            shutil.copy(VOICE_DIR / "all" / c / f"{x['id']}.wav", pack / x["id"] / f"{letter}.wav")
            key[x["id"]][letter] = c
        sheet.append(f"{x['id']},\"{x['text']}\"," + "," * (len(cands) - 1))
    (VOICE_DIR / "blind-pack-KEY-do-not-open-before-rating.json").write_text(json.dumps(key, indent=1))
    (pack / "score-sheet.csv").write_text(
        "# CMOS: listen to A first, then each other letter. Score it against A: -3 much worse ... 0 same ... +3 much "
        "better (naturalness + would a learner understand it). Letters are shuffled per line.\n" + "\n".join(sheet) + "\n",
        encoding="utf-8")
    print("blind pack:", pack)
