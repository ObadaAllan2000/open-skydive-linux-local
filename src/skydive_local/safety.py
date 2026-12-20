"""Safety review of a plan before anything runs, and of each step as it runs.

Reuses upstream Open Skydive rules (openskydive.decide.local.risky,
openskydive.safety.gate.DENY_TEXT / normalize_for_deny) and adds:

- Jordanian/Levantine risk words (ابعت، ابعث، امحي، شيل، اشتري، حوّل مصاري…).
- Intent check: if the user's own command is risky (send/delete/buy/pay/password),
  the whole plan needs confirmation, whatever steps a model produced.
- Steps that can send or delete (Enter in a chat/mail app, typed text with a
  line break, Delete keys in a file manager, clicking an element named Send /
  Delete / Pay / إرسال / حذف …) need confirmation.
- Typing into a password field, or shell-destroying text into a terminal, is denied.

Verdicts: allow | confirm | deny. A missing confirmation counts as "no".
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from openskydive.decide.local import risky as upstream_risky
from openskydive.safety.gate import DENY_TEXT, normalize_for_deny

from .steps import Step
from .textnorm import normalize

_AR_RISKY = re.compile(
    r"(?<![\u0621-\u064A])(?:و|ف)?(?:"
    + "|".join([
        "ابعت", "ابعث", "بعت", "ارسل", "ارسال", "راسل", "سيند",  # send
        "احذف", "حذف", "امسح", "امحي", "امحا", "فرمت", "فورمات", "ديليت",  # delete
        "اشتري", "اشتر", "شراء", "ادفع", "دفع", "حول مصاري", "حول فلوس", "حولي مصاري", "اشترك",  # buy/pay
        "كلمه السر", "كلمه المرور", "الباسورد", "باسورد", "الرقم السري",  # credentials
        "انشر", "نشر",  # publish
    ])
    + ")"
)
_EN_EXTRA = re.compile(r"\b(?:empty (?:the )?trash|wipe|shred|order|subscribe|sign up|log ?in|bank|card number|cvv)\b", re.I)

SEND_APPS = re.compile(
    r"slack|whatsapp|telegram|signal|discord|teams|thunderbird|evolution|gmail|outlook|messenger|mail|chat|"
    r"واتس|تيليجرام|تلجرام|بريد|رسائل|messages|element|skype|zoom|meet",
    re.I,
)
FILE_APPS = re.compile(r"nautilus|org\.gnome\.nautilus|files|الملفات|nemo|thunar|dolphin|caja", re.I)
TERMINAL_APPS = re.compile(r"terminal|ptyxis|konsole|xterm|tilix|kitty|alacritty|wezterm|terminator|طرفيه", re.I)
RISKY_KEYS = {"Delete", "shift+Delete", "ctrl+Delete", "ctrl+shift+Delete"}
SENDING_KEYS = {"Return", "ctrl+Return", "shift+Return", "alt+s", "ctrl+shift+Return"}


def risky_text(text: str) -> bool:
    if not text:
        return False
    return bool(upstream_risky(text) or _AR_RISKY.search(normalize(text)) or _EN_EXTRA.search(text))


@dataclass
class Verdict:
    action: str  # allow | confirm | deny
    reason: str = ""


def review_command(command: str) -> Verdict:
    """The user's intent, before any model is involved."""
    if risky_text(command):
        return Verdict("confirm", "Your command mentions sending, deleting, buying, paying or a password.")
    return Verdict("allow")


def review_step(step: Step, *, window_class: str = "", window_title: str = "") -> Verdict:
    """Rules for one step, given the window it will act on (empty when unknown)."""
    where = f"{window_class} {window_title}"
    k = step.kind
    if k == "type":
        destructive = bool(DENY_TEXT.search(normalize_for_deny(step.text)))
        if destructive and (TERMINAL_APPS.search(window_class) or step.source == "planner"):
            return Verdict("deny", "The plan would type a destructive shell command (such as rm -rf or sudo); refused.")
        if "\n" in step.text or "\r" in step.text:
            return Verdict("confirm", "The text contains a line break, which presses Enter and may send or run it.")
        if risky_text(step.text) and SEND_APPS.search(where):
            return Verdict("confirm", "Typing this into a messaging or mail app could be sent.")
        return Verdict("allow")
    if k == "key":
        keys = step.keys
        if keys in RISKY_KEYS and (FILE_APPS.search(where) or not window_class):
            return Verdict("confirm", f"{keys} can delete files here.")
        if keys in SENDING_KEYS and SEND_APPS.search(where):
            return Verdict("confirm", f"Pressing {keys} in this app may send a message.")
        if keys in SENDING_KEYS and TERMINAL_APPS.search(window_class):
            return Verdict("confirm", "Pressing Enter in a terminal runs the command typed there.")
        if keys == "super+l":
            return Verdict("confirm", "This locks the screen.")
        return Verdict("allow")
    if k == "click":
        if risky_text(step.target):
            return Verdict("confirm", f"“{step.target}” sounds like it sends, deletes or pays.")
        return Verdict("allow")
    if k == "close_window":
        return Verdict("allow")
    if k == "close_other_tabs" and step.source == "planner":
        return Verdict("confirm", "This closes several browser tabs.")
    return Verdict("allow")


def review_element(name: str, role: str) -> Verdict:
    """What is really under the pointer / chosen by accessibility, checked before clicking."""
    if role == "password text":
        return Verdict("deny", "That is a password field; the assistant does not touch password fields.")
    if risky_text(name):
        return Verdict("confirm", f"The element is named “{name}”, which sounds like it sends, deletes or pays.")
    return Verdict("allow")
