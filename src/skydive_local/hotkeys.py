"""Global keyboard shortcuts on X11 (XGrabKey on the root window).

Works whichever window has focus, including while the assistant is typing into
another app. Each shortcut is grabbed with every NumLock/CapsLock combination.
A shortcut another program already owns is reported, not silently ignored.
"""

from __future__ import annotations

import threading
from typing import Callable

from Xlib import X, XK, display, error

_MODS = {"ctrl": X.ControlMask, "shift": X.ShiftMask, "alt": X.Mod1Mask, "super": X.Mod4Mask}


def parse(combo: str) -> tuple[int, str]:
    parts = combo.split("+")
    mask = 0
    for p in parts[:-1]:
        mask |= _MODS[p.lower()]
    return mask, parts[-1]


class Hotkeys:
    def __init__(self, bindings: dict[str, Callable[[], None]], display_name: str | None = None):
        self.bindings = bindings
        self.d = display.Display(display_name)
        self.root = self.d.screen().root
        self.problems: list[str] = []
        self._keys: dict[tuple[int, int], Callable[[], None]] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> list[str]:
        num_lock = X.Mod2Mask
        ignore = [0, X.LockMask, num_lock, X.LockMask | num_lock]
        for combo, fn in self.bindings.items():
            mask, key = parse(combo)
            sym = XK.string_to_keysym(key)
            code = self.d.keysym_to_keycode(sym)
            if not code:
                self.problems.append(f"{combo}: no such key on this keyboard")
                continue
            failed = []

            def on_error(err, *_a, failed=failed):
                failed.append(err)

            for extra in ignore:
                self.root.grab_key(code, mask | extra, True, X.GrabModeAsync, X.GrabModeAsync, onerror=on_error)
            self.d.sync()
            if failed:
                self.problems.append(f"{combo}: already used by another program")
                continue
            self._keys[(code, mask)] = fn
        self._thread = threading.Thread(target=self._loop, daemon=True, name="hotkeys")
        self._thread.start()
        return self.problems

    def _loop(self) -> None:
        relevant = X.ControlMask | X.ShiftMask | X.Mod1Mask | X.Mod4Mask
        while not self._stop.is_set():
            try:
                ev = self.d.next_event()
            except (error.ConnectionClosedError, OSError):
                return
            if ev.type == X.KeyPress:
                fn = self._keys.get((ev.detail, ev.state & relevant))
                if fn:
                    try:
                        fn()
                    except Exception:
                        pass

    def close(self) -> None:
        self._stop.set()
        try:
            self.root.ungrab_key(X.AnyKey, X.AnyModifier)
            self.d.close()
        except Exception:
            pass
