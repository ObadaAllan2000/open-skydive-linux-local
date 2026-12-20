"""Fast deterministic path: Arabic (MSA + Jordanian/Levantine) and English commands
to `Step`s in well under a millisecond, with no model involved.

`parse(text)` returns a list of steps when the *whole* command is understood,
or None, in which case the engine asks the local planner model. It never
guesses: an unknown word makes the clause fail instead of being dropped.

Typed text (dictation) is cut from the original command, so Arabic is typed
exactly as said or written (no normalization reaches it).
"""

from __future__ import annotations

import re

from .steps import PlanError, Step
from .textnorm import normalize, strip_article

# ----------------------------------------------------------------- light map
_LIGHT = {
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي",
    **{a: str(i % 10) for i, a in enumerate("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹")},
}
_DROP = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640\u200e\u200f\u202a-\u202e\u2066-\u2069\u061c\ufeff]")


def light_map(text: str) -> tuple[str, list[int]]:
    """Length-tracking normalization: (light text, index of each char in `text`)."""
    out, idx = [], []
    for i, ch in enumerate(text):
        if _DROP.match(ch):
            continue
        c = _LIGHT.get(ch, ch)
        if c.isascii():
            c = c.lower()
        out.append(c)
        idx.append(i)
    return "".join(out), idx


# ----------------------------------------------------------------- fillers
_LEAD_FILLERS = [
    "hey skydive", "ok skydive", "skydive", "سكاي دايف", "سكايدايف", "يا سكاي",
    "please", "pls", "plz", "can you please", "could you please", "can you", "could you", "would you",
    "will you", "i want you to", "i want to", "i'd like to", "i would like to", "let's", "lets", "now", "ok", "okay",
    "go ahead and", "just",
    "لو سمحت", "لو سمحتي", "من فضلك", "من فضلك", "بليز", "رجاء", "رجاءا", "الرجاء", "يا ريت", "ياريت",
    "ممكن", "بدي اياك", "بدي ياك", "بدي", "بدنا", "ابغي", "ابي", "اريد", "عايز", "عاوز", "بتقدر", "فيك",
    "هلا", "هلا", "هلق", "هلا", "هسا", "هسه", "هسع", "الحين", "طيب", "يلا", "يالله", "اوكي", "تمام",
]
_TRAIL_FILLERS = ["please", "now", "for me", "thanks", "thank you", "لو سمحت", "لو سمح", "لو سمحتلي", "من فضلك", "بليز", "هلا", "هلق",
                  "هسا", "هسه", "الحين", "شكرا", "يعطيك العافيه", "لو سمحتي"]
_LEAD_RE = re.compile(r"^(?:(?:" + "|".join(sorted((re.escape(f) for f in _LEAD_FILLERS), key=len, reverse=True)) + r")\s+)+")
_TRAIL_RE = re.compile(r"(?:\s+(?:" + "|".join(sorted((re.escape(f) for f in _TRAIL_FILLERS), key=len, reverse=True)) + r"))+$")


def strip_fillers(n: str) -> str:
    prev = None
    while prev != n:
        prev = n
        n = _LEAD_RE.sub("", n + " ").strip()
        n = _TRAIL_RE.sub("", n).strip()
    return n


