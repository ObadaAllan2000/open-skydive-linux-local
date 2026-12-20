"""Launch from the Applications menu the way a person does, then shut down and restart.

Run inside the GNOME sandbox (real GNOME Shell on a private display):

  tests/linux_local/gnome_sandbox.sh -- .venv/bin/python tests/linux_local/e2e_menu.py --out bench/e2e_menu.json

1. Super → type "skydive" → Enter opens the installed app; it warms up and previews a command.
2. Opening it again does not start a second copy.
3. The menu entry's "Stop and free memory" action closes the window and stops the model server.
4. Super → type the Arabic keyword "مساعد" → Enter starts everything again (cold start).
5. `skydive-local stop --quit` closes it cleanly; no process is left behind.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

os.environ.pop("NO_AT_BRIDGE", None)
sys.path.insert(0, str(Path(__file__).resolve().parent))

import gi  # noqa: E402

gi.require_version("Gio", "2.0")
from gi.repository import Gio  # noqa: E402
from e2e_gui import by_name, gui_app, nodes, state_text  # noqa: E402

from skydive_local.x11 import X11  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
BIN = str(ROOT / ".venv/bin/skydive-local")
DESKTOP = Path.home() / ".local/share/applications/open-skydive-linux-local.desktop"
WM_CLASS = "open-skydive-linux-local"


def overview_active() -> bool:
    out = subprocess.run(["gdbus", "call", "--session", "--dest", "org.gnome.Shell", "--object-path",
                          "/org/gnome/Shell", "--method", "org.freedesktop.DBus.Properties.Get",
                          "org.gnome.Shell", "OverviewActive"], capture_output=True, text=True).stdout
    return "true" in out


def ollama_up() -> bool:
    try:
        urllib.request.urlopen("http://127.0.0.1:11434/api/version", timeout=1)
        return True
    except OSError:
        return False


def service_state() -> str:
    return subprocess.run(["systemctl", "--user", "is-active", "ollama-local.service"],
                          capture_output=True, text=True).stdout.strip()


def app_windows(x: X11):
    return [w for w in x.windows() if WM_CLASS in w.wm_class.lower()]


def wait_for(pred, timeout: float, step: float = 0.2):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = pred()
        if v:
            return v
        time.sleep(step)
    return None


def pid_alive(pid: int) -> bool:
    return Path(f"/proc/{pid}").exists()


def leftover_gui() -> list[str]:
    """Assistant windows on this test's display (a copy open on the user's own screen is not ours)."""
    out = subprocess.run(["pgrep", "-af", "skydive-local gui"], capture_output=True, text=True).stdout
    mine = f"DISPLAY={os.environ.get('DISPLAY', '')}".encode()
    found = []
    for ln in out.splitlines():
        if "pgrep" in ln:
            continue
        try:
            env = Path(f"/proc/{ln.split()[0]}/environ").read_bytes().split(b"\0")
        except OSError:
            continue
        if mine in env:
            found.append(ln)
    return found


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    results = []

    def check(name, ok, **info):
        results.append({"test": name, "ok": bool(ok), **info})
        print(f"{'PASS' if ok else 'FAIL'}  {name}  {json.dumps(info, ensure_ascii=False)[:300]}", flush=True)

    x = X11()

    def launch_from_overview(query: str):
        x.key_combo("super")
        opened = wait_for(overview_active, 5)
        time.sleep(0.6)
        x.type_text(query)
        time.sleep(1.5)                     # search results settle
        t = time.monotonic()
        x.key_combo("Return")
        win = wait_for(lambda: (app_windows(x) or [None])[0], 60)
        return bool(opened), win, t

    def wait_ready(app, t0):
        footer = ""
        end = time.monotonic() + 120
        while time.monotonic() < end:
            footer = next((n.get_name() for n in nodes(app) if "ready" in (n.get_name() or "")), "")
            if "planner" in footer and "speech" in footer:
                break
            time.sleep(0.5)
        return footer, round(time.monotonic() - t0, 1)

    def preview(app, text):
        cmd = by_name(app, "Command")
        run_btn = next(n for n in nodes(app) if (n.get_name() or "").startswith("▶"))
        cmd.get_editable_text_iface().set_text_contents(text)
        before = len(x.windows())
        run_btn.get_action_iface().do_action(0)
        st = wait_for(lambda: (s := state_text(app)) and ("Preview" in s or "معاينة" in s or "Problem" in s) and s, 30)
        rows = [n.get_name() for n in nodes(app) if n.get_role_name() == "label" and (n.get_name() or "").startswith(("▶", "•", "1"))]
        return st or state_text(app), rows, len(x.windows()) - before

    assert DESKTOP.exists(), "run install-linux-local.sh first"
    if not ollama_up():
        subprocess.run(["systemctl", "--user", "start", "ollama-local.service"])
        wait_for(ollama_up, 20)

    # 1. English search in the Activities overview.
    opened, win, t = launch_from_overview("skydive")
    check("Super opens the Activities overview", opened)
    check("typing 'skydive' + Enter opens the app", win is not None,
          seconds_to_window=round(time.monotonic() - t, 1) if win else None,
          wm_class=win.wm_class if win else None, title=win.title if win else None)
    if win is None:
        return finish(a, results)
    pid = win.pid
    cmdline = Path(f"/proc/{pid}/cmdline").read_text().replace("\0", " ")
    check("the menu entry runs the installed launcher", "skydive-local gui" in cmdline, cmdline=cmdline[-120:])
    app = gui_app(pid)
    footer, secs = wait_ready(app, t)
    check("warm start: planner and speech ready", "planner" in footer and "speech" in footer,
          seconds_from_enter=secs, footer=footer[:140])
    st, rows, new_windows = preview(app, "open the calculator then type 12+30")
    check("preview shows a plan and changes nothing", ("Preview" in st) and new_windows <= 0,
          state=st, plan_rows=rows[:4])

    # 2. Second launch re-uses the running copy.
    Gio.DesktopAppInfo.new_from_filename(str(DESKTOP)).launch([], None)
    time.sleep(3)
    wins = app_windows(x)
    check("opening it again does not start a second copy", len(wins) == 1 and len(leftover_gui()) == 1,
          windows=len(wins), processes=len(leftover_gui()))

    # 3. Menu entry action "Stop and free memory".
    t = time.monotonic()
    Gio.DesktopAppInfo.new_from_filename(str(DESKTOP)).launch_action("stop", None)
    gone = wait_for(lambda: not pid_alive(pid) and not app_windows(x), 15)
    down = wait_for(lambda: service_state() != "active" and not ollama_up(), 15)
    check("'Stop and free memory' closes the window and stops the model server", bool(gone and down),
          seconds=round(time.monotonic() - t, 1), service=service_state(), leftovers=leftover_gui())

    # 4. Arabic keyword search, cold start (model server starts again with the app).
    opened, win, t = launch_from_overview("مساعد")
    check("typing the Arabic keyword 'مساعد' + Enter opens the app", win is not None,
          seconds_to_window=round(time.monotonic() - t, 1) if win else None)
    if win is None:
        return finish(a, results)
    pid = win.pid
    up = wait_for(ollama_up, 30)
    check("the launcher starts the model server again", bool(up), service=service_state())
    app = gui_app(pid)
    footer, secs = wait_ready(app, t)
    check("cold start: planner and speech ready", "planner" in footer and "speech" in footer,
          seconds_from_enter=secs, footer=footer[:140])
    st, rows, new_windows = preview(app, "افتح الحاسبة")
    check("Arabic command previewed after restart", "Preview" in st and new_windows <= 0, state=st, plan_rows=rows[:4])

    # 5. Clean quit from the command line.
    t = time.monotonic()
    r = subprocess.run([BIN, "stop", "--quit"], capture_output=True, text=True)
    gone = wait_for(lambda: not pid_alive(pid) and not app_windows(x), 15)
    check("`skydive-local stop --quit` closes it cleanly; nothing left running", bool(gone) and not leftover_gui(),
          seconds=round(time.monotonic() - t, 1), output=(r.stdout + r.stderr).strip()[:120], leftovers=leftover_gui())
    check("model server keeps running for the next launch", ollama_up(), service=service_state())
    return finish(a, results)


def finish(a, results) -> int:
    passed = sum(r["ok"] for r in results)
    print(f"\n{passed}/{len(results)} passed")
    Path(a.out).write_text(json.dumps({"display": os.environ.get("DISPLAY"), "time": time.strftime("%F %T"),
                                       "passed": passed, "total": len(results), "results": results},
                                      ensure_ascii=False, indent=1))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
