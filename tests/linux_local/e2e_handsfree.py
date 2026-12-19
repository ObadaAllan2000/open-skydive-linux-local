"""Hands-free mode in the real window, driven only by speech through a virtual microphone.

Nobody presses Talk or Run: after ticking "Hands-free" (and allowing Execute once), spoken
commands are carried out; ordinary conversation must change nothing; "وقف" cancels a running
plan without switching hands-free off; a risky click waits for a spoken "نعم، نفّذ"; Ctrl+Shift+Esc
switches hands-free off and closes the microphone.

  tests/linux_local/gnome_sandbox.sh -- .venv/bin/python tests/linux_local/e2e_handsfree.py --out bench/e2e_handsfree.json
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ.pop("NO_AT_BRIDGE", None)
sys.path.insert(0, str(Path(__file__).resolve().parent))

import gi  # noqa: E402

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402
from e2e_desktop import Fixture  # noqa: E402
from e2e_gui import by_name, gui_app, nodes, state_text  # noqa: E402

from skydive_local.config import Config  # noqa: E402
from skydive_local.x11 import X11  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
BIN = str(ROOT / ".venv/bin/skydive-local")
SPEECH = Path(__file__).resolve().parent / "speech"
SINK, MIC = "skydive-test-hf-sink", "skydive-test-hf-mic"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    # Synthetic test audio is not committed (the English Piper voices' data has non-commercial
    # licences): it is generated locally. Fail clearly instead of half-running.
    _missing = [n for n in json.loads((SPEECH / "manifest.json").read_text()) if not (SPEECH / f"{n}.wav").exists()]
    if _missing:
        print(f"{len(_missing)} test clips are missing in {SPEECH} (e.g. {_missing[0]}.wav). Generate them with "
              "scripts/linux-local/make_speech_corpus.py (needs Piper and its voices; see the script's docstring).")
        return 2
    import faulthandler
    faulthandler.dump_traceback_later(600, exit=True)  # a hang prints where it is stuck
    results = []

    def check(name, ok, **info):
        results.append({"test": name, "ok": bool(ok), **info})
        print(f"{'PASS' if ok else 'FAIL'}  {name}  {json.dumps(info, ensure_ascii=False)[:280]}", flush=True)

    loop = subprocess.Popen(["pw-loopback", "-m", "[MONO]",
                             f"--capture-props=media.class=Audio/Sink node.name={SINK} audio.position=[MONO]",
                             f"--playback-props=media.class=Audio/Source node.name={MIC} audio.position=[MONO]"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)
    cfgdir = tempfile.mkdtemp(prefix="skydive-hf-cfg-")
    cfg = Config()
    cfg.speech.microphone = MIC
    cfg.behavior.log_runs = False
    cfg.save(Path(cfgdir) / "openskydive-local" / "config.toml")
    env = dict(os.environ, XDG_CONFIG_HOME=cfgdir)

    fx = Fixture()
    x = X11()
    gui = subprocess.Popen([BIN, "gui"], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def play(clip: str) -> float:
        subprocess.run(["pw-play", "--target", SINK, str(SPEECH / f"{clip}.wav")], check=True)
        return time.monotonic()

    def wait_state(app, words, timeout):
        end = time.monotonic() + timeout
        st = ""
        while time.monotonic() < end:
            st = state_text(app)
            if any(w in st for w in words):
                return st
            time.sleep(0.1)
        return st

    def hands_free_box(app):
        return next(n for n in nodes(app) if n.get_role_name() == "check box"
                    and (n.get_name() or "").startswith("Hands-free"))

    def checked(node) -> bool:
        return node.get_state_set().contains(Atspi.StateType.CHECKED)

    def mic_open() -> bool:
        out = subprocess.run(["pgrep", "-P", str(gui.pid), "-f", "pw-record"], capture_output=True, text=True).stdout
        return bool(out.strip())

    try:
        app = gui_app(gui.pid)
        for _ in range(120):
            if any("ready" in (n.get_name() or "") and "speech" in (n.get_name() or "") for n in nodes(app)):
                break
            time.sleep(0.5)

        # Target: the fixture (as a person would pick it in "Act on").
        combo = next(n for n in nodes(app) if n.get_role_name() == "combo box" and n.get_child_count() and "used last" in
                     " ".join((n.get_child_at_index(0).get_child_at_index(i).get_name() or "")
                              for i in range(n.get_child_at_index(0).get_child_count())))
        menu = combo.get_child_at_index(0)
        next(menu.get_child_at_index(i) for i in range(menu.get_child_count())
             if "Skydive Test Fixture" in (menu.get_child_at_index(i).get_name() or "")).get_action_iface().do_action(0)
        time.sleep(0.3)

        # Tick Hands-free: it switches to Execute and asks for consent first.
        hands_free_box(app).get_action_iface().do_action(0)
        time.sleep(1.0)
        allow = by_name(app, "Allow for this session", "push button")
        check("ticking Hands-free asks for consent first", allow is not None)
        allow.get_action_iface().do_action(0)
        time.sleep(1.0)
        talk = next((n.get_name() for n in nodes(app) if (n.get_name() or "").startswith("🎤")), "")
        st = wait_state(app, ["Listening"], 5)
        check("after consent it is listening with no button pressed", "Listening" in st and "Always listening" in talk
              and mic_open(), state=st, talk_button=talk)

        before = fx.state()
        t_end = play("jo_click")
        s = fx.wait(lambda s: s["arabic_clicks"] == before["arabic_clicks"] + 1, timeout=25)
        check("spoken Arabic command is executed hands-free", s["arabic_clicks"] == before["arabic_clicks"] + 1,
              seconds_after_speech=round(time.monotonic() - t_end, 1))

        wait_state(app, ["Listening"], 10)
        before = fx.state()
        t_end = play("en_click")
        s = fx.wait(lambda s: s["clicks"] == before["clicks"] + 1, timeout=25)
        check("spoken English command is executed hands-free", s["clicks"] == before["clicks"] + 1,
              seconds_after_speech=round(time.monotonic() - t_end, 1))

        # Ordinary conversation: at most a question ("did you mean …?"), never an action.
        for clip in ("hf_chatter_en", "hf_chatter_ar"):
            wait_state(app, ["Listening"], 30)
            before = fx.state()
            wins = len(x.windows())
            play(clip)
            st = wait_state(app, ["Confirm", "Listening", "Problem"], 30)
            asked = by_name(app, "Yes, do it", "push button") is not None
            time.sleep(2)
            mid = fx.state()
            if asked:
                play("hf_no_ar")
                wait_state(app, ["Stopped", "Listening"], 15)
            time.sleep(2)
            after = fx.state()
            keys = ("clicks", "arabic_clicks", "risky_clicks", "entry", "notes", "shortcut", "saves", "scroll")
            same = all(after[k] == before[k] == mid[k] for k in keys)
            dismissed = by_name(app, "Yes, do it", "push button") is None
            check(f"conversation is not acted on ({clip})", same and dismissed and len(x.windows()) == wins,
                  outcome="asked “did you mean…?”, answered “لا”" if asked else st, dialog_gone=dismissed)

        # "وقف" cancels a running plan; hands-free stays on.
        wait_state(app, ["Listening"], 10)
        before = fx.state()
        play("hf_wait_click")
        running = wait_state(app, ["Executing"], 20)
        t0 = time.monotonic()
        play("repo_ar_stop")
        stopped = wait_state(app, ["Stopped"], 10)
        stop_s = round(time.monotonic() - t0, 1)
        time.sleep(9)
        check("saying “وقف” cancels the running plan", "Executing" in running and "Stopped" in stopped
              and fx.state()["clicks"] == before["clicks"], state_before=running, state_after=stopped,
              seconds_from_start_of_stop_clip=stop_s)
        check("hands-free stays on after a spoken stop", checked(hands_free_box(app)) and mic_open())

        # Risky click waits for a spoken yes.
        wait_state(app, ["Listening"], 10)
        before = fx.state()
        play("hf_delete")
        yes = None
        for _ in range(100):
            yes = by_name(app, "Yes, do it", "push button")
            if yes is not None:
                break
            time.sleep(0.2)
        check("risky click asks for confirmation hands-free", yes is not None and fx.state()["risky_clicks"] == before["risky_clicks"])
        play("hf_yes_ar")
        s = fx.wait(lambda s: s["risky_clicks"] == before["risky_clicks"] + 1, timeout=20)
        check("spoken “نعم، نفّذ” confirms it", s["risky_clicks"] == before["risky_clicks"] + 1)

        # Emergency stop switches hands-free off and closes the microphone.
        wait_state(app, ["Listening"], 10)
        x.key_combo("ctrl+shift+Escape")
        time.sleep(1.5)
        check("Ctrl+Shift+Esc turns hands-free off and closes the microphone",
              not checked(hands_free_box(app)) and not mic_open(), state=state_text(app))

        gui_win = next(w for w in x.windows() if w.pid == gui.pid)
        x.close(gui_win.wid)
        try:
            gui.wait(10)
            ok = gui.returncode == 0
        except subprocess.TimeoutExpired:
            ok = False
        out = gui.stdout.read() if gui.stdout else ""
        check("window closes cleanly with no Python errors", ok and "Traceback" not in out, tail=out[-300:])
        if os.environ.get("SKYDIVE_DEBUG"):
            print("---- window output ----\n" + out)
    finally:
        if gui.poll() is None:
            gui.terminate()
        fx.close()
        loop.terminate()
    passed = sum(r["ok"] for r in results)
    print(f"\n{passed}/{len(results)} passed")
    Path(a.out).write_text(json.dumps({"display": os.environ.get("DISPLAY"), "time": time.strftime("%F %T"),
                                       "passed": passed, "total": len(results), "results": results},
                                      ensure_ascii=False, indent=1))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
