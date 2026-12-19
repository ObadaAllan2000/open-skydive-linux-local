"""AT-SPI (accessibility) helpers: the preferred way to find and act on UI elements.

- Only the target application's tree is searched (matched by process id).
- Password fields are never read and never typed into.
- Walks are bounded (node count, depth, time) so a huge web page cannot hang us.
- Every call is made from one worker thread at a time (libatspi is not thread-safe).

Apps must expose accessibility: GTK and Qt apps do by default; Firefox needs the
GNOME "toolkit-accessibility" setting (the installer can turn it on); Chromium
and Electron apps need --force-renderer-accessibility.
"""

from __future__ import annotations

import difflib
import threading
import time
from dataclasses import dataclass

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, GLib  # noqa: E402

from .textnorm import key_form, normalize  # noqa: E402

_init_lock = threading.Lock()
_ready = False

CLICKABLE = {
    Atspi.Role.PUSH_BUTTON, Atspi.Role.TOGGLE_BUTTON, Atspi.Role.CHECK_BOX, Atspi.Role.RADIO_BUTTON,
    Atspi.Role.LINK, Atspi.Role.MENU_ITEM, Atspi.Role.CHECK_MENU_ITEM, Atspi.Role.RADIO_MENU_ITEM, Atspi.Role.MENU,
    Atspi.Role.PAGE_TAB, Atspi.Role.LIST_ITEM, Atspi.Role.TABLE_CELL, Atspi.Role.ICON, Atspi.Role.COMBO_BOX,
    Atspi.Role.TREE_ITEM, Atspi.Role.BUTTON if hasattr(Atspi.Role, "BUTTON") else Atspi.Role.PUSH_BUTTON,
    Atspi.Role.ENTRY, Atspi.Role.TEXT, Atspi.Role.SPIN_BUTTON, Atspi.Role.SLIDER, Atspi.Role.LABEL,
}
EDITABLE_ROLES = {Atspi.Role.ENTRY, Atspi.Role.TEXT, Atspi.Role.PARAGRAPH, Atspi.Role.DOCUMENT_TEXT,
                  Atspi.Role.TERMINAL, Atspi.Role.SPIN_BUTTON, Atspi.Role.COMBO_BOX, Atspi.Role.EDITBAR}
PASSWORD = Atspi.Role.PASSWORD_TEXT


def ensure_init() -> None:
    global _ready
    with _init_lock:
        if not _ready:
            Atspi.init()
            try:
                Atspi.set_timeout(1500, 15000)
            except Exception:
                pass
            _ready = True


@dataclass
class Element:
    acc: Atspi.Accessible
    name: str
    role: str
    x: int
    y: int
    w: int
    h: int
    score: float = 0.0

    @property
    def center(self) -> tuple[int, int]:
        return self.x + self.w // 2, self.y + self.h // 2


def _safe(fn, default=None):
    try:
        return fn()
    except GLib.Error:
        return default
    except Exception:
        return default


def app_for_pid(pid: int) -> Atspi.Accessible | None:
    """The application's root, with a fresh cache: libatspi only updates its cache from
    events processed by a main loop, which worker threads and scripts do not run."""
    ensure_init()
    desktop = Atspi.get_desktop(0)
    _safe(desktop.clear_cache)
    for i in range(_safe(desktop.get_child_count, 0) or 0):
        app = _safe(lambda i=i: desktop.get_child_at_index(i))
        if app is not None and _safe(app.get_process_id) == pid:
            _safe(app.clear_cache)
            return app
    return None


def has_active_frame(pid: int) -> bool | None:
    """True once the app's toolkit has processed focus (a top-level marked ACTIVE);
    None if the app is not on the accessibility bus (yet)."""
    app = app_for_pid(pid)
    if app is None:
        return None
    for i in range(_safe(app.get_child_count, 0) or 0):
        top = _safe(lambda i=i: app.get_child_at_index(i))
        states = _safe(top.get_state_set) if top is not None else None
        if states is not None and states.contains(Atspi.StateType.ACTIVE):
            return True
    return False


def apps() -> list[tuple[str, int]]:
    ensure_init()
    desktop = Atspi.get_desktop(0)
    out = []
    for i in range(_safe(desktop.get_child_count, 0) or 0):
        app = _safe(lambda i=i: desktop.get_child_at_index(i))
        if app is not None:
            out.append((_safe(app.get_name, "") or "", _safe(app.get_process_id, 0) or 0))
    return out


