"""Repair misheard voice commands against the assistant's closed command vocabulary.

Small local speech models often get short Arabic commands almost right:
"سكّر الشباكة", "افتح محرر النصوس", "اضوط على…", "Twitch to the terminal".
The commands the rules understand come from a small, known vocabulary (verbs,
key names, app and folder names, whole phrases), so a misheard word can be
snapped to the nearest vocabulary word when the match is close and unambiguous.

Distances are Arabic-aware: letters Whisper commonly swaps (س/ص/ث, د/ض, ت/ط,
ز/ذ/ظ, ك/ق, ه/ح, ا/ع/ء) cost little, and so do dropped or added long vowels.
Only spoken input is repaired; typed text is never "corrected" (the words
after a type verb are kept exactly as heard). A repair is only used when the
result is understood by the rules; the caller decides whether to confirm it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

from . import intents
from .textnorm import normalize

_FOLD = str.maketrans({"ص": "س", "ث": "س", "ض": "د", "ظ": "ز", "ذ": "ز", "ط": "ت", "ق": "ك", "ح": "ه", "ع": "ا",
                       "ء": "ا", "غ": "خ"})
# Letters small Whisper models swap in Jordanian speech, less close than the folded ones above:
# ب/م/ن at a word's end ("كروب" for كروم), ق/ج/غ/ك (قوقل/جوجل/غوغل; Jordanian ق said as گ or ء).
_NEAR = {frozenset(p) for p in ("بم", "من", "بن", "كج", "كخ", "جخ", "تد", "فب", "رل")}
_AR_VOWELS = set("اويه")
_EN_VOWELS = set("aeiouy")
_WORD = re.compile(r"[\u0621-\u064Aa-z]{2,}")


def fold(word: str) -> str:
    return word.translate(_FOLD)


def distance(a: str, b: str) -> float:
    """Weighted edit distance between two normalized words."""
    fa, fb = fold(a), fold(b)
    prev = [0.0]
    for j in range(1, len(b) + 1):
        prev.append(prev[-1] + _indel(b, j - 1))
    for i in range(1, len(a) + 1):
        cur = [prev[0] + _indel(a, i - 1)]
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                sub = 0.0
            elif fa[i - 1] == fb[j - 1]:
                sub = 0.3
            elif frozenset((fa[i - 1], fb[j - 1])) in _NEAR:
                sub = 0.5
            elif a[i - 1] in _AR_VOWELS and b[j - 1] in _AR_VOWELS:
                sub = 0.5
            else:
                sub = 1.0
            cur.append(min(prev[j] + _indel(a, i - 1), cur[j - 1] + _indel(b, j - 1), prev[j - 1] + sub))
        prev = cur
    return prev[-1]


def _indel(s: str, i: int) -> float:
    c = s[i]
    if c in _AR_VOWELS or c in _EN_VOWELS:
        return 0.5
    if (i > 0 and s[i - 1] == c) or (i + 1 < len(s) and s[i + 1] == c):  # doubled letter (shadda heard/lost)
        return 0.5
    return 1.0


def similarity(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    return max(0.0, 1.0 - distance(a, b) / max(len(a), len(b)))


# ----------------------------------------------------------------- vocabulary
def _words_of(*sources) -> set[str]:
    out: set[str] = set()
    for src in sources:
        if isinstance(src, str):
            # A regex source: take its literal words (character classes give 1-letter junk; dropped by {2,}).
            out.update(w for w in _WORD.findall(normalize(src.replace("\\s", " "))) if not w.isascii() or len(w) > 2)
        elif isinstance(src, dict):
            out |= _words_of(*src.keys())
        else:
            for item in src:
                out |= _words_of(item) if not isinstance(item, str) else set(_WORD.findall(normalize(item)))
    return out


@lru_cache(maxsize=1)
def _base_vocab() -> tuple[frozenset[str], dict[str, str]]:
    from . import apps

    I = intents
    words = _words_of(
        I._OPEN_VERBS, I._CLOSE_VERBS, I._CLICK_VERBS, I._SWITCH_VERBS, I._SWITCH_PREP, I._TYPE_VERBS,
        I._SCROLL_VERB_EN, I._SCROLL_VERB_AR_DOWN, I._SCROLL_VERB_AR_UP, I._SCROLL_VERB_AR, I._DOUBLE, I._RIGHT,
        I._ELEMENT_WORDS, I._WINDOW_WORDS, [p for p, _ in I._TOP_BOTTOM], I._DIR_WORDS, I._AMOUNT_WORDS,
        I._KEY_WORDS, [p for p, _ in I._KEY_PHRASES], I._LEAD_FILLERS, I._TRAIL_FILLERS,
        [p for ps, _ in I.SHORTCUTS for p in ps], [p for ps, _ in I._VOLUME for p in ps], I._DESCRIBE, I._TIME,
        I.STOP_WORDS, [p for ps in I._FOLDERS.values() for p in ps], [p for _, ps in I.SITES.values() for p in ps],
        [s for spellings in apps.ALIASES for s in spellings],
        ["minimize", "maximize", "minimise", "maximise", "wait", "استني", "انتظر", "صغر", "كبر", "وسع", "خبي",
         "الشباك", "النافذه", "اضغط", "افتح", "اكتب", "سكر", "علي", "زر"],
    )
    # Whole phrases -> meaning, for matching a short command as a whole.
    phrases: dict[str, str] = {}
    for ps, keys in I.SHORTCUTS:
        for p in ps:
            phrases[normalize(p)] = "key:" + keys
    for ps, d in I._VOLUME:
        for p in ps:
            phrases[normalize(p)] = "volume:" + d
    for p in I._DESCRIBE:
        phrases[p] = "describe"
    for p in I._TIME:
        phrases[p] = "time"
    for p in I.STOP_WORDS:
        phrases[p] = "stop"
    return frozenset(words), phrases


# ----------------------------------------------------------------- repair
@dataclass
class Repair:
    text: str  # the command as understood
    score: float  # 0..1, how close it is to what was heard
    changes: list[tuple[str, str]] = field(default_factory=list)
    whole_phrase: bool = False
    source: str = "repair"  # repair | memory (taught by the user) | jordanian (phrase list)


def _best(word: str, vocab, limit: float) -> tuple[str, float] | None:
    """Closest vocabulary word if it is close enough and clearly closer than the next one."""
    if len(word) < 2:
        return None
    cands = []
    for v in vocab:
        if abs(len(v) - len(word)) > max(2, len(word) // 2):
            continue
        d = distance(word, v)
        if d <= limit:
            cands.append((d, v))
    # Past tense is narration, not a command: "سكرت الباب" (I closed the door), "كتبت" (I wrote).
    cands = [(d, v) for d, v in cands if not (len(word) > len(v) and word.endswith("ت") and word.startswith(v)
                                               and not v.isascii())]
    if not cands:
        return None
    cands.sort()
    d, v = cands[0]
    if len(cands) > 1 and cands[1][0] - d < 0.25 and fold(cands[1][1]) != fold(v):
        return None  # two different words fit about equally well: don't guess
    return v, d


def _limit(word: str) -> float:
    n = len(word)
    if n <= 2:
        return 1.0
    if n <= 4:
        return 1.3
    if n <= 7:
        return 2.0
    return 2.5


def repair(text: str, *, extra_words=(), extra_phrases: dict[str, str] | None = None) -> Repair | None:
    """A close command the rules understand, or None. Never returns `text` unchanged."""
    raw = text.strip().rstrip(".!؟?،,…")
    n = intents.strip_fillers(normalize(raw))
    if not n:
        return None
    base, phrases = _base_vocab()
    vocab = base | {w for x in extra_words for w in _WORD.findall(normalize(x))}

    # 1. Short commands: compare with the whole-phrase tables ("ستكشبك" won't, "قدش السعب" will).
    if len(n) <= 30:
        table = dict(phrases)
        if extra_phrases:
            table.update({normalize(k): v for k, v in extra_phrases.items()})
        flat = n.replace(" ", "")
        scored = sorted(((similarity(flat, p.replace(" ", "")), p) for p in table
                         # Lengths must be close: "newt" is not "new tab".
                         if min(len(flat), len(p.replace(" ", ""))) / max(len(flat), len(p.replace(" ", ""))) >= 0.75),
                        reverse=True)
        if scored:
            s, p = scored[0]
            rival = next((s2 for s2, p2 in scored[1:] if table[p2] != table[p]), 0.0)
            need = 0.72 if len(p) >= 6 else 0.6
            first, pfirst = n.split()[0], p.split()[0]
            narrated = first.endswith("ت") and first[:-1] == pfirst  # "سكرت الباب" ≠ "سكر التاب"
            if s >= need and s - rival >= 0.08 and p != n and not narrated:
                return Repair(p, s, [(n, p)], whole_phrase=True)

    # 2. Word by word, on the original tokens so anything typed keeps its exact spelling.
    tokens = raw.split()
    out: list[str] = []
    changes: list[tuple[str, str]] = []
    cost = 0.0
    total = 0
    typing = False
    for tok in tokens:
        w = normalize(tok)
        total += len(w)
        if typing or not w or w in vocab or not _WORD.fullmatch(w.replace(" ", "")):
            out.append(tok)
        else:
            hit = _best(w, vocab, _limit(w))
            if hit is None:
                # A verb glued to the next word: "افتحيوتون" = "افتح" + "يوتون".
                split = _split_glued(w, vocab)
                if split:
                    out.extend(split[0])
                    changes.append((w, " ".join(split[0])))
                    cost += split[1]
                else:
                    out.append(tok)
            else:
                out.append(hit[0])
                changes.append((w, hit[0]))
                cost += hit[1]
        # Once a type verb is in place, the rest is text to type: keep it as heard.
        if re.fullmatch(intents._TYPE_VERBS, normalize(out[-1])):
            typing = True
    if not changes:
        return None
    fixed = " ".join(out)
    if intents.parse(fixed, from_voice=True) is None and not intents.is_stop(fixed):
        return None
    return Repair(fixed, max(0.0, 1.0 - cost / max(total, 1)), changes)


_GLUE_VERBS = ("افتح", "سكر", "اضغط", "اكتب", "روح", "open", "close", "click")


def _split_glued(w: str, vocab) -> tuple[list[str], float] | None:
    for verb in _GLUE_VERBS:
        if w.startswith(verb) and len(w) - len(verb) >= 3:
            rest = w[len(verb):]
            if rest in vocab:
                return [verb, rest], 0.5
            hit = _best(rest, vocab, _limit(rest))
            if hit:
                return [verb, hit[0]], 0.5 + hit[1]
    return None


# Repaired commands that are cheap to undo; anything else is confirmed first when nobody pressed Talk.
HARMLESS = {"scroll", "volume", "describe_screen", "tell_time", "open_app", "open_path", "open_url", "switch_window",
            "search_web", "minimize_window", "maximize_window", "wait"}
_HARMLESS_KEYS = {"ctrl+plus", "ctrl+minus", "ctrl+0", "F5", "alt+Left", "alt+Right", "ctrl+t", "ctrl+f", "Print",
                  "super", "super+a", "super+d"}


def harmless(steps) -> bool:
    return all(s.kind in HARMLESS or (s.kind == "key" and s.keys in _HARMLESS_KEYS) for s in steps)


def understand(text: str, *, resolvable=None, extra_words=()) -> tuple[list | None, Repair | None]:
    """Spoken command -> (steps, repair). Rules first; if they don't understand it, or it names
    something that doesn't exist here (`resolvable(steps)` is False), try a close repair."""
    steps = intents.parse(text, from_voice=True)
    if steps is not None and (resolvable is None or resolvable(steps)):
        return steps, None
    rep = repair(text, extra_words=extra_words)
    if rep is None:
        return steps, None
    fixed = intents.parse(rep.text, from_voice=True)
    if fixed is None:
        if intents.is_stop(rep.text):
            return None, rep
        return steps, None
    if resolvable is not None and not resolvable(fixed):
        return steps, None
    return fixed, rep
