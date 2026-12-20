"""The assistant pipeline: command -> steps -> safety -> preview or execution.

Order of work for a command:
1. Stop words cancel. Dictation mode types the text as-is.
2. Fast path: deterministic Arabic/English rules (intents.parse), sub-millisecond.
3. Otherwise the small local planner model (Ollama, JSON-constrained).
4. Steps are resolved against this desktop (installed apps, open windows).
5. Safety: the user's intent and every step are reviewed; deny stops the run,
   confirm asks the user (a missing answer is "no").
6. Preview mode stops here. Execution acts step by step through accessibility
   (AT-SPI) where possible, X11 input otherwise, and the local vision model
   only when an element cannot be found any other way.

Cancellation (Stop button, Ctrl+Shift+Esc, `skydive-local stop`) is checked
before every step and inside long steps (typing, scrolling, waiting, model calls).
"""

from __future__ import annotations

import copy
import sys
import json
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Protocol

from . import a11y, intents, knowledge, safety, voicefix
from .apps import App, AppIndex
from .config import STATE_DIR, Config
from .llm import Cancelled, LLMError, Ollama
from .planner import Planner
from .steps import PlanError, Step
from .textnorm import detect_language, key_form, normalize
from .vision import Vision
from .x11 import X11, Window, X11Error


class UI(Protocol):
    def state(self, name: str, detail: str = "") -> None: ...
    def log(self, text: str) -> None: ...
    def plan(self, steps: list[Step], source: str, reply: str) -> None: ...
    def step(self, index: int, status: str, message: str = "") -> None: ...
    def confirm(self, question: str, details: list[str], timeout_s: int) -> bool: ...
    def answer(self, text: str) -> None: ...


class ConsoleUI:
    """Terminal UI for the CLI: confirmation prompts read from stdin."""

    def __init__(self, assume_no: bool = False, quiet: bool = False):
        self.assume_no = assume_no
        self.quiet = quiet

    def state(self, name, detail=""):
        if not self.quiet:
            print(f"[{name}] {detail}".rstrip(), flush=True)

    def log(self, text):
        if not self.quiet:
            print("  " + text, flush=True)

    def plan(self, steps, source, reply):
        print(f"Plan ({source}):" + (f" {reply}" if reply else ""))
        for i, s in enumerate(steps, 1):
            print(f"  {i}. {s.describe()}" + (f"   ⚠ {s.note}" if s.note else ""))

    def step(self, index, status, message=""):
        if not self.quiet:
            print(f"  step {index + 1}: {status} {message}".rstrip(), flush=True)

    def confirm(self, question, details, timeout_s):
        print("\n" + question)
        for d in details:
            print("  - " + d)
        if self.assume_no:
            print("(no answer: not confirmed)")
            return False
        try:
            return input("Type 'yes' to continue: ").strip().lower() in ("yes", "y", "نعم", "اه", "آه", "ايوه")
        except EOFError:
            return False

    def answer(self, text):
        print("\n" + text)


@dataclass
class RunResult:
    ok: bool
    command: str
    mode: str
    source: str = ""  # rules | planner | dictation
    heard_as: str = ""  # a spoken command repaired to this text
    understood_by: str = ""  # repair | memory | jordanian, when heard_as is set
    from_voice: bool = False
    steps: list[Step] = field(default_factory=list)
    message: str = ""
    cancelled: bool = False
    timings: dict = field(default_factory=dict)
    done_steps: int = 0

    def to_dict(self) -> dict:
        return {"ok": self.ok, "command": self.command, "mode": self.mode, "source": self.source, "heard_as": self.heard_as,
                "understood_by": self.understood_by, "from_voice": self.from_voice, "steps": [s.to_dict() for s in self.steps], "message": self.message, "cancelled": self.cancelled,
                "timings_ms": {k: round(v, 1) for k, v in self.timings.items()}, "done_steps": self.done_steps}


_BROWSER_CLASS = re.compile(r"chrom|firefox|brave|vivaldi|opera|edge|epiphany|librewolf|navigator", re.I)


def _is_browser(w: Window) -> bool:
    return bool(_BROWSER_CLASS.search(w.wm_class or ""))


def _is_browser_name(name: str) -> bool:
    return bool(re.search(r"chrom|firefox|كروم|فايرفوكس|browser|متصفح|brave", name or "", re.I))


def _page_title(window_title: str) -> str:
    """'Video - YouTube - Google Chrome' -> 'Video - YouTube'."""
    return re.sub(r"\s+[-—–]\s+(?:Google Chrome|Chromium|Mozilla Firefox|Firefox|Brave|Vivaldi|Opera|Microsoft Edge)$", "",
                  window_title or "").strip()


def _title_matches(title: str, target: str) -> bool:
    from .intents import SITES

    t = key_form(title)
    names = {target}
    for name, (_url, aliases) in SITES.items():
        if target == name or key_form(target) in {key_form(a) for a in aliases}:
            names |= {name, *aliases}
    return any(key_form(n) and key_form(n) in t for n in names)


class StepFailed(RuntimeError):
    pass


