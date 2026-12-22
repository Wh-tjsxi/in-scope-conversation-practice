"""
tts2-analyze.py - local summary for round 2 (no Modal). Run with a python that has librosa:
    python bench/results/tts2-analyze.py
Reads round-2 clips (voice-samples/round2/<arm>) + round-1 baselines (voice-samples/all/{macos,qwen17}),
the newest tts2-synth-*.json / tts2-asr-*.jsonl, and round-1 tts-synth-qwen17 / tts-eval jsonl.
Writes bench/results/tts2-summary-<time>.json and prints a markdown table.
Pace: words (en, after the round-1 normaliser) or Han chars (zh) / audio seconds after trimming leading and
trailing silence at 40 dB below peak. Pitch variation: std of F0 in semitones over voiced frames (librosa.pyin,
60-500 Hz, 16 kHz). Runaway: clip longer than 3x the macOS clip of the same line.
"""

import json
import re
import statistics as st
import sys
import time
from pathlib import Path

import librosa
import numpy as np

RES = Path(__file__).resolve().parent
VS = Path("/Users/hongdingkun/Desktop/inference-side-project/voice-samples")
L4_PER_S = 0.000206
LINES = json.loads((RES.parent / "tts_lines.json").read_text(encoding="utf-8"))
TEXT = {x["id"]: x["text"] for x in LINES["en"] + LINES["zh"]}
DIGITS = "零一二三四五六七八九"
BURST = {f"en0{i}" for i in range(1, 9)}


def units(i):
    t = TEXT[i]
    if i.startswith("en"):
        return len(" ".join(re.sub(r"[^a-z0-9' ]", " ", t.lower()).replace("'", "").split()).split())
    t = re.sub(r"\d+", lambda m: (("" if int(m.group()) // 10 == 1 else DIGITS[int(m.group()) // 10]) + "十"
                                  + ("" if int(m.group()) % 10 == 0 else DIGITS[int(m.group()) % 10]))
               if 10 <= int(m.group()) < 100 else m.group(), t)
    return sum("\u4e00" <= c <= "\u9fff" for c in t)


def clip_stats(path):
    y, sr = librosa.load(path, sr=16000, mono=True)
    yt, _ = librosa.effects.trim(y, top_db=40)
    f0, voiced, _ = librosa.pyin(yt, fmin=60, fmax=500, sr=sr, frame_length=1024)
    f = f0[voiced & ~np.isnan(f0)]
    semis = 12 * np.log2(f / np.median(f)) if len(f) else np.array([])
    return {"dur": len(y) / sr, "dur_trim": len(yt) / sr, "f0_std_st": float(np.std(semis)) if len(semis) > 5 else None,
            "f0_median_hz": float(np.median(f)) if len(f) else None}


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))] if xs else None


def r(x, n=3):
    return None if x is None else round(x, n)


def newest(pattern):
    fs = sorted(p for p in RES.glob(pattern) if not p.name.endswith("-error.json"))
    return fs[-1] if fs else None


