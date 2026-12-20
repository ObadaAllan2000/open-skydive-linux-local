"""skydive-local: command line for Open Skydive Linux Local.

  skydive-local                     open the window (same as `gui`)
  skydive-local run "افتح الحاسبة"  preview a command (add --execute to act)
  skydive-local listen              record one command from the microphone and print it
  skydive-local doctor              check everything this needs
  skydive-local stop                cancel what the open window is doing
  skydive-local warm                load the planner model now
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time

APP_ID = "io.github.openskydive.LinuxLocal"


def _engine(display=None, quiet=False, assume_no=False):
    from .config import Config
    from .engine import ConsoleUI, Engine

    cfg = Config.load()
    return cfg, Engine(cfg, ConsoleUI(assume_no=assume_no, quiet=quiet), display=display)


def cmd_run(a) -> int:
    cfg, eng = _engine(a.display, quiet=a.json, assume_no=a.no_confirm)
    target = None
    if a.target:
        if a.target.isdigit() or a.target.startswith("0x"):
            target = int(a.target, 0)
        else:
            wins = eng._match_windows(a.target)
            if not wins:
                print(f"No window matches {a.target!r}.", file=sys.stderr)
                return 2
            target = wins[-1].wid
    res = eng.run(a.text, execute=a.execute, target_wid=target, dictation=a.dictate, language=a.lang)
    if a.json:
        print(json.dumps(res.to_dict(), ensure_ascii=False))
    else:
        print(("OK: " if res.ok else "Not done: ") + res.message)
        print("timings: " + ", ".join(f"{k}={v:.0f}ms" for k, v in res.timings.items()))
    return 0 if res.ok else 1


def cmd_listen(a) -> int:
    from .config import Config
    from .stt import Recorder, Transcriber, read_wav

    cfg = Config.load()
    t0 = time.perf_counter()
    tr = Transcriber(a.model or cfg.speech.model)
    print(f"speech model loaded in {(time.perf_counter() - t0) * 1000:.0f} ms", file=sys.stderr)
    if a.file:
        pcm, rate = read_wav(a.file)
    else:
        rec = Recorder(auto_stop=True, silence_ms=cfg.speech.silence_ms, max_s=a.seconds)
        rec.start()
        print("Listening… speak now (stops after a pause).", file=sys.stderr)
        pcm, rate = rec.wait(a.seconds + 2), 16000
    out = tr.transcribe(pcm, a.lang or cfg.speech.language, rate)
    print(json.dumps({"text": out.text, "language": out.language, "ms": round(out.ms), "audio_s": round(out.audio_s, 2)},
                     ensure_ascii=False))
    return 0 if out.text else 1


def _action(name: str) -> bool:
    r = subprocess.run(["gdbus", "call", "--session", "--dest", APP_ID, "--object-path",
                        "/" + APP_ID.replace(".", "/"), "--method", "org.gtk.Actions.Activate", name, "[]", "{}"],
                       capture_output=True, text=True, timeout=5)
    return r.returncode == 0


def cmd_stop(a) -> int:
    if not _action("quit" if a.quit else "stop"):
        print("Open Skydive Local is not running (nothing to stop).")
        return 1
    print("Quit sent." if a.quit else "Stop sent.")
    return 0


def cmd_warm(_a) -> int:
    from .config import Config
    from .llm import Ollama
    from .planner import Planner

    cfg = Config.load()
    m = cfg.models
    p = Planner(Ollama(m.ollama_url), m.planner, num_ctx=m.planner_num_ctx, keep_alive=m.planner_keep_alive)
    t0 = time.perf_counter()
    p.warm()
    print(f"{m.planner} ready in {(time.perf_counter() - t0) * 1000:.0f} ms")
    return 0


def cmd_doctor(a) -> int:
    from .config import CONFIG_PATH, Config

    ok = True

    def line(good, what, hint=""):
        nonlocal ok
        ok &= bool(good) or good is None
        mark = "OK  " if good else ("--  " if good is None else "FAIL")
        print(f"[{mark}] {what}" + (f"\n       → {hint}" if hint and not good else ""))

    cfg = Config.load()
    print(f"Config: {CONFIG_PATH}")
    st = os.environ.get("XDG_SESSION_TYPE", "")
    line(st == "x11" or (st == "" and os.environ.get("DISPLAY")), f"Session type: {st or 'unknown'}",
         "Desktop control needs an X11 session (choose 'Ubuntu on Xorg' at login).")
    try:
        from .x11 import X11

        x = X11()
        line(True, f"X11 display {os.environ.get('DISPLAY')} with XTest; window manager EWMH: "
                   f"{x.wm_supports('_NET_ACTIVE_WINDOW')}")
    except Exception as e:
        line(False, f"X11: {e}")
    try:
        from . import a11y

        n = len(a11y.apps())
        line(n > 0, f"Accessibility bus (AT-SPI): {n} applications visible")
    except Exception as e:
        line(False, f"Accessibility: {e}")
    r = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface", "toolkit-accessibility"],
                       capture_output=True, text=True)
    line(r.stdout.strip() == "true" or None, f"GNOME toolkit-accessibility = {r.stdout.strip()}",
         "Optional: lets Firefox expose its buttons to accessibility: "
         "gsettings set org.gnome.desktop.interface toolkit-accessibility true")
    if os.environ.get("NO_AT_BRIDGE"):
        line(None, "NO_AT_BRIDGE is set in this terminal (apps launched by the assistant still get accessibility).")
    from .llm import Ollama

    o = Ollama(cfg.models.ollama_url)
    alive = o.alive()
    line(alive, f"Ollama at {cfg.models.ollama_url}" + (f" (version {o.version()})" if alive else ""),
         "systemctl --user start ollama-local.service")
    if alive:
        have = set(o.models())
        for m in (cfg.models.planner, cfg.models.vision):
            line(m in have, f"Model {m}", f"ollama pull {m}")
        log = subprocess.run(["journalctl", "--user", "-u", "ollama-local.service", "-b", "--no-pager", "-o", "cat"],
                             capture_output=True, text=True).stdout
        comp = [ln for ln in log.splitlines() if "inference compute" in ln]
        if comp:
            backend = comp[-1].split("library=")[1].split()[0] if "library=" in comp[-1] else "?"
            name = comp[-1].split('description="')[1].split('"')[0] if 'description="' in comp[-1] else ""
            line(True, f"Model acceleration: {backend} {name}")
        else:
            line(None, "Model acceleration: CPU only (no GPU reported by Ollama)")
    from openskydive.audio.local_speech import installed

    for spec in ("whisper:small", "whisper:turbo"):
        line(installed(spec) or (None if spec != cfg.speech.model else False), f"Speech model {spec}",
             f"openskydive speech-model install {spec}")
    try:
        from .stt_fast import cuda_available, model_ready

        gpu = cuda_available()
        fast = gpu and model_ready("small") and cfg.speech.engine in ("auto", "faster-whisper")
        line(True if fast else None, "Speech engine: " + ("faster-whisper int8 on the NVIDIA GPU" if fast else
                                                           "ONNX Runtime on the CPU"),
             "For faster speech on an NVIDIA GPU, re-run ./install-linux-local.sh")
    except Exception as e:
        line(None, f"Speech engine: ONNX on the CPU (faster-whisper: {e})")
    from .ocr import ScreenOCR

    line(ScreenOCR().available() or None, "Screen text reader (RapidOCR, Arabic + English)",
         "Re-run ./install-linux-local.sh (clicks then fall back to the slower vision model)")
    line(bool(shutil.which("pw-record") or shutil.which("arecord")), "Microphone recorder (pw-record)")
    line(bool(shutil.which("wpctl")) or None, "Volume control (wpctl)")
    desk = os.path.expanduser("~/.local/share/applications/open-skydive-linux-local.desktop")
    line(os.path.exists(desk) or None, "Applications-menu launcher", "Run ./install-linux-local.sh")
    return 0 if ok else 1


def cmd_fixture(a) -> int:
    from . import fixture_app

    sys.argv = [sys.argv[0]] + ([a.state] if a.state else [])
    fixture_app.main()
    return 0


def cmd_gui(_a) -> int:
    from .gui import main as gui_main

    return gui_main()


def cmd_teach(a) -> int:
    from .knowledge import Knowledge

    kb = Knowledge()
    if kb.remember(a.say, a.does, how="taught"):
        print(f"Learned: when you say “{a.say}” I will do “{a.does}”.")
        return 0
    print(f"“{a.does}” is not a command I understand. Write it the plain way "
          "(e.g. افتح الحاسبه, سكر الشباك, تاب جديد, open the calculator); "
          "check it with: skydive-local run \"...\"", file=sys.stderr)
    return 2


def cmd_memory(a) -> int:
    from .knowledge import MEMORY_FILE, Knowledge

    kb = Knowledge()
    if a.forget:
        ok = kb.forget(a.forget)
        print("Forgotten." if ok else "Nothing learned for that phrase.")
        return 0 if ok else 1
    if not kb.memory:
        print("Nothing learned yet. Teach with: skydive-local teach \"<what you say>\" \"<command>\"")
    for e in kb.memory:
        print(f"“{e.say}”  →  “{e.means}”")
    print(f"({MEMORY_FILE})")
    return 0


def cmd_voice(a) -> int:
    from . import voicetrain
    from .config import Config

    if a.action == "record":
        voicetrain.record(Config.load().speech.microphone)
    elif a.action == "test":
        voicetrain.test()
    elif a.action == "train":
        try:
            voicetrain.train(epochs=a.epochs)
        except RuntimeError as e:
            print(e, file=sys.stderr)
            return 2
    elif a.action in ("use-personal", "use-standard"):
        cfg = Config.load()
        cfg.speech.personal_model = a.action == "use-personal"
        cfg.save()
        print("Saved. Restart the app to switch speech models.")
    else:
        voicetrain.status()
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="skydive-local", description="Local Arabic/English desktop assistant for Ubuntu (X11).")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run", help="preview or execute one command")
    r.add_argument("text")
    r.add_argument("--execute", action="store_true", help="act on the desktop (default: preview only)")
    r.add_argument("--target", help="window id or title/app name to act on")
    r.add_argument("--dictate", action="store_true", help="type the text as-is")
    r.add_argument("--lang", default="auto", choices=["auto", "ar", "en"])
    r.add_argument("--json", action="store_true")
    r.add_argument("--no-confirm", action="store_true", help="answer 'no' to every confirmation (for tests)")
    r.add_argument("--display", default=None)
    r.set_defaults(fn=cmd_run)
    li = sub.add_parser("listen", help="transcribe one spoken command")
    li.add_argument("--lang", choices=["auto", "ar", "en"])
    li.add_argument("--model")
    li.add_argument("--seconds", type=float, default=15)
    li.add_argument("--file", help="transcribe a WAV file instead of the microphone")
    li.set_defaults(fn=cmd_listen)
    sub.add_parser("doctor", help="check dependencies").set_defaults(fn=cmd_doctor)
    st = sub.add_parser("stop", help="cancel the running command in the open window")
    st.add_argument("--quit", action="store_true", help="also close the window")
    st.set_defaults(fn=cmd_stop)
    sub.add_parser("warm", help="load the planner model").set_defaults(fn=cmd_warm)
    sub.add_parser("gui", help="open the window").set_defaults(fn=cmd_gui)
    f = sub.add_parser("fixture", help="open the disposable test window")
    f.add_argument("state", nargs="?")
    f.set_defaults(fn=cmd_fixture)
    te = sub.add_parser("teach", help="teach a phrase: when I say SAY, do DOES")
    te.add_argument("say")
    te.add_argument("does", help="a command the assistant already understands, e.g. 'افتح الحاسبه'")
    te.set_defaults(fn=cmd_teach)
    me = sub.add_parser("memory", help="list (or --forget) the phrases it learned from you")
    me.add_argument("--forget", metavar="SAY")
    me.set_defaults(fn=cmd_memory)
    vo = sub.add_parser("voice", help="adapt speech recognition to your own voice and accent (local)")
    vo.add_argument("action", nargs="?", default="status",
                    choices=["status", "record", "test", "train", "use-personal", "use-standard"])
    vo.add_argument("--epochs", type=int, default=5)
    vo.set_defaults(fn=cmd_voice)
    a = ap.parse_args(argv)
    if not a.cmd:
        return cmd_gui(a)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