def _walk(root: Atspi.Accessible, max_nodes: int = 4000, max_depth: int = 40, budget_s: float = 2.5):
    """Breadth-first over showing nodes; yields (node, depth)."""
    start = time.monotonic()
    queue = [(root, 0)]
    seen = 0
    while queue:
        node, depth = queue.pop(0)
        seen += 1
        if seen > max_nodes or time.monotonic() - start > budget_s:
            return
        yield node, depth
        if depth >= max_depth:
            continue
        n = _safe(node.get_child_count, 0) or 0
        if n > 500:  # giant lists/tables: look at the first visible part only
            n = 500
        for i in range(n):
            child = _safe(lambda i=i: node.get_child_at_index(i))
            if child is None:
                continue
            states = _safe(child.get_state_set)
            if states is not None and depth > 0 and not states.contains(Atspi.StateType.SHOWING):
                continue
            queue.append((child, depth + 1))


def _extents(acc) -> tuple[int, int, int, int]:
    comp = _safe(acc.get_component_iface)
    if comp is None:
        return 0, 0, 0, 0
    e = _safe(lambda: comp.get_extents(Atspi.CoordType.SCREEN))
    if e is None:
        return 0, 0, 0, 0
    return e.x, e.y, e.width, e.height


def focused_element(pid: int) -> Element | None:
    """The element with keyboard focus inside the app with this pid."""
    app = app_for_pid(pid)
    if app is None:
        return None
    for node, _ in _walk(app, max_nodes=6000, budget_s=2.0):
        states = _safe(node.get_state_set)
        if states is not None and states.contains(Atspi.StateType.FOCUSED):
            role = _safe(node.get_role)
            x, y, w, h = _extents(node)
            return Element(node, "" if role == PASSWORD else (_safe(node.get_name, "") or ""),
                           _safe(node.get_role_name, "") or "", x, y, w, h)
    return None


def is_password(el: Element | None) -> bool:
    if el is None:
        return False
    if el.role == "password text":
        return True
    return _safe(el.acc.get_role) == PASSWORD


def is_editable(el: Element | None) -> bool:
    if el is None:
        return False
    states = _safe(el.acc.get_state_set)
    return bool(states is not None and states.contains(Atspi.StateType.EDITABLE))


def insert_text(el: Element, text: str) -> bool:
    """Insert at the caret through EditableText; True when the text length grew by len(text)."""
    if is_password(el):
        raise PermissionError("Refusing to type into a password field.")
    ed = _safe(el.acc.get_editable_text_iface)
    tx = _safe(el.acc.get_text_iface)
    if ed is None or tx is None:
        return False
    before = _safe(tx.get_character_count, -1)
    caret = _safe(tx.get_caret_offset, before)
    if caret is None or caret < 0:
        caret = before if before and before > 0 else 0
    ok = _safe(lambda: ed.insert_text(caret, text, len(text.encode("utf-8"))), False)
    after = _safe(tx.get_character_count, -1)
    if ok and before is not None and before >= 0 and after == before + len(text):
        _safe(lambda: tx.set_caret_offset(caret + len(text)))
        return True
    return False


def element_text(el: Element) -> str | None:
    """Text content (never for password fields)."""
    if is_password(el):
        return None
    tx = _safe(el.acc.get_text_iface)
    if tx is None:
        return None
    # Atspi.Accessible has its own (deprecated) get_text; call the Text interface explicitly.
    return _safe(lambda: Atspi.Text.get_text(tx, 0, -1))


