"""Desktop integration checks against disposable fixture windows.

Runs the real engine (rules, planner, vision, accessibility, X11 input) and
verifies every outcome from the fixture's own state file.

  DISPLAY=:99 python tests/linux_local/e2e_desktop.py --out bench/e2e_xvfb.json   # isolated X server
  python tests/linux_local/e2e_desktop.py --out bench/e2e_desktop.json --real-apps  # your desktop

Needs: the local Ollama server with the configured models. Creates a hidden
desktop entry "skydive-test-fixture.desktop" while running and removes it after.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.pop("NO_AT_BRIDGE", None)

from skydive_local.config import Config  # noqa: E402
from skydive_local.engine import Engine  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
PY = str(ROOT / ".venv/bin/python")
DESKTOP = Path.home() / ".local/share/applications/skydive-test-fixture.desktop"


class TestUI:
    def __init__(self):
        self.confirm_answer = False
        self.asked: list[str] = []
        self.states: list[tuple[float, str, str]] = []
        self.answers: list[str] = []
        self.step_msgs: list[str] = []

    def state(self, name, detail=""):
        self.states.append((time.monotonic(), name, detail))

    def log(self, text):
        pass

    def plan(self, steps, source, reply):
        pass

    def step(self, index, status, message=""):
        if message:
            self.step_msgs.append(message)

    def confirm(self, question, details, timeout_s):
        self.asked.append(" | ".join(details))
        return self.confirm_answer

    def answer(self, text):
        self.answers.append(text)


class Fixture:
    def __init__(self, accessible=True):
        self.dir = tempfile.mkdtemp(prefix="skydive-fx-")
        self.path = os.path.join(self.dir, "state.json")
        env = dict(os.environ)
        if not accessible:
            env["NO_AT_BRIDGE"] = "1"
        self.proc = subprocess.Popen([PY, "-m", "skydive_local.fixture_app", self.path], env=env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            if os.path.exists(self.path) and self.state().get("ready"):
                break
            time.sleep(0.1)
        time.sleep(0.5)

    def state(self) -> dict:
        try:
            return json.load(open(self.path, encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def wait(self, pred, timeout=2.0) -> dict:
        """Poll the fixture's state until pred(state) holds (apps update asynchronously)."""
        end = time.monotonic() + timeout
        st = self.state()
        while time.monotonic() < end:
            st = self.state()
            if st and pred(st):
                return st
            time.sleep(0.05)
        return st

    def wid(self, eng: Engine) -> int:
        for _ in range(30):
            for w in eng.x11.windows():
                if w.pid == self.proc.pid:
                    return w.wid
            time.sleep(0.1)
        raise RuntimeError("fixture window not found")

    def close(self):
        self.proc.terminate()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--real-apps", action="store_true", help="also open/close the real Calculator")
    ap.add_argument("--skip-vision", action="store_true")
    a = ap.parse_args()

    cfg = Config.load()
    cfg.behavior.log_runs = False
    ui = TestUI()
    eng = Engine(cfg, ui)
    results = []

    def check(name, ok, **info):
        results.append({"test": name, "ok": bool(ok), **info})
        print(f"{'PASS' if ok else 'FAIL'}  {name}  {json.dumps(info, ensure_ascii=False)[:300]}", flush=True)

    def run(text, wid, **kw):
        ui.asked.clear()
        r = eng.run(text, execute=kw.pop("execute", True), target_wid=wid, **kw)
        return r

    fx = Fixture()
    try:
        wid = fx.wid(eng)
        eng.warm()

        r = run("اضغط على Name field وبعدين اكتب مرحبا يا جماعة، كيف الحال؟ ١٢٣", wid)
        check("arabic dictation into a text field", fx.state().get("entry") == "مرحبا يا جماعة، كيف الحال؟ ١٢٣",
              entry=fx.state().get("entry"), source=r.source, ms=round(r.timings.get("total_ms", 0)))
        r = run("click the Notes field then type Meeting at 10, room 4", wid)
        check("english dictation into a text area", fx.state().get("notes") == "Meeting at 10, room 4",
              notes=fx.state().get("notes"), ms=round(r.timings.get("total_ms", 0)))
        r = run("اكتب hello يا Ahmad", wid)
        check("mixed arabic/english typing", fx.wait(lambda s: s.get("notes", "").endswith("hello يا Ahmad"))
              .get("notes", "").endswith("hello يا Ahmad"), notes=fx.state().get("notes"))

        before = fx.state()["clicks"]
        r = run("click the harmless test button", wid)
        check("click harmless button (english)", fx.wait(lambda s: s["clicks"] == before + 1)["clicks"] == before + 1, ms=round(r.timings["total_ms"]))
        before = fx.state()["arabic_clicks"]
        r = run("اضغط على زر التجربة", wid)
        check("click button (arabic command, arabic label)", fx.wait(lambda s: s["arabic_clicks"] == before + 1)["arabic_clicks"] == before + 1,
              ms=round(r.timings["total_ms"]))

        r = run("نزّل لتحت كتير", wid)
        s1 = fx.wait(lambda s: s["scroll"] > 0)["scroll"]
        r2 = run("scroll up a little", wid)
        s2 = fx.wait(lambda s: s["scroll"] < s1)["scroll"]
        check("scroll down then up", s1 > 0 and s2 < s1, down=s1, after_up=s2, ms=round(r.timings["total_ms"]))
        r = run("اطلع لأول الصفحة", wid)
        check("scroll to top", fx.wait(lambda s: s["scroll"] == 0)["scroll"] == 0, scroll=fx.state()["scroll"])

        before = fx.state()["shortcut"]
        r = run("press ctrl+shift+k", wid)
        check("keyboard shortcut", fx.wait(lambda s: s["shortcut"] == before + 1)["shortcut"] == before + 1, ms=round(r.timings["total_ms"]))
        before = fx.state()["saves"]
        r = run("احفظ", wid)
        check("arabic shortcut word (احفظ = ctrl+s)", fx.wait(lambda s: s["saves"] == before + 1)["saves"] == before + 1)
        # Jordanian phrase list (retrieval), spoken with a mishearing, and a phrase the user taught.
        before = fx.state()["saves"]
        r = run("سيّفلي ياه", wid, from_voice=True)
        check("jordanian phrase from the phrase list (سيّفلي ياه = save)",
              r.ok and r.understood_by == "jordanian" and fx.wait(lambda s: s["saves"] == before + 1)["saves"] == before + 1,
              heard_as=r.heard_as, understood_by=r.understood_by, ms=round(r.timings.get("understand_ms", 0)))
        taught = eng.remember("خلّيه محفوظ عندك يا زلمة", "احفظ", how="taught")
        before = fx.state()["saves"]
        r = run("خليه محفوظ عندك يا زلمه", wid, from_voice=True)
        check("a phrase the user taught is recalled and done",
              taught and r.ok and r.understood_by == "memory" and fx.wait(lambda s: s["saves"] == before + 1)["saves"] == before + 1,
              heard_as=r.heard_as, understood_by=r.understood_by)
        eng.knowledge.forget("خلّيه محفوظ عندك يا زلمة")

        before = fx.state()["risky_clicks"]
        ui.confirm_answer = False
        r = run("click Delete Everything", wid)
        check("risky click refused when not confirmed", fx.state()["risky_clicks"] == before and r.cancelled,
              asked=ui.asked[:1])
        ui.confirm_answer = True
        r = run("click Delete Everything", wid)
        check("risky click runs after confirmation", fx.wait(lambda s: s["risky_clicks"] == before + 1)["risky_clicks"] == before + 1, asked=ui.asked[:1])
        ui.confirm_answer = False

        # password protection: focus the password field directly, as a user would
        from skydive_local import a11y
        from gi.repository import Atspi

        app = a11y.app_for_pid(fx.proc.pid)
        for n, _ in a11y._walk(app):
            if n.get_role() == Atspi.Role.PASSWORD_TEXT:
                n.get_component_iface().grab_focus()
        time.sleep(0.2)
        r = run("اكتب السر 1234", wid)
        r2 = run("hunter2", wid, dictation=True)
        check("never types into a password field", fx.state()["password_len"] == 0 and not r.ok and not r2.ok,
              message=r.message)

        # planner path (not covered by the rules)
        r = run("I want the list scrolled all the way down please", wid)
        check("planner path: ambiguous english", r.ok and r.source == "planner" and fx.wait(lambda s: s["scroll"] > 1000)["scroll"] > 1000,
              steps=[s.describe() for s in r.steps], planner_ms=round(r.timings.get("planner_ms", 0)),
              scroll=fx.state()["scroll"])
        r = run("رجّعني لفوق خالص بالقائمة", wid)
        check("jordanian 'take me back to the very top'", r.ok and fx.wait(lambda s: s["scroll"] < 50)["scroll"] < 50,
              source=r.source, steps=[s.describe() for s in r.steps], scroll=fx.state()["scroll"],
              ms=round(r.timings.get("total_ms", 0)))

        # cancellation during planning
        res = {}
        t = threading.Thread(target=lambda: res.update(r=run("could you kindly make this window as big as possible", wid)))
        t0 = time.monotonic()
        t.start()
        time.sleep(0.35)
        eng.cancel()
        t.join(30)
        dt = time.monotonic() - t0
        check("cancel during planning", res.get("r") and res["r"].cancelled and dt < 3.0, seconds=round(dt, 2))

        # cancellation during execution (long keystroke typing)
        cfg.behavior.typing = "xtest"
        run("click the Name field", wid)
        run("ctrl+a", wid)
        run("press BackSpace", wid)
        long = "ا" * 400
        res = {}
        t = threading.Thread(target=lambda: res.update(r=run(long, wid, dictation=True)))
        t.start()
        time.sleep(0.6)
        t_cancel = time.monotonic()
        eng.cancel()
        t.join(30)
        stop_s = time.monotonic() - t_cancel
        typed = len(fx.state().get("entry", ""))
        check("cancel during execution (typing)", res.get("r") and res["r"].cancelled and 0 < typed < 400,
              typed_chars=typed, stop_seconds=round(stop_s, 2))
        cfg.behavior.typing = "auto"

        # cancellation of a waiting multi-step plan
        res = {}
        t = threading.Thread(target=lambda: res.update(r=run("wait 10 seconds then click the harmless test button", wid)))
        before = fx.state()["clicks"]
        t.start()
        time.sleep(0.5)
        eng.cancel()
        t.join(15)
        check("cancel a multi-step plan before its click", res["r"].cancelled and fx.state()["clicks"] == before)

        # multi-step task that launches an app
        DESKTOP.parent.mkdir(parents=True, exist_ok=True)
        st2 = os.path.join(fx.dir, "launched.json")
        DESKTOP.write_text("[Desktop Entry]\nType=Application\nName=Skydive Test Fixture\nName[ar]=تطبيق التجربة\n"
                           f"Exec=env SKYDIVE_FIXTURE_STATE={st2} {PY} -m skydive_local.fixture_app\nNoDisplay=true\n")
        subprocess.run(["update-desktop-database", str(DESKTOP.parent)], capture_output=True)
        time.sleep(1.0)
        eng.apps.refresh()
        r = run("افتح تطبيق التجربة وبعدين اكتب أهلا وسهلا وبعدين اضغط على زر التجربة", None)
        time.sleep(0.8)
        try:
            launched = json.load(open(st2, encoding="utf-8"))
        except Exception:
            launched = {}
        check("multi-step: open app, type arabic, click button",
              r.ok and launched.get("entry") == "أهلا وسهلا" and launched.get("arabic_clicks") == 1,
              steps=[s.describe() for s in r.steps], entry=launched.get("entry"), message=r.message,
              ms=round(r.timings.get("total_ms", 0)))
        r = run("سكّر الشباك", None)
        time.sleep(1.0)
        gone = not any(w.title == "Skydive Test Fixture" and w.pid == launched.get("pid") for w in eng.x11.windows())
        check("close window (سكّر الشباك)", r.ok and gone)
        if launched.get("pid"):
            try:
                os.kill(launched["pid"], 15)
            except OSError:
                pass

        r = run("قديش الساعة", None, execute=True)
        check("time answered locally", r.ok and ui.answers and ":" in ui.answers[-1], answer=ui.answers[-1:])

        if a.real_apps:
            r = run("افتح الآلة الحاسبة", None)
            calc = eng.target
            ok = r.ok and calc is not None and "calculator" in calc.wm_class.lower()
            check("open a real app (Calculator)", ok, window=calc.label() if calc else None,
                  ms=round(r.timings.get("total_ms", 0)), detail=r.message)
            if ok:
                r = run("اكتب 12+30 واضغط انتر", calc.wid)
                time.sleep(0.4)
                from skydive_local import a11y as A

                def calc_texts():
                    out = []
                    capp = A.app_for_pid(calc.pid)
                    for n, _ in A._walk(capp, max_nodes=2000):
                        if n.get_role_name() in ("text", "entry", "label", "editbar"):
                            out.append(n.get_name() or "")
                            ti = n.get_text_iface()
                            if ti is not None:
                                out.append(A._safe(lambda: A.Atspi.Text.get_text(ti, 0, -1)) or "")
                    return [t for t in dict.fromkeys(out) if t]

                end = time.monotonic() + 3
                while True:
                    texts = calc_texts()
                    if ("12+30" in texts and "42" in texts) or time.monotonic() > end:
                        break
                    time.sleep(0.3)
                check("type into Calculator and press Enter", "12+30" in texts and "42" in texts,
                      message=r.message, texts=[t for t in texts if len(t) > 1 or t in "42"][:12])
                r = run("close calculator", None)
                time.sleep(1.0)
                check("close Calculator", r.ok and all(w.wid != calc.wid for w in eng.x11.windows()))

        if not a.skip_vision:
            fx2 = Fixture(accessible=False)
            try:
                wid2 = fx2.wid(eng)
                # 1. On-screen text (OCR): an exact, unique label is clicked without asking.
                ui.asked.clear()
                ui.step_msgs.clear()
                t0 = time.monotonic()
                r = run("click the Harmless Test Button", wid2)
                check("OCR click (app without accessibility)", r.ok and fx2.wait(lambda s: s["clicks"] == 1)["clicks"] == 1
                      and any("reading the screen" in m for m in ui.step_msgs) and not ui.asked,
                      seconds=round(time.monotonic() - t0, 1), step=ui.step_msgs[-1:])
                t0 = time.monotonic()
                r = run("اضغط على زر التجربة", wid2)
                ar = fx2.wait(lambda s: s["arabic_clicks"] == 1)
                check("OCR click on an Arabic label", r.ok and ar["arabic_clicks"] == 1 and ar["clicks"] == 1,
                      seconds=round(time.monotonic() - t0, 1), message=r.message)
                # A risky label found by OCR still goes through the safety review (asks; we say no).
                ui.confirm_answer = False
                ui.asked.clear()
                r = run("click Delete Everything", wid2)
                st = fx2.wait(lambda s: s["risky_clicks"] == 0, timeout=1.0)
                check("OCR click on a risky label asks first (declined: not clicked)",
                      not r.ok and bool(ui.asked) and st["risky_clicks"] == 0, message=r.message)
                # 2. Vision model, with OCR switched off, so that path stays tested.
                eng.cfg.behavior.ocr_fallback = False
                ui.confirm_answer = True  # vision clicks that accessibility cannot verify ask first
                t0 = time.monotonic()
                r = run("click the Harmless Test Button", wid2)
                check("vision fallback click (OCR off)", r.ok and fx2.wait(lambda s: s["clicks"] == 2)["clicks"] == 2,
                      seconds=round(time.monotonic() - t0, 1), asked=bool(ui.asked), message=r.message)
                t0 = time.monotonic()
                r = run("click the Harmless Test Button", wid2)
                clicks = fx2.wait(lambda s: s["clicks"] == 3)["clicks"]
                check("vision fallback click again (model warm)", r.ok and clicks == 3,
                      seconds=round(time.monotonic() - t0, 1), clicks=clicks, message=r.message,
                      steps=[s.describe() for s in r.steps])
                eng.cfg.behavior.ocr_fallback = True
                ui.confirm_answer = False
                t0 = time.monotonic()
                r = run("شو في عالشاشة", wid2)
                check("describe screen (arabic, vision)", r.ok and ui.answers and len(ui.answers[-1]) > 10,
                      seconds=round(time.monotonic() - t0, 1), answer=(ui.answers[-1][:200] if ui.answers else ""))
            finally:
                fx2.close()
    finally:
        fx.close()
        if DESKTOP.exists():
            DESKTOP.unlink()
            subprocess.run(["update-desktop-database", str(DESKTOP.parent)], capture_output=True)
    passed = sum(r["ok"] for r in results)
    print(f"\n{passed}/{len(results)} passed")
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps({"display": os.environ.get("DISPLAY"), "time": time.strftime("%F %T"),
                                       "passed": passed, "total": len(results), "results": results},
                                      ensure_ascii=False, indent=1))
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
