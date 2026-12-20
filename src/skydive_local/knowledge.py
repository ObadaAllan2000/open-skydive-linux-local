"""Local retrieval of Jordanian phrasings and the user's own corrections (RAG, no network).

Two small stores of "said this → meant that" pairs:

* the built-in Jordanian/Levantine phrase list (`data/jordanian_commands.json`);
* the user's personal memory (`~/.local/state/openskydive-local/memory.jsonl`), learned
  when they correct a transcript before running it, confirm an "Understood as …" guess, or
  teach a phrase explicitly.

They are searched with character n-gram TF-IDF over accent-folded text (so "صكّر"/"سكر",
"زيدلي"/"زيدليي" land close), then checked with the Arabic-aware edit similarity of
`voicefix`. They are used in three ways:

1. `recall()`: the user taught/corrected this exact phrase before → use what they meant;
2. `lookup()`: a close dialect phrase is known → use its plain form (rules then parse it);
3. `examples()`: the nearest known phrases, with their steps, as few-shot examples in the
   local planner's prompt when nothing above matched.

Whatever is retrieved is only a *command text*: it still goes through the rules, the
safety review and every confirmation, exactly as if the user had typed it.
"""

from __future__ import annotations

import json
import math
import threading
import time
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from pathlib import Path

from . import intents
from .config import STATE_DIR
from .textnorm import normalize
from .voicefix import fold, similarity

MEMORY_FILE = STATE_DIR / "memory.jsonl"
MAX_MEMORY = 2000


@dataclass(frozen=True)
class Entry:
    say: str
    means: str
    source: str  # "jordanian" | "memory"


@dataclass
class Hit:
    entry: Entry
    score: float  # 0..1 edit similarity of what was said to entry.say
    cosine: float  # retrieval score


def folded(text: str) -> str:
    """Normalized, accent-folded form used for matching."""
    words = []
    for w in normalize(text).split():
        if len(w) > 3 and w.startswith("ال"):
            w = w[2:]
        words.append(fold(w))
    return " ".join(words)


def _grams(text: str) -> Counter:
    t = f" {text} "
    c: Counter = Counter()
    for n in (2, 3, 4):
        for i in range(len(t) - n + 1):
            c[t[i:i + n]] += 1
    return c