# ----------------------------------------------------------------- numbers
_AR_NUM = {
    "مره": 1, "واحد": 1, "وحده": 1, "مرتين": 2, "اثنين": 2, "اتنين": 2, "تنين": 2, "ثنتين": 2,
    "ثلاث": 3, "ثلاثه": 3, "تلات": 3, "تلاته": 3, "تلت": 3, "اربع": 4, "اربعه": 4, "خمس": 5, "خمسه": 5,
    "ست": 6, "سته": 6, "سبع": 7, "سبعه": 7, "ثمان": 8, "ثمانيه": 8, "تمان": 8, "تمانيه": 8, "تسع": 9,
    "تسعه": 9, "عشر": 10, "عشره": 10,
}
_EN_NUM = {"once": 1, "one": 1, "twice": 2, "two": 2, "three": 3, "thrice": 3, "four": 4, "five": 5, "six": 6,
           "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def _number(word: str) -> int | None:
    if word.isdigit():
        return int(word)
    return _AR_NUM.get(word) or _EN_NUM.get(word)


# ----------------------------------------------------------------- keys
_KEY_WORDS = {
    # modifiers
    "ctrl": "ctrl", "control": "ctrl", "ctl": "ctrl", "كنترول": "ctrl", "كونترول": "ctrl", "كنترل": "ctrl", "تحكم": "ctrl",
    "shift": "shift", "شفت": "shift", "شيفت": "shift",
    "alt": "alt", "الت": "alt", "التر": "alt", "اولت": "alt",
    "super": "super", "windows": "super", "win": "super", "meta": "super", "سوبر": "super", "ويندوز": "super",
    # named keys
    "enter": "Return", "return": "Return", "انتر": "Return", "ادخال": "Return",
    "escape": "Escape", "esc": "Escape", "اسكيب": "Escape", "اسكايب": "Escape", "هروب": "Escape",
    "tab": "Tab", "تاب": "Tab",
    "space": "space", "spacebar": "space", "مسافه": "space", "سبيس": "space",
    "backspace": "BackSpace", "باكسبيس": "BackSpace", "باك": "BackSpace",
    "delete": "Delete", "del": "Delete", "ديليت": "Delete", "ديلت": "Delete",
    "home": "Home", "هوم": "Home", "end": "End", "اند": "End",
    "pageup": "Prior", "pagedown": "Next",
    "up": "Up", "down": "Down", "left": "Left", "right": "Right",
    "فوق": "Up", "تحت": "Down", "يسار": "Left", "شمال": "Left", "يمين": "Right",
    "insert": "Insert", "printscreen": "Print", "prtsc": "Print", "print": "Print",
    "plus": "plus", "minus": "minus", "equal": "equal", "comma": "comma", "period": "period", "dot": "period",
    "slash": "slash",
}
_KEY_PHRASES = [
    ("page up", "pageup"), ("page down", "pagedown"), ("بيج اب", "pageup"), ("بيج داون", "pagedown"),
    ("back space", "backspace"), ("باك سبيس", "backspace"), ("print screen", "printscreen"),
    ("up arrow", "up"), ("down arrow", "down"), ("left arrow", "left"), ("right arrow", "right"),
    ("arrow up", "up"), ("arrow down", "down"), ("arrow left", "left"), ("arrow right", "right"),
    ("سهم فوق", "up"), ("سهم لفوق", "up"), ("سهم تحت", "down"), ("سهم لتحت", "down"),
    ("سهم يمين", "right"), ("سهم يسار", "left"), ("سهم شمال", "left"),
    ("السهم اللي فوق", "up"), ("السهم اللي تحت", "down"),
]
# Arabic spellings of Latin letters, only accepted inside a combo with a modifier.
_AR_LETTERS = {
    "ايه": "a", "اي": "a", "بي": "b", "سي": "c", "دي": "d", "اف": "f", "جي": "g", "اتش": "h", "اش": "h",
    "جاي": "j", "كاي": "k", "ال": "l", "ام": "m", "ان": "n", "او": "o", "كيو": "q", "ار": "r", "اس": "s",
    "تي": "t", "يو": "u", "في": "v", "فاي": "v", "دبليو": "w", "اكس": "x", "واي": "y", "زد": "z", "زي": "z",
}
_MODS = ("ctrl", "shift", "alt", "super")


def parse_keys(n: str) -> str | None:
    """'ctrl shift t', 'Ctrl+C', 'كنترول سي', 'انتر', 'alt tab', 'f5' -> 'ctrl+shift+t' style, else None."""
    n = strip_fillers(n)
    n = re.sub(r"^(?:the |a |on |علي |ع |زر |مفتاح |key |button )+", "", n)
    n = re.sub(r"\s+(?:key|button|مفتاح|زر)$", "", n)
    for phrase, word in _KEY_PHRASES:
        n = re.sub(rf"(?<!\S){re.escape(phrase)}(?!\S)", word, n)
    tokens = [t for t in re.split(r"[\s+]+|(?<=\w)-(?=\w)", n) if t and t not in ("و", "and", "مع", "with", "زائد")]
    if not tokens or len(tokens) > 4:
        return None
    mods, keys = [], []
    for i, tok in enumerate(tokens):
        tok = tok.removeprefix("ال") if tok.startswith("ال") and tok[2:] in _KEY_WORDS else tok
        k = _KEY_WORDS.get(tok)
        if k is None and re.fullmatch(r"f([1-9]|1[0-2])", tok):
            k = tok.upper()
        if k is None and re.fullmatch(r"[a-z0-9]", tok):
            k = tok
        if k is None and tok in ("=", "-", ",", ".", "/", "[", "]"):
            k = {"=": "equal", "-": "minus", ",": "comma", ".": "period", "/": "slash", "[": "bracketleft",
                 "]": "bracketright"}[tok]
        if k is None and mods and tok in _AR_LETTERS and i == len(tokens) - 1:
            k = _AR_LETTERS[tok]
        if k is None:
            return None
        (mods if k in _MODS else keys).append(k)
    if len(keys) > 1 or (not keys and not mods):
        return None
    if not keys:  # 'press super' alone
        return mods[-1] if len(mods) == 1 else None
    if len(keys[0]) == 1 and not mods and keys[0].isalpha():
        return None  # a bare letter is typing, not a shortcut
    seen = []
    for m in mods:
        if m not in seen:
            seen.append(m)
    return "+".join([m for m in _MODS if m in seen] + keys)


# ----------------------------------------------------------------- phrase tables
def _alts(*phrases: str) -> str:
    return "(?:" + "|".join(sorted((re.escape(normalize(p)) for p in phrases), key=len, reverse=True)) + ")"


SHORTCUTS: list[tuple[tuple[str, ...], str]] = [
    (("copy", "copy that", "copy it", "copy this", "انسخ", "نسخ", "انسخه", "انسخها", "انسخلي", "اعمل نسخ", "كوبي"), "ctrl+c"),
    (("paste", "paste it", "paste that", "الصق", "لزق", "الزق", "لصق", "الصقه", "الصقها", "لزقه", "بيست", "اعمل لصق"), "ctrl+v"),
    (("cut", "cut it", "cut that", "قص", "قصه", "قصها", "اعمل قص"), "ctrl+x"),
    (("undo", "undo that", "undo it", "تراجع", "تراجع عن اخر خطوه", "رجع اخر خطوه", "ارجع خطوه", "الغي اخر خطوه",
      "رجعها", "اعمل تراجع"), "ctrl+z"),
    (("redo", "redo that", "اعاده", "اعد", "اعد الخطوه", "رجع اللي تراجعت عنه"), "ctrl+shift+z"),
    (("select all", "select everything", "حدد الكل", "اختار الكل", "اختر الكل", "ظلل الكل", "علم الكل", "حدد كل شي",
      "حدد كل اشي", "حدد كلشي", "ظلل كل اشي"), "ctrl+a"),
    (("save", "save it", "save this", "save the file", "save file", "احفظ", "احفظ الملف", "سيف", "احفظه", "احفظها",
      "خزن", "سيفه", "سيفها", "اعمل حفظ", "اعمل سيف", "احفظ التغييرات"), "ctrl+s"),
    (("new tab", "open a new tab", "open new tab", "تاب جديد", "افتح تاب جديد", "علامه تبويب جديده",
      "افتح علامه تبويب جديده", "افتحلي تاب جديد", "فتحلي تاب جديد"), "ctrl+t"),
    (("close tab", "close the tab", "close this tab", "سكر التاب", "اغلق التاب", "سكر هاد التاب", "سكر هالتاب",
      "اغلق علامه التبويب", "سكر علامه التبويب", "سكرلي التاب"), "ctrl+w"),
    (("reopen tab", "reopen closed tab", "reopen the closed tab", "رجع التاب", "رجعلي التاب", "رجع التاب اللي سكرته"),
     "ctrl+shift+t"),
    (("next tab", "التاب اللي بعده", "التاب التالي", "التاب الجاي"), "ctrl+Tab"),
    (("previous tab", "التاب اللي قبله", "التاب السابق"), "ctrl+shift+Tab"),
    (("refresh", "reload", "refresh the page", "reload the page", "refresh page", "reload page", "حدث", "حدث الصفحه",
      "ريفرش", "اعمل ريفرش", "اعد تحميل الصفحه", "حدثلي الصفحه"), "F5"),
    (("zoom in", "make it bigger", "bigger text", "كبر الخط", "كبر الصفحه", "زوم ان", "كبر النص", "كبرلي الخط",
      "zoom in the page", "increase font size", "increase the font size", "bigger font", "make the text bigger",
      "زود حجم الخط", "زيد حجم الخط", "كبر حجم الخط", "كبر الكلام", "كبرلي الكلام", "زودلي حجم الخط"), "ctrl+plus"),
    (("zoom out", "make it smaller", "smaller text", "صغر الخط", "صغر الصفحه", "زوم اوت", "صغر النص", "صغرلي الخط",
      "decrease font size", "decrease the font size", "smaller font", "make the text smaller",
      "قلل حجم الخط", "صغر حجم الخط", "نزل حجم الخط", "صغر الكلام", "صغرلي الكلام"), "ctrl+minus"),
    (("reset zoom", "actual size", "الحجم الطبيعي", "رجع الحجم الطبيعي"), "ctrl+0"),
    (("find", "find in page", "search in page", "search this page", "find on page", "ابحث في الصفحه", "دور في الصفحه",
      "دور بالصفحه", "بحث في الصفحه", "ابحث بالصفحه"), "ctrl+f"),
    (("new window", "open a new window", "open new window", "نافذه جديده", "شباك جديد", "افتح نافذه جديده",
      "افتح شباك جديد", "افتحلي شباك جديد"), "ctrl+n"),
    (("full screen", "fullscreen", "toggle full screen", "ملء الشاشه", "فل سكرين", "شاشه كامله", "خليها فل سكرين"), "F11"),
    (("go back", "back", "navigate back", "previous page", "ارجع", "ارجع لورا", "ارجع لورا", "رجوع", "ارجع للخلف",
      "للخلف", "ارجع للصفحه السابقه", "الصفحه السابقه", "ارجع صفحه", "go to the previous page", "go back a page",
      "ارجع للصفحه اللي قبل", "ارجع عالصفحه اللي قبل", "الصفحه اللي قبل", "رجعني للصفحه اللي قبل",
      "ارجع للصفحه اللي قبلها", "الصفحه اللي قبلها", "ارجع لورا صفحه"), "alt+Left"),
    (("go forward", "forward", "next page", "لقدام", "للامام", "روح لقدام", "الصفحه التاليه", "الصفحه اللي بعدها", "go to the next page",
      "روح للصفحه اللي بعد", "روح للصفحه اللي بعدها", "روح عالصفحه اللي بعدها"), "alt+Right"),
    (("switch windows", "switch window", "next window", "alt tab", "بدل الشباك", "الشباك اللي بعده", "النافذه التاليه",
      "بدل النوافذ", "بدل بين الشبابيك"), "alt+Tab"),
    (("show desktop", "show the desktop", "اظهر سطح المكتب", "روح عسطح المكتب", "روح علي سطح المكتب",
      "وريني سطح المكتب", "اعرض سطح المكتب"), "super+d"),
    (("show apps", "show applications", "show all apps", "app grid", "اعرض التطبيقات", "قائمه التطبيقات",
      "افتح قائمه التطبيقات", "وريني التطبيقات"), "super+a"),
    (("activities", "overview", "show activities", "النشاطات", "الانشطه"), "super"),
    (("lock screen", "lock the screen", "lock the computer", "اقفل الشاشه", "قفل الشاشه", "سكر الشاشه", "اقفل الجهاز"), "super+l"),
    (("print", "print this", "print the page", "اطبع الصفحه", "اطبع الملف", "اعمل طباعه"), "ctrl+p"),
    (("take a screenshot", "screenshot", "take screenshot", "صور الشاشه", "لقطه شاشه", "سكرين شوت", "خد سكرين شوت",
      "اعمل سكرين شوت", "خذ سكرين شوت", "خذ لقطه شاشه", "خدلي سكرين شوت", "خذلي سكرين شوت",
      "صورلي الشاشه"), "Print"),
]
_SHORTCUT_INDEX = {normalize(p): keys for phrases, keys in SHORTCUTS for p in phrases}

_DIR_WORDS = {
    "down": "down", "up": "up", "left": "left", "right": "right",
    "لتحت": "down", "تحت": "down", "للتحت": "down", "لاسفل": "down", "للاسفل": "down", "اسفل": "down", "لتحتت": "down",
    "لفوق": "up", "فوق": "up", "للفوق": "up", "للاعلي": "up", "لاعلي": "up", "اعلي": "up", "لفوقق": "up",
    "يمين": "right", "لليمين": "right", "عاليمين": "right", "يسار": "left", "لليسار": "left", "شمال": "left",
    "للشمال": "left", "عالشمال": "left",
}
_AMOUNT_WORDS = {
    "شوي": 2, "شويه": 2, "قليل": 2, "قليلا": 2, "little": 2, "bit": 2, "slightly": 2, "tad": 2,
    "كمان": 5, "more": 5, "again": 5,
    "كثير": 15, "كتير": 15, "lot": 15, "lots": 15, "much": 15, "far": 15,
}
_TOP_BOTTOM = [
    (r"(?:to )?(?:the )?(?:very )?(top)(?: of (?:the )?(?:page|document|list))?", "top"),
    (r"(?:to )?(?:the )?(?:very )?(bottom|end)(?: of (?:the )?(?:page|document|list))?", "bottom"),
    (r"(?:ل|ل)?(?:اول|بدايه) (?:ال)?(?:صفحه|ملف|قايمه)|لفوق خالص|لفوق عالاخر|لاول|لفوق للاخر|للاعلي تماما", "top"),
    (r"(?:ل|ل)?(?:اخر|نهايه) (?:ال)?(?:صفحه|ملف|قايمه)|لتحت خالص|لتحت عالاخر|عالاخر|للاخر|لاخر|علي الاخر|"
     r"لتحت للاخر|للاسفل تماما", "bottom"),
]

_SCROLL_VERB_EN = r"(?:scroll|swipe|move|go|page)"
_SCROLL_VERB_AR_DOWN = r"(?:نزل|انزل|تنزل|نزللي|نزلي|انزلي|تنزلي)"
_SCROLL_VERB_AR_UP = r"(?:طلع|اطلع|تطلع|طلعلي|اطلعي|اطلعلي)"
_SCROLL_VERB_AR = (r"(?:مرر|اسحب|حرك|سكرول|اسكرول|اعمل سكرول|مررلي|اسحبلي|رجعني|رجعنا|ارجعني|ارجعلي|خدني|خذني|وديني|"
                   r"ودينا|روحني|اطلعني|نزلني)")

_TYPE_VERBS = (r"(?:type|write|dictate|enter the text|type out|type in|input|"
               r"اكتب|اكتبلي|اكتبي|تكتب|تكتبلي|كتب|كتبلي|اكتبلنا|اطبع|اطبعلي|دون|دونلي)")
_TYPE_RE = re.compile(rf"^(?:{_TYPE_VERBS})(?:\s*:\s*|\s+)(?P<text>\S.*)$", re.S)

_OPEN_VERBS = (r"(?:open|launch|start|run|fire up|load|execute|"
               r"افتح|فتح|تفتح|افتحلي|فتحلي|تفتحلي|افتحي|افتحلنا|فتحلنا|افتحيلي|شغل|تشغل|شغللي|شغلي|تشغللي|شغلنا|"
               r"ابدا|اطلق|شغلّي|وفتح|وافتح|وفتحلي|وافتحلي)")
_SWITCH_VERBS = (r"(?:switch to|switch over to|go to|go back to|focus on|focus|bring up|show me|show|activate|change to|"
                 r"move to|jump to|"
                 r"روح|روحلي|انتقل|بدل|حول|حوللي|ارجع|ارجعلي|ودينا|وديني|خدني|اعرض|اعرضلي|فرجيني|ورجيني|وريني|اظهر)")
_SWITCH_PREP = r"(?:علي|ع|عل|الي|لعند|ل|لل|عال|to|on)"
_CLOSE_VERBS = r"(?:close|quit|exit|kill|سكر|سكرلي|اغلق|اقفل|قفل|اقفللي|سكري|تسكر|طفي|اطفي)"
_CLICK_VERBS = (r"(?:click on|click|tap on|tap|press on|press|hit|push|select|choose|"
                r"اضغط علي|اضغط ع|اضغط عل|اضغط|"
                # Whisper small often hears اضغط as these:
                r"اضوط علي|اضوط ع|اضوط|يضوط علي|يضوط ع|يضوط|اضغوط علي|اضغوط|انقر علي|انقر|كبس علي|كبس ع|كبس|اكبس علي|اكبس ع|اكبس|دوس علي|دوس ع|دوس|"
                r"ادعس علي|ادعس|تضغط علي|تضغط|تكبس علي|تكبس|اعمل كليك علي|اعمل كليك ع|كليك علي|كليك ع|كليك|اختار|اختر)")
_DOUBLE = r"(?:double click|double-click|double tap|دبل كليك|دبل كلك|ضغطه مزدوجه|اضغط مرتين علي|اضغط دبل علي|دبل كليك علي|دبل كليك ع)"
_RIGHT = r"(?:right click|right-click|كليك يمين|كليك يمين علي|كليك يمين ع|اضغط يمين علي|اضغط كليك يمين علي)"
_ELEMENT_WORDS = r"(?:the |a |on |that |this |هاد |هذا |هاي |هذه |هاذا |button |link |tab |icon |menu |item |option |checkbox |زر |زرار |الزر |الزرار |كبسه |الكبسه |" \
                 r"رابط |الرابط |لينك |اللينك |ايقونه |الايقونه |خيار |الخيار |قائمه |القائمه |تبويب )"

_WINDOW_WORDS = r"(?:this window|the window|window|current window|this app|the app|this application|it|that|" \
                r"الشباك|شباك|النافذه|نافذه|هاد الشباك|هالشباك|هذا الشباك|هذه النافذه|هاي النافذه|البرنامج|هاد البرنامج|" \
                r"التطبيق|هاد التطبيق|هاد|هذا|هاي|هذه|اياه|ياه)"

_FOLDERS = {
    "downloads": ("downloads", "download folder", "downloads folder", "my downloads", "التنزيلات", "التحميلات", "تنزيلات",
                  "تحميلات", "داونلودز", "الداونلودز", "مجلد التنزيلات", "مجلد التحميلات", "ملف التنزيلات"),
    "documents": ("documents", "my documents", "documents folder", "المستندات", "مستنداتي", "الوثائق", "مستندات",
                  "مجلد المستندات", "الدوكيومنتس", "ملف المستندات"),
    "desktop": ("desktop folder", "مجلد سطح المكتب", "ملفات سطح المكتب"),
    "pictures": ("pictures", "my pictures", "photos", "pictures folder", "الصور", "مجلد الصور", "صوري"),
    "music": ("music", "music folder", "my music", "الموسيقي", "مجلد الموسيقي", "الاغاني", "مجلد الاغاني"),
    "videos": ("videos", "videos folder", "my videos", "الفيديوهات", "مجلد الفيديوهات", "الفيديو", "مجلد الفيديو"),
    "home": ("home folder", "my home folder", "home directory", "المجلد الرئيسي", "مجلد البيت", "مجلد الهوم", "الهوم"),
}
_FOLDER_INDEX = {normalize(p): key for key, phrases in _FOLDERS.items() for p in phrases}

SITES = {
    "youtube": ("https://www.youtube.com/", ("youtube", "you tube", "يوتيوب", "اليوتيوب", "يوتوب", "اليوتوب")),
    "google": ("https://www.google.com/", ("google", "جوجل", "غوغل", "قوقل", "جوجل كوم")),
    "gmail": ("https://mail.google.com/", ("gmail", "جيميل", "الجيميل", "جي ميل")),
    "github": ("https://github.com/", ("github", "git hub", "جيت هب", "جيتهب", "جت هب")),
    "wikipedia": ("https://www.wikipedia.org/", ("wikipedia", "ويكيبيديا", "ويكيبيديا")),
    "facebook": ("https://www.facebook.com/", ("facebook", "فيسبوك", "الفيسبوك", "الفيس بوك", "فيس بوك")),
    "whatsapp": ("https://web.whatsapp.com/", ("whatsapp", "whatsapp web", "واتساب", "الواتساب", "واتس اب", "الواتس")),
    "maps": ("https://www.openstreetmap.org/", ("maps", "map", "الخريطه", "الخرايط", "خرايط")),
}
_SITE_INDEX = {normalize(p): (name, url) for name, (url, phrases) in SITES.items() for p in phrases}

_VOLUME = [
    (("volume up", "turn the volume up", "turn volume up", "turn it up", "louder", "increase the volume", "increase volume",
      "raise the volume", "علي الصوت", "علي صوت", "ارفع الصوت", "زيد الصوت", "زود الصوت", "علي الصوت شوي", "صوت اعلي",
      "علللي الصوت", "عليلي الصوت"), "up"),
    (("volume down", "turn the volume down", "turn volume down", "turn it down", "quieter", "lower the volume",
      "decrease the volume", "decrease volume", "وطي الصوت", "اخفض الصوت", "قلل الصوت", "نزل الصوت", "وطي", "وطيلي الصوت",
      "خفض الصوت", "وطي الصوت شوي"), "down"),
    (("mute", "mute the sound", "mute the volume", "mute audio", "mute sound", "اكتم الصوت", "اكتم", "سكت الصوت", "ميوت",
      "اعمل ميوت", "اسكت", "سكتلي الصوت", "اسكت الصوت", "اسكتلي الصوت", "طفي الصوت", "اطفي الصوت",
      "turn off the sound", "turn the sound off", "silence"), "mute"),
    (("unmute", "unmute the sound", "unmute audio", "رجع الصوت", "شغل الصوت", "الغي الكتم", "فك الكتم", "شيل الميوت"), "unmute"),
]
_VOLUME_INDEX = {normalize(p): d for phrases, d in _VOLUME for p in phrases}

_DESCRIBE = {normalize(p) for p in (
    "what's on my screen", "whats on my screen", "what is on my screen", "what's on the screen", "what is on the screen",
    "whats on the screen", "describe the screen", "describe my screen", "what do you see", "what can you see",
    "read the screen", "look at the screen", "look at my screen",
    "شو في عالشاشه", "شو في علي الشاشه", "شو عالشاشه", "شو علي الشاشه", "ايش في الشاشه", "ايش علي الشاشه",
    "وصف الشاشه", "صف الشاشه", "صفلي الشاشه", "اوصف الشاشه", "اوصفلي الشاشه", "شو شايف", "شو بتشوف", "شو شايف عالشاشه",
    "ماذا يوجد علي الشاشه", "ماذا تري", "اقرا الشاشه", "اقرالي الشاشه", "شوف الشاشه", "طل عالشاشه",
)}

_TIME = {normalize(p) for p in (
    "what time is it", "what's the time", "whats the time", "what is the time", "time", "the time", "tell me the time",
    "what's the date", "what is the date", "whats the date", "what day is it", "what's today's date", "today's date",
    "شو الساعه", "كم الساعه", "قديش الساعه", "الساعه كم", "الساعه قديش", "شو الوقت", "كم الوقت", "قديش الوقت",
    "شو التاريخ", "شو تاريخ اليوم", "اي يوم اليوم", "شو اليوم", "ما هو التاريخ", "كم الساعه الان", "ما الوقت",
    "شو الساعه هلا", "قديش الساعه هلا", "كم الساعه هلق", "شو الوقت هلا",
)}

_UNSUPPORTED = [
    (re.compile(r"(?:shut ?down|power off|turn off|restart|reboot|log ?out|sign out)(?: (?:the|my))? ?(?:computer|pc|laptop|"
                r"system|machine)?$|(?:طفي|اطفي|سكر|اقفل|ريستارت|اعمل ريستارت|اعد تشغيل) (?:ال)?(?:كمبيوتر|جهاز|لابتوب|"
                r"حاسوب|سيستم|نظام)"), "Shutting down, restarting or logging out is not something this assistant does."),
]

STOP_WORDS = {normalize(w) for w in (
    "stop", "cancel", "abort", "never mind", "nevermind", "stop it", "وقف", "اوقف", "بطل", "خلص", "الغي", "الغاء",
    "ستوب", "وقف وقف", "خلص خلص", "كنسل", "انسي", "انسي", "توقف", "اوقف", "وقف خلص")}

# A clause-start: used only to decide where typed text ends ("type hi then press enter").
_BOUNDARY = re.compile(
    r"\s*(?:,|،)?\s*(?:(?<!\S)(?:and then|then|after that|and|ثم|بعدين|وبعدين|بعدها|وبعدها|بعد هيك|وبعد هيك|بعد ذلك|و)\s+|"
    r"(?<!\S)و(?=(?:اضغط|افتح|اكتب|روح|سكر|نزل|انزل|اطلع|طلع|احفظ|كبس|دوس|انسخ|الصق|استني|انتظر|مرر|بدل|ارجع)))"
)
_SPLIT_MARKERS = re.compile(
    r"\s*(?:,|،)?\s*(?<!\S)(?:and then|then|after that|afterwards|ثم|بعدين|وبعدين|بعدها|وبعدها|بعد هيك|وبعد هيك|"
    r"بعد ذلك|وبعد ذلك|بعد كذا)(?!\S)\s*|\s*[,،]\s*(?=\S)|\s+(?<!\S)and(?=\s)\s*|"
    r"\s+(?<!\S)و\s+|\s+(?=و[\u064B-\u0652]*(?:ا|أ|إ)?(?:ضغط|فتح|كتب|روح|سكر|نزل|طلع|حفظ|كبس|دوس|نسخ|لصق|ستن|نتظر|"
    r"مرر|بدل|رجع|شغل|صغر|كبر|حدد|علي|وطي|كتم|بحث|دور)\S*)")


# ----------------------------------------------------------------- clause parser
def _clean_target(t: str) -> str:
    t = re.sub(r"^(?:لي|الي|النا|لنا|for me)\s+", "", t.strip())
    t = re.sub(r"^(?:the|my|a|an|app|application|program|برنامج|تطبيق|ال برنامج|البرنامج|التطبيق)\s+", "", t.strip())
    t = re.sub(r"\s+(?:app|application|program|window|برنامج|تطبيق|الشباك|النافذه)$", "", t)
    return t.strip()


def _scroll(n: str) -> Step | None:
    words = n.split()
    if not words:
        return None
    verb_dir = ""
    rest = n
    m = re.match(rf"^{_SCROLL_VERB_AR_DOWN}(?:\s|$)", n)
    if m:
        verb_dir, rest = "down", n[m.end():]
    elif (m := re.match(rf"^{_SCROLL_VERB_AR_UP}(?:\s|$)", n)):
        verb_dir, rest = "up", n[m.end():]
    elif (m := re.match(rf"^(?:{_SCROLL_VERB_AR}|{_SCROLL_VERB_EN})(?:\s|$)", n)):
        rest = n[m.end():]
        if re.match(r"(?:اعمل سكرول|سكرول|اسكرول|scroll|مرر|مررلي)$", m.group(0).strip()):
            verb_dir = "generic"
    elif n in ("down", "up", "page down", "page up"):
        rest = n
    else:
        return None
    raw = re.sub(r"\s+", " ", rest).strip()
    for pattern, d in _TOP_BOTTOM:  # "to the bottom of the page" before fillers are dropped
        if re.fullmatch(pattern, raw):
            return Step("scroll", direction=d)
    rest = re.sub(r"(?<!\S)(?:the|a|page|list|الصفحه|صفحه|بالصفحه|في الصفحه|للصفحه|عالصفحه|لصفحه|القائمه|بالقائمه|في القائمه|القايمه|بالقايمه|"
                  r"it|times|time|مرات|clicks|بس|كمان شوي)(?!\S)", " ", rest)
    rest = re.sub(r"\s+", " ", rest).strip()
    for pattern, d in _TOP_BOTTOM:
        if re.fullmatch(pattern, rest):
            return Step("scroll", direction=d)
    generic = verb_dir == "generic"
    direction, amount = ("" if generic else verb_dir), 0
    verb_dir = "" if generic else verb_dir
    for w in rest.split():
        if w in _DIR_WORDS:
            if direction and _DIR_WORDS[w] != direction and not verb_dir:
                return None
            direction = direction or _DIR_WORDS[w]
            if verb_dir and _DIR_WORDS[w] != verb_dir:
                direction = _DIR_WORDS[w]
        elif w in _AMOUNT_WORDS:
            amount = max(amount, _AMOUNT_WORDS[w])
        elif (num := _number(w)) is not None:
            amount = min(num, 30) * 3
        elif w in ("to", "a", "by", "ل", "علي", "ع"):
            continue
        else:
            return None
    if not direction:
        if generic:  # "اعمل سكرول للصفحة" / "scroll the page"
            return Step("scroll", direction="down", amount=amount or 5)
        return None
    return Step("scroll", direction=direction, amount=amount or 5)


def _url_like(t: str) -> str | None:
    t = t.strip()
    if re.fullmatch(r"https?://\S+", t):
        return t
    if re.fullmatch(r"(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|dev|edu|gov|jo|sa|ae|eg|uk|de|ai|app|co)(?:/\S*)?", t):
        return "https://" + t
    t2 = t.replace(" dot ", ".").replace(" دوت ", ".").replace(" نقطه ", ".")
    if t2 != t:
        return _url_like(t2)
    return None


def _site(t: str) -> tuple[str, str] | None:
    t = re.sub(r"^(?:موقع|الموقع|موقي|موقا|موقه|بموقع|site|website|the website)\s+", "", t.strip())
    return _SITE_INDEX.get(t) or _SITE_INDEX.get(strip_article(t))


# "open YouTube in a new tab", "افتح يوتيوب في تاب جديد", "فتحلي بنيوتاب بموقع يوتيوب", "افتح new tab".
_TAB_WORDS = {"تاب", "تابه", "تابت", "التاب", "لتاب", "لتابه", "لتابت", "بتاب", "بتابه", "نيوتاب", "بنيوتاب", "لنيوتاب",
              "نوتاب", "بنوتاب", "لنوتاب", "عالتاب", "بالتاب", "تبويب", "التبويب", "بتبويب", "لتبويب", "بالتبويب",
              "tab", "tabs", "newtab"}
_BROWSER_PHRASE = re.compile(r"(?<!\S)(?:بال|بـ|ب|ال)?(?:جوجل كروم|غوغل كروم|google chrome|موزيلا فايرفوكس|mozilla firefox)(?!\S)")
_SITE_FILLERS = {"جديد", "جديده", "a", "an", "in", "on", "the", "with", "for", "of", "في", "فيه", "فيها", "علي", "ع",
                 "عل", "ب", "موقع", "بموقع", "الموقع", "لموقع", "site", "website", "web", "page", "صفحه", "channel",
                 "قناه", "بقناه", "and", "و", "new", "نيو"}


_BROWSER_NAMES = {"chrome", "firefox", "browser", "كروم", "الكروم", "بالكروم", "بكروم", "فايرفوكس", "الفايرفوكس",
                  "المتصفح", "متصفح", "بالمتصفح"}


def _browser_in(t: str) -> str:
    """'chrome' / 'firefox' when the text names that browser."""
    if re.search(r"كروم|chrome", t):
        return "chrome"
    if re.search(r"فايرفوكس|فيرفوكس|firefox", t):
        return "firefox"
    return ""


def _keep_target(t: str) -> str:
    """'خلتابت اليوتيوب لحالها بس' -> 'youtube'; '' for the current tab."""
    words = []
    for w in t.split():
        w = re.sub(r"^(?:خلي|خل|اترك|ابقي)(?=\S)", "", w)
        if w in _TAB_WORDS or w in _SITE_FILLERS or w in {
                "خلي", "خلت", "خليلي", "اترك", "تبع", "اللي", "الي", "فيه", "فيها", "لحالها", "لحاله", "لوحدها", "بس",
                "فقط", "only", "alone", "keep", "open", "مفتوح", "مفتوحه", "the", "one", "واحد", "وحده", "هاد", "هذا",
                "هاي", "this", "current", "الحالي", "الموجود"}:
            continue
        words.append(w)
    name = " ".join(words)
    site = _site(name)
    return site[0] if site else name


def _tab_or_site(t: str) -> list[Step] | None | bool:
    """Steps for a tab/website target; None when it isn't one; False when it mentions a tab
    but names nothing known (let the planner try: "the tab that has the picture")."""
    words = t.split()
    has_tab = any(w in _TAB_WORDS for w in words)
    browser = _browser_in(t) if has_tab else ""
    if has_tab:
        words = _BROWSER_PHRASE.sub(" ", t).split()
    rest = [w for w in words if w not in _TAB_WORDS and w not in _SITE_FILLERS
            and not (has_tab and w in _BROWSER_NAMES)]  # "a new tab in chrome": the browser is context
    if has_tab and not rest:
        # "افتح نوتاب في جوجل كروم": bring that browser forward first, so ctrl+t lands in it.
        return ([Step("switch_window", target=browser)] if browser else []) + [Step("key", keys="ctrl+t")]
    if not rest or (not has_tab and len(rest) == len(words)):
        return None  # nothing was stripped: an ordinary app name
    name = " ".join(rest)
    url = _url_like(name)
    if url:
        return [Step("open_url", text=url)]
    site = _site(name)
    if site:
        return [Step("open_url", text=site[1])]
    return False if has_tab else None


# "في كروم ابحث عن …", "in chrome search for …", "عالتاب الموجود افتح …": the browser is context.
_BROWSER_CONTEXT = re.compile(
    r"^(?:(?:في|ب|بال|علي|عل|ع|داخل|جوا|جوه|من)\s*(?:ال)?(?:جوجل كروم|جوجل|كروم|المتصفح|متصفح|فايرفوكس|البراوزر|براوزر)|"
    r"in (?:google )?chrome|in firefox|in the browser|"
    r"(?:عال|علي ال|في ال|بال)تاب(?: الموجود| الحالي| هاد| هذا)?(?: حاليا| هلا| هلق)?|"
    r"(?:in|on) (?:this|the current|the) tab)\s+(?=\S)")


_SEARCH_VERB = (r"(?:ابحث|ابحثلي|ابحث لي|بحث|بحثلي|بحث لي|دور|دورلي|دور لي|فتش|فتشلي|search|search for|look up)")
# "في اليوتيوب", "باليوتيوب", "عاليوتيوب", "في تابت في تبويب اليوتيوب", "on youtube", "in the youtube tab"
_YT_PLACE = (r"(?:(?:(?:في|ب|علي|ع|عل|on|in)\s*)?(?:(?:ال|بال|عال)?(?:تاب|تابت|تبويب)\s+(?:(?:تبع|في|ب|علي)\s+)?)*"
             r"(?:ال|بال|عال|لل)?(?:يوتيوب|يوتوب)|(?:on |in )?(?:the )?youtube(?: tab)?)")

_PLURAL_TABS = r"(?:التابات|تابات|التابتين|تابتين|التبويبات|تبويبات|التابين|tabs)"
_ANY_TAB = rf"(?:{_PLURAL_TABS}|(?:ال)?تاب|(?:ال)?تبويب|tab)"
_EXCEPT = r"(?:الا|غير|ما عدا|عدا|بس|except|but|other than|apart from|خلي|خلت|خليلي|اترك|خل)"
_CLOSE_TABS = re.compile(
    rf"{_CLOSE_VERBS} (?P<all>(?:كل|باقي|بقيه|جميع|all|all the|the|all other|other|the other) )?(?:ال)?{_ANY_TAB}"
    rf"(?: (?:هذول|هدول|هاي|هذه|التانيه|الثانيه|الباقيه|التانيين|الثانيين|others?))*"
    rf"(?:\s+(?:و)?(?P<except>{_EXCEPT})(?P<keep>(?:\s|(?=\S)).*))?")
_KEEP_ONLY = re.compile(r"(?:ا?ت?خلي|خليلي|خلي لي|keep|leave)(?: لي)? (?P<keep>.+)")
_ONLY = r"(?<!\S)(?:بس|فقط|only|just|واحد|وحده|one)(?!\S)"


def _tab_commands(n: str) -> list[Step] | None:
    """Browser tab commands said the way people say them:
    "سكر كل التابات الا اليوتيوب", "سكر التابتين هذول الا خلتابت اليوتيوب لحالها بس",
    "close all tabs except youtube", "خلي بس تاب واحد", "روح على تاب اليوتيوب",
    "ارجع لجوجل كروم على اليوتيوب", "سكر تاب اليوتيوب"."""
    m = _CLOSE_TABS.fullmatch(n)
    if m:
        plural = re.search(_PLURAL_TABS, n) is not None
        if m.group("except") is not None:
            return [Step("close_other_tabs", target=_keep_target(m.group("keep") or ""))]
        if re.match(r"(?:باقي|بقيه|other|the other|all other) ", m.group("all") or "") or \
                re.search(r"التانيه|الثانيه|الباقيه|التانيين|الثانيين|others", n):
            return [Step("close_other_tabs", target="")]
        if plural or m.group("all"):
            return []  # "close all tabs": which window? not a rule; the planner may ask
    m = re.fullmatch(rf"{_CLOSE_VERBS} (?:ال)?(?:تاب|تبويب|tab) (?:(?:تبع|of|the) )?(?P<t>.+)", n) or \
        re.fullmatch(rf"{_CLOSE_VERBS} (?:the )?(?P<t>(?!this |that |the |current ).+?) tab", n)
    if m and _keep_target(m.group("t")) and not re.fullmatch(_WINDOW_WORDS, m.group("t")):
        return [Step("switch_tab", target=_keep_target(m.group("t"))), Step("key", keys="ctrl+w")]
    m = _KEEP_ONLY.fullmatch(n)
    if m and re.search(_ANY_TAB, n) and re.search(_ONLY, n):
        return [Step("close_other_tabs", target=_keep_target(m.group("keep")))]
    m = re.fullmatch(rf"{_SWITCH_VERBS}(?: {_SWITCH_PREP})? (?P<t>.+)", n)
    if m:
        t = m.group("t")
        browser = _browser_in(t)
        on = re.fullmatch(r"(?P<b>.+?) (?:علي|عل|ع|في|ب|on|to) (?:(?:ال)?(?:تاب|تبويب|tab) )?(?P<s>.+)", t)
        if browser and on and _site(on.group("s")):
            return [Step("switch_window", target=browser), Step("switch_tab", target=_site(on.group("s"))[0])]
        if any(w in _TAB_WORDS for w in t.split()):
            name = _keep_target(t)
            if name and name not in _BROWSER_NAMES:
                return [Step("switch_tab", target=name)]
    return None


def _folder(t: str) -> str | None:
    t = re.sub(r"^(?:the|my)\s+", "", t.strip())
    return _FOLDER_INDEX.get(t) or _FOLDER_INDEX.get(re.sub(r"\s+folder$", "", t))


def parse_clause(original: str, *, from_voice: bool = False) -> list[Step] | None:
    """One clause -> steps, or None when it is not fully understood."""
    return _with_original(_parse_clause(original, from_voice=from_voice), original)


def _parse_clause(original: str, *, from_voice: bool = False) -> list[Step] | None:
    o = original.strip()
    light, idx = light_map(o)
    n = strip_fillers(normalize(o))
    if not n:
        return None

    # 1. Typing: cut the text from the original so it is typed exactly.
    lead = _LEAD_RE.match(light + " ")
    start = min(lead.end(), len(light)) if lead else 0
    m = _TYPE_RE.match(light[start:])
    if m:
        text = o[idx[start + m.start("text")]:].strip()
        if len(text) >= 2 and text[0] in "\"'«“‘" and text[-1] in "\"'»”’":
            text = text[1:-1]
        elif from_voice and text.endswith((".", "۔")) and not text.endswith(".."):
            text = text[:-1]
        return [Step("type", text=text)] if text else None

    for pattern, message in _UNSUPPORTED:
        if pattern.search(n):
            raise PlanError(message)

    # Browser context first ("في كروم ابحث عن الأخبار"): understand the rest on its own.
    ctx = _BROWSER_CONTEXT.match(n)
    if ctx:
        # Drop the same number of words from the original (prefix words have no punctuation),
        # so URLs and typed text in the rest keep their exact spelling.
        k = len(n[:ctx.end()].split())
        tail = " ".join(o.split()[k:])
        rest = _parse_clause(tail, from_voice=from_voice) if tail and tail != o else None
        if rest:
            browser = _browser_in(n[:ctx.end()])
            if browser and rest[0].kind in ("key", "scroll", "click", "type", "switch_tab", "close_other_tabs"):
                rest = [Step("switch_window", target=browser)] + rest
            return rest

    # 2. Whole-phrase tables.
    if n in _DESCRIBE:
        return [Step("describe_screen")]
    if n in _TIME:
        return [Step("tell_time")]
    if n in _VOLUME_INDEX:
        return [Step("volume", direction=_VOLUME_INDEX[n])]
    if n in _SHORTCUT_INDEX:
        return [Step("key", keys=_SHORTCUT_INDEX[n])]

    # 3. Wait.
    m = re.fullmatch(r"(?:wait|pause|hold on|استني|استنا|انتظر|انطر|نطر|ستني)(?: (?:for )?(?:a )?(\S+)?)?(?: (seconds?|secs?|s|ثانيه|ثواني|ثانيتين|لحظه|شوي|moment|second|بس))?", n)
    if m:
        num = _number(m.group(1) or "") if m.group(1) else None
        unit = m.group(2) or ""
        if m.group(1) and num is None and m.group(1) not in ("شوي", "لحظه", "moment", "second", "bit", "ثانيه", "ثانيتين"):
            return None
        seconds = num if num is not None else (2 if "ثانيتين" in (m.group(1) or "", unit) else 1)
        if "ثانيتين" == m.group(1):
            seconds = 2
        return [Step("wait", amount=min(int(seconds), 30) * 1000)]

    # 4a. Browser tabs.
    tabs = _tab_commands(n)
    if tabs is not None:
        return tabs

    # 4. Window operations.
    if re.fullmatch(rf"(?:minimi[sz]e|hide|صغر|صغرلي|خبي|خبيلي|اخفي)(?: {_WINDOW_WORDS})?", n) or re.fullmatch(
        r"(?:نزل|نزللي) (?:الشباك|النافذه|هاد الشباك|هالشباك)", n
    ):
        return [Step("minimize_window")]
    if re.fullmatch(rf"(?:maximi[sz]e|كبر|كبرلي|وسع|وسعلي)(?: {_WINDOW_WORDS})?", n):
        return [Step("maximize_window")]
    m = re.fullmatch(rf"{_CLOSE_VERBS}(?: (?P<what>.+))?", n)
    if m:
        what = (m.group("what") or "").strip()
        if not what or re.fullmatch(_WINDOW_WORDS, what):
            return [Step("close_window")]
        what = re.sub(r"\s+(?:كله|كلو|كلها|كلهم|بالكامل|كامل|كليا|completely|entirely|all)$", "", what)
        what = _clean_target(what)
        if not what or re.fullmatch(_WINDOW_WORDS, what):
            return [Step("close_window")]
        if what in ("tab", "التاب", "the tab"):
            return [Step("key", keys="ctrl+w")]
        return [Step("close_window", target=what)]

    # 5. Double / right click before press.
    m = re.fullmatch(rf"{_DOUBLE}(?: (?:علي|ع|on))? (?P<t>.+)", n)
    if m:
        return [Step("click", target=_strip_element_words(m.group("t")), button="double")]
    m = re.fullmatch(rf"{_RIGHT}(?: (?:علي|ع|on))? (?P<t>.+)", n)
    if m:
        return [Step("click", target=_strip_element_words(m.group("t")), button="right")]

    # 6. Press a key, or click an element.
    m = re.fullmatch(rf"{_CLICK_VERBS}(?: (?P<t>.+))?", n)
    if m and m.group("t"):
        target = m.group("t")
        keys = parse_keys(target)
        if keys:
            return [Step("key", keys=keys)]
        if target in _SHORTCUT_INDEX and _SHORTCUT_INDEX[target] in ("Return",):
            return [Step("key", keys="Return")]
        el = _strip_element_words(target)
        return [Step("click", target=el)] if el else None
    keys = parse_keys(n) if len(n.split()) <= 4 and any(w in n for w in ("+", "ctrl", "كنترول", "alt", "shift", "شفت", "control")) else None
    if keys:
        return [Step("key", keys=keys)]
    if n in ("enter", "انتر", "escape", "اسكيب", "tab", "تاب"):
        return [Step("key", keys=parse_keys(n) or "Return")]

    # 7. Scrolling.
    s = _scroll(n)
    if s:
        return [s]

    # 8. Web search.
    m = re.fullmatch(rf"(?:search|search on|search in|{_SEARCH_VERB}) {_YT_PLACE} (?:(?:عن|علي|for|about) )?(?P<q>.+)", n) or \
        re.fullmatch(rf"(?:search youtube for|search on youtube for)\s+(?P<q>.+)", n) or \
        re.fullmatch(rf"(?:{_SEARCH_VERB}) (?:عن|علي|for|about) (?P<q>.+?) {_YT_PLACE}", n)
    if m:
        q = _original_span(original, m.group("q"))
        if normalize(q) in ("the", "a", "ال", "it", ""):  # "search for the YouTube" = go to YouTube
            return [Step("open_url", text=SITES["youtube"][0])]
        return [Step("open_url", text="https://www.youtube.com/results?search_query=" + _quote(q))]
    m = re.fullmatch(r"(?:search (?:the web |the internet |google |online )?for|google|look up|search|"
                     r"ابحث عن|ابحث علي|ابحثلي عن|ابحثلي علي|دور علي|دورلي علي|دورلي عن|فتش عن|فتش علي|فتشلي علي|"
                     r"بحث عن|بحثلي عن|بحث لي عن|ابحث لي عن|ابحث لي علي|دور لي علي|دور لي عن|دور عن|"
                     r"جوجل|ابحث في جوجل عن|ابحث بجوجل عن|دور بجوجل علي|دورلي بجوجل علي|ابحث في النت عن|دور بالنت علي)"
                     r"\s+(?P<q>.+)", n)
    if m:
        q = re.sub(r"(?:\s+(?:في|ب|علي|ع|عن|من|on|in|at|for))+$", "", m.group("q"))
        q = _original_span(original, q) if q else q
        return [Step("search_web", text=q)] if q else None

    # 9. Open folder / URL / site / app.
    url_m = re.search(r"(https?://\S+|(?<![\w.])(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|dev|edu|gov|jo|"
                      r"sa|ae|eg|uk|de|ai|app|co)(?:/\S*)?)", o.lower())
    if url_m and re.match(rf"(?:{_OPEN_VERBS}|{_SWITCH_VERBS})(?: {_SWITCH_PREP})?\s", n + " "):
        return [Step("open_url", text=_url_like(url_m.group(1).rstrip(".,،")) or url_m.group(1))]
    m = re.fullmatch(rf"{_OPEN_VERBS}(?: (?P<t>.+))?", n)
    if m and m.group("t"):
        t = _clean_target(m.group("t"))
        t = re.sub(r"^(?:folder|directory|مجلد|ملف)\s+(?=\S)", "", t) if _folder(re.sub(r"^(?:folder|directory|مجلد|ملف)\s+", "", t)) else t
        folder = _folder(t)
        if folder:
            return [Step("open_path", target=folder)]
        url = _url_like(t)
        if url:
            return [Step("open_url", text=url)]
        site = _site(t)
        if site:
            name, url = site
            return [Step("open_app", target=name, extra={"fallback_url": url})]
        tab = _tab_or_site(t)
        if tab is not None:
            return tab or None
        if t and len(t.split()) <= 5:
            return [Step("open_app", target=t)]
        return None

    # 10. Switch to a window.
    m = re.fullmatch(rf"{_SWITCH_VERBS}(?: {_SWITCH_PREP})? (?P<t>.+)", n)
    if m:
        t = _clean_target(m.group("t"))
        t = re.sub(r"^(?:عال|عل)(?=\S)", "ال", t)
        url = _url_like(t)
        if url:
            return [Step("open_url", text=url)]
        site = _site(t)
        if site:
            name, url = site
            return [Step("switch_window", target=name, extra={"fallback_url": url})]
        folder = _folder(t)
        if folder:
            return [Step("open_path", target=folder)]
        if t and len(t.split()) <= 5:
            return [Step("switch_window", target=t)]
    return None


def _strip_element_words(t: str) -> str:
    prev = None
    t = t.strip()
    while prev != t:
        prev = t
        t = re.sub(rf"^{_ELEMENT_WORDS}", "", t + " ").strip()
    t = re.sub(r"\s+(?:button|link|tab|icon|menu|option|زر|الزر|رابط|ايقونه)$", "", t)
    return t.strip()


def _quote(q: str) -> str:
    from urllib.parse import quote_plus

    return quote_plus(q.strip())


def _original_span(original: str, target: str) -> str:
    """The words of `original` that normalize to `target` (keeps the user's spelling), else `target`."""
    want = target.split()
    words = original.strip().split()
    norm = [normalize(w) for w in words]
    for i in range(len(words) - len(want) + 1):
        window = norm[i:i + len(want)]
        if all(a == b or strip_article(a) == strip_article(b) for a, b in zip(window, want)):
            return " ".join(words[i:i + len(want)]).strip(" .،,؟?!\"'«»")
    return target


def _with_original(steps: list[Step] | None, original: str) -> list[Step] | None:
    for s in steps or []:
        if s.kind in ("click", "open_app", "switch_window", "close_window") and s.target:
            s.target = _original_span(original, s.target)
    return steps


def _original_tail(original: str, normalized_tail: str) -> str:
    """The last len(words) words of the original clause (keeps Arabic as written)."""
    count = len(normalized_tail.split())
    words = original.strip().split()
    tail = " ".join(words[-count:]) if count <= len(words) else normalized_tail
    return tail.strip(" .،,؟?!")


# ----------------------------------------------------------------- full command
def split_clauses(text: str) -> list[str]:
    """Split on 'then', 'ثم', 'وبعدين', ', ', 'and', and Arabic 'و' + verb."""
    parts = [p.strip() for p in _SPLIT_MARKERS.split(text) if p and p.strip()]
    # "واكتب" -> "اكتب": the conjunction is glued to the verb in Arabic.
    return [re.sub(r"^و(?=[\u064B-\u0652]*(?:ا|أ|إ)?(?:ضغط|فتح|كتب|روح|سكر|نزل|طلع|حفظ|كبس|دوس|نسخ|لصق|ستن|نتظر|مرر|بدل|"
                   r"رجع|شغل|صغر|كبر|حدد|علي|وطي|كتم|بحث|دور))", "", p) for p in parts]


def parse(text: str, *, from_voice: bool = False) -> list[Step] | None:
    """The whole command -> steps, or None (send it to the planner)."""
    text = text.strip()
    if not text:
        return None
    # Whole-phrase entries first: some contain words that also split clauses
    # ("الصفحة اللي بعدها" = the next page, while "بعدها" alone means "then").
    whole = strip_fillers(normalize(text.rstrip(".!؟?،,")))
    if whole in _SHORTCUT_INDEX:
        return [Step("key", keys=_SHORTCUT_INDEX[whole])]
    if whole in _VOLUME_INDEX:
        return [Step("volume", direction=_VOLUME_INDEX[whole])]
    clauses = split_clauses(text)
    steps: list[Step] = []
    cursor = 0
    i = 0
    while i < len(clauses):
        clause = clauses[i]
        pos = text.find(clause, cursor)
        cursor = pos + len(clause) if pos >= 0 else cursor
        got = parse_clause(clause, from_voice=from_voice)
        if got and got[-1].kind == "type" and pos >= 0:
            # Typed text runs to the end of the command unless what follows a
            # boundary parses as a non-typing command ("…then press enter").
            j = i + 1
            while j < len(clauses):
                nxt = parse_clause(clauses[j], from_voice=from_voice)
                if nxt and all(s.kind in ("key", "click", "open_app", "switch_window", "scroll", "close_window",
                                          "wait") for s in nxt):
                    break
                j += 1
            end = text.find(clauses[j], cursor) if j < len(clauses) else len(text)
            merged = text[pos:end if end >= 0 else len(text)].rstrip()
            if j < len(clauses):
                merged = re.sub(r"\s*(?:,|،)?\s*(?:and then|then|after that|and|ثم|وبعدين|بعدين|وبعدها|بعدها|"
                                r"وبعد هيك|بعد هيك|و)\s*$", "", merged)
                cursor = end
            else:
                cursor = len(text)
            got = parse_clause(merged, from_voice=from_voice) or got
            steps.extend(got)
            i = j
            continue
        if not got:
            return None
        steps.extend(got)
        i += 1
    return steps or None


def is_stop(text: str) -> bool:
    return normalize(text).strip() in STOP_WORDS
