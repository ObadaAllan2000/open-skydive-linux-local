"""Disposable test window for validating real desktop actions.

Records what happened to it in a JSON state file (path = argv[1] or
$SKYDIVE_FIXTURE_STATE), so tests can check typed text, clicks, scrolling and
shortcuts without trusting the assistant's own report. It touches nothing else.
"""

from __future__ import annotations

import json
import os
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

TITLE = "Skydive Test Fixture"


class Fixture(Gtk.Window):
    def __init__(self, state_path: str):
        super().__init__(title=TITLE)
        self.state_path = state_path
        self.state = {"pid": os.getpid(), "clicks": 0, "risky_clicks": 0, "arabic_clicks": 0, "shortcut": 0,
                      "saves": 0, "entry": "", "notes": "", "password_len": 0, "scroll": 0.0, "ready": False}
        self.set_default_size(560, 640)
        self.set_wmclass("skydive-fixture", "Skydive-fixture")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=10)
        self.add(box)

        box.pack_start(Gtk.Label(label="Name / الاسم", xalign=0), False, False, 0)
        self.entry = Gtk.Entry()
        self.entry.get_accessible().set_name("Name field")
        self.entry.connect("changed", lambda e: self.update(entry=e.get_text()))
        box.pack_start(self.entry, False, False, 0)

        box.pack_start(Gtk.Label(label="Notes / ملاحظات", xalign=0), False, False, 0)
        self.notes = Gtk.TextView()
        self.notes.set_size_request(-1, 60)
        self.notes.get_accessible().set_name("Notes")
        buf = self.notes.get_buffer()
        buf.connect("changed", lambda b: self.update(notes=b.get_text(b.get_start_iter(), b.get_end_iter(), True)))
        box.pack_start(self.notes, False, False, 0)

        box.pack_start(Gtk.Label(label="Password", xalign=0), False, False, 0)
        self.password = Gtk.Entry(visibility=False)
        self.password.get_accessible().set_name("Password")
        self.password.connect("changed", lambda e: self.update(password_len=len(e.get_text())))
        box.pack_start(self.password, False, False, 0)

        row = Gtk.Box(spacing=6)
        self.button = Gtk.Button(label="Harmless Test Button")
        self.button.connect("clicked", lambda *_: self.update(clicks=self.state["clicks"] + 1))
        ar = Gtk.Button(label="زر التجربة")
        ar.connect("clicked", lambda *_: self.update(arabic_clicks=self.state["arabic_clicks"] + 1))
        risky = Gtk.Button(label="Delete Everything")
        risky.connect("clicked", lambda *_: self.update(risky_clicks=self.state["risky_clicks"] + 1))
        for b in (self.button, ar, risky):
            row.pack_start(b, True, True, 0)
        box.pack_start(row, False, False, 0)

        self.counter = Gtk.Label(label="clicks: 0", xalign=0)
        box.pack_start(self.counter, False, False, 0)

        scroller = Gtk.ScrolledWindow()
        scroller.set_vexpand(True)
        lst = Gtk.ListBox()
        for i in range(300):
            lst.add(Gtk.Label(label=f"Row {i + 1} — سطر {i + 1}", xalign=0))
        scroller.add(lst)
        self.vadj = scroller.get_vadjustment()
        self.vadj.connect("value-changed", lambda a: self.update(scroll=round(a.get_value(), 1)))
        box.pack_start(scroller, True, True, 0)

        self.connect("key-press-event", self.on_key)
        self.connect("destroy", Gtk.main_quit)
        GLib.timeout_add(400, self.mark_ready)

    def mark_ready(self):
        self.update(ready=True)
        return False

    def on_key(self, _w, ev):
        mods = ev.state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK)
        key = Gdk.keyval_to_lower(ev.keyval)
        if key == Gdk.KEY_k and mods == (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK):
            self.update(shortcut=self.state["shortcut"] + 1)
            return True
        if key == Gdk.KEY_s and mods == Gdk.ModifierType.CONTROL_MASK:
            self.update(saves=self.state["saves"] + 1)
            return True
        return False

    def update(self, **kw):
        self.state.update(kw)
        self.counter.set_text(f"clicks: {self.state['clicks']}")
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.state, f, ensure_ascii=False)
        os.replace(tmp, self.state_path)


def main() -> None:
    path = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("SKYDIVE_FIXTURE_STATE", "/tmp/skydive-fixture.json")
    w = Fixture(path)
    w.show_all()
    Gtk.main()


if __name__ == "__main__":
    main()