def main():
    arms = {"macos": VS / "all" / "macos", "qwen17_r1": VS / "all" / "qwen17"}
    arms.update({p.name: p for p in sorted((VS / "round2").iterdir()) if p.is_dir() and any(p.glob("*.wav"))})
    synth = {"qwen17_r1": json.loads((RES / "tts-synth-qwen17-20261221-223824.json").read_text())}
    for a in arms:
        f = newest(f"tts2-synth-{a}-2*.json")
        if f:
            synth[a] = json.loads(f.read_text())
    err = {}
    for row in map(json.loads, (RES / "tts-eval-20261221-225522.jsonl").read_text().splitlines()):
        if row["candidate"] in ("macos", "qwen17"):
            err[("qwen17_r1" if row["candidate"] == "qwen17" else "macos", row["id"])] = row.get("err")
    af = newest("tts2-asr-*.jsonl")
    if af:
        for row in map(json.loads, af.read_text(encoding="utf-8").splitlines()):
            err[(row["candidate"], row["id"])] = row.get("err")
    clips = {a: {p.stem: clip_stats(p) for p in sorted(d.glob("*.wav"))} for a, d in arms.items()}
    out = {"asr_file": af.name if af else None, "by": {}, "per_clip": clips}
    for a in arms:
        for lang in ("en", "zh"):
            ids = sorted(i for i in clips[a] if i.startswith(lang))
            cs = [clips[a][i] for i in ids]
            u = sum(units(i) for i in ids)
            e = [err[(a, i)] for i in ids if err.get((a, i)) is not None]
            sd = [c["f0_std_st"] for c in cs if c["f0_std_st"] is not None]
            s = {"n": len(ids), "err_mean": r(st.mean(e)) if e else None, "lines_with_error": sum(x > 0 for x in e),
                 "pace_trim": r(u / sum(c["dur_trim"] for c in cs) * (60 if lang == "en" else 1), 2),
                 "pace_untrimmed": r(u / sum(c["dur"] for c in cs) * (60 if lang == "en" else 1), 2),
                 "pace_unit": "words/min" if lang == "en" else "chars/s",
                 "f0_std_semitones_mean": r(st.mean(sd), 2) if sd else None,
                 "f0_median_hz": r(st.median([c["f0_median_hz"] for c in cs if c["f0_median_hz"]]), 0),
                 "runaways_gt3x_macos": sum(clips[a][i]["dur"] > 3 * clips["macos"][i]["dur"] for i in ids
                                            if i in clips["macos"]),
                 "runaways_speech_gt3x_macos": sum(clips[a][i]["dur_trim"] > 3 * clips["macos"][i]["dur_trim"]
                                                   for i in ids if i in clips["macos"]),
                 "silence_pad_s_mean": r(st.mean(c["dur"] - c["dur_trim"] for c in cs), 2)}
            if a in synth:
                one = [x for x in synth[a]["single"] if x["id"].startswith(lang)]
                tot = [x["total_s"] for x in one]
                fa = [x["first_audio_s"] for x in one if x.get("first_audio_s") is not None]
                conc = [x for x in synth[a].get("conc8") or [] if x["id"].startswith(lang)]
                s.update({"first_audio_ms_p50": r(pct(fa, 50) * 1000, 0) if fa else None,
                          "first_audio_ms_p90": r(pct(fa, 90) * 1000, 0) if fa else None,
                          "speed_factor_single": r(sum(tot) / sum(x["audio_s"] for x in one)),
                          "usd_per_1000_lines_single": r(st.mean(tot) * 1000 * L4_PER_S)})
                if conc:
                    cf = [x["first_audio_s"] for x in conc if x.get("first_audio_s") is not None]
                    s.update({"speed_factor_conc8": r(sum(x["total_s"] for x in conc) / sum(x["audio_s"] for x in conc)),
                              "speed_factor_conc8_p90_line": r(pct([x["total_s"] / x["audio_s"] for x in conc if x["audio_s"]], 90)),
                              "conc8_first_audio_ms_p50": r(pct(cf, 50) * 1000, 0) if cf else None,
                              "conc8_first_audio_ms_p90": r(pct(cf, 90) * 1000, 0) if cf else None})
                    # steady state: drop the burst's opening 8 lines (en01-en08), which all wait for the first batch
                    ss = [x for x in conc if x["id"] not in BURST]
                    sf = [x["first_audio_s"] for x in ss if x.get("first_audio_s") is not None]
                    s.update({"ss_speed_factor_conc8": r(sum(x["total_s"] for x in ss) / sum(x["audio_s"] for x in ss)),
                              "ss_conc8_first_audio_ms_p50": r(pct(sf, 50) * 1000, 0) if sf else None,
                              "ss_conc8_first_audio_ms_p90": r(pct(sf, 90) * 1000, 0) if sf else None})
            out["by"][f"{a}/{lang}"] = s
        if a in synth and synth[a].get("conc8"):
            c = synth[a]["conc8"]
            out["by"][f"{a}/load"] = {"load_s": r(synth[a]["load_s"], 1), "container_s": r(synth[a].get("container_s"), 1),
                                      "usd_per_1000_lines_conc8": r(synth[a]["conc8_wall_s"] / len(c) * 1000 * L4_PER_S)}
        elif a in synth:
            out["by"][f"{a}/load"] = {"load_s": r(synth[a]["load_s"], 1), "container_s": r(synth[a].get("container_s"), 1)}
    stamp = time.strftime("%Y%m%d-%H%M%S")
    (RES / f"tts2-summary-{stamp}.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    cols = ["n", "err_mean", "lines_with_error", "pace_trim", "pace_untrimmed", "f0_std_semitones_mean", "f0_median_hz",
            "runaways_gt3x_macos", "runaways_speech_gt3x_macos", "silence_pad_s_mean", "first_audio_ms_p50",
            "first_audio_ms_p90", "speed_factor_single", "speed_factor_conc8", "ss_speed_factor_conc8",
            "conc8_first_audio_ms_p90", "ss_conc8_first_audio_ms_p50", "ss_conc8_first_audio_ms_p90",
            "usd_per_1000_lines_single"]
    print("| arm/lang | " + " | ".join(cols) + " |")
    for k, s in out["by"].items():
        if k.endswith("/load"):
            continue
        print(f"| {k} | " + " | ".join(str(s.get(c, "")) for c in cols) + " |")
    for k, s in out["by"].items():
        if k.endswith("/load"):
            print(k, s)
    print("saved:", f"tts2-summary-{stamp}.json", file=sys.stderr)


if __name__ == "__main__":
    main()
