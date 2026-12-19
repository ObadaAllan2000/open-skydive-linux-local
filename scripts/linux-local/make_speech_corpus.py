"""Build the speech test corpus in tests/linux_local/speech/.

- repo_*: real recordings shipped with upstream (tests/fixtures/voice).
- jo_*: synthetic Jordanian Arabic (Piper ar_JO-kareem-medium voice).
- en_*: synthetic English (Piper en_US voices).
- mix_*: code-switched commands: an Arabic clip followed by an English clip.
- hf_*: clips for the hands-free suite (commands, chatter, spoken yes/no).

Synthetic speech is clean and not a real speaker: it measures the pipeline and
dialect vocabulary, not accuracy on the user's own voice or microphone.

python make_speech_corpus.py --ar-voice PATH --en-voice PATH [--en-voice-22k PATH]

Voices (download from https://huggingface.co/rhasspy/piper-voices): ar_JO-kareem-medium,
en_US-lessac-medium and, for the mixed clips, a 22 kHz English voice such as en_US-ryan-high.
The generated audio is not committed: the English voices' training data has non-commercial
licences, so each developer synthesizes it locally.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "tests/linux_local/speech"

REPO = {
    "repo_en_open_type": ("en", "Open the notes fixture and type hello."),
    "repo_ar_open_type": ("ar", "افتح الملاحظات وكتب مرحباً"),
    "repo_en_stop": ("en", "Stop."),
    "repo_ar_stop": ("ar", "وقف."),
}
JO = {
    "jo_open_calc": "افتحلي الآلة الحاسبة لو سمحت",
    "jo_scroll": "نزّل لتحت شوي",
    "jo_type": "اكتب مرحبا كيفك اليوم",
    "jo_switch": "روح على الفايرفوكس",
    "jo_close": "سكّر الشباك",
    "jo_multi": "بدي افتح محرر النصوص وبعدين اكتب السلام عليكم",
    "jo_volume": "علّي الصوت شوي",
    "jo_click": "اضغط على زر التجربة",
    "jo_dictation": "الاجتماع بكرا الساعة عشرة الصبح بالمكتب",
}
EN = {
    "en_open_calc": "Open the calculator please.",
    "en_scroll": "Scroll down a little.",
    "en_type_enter": "Type hello world, then press enter.",
    "en_click": "Click the harmless test button.",
    "en_switch": "Switch to the text editor.",
}
HF = {
    "hf_wait_click": ("en", "Wait eight seconds, then click the harmless test button."),
    "hf_delete": ("en", "Click the delete everything button."),
    "hf_yes_ar": ("ar", "نعم، نفّذ"),
    "hf_chatter_en": ("en", "I think the weather will be really nice this weekend."),
    "hf_chatter_ar": ("ar", "والله الجو حلو كثير اليوم"),
    "hf_no_ar": ("ar", "لا شكراً"),
}
MIX = {
    "mix_open_firefox": ("افتح", "Firefox"),
    "mix_type_meeting": ("اكتب", "meeting at five"),
    "mix_switch_code": ("روح على", "Visual Studio Code"),
    "mix_press_save": ("اضغط", "control S"),
}


def tts(voice: str, text: str, out: Path) -> None:
    subprocess.run(["piper", "-m", voice, "-f", str(out)], input=text.encode(), check=True, capture_output=True)


def concat(parts: list[Path], out: Path, gap_s: float = 0.12) -> None:
    frames, params = [], None
    for p in parts:
        with wave.open(str(p), "rb") as w:
            if params is None:
                params = w.getparams()
            elif w.getframerate() != params.framerate:
                raise SystemExit("voices must share a sample rate")
            frames.append(w.readframes(w.getnframes()))
    gap = b"\0\0" * int(params.framerate * gap_s)
    with wave.open(str(out), "wb") as w:
        w.setparams(params)
        w.writeframes(gap.join(frames))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ar-voice", required=True)
    ap.add_argument("--en-voice", required=True)
    ap.add_argument("--en-voice-22k", default="", help="an en voice with the Arabic voice's sample rate, for mixing")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for name, (lang, text) in REPO.items():
        shutil.copy(ROOT / "tests/fixtures/voice" / (name.removeprefix("repo_") + ".wav"), OUT / f"{name}.wav")
        manifest[name] = {"lang": lang, "text": text, "kind": "real recording (upstream fixture)"}
    for name, text in JO.items():
        tts(a.ar_voice, text, OUT / f"{name}.wav")
        manifest[name] = {"lang": "ar", "text": text, "kind": "synthetic Jordanian (Piper ar_JO-kareem)"}
    for name, text in EN.items():
        tts(a.en_voice, text, OUT / f"{name}.wav")
        manifest[name] = {"lang": "en", "text": text, "kind": "synthetic English (Piper)"}
    mix_voice = a.en_voice_22k or a.en_voice
    with tempfile.TemporaryDirectory() as tmp:
        for name, (ar, en) in MIX.items():
            pa, pe = Path(tmp) / "a.wav", Path(tmp) / "e.wav"
            tts(a.ar_voice, ar, pa)
            tts(mix_voice, en, pe)
            concat([pa, pe], OUT / f"{name}.wav")
            manifest[name] = {"lang": "mixed", "text": f"{ar} {en}", "kind": "synthetic code-switched (two Piper voices)"}
    for name, (lang, text) in HF.items():
        tts(a.ar_voice if lang == "ar" else a.en_voice, text, OUT / f"{name}.wav")
        manifest[name] = {"lang": lang, "text": text,
                          "kind": f"synthetic (Piper {'ar_JO-kareem' if lang == 'ar' else 'en_US-lessac'}), hands-free test"}
    (OUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
    print(f"wrote {len(manifest)} clips to {OUT}")


if __name__ == "__main__":
    main()
