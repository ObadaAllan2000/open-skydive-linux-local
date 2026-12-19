"""Benchmark local Whisper models on tests/linux_local/speech.

For each clip: latency, word/char error rate (after Arabic/English normalization),
and command accuracy = the transcript parses to the same steps as the reference.

python bench_stt.py --models whisper:small,whisper:turbo --modes forced,auto --out bench/stt.json
"""

from __future__ import annotations

import argparse
import json
import resource
import time
from pathlib import Path

from skydive_local import intents
from skydive_local.stt import Transcriber, read_wav
from skydive_local.textnorm import normalize

ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "tests/linux_local/speech"


def edit_distance(a: list, b: list) -> int:
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def steps_of(text: str):
    try:
        s = intents.parse(text, from_voice=True)
    except Exception as e:  # PlanError
        return f"refused:{e}"
    if s is None:
        return None
    return [(x.kind, normalize(x.target), normalize(x.text), x.keys, x.direction) for x in s]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="whisper:small")
    ap.add_argument("--modes", default="forced,auto")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    manifest = json.loads((CORPUS / "manifest.json").read_text())
    rows = []
    for spec in a.models.split(","):
        t0 = time.perf_counter()
        tr = Transcriber(spec)
        load_ms = (time.perf_counter() - t0) * 1000
        print(f"== {spec} loaded in {load_ms:.0f} ms", flush=True)
        for mode in a.modes.split(","):
            first = True
            for name, meta in manifest.items():
                pcm, rate = read_wav(str(CORPUS / f"{name}.wav"))
                lang = "auto" if mode == "auto" or meta["lang"] == "mixed" else meta["lang"]
                t1 = time.perf_counter()
                out = tr.transcribe(pcm, lang, rate)
                ms = (time.perf_counter() - t1) * 1000
                ref, hyp = normalize(meta["text"]), normalize(out.text)
                wer = edit_distance(ref.split(), hyp.split()) / max(1, len(ref.split()))
                cer = edit_distance(list(ref.replace(" ", "")), list(hyp.replace(" ", ""))) / max(1, len(ref.replace(" ", "")))
                ref_steps = steps_of(meta["text"])
                same = ref_steps is not None and steps_of(out.text) == ref_steps
                r = {"model": spec, "mode": mode, "clip": name, "lang": meta["lang"], "kind": meta["kind"],
                     "ref": meta["text"], "hyp": out.text, "ms": round(ms), "audio_s": round(out.audio_s, 2),
                     "rtf": round(ms / 1000 / max(out.audio_s, 0.01), 2), "wer": round(wer, 3), "cer": round(cer, 3),
                     "command_ok": same if ref_steps is not None else None, "first": first}
                first = False
                rows.append(r)
                print(f"{spec:14} {mode:6} {name:22} {ms:6.0f}ms cer={cer:.2f} cmd={r['command_ok']} | {out.text}",
                      flush=True)
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        rows.append({"model": spec, "summary": True, "load_ms": round(load_ms), "peak_rss_mb_process": round(rss)})
        del tr
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(rows, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
