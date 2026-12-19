"""X11 desktop control with python-xlib: windows (EWMH), XTest keyboard/mouse,
Unicode typing, screenshots.

Typing: every character is sent through a spare ("scratch") keycode that is
temporarily mapped to that character's keysym in *all* groups and levels, so
the result does not depend on the active keyboard layout (an Arabic layout
active in group 2 cannot turn Latin text into Arabic or the reverse). The
original mapping is restored afterwards, also on cancellation.

Wayland: XTest only reaches XWayland windows there; this module refuses to
start on a Wayland session (see docs/linux-local/README.md).
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass

from Xlib import X, XK, Xatom, display, error, protocol
from Xlib.ext import xtest

MODIFIER_KEYSYMS = {"ctrl": "Control_L", "shift": "Shift_L", "alt": "Alt_L", "super": "Super_L"}
KEY_ALIASES = {
    "enter": "Return", "return": "Return", "esc": "Escape", "escape": "Escape", "tab": "Tab", "space": "space",
    "backspace": "BackSpace", "delete": "Delete", "del": "Delete", "pageup": "Prior", "pagedown": "Next",
    "up": "Up", "down": "Down", "left": "Left", "right": "Right", "home": "Home", "end": "End", "plus": "plus",
    "minus": "minus", "print": "Print", "insert": "Insert",
}


class X11Error(RuntimeError):
    pass


def session_problem() -> str | None:
    """Why desktop control cannot run in this session, or None."""
    if os.environ.get("XDG_SESSION_TYPE") == "wayland" or os.environ.get("WAYLAND_DISPLAY"):
        return ("This is a Wayland session. Desktop control here uses X11 (XTest) and would only reach "
                "XWayland windows. Log out and pick 'Ubuntu on Xorg' at the login screen.")
    if not os.environ.get("DISPLAY"):
        return "No X11 display (DISPLAY is not set)."
    return None


@dataclass
class Window:
    wid: int
    title: str
    wm_class: str
    pid: int
    x: int
    y: int
    w: int
    h: int
    minimized: bool = False

    def label(self) -> str:
        app = self.wm_class.split(".")[-1] if self.wm_class else "?"
        return f"{self.title} — {app}" if self.title else app


class X11:
    def __init__(self, display_name: str | None = None):
        problem = session_problem() if display_name is None else None
        if problem:
            raise X11Error(problem)
        try:
            self.d = display.Display(display_name)
        except Exception as e:  # Xlib raises several types here
            raise X11Error(f"Cannot open the X11 display: {e}") from e
        if not self.d.has_extension("XTEST"):
            raise X11Error("The X server has no XTEST extension, which desktop control needs.")
        self.root = self.d.screen().root
        self.lock = threading.RLock()
        self._atoms: dict[str, int] = {}
        self._scratch: list[int] | None = None
        self._restore: dict[int, list[int]] = {}

    # ------------------------------------------------------------ atoms/props
    def atom(self, name: str) -> int:
        if name not in self._atoms:
            self._atoms[name] = self.d.intern_atom(name)
        return self._atoms[name]

    def _prop(self, win, name: str, kind=X.AnyPropertyType):
        try:
            p = win.get_full_property(self.atom(name), kind)
        except error.XError:
            return None
        return p.value if p else None

    def wm_supports(self, name: str) -> bool:
        v = self._prop(self.root, "_NET_SUPPORTED", Xatom.ATOM)
        return bool(v is not None and self.atom(name) in list(v))

    # ------------------------------------------------------------ windows
    def _title(self, win) -> str:
        v = self._prop(win, "_NET_WM_NAME", self.atom("UTF8_STRING"))
        if v is None:
            v = self._prop(win, "WM_NAME")
        if isinstance(v, bytes):
            return v.decode("utf-8", "replace")
        return str(v or "")

    def window(self, wid: int) -> Window | None:
        with self.lock:
            win = self.d.create_resource_object("window", wid)
            try:
                cls = win.get_wm_class() or ("", "")
                geo = win.get_geometry()
                pos = win.translate_coords(self.root, 0, 0)
                pid = self._prop(win, "_NET_WM_PID", Xatom.CARDINAL)
                state = self._prop(win, "_NET_WM_STATE", Xatom.ATOM)
            except (error.XError, error.BadWindow, AttributeError):
                return None
            hidden = state is not None and self.atom("_NET_WM_STATE_HIDDEN") in list(state)
            return Window(wid, self._title(win), ".".join(c for c in cls if c), int(pid[0]) if pid is not None else 0,
                          -pos.x, -pos.y, geo.width, geo.height, hidden)

    def windows(self) -> list[Window]:
        """Normal application windows, most recently stacked last."""
        with self.lock:
            ids = self._prop(self.root, "_NET_CLIENT_LIST_STACKING", Xatom.WINDOW)
            if ids is None:
                ids = self._prop(self.root, "_NET_CLIENT_LIST", Xatom.WINDOW)
            if ids is None:  # no EWMH window manager (e.g. a bare test X server)
                ids = [c.id for c in self.root.query_tree().children
                       if c.get_attributes().map_state == X.IsViewable and c.get_wm_class()]
            out = []
            normal = self.atom("_NET_WM_WINDOW_TYPE_NORMAL")
            dialog = self.atom("_NET_WM_WINDOW_TYPE_DIALOG")
            for wid in ids:
                win = self.d.create_resource_object("window", wid)
                types = self._prop(win, "_NET_WM_WINDOW_TYPE", Xatom.ATOM)
                if types is not None and not ({normal, dialog} & set(types)):
                    continue
                w = self.window(wid)
                if w and (w.title or w.wm_class):
                    out.append(w)
            return out

    def active_window(self) -> int | None:
        with self.lock:
            v = self._prop(self.root, "_NET_ACTIVE_WINDOW", Xatom.WINDOW)
            if v is not None and len(v) and v[0]:
                return int(v[0])
            focus = self.d.get_input_focus().focus
            if isinstance(focus, int) or not hasattr(focus, "id") or focus.id in (X.NONE, X.PointerRoot, self.root.id):
                return None
            # The focus may be a child of the top-level client window.
            w = focus
            try:
                while True:
                    parent = w.query_tree().parent
                    if not parent or isinstance(parent, int) or parent.id == self.root.id:
                        return w.id
                    w = parent
            except error.XError:
                return focus.id

    def _client_message(self, wid: int, name: str, data: list[int]) -> None:
        win = self.d.create_resource_object("window", wid)
        ev = protocol.event.ClientMessage(window=win, client_type=self.atom(name), data=(32, (data + [0] * 5)[:5]))
        self.root.send_event(ev, event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
        self.d.flush()

    def activate(self, wid: int, timeout: float = 1.5) -> bool:
        with self.lock:
            if self.wm_supports("_NET_ACTIVE_WINDOW"):
                desk = self._prop(self.d.create_resource_object("window", wid), "_NET_WM_DESKTOP", Xatom.CARDINAL)
                if desk is not None and self.wm_supports("_NET_CURRENT_DESKTOP") and int(desk[0]) != 0xFFFFFFFF:
                    self._client_message(self.root.id, "_NET_CURRENT_DESKTOP", [int(desk[0]), X.CurrentTime])
                self._client_message(wid, "_NET_ACTIVE_WINDOW", [2, X.CurrentTime, 0])
            else:
                win = self.d.create_resource_object("window", wid)
                win.map()
                win.configure(stack_mode=X.Above)
                win.set_input_focus(X.RevertToParent, X.CurrentTime)
                self.d.flush()
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.active_window() == wid:
                return True
            time.sleep(0.03)
        return self.active_window() == wid

    def close(self, wid: int) -> None:
        with self.lock:
            if self.wm_supports("_NET_CLOSE_WINDOW"):
                self._client_message(wid, "_NET_CLOSE_WINDOW", [X.CurrentTime, 2])
            else:
                win = self.d.create_resource_object("window", wid)
                protos = win.get_wm_protocols() or []
                if self.atom("WM_DELETE_WINDOW") in protos:
                    ev = protocol.event.ClientMessage(window=win, client_type=self.atom("WM_PROTOCOLS"),
                                                      data=(32, [self.atom("WM_DELETE_WINDOW"), X.CurrentTime, 0, 0, 0]))
                    win.send_event(ev)
                    self.d.flush()
                else:
                    raise X11Error("This window cannot be closed politely.")

    def minimize(self, wid: int) -> None:
        with self.lock:
            self._client_message(wid, "WM_CHANGE_STATE", [3])  # IconicState

    def maximize(self, wid: int) -> None:
        with self.lock:
            self._client_message(wid, "_NET_WM_STATE", [1, self.atom("_NET_WM_STATE_MAXIMIZED_VERT"),
                                                        self.atom("_NET_WM_STATE_MAXIMIZED_HORZ"), 2])

    # ------------------------------------------------------------ pointer
    def pointer(self) -> tuple[int, int]:
        p = self.root.query_pointer()
        return p.root_x, p.root_y

    def move(self, x: int, y: int) -> None:
        with self.lock:
            xtest.fake_input(self.d, X.MotionNotify, x=int(x), y=int(y))
            self.d.sync()

    def click(self, x: int, y: int, button: str = "left") -> None:
        b = {"left": 1, "middle": 2, "right": 3, "double": 1}[button]
        with self.lock:
            self.move(x, y)
            time.sleep(0.03)
            for _ in range(2 if button == "double" else 1):
                xtest.fake_input(self.d, X.ButtonPress, b)
                self.d.sync()
                time.sleep(0.02)
                xtest.fake_input(self.d, X.ButtonRelease, b)
                self.d.sync()
                time.sleep(0.06)

    def wheel(self, direction: str, clicks: int, cancel: threading.Event | None = None, delay: float = 0.025) -> None:
        b = {"up": 4, "down": 5, "left": 6, "right": 7}[direction]
        with self.lock:
            for _ in range(max(1, clicks)):
                if cancel is not None and cancel.is_set():
                    return
                xtest.fake_input(self.d, X.ButtonPress, b)
                xtest.fake_input(self.d, X.ButtonRelease, b)
                self.d.sync()
                time.sleep(delay)

    # ------------------------------------------------------------ keyboard
    def _keycode_for_name(self, name: str) -> int:
        name = KEY_ALIASES.get(name.lower(), name) if name.lower() in KEY_ALIASES else name
        sym = XK.string_to_keysym(name)
        if sym == 0 and len(name) == 1:
            sym = XK.string_to_keysym(name.lower())
        if sym == 0:
            raise X11Error(f"Unknown key {name!r}.")
        code = self.d.keysym_to_keycode(sym)
        if not code:
            return self._map_scratch([sym])[0]
        return code

    def key_combo(self, combo: str) -> None:
        """'ctrl+shift+t', 'Return', 'alt+Left', 'super'."""
        parts = [p for p in combo.split("+") if p]
        mods = [MODIFIER_KEYSYMS[p.lower()] for p in parts if p.lower() in MODIFIER_KEYSYMS]
        keys = [p for p in parts if p.lower() not in MODIFIER_KEYSYMS]
        if len(keys) > 1:
            raise X11Error(f"Only one non-modifier key per shortcut: {combo!r}")
        with self.lock:
            try:
                codes = [self._keycode_for_name(m) for m in mods] + [self._keycode_for_name(k) for k in keys]
                for c in codes:
                    xtest.fake_input(self.d, X.KeyPress, c)
                    self.d.sync()
                    time.sleep(0.012)
                for c in reversed(codes):
                    xtest.fake_input(self.d, X.KeyRelease, c)
                    self.d.sync()
                    time.sleep(0.008)
            finally:
                self._restore_scratch()

    def release_modifiers(self) -> None:
        """Release every modifier, in case a cancelled run left one pressed."""
        with self.lock:
            for name in ("Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R", "Super_L", "Super_R"):
                code = self.d.keysym_to_keycode(XK.string_to_keysym(name))
                if code:
                    xtest.fake_input(self.d, X.KeyRelease, code)
            self.d.sync()

    def _free_keycodes(self) -> list[int]:
        if self._scratch is None:
            first = self.d.display.info.min_keycode
            count = self.d.display.info.max_keycode - first + 1
            mapping = self.d.get_keyboard_mapping(first, count)
            self._scratch = [first + i for i, syms in enumerate(mapping) if not any(syms)][-24:]
            if not self._scratch:
                # No unused keycode: borrow high F-keys that keyboards rarely have.
                self._scratch = [c for c in (self.d.keysym_to_keycode(XK.string_to_keysym(f"F{i}")) for i in range(24, 13, -1)) if c]
            if not self._scratch:
                raise X11Error("No spare keycode is available for typing Unicode text.")
        return self._scratch

    def _map_scratch(self, keysyms: list[int]) -> list[int]:
        codes = self._free_keycodes()[: len(keysyms)]
        per = self.d.get_keyboard_mapping(codes[0], 1)
        width = len(per[0]) if per else 4
        for code, sym in zip(codes, keysyms):
            if code not in self._restore:
                self._restore[code] = list(self.d.get_keyboard_mapping(code, 1)[0])
            self.d.change_keyboard_mapping(code, [[sym] * width])
        self.d.sync()
        time.sleep(0.03)  # let clients see MappingNotify before the key events
        return codes

    def _restore_scratch(self) -> None:
        if not self._restore:
            return
        for code, syms in self._restore.items():
            self.d.change_keyboard_mapping(code, [syms])
        self._restore.clear()
        self.d.sync()

    def type_text(self, text: str, cancel: threading.Event | None = None, char_delay: float = 0.008) -> int:
        """Type any Unicode text; returns how many characters were typed."""
        typed = 0
        with self.lock:
            try:
                free = len(self._free_keycodes())
                i = 0
                while i < len(text):
                    # Map a batch of distinct characters at once, then type them.
                    batch: list[str] = []
                    j = i
                    while j < len(text) and (text[j] in batch or len(batch) < free):
                        if text[j] not in batch and text[j] not in "\n\t":
                            batch.append(text[j])
                        j += 1
                    syms = [_char_keysym(c) for c in batch]
                    codes = dict(zip(batch, self._map_scratch(syms))) if batch else {}
                    for c in text[i:j]:
                        if cancel is not None and cancel.is_set():
                            return typed
                        code = codes.get(c) or self._keycode_for_name("Return" if c == "\n" else "Tab")
                        xtest.fake_input(self.d, X.KeyPress, code)
                        self.d.sync()
                        xtest.fake_input(self.d, X.KeyRelease, code)
                        self.d.sync()
                        typed += 1
                        time.sleep(char_delay)
                    # Clients turn keycodes into characters when they *read* the event, which
                    # can be well after we sent it (GNOME Shell, busy browsers). Keep the
                    # temporary mapping alive until they have, or characters are lost.
                    time.sleep(MAPPING_SETTLE_S)
                    self._restore_scratch()
                    i = j
            finally:
                self._restore_scratch()
        return typed

    # ------------------------------------------------------------ screen
    def screen_size(self) -> tuple[int, int]:
        s = self.d.screen()
        return s.width_in_pixels, s.height_in_pixels


MAPPING_SETTLE_S = 0.3


def _char_keysym(c: str) -> int:
    cp = ord(c)
    if 0x20 <= cp <= 0x7E or 0xA0 <= cp <= 0xFF:
        return cp  # Latin-1 keysyms equal their code points
    return 0x01000000 | cp


def screenshot(region: tuple[int, int, int, int] | None = None, max_edge: int = 1024,
               mask: list[tuple[int, int, int, int]] | None = None):
    """PIL image of the screen or (x, y, w, h), scaled down so the long edge <= max_edge.

    Returns (image, scale) where screen = image * scale."""
    import mss
    from PIL import Image

    with mss.mss() as sct:
        mon = sct.monitors[0]
        if region:
            x, y, w, h = region
            x0, y0 = max(x, mon["left"]), max(y, mon["top"])
            x1, y1 = min(x + w, mon["left"] + mon["width"]), min(y + h, mon["top"] + mon["height"])
            box = {"left": x0, "top": y0, "width": max(1, x1 - x0), "height": max(1, y1 - y0)}
        else:
            box = mon
        raw = sct.grab(box)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    if mask:  # black out rectangles (the assistant's own windows) before any model sees them
        from PIL import ImageDraw

        draw = ImageDraw.Draw(img)
        for mx, my, mw, mh in mask:
            draw.rectangle([mx - box["left"], my - box["top"], mx - box["left"] + mw, my - box["top"] + mh], fill=0)
    scale = max(img.width, img.height) / max_edge if max(img.width, img.height) > max_edge else 1.0
    if scale > 1.0:
        img = img.resize((round(img.width / scale), round(img.height / scale)), Image.LANCZOS)
    return img, scale, (box["left"], box["top"])
