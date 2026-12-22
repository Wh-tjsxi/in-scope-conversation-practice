"""
voice_latency.py - how fast the partner's voice (deploy/modal_tts.py) starts, measured from this computer.

    .venv/bin/python bench/voice_latency.py --tts <voice app URL> --site http://127.0.0.1:8091 --out <dir> [--cold]

    .venv/bin/python bench/voice_latency.py --tts <URL> --out <dir> --paths direct --skip chain --cold-direct --clips <dir>

--cold     first, one line through the website while the voice GPU sleeps: the wake as a learner meets it
--cold-direct  first, GET /health straight to the voice app while it sleeps (wake to ready, no website needed)
--clips    save every direct line as a WAV (score with the round-2 ASR); rows carry speech_s and pace (trimmed, -40 dB)
lines      10 English + 10 Mandarin lines of bench/tts_lines.json, each (a) straight to the voice app and (b) through the
           website's /api/speak, one after the other: time from request sent to first audio byte, and every chunk's
           arrival, so the page's player (web/static/voice/voice.js: starts once START_BUFFER_S is buffered) can be
           replayed offline: when the sound starts and any gap where the audio ran out
chain      per language: a learner line to /api/talk -> the partner's line -> /api/speak first byte ("send -> first sound")
The token comes from .env via web/dev_server._token_from_env and is never printed.
"""

import argparse
import json
import re
import statistics
import sys
import time
import wave
from array import array
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from web.dev_server import _token_from_env  # noqa: E402

START_BUFFER_S = 0.25          # web/static/voice/voice.js
LEAD_S = 0.03
RATE = 24000


def speech_seconds(pcm: bytes, threshold_db: float = -40.0) -> float:
    """Audio length without leading/trailing silence (40 dB below the clip's peak), as round 2's pace column."""
    samples = array("h")
    samples.frombytes(pcm[:len(pcm) // 2 * 2])
    peak = max((abs(s) for s in samples), default=0)
    if not peak:
        return 0.0
    level = peak * 10 ** (threshold_db / 20)
    loud = [i for i, s in enumerate(samples) if abs(s) >= level]
    return (loud[-1] - loud[0] + 1) / RATE


def pace(text: str, language: str, seconds: float):
    """English words per minute or Mandarin Han characters per second of trimmed speech."""
    if not seconds:
        return None
    if language == "en":
        return round(len(re.findall(r"[A-Za-z0-9'\u2019]+", text)) / seconds * 60, 1)
    return round(len(re.findall(r"[\u3400-\u9fff]", text)) / seconds, 2)


def speak(http: httpx.Client, url: str, text: str, language: str, headers: dict, timeout: float = 60,
          clip: Path | None = None) -> dict:
    start = time.perf_counter()
    arrivals, status, error, pcm = [], None, None, bytearray()
    try:
        with http.stream("POST", url, json={"text": text, "language": language}, headers=headers,
                         timeout=httpx.Timeout(timeout, connect=10)) as answer:
            status = answer.status_code
            if status != 200:
                error = f"status {status}: {answer.read()[:300].decode(errors='replace')}"
            else:
                for chunk in answer.iter_raw():
                    if chunk:
                        arrivals.append((time.perf_counter() - start, len(chunk)))
                        pcm += chunk
    except httpx.HTTPError as problem:
        error = type(problem).__name__
    total = time.perf_counter() - start
    audio = sum(n for _, n in arrivals) / 2 / RATE if status == 200 else 0
    speech = speech_seconds(bytes(pcm)) if status == 200 else 0
    if clip and status == 200:
        with wave.open(str(clip), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(RATE), w.writeframes(bytes(pcm))
    return {"status": status, "error": error, "first_byte_s": arrivals[0][0] if arrivals and status == 200 else None,
            "total_s": total, "audio_s": audio, "speech_s": round(speech, 3), "pace": pace(text, language, speech),
            "chunks": len(arrivals), "arrivals": arrivals, **replay(arrivals)}


def replay(arrivals: list) -> dict:
    """The page's player on these arrivals: sound starts once START_BUFFER_S is buffered (or the stream ended);
    each chunk plays right after the one before, or LEAD_S after it arrives if the audio already ran out (a gap)."""
    if not arrivals:
        return {"sound_start_s": None, "gaps": 0, "gap_s": 0.0}
    buffered, start = 0.0, None
    for t, n in arrivals:
        buffered += n / 2 / RATE
        if buffered >= START_BUFFER_S:
            start = t
            break
    start = (arrivals[-1][0] if start is None else start) + LEAD_S
    end, gaps, gap_s = start, 0, 0.0                  # end: where the scheduled audio runs out
    for t, n in arrivals:
        if t + LEAD_S > end and t + LEAD_S > start:   # this chunk came after the audio ran out: a gap
            gaps, gap_s, end = gaps + 1, gap_s + (t + LEAD_S - end), t + LEAD_S
        end += n / 2 / RATE
    return {"sound_start_s": start, "gaps": gaps, "gap_s": round(gap_s, 3)}


def pct(xs: list, p: float):
    xs = sorted(x for x in xs if x is not None)
    return round(xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))] * 1000) if xs else None


