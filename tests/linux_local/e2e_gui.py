"""The real window, driven through its own accessibility tree.

Checks: it starts and warms up; Execute needs the consent dialog; a command runs
on a fixture; the global Ctrl+Shift+Esc stops a running plan; `skydive-local stop`
(D-Bus) stops one too; the window closes cleanly and leaves no process behind.

  DISPLAY=:99 python tests/linux_local/e2e_gui.py --out bench/e2e_gui.json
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

import gi  # noqa: E402

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402
from e2e_desktop import Fixture  # noqa: E402

from skydive_local import a11y  # noqa: E402
from skydive_local.x11 import X11  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
BIN = str(ROOT / ".venv/bin/skydive-local")


def gui_app(pid: int):
    for _ in range(80):
        app = a11y.app_for_pid(pid)
        if app is not None:
            return app
        time.sleep(0.25)
    raise RuntimeError("window not on the accessibility bus")


def nodes(app):
    app.clear_cache()
    return [n for n, _ in a11y._walk(app, max_nodes=4000, budget_s=3)]


def by_name(app, prefix: str, role: str | None = None):
    for n in nodes(app):
        name = n.get_name() or ""
        if name.startswith(prefix) and (role is None or n.get_role_name() == role):
            return n
    return None


def state_text(app) -> str:
    for n in nodes(app):
        if n.get_role_name() == "label" and "·" in (n.get_name() or "") and len(n.get_name()) < 60:
            return n.get_name()
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    results = []

    def check(name, ok, **info):
        results.append({"test": name, "ok": bool(ok), **info})
        print(f"{'PASS' if ok else 'FAIL'}  {name}  {json.dumps(info, ensure_ascii=False)[:260]}", flush=True)

    fx = Fixture()
    t0 = time.monotonic()
    gui = subprocess.Popen([BIN, "gui"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        app = gui_app(gui.pid)
        footer = ""
        for _ in range(120):
            footer = next((n.get_name() for n in nodes(app) if "ready" in (n.get_name() or "")), "")
            if footer:
                break
            time.sleep(0.5)
        check("window starts; planner and speech load", "planner" in footer and "speech" in footer,
              seconds=round(time.monotonic() - t0, 1), footer=footer[:160])

        x = X11()
        fx_wid = fx.wid_x(x) if hasattr(fx, "wid_x") else next(w.wid for w in x.windows() if w.pid == fx.proc.pid)

        # Choose the fixture as target through the combo box (accessible as a menu of items).
        combo = next(n for n in nodes(app) if n.get_role_name() == "combo box" and "used last" in
                     " ".join((n.get_child_at_index(0).get_child_at_index(i).get_name() or "")
                              for i in range(n.get_child_at_index(0).get_child_count())) if n.get_child_count())
        menu = combo.get_child_at_index(0)
        item = next(menu.get_child_at_index(i) for i in range(menu.get_child_count())
                    if "Skydive Test Fixture" in (menu.get_child_at_index(i).get_name() or ""))
        item.get_action_iface().do_action(0)
        time.sleep(0.3)

        # Execute mode requires consent.
        execute = by_name(app, "Execute", "radio button")
        execute.get_action_iface().do_action(0)
        time.sleep(1.0)
        allow = by_name(app, "Allow for this session", "push button")
        check("execute mode asks for consent first", allow is not None)
        allow.get_action_iface().do_action(0)
        time.sleep(0.5)

        cmd = by_name(app, "Command")
        run_btn = next(n for n in nodes(app) if (n.get_name() or "").startswith("▶"))

        def sensitive(node) -> bool:
            return node.get_state_set().contains(Atspi.StateType.SENSITIVE)

        def run(text):
            # The window ignores Run while a command is in progress: wait until it is idle.
            for _ in range(100):
                app.clear_cache()
                if sensitive(run_btn):
                    break
                time.sleep(0.1)
            cmd.get_editable_text_iface().set_text_contents(text)
            run_btn.get_action_iface().do_action(0)

        def running_wait() -> tuple[str, bool, bool]:
            """State text, whether the plan shows the wait step, whether STOP is clickable."""
            st, rows = "", []
            for _ in range(30):
                st = state_text(app)
                rows = [n.get_name() or "" for n in nodes(app) if n.get_role_name() == "label"]
                if "Executing" in st:
                    break
                time.sleep(0.1)
            stop_btn = next((n for n in nodes(app) if "STOP" in (n.get_name() or "").upper()
                             and n.get_role_name() == "push button"), None)
            return st, any("Wait" in r and "8" in r for r in rows), bool(stop_btn and sensitive(stop_btn))

        before = fx.state()["arabic_clicks"]
        t_run = time.monotonic()
        run("اضغط على زر التجربة")
        st = fx.wait(lambda s: s["arabic_clicks"] == before + 1, timeout=10)
        t_click = time.monotonic() - t_run
        final = ""
        for _ in range(100):
            final = state_text(app)
            if "Done" in final:
                break
            time.sleep(0.05)
        check("command runs from the window on the chosen target", st["arabic_clicks"] == before + 1 and "Done" in final,
              seconds_to_click=round(t_click, 2), seconds_to_done=round(time.monotonic() - t_run, 2), state=final)

        # Global emergency shortcut during execution.
        before = fx.state()["clicks"]
        run("wait 8 seconds then click the harmless test button")
        time.sleep(1.0)
        mid, plan_shown, stop_enabled = running_wait()
        if os.environ.get("SKYDIVE_E2E_SHOTS"):  # what a person sees at this moment
            from skydive_local.x11 import screenshot
            screenshot(None, 1600)[0].save(os.path.join(os.environ["SKYDIVE_E2E_SHOTS"], "gui_running.png"))
        check("while running: state says Executing, plan shown, STOP enabled",
              "Executing" in mid and plan_shown and stop_enabled, state=mid, plan_shown=plan_shown,
              stop_enabled=stop_enabled)
        t_press = time.monotonic()
        x.key_combo("ctrl+shift+Escape")
        stopped = ""
        for _ in range(40):
            stopped = state_text(app)
            if "Stopped" in stopped:
                break
            time.sleep(0.1)
        time.sleep(8)
        check("Ctrl+Shift+Esc stops a running plan",
              "Executing" in mid and "Stopped" in stopped and fx.state()["clicks"] == before,
              state_while_running=mid, state_after=stopped, seconds_to_stop=round(time.monotonic() - t_press - 8, 2))

        # `skydive-local stop` over D-Bus.
        run("wait 8 seconds then click the harmless test button")
        time.sleep(1.0)
        mid2, plan_shown2, _ = running_wait()
        r = subprocess.run([BIN, "stop"], capture_output=True, text=True)
        stopped = ""
        for _ in range(40):
            stopped = state_text(app)
            if "Stopped" in stopped:
                break
            time.sleep(0.1)
        time.sleep(8)
        check("`skydive-local stop` stops a running plan",
              "Executing" in mid2 and plan_shown2 and "Stopped" in stopped and fx.state()["clicks"] == before,
              output=r.stdout.strip(), state_before=mid2, state_after=stopped)

        # Clean shutdown.
        gui_win = next(w for w in x.windows() if w.pid == gui.pid)
        x.close(gui_win.wid)
        try:
            gui.wait(10)
            ok = gui.returncode == 0
        except subprocess.TimeoutExpired:
            ok = False
        leftovers = _gui_processes_on(os.environ.get("DISPLAY", ""))
        check("window closes cleanly (exit 0, no leftover process)", ok and not leftovers, returncode=gui.returncode)
        out = gui.stdout.read() if gui.stdout else ""
        tracebacks = out.count("Traceback")
        check("no Python errors in the window's output", tracebacks == 0, tracebacks=tracebacks, tail=out[-300:])
        if os.environ.get("SKYDIVE_DEBUG"):
            print("---- window output ----\n" + out)
    finally:
        if gui.poll() is None:
            gui.terminate()
        fx.close()
    passed = sum(r["ok"] for r in results)
    print(f"\n{passed}/{len(results)} passed")
    Path(a.out).write_text(json.dumps({"display": os.environ.get("DISPLAY"), "passed": passed, "total": len(results),
                                       "results": results}, ensure_ascii=False, indent=1))
    return 0


def _gui_processes_on(display: str) -> list[int]:
    """Assistant windows still running on this display. A copy the user has open on their own
    screen is not a leftover of this test."""
    found = []
    pids = subprocess.run(["pgrep", "-f", "skydive-local gui"], capture_output=True, text=True).stdout.split()
    for pid in pids:
        try:
            env = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
        except OSError:
            continue
        if f"DISPLAY={display}".encode() in env:
            found.append(int(pid))
    return found


if __name__ == "__main__":
    sys.exit(main())