class Engine:
    def __init__(self, cfg: Config, ui: UI, *, display: str | None = None, own_pid: int | None = None):
        self.cfg = cfg
        self.ui = ui
        self.own_pid = own_pid or os.getpid()
        self.cancel_event = threading.Event()
        self.busy = threading.Lock()
        self.x11 = X11(display)
        self.apps = AppIndex()
        m = cfg.models
        self.ollama = Ollama(m.ollama_url)
        self.planner = Planner(self.ollama, m.planner, num_ctx=m.planner_num_ctx, num_predict=m.planner_num_predict,
                               keep_alive=m.planner_keep_alive)
        self.vision = Vision(self.ollama, m.vision, max_edge=m.vision_max_edge, num_ctx=m.vision_num_ctx,
                             keep_alive=m.vision_keep_alive, num_gpu=None if m.vision_num_gpu < 0 else m.vision_num_gpu)
        from .ocr import ScreenOCR

        self.ocr = ScreenOCR()
        self.knowledge = knowledge.default()
        self.target: Window | None = None

    # ------------------------------------------------------------ control
    def cancel(self) -> None:
        self.cancel_event.set()
        self.ollama.cancel()

    def _check(self) -> None:
        if self.cancel_event.is_set():
            raise Cancelled()

    def warm(self) -> float:
        t0 = time.perf_counter()
        self.planner.warm()
        return (time.perf_counter() - t0) * 1000

    # ------------------------------------------------------------ windows
    def user_windows(self) -> list[Window]:
        return [w for w in self.x11.windows() if w.pid != self.own_pid]

    def _app_windows(self, app: App) -> list[Window]:
        keys = {key_form(app.id.removesuffix(".desktop").split(".")[-1]), key_form(app.name)}
        info = app.info
        wmc = info.get_startup_wm_class() if info else None
        if wmc:
            keys.add(key_form(wmc))
        exe = (info.get_executable() or "") if info else ""
        if exe:
            keys.add(key_form(os.path.basename(exe.split()[0])))
        keys = {k for k in keys if len(k) >= 3}
        out = []
        for w in self.user_windows():
            cls = key_form(w.wm_class.replace(".", " "))
            if any(k in cls or cls in k for k in keys if cls):
                out.append(w)
        return out

    def _match_windows(self, name: str) -> list[Window]:
        q = key_form(name)
        if not q:
            return []
        scored = []
        for w in self.user_windows():
            title, cls = key_form(w.title), key_form(w.wm_class.replace(".", " "))
            if q == cls or q in cls.split():
                scored.append((3, w))
            elif q in cls:
                scored.append((2, w))
            elif q in title:
                scored.append((1, w))
        scored.sort(key=lambda t: -t[0])
        return [w for _, w in scored]

    # ------------------------------------------------------------ main entry
    def run(self, command: str, *, execute: bool, target_wid: int | None = None, from_voice: bool = False,
            dictation: bool = False, language: str = "auto", confirm_model_plans: bool = False) -> RunResult:
        if not self.busy.acquire(blocking=False):
            return RunResult(False, command, "execute" if execute else "preview", message="Already working on a command.")
        try:
            self.cancel_event.clear()
            self.confirm_model_plans = confirm_model_plans
            return self._run(command.strip(), execute, target_wid, from_voice, dictation, language)
        finally:
            try:
                self.x11.release_modifiers()
            except Exception:
                pass
            self.busy.release()

    def _run(self, command, execute, target_wid, from_voice, dictation, language) -> RunResult:
        mode = "execute" if execute else "preview"
        res = RunResult(False, command, mode)
        res.from_voice = bool(from_voice)
        t0 = time.perf_counter()
        lang = language if language in ("ar", "en") else ("ar" if detect_language(command) in ("ar", "mixed") else "en")
        try:
            if not command:
                raise PlanError("Nothing to do: the command is empty.")
            if not dictation and intents.is_stop(command):
                res.cancelled, res.message = True, "Stopped."
                self.ui.state("cancelled", res.message)
                return res
            self.target = self.x11.window(target_wid) if target_wid else None

            # ---- understand
            self.ui.state("planning", "Understanding the command…")
            t1 = time.perf_counter()
            reply = ""
            if dictation:
                steps, res.source = [Step("type", text=command, source="dictation")], "dictation"
            else:
                repaired = None
                if from_voice:
                    # What this user taught or corrected before wins over everything else.
                    steps, repaired = self._known(command, personal_only=True)
                    if steps is None:
                        # Small speech models often mishear one word of a short command ("سكّر الشباكة",
                        # "Twitch to…"): snap it to the closed command vocabulary when that is unambiguous.
                        steps, repaired = voicefix.understand(command, resolvable=self._resolvable)
                    if repaired is not None and steps is None and intents.is_stop(repaired.text):
                        res.cancelled, res.message = True, "Stopped."
                        self.ui.state("cancelled", res.message)
                        return res
                    if steps is not None and not self._resolvable(steps):
                        # The rules read it as "open <name>", but nothing here has that name and no
                        # close command fits ("افتح لعب التابل فيها صورة"): let the planner try.
                        steps, repaired = None, None
                else:
                    steps = intents.parse(command, from_voice=from_voice)
                if steps is None and repaired is None:
                    # A Jordanian way of saying a known command ("زيدلي تاب", "وطّيلي شوي").
                    steps, repaired = self._known(command, personal_only=False, typed=not from_voice)
                    if repaired is not None and steps is None:  # a taught/known "stop"
                        res.cancelled, res.message = True, "Stopped."
                        self.ui.state("cancelled", res.message)
                        return res
                res.source = "rules"
                if repaired is not None:
                    res.heard_as = repaired.text
                    res.understood_by = repaired.source
                    reply = f"Understood as / فهمتها: “{repaired.text}”"
                res.timings["rules_ms"] = (time.perf_counter() - t1) * 1000
                if steps is None:
                    res.source = "planner"
                    self.ui.state("planning", f"Asking the local model ({self.planner.model})…")
                    t2 = time.perf_counter()
                    wins = self.user_windows()
                    controls = []
                    if self.target is not None:
                        try:
                            controls = a11y.visible_names(self.target.pid)
                        except Exception:
                            controls = []
                    try:
                        examples = [knowledge.example_line(say, st) for say, st in self.knowledge.examples(command)]
                    except Exception:
                        examples = []
                    steps, reply = self.planner.plan(command, windows=[w.title for w in wins][-10:],
                                                     active=self.target.title if self.target else "",
                                                     controls=controls, examples=examples, cancel=self.cancel_event)
                    res.timings["planner_ms"] = (time.perf_counter() - t2) * 1000
                    _ground_clicks(steps, command, controls)
                    if self.planner.last:
                        res.timings["planner_load_ms"] = self.planner.last.load_ms
            self._check()
            self._resolve(steps)
            res.steps = steps
            res.timings["understand_ms"] = (time.perf_counter() - t1) * 1000

            # ---- safety
            intent = safety.review_command(command) if not dictation else safety.Verdict("allow")
            reasons = [intent.reason] if intent.action == "confirm" else []
            for s in steps:
                win_cls, win_title = self._expected_window(steps, s)
                v = safety.review_step(s, window_class=win_cls, window_title=win_title)
                if v.action == "deny":
                    raise PlanError(v.reason)
                if v.action == "confirm":
                    s.note = v.reason
                    reasons.append(f"{s.describe()}: {v.reason}")
            # A small model's free-text reply can claim things it did not do: show the steps only.
            self.ui.plan(steps, res.source, reply if res.heard_as else "")
            if not execute:
                res.ok = True
                res.message = "Preview only: nothing was done." + (" Running it will ask for confirmation." if reasons else "")
                self.ui.state("previewed", res.message)
                return res

            # ---- confirm, then act
            if res.source == "planner" and getattr(self, "confirm_model_plans", False):
                # Hands-free: speech the rules did not recognise may just be conversation. Only a
                # spoken/clicked "yes" turns the model's interpretation into actions.
                reasons.insert(0, "I'm not sure this was meant for me. I understood: "
                               + "; ".join(s.describe() for s in steps)
                               + " / لست متأكداً أنك تكلمني. هل أنفّذ؟ قل «نعم، نفّذ» أو «لا».")
            asked_guess = False
            if res.heard_as and getattr(self, "confirm_model_plans", False) and (
                    repaired.score < 0.85 or not voicefix.harmless(steps)):
                # Hands-free acting on a corrected guess: only harmless, close matches run without a yes.
                reasons.insert(0, f"I heard “{command}” and understood “{repaired.text}”. "
                               f"/ سمعت «{command}» وفهمت «{repaired.text}». هل أنفّذ؟")
                asked_guess = True
            if reasons:
                self.ui.state("confirming", "Waiting for your confirmation…")
                if not self.ui.confirm("This command needs your confirmation before it runs:", reasons,
                                       self.cfg.behavior.confirm_timeout_s):
                    res.cancelled, res.message = True, "Not confirmed: nothing was done."
                    self.ui.state("cancelled", res.message)
                    return res
                if asked_guess and repaired.source != "memory":
                    # The user said yes to "I understood …": next time, no need to guess.
                    self.remember(command, repaired.text, how="confirmed")
            self._check()
            t3 = time.perf_counter()
            for i, s in enumerate(steps):
                self._check()
                self.ui.state("executing", f"Step {i + 1}/{len(steps)}: {s.describe()}")
                self.ui.step(i, "running")
                ts = time.perf_counter()
                msg = self._do(s, lang)
                res.timings[f"step{i + 1}_{s.kind}_ms"] = (time.perf_counter() - ts) * 1000
                res.done_steps = i + 1
                self.ui.step(i, "done", msg or "")
            res.timings["execute_ms"] = (time.perf_counter() - t3) * 1000
            res.ok = True
            res.message = "Done."
            self.ui.state("done", res.message)
        except Cancelled:
            res.cancelled, res.message = True, "Cancelled."
            self.ui.state("cancelled", "Cancelled" + (f" after {res.done_steps} step(s)." if res.done_steps else "."))
        except (PlanError, StepFailed, LLMError, X11Error, PermissionError) as e:
            res.message = str(e)
            if res.steps and res.done_steps < len(res.steps) and execute and isinstance(e, (StepFailed, PermissionError)):
                self.ui.step(res.done_steps, "failed", str(e))
            self.ui.state("error", str(e))
        except Exception as e:  # keep the UI alive and say what broke
            res.message = f"Unexpected error: {type(e).__name__}: {e}"
            self.ui.state("error", res.message)
        finally:
            res.timings["total_ms"] = (time.perf_counter() - t0) * 1000
            self._log_run(res)
        return res

    def _own_rects(self) -> list[tuple[int, int, int, int]]:
        return [(w.x, w.y, w.w, w.h) for w in self.x11.windows() if w.pid == self.own_pid and not w.minimized]

    def _outside(self, w: Window) -> list[tuple[int, int, int, int]]:
        """Rectangles covering everything except window w (blacked out for the vision model:
        other windows are distractors and untrusted content the step is not about)."""
        sw, sh = self.x11.screen_size()
        x0, y0 = max(0, w.x), max(0, w.y)
        x1, y1 = min(sw, w.x + w.w), min(sh, w.y + w.h)
        return [r for r in ((0, 0, sw, y0), (0, y1, sw, sh - y1), (0, y0, x0, y1 - y0), (x1, y0, sw - x1, y1 - y0))
                if r[2] > 0 and r[3] > 0]

    # ------------------------------------------------------------ knowledge
    def _known(self, command: str, *, personal_only: bool, typed: bool = False):
        """(steps, Repair) for a phrase this user taught/corrected (`personal_only`) or a known
        Jordanian phrasing; (None, Repair) for a known way of saying "stop"; else (None, None).
        Typed text needs a closer match than speech: it was not misheard."""
        try:
            if personal_only:
                hit = self.knowledge.recall(command)
            else:
                hit = self.knowledge.recall(command, min_score=0.95 if typed else 0.9) or \
                    self.knowledge.lookup(command, min_score=0.9 if typed else 0.8)
        except Exception:
            return None, None
        if hit is None:
            return None, None
        rep = voicefix.Repair(hit.entry.means, hit.score, whole_phrase=True, source=hit.entry.source)
        if intents.is_stop(hit.entry.means):
            return None, rep
        steps = intents.parse(hit.entry.means, from_voice=True)
        if steps is None or not self._resolvable(steps):
            return None, None
        return steps, rep

    def remember(self, heard: str, meant: str, how: str = "") -> bool:
        """Learn "when I say `heard` I mean `meant`" (meant must be a command the rules understand)."""
        try:
            return self.knowledge.remember(heard, meant, how=how)
        except OSError:
            return False

    def learn_edit(self, heard: str, edited: str) -> bool:
        """The user corrected a transcript before running it. Learn heard → edited only when what was
        heard was not plainly understood (a mishearing); if the rules understood it as it was, the
        user changed their mind rather than corrected the speech model."""
        if not heard.strip() or not edited.strip() or heard.strip() == edited.strip():
            return False
        known, _ = self._known(heard, personal_only=True)
        if known is None:
            steps, repaired = voicefix.understand(heard, resolvable=self._resolvable)
            if steps is not None and repaired is None and self._resolvable(steps):
                return False
        return self.remember(heard, edited, how="edit")

    # ------------------------------------------------------------ resolution
    def _resolvable(self, steps: list[Step]) -> bool:
        """Do the steps name things that exist here (apps, windows, folders)?"""
        try:
            self._resolve(copy.deepcopy(steps))
            return True
        except PlanError:
            return False

    def _resolve(self, steps: list[Step]) -> None:
        for s in steps:
            if s.kind == "open_app":
                app, _ = self.apps.resolve(s.target)
                if app is None and not s.extra.get("fallback_url"):
                    site = intents._site(normalize(s.target))  # the model said "open_app youtube"
                    if site:
                        s.extra["fallback_url"] = site[1]
                if app is None and s.extra.get("fallback_url"):
                    s.kind, s.text = "open_url", s.extra["fallback_url"]
                    continue
                if app is None:
                    raise PlanError(f"No installed application matches “{s.target}”.")
                s.extra["app_id"], s.extra["app_name"] = app.id, app.name
            elif s.kind == "switch_window":
                wins = self._match_windows(s.target)
                if wins:
                    s.extra["wid"] = wins[-1].wid
                    s.extra["window"] = wins[-1].label()
                    continue
                app, _ = self.apps.resolve(s.target)
                if app is None and s.extra.get("fallback_url"):
                    s.kind, s.text = "open_url", s.extra["fallback_url"]
                    continue
                if app is None:
                    raise PlanError(f"No open window or installed app matches “{s.target}”.")
                if self._app_windows(app):
                    s.extra["wid"] = self._app_windows(app)[-1].wid
                    s.extra["window"] = self._app_windows(app)[-1].label()
                else:
                    s.kind = "open_app"
                    s.extra["app_id"], s.extra["app_name"] = app.id, app.name
            elif s.kind == "close_window" and s.target:
                wins = self._match_windows(s.target)
                if not wins:
                    app, _ = self.apps.resolve(s.target)
                    wins = self._app_windows(app) if app else []
                if not wins:
                    raise PlanError(f"No open window matches “{s.target}”.")
                s.extra["wid"] = wins[-1].wid
                s.extra["window"] = wins[-1].label()
            elif s.kind == "open_path":
                from gi.repository import GLib

                special = {"downloads": GLib.UserDirectory.DIRECTORY_DOWNLOAD,
                           "documents": GLib.UserDirectory.DIRECTORY_DOCUMENTS,
                           "desktop": GLib.UserDirectory.DIRECTORY_DESKTOP,
                           "pictures": GLib.UserDirectory.DIRECTORY_PICTURES,
                           "music": GLib.UserDirectory.DIRECTORY_MUSIC,
                           "videos": GLib.UserDirectory.DIRECTORY_VIDEOS}
                if s.target == "home":
                    path = GLib.get_home_dir()
                elif s.target in special:
                    path = GLib.get_user_special_dir(special[s.target]) or ""
                else:
                    path = os.path.expanduser(s.target)
                if not path or not os.path.isdir(path):
                    raise PlanError(f"The folder “{s.target}” does not exist.")
                s.extra["path"] = path
            elif s.kind in ("switch_tab", "close_other_tabs"):
                if not any(_is_browser(w) for w in self.user_windows()) and not any(
                        p.kind in ("open_url", "search_web") or (p.kind in ("open_app", "switch_window") and
                                                                 _is_browser_name(p.target))
                        for p in steps[:steps.index(s)]):
                    raise PlanError("No browser window is open.")
            elif s.kind == "search_web":
                from urllib.parse import quote_plus

                s.extra["url"] = self.cfg.behavior.search_url + quote_plus(s.text)

    def _expected_window(self, steps: list[Step], step: Step) -> tuple[str, str]:
        """Window class/title a step will most likely act on (for the safety review)."""
        cls, title = (self.target.wm_class, self.target.title) if self.target else ("", "")
        for s in steps:
            if s is step:
                break
            if s.kind == "open_app":
                cls, title = s.extra.get("app_id", s.target), s.extra.get("app_name", "")
            elif s.kind == "switch_window" and s.extra.get("window"):
                cls, title = s.extra["window"], s.extra["window"]
            elif s.kind in ("open_url", "search_web"):
                cls, title = "browser", ""
            elif s.kind == "open_path":
                cls, title = "org.gnome.Nautilus", "files"
        return cls, title

    # ------------------------------------------------------------ browser tabs
    def _browser_window(self) -> Window:
        """The browser to work in: the target window if it is one, else the most recent browser."""
        if self.target is not None and _is_browser(self.target):
            w = self.target
        else:
            active = self.x11.window(self.x11.active_window() or 0)
            browsers = [b for b in self.user_windows() if _is_browser(b)]
            w = active if active is not None and _is_browser(active) else (browsers[-1] if browsers else None)
        if w is None:
            raise StepFailed("No browser window is open.")
        self.target = w
        self._focus_target()
        return w

    def _tab_title(self, wid: int) -> str:
        w = self.x11.window(wid)
        if w is None:
            raise StepFailed("The browser window has closed.")
        return _page_title(w.title)

    def _title_after(self, wid: int, combo: str, before: str, timeout: float = 0.8) -> str:
        """Press `combo` and wait (briefly) until the tab title changes."""
        self._check()
        self.x11.key_combo(combo)
        end = time.monotonic() + timeout
        title = before
        while time.monotonic() < end:
            time.sleep(0.05)
            title = self._tab_title(wid)
            if title != before:
                break
        return title

    def _go_to_tab(self, w: Window, target: str) -> str:
        """Cycle the tabs (Ctrl+PageDown) until one's title matches; stop after a full round."""
        start = self._tab_title(w.wid)
        if _title_matches(start, target):
            return start
        title = start
        for _ in range(60):
            title = self._title_after(w.wid, "ctrl+Page_Down", title)
            if _title_matches(title, target):
                return title
            if title == start:
                break
        raise StepFailed(f"No open tab matches “{target}”.")

    def _close_other_tabs(self, w: Window) -> str:
        """Close every tab but the current one: repeatedly look at the last tab (Ctrl+9) and the
        first (Ctrl+1) and close whichever is not the kept one. Stops when both ends are the kept
        tab, or when a tab refuses to close (e.g. a page asking "leave site?")."""
        keep = self._tab_title(w.wid)
        closed = 0
        for _ in range(100):
            title = self._title_after(w.wid, "ctrl+9", self._tab_title(w.wid), timeout=0.4)
            if title == keep:
                title = self._title_after(w.wid, "ctrl+1", title, timeout=0.4)
                if title == keep:
                    break
            after = self._title_after(w.wid, "ctrl+w", title, timeout=1.5)
            if after == title:
                raise StepFailed(f"Closed {closed} tab(s); the tab “{title}” did not close (it may be asking "
                                 "something). / سكّرت بعض التابات وواحد ما تسكّر.")
            closed += 1
        if self._tab_title(w.wid) != keep:  # end on the kept tab
            self._go_to_tab(w, keep)
        return f"Closed {closed} other tab(s); kept “{keep}”."

    # ------------------------------------------------------------ actions
    def _focus_target(self) -> Window:
        if self.target is None:
            wid = self.x11.active_window()
            w = self.x11.window(wid) if wid else None
            if w is None or w.pid == self.own_pid:
                raise StepFailed("No target window: choose one in “Act on”, or start with “open …” / “switch to …”.")
            self.target = w
        if self.x11.active_window() != self.target.wid:
            if not self.x11.activate(self.target.wid):
                fresh = self.x11.window(self.target.wid)
                if fresh is None:
                    raise StepFailed("The target window has closed.")
                raise StepFailed(f"Could not bring “{self.target.label()}” to the front.")
            time.sleep(0.12)
        return self.target

    def _wait_for_window(self, before: set[int], app: App, timeout: float = 12.0) -> Window | None:
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            self._check()
            new = [w for w in self.user_windows() if w.wid not in before]
            mine = {w.wid for w in self._app_windows(app)}
            for w in reversed(new):
                if w.wid in mine:
                    return w
            if new and time.monotonic() - start > 3.0:
                return new[-1]  # an app whose window class does not look like its name
            time.sleep(0.15)
        wins = self._app_windows(app)
        return wins[-1] if wins else None

    def _wait_until_ready(self, w: Window, timeout: float = 5.0) -> None:
        """A freshly mapped window can drop keystrokes until its toolkit has processed
        focus. Wait until the WM reports it active and the toolkit marks it ACTIVE
        (through accessibility); apps without accessibility get a fixed grace period."""
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            self._check()
            if self.x11.active_window() == w.wid:
                ready = a11y.has_active_frame(w.pid)
                if ready or (ready is None and time.monotonic() - start > 1.5):
                    break
            elif time.monotonic() - start > 1.0:
                self.x11.activate(w.wid)
            time.sleep(0.1)
        time.sleep(0.25)

    def _do(self, s: Step, lang: str) -> str:
        k = s.kind
        if k == "open_app":
            app = self.apps.by_id.get(s.extra.get("app_id", ""))
            if app is None:
                raise StepFailed(f"Application “{s.target}” is not installed.")
            existing = self._app_windows(app)
            if existing and not s.extra.get("new_window"):
                self.target = existing[-1]
                self._focus_target()
                return f"{app.name} was already open; switched to it."
            before = {w.wid for w in self.user_windows()}
            try:
                app.launch()
            except Exception as e:
                raise StepFailed(f"Could not start {app.name}: {e}") from e
            w = self._wait_for_window(before, app)
            if w is None:
                raise StepFailed(f"{app.name} did not open a window within 12 seconds.")
            self.target = w
            self._focus_target()
            self._wait_until_ready(w)
            return f"Opened {app.name}."
        if k == "switch_window":
            w = self.x11.window(s.extra["wid"])
            if w is None:
                raise StepFailed("That window has closed.")
            self.target = w
            self._focus_target()
            return f"Switched to {w.label()}."
        if k == "close_window":
            w = self.x11.window(s.extra["wid"]) if s.extra.get("wid") else self._focus_target()
            if w is None:
                raise StepFailed("That window has already closed.")
            self.x11.close(w.wid)
            if self.target and self.target.wid == w.wid:
                self.target = None
            return f"Asked {w.label()} to close."
        if k == "minimize_window":
            w = self._focus_target()
            self.x11.minimize(w.wid)
            return ""
        if k == "maximize_window":
            w = self._focus_target()
            self.x11.maximize(w.wid)
            return ""
        if k == "key":
            self._focus_target()
            self.x11.key_combo(s.keys)
            return ""
        if k == "switch_tab":
            w = self._browser_window()
            title = self._go_to_tab(w, s.target)
            return f"Switched to the tab “{title}”."
        if k == "close_other_tabs":
            w = self._browser_window()
            if s.target:
                self._go_to_tab(w, s.target)
            return self._close_other_tabs(w)
        if k == "scroll":
            w = self._focus_target()
            far = s.direction in ("top", "bottom")
            if far:
                try:
                    focused = a11y.focused_element(w.pid)
                except Exception:
                    focused = None
                if focused is not None and not a11y.is_editable(focused):
                    # Lists, pages and documents without a text caret: exact and instant.
                    self.x11.key_combo("ctrl+Home" if s.direction == "top" else "ctrl+End")
                    return ""
            fresh = self.x11.window(w.wid) or w
            px, py = self.x11.pointer()
            cx, cy = fresh.x + fresh.w // 2, fresh.y + int(fresh.h * 0.6)
            inside = fresh.x <= px < fresh.x + fresh.w and fresh.y <= py < fresh.y + fresh.h
            if not inside:
                self.x11.move(cx, cy)
                time.sleep(0.05)
            if far:  # a text field has the caret: scroll the view under the pointer instead
                self.x11.wheel("up" if s.direction == "top" else "down", 150, self.cancel_event, delay=0.004)
            else:
                self.x11.wheel(s.direction, s.amount or 5, self.cancel_event)
            if not inside:
                self.x11.move(px, py)
            return ""
        if k == "type":
            return self._type(s.text)
        if k == "click":
            return self._click(s)
        if k in ("open_url", "search_web", "open_path"):
            from gi.repository import Gio

            uri = s.text if k == "open_url" else s.extra.get("url") if k == "search_web" else \
                "file://" + s.extra["path"]
            before = {w.wid for w in self.user_windows()}
            ctx = Gio.AppLaunchContext()
            ctx.unsetenv("NO_AT_BRIDGE")
            try:
                Gio.AppInfo.launch_default_for_uri(uri, ctx)
            except Exception as e:
                raise StepFailed(f"Could not open {uri}: {e}") from e
            end = time.monotonic() + 6
            while time.monotonic() < end:
                self._check()
                new = [w for w in self.user_windows() if w.wid not in before]
                if new:
                    self.target = new[-1]
                    break
                active = self.x11.window(self.x11.active_window() or 0)
                if active and active.pid != self.own_pid and (not self.target or active.wid != self.target.wid):
                    self.target = active
                    break
                time.sleep(0.15)
            return f"Opened {uri}."
        if k == "volume":
            args = {"up": ["set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "10%+"],
                    "down": ["set-volume", "@DEFAULT_AUDIO_SINK@", "10%-"],
                    "mute": ["set-mute", "@DEFAULT_AUDIO_SINK@", "1"],
                    "unmute": ["set-mute", "@DEFAULT_AUDIO_SINK@", "0"]}[s.direction]
            r = subprocess.run(["wpctl", *args], capture_output=True, text=True, timeout=5)
            if r.returncode:
                raise StepFailed("Could not change the volume: " + (r.stderr.strip() or "wpctl failed"))
            return ""
        if k == "describe_screen":
            self.ui.state("looking", f"Looking at the screen with {self.vision.model}…")
            text, r = self.vision.describe(lang, cancel=self.cancel_event, mask=self._own_rects())
            self.ui.answer(text or "(The vision model returned nothing.)")
            return f"vision {r.total_ms / 1000:.1f} s"
        if k == "tell_time":
            self.ui.answer(_now_text(lang))
            return ""
        if k == "wait":
            end = time.monotonic() + s.amount / 1000
            while time.monotonic() < end:
                self._check()
                time.sleep(0.05)
            return ""
        raise StepFailed(f"Unknown step {k}.")

    def _type(self, text: str) -> str:
        w = self._focus_target()
        el = None
        try:
            el = a11y.focused_element(w.pid)
        except Exception:
            el = None
        if a11y.is_password(el):
            raise PermissionError("The focused field is a password field: the assistant never types into password fields.")
        how = self.cfg.behavior.typing
        if how in ("auto", "atspi") and el is not None and a11y.is_editable(el):
            if a11y.insert_text(el, text):
                return f"Typed {len(text)} characters (accessibility)."
            if how == "atspi":
                raise StepFailed("The focused field does not accept accessibility text input.")
        n = self.x11.type_text(text, self.cancel_event)
        self._check()
        if n < len(text):
            raise StepFailed(f"Typed only {n} of {len(text)} characters.")
        return f"Typed {n} characters (keystrokes)."

    def _click(self, s: Step) -> str:
        w = self._focus_target()
        els = []
        try:
            _t = time.monotonic()
            els = a11y.find_elements(w.pid, s.target)
            if os.environ.get("SKYDIVE_DEBUG"):
                print(f"[debug] find_elements pid={w.pid} {s.target!r} -> {[(e.name, round(e.score, 2)) for e in els]}"
                      f" in {time.monotonic() - _t:.2f}s; thread={threading.current_thread().name}", file=sys.stderr, flush=True)
        except Exception as e:
            if os.environ.get("SKYDIVE_DEBUG"):
                print(f"[debug] find_elements failed: {e!r}", file=sys.stderr, flush=True)
            els = []
        if els and els[0].score >= 0.7:
            el = els[0]
            v = safety.review_element(el.name, el.role)
            if v.action == "deny":
                raise PermissionError(v.reason)
            if v.action == "confirm" and not s.note and not self.ui.confirm(
                    "Confirm this click:", [v.reason], self.cfg.behavior.confirm_timeout_s):
                raise Cancelled()
            self._check()
            if s.button == "left" and a11y.do_default_action(el):
                time.sleep(0.15)  # toolkits run accessibility actions from an idle callback
                return f"Pressed “{el.name}” ({el.role}) through accessibility."
            if el.w > 0 and el.h > 0:
                self.x11.click(*el.center, s.button)
                return f"Clicked “{el.name}” at its position."
        found = self._click_by_ocr(s, w)
        if found:
            return found
        if not self.cfg.behavior.vision_fallback:
            raise StepFailed(f"Could not find “{s.target}” in {w.label()} through accessibility"
                             + (" or on-screen text." if self.cfg.behavior.ocr_fallback else "."))
        self.ui.state("looking", f"“{s.target}” is not exposed to accessibility; looking with {self.vision.model}…")
        loc = self.vision.locate(s.target, None, cancel=self.cancel_event,
                                 mask=self._own_rects() + self._outside(self.x11.window(w.wid) or w))
        self._check()
        if loc is None:
            raise StepFailed(f"Could not find “{s.target}” on the screen.")
        fresh = self.x11.window(w.wid) or w
        if not (fresh.x <= loc.x < fresh.x + fresh.w and fresh.y <= loc.y < fresh.y + fresh.h):
            raise StepFailed(f"The vision model pointed outside {w.label()}; not clicking.")
        under = None
        try:
            under = a11y.element_at(w.pid, loc.x, loc.y)
        except Exception:
            under = None
        name = under.name if under else loc.label
        v = safety.review_element(name, under.role if under else "")
        if v.action == "deny":
            raise PermissionError(v.reason)
        matches = under is not None and key_form(s.target) and key_form(s.target) in key_form(under.name or "")
        if v.action == "confirm" or not matches:
            reason = v.reason if v.action == "confirm" else (
                f"The vision model thinks “{s.target}” is at ({loc.x}, {loc.y})"
                + (f", where accessibility sees “{under.name}” ({under.role})." if under and under.name else "."))
            if not self.ui.confirm("Confirm a click found by the vision model:", [reason],
                                   self.cfg.behavior.confirm_timeout_s):
                raise Cancelled()
        self._check()
        self.x11.click(loc.x, loc.y, s.button)
        return f"Clicked at ({loc.x}, {loc.y}) found by vision in {loc.result.total_ms / 1000:.1f} s."

    def _click_by_ocr(self, s: Step, w: Window) -> str | None:
        """Find the label as text inside the target window (about a second, CPU) before the
        vision model (several seconds). Returns None when OCR is off or finds nothing usable."""
        if not self.cfg.behavior.ocr_fallback or not self.ocr.available():
            return None
        fresh = self.x11.window(w.wid) or w
        self.ui.state("looking", f"Reading the text in {w.label()} to find “{s.target}”…")
        try:
            matches = self.ocr.find(s.target, (fresh.x, fresh.y, fresh.w, fresh.h), mask=self._own_rects())
        except Exception as e:
            if os.environ.get("SKYDIVE_DEBUG"):
                print(f"[debug] OCR failed: {e!r}", file=sys.stderr, flush=True)
            return None
        self._check()
        if not matches or matches[0].score < 0.8:
            return None
        m = matches[0]
        if not (fresh.x <= m.x < fresh.x + fresh.w and fresh.y <= m.y < fresh.y + fresh.h):
            return None
        under = None
        try:
            under = a11y.element_at(w.pid, m.x, m.y)
        except Exception:
            under = None
        for name, role in ((m.text, ""), ((under.name or "", under.role) if under else ("", ""))):
            v = safety.review_element(name, role)
            if v.action == "deny":
                raise PermissionError(v.reason)
            if v.action == "confirm":
                break
        ambiguous = len(matches) > 1 and matches[1].score >= m.score - 0.05
        if v.action == "confirm" or ambiguous or m.score < 0.9:
            reason = v.reason if v.action == "confirm" else (
                f"“{s.target}” matched the on-screen text “{m.text}” at ({m.x}, {m.y})"
                + (f"; {len(matches)} places look similar." if ambiguous else "."))
            if not s.note and not self.ui.confirm("Confirm a click found by reading the screen:", [reason],
                                                  self.cfg.behavior.confirm_timeout_s):
                raise Cancelled()
        self._check()
        self.x11.click(m.x, m.y, s.button)
        return f"Clicked “{m.text}” found by reading the screen in {self.ocr.last_ms / 1000:.1f} s."

    # ------------------------------------------------------------ logging
    def _log_run(self, res: RunResult) -> None:
        if not self.cfg.behavior.log_runs:
            return
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            d = res.to_dict()
            d["time"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            for s in d["steps"]:  # keep typed text out of the log
                if "text" in s and s.get("kind") == "type":
                    s["text"] = f"<{len(s['text'])} chars>"
            d["command"] = d["command"][:200]
            with open(STATE_DIR / "runs.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(d, ensure_ascii=False) + "\n")
        except OSError:
            pass


Callback = Callable[..., None]

def _ground_clicks(steps: list[Step], command: str, controls: list[str]) -> None:
    """Small models sometimes pick the wrong control. If the command names exactly one
    visible control and the model chose another one the command does not mention, use it."""
    from .textnorm import normalize

    cmd = f" {normalize(command)} "
    named = [c for c in controls if normalize(c) and f" {normalize(c)} " in cmd]
    if len(named) != 1:
        return
    for s in steps:
        if s.kind == "click" and normalize(s.target) != normalize(named[0]) and f" {normalize(s.target)} " not in cmd:
            s.target = named[0]


_AR_DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
_AR_MONTHS = ["كانون الثاني", "شباط", "آذار", "نيسان", "أيار", "حزيران", "تموز", "آب", "أيلول", "تشرين الأول",
              "تشرين الثاني", "كانون الأول"]


def _now_text(lang: str) -> str:
    t = time.localtime()
    if lang == "ar":
        return (f"الساعة {t.tm_hour:02d}:{t.tm_min:02d}، يوم {_AR_DAYS[t.tm_wday]} "
                f"{t.tm_mday} {_AR_MONTHS[t.tm_mon - 1]} {t.tm_year}")
    return time.strftime("It is %H:%M on %A, %d %B %Y.", t)