def summary(rows: list) -> dict:
    ok = [r for r in rows if r["status"] == 200]
    return {"n": len(rows), "ok": len(ok),
            "first_byte_ms_p50": pct([r["first_byte_s"] for r in ok], 50),
            "first_byte_ms_p90": pct([r["first_byte_s"] for r in ok], 90),
            "first_byte_ms_max": pct([r["first_byte_s"] for r in ok], 100),
            "sound_start_ms_p50": pct([r["sound_start_s"] for r in ok], 50),
            "sound_start_ms_p90": pct([r["sound_start_s"] for r in ok], 90),
            "lines_with_gaps": sum(r["gaps"] > 0 for r in ok),
            "total_ms_p50": pct([r["total_s"] for r in ok], 50),
            "audio_s_total": round(sum(r["audio_s"] for r in ok), 2),
            "speech_s_total": round(sum(r.get("speech_s", 0) for r in ok), 2),
            "pace_median": statistics.median(p) if (p := [r["pace"] for r in ok if r.get("pace")]) else None}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tts", required=True)
    parser.add_argument("--site", default="http://127.0.0.1:8091")
    parser.add_argument("--out", required=True)
    parser.add_argument("--cold", action="store_true")
    parser.add_argument("--skip", default="", help="comma list of phases to skip: lines,chain")
    parser.add_argument("--paths", default="direct,site", help="which paths the lines take: direct, site or both")
    parser.add_argument("--clips", default="", help="save each direct line as <dir>/<id>.wav (for the ASR scorer)")
    parser.add_argument("--cold-direct", action="store_true",
                        help="first, time GET /health on the voice app while it sleeps (wake to ready)")
    args = parser.parse_args()
    paths = args.paths.split(",")
    clips = Path(args.clips) if args.clips else None
    if clips:
        clips.mkdir(parents=True, exist_ok=True)
    token = _token_from_env()
    direct = {"Authorization": f"Bearer {token}"}
    lines = json.loads((ROOT / "bench" / "tts_lines.json").read_text(encoding="utf-8"))
    picked = [(x, "en") for x in lines["en"][:10]] + [(x, "zh") for x in lines["zh"][:10]]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    result = {"when_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "tts": args.tts, "site": args.site,
              "start_buffer_s": START_BUFFER_S}
    http = httpx.Client()

    if args.cold:
        print("cold: one line through the website while the voice GPU sleeps...", flush=True)
        r = speak(http, args.site + "/api/speak", picked[0][0]["text"], "en", {}, timeout=900)
        r["wall_clock_utc"] = result["when_utc"]
        result["cold_via_site"] = r
        print(f"  status {r['status']} first byte {r['first_byte_s']} s, error {r['error']}", flush=True)

    if args.cold_direct:
        print("cold: GET /health on the voice app while it sleeps...", flush=True)
        t = time.perf_counter()
        answer = http.get(args.tts + "/health", headers=direct, timeout=httpx.Timeout(900, connect=30),
                          follow_redirects=True)      # Modal answers a request past 150 s with a 303 to wait on
        result["cold_direct_health"] = {"status": answer.status_code, "s": time.perf_counter() - t,
                                        "body": answer.text[:200], "wall_clock_utc": result["when_utc"]}
        print(f"  status {answer.status_code} after {time.perf_counter() - t:.1f} s", flush=True)

    if "lines" not in args.skip:
        rows = []
        for line, language in picked:
            for path, url, headers in (("direct", args.tts + "/speak", direct), ("site", args.site + "/api/speak", {})):
                if path not in paths:
                    continue
                r = speak(http, url, line["text"], language, headers,
                          clip=clips / f"{line['id']}.wav" if clips and path == "direct" else None)
                rows.append({"path": path, "id": line["id"], "language": language, "text": line["text"], **r})
                print(f"  {path:6} {line['id']} first {r['first_byte_s'] and round(r['first_byte_s'] * 1000)} ms "
                      f"sound {r['sound_start_s'] and round(r['sound_start_s'] * 1000)} ms gaps {r['gaps']} "
                      f"audio {r['audio_s']:.2f} s status {r['status']}", flush=True)
        result["lines"] = rows
        result["summary"] = {f"{p}/{lang}": summary([r for r in rows if r["path"] == p and r["language"] == lang])
                             for p in paths for lang in ("en", "zh")}
        result["summary"].update({f"{p}/all": summary([r for r in rows if r["path"] == p]) for p in paths})

    if "chain" not in args.skip:
        learners = json.loads((ROOT / "bench" / "learners.json").read_text(encoding="utf-8"))
        site = httpx.Client(base_url=args.site + "/api", timeout=900, headers={"X-Scene-Region": "us"})
        t = time.perf_counter()
        site.get("/health").raise_for_status()
        result["scene_health_s"] = time.perf_counter() - t
        chains = []
        for language, scene, words, said in (
                ("en", "coffee", learners["beginner"], "Hi! Can I have a coffee, please?"),
                ("zh", "coffee_zh", ["你好", "谢谢", "多少钱", "我要一杯拿铁", "我", "要", "一杯", "拿铁", "咖啡"],
                 "你好，我要一杯拿铁。")):
            learner = f"voice-bench-{language}"
            site.post("/learners", json={"learner_id": learner}).raise_for_status()
            site.post(f"/learners/{learner}/entries", json={"entries": words}).raise_for_status()
            for attempt in range(2):                   # the 2nd is the one reported if the 1st met a cold scene GPU
                sent = time.perf_counter()
                answer = site.post("/talk", json={"learner_id": learner, "scene_id": scene,
                                                  "conversation": [{"who": "learner", "text": said}]})
                answer.raise_for_status()
                got = time.perf_counter()
                partner = answer.json()["line"]
                r = speak(http, args.site + "/api/speak", partner, language, {})
                chains.append({"language": language, "attempt": attempt + 1, "learner_line": said,
                               "partner_line": partner, "source": answer.json().get("source"),
                               "talk_s": got - sent, "speak_first_byte_s": r["first_byte_s"],
                               "speak_sound_start_s": r["sound_start_s"],
                               "send_to_first_byte_s": got - sent + (r["first_byte_s"] or 0),
                               "send_to_first_sound_s": got - sent + (r["sound_start_s"] or 0),
                               "speak_status": r["status"], "audio_s": r["audio_s"], "gaps": r["gaps"]})
                print(f"  chain {language}#{attempt + 1}: talk {got - sent:.3f} s + first byte "
                      f"{r['first_byte_s']} s -> '{partner}'", flush=True)
        result["chain"] = chains

    path = out / f"voice-latency-{stamp}.json"
    path.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    print("saved:", path)
    print(json.dumps(result.get("summary", {}), indent=1))


if __name__ == "__main__":
    main()
