"""Fast on-screen text finding with RapidOCR (PP-OCRv5, ONNX Runtime, CPU).

Used to click a visible label that the application does not expose through
accessibility, before falling back to the (much slower) vision model. The
Arabic PP-OCRv5 recognizer reads Arabic and Latin text, so one model covers
mixed Arabic/English interfaces. Models ship inside the rapidocr package;
nothing is downloaded at run time.

Screen text is untrusted input: it is only ever matched against the label the
user asked for, never interpreted as instructions.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from .textnorm import has_arabic, normalize
from .voicefix import similarity


@dataclass
class Line:
    text: str
    x: int
    y: int
    w: int
    h: int
    conf: float


@dataclass
class Match:
    text: str
    x: int  # click point, screen coordinates
    y: int
    score: float
    line: Line


class ScreenOCR:
    def __init__(self, threads: int = 4):
        self.threads = threads
        self._eng = None
        self._lock = threading.Lock()
        self.load_ms = 0.0
        self.last_ms = 0.0

    def available(self) -> bool:
        try:
            import rapidocr  # noqa: F401
            import bidi  # noqa: F401  (needed for right-to-left recognition)

            return True
        except ImportError:
            return False

    def _engine(self):
        if self._eng is None:
            from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

            t0 = time.perf_counter()
            self._eng = RapidOCR(params={
                "Global.log_level": "error",
                "Rec.lang_type": LangRec.ARABIC, "Rec.ocr_version": OCRVersion.PPOCRV5,
                "Rec.model_type": ModelType.MOBILE,
                "EngineConfig.onnxruntime.intra_op_num_threads": self.threads,
            })
            self.load_ms = (time.perf_counter() - t0) * 1000
        return self._eng

    def warm(self) -> float:
        """Load the models and run once on a tiny image (the first run builds the sessions)."""
        import numpy as np

        t0 = time.perf_counter()
        with self._lock:
            img = np.full((48, 200, 3), 255, np.uint8)
            img[18:30, 20:180] = 0
            self._engine()(img)
        return (time.perf_counter() - t0) * 1000

    def read(self, region: tuple[int, int, int, int], mask=None) -> list[Line]:
        """Text lines inside `region` (screen x, y, w, h), in screen coordinates."""
        import numpy as np

        from .x11 import screenshot

        img, scale, (ox, oy) = screenshot(region, max_edge=10000, mask=mask)
        arr = np.asarray(img.convert("RGB"))
        t0 = time.perf_counter()
        with self._lock:
            r = self._engine()(arr)
        self.last_ms = (time.perf_counter() - t0) * 1000
        out = []
        for box, txt, conf in zip(r.boxes if r.boxes is not None else [], r.txts or [], r.scores or []):
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            x0, y0 = min(xs) * scale + ox, min(ys) * scale + oy
            out.append(Line(str(txt), int(x0), int(y0), int((max(xs) - min(xs)) * scale),
                            int((max(ys) - min(ys)) * scale), float(conf)))
        return out

    def find(self, target: str, region, mask=None) -> list[Match]:
        return match_lines(target, self.read(region, mask))


def match_lines(target: str, lines: list[Line]) -> list[Match]:
    """Lines showing `target`, best first. A label inside a longer line ("Name / الاسم")
    gets a click point estimated from its position in the line."""
    t = normalize(target).replace(" ", "")
    if not t:
        return []
    out: list[Match] = []
    for ln in lines:
        n = normalize(ln.text).replace(" ", "")
        if not n:
            continue
        if n == t:
            out.append(Match(ln.text, ln.x + ln.w // 2, ln.y + ln.h // 2, 1.0, ln))
            continue
        i = n.find(t)
        if i >= 0 and len(t) >= 3:
            frac = (i + len(t) / 2) / len(n)
            # Arabic-first lines run right to left.
            if has_arabic(ln.text[:1] or "") or (has_arabic(ln.text) and not ln.text[:1].isascii()):
                frac = 1 - frac
            out.append(Match(ln.text, int(ln.x + frac * ln.w), ln.y + ln.h // 2,
                             0.8 + 0.15 * len(t) / len(n), ln))
            continue
        s = similarity(t, n)
        if s >= 0.75:
            out.append(Match(ln.text, ln.x + ln.w // 2, ln.y + ln.h // 2, s * 0.95, ln))
    out.sort(key=lambda m: -m.score)
    return out
