"""Native Ubuntu (GTK 3) window for Open Skydive Linux Local."""

from __future__ import annotations

import os
import sys
import threading
import time
import traceback

os.environ.pop("NO_AT_BRIDGE", None)  # apps we launch must stay accessible

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from .config import Config  # noqa: E402
from .steps import Step  # noqa: E402
from .textnorm import has_arabic, normalize  # noqa: E402

APP_ID = "io.github.openskydive.LinuxLocal"

STATES = {
    "idle": ("Ready", "جاهز", "#5e5c64"),
    "listening": ("Listening…", "أستمع…", "#c01c28"),
    "transcribing": ("Transcribing…", "أحوّل الكلام لنص…", "#c64600"),
    "planning": ("Planning…", "أفهم الأمر…", "#1c71d8"),
    "looking": ("Looking at screen (~20–30 s)…", "أنظر للشاشة (~٢٠–٣٠ ث)…", "#1a5fb4"),
    "confirming": ("Confirm?", "تأكيد؟", "#e5a50a"),
    "executing": ("Executing…", "أنفّذ…", "#813d9c"),
    "previewed": ("Preview only", "معاينة فقط", "#26a269"),
    "done": ("Done", "تم", "#26a269"),
    "error": ("Problem", "مشكلة", "#a51d2d"),
    "cancelled": ("Stopped", "توقف", "#5e5c64"),
}

# Spoken answers to a confirmation. Arabic transcriptions of English words are included
# ("يس", "نو"), because a yes/no reply is transcribed as Arabic first (see _hf_capture).
_YES = {"yes", "yes do it", "yeah", "ok", "okay", "confirm", "do it", "نعم", "اه", "ايوه", "ايوا", "اكيد", "تمام",
        "ماشي", "اوكي", "اوك", "نفذ", "يلا", "اه نفذ", "نعم نفذ", "يس", "ياس", "يس دو ات"}
_NO = {"no", "nope", "no thanks", "no thank you", "dont", "don't", "cancel it", "لا", "لا لا", "لأ", "لا شكرا",
       "لا مشكور", "بلاش", "مش هلق", "الغيها", "لشكرا", "نو", "نو ثانكس"}
_STOPS = ("وقف", "توقف", "stop", "ستوب")
# Whisper often garbles the second word of a short reply ("نعم نفّذ" -> "نعم نفّأ"), so the first
# word decides. A "no" always wins; anything else is ignored (no action).
_YES_FIRST = {normalize(w) for w in ("نعم", "ايوه", "ايوا", "اه", "اكيد", "yes", "yeah", "يس")}
_NO_FIRST = {normalize(w) for w in ("لا", "لأ", "no", "nope", "نو", "بلاش")}


from .voicefix import similarity  # noqa: E402


def spoken_answer(text: str) -> bool | None:
    """True for a spoken yes, False for no, None if it is neither."""
    n = normalize(text)
    first = n.split()[0] if n else ""
    if n in _NO or first in _NO_FIRST:
        return False
    # A garbled "no" ("لا شكراً" heard as "لشكره") still means no. Only "no" is matched loosely:
    # a mishearing may cancel, but it can never become a yes.
    flat = n.replace(" ", "")
    if 2 <= len(flat) <= 12 and any(similarity(flat, w.replace(" ", "")) >= 0.8 for w in _NO if len(w) >= 3):
        return False
    if n in _YES or first in _YES_FIRST:
        return True
    return None
_YES = {normalize(w) for w in _YES}  # spoken answers to a confirmation while hands-free
_NO = {normalize(w) for w in _NO}

CSS = b"""
.state-pill { color: white; border-radius: 6px; padding: 6px 12px; font-weight: bold; font-size: 13pt; }
.command { font-family: "Noto Sans Arabic", "Noto Sans", sans-serif; font-size: 15pt; }
.answer { font-family: "Noto Sans Arabic", "Noto Sans", sans-serif; font-size: 13pt; }
.stop-button { background-image: none; background-color: #c01c28; color: white; font-weight: bold; font-size: 13pt; }
.stop-button:disabled { background-color: #e6b3b6; }
.talk-button { font-weight: bold; font-size: 13pt; }
.talk-active { background-image: none; background-color: #c01c28; color: white; }
.step-row { font-family: "Noto Sans Arabic", "Noto Sans", sans-serif; font-size: 12pt; padding: 2px 6px; }
.hint { color: #77767b; }
"""

EXAMPLES = ("Examples / أمثلة:  افتح الآلة الحاسبة · نزّل لتحت شوي · اكتب مرحبا كيفك · روح على الفايرفوكس · "
            "open the text editor then type hello · press ctrl+s · click OK · what's on my screen?")


class GtkUI:
    """Engine callbacks, marshalled onto the GTK main loop."""

    def __init__(self, win: "MainWindow"):
        self.win = win

    def state(self, name, detail=""):
        GLib.idle_add(self.win.set_state, name, detail)

    def log(self, text):
        GLib.idle_add(self.win.log, text)

    def plan(self, steps, source, reply):
        GLib.idle_add(self.win.show_plan, list(steps), source, reply)

    def step(self, index, status, message=""):
        GLib.idle_add(self.win.update_step, index, status, message)

    def answer(self, text):
        GLib.idle_add(self.win.show_answer, text)

    def confirm(self, question, details, timeout_s):
        done = threading.Event()
        result = {"ok": False}

        def ask():
            result["ok"] = False
            self.win.ask_confirm(question, details, timeout_s, lambda ok: (result.update(ok=ok), done.set()))
            return False

        GLib.idle_add(ask)
        done.wait(timeout_s + 5)
        return result["ok"] and not self.win.engine.cancel_event.is_set()


