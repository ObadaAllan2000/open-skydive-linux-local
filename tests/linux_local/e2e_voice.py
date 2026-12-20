"""Voice path end to end, through PipeWire, without using the speakers or the real mic.

A virtual sink->source pair (pw-loopback) carries test clips into the same
Recorder the app uses (pw-record + VAD auto-stop), then Whisper, then the engine
acts on a fixture window. Measures end-of-speech-to-text latency.

  DISPLAY=:99 python tests/linux_local/e2e_voice.py --out bench/e2e_voice.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

os.environ.pop("NO_AT_BRIDGE", None)
sys.path.insert(0, str(Path(__file__).resolve().parent))

from e2e_desktop import Fixture, TestUI  # noqa: E402

from skydive_local import intents  # noqa: E402
from skydive_local.config import Config  # noqa: E402
from skydive_local.engine import Engine  # noqa: E402
from skydive_local.stt import EarlyTranscriber, Recorder, Transcriber, load_transcriber  # noqa: E402
from skydive_local import voicefix  # noqa: E402
from skydive_local.textnorm import normalize  # noqa: E402

CORPUS = Path(__file__).resolve().parent / "speech"
SINK, MIC = "skydive-test-vsink", "skydive-test-vmic"


def clip_seconds(path: Path) -> float:
    import wave

    with wave.open(str(path)) as w:
        return w.getnframes() / w.getframerate()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="")
    a = ap.parse_args()
    # Synthetic test audio is not committed (the English Piper voices' data has non-commercial
    # licences): it is generated locally. Fail clearly instead of half-running.
    _missing = [n for n in json.loads((CORPUS / "manifest.json").read_text()) if not (CORPUS / f"{n}.wav").exists()]
    if _missing:
        print(f"{len(_missing)} test clips are missing in {CORPUS} (e.g. {_missing[0]}.wav). Generate them with "
              "scripts/linux-local/make_speech_corpus.py (needs Piper and its voices; see the script's docstring).")
        return 2
    cfg = Config.load()
    cfg.behavior.log_runs = False
    manifest = json.loads((CORPUS / "manifest.json").read_text())
    loop = subprocess.Popen(["pw-loopback", "-m", "[MONO]",
                             f"--capture-props=media.class=Audio/Sink node.name={SINK} audio.position=[MONO]",
                             f"--playback-props=media.class=Audio/Source node.name={MIC} audio.position=[MONO]"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)
    # The app's own choice (faster-whisper on the GPU when usable), unless a model is forced.
    tr = Transcriber(a.model) if a.model else load_transcriber(cfg.speech.model, cfg.speech.engine, personal=False)
    results = []

    def check(name, ok, **info):
        results.append({"test": name, "ok": bool(ok), **info})
        print(f"{'PASS' if ok else 'FAIL'}  {name}  {json.dumps(info, ensure_ascii=False)[:260]}", flush=True)

    def hear(clip: str, lang: str):
        path = CORPUS / f"{clip}.wav"
        early = EarlyTranscriber(tr, lang)
        rec = Recorder(auto_stop=True, silence_ms=cfg.speech.silence_ms, max_s=20, target=MIC, on_pause=early.on_pause)
        rec.start()
        time.sleep(0.6)
        subprocess.run(["pw-play", "--target", SINK, str(path)], check=True)
        t_end = time.monotonic()
        pcm = rec.wait(15)
        t_rec = time.monotonic()
        out = early.final(pcm, rec.voice_end)
        t_txt = time.monotonic()
        return out.text, rec.heard, t_rec - t_end, t_txt - t_end, len(pcm) / 32000

    fx = None
    try:
        for clip in ("repo_en_open_type", "repo_ar_open_type", "en_click", "jo_click", "jo_scroll", "en_type_enter",
                     "jo_volume", "jo_dictation"):
            meta = manifest[clip]
            text, heard, vad_s, total_s, rec_s = hear(clip, "auto")
            ref_steps = intents.parse(meta["text"], from_voice=True)
            got_steps = voicefix.understand(text)[0] if text else None
            same = (ref_steps is None and normalize(text) == normalize(meta["text"])) or (
                ref_steps is not None and got_steps is not None
                and [(s.kind, normalize(s.target), normalize(s.text), s.keys, s.direction) for s in got_steps]
                == [(s.kind, normalize(s.target), normalize(s.text), s.keys, s.direction) for s in ref_steps])
            check(f"mic path: {clip}", heard and bool(text), heard=heard, text=text, expected=meta["text"],
                  same_command=same, stop_after_speech_s=round(vad_s, 2), speech_end_to_text_s=round(total_s, 2),
                  recorded_s=round(rec_s, 1))

        fx = Fixture()
        eng = Engine(cfg, TestUI())
        wid = fx.wid(eng)
        for clip, key in (("jo_click", "arabic_clicks"), ("en_click", "clicks")):
            before = fx.state()[key]
            text, heard, vad_s, total_s, _ = hear(clip, "auto")
            t0 = time.monotonic()
            r = eng.run(text, execute=True, target_wid=wid, from_voice=True)
            after = fx.wait(lambda s: s[key] == before + 1)[key]
            check(f"voice -> action: {clip}", after == before + 1, text=text, source=r.source, message=r.message,
                  speech_end_to_done_s=round(total_s + time.monotonic() - t0, 2))
    finally:
        if fx:
            fx.close()
        loop.terminate()
    passed = sum(r["ok"] for r in results)
    print(f"\n{passed}/{len(results)} passed")
    Path(a.out).write_text(json.dumps({"model": tr.spec, "device": getattr(tr, "device", "cpu"), "passed": passed, "total": len(results), "results": results},
                                      ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
