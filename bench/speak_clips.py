"""
speak_clips.py - learner lines as 16 kHz mono 16-bit WAV clips (what the page uploads), for bench/hear_latency.py,
bench/run.py --hear and the spoken e2e scenarios. macOS only: `say -o` writes the speech to a FILE (nothing plays),
ffmpeg converts it.

    .venv/bin/python bench/speak_clips.py <out dir>        # writes en-NN.wav, zh-NN.wav and clips.json (text, seconds)
"""

import json
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

LINES = {
    "en": [("Samantha", "Hi! Can I have a latte, please?"), ("Reed (English (US))", "How much is it? Card, please."),
           ("Samantha", "Good morning! Nice coffee."), ("Reed (English (US))", "Can I get a cup with no sugar?"),
           ("Samantha", "Excuse me, I need a coffee."), ("Reed (English (US))", "Thank you. What is your name?"),
           ("Samantha", "Sorry, I am late. Is my coffee here?"), ("Reed (English (US))", "Hello! How are you today?"),
           ("Samantha", "I want a small tea with milk, please."), ("Reed (English (US))", "Is it good here?"),
           ("Samantha", "Here you are. Have a good day!"), ("Reed (English (US))", "Great. Thanks a lot. See you.")],
    "zh": [("Tingting", "你好！我要一杯拿铁。"), ("Eddy (Chinese (China mainland))", "多少钱？我用手机付钱。"),
           ("Tingting", "我要一杯热咖啡，不要糖。"), ("Eddy (Chinese (China mainland))", "请问有茶吗？"),
           ("Tingting", "我想要一个大杯的。"), ("Eddy (Chinese (China mainland))", "这里可以坐吗？"),
           ("Tingting", "今天天气很好，咖啡也很好喝。"), ("Eddy (Chinese (China mainland))", "我不太明白，请再说一遍。"),
           ("Tingting", "可以给我一张纸巾吗？"), ("Eddy (Chinese (China mainland))", "我要一杯冰美式，谢谢。"),
           ("Tingting", "你叫什么名字？"), ("Eddy (Chinese (China mainland))", "好的，谢谢，再见！")],
}


def make(out: Path) -> list[dict]:
    out.mkdir(parents=True, exist_ok=True)
    clips = []
    with tempfile.TemporaryDirectory() as tmp:
        for language, lines in LINES.items():
            for n, (voice, text) in enumerate(lines):
                aiff, name = Path(tmp) / f"{language}-{n}.aiff", f"{language}-{n:02d}.wav"
                subprocess.run(["say", "-v", voice, "-o", str(aiff), text], check=True)    # to a file, never speakers
                # 0.3 s of silence before and after, as a learner pauses around a tapped recording
                subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(aiff), "-af",
                                "adelay=300:all=1,apad=pad_dur=0.3", "-ar", "16000", "-ac", "1", "-sample_fmt", "s16",
                                str(out / name)], check=True)
                with wave.open(str(out / name)) as w:
                    seconds = w.getnframes() / w.getframerate()
                clips.append({"file": name, "language": language, "voice": voice, "text": text,
                              "seconds": round(seconds, 2)})
    (out / "clips.json").write_text(json.dumps(clips, ensure_ascii=False, indent=1), encoding="utf-8")
    return clips


if __name__ == "__main__":
    for clip in make(Path(sys.argv[1])):
        print(clip["file"], clip["seconds"], clip["text"])