def find_elements(pid: int, query: str, limit: int = 5) -> list[Element]:
    """Visible, enabled elements of the app whose name matches `query` (Arabic or English)."""
    app = app_for_pid(pid)
    if app is None:
        return []
    want = key_form(query)
    want_words = normalize(query).split()
    if not want:
        return []
    found: list[Element] = []
    for node, _ in _walk(app):
        role = _safe(node.get_role)
        if role is None or role not in CLICKABLE or role == PASSWORD:
            continue
        name = _safe(node.get_name, "") or ""
        if not name:
            desc = _safe(node.get_description, "") or ""
            name = desc
        if not name:
            continue
        have = key_form(name)
        if not have:
            continue
        if have == want:
            score = 1.0
        elif have.startswith(want) or (want.startswith(have) and len(have) >= 3):
            score = 0.85
        elif want in have:
            score = 0.75
        elif all(w in normalize(name) for w in want_words):
            score = 0.7
        elif want_words and all(_word_close(w, normalize(name).split()) for w in want_words):
            score = 0.7  # misheard words: "hormless test" ~ "Harmless Test Button"
        else:
            score = difflib.SequenceMatcher(None, want, have).ratio()
            if score < 0.78:
                continue
            score *= 0.8
        states = _safe(node.get_state_set)
        if states is not None and not states.contains(Atspi.StateType.SENSITIVE):
            score -= 0.3
        if role in (Atspi.Role.PUSH_BUTTON, Atspi.Role.LINK, Atspi.Role.MENU_ITEM, Atspi.Role.PAGE_TAB,
                    Atspi.Role.TOGGLE_BUTTON, Atspi.Role.CHECK_BOX):
            score += 0.05
        x, y, w, h = _extents(node)
        if w <= 0 or h <= 0:
            score -= 0.2
        found.append(Element(node, name, _safe(node.get_role_name, "") or "", x, y, w, h, score))
    found.sort(key=lambda e: -e.score)
    return found[:limit]


FOCUS_ROLES = {"text", "entry", "paragraph", "terminal", "spin button", "document text", "editbar", "password text"}


def grab_focus(el: Element) -> bool:
    comp = _safe(el.acc.get_component_iface)
    return bool(comp is not None and _safe(comp.grab_focus, False))


def _word_close(word: str, words: list[str]) -> bool:
    if len(word) <= 2:
        return word in words
    return any(difflib.SequenceMatcher(None, word, w).ratio() >= 0.75 for w in words)


def visible_names(pid: int, limit: int = 40) -> list[str]:
    """Names of clickable/visible controls in the app (context for the planner; never password text)."""
    app = app_for_pid(pid)
    if app is None:
        return []
    out: list[str] = []
    for node, _ in _walk(app, max_nodes=2500, budget_s=1.0):
        role = _safe(node.get_role)
        if role in CLICKABLE and role not in (PASSWORD, Atspi.Role.LABEL, Atspi.Role.TEXT, Atspi.Role.ENTRY,
                                               Atspi.Role.LIST_ITEM, Atspi.Role.TABLE_CELL):
            name = (_safe(node.get_name, "") or "").strip()
            if name and name not in out and len(name) <= 60:
                out.append(name)
                if len(out) >= limit:
                    break
    return out


def do_default_action(el: Element) -> bool:
    """Press/activate through the Action interface (no pointer movement).
    Text fields are focused instead (their 'activate' action does not focus them)."""
    if el.role in FOCUS_ROLES:
        return grab_focus(el)
    act = _safe(el.acc.get_action_iface)
    if act is None:
        return False
    n = _safe(act.get_n_actions, 0) or 0
    names = [(_safe(lambda i=i: act.get_action_name(i), "") or "").lower() for i in range(n)]
    for wanted in ("click", "press", "activate", "jump", "toggle", "select", "open"):
        if wanted in names:
            return bool(_safe(lambda: act.do_action(names.index(wanted)), False))
    if n:
        return bool(_safe(lambda: act.do_action(0), False))
    return False


def element_at(pid: int, x: int, y: int) -> Element | None:
    """The deepest element of the app under a screen point (used to vet vision clicks)."""
    app = app_for_pid(pid)
    if app is None:
        return None
    best = None
    for node, depth in _walk(app, max_nodes=3000, budget_s=1.5):
        ex, ey, ew, eh = _extents(node)
        if ew > 0 and eh > 0 and ex <= x < ex + ew and ey <= y < ey + eh:
            role = _safe(node.get_role)
            if role in (Atspi.Role.FRAME, Atspi.Role.WINDOW, Atspi.Role.APPLICATION):
                continue
            if best is None or ew * eh <= best.w * best.h:
                best = Element(node, "" if role == PASSWORD else (_safe(node.get_name, "") or ""),
                               _safe(node.get_role_name, "") or "", ex, ey, ew, eh)
    return best
