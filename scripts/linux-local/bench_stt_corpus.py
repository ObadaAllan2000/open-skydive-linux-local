"""Speech-to-text benchmark over the recorded command corpus.

For every clip in tests/linux_local/speech/commands/manifest.json it transcribes
with one engine and reports: character error rate against the reference text,
whether the rule parser turns the transcript into the same steps as the
reference (the number that matters for the app), and latency.

  python scripts/linux-local/bench_stt_corpus.py ENGINE [--lang forced|auto] [--out FILE]

ENGINE: onnx-small | fw-small-cpu | fw-small-cuda | fw-medium-cpu | fw-medium-cuda
        | fw:<path-or-repo>:<device>   (any CTranslate2 Whisper model)
Add +prompt to the engine name to bias decoding with the command vocabulary.
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from skydive_local import intents  # noqa: E402
from skydive_local.textnorm import normalize  # noqa: E402
from skydive_local.stt import read_wav  # noqa: E402

CORPUS = ROOT / "tests/linux_local/speech/commands"


_APPS = None


def _apps():
    global _APPS
    if _APPS is None:
        from skydive_local.apps import AppIndex

        _APPS = AppIndex()
    return _APPS


def _resolvable(steps) -> bool:
    for s in steps:
        if s.kind in ("open_app", "switch_window", "close_window") and s.target and not s.extra.get("fallback_url"):
            if _apps().resolve(s.target)[0] is None:
                return False
    return True


def steps_of(text: str, repair: bool = False):
    if intents.is_stop(text):
        return [{"kind": "stop"}]
    if repair:
        from skydive_local import voicefix

        steps, rep = voicefix.understand(text, resolvable=_resolvable)
        if steps is None and rep is not None and intents.is_stop(rep.text):
            return [{"kind": "stop"}]
    else:
        steps = intents.parse(text)
    out = []
    for s in steps or []:
        out.append({k: v for k, v in (("kind", s.kind), ("target", s.target), ("text", s.text), ("keys", s.keys),
                                      ("direction", s.direction)) if v})
    return out


def same_steps(got, want) -> bool:
    if len(got) != len(want):
        return False
    for g, w in zip(got, want):
        if g.get("kind") != w.get("kind"):
            return False
        for k in ("target", "keys", "direction"):
            a, b = normalize(str(g.get(k, ""))), normalize(str(w.get(k, "")))
            if a != b and not (k == "target" and g["kind"] in ("open_app", "switch_window") and _same_app(a, b)):
                return False
        # Typed text: punctuation and case don't change what the user meant.
        if normalize(g.get("text", "")).strip(" .،,!?؟") != normalize(w.get("text", "")).strip(" .،,!?؟"):
            return False
    return True


def _same_app(a: str, b: str) -> bool:
    x, y = _apps().resolve(a)[0], _apps().resolve(b)[0]
    return x is not None and y is not None and x.id == y.id


def cer(hyp: str, ref: str) -> float:
    h, r = normalize(hyp).replace(" ", ""), normalize(ref).replace(" ", "")
    if not r:
        return 0.0 if not h else 1.0
    prev = list(range(len(h) + 1))
    for i, rc in enumerate(r, 1):
        cur = [i]
        for j, hc in enumerate(h, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (rc != hc)))
        prev = cur
    return prev[-1] / len(r)


def make_engine(name: str, lang_mode: str):
    prompt = name.endswith("+prompt")
    base = name.removesuffix("+prompt")
    if base == "onnx-small":
        from skydive_local.stt import Transcriber

        t = Transcriber("whisper:small")

        def run(pcm, rate, lang):
            r = t.transcribe(pcm, lang if lang_mode == "forced" else "auto", rate)
            return r.text, r.ms

        return run, t.load_ms
    if base.startswith("fw"):
        from skydive_local.stt_fast import FastTranscriber

        if base.startswith("fw:"):
            _, model, device = base.split(":", 2)
        else:
            _, size, device = base.split("-")
            model = size
        t = FastTranscriber(model, device=device, prompt=prompt)

        def run(pcm, rate, lang):
            r = t.transcribe(pcm, lang if lang_mode == "forced" else "auto", rate)
            return r.text, r.ms

        return run, t.load_ms
    raise SystemExit(f"unknown engine {name}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("engine")
    ap.add_argument("--lang", default="forced", choices=("forced", "auto"))
    ap.add_argument("--out")
    ap.add_argument("--only", help="ar or en")
    ap.add_argument("--rescore", action="store_true", help="ENGINE is a saved --out file: score its transcripts again")
    a = ap.parse_args()
    manifest = json.loads((CORPUS / "manifest.json").read_text())
    if a.rescore:
        saved = json.loads(Path(a.engine).read_text())
        return report(saved["rows"], saved["summary"] | {"rescored": True}, manifest, a.out or a.engine)
    # Synthetic test audio is not committed (the English Piper voices' data has non-commercial
    # licences): it is generated locally. Fail clearly instead of half-running.
    _missing = [n for n in json.loads((CORPUS / "manifest.json").read_text()) if not (CORPUS / f"{n}.wav").exists()]
    if _missing:
        print(f"{len(_missing)} test clips are missing in {CORPUS} (e.g. {_missing[0]}.wav). Generate them with "
              "scripts/linux-local/make_command_corpus.py (needs Piper and its voices; see the script's docstring).")
        return 2
    run, load_ms = make_engine(a.engine, a.lang)
    # Warm-up (first call pays graph/kernel setup); not counted.
    first = next(iter(manifest))
    pcm, rate = read_wav(str(CORPUS / f"{first}.wav"))
    run(pcm, rate, manifest[first]["lang"])
    rows = []
    for name, item in manifest.items():
        if a.only and item["lang"] != a.only:
            continue
        pcm, rate = read_wav(str(CORPUS / f"{name}.wav"))
        text, ms = run(pcm, rate, item["lang"])
        rows.append({"clip": name, "lang": item["lang"], "ref": item["text"], "hyp": text, "ms": round(ms),
                     "cer": round(cer(text, item["text"]), 3)})
    return report(rows, {"engine": a.engine, "lang_mode": a.lang, "load_ms": round(load_ms),
                         "max_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)}, manifest, a.out)


def classify(text: str, want, repair: bool) -> str:
    got = steps_of(text, repair)
    if same_steps(got, want):
        return "ok"
    return "wrong" if got else "none"


def report(rows, summary, manifest, out) -> int:
    for r in rows:
        want = manifest[r["clip"]]["expected"]
        r["rules"] = classify(r["hyp"], want, False)
        r["repaired"] = classify(r["hyp"], want, True)
        r["intent_ok"] = r["repaired"] == "ok"
    for lang in ("ar", "en", "all"):
        sel = [r for r in rows if lang == "all" or r["lang"] == lang]
        if not sel:
            continue
        ms = sorted(r["ms"] for r in sel)
        summary[lang] = {"n": len(sel),
                         "rules": {c: sum(r["rules"] == c for r in sel) for c in ("ok", "wrong", "none")},
                         "with_repair": {c: sum(r["repaired"] == c for r in sel) for c in ("ok", "wrong", "none")},
                         "cer": round(statistics.mean(r["cer"] for r in sel), 3),
                         "ms_p50": ms[len(ms) // 2], "ms_p90": ms[int(len(ms) * 0.9) - 1], "ms_mean": round(statistics.mean(ms))}
    print(json.dumps(summary, ensure_ascii=False))
    for r in rows:
        if not r["intent_ok"]:
            print(f"  {r['repaired'].upper()} {r['clip']}: {r['ref']!r} -> {r['hyp']!r}", file=sys.stderr)
    if out:
        Path(out).write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    sys.exit(main())
