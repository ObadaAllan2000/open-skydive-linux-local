"""Spoken versions of the documented commands, captured through a real PipeWire path.

Each sentence is synthesized with Piper (Jordanian Arabic ar_JO-kareem; two English voices),
played into a virtual sink and recorded from the matching virtual microphone with the app's
own recorder, so the audio has the same resampling/VAD trimming as live use. Every reference
sentence must already parse correctly from its text; failures later are speech recognition.

  .venv/bin/python scripts/linux-local/make_command_corpus.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from skydive_local import intents  # noqa: E402
from skydive_local.stt import Recorder  # noqa: E402

OUT = ROOT / "tests/linux_local/speech/commands"
# Piper voices (https://huggingface.co/rhasspy/piper-voices), looked up in $PIPER_VOICES
# (default ~/.local/share/piper-voices). The generated audio is not committed: see make_speech_corpus.py.
VOICES = Path(os.environ.get("PIPER_VOICES", Path.home() / ".local/share/piper-voices")).expanduser()
AR_VOICE = str(VOICES / "ar_JO-kareem-medium.onnx")
EN_VOICES = [str(VOICES / "en_US-lessac-medium.onnx"), str(VOICES / "en_US-ryan-high.onnx")]

AR = [
    "افتح الحاسبة", "افتحلي الآلة الحاسبة لو سمحت", "افتح فايرفوكس", "افتح محرر النصوص", "افتح الملفات",
    "افتح التيرمنال", "روح على الحاسبة", "سكّر الشباك", "صغّر الشباك", "كبّر الشباك", "نزّل لتحت شوي",
    "نزّل لتحت كثير", "طلّع لفوق", "رجعني لأول الصفحة", "وديني لآخر الصفحة", "اكتب مرحبا يا جماعة",
    "اكتب السلام عليكم", "اضغط انتر", "اضغط كنترول سي", "احفظ", "انسخ", "الصق", "تاب جديد", "سكّر التاب",
    "حدّث الصفحة", "ارجع للصفحة اللي قبل", "زوّد حجم الخط", "صغّر الخط", "اضغط على زر التجربة",
    "اضغط على زر إرسال", "دبل كليك على الملف", "افتح التنزيلات", "افتح المستندات", "افتح يوتيوب",
    "ابحث عن مطاعم في عمان", "علّي الصوت شوي", "وطّي الصوت", "اسكت الصوت", "شو في عالشاشة", "قديش الساعة",
    "وقف", "قفل الشاشة", "اعرض سطح المكتب", "خذ سكرين شوت", "افتح الحاسبة وبعدين اكتب مرحبا",
]
EN = [
    "open the calculator", "open firefox", "switch to the terminal", "close this window", "minimize the window",
    "maximize the window", "scroll down a little", "scroll up", "go to the top of the page",
    "go to the bottom of the page", "type hello world", "press enter", "press control c", "save", "copy", "paste",
    "undo", "new tab", "close the tab", "refresh the page", "go back", "zoom in", "click the OK button",
    "click the harmless test button", "open my downloads folder", "open youtube", "search for python tutorials",
    "volume up", "mute", "what's on the screen", "what time is it", "stop",
    "open the text editor then type meeting at ten",
]
SINK, MIC = "skydive-corpus-sink", "skydive-corpus-mic"


def expected(text: str):
    if intents.is_stop(text):
        return [{"kind": "stop"}]
    steps = intents.parse(text)
    if not steps:
        raise SystemExit(f"reference does not parse: {text!r}")
    return [{k: v for k, v in (("kind", s.kind), ("target", s.target), ("text", s.text), ("keys", s.keys),
                               ("direction", s.direction)) if v} for s in steps]


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    items = [("ar", t, AR_VOICE) for t in AR] + [("en", t, EN_VOICES[i % 2]) for i, t in enumerate(EN)]
    manifest = {}
    for lang, text, _ in items:
        expected(text)  # fail early
    loop = subprocess.Popen(["pw-loopback", "-m", "[MONO]",
                             f"--capture-props=media.class=Audio/Sink node.name={SINK} audio.position=[MONO]",
                             f"--playback-props=media.class=Audio/Source node.name={MIC} audio.position=[MONO]"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            for i, (lang, text, voice) in enumerate(items):
                name = f"{lang}_{i:02d}"
                src = Path(tmp) / f"{name}.wav"
                subprocess.run(["piper", "-m", voice, "-f", str(src)], input=text.encode(), check=True,
                               capture_output=True)
                rec = Recorder(auto_stop=True, silence_ms=900, max_s=20, target=MIC, no_speech_s=None, preroll_ms=500)
                rec.start()
                time.sleep(0.8)
                subprocess.run(["pw-play", "--target", SINK, str(src)], check=True)
                pcm = rec.wait(15)
                with wave.open(str(OUT / f"{name}.wav"), "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(16000)
                    w.writeframes(pcm)
                manifest[name] = {"lang": lang, "text": text, "voice": Path(voice).stem, "expected": expected(text),
                                  "captured_s": round(len(pcm) / 32000, 2)}
                print(name, text, manifest[name]["captured_s"], flush=True)
    finally:
        loop.terminate()
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
    print(len(manifest), "clips")
    return 0


if __name__ == "__main__":
    sys.exit(main())