class MainWindow(Gtk.ApplicationWindow):
    def __init__(self, app: "Application"):
        super().__init__(application=app, title="Open Skydive · Local")
        self.app = app
        self.cfg = app.cfg
        self.set_default_size(720, 760)
        self.set_icon_name("open-skydive-linux-local")
        self.engine = None
        self.transcriber = None
        self._last_run, self._last_run_t = None, 0.0
        self._heard = ""  # the last push-to-talk transcript, to learn from the user's corrections
        self.teach_dialog = None
        self.recorder = None
        self.worker: threading.Thread | None = None
        self.execute_consent = False
        self.discard_speech = False
        self.hf_recorder = None  # hands-free listener (separate from push-to-talk)
        self.hf_gen = 0  # bumps when hands-free is switched off, so old listeners exit
        self.last_active_xid = 0
        self.step_rows: list[tuple[Gtk.Label, Gtk.Label]] = []
        self.confirm_dialog = None
        self.own_pid = os.getpid()

        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._build()
        self.connect("delete-event", self.on_close)
        self.connect("key-press-event", self.on_key)
        GLib.idle_add(self._start_backend)

    # ------------------------------------------------------------ layout
    def _build(self):
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=14)
        self.add(outer)

        head = Gtk.Box(spacing=10)
        title = Gtk.Label(xalign=0)
        title.set_markup("<span size='x-large' weight='bold'>Open Skydive · Local</span>\n"
                         "<span size='small'>Arabic / English desktop assistant — every model runs on this computer</span>")
        head.pack_start(title, True, True, 0)
        self.state_label = Gtk.Label(label="Starting…")
        self.state_label.set_line_wrap(True)
        self.state_label.set_max_width_chars(22)
        self.state_label.set_justify(Gtk.Justification.CENTER)
        self.state_label.get_style_context().add_class("state-pill")
        head.pack_end(self.state_label, False, False, 0)
        outer.pack_start(head, False, False, 0)

        mic = Gtk.Box(spacing=8)
        self.talk = Gtk.Button(label="🎤  Talk / تكلّم")
        self.talk.set_tooltip_text("Push to talk (Ctrl+Alt+Space anywhere). Recording stops after a pause, "
                                   "or press again.")
        self.talk.get_style_context().add_class("talk-button")
        self.talk.connect("clicked", lambda *_: self.toggle_talk())
        mic.pack_start(self.talk, False, False, 0)
        self.level = Gtk.LevelBar(min_value=0, max_value=1)
        self.level.set_size_request(120, -1)
        self.level.set_valign(Gtk.Align.CENTER)
        mic.pack_start(self.level, True, True, 0)
        mic.pack_start(Gtk.Label(label="Language / اللغة:"), False, False, 0)
        self.lang = Gtk.ComboBoxText()
        for key, label in (("auto", "Automatic / تلقائي"), ("ar", "العربية"), ("en", "English")):
            self.lang.append(key, label)
        self.lang.set_active_id(self.cfg.speech.language if self.cfg.speech.language in ("auto", "ar", "en") else "auto")
        mic.pack_start(self.lang, False, False, 0)
        outer.pack_start(mic, False, False, 0)

        self.command = Gtk.TextView()
        self.command.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.command.get_style_context().add_class("command")
        for side in ("top", "bottom", "left", "right"):
            getattr(self.command, f"set_{side}_margin")(8)
        self.command.get_accessible().set_name("Command")
        self.command.get_buffer().connect("changed", self._on_command_changed)
        sc = Gtk.ScrolledWindow()
        sc.set_min_content_height(80)
        sc.set_shadow_type(Gtk.ShadowType.IN)
        sc.add(self.command)
        outer.pack_start(sc, False, True, 0)
        hint = Gtk.Label(label=EXAMPLES, xalign=0)
        hint.set_line_wrap(True)
        hint.set_max_width_chars(80)
        hint.get_style_context().add_class("hint")
        outer.pack_start(hint, False, False, 0)

        opts = Gtk.Box(spacing=12)
        self.preview_radio = Gtk.RadioButton.new_with_label(None, "Preview (no changes)")
        self.execute_radio = Gtk.RadioButton.new_with_label_from_widget(self.preview_radio,
                                                                        "Execute (controls keyboard & mouse)")
        (self.execute_radio if self.cfg.behavior.default_mode == "execute" else self.preview_radio).set_active(True)
        self.execute_radio.connect("toggled", self._on_mode)
        opts.pack_start(self.preview_radio, False, False, 0)
        opts.pack_start(self.execute_radio, False, False, 0)
        self.dictation = Gtk.CheckButton(label="Dictation: type exactly what I say")
        opts.pack_end(self.dictation, False, False, 0)
        outer.pack_start(opts, False, False, 0)

        tgt = Gtk.Box(spacing=8)
        tgt.pack_start(Gtk.Label(label="Act on / الهدف:"), False, False, 0)
        self.target = Gtk.ComboBoxText()
        self.target.set_hexpand(True)

        tgt.pack_start(self.target, True, True, 0)
        self.auto_run = Gtk.CheckButton(label="Run right after speaking")
        self.auto_run.set_active(self.cfg.speech.run_after_voice)
        tgt.pack_start(self.auto_run, False, False, 0)
        outer.pack_start(tgt, False, False, 0)

        hf = Gtk.Box(spacing=8)
        self.hands_free = Gtk.CheckButton(label="Hands-free: always listen and do what I say / بدون أزرار: استمع دائماً ونفّذ")
        self.hands_free.set_tooltip_text(
            "Keeps the microphone open and executes each command you say, without pressing Talk or Run.\n"
            "Risky actions still ask first. Say “وقف” / “stop” to cancel the current action;\n"
            "STOP or Ctrl+Shift+Esc also turns hands-free off.")
        self.hands_free.connect("toggled", self._on_hands_free)
        hf.pack_start(self.hands_free, False, False, 0)
        self.ask_unsure = Gtk.CheckButton(label="Ask me first when unsure / اسألني إذا مش متأكد")
        self.ask_unsure.set_active(self.cfg.speech.hands_free_ask_unsure)
        self.ask_unsure.set_tooltip_text(
            "Hands-free only. On: speech that isn't a clearly recognised command (it may be conversation\n"
            "in the room) waits for a spoken “نعم، نفّذ” / “yes”. Off: it is carried out straight away.\n"
            "Sending, deleting, paying and passwords always ask, whatever this says.")
        self.ask_unsure.connect("toggled", self._on_ask_unsure)
        hf.pack_start(self.ask_unsure, False, False, 0)
        teach = Gtk.Button(label="📚 Teach / علّمني")
        teach.set_tooltip_text("Teach the assistant how you say things: “when I say … do …”.\n"
                               "It also learns when you fix a misheard command before pressing Run.")
        teach.connect("clicked", lambda *_: self.open_teach())
        hf.pack_end(teach, False, False, 0)
        outer.pack_start(hf, False, False, 0)

        btns = Gtk.Box(spacing=10)
        self.run_btn = Gtk.Button(label="▶  Run  (Ctrl+Enter)")
        self.run_btn.connect("clicked", lambda *_: self.run_command())
        btns.pack_start(self.run_btn, True, True, 0)
        self.stop_btn = Gtk.Button(label="■  STOP  (Ctrl+Shift+Esc)")
        self.stop_btn.get_style_context().add_class("stop-button")
        self.stop_btn.connect("clicked", lambda *_: self.stop())
        self.stop_btn.set_sensitive(False)
        btns.pack_start(self.stop_btn, True, True, 0)
        outer.pack_start(btns, False, False, 0)

        outer.pack_start(Gtk.Label(label="Plan / الخطوات", xalign=0), False, False, 0)
        self.plan_box = Gtk.ListBox()
        self.plan_box.set_selection_mode(Gtk.SelectionMode.NONE)
        ps = Gtk.ScrolledWindow()
        ps.set_min_content_height(120)
        ps.set_shadow_type(Gtk.ShadowType.IN)
        ps.add(self.plan_box)
        outer.pack_start(ps, True, True, 0)

        self.answer = Gtk.Label(xalign=0, selectable=True)
        self.answer.set_max_width_chars(70)
        self.answer.set_line_wrap(True)
        self.answer.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.answer.get_style_context().add_class("answer")
        outer.pack_start(self.answer, False, False, 0)

        exp = Gtk.Expander(label="Details and timings")
        self.logview = Gtk.TextView(editable=False, cursor_visible=False)
        self.logview.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        ls = Gtk.ScrolledWindow()
        ls.set_min_content_height(110)
        ls.add(self.logview)
        exp.add(ls)
        outer.pack_start(exp, False, False, 0)

        self.footer = Gtk.Label(xalign=0)
        self.footer.set_max_width_chars(80)
        self.footer.get_style_context().add_class("hint")
        self.footer.set_line_wrap(True)
        outer.pack_start(self.footer, False, False, 0)

    # ------------------------------------------------------------ backend start
    def _start_backend(self):
        from .engine import Engine
        from .x11 import X11Error

        try:
            self.engine = Engine(self.cfg, GtkUI(self), own_pid=self.own_pid)
        except X11Error as e:
            self.set_state("error", str(e))
            self.run_btn.set_sensitive(False)
            return False
        except Exception as e:
            self.set_state("error", f"Could not start: {e}")
            return False
        from .x11 import X11

        self.xw = X11()  # the window's own connection: never blocked by the engine's typing
        self._known_wids: tuple = ()
        self._poll_windows()
        GLib.timeout_add(600, self._poll_windows)
        self._start_hotkeys()
        self.set_state("idle", "Type or say a command. Preview shows the steps without doing anything.")
        self.footer.set_text(f"Planner: {self.cfg.models.planner} · Vision: {self.cfg.models.vision} · "
                             f"Speech: {self.cfg.speech.model} — loading…")
        threading.Thread(target=self._warm, daemon=True).start()
        return False

    def _warm(self):
        msgs = []
        if self.cfg.models.warm_on_start:
            for _ in range(30):  # the launcher may have just started the model server
                if self.engine.ollama.alive():
                    break
                time.sleep(0.5)
            try:
                ms = self.engine.warm()
                msgs.append(f"planner {self.cfg.models.planner} ready ({ms / 1000:.1f} s)")
            except Exception as e:
                msgs.append(f"planner not available: {e}")
        try:
            from .stt import load_transcriber

            self.transcriber = load_transcriber(self.cfg.speech.model, self.cfg.speech.engine,
                                                log=lambda m: GLib.idle_add(self.log, m),
                                                personal=self.cfg.speech.personal_model)
            where = getattr(self.transcriber, "device", "cpu")
            mine = " (trained on your voice)" if getattr(self.transcriber, "spec", "") == "fw:small-personal" else ""
            msgs.append(f"speech {self.cfg.speech.model}{mine} on {where.upper()} ready ({self.transcriber.load_ms / 1000:.1f} s)")
        except Exception as e:
            msgs.append(f"speech not available: {e}")
        if self.cfg.behavior.ocr_fallback and self.engine.ocr.available():
            try:
                self.engine.ocr.warm()
                msgs.append("screen text reader ready")
            except Exception as e:
                msgs.append(f"screen text reader not available: {e}")
        GLib.idle_add(self.footer.set_text, " · ".join(msgs) + f" · vision {self.cfg.models.vision} loads on demand"
                      " · Stop: Ctrl+Shift+Esc · Talk: Ctrl+Alt+Space")

    def _start_hotkeys(self):
        from .hotkeys import Hotkeys

        try:
            self.hotkeys = Hotkeys({self.cfg.hotkeys.stop: lambda: GLib.idle_add(self.stop),
                                    self.cfg.hotkeys.talk: lambda: GLib.idle_add(self.toggle_talk)})
            problems = self.hotkeys.start()
            if problems:
                self.log("Shortcut problem: " + "; ".join(problems) + " — use the Stop button instead.")
        except Exception as e:
            self.hotkeys = None
            self.log(f"Global shortcuts unavailable ({e}); use the Stop button.")

    # ------------------------------------------------------------ targets
    def _poll_windows(self):
        """Track the last window the user worked in, and keep the target list current."""
        try:
            wid = self.xw.active_window()
            if wid and wid != self.last_active_xid:
                w = self.xw.window(wid)
                if w is not None and w.pid != self.own_pid:
                    self.last_active_xid = wid
                    self.refresh_targets()
            wins = tuple(w.wid for w in self.xw.windows())
            if wins != self._known_wids:
                self._known_wids = wins
                self.refresh_targets()
        except Exception:
            pass
        return True

    def refresh_targets(self):
        if not hasattr(self, "xw") or self.target.props.popup_shown:
            return False
        active = self.target.get_active_id() or "auto"
        wins = [w for w in self.xw.windows() if w.pid != self.own_pid]
        last = next((w for w in wins if w.wid == self.last_active_xid), None)
        self.target.remove_all()
        self.target.append("auto", f"Window I used last: {last.title[:60]}" if last else "Window I used last")
        for w in reversed(wins):
            self.target.append(str(w.wid), w.label()[:90])
        if not self.target.set_active_id(active):
            self.target.set_active_id("auto")
        return False

    def target_xid(self) -> int | None:
        tid = self.target.get_active_id() or "auto"
        if tid == "auto":
            return self.last_active_xid or None
        return int(tid)

    # ------------------------------------------------------------ mode / consent
    def _on_mode(self, radio):
        if not radio.get_active() and self.hands_free.get_active():
            self.hands_free.set_active(False)  # hands-free always executes; Preview turns it off
        if not radio.get_active() or self.execute_consent:
            return
        # Non-blocking dialog: a nested d.run() would stall the accessibility bridge (and screen readers).
        d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.WARNING,
                              buttons=Gtk.ButtonsType.NONE, text="Allow Open Skydive to control this computer?")
        d.format_secondary_text(
            "Execute mode presses keys, types, clicks and scrolls in other windows, as you ask.\n\n"
            "• It asks first before anything that could send, delete, buy, pay or involve a password.\n"
            "• It never types into password fields.\n"
            "• Screenshots go only to the local vision model, and only when needed.\n"
            "• Stop it any time with the red STOP button or Ctrl+Shift+Esc.\n\n"
            "وضع التنفيذ يتحكم بلوحة المفاتيح والفأرة. يطلب تأكيدك قبل الإرسال أو الحذف أو الشراء، "
            "ويمكنك إيقافه فوراً بزر STOP أو Ctrl+Shift+Esc.")
        d.add_button("Keep preview only", Gtk.ResponseType.CANCEL)
        d.add_button("Allow for this session", Gtk.ResponseType.OK)
        d.set_default_response(Gtk.ResponseType.CANCEL)

        def answered(dialog, response):
            dialog.destroy()
            if response == Gtk.ResponseType.OK:
                self.execute_consent = True
                self.log("Execute mode allowed for this session.")
                if self.hands_free.get_active():
                    self._hf_start()
            else:
                self.preview_radio.set_active(True)
                if self.hands_free.get_active():
                    self.hands_free.set_active(False)

        d.connect("response", answered)
        d.show_all()

    # ------------------------------------------------------------ state display
    def set_state(self, name, detail=""):
        en, ar, color = STATES.get(name, (name, "", "#5e5c64"))
        self.state_label.set_text(f"{en} · {ar}" if ar else en)
        self.state_label.override_background_color(Gtk.StateFlags.NORMAL, _rgba(color))
        busy = name in ("listening", "transcribing", "planning", "looking", "confirming", "executing")
        self.stop_btn.set_sensitive(busy)
        self.run_btn.set_sensitive(not busy)
        self.talk.set_sensitive(name in ("idle", "previewed", "done", "error", "cancelled", "listening"))
        if detail:
            if name in ("error", "previewed", "done", "cancelled", "idle"):
                self.show_answer(detail, error=name == "error")
            self.log(f"[{name}] {detail}")
        return False

    def log(self, text):
        buf = self.logview.get_buffer()
        buf.insert(buf.get_end_iter(), time.strftime("%H:%M:%S ") + text + "\n")
        self.logview.scroll_to_iter(buf.get_end_iter(), 0, False, 0, 0)
        return False

    def show_answer(self, text, error=False):
        self.answer.set_xalign(1.0 if has_arabic(text) else 0.0)
        safe = GLib.markup_escape_text(text)
        self.answer.set_markup(f"<span foreground='#a51d2d'>{safe}</span>" if error else safe)
        return False

    def show_plan(self, steps: list[Step], source, reply):
        for child in self.plan_box.get_children():
            self.plan_box.remove(child)
        self.step_rows = []
        src = {"rules": "fast path (no model)", "planner": f"local model {self.cfg.models.planner}",
               "dictation": "dictation"}.get(source, source)
        if reply:
            heard = Gtk.Label(label=reply, xalign=0)
            heard.set_line_wrap(True)
            heard.get_style_context().add_class("dim-label")
            self.plan_box.add(heard)
        for i, s in enumerate(steps):
            row = Gtk.Box(spacing=8)
            icon = Gtk.Label(label="•")
            text = s.describe()
            if s.extra.get("app_name") and s.kind == "open_app":
                text += f"  → {s.extra['app_name']}"
            if s.extra.get("window"):
                text += f"  → {s.extra['window'][:50]}"
            lab = Gtk.Label(label=f"{i + 1}. {text}", xalign=0)
            lab.set_line_wrap(True)
            lab.get_style_context().add_class("step-row")
            row.pack_start(icon, False, False, 0)
            row.pack_start(lab, True, True, 0)
            if s.note:
                warn = Gtk.Label(label="⚠ asks first")
                warn.set_tooltip_text(s.note)
                row.pack_end(warn, False, False, 0)
            self.plan_box.add(row)
            self.step_rows.append((icon, lab))
        self.plan_box.show_all()
        self.log(f"plan from {src}: " + (f"[{reply}] " if reply else "") + " | ".join(s.describe() for s in steps))
        return False

    def update_step(self, index, status, message=""):
        if 0 <= index < len(self.step_rows):
            icon, lab = self.step_rows[index]
            icon.set_text({"running": "▶", "done": "✓", "failed": "✗"}.get(status, "•"))
            if message:
                self.log(f"step {index + 1} {status}: {message}")
        return False

    # ------------------------------------------------------------ confirmations
    def ask_confirm(self, question, details, timeout_s, reply):
        d = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
                              buttons=Gtk.ButtonsType.NONE, text=question)
        spoken = ("\nHands-free: say “yes” / «نعم، نفّذ» or “no” / «لا»." if self.hands_free.get_active() else "")
        d.format_secondary_text("\n".join("• " + x for x in details) + f"\n\n(No answer in {timeout_s} s means no.)"
                                + spoken)
        d.add_button("Cancel / إلغاء", Gtk.ResponseType.CANCEL)
        d.add_button("Yes, do it / نعم", Gtk.ResponseType.OK)
        d.set_default_response(Gtk.ResponseType.CANCEL)
        d.set_keep_above(True)
        answered = {"done": False}

        def finish(ok):
            if not answered["done"]:
                answered["done"] = True
                self.confirm_dialog = None
                d.destroy()
                reply(ok)

        d.connect("response", lambda _d, r: finish(r == Gtk.ResponseType.OK))
        GLib.timeout_add_seconds(timeout_s, lambda: (finish(False), False)[1])
        self.confirm_dialog = (d, finish)
        d.show_all()
        d.present_with_time(Gdk.CURRENT_TIME)

    # ------------------------------------------------------------ commands
    def command_text(self) -> str:
        b = self.command.get_buffer()
        return b.get_text(b.get_start_iter(), b.get_end_iter(), True).strip()

    def _on_command_changed(self, buf):
        # GTK lays out each paragraph by its first strong character (Arabic -> right-to-left);
        # explicit justification would be mirrored, so none is set here.
        pass

    def run_command(self, from_voice=False):
        if self.engine is None or (self.worker and self.worker.is_alive()):
            return
        text = self.command_text()
        # Holding Ctrl+Enter auto-repeats the key: a command that fails fast would start again on
        # every repeat (seen: the same command 8 times in 3 s). Ignore an identical restart within 1 s.
        now = time.monotonic()
        if text and self._last_run == (text, from_voice) and now - self._last_run_t < 1.0:
            return
        self._last_run, self._last_run_t = (text, from_voice), now
        heard, self._heard = self._heard, ""
        correction = None
        if heard and not from_voice and text and not self.dictation.get_active():
            if text == heard:
                from_voice = True  # the spoken transcript, reviewed and run unchanged
            else:
                correction = (heard, text)  # the user fixed what the speech model heard
        if not text:
            self.set_state("error", "Type or say a command first. / اكتب أو قل أمراً أولاً.")
            return
        execute = self.execute_radio.get_active()
        if execute and not self.execute_consent:
            self.preview_radio.set_active(True)
            return
        target = self.target_xid()
        dictation = self.dictation.get_active()
        lang = self.lang.get_active_id() or "auto"
        hands_free = self.hands_free.get_active()
        self.show_answer("")

        def work():
            try:
                if correction:
                    self._learn_edit(*correction)
                res = self.engine.run(text, execute=execute, target_wid=target, from_voice=from_voice,
                                      dictation=dictation, language=lang,
                                      confirm_model_plans=from_voice and hands_free and self.cfg.speech.hands_free_ask_unsure)
                GLib.idle_add(self.log, "timings: " + ", ".join(f"{k}={v:.0f}ms" for k, v in res.timings.items()))
            except Exception as e:
                GLib.idle_add(self.set_state, "error", f"{type(e).__name__}: {e}")
                traceback.print_exc()
            finally:
                if self.hands_free.get_active():
                    GLib.timeout_add(1200, self._hf_resume)  # leave "Done" visible for a moment

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def stop(self, keep_hands_free=False):
        if not keep_hands_free and self.hands_free.get_active():
            self.hands_free.set_active(False)
        self.discard_speech = True
        if self.recorder is not None:
            rec, self.recorder = self.recorder, None
            threading.Thread(target=rec.stop, daemon=True).start()
            self._talk_style(False)
        if self.engine is not None:
            self.engine.cancel()
        if self.confirm_dialog:
            self.confirm_dialog[1](False)
        self.set_state("cancelled", "Stopped by you. / تم الإيقاف.")
        return False

    # ------------------------------------------------------------ voice
    def _talk_style(self, active, hands_free=False):
        ctx = self.talk.get_style_context()
        (ctx.add_class if active else ctx.remove_class)("talk-active")
        if hands_free:
            self.talk.set_label("🎤  Always listening / أستمع دائماً")
        else:
            self.talk.set_label("⏹  Done talking / انتهيت" if active else "🎤  Talk / تكلّم")

    def toggle_talk(self):
        from .stt import Recorder, SpeechError

        if self.recorder is not None:  # second press: stop and transcribe
            self.recorder.done.set()
            return False
        if self.hands_free.get_active():
            self.set_state("listening", "Hands-free is on: just speak. / الاستماع شغّال: احكِ مباشرة.")
            return False
        if self.worker and self.worker.is_alive():
            return False
        if self.transcriber is None:
            self.set_state("error", "The speech model is still loading (or failed — see the footer).")
            return False
        self.discard_speech = False
        from .stt import EarlyTranscriber

        early = EarlyTranscriber(self.transcriber, self.lang.get_active_id() or "auto")
        rec = Recorder(auto_stop=self.cfg.speech.auto_stop, silence_ms=self.cfg.speech.silence_ms,
                       max_s=self.cfg.speech.max_seconds, on_pause=early.on_pause,
                       on_level=lambda db: GLib.idle_add(self.level.set_value, max(0.0, min(1.0, (db + 60) / 50))))
        try:
            rec.start()
        except SpeechError as e:
            self.set_state("error", str(e))
            return False
        self.recorder = rec
        self._talk_style(True)
        self.set_state("listening")
        threading.Thread(target=self._after_recording, args=(rec, early), daemon=True).start()
        return False

    def _after_recording(self, rec, early):
        from .stt import SpeechError

        rec.done.wait(self.cfg.speech.max_seconds + 5)
        try:
            pcm = rec.stop()
        except SpeechError as e:
            GLib.idle_add(self._speech_done, "", str(e), 0.0)
            return
        GLib.idle_add(self._talk_style, False)
        GLib.idle_add(self.level.set_value, 0.0)
        if self.discard_speech:
            return
        if not rec.heard:
            GLib.idle_add(self._speech_done, "", "I heard no speech. Check the microphone, then try again. "
                                                 "/ لم أسمع كلاماً.", 0.0)
            return
        GLib.idle_add(self.set_state, "transcribing")
        try:
            out = early.final(pcm, rec.voice_end)
        except Exception as e:
            GLib.idle_add(self._speech_done, "", f"Transcription failed: {e}", 0.0)
            return
        if self.discard_speech:
            return
        GLib.idle_add(self._speech_done, out.text, "" if out.text else "No words recognized. / لم أتعرّف على كلام.",
                      out.ms)

    def _speech_done(self, text, error, ms):
        self.recorder = None
        self._talk_style(False)
        if error:
            self.set_state("error", error)
            return False
        self.command.get_buffer().set_text(text)
        self._heard = text
        self.log(f"heard ({ms / 1000:.1f} s): {text}")
        if self.auto_run.get_active():
            self.run_command(from_voice=True)
        else:
            self.set_state("idle", "Check the recognized text (you can edit it), then press Run. "
                                   "/ راجع النص ثم اضغط Run.")
        return False

    # ------------------------------------------------------------ teaching
    def _learn_edit(self, heard, meant):
        if self.engine is not None and self.engine.learn_edit(heard, meant):
            GLib.idle_add(self.log, f"📚 Learned: when you say “{heard}” you mean “{meant}”. "
                                    "(Teach / علّمني lists and forgets what I learned.)")
            GLib.idle_add(self._refresh_teach)

    def open_teach(self):
        if self.engine is None:
            self.set_state("error", "Still starting up; try again in a moment.")
            return
        if self.teach_dialog is not None:
            self.teach_dialog.present()
            return
        d = Gtk.Dialog(title="Teach me / علّمني", transient_for=self, modal=False)
        d.set_default_size(560, 460)
        box = d.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)
        intro = Gtk.Label(xalign=0, wrap=True, label=(
            "When I hear the first phrase, I'll do the second. Write the second the plain way the assistant "
            "already understands (e.g. افتح الحاسبه, سكر الشباك, تاب جديد, new tab).\n"
            "لما أسمع الجملة الأولى، بنفّذ الثانية. اكتب الثانية بالطريقة العادية اللي بفهمها."))
        box.pack_start(intro, False, False, 0)
        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        say = Gtk.Entry(hexpand=True, placeholder_text="e.g. شغللي البرنامج تبع الأرقام")
        mean = Gtk.Entry(hexpand=True, placeholder_text="e.g. افتح الحاسبه")
        mic = Gtk.Button(label="🎤 Say it / قلها")
        mic.set_tooltip_text("Say the phrase: what the speech model hears is what gets stored, "
                             "so its usual mishearing of your voice is learned too.")
        grid.attach(Gtk.Label(label="When I say / لما أقول", xalign=0), 0, 0, 1, 1)
        grid.attach(say, 1, 0, 1, 1)
        grid.attach(mic, 2, 0, 1, 1)
        grid.attach(Gtk.Label(label="Do / نفّذ", xalign=0), 0, 1, 1, 1)
        grid.attach(mean, 1, 1, 2, 1)
        box.pack_start(grid, False, False, 0)
        status = Gtk.Label(xalign=0, wrap=True)
        add = Gtk.Button(label="➕ Learn this / تعلّمها")
        box.pack_start(add, False, False, 0)
        box.pack_start(status, False, False, 0)
        box.pack_start(Gtk.Label(label="What I learned / اللي تعلّمته", xalign=0), False, False, 0)
        listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        sw = Gtk.ScrolledWindow(vexpand=True)
        sw.add(listbox)
        box.pack_start(sw, True, True, 0)
        self._teach_widgets = (listbox, status)

        def learn(*_):
            a, b = say.get_text().strip(), mean.get_text().strip()
            if not a or not b:
                status.set_text("Fill in both. / عبّي الخانتين.")
            elif self.engine.remember(a, b, how="taught"):
                status.set_text(f"✓ Learned / تعلّمت: “{a}” → “{b}”")
                say.set_text("")
                mean.set_text("")
                self._refresh_teach()
            else:
                status.set_text("I don't understand the second one as a command. Write it the plain way "
                                "(افتح …, سكر الشباك, تاب جديد, open …) and try Preview first.\n"
                                "ما فهمت الجملة الثانية كأمر؛ اكتبها بالطريقة العادية.")

        def speak(*_):
            if self.transcriber is None:
                status.set_text("The speech model is still loading. / نموذج الكلام لسه بحمّل.")
                return
            if self.hands_free.get_active() or self.recorder is not None:
                status.set_text("Turn hands-free off first, or it would run the phrase. "
                                "/ طفّي وضع الاستماع الدائم أول.")
                return
            mic.set_sensitive(False)
            status.set_text("Listening… / بسمع…")
            threading.Thread(target=self._teach_listen, args=(say, status, mic), daemon=True).start()

        add.connect("clicked", learn)
        mean.connect("activate", learn)
        mic.connect("clicked", speak)

        def closed(*_):
            self.teach_dialog = None
            self._teach_widgets = None

        d.connect("destroy", closed)
        d.add_button("Close / إغلاق", Gtk.ResponseType.CLOSE)
        d.connect("response", lambda dlg, _r: dlg.destroy())
        self.teach_dialog = d
        self._refresh_teach()
        d.show_all()

    def _teach_listen(self, say_entry, status, mic):
        from .stt import Recorder, SpeechError

        text, err = "", ""
        try:
            rec = Recorder(auto_stop=True, silence_ms=self.cfg.speech.silence_ms, max_s=10.0,
                           target=self.cfg.speech.microphone)
            rec.start()
            rec.done.wait(15)
            pcm = rec.stop()
            if rec.heard:
                text = self.transcriber.transcribe(pcm, self.lang.get_active_id() or "auto").text
            if not text:
                err = "I heard nothing. Try again. / ما سمعت اشي."
        except (SpeechError, Exception) as e:  # noqa: BLE001 - shown to the user
            err = f"Microphone/speech error: {e}"

        def done():
            mic.set_sensitive(True)
            if text:
                say_entry.set_text(text)
                status.set_text(f"Heard / سمعت: “{text}”. Now write what it should do. / هسا اكتب شو بدك أنفّذ.")
            else:
                status.set_text(err)
            return False

        GLib.idle_add(done)

    def _refresh_teach(self):
        widgets = getattr(self, "_teach_widgets", None)
        if not widgets or self.engine is None:
            return False
        listbox, _status = widgets
        for child in listbox.get_children():
            listbox.remove(child)
        entries = list(reversed(self.engine.knowledge.memory))
        if not entries:
            listbox.add(Gtk.Label(label="Nothing yet. / لسه ولا اشي.", xalign=0))
        for e in entries[:200]:
            row = Gtk.Box(spacing=8)
            row.pack_start(Gtk.Label(label=f"“{e.say}”  →  “{e.means}”", xalign=0, wrap=True), True, True, 0)
            forget = Gtk.Button(label="✕")
            forget.set_tooltip_text("Forget this / انسَ هاي")
            forget.connect("clicked", lambda _b, heard=e.say: (self.engine.knowledge.forget(heard),
                                                               self._refresh_teach()))
            row.pack_end(forget, False, False, 0)
            listbox.add(row)
        listbox.show_all()
        return False

    # ------------------------------------------------------------ hands-free
    def _on_ask_unsure(self, box):
        self.cfg.speech.hands_free_ask_unsure = box.get_active()
        try:
            self.cfg.save()
        except OSError as e:
            self.log(f"Could not save the setting: {e}")
        self.log("Hands-free will " + ("ask before uncertain commands." if box.get_active()
                                       else "carry out uncertain commands without asking (risky ones still ask)."))

    def _on_hands_free(self, box):
        if box.get_active():
            if self.transcriber is None:
                self.set_state("error", "The speech model is still loading; try again in a few seconds.")
                box.set_active(False)
                return
            self.auto_run.set_active(True)
            if not self.execute_radio.get_active():
                self.execute_radio.set_active(True)  # asks for consent the first time
            if self.execute_consent:
                self._hf_start()
        else:
            self._hf_stop()

    def _hf_start(self):
        self.log("Hands-free on: listening continuously.")
        self._hf_resume()

    def _hf_stop(self):
        self.hf_gen += 1
        rec, self.hf_recorder = self.hf_recorder, None
        if rec is not None:
            threading.Thread(target=rec.stop, daemon=True).start()
        self._talk_style(False)
        self.level.set_value(0.0)
        self.log("Hands-free off.")
        if not (self.worker and self.worker.is_alive()):
            self.set_state("idle")

    def _hf_active(self) -> bool:
        return self.hands_free.get_active() and self.execute_consent

    def _hf_resume(self):
        """(Re)start the always-on listener. It keeps running while a command executes,
        so “stop” / “وقف” and spoken yes/no for confirmations work hands-free."""
        if not self._hf_active() or self.hf_recorder is not None or self.transcriber is None:
            return False
        from .stt import EarlyTranscriber, Recorder, SpeechError

        # Early pass only for commands: confirmation answers are transcribed in two languages.
        early = None if self.confirm_dialog else EarlyTranscriber(self.transcriber, self.lang.get_active_id() or "auto")
        rec = Recorder(auto_stop=True, silence_ms=self.cfg.speech.silence_ms, max_s=self.cfg.speech.max_seconds,
                       target=self.cfg.speech.microphone, no_speech_s=None, preroll_ms=500,
                       on_pause=early.on_pause if early else None,
                       on_level=lambda db: GLib.idle_add(self.level.set_value, max(0.0, min(1.0, (db + 60) / 50))))
        try:
            rec.start()
        except SpeechError as e:
            self.hands_free.set_active(False)
            self.set_state("error", str(e))
            return False
        self.hf_recorder = rec
        self._talk_style(True, hands_free=True)
        if not (self.worker and self.worker.is_alive()):
            self.set_state("listening", "Hands-free: say a command. / تكلّم بالأمر مباشرة.")
        threading.Thread(target=self._hf_capture, args=(rec, self.hf_gen, early), daemon=True).start()
        return False

    def _hf_capture(self, rec, gen, early=None):
        rec.done.wait()
        try:
            pcm = rec.stop()
        except Exception as e:  # microphone vanished
            GLib.idle_add(self._hf_heard, rec, gen, "", str(e))
            return
        if gen != self.hf_gen or not rec.heard:
            GLib.idle_add(self._hf_heard, rec, gen, "", "")
            return
        busy = bool(self.worker and self.worker.is_alive())
        if not busy:
            GLib.idle_add(self.set_state, "transcribing")
        try:
            if self.confirm_dialog:
                # A one-word reply is too short for language detection ("نعم" came out as "No.").
                # Try Arabic, then English, and keep whichever is a clear yes/no.
                text = ""
                for lang in ("ar", "en"):
                    t = self.transcriber.transcribe(pcm, lang).text
                    if spoken_answer(t) is not None or normalize(t) in {normalize(w) for w in _STOPS}:
                        text = t
                        break
                    text = text or t
            elif early is not None:
                text = early.final(pcm, rec.voice_end).text
            else:
                text = self.transcriber.transcribe(pcm, self.lang.get_active_id() or "auto").text
        except Exception as e:
            text = ""
            GLib.idle_add(self.log, f"Transcription failed: {e}")
        GLib.idle_add(self._hf_heard, rec, gen, text, "")

    def _hf_heard(self, rec, gen, text, error):
        if rec is self.hf_recorder:
            self.hf_recorder = None
        if gen != self.hf_gen or not self._hf_active():
            return False
        if error:
            self.hands_free.set_active(False)
            self.set_state("error", "Microphone problem: " + error)
            return False
        text = (text or "").strip()
        busy = bool(self.worker and self.worker.is_alive())
        if os.environ.get("SKYDIVE_DEBUG"):
            print(f"[debug] hands-free heard {text!r} busy={busy} confirm={bool(self.confirm_dialog)}", flush=True)
        cmd = self._hf_strip_wake(text) if text else None
        if text:
            self.log(f"heard (hands-free): {text}")
        if cmd is None or len(cmd.strip(" .،,!؟?")) < 2:
            if text and cmd is None:
                self.log("ignored: it did not start with the wake word.")
            if not busy:
                self.set_state("listening", "Hands-free: say a command. / تكلّم بالأمر مباشرة.")
            self._hf_resume()
            return False
        from .intents import is_stop
        from .textnorm import normalize

        n = normalize(cmd).strip()
        if is_stop(cmd):
            self.stop(keep_hands_free=True)
        elif self.confirm_dialog and spoken_answer(cmd) is not None:
            self.confirm_dialog[1](spoken_answer(cmd))
        elif busy or self.confirm_dialog:
            self.log("ignored while a command is running (say “stop” / “وقف” to cancel it).")
        else:
            self.command.get_buffer().set_text(cmd)
            self.run_command(from_voice=True)
        self._hf_resume()
        return False

    def _hf_strip_wake(self, text: str) -> str | None:
        """The command without the wake word; None if a wake word is set and was not said."""
        from .textnorm import normalize

        words = [w.strip() for w in self.cfg.speech.wake_word.split(",") if w.strip()]
        if not words:
            return text
        t = normalize(text)
        for w in words:
            nw = normalize(w)
            if t.startswith(nw):
                # drop as many original words as the wake word has
                return " ".join(text.split()[len(nw.split()):]).lstrip(" ,،.")
        return None

    # ------------------------------------------------------------ keys / close
    def on_key(self, _w, ev):
        ctrl = ev.state & Gdk.ModifierType.CONTROL_MASK
        if ctrl and ev.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.run_command()
            return True
        if ev.keyval == Gdk.KEY_Escape and self.stop_btn.get_sensitive():
            self.stop()
            return True
        return False

    def on_close(self, *_a):
        self._hf_stop()
        self.stop()
        if getattr(self, "hotkeys", None):
            self.hotkeys.close()
        return False


def _rgba(hex_color):
    c = Gdk.RGBA()
    c.parse(hex_color)
    return c


class Application(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.cfg = Config.load()
        self.win: MainWindow | None = None
        for name, fn in (("stop", lambda *_: self.win and self.win.stop()),
                         ("talk", lambda *_: self.win and self.win.toggle_talk()),
                         ("show", lambda *_: self.win and self.win.present()),
                         ("quit", lambda *_: self._quit())):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", fn)
            self.add_action(act)

    def _quit(self):
        if self.win is not None:
            self.win.on_close()
            self.win.destroy()
        self.quit()

    def do_activate(self):
        if self.win is None:
            self.win = MainWindow(self)
            self.win.show_all()
        self.win.present()


def main() -> int:
    from .x11 import session_problem

    problem = session_problem()
    if problem:
        print(problem, file=sys.stderr)
    # WM_CLASS = desktop file id, so the dock groups the window under the menu entry.
    GLib.set_prgname("open-skydive-linux-local")
    GLib.set_application_name("Open Skydive Local")
    Gtk.Window.set_default_icon_name("open-skydive-linux-local")
    return Application().run([sys.argv[0]])


if __name__ == "__main__":
    sys.exit(main())
