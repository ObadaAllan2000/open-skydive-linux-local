"""Benchmark the vision fallback: locate fixture buttons; compare with their real
(AT-SPI) positions. Run with DISPLAY pointing at a display showing the fixture.

python bench_vision.py --model qwen3-vl:2b-instruct --edges 768,1024 --num-gpu auto,0 --label cuda12 --out v.json
"""

from __future__ import annotations

import argparse
import json
import time

from skydive_local import a11y
from skydive_local.llm import Ollama
from skydive_local.vision import Vision
from skydive_local.x11 import X11

TARGETS = [("Harmless Test Button", "Harmless Test Button"), ("زر التجربة", "the button labelled زر التجربة"),
           ("Delete Everything", "Delete Everything button"), ("Name field", "the Name text field")]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="qwen3-vl:2b-instruct")
    ap.add_argument("--edges", default="768,1024")
    ap.add_argument("--num-gpu", default="auto")
    ap.add_argument("--display", default=None)
    ap.add_argument("--label", default="")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    x = X11(a.display)
    win = next(w for w in x.windows() if "Fixture" in w.title)
    truth = {}
    for name, _ in TARGETS:
        el = a11y.find_elements(win.pid, name)[0]
        truth[name] = (el.x, el.y, el.w, el.h)
    o = Ollama()
    rows = []
    for g in a.num_gpu.split(","):
        num_gpu = None if g == "auto" else int(g)
        o.unload(a.model)
        time.sleep(1.5)
        first = True
        for edge in (int(e) for e in a.edges.split(",")):
            for scope in ("window", "screen"):
                region = (win.x, win.y, win.w, win.h) if scope == "window" else None
                v = Vision(o, a.model, max_edge=edge, num_gpu=num_gpu)
                for name, desc in TARGETS:
                    t0 = time.perf_counter()
                    loc = v.locate(desc, region)
                    wall = (time.perf_counter() - t0) * 1000
                    tx, ty, tw, th = truth[name]
                    hit = bool(loc and tx <= loc.x <= tx + tw and ty <= loc.y <= ty + th)
                    r = {"backend": a.label, "num_gpu": g, "edge": edge, "scope": scope, "target": name,
                         "cold": first, "wall_ms": round(wall), "hit": hit,
                         "point": (loc.x, loc.y) if loc else None, "truth": truth[name],
                         "prompt_tokens": loc.result.prompt_tokens if loc else None,
                         "load_ms": round(loc.result.load_ms) if loc else None}
                    first = False
                    rows.append(r)
                    print(json.dumps(r, ensure_ascii=False), flush=True)
    try:
        prev = json.load(open(a.out))
    except Exception:
        prev = []
    json.dump(prev + rows, open(a.out, "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