class Index:
    """Character n-gram TF-IDF with cosine similarity: small, pure Python, rebuilt in ms."""

    def __init__(self, entries: list[Entry]):
        self.entries = entries
        self.keys = [folded(e.say) for e in entries]
        grams = [_grams(k) for k in self.keys]
        df: Counter = Counter()
        for g in grams:
            df.update(g.keys())
        n = len(entries) or 1
        self.idf = {g: math.log((1 + n) / (1 + d)) + 1.0 for g, d in df.items()}
        self.vecs = [self._vec(g) for g in grams]

    def _vec(self, grams: Counter) -> dict[str, float]:
        v = {g: (1 + math.log(c)) * self.idf.get(g, math.log(len(self.entries) + 1) + 1.0) for g, c in grams.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {g: x / norm for g, x in v.items()}

    def search(self, text: str, k: int = 5) -> list[Hit]:
        key = folded(text)
        if not key:
            return []
        q = self._vec(_grams(key))
        scored = []
        for i, v in enumerate(self.vecs):
            cos = sum(x * v.get(g, 0.0) for g, x in q.items())
            if cos > 0:
                scored.append((cos, i))
        scored.sort(reverse=True)
        return [Hit(self.entries[i], similarity(key, self.keys[i]), cos) for cos, i in scored[:k]]


@lru_cache(maxsize=1)
def builtin_entries() -> tuple[Entry, ...]:
    raw = resources.files("skydive_local").joinpath("data/jordanian_commands.json").read_text("utf-8")
    return tuple(Entry(e["say"], e["means"], "jordanian") for e in json.loads(raw)["entries"])


def understood(text: str) -> bool:
    """True when the rules understand `text` (or it is a stop word): only such texts are stored."""
    return intents.parse(text, from_voice=True) is not None or intents.is_stop(text)


class Knowledge:
    def __init__(self, memory_file: Path | None = MEMORY_FILE, *, builtin: bool = True):
        self.memory_file = memory_file
        self._lock = threading.Lock()
        self._builtin = list(builtin_entries()) if builtin else []
        self._memory: dict[str, Entry] = {}  # folded heard -> entry (latest wins)
        self._load()
        self._rebuild()

    # ------------------------------------------------------------ stores
    def _load(self) -> None:
        if not self.memory_file or not self.memory_file.exists():
            return
        for line in self.memory_file.read_text("utf-8").splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r.get("forget"):
                self._memory.pop(folded(r.get("heard", "")), None)
            elif r.get("heard") and r.get("meant"):
                self._memory[folded(r["heard"])] = Entry(r["heard"], r["meant"], "memory")

    def _rebuild(self) -> None:
        self._mem_index = Index(list(self._memory.values()))
        self._all_index = Index(list(self._memory.values()) + self._builtin)

    @property
    def memory(self) -> list[Entry]:
        return list(self._memory.values())

    def remember(self, heard: str, meant: str, *, how: str = "") -> bool:
        """Store "when I say `heard` I mean `meant`". Only kept when `meant` is a command the
        rules understand and differs from what was heard; returns whether it was stored."""
        heard, meant = heard.strip(), meant.strip()
        if not heard or not meant or len(heard) > 200 or len(meant) > 200:
            return False
        if folded(heard) == folded(meant) or not understood(meant):
            return False
        with self._lock:
            key = folded(heard)
            old = self._memory.get(key)
            if old is not None and old.means == meant:
                return True
            self._memory[key] = Entry(heard, meant, "memory")
            self._write({"heard": heard, "meant": meant, "how": how, "t": round(time.time())})
            self._rebuild()
        return True

    def forget(self, heard: str) -> bool:
        with self._lock:
            if self._memory.pop(folded(heard), None) is None:
                return False
            self._write({"heard": heard, "forget": True, "t": round(time.time())})
            self._rebuild()
        return True

    def _write(self, record: dict) -> None:
        if not self.memory_file:
            return
        self.memory_file.parent.mkdir(parents=True, exist_ok=True)
        lines = self.memory_file.read_text("utf-8").splitlines() if self.memory_file.exists() else []
        lines.append(json.dumps(record, ensure_ascii=False))
        if len(lines) > MAX_MEMORY * 2:  # compact: keep only live entries
            lines = [json.dumps({"heard": e.say, "meant": e.means, "how": "kept"}, ensure_ascii=False)
                     for e in list(self._memory.values())[-MAX_MEMORY:]]
        tmp = self.memory_file.with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + "\n", "utf-8")
        tmp.replace(self.memory_file)

    # ------------------------------------------------------------ queries
    def recall(self, text: str, *, min_score: float = 0.9) -> Hit | None:
        """What the user said they meant by (nearly) this exact phrase before."""
        key = folded(text)
        e = self._memory.get(key)
        if e is not None:
            return Hit(e, 1.0, 1.0)
        hits = self._mem_index.search(text, k=3)
        return _confident(hits, min_score)

    def lookup(self, text: str, *, min_score: float = 0.8) -> Hit | None:
        """A known phrase (personal or Jordanian) that is close enough to be what was meant."""
        return _confident(self._all_index.search(text, k=5), min_score)

    def examples(self, text: str, k: int = 3, *, min_cosine: float = 0.2) -> list[tuple[str, list]]:
        """Nearest known phrases with the steps their plain form means, for the planner prompt."""
        out, seen = [], set()
        for h in self._all_index.search(text, k=k * 3):
            if h.cosine < min_cosine or h.entry.means in seen:
                continue
            steps = intents.parse(h.entry.means, from_voice=True)
            if not steps:
                continue
            seen.add(h.entry.means)
            out.append((h.entry.say, steps))
            if len(out) == k:
                break
        return out


_PLAN_FIELDS = ("target", "text", "keys", "direction", "amount")


def example_line(say: str, steps) -> str:
    """One few-shot example in the planner's own answer format."""
    plan = []
    for s in steps:
        d = {"action": s.kind}
        for f in _PLAN_FIELDS:
            v = getattr(s, f, None)
            if v:
                d[f] = v
        plan.append(d)
    return f"\"{say}\" -> " + json.dumps({"steps": plan, "reply": ""}, ensure_ascii=False, separators=(",", ":"))


def _confident(hits: list[Hit], min_score: float) -> Hit | None:
    """The best hit by edit similarity, if it is close enough and no different meaning is about
    as close (an ambiguous guess is worse than asking the planner)."""
    if not hits:
        return None
    hits = sorted(hits, key=lambda h: h.score, reverse=True)
    best = hits[0]
    if best.score < min_score:
        return None
    for other in hits[1:]:
        if other.entry.means != best.entry.means and best.score - other.score < 0.05:
            return None
    return best


_default: Knowledge | None = None
_default_lock = threading.Lock()


def default() -> Knowledge:
    global _default
    with _default_lock:
        if _default is None:
            _default = Knowledge()
        return _default
