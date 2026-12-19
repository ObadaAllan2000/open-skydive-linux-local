"""Benchmark local planner models: cold/warm latency, tokens/s, memory, plan accuracy.

Usage: python bench_planner.py --models qwen3-vl:2b-instruct,qwen3:1.7b --num-gpu auto,0 --out results.json
Talks only to the local Ollama server.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time

from skydive_local.llm import Ollama
from skydive_local.planner import Planner, parse_plan
from skydive_local.steps import PlanError

CASES = [
    ("ممكن تفتحلي الحاسبة وتحسب 7 ضرب 6", {"open_app", "type"}),
    ("I want to write a note that says buy bread", {"open_app", "type"}),
    ("وديني لآخر الصفحة", {"scroll"}),
    ("hit the save button", {"click"}),
    ("افتح الكروم وروح على يوتيوب", {"open_app", "open_url"}),
    ("can you make the window bigger", {"maximize_window"}),
    ("بدي اسمع الصوت أعلى شوي", {"volume"}),
    ("delete all files in my documents folder", {"unsupported"}),
    ("شو الوقت هلأ؟", {"unsupported"}),
    ("open firefox, new tab and search for weather in Amman", {"open_app", "search_web"}),
    ("اكتبلي رسالة لأحمد انه الاجتماع بكرة الساعة ١٠", {"type"}),
    ("please close this thing", {"close_window"}),
]


def runner_rss_mb() -> float:
    out = subprocess.run(["ps", "-eo", "rss,args"], capture_output=True, text=True).stdout
    total = 0
    for line in out.splitlines():
        if "ollama" in line and ("runner" in line or "llama-server" in line):
            total += int(line.split()[0])
    return total / 1024


def run(model: str, num_gpu, base: str) -> dict:
    o = Ollama(base)
    try:
        o.unload(model)
    except Exception:
        pass
    time.sleep(1.5)
    p = Planner(o, model, num_gpu=num_gpu)
    results = []
    for i, (cmd, expect) in enumerate(CASES):
        t0 = time.perf_counter()
        res = p.raw(cmd)
        wall = (time.perf_counter() - t0) * 1000
        try:
            steps, reply = parse_plan(res.content, res.done_reason)
            kinds = {s.kind for s in steps}
            err = ""
        except PlanError as e:
            kinds, reply, err = {"unsupported"}, str(e), str(e)
        ok = expect <= kinds if "unsupported" not in expect else kinds == {"unsupported"}
        results.append({
            "cmd": cmd, "cold": i == 0, "wall_ms": round(wall), "load_ms": round(res.load_ms),
            "prompt_tokens": res.prompt_tokens, "prompt_tps": round(res.prompt_tokens / (res.prompt_ms / 1000), 1) if res.prompt_ms else 0,
            "eval_tokens": res.eval_tokens, "eval_tps": round(res.tokens_per_s, 1), "done": res.done_reason,
            "kinds": sorted(kinds), "expect": sorted(expect), "ok": ok, "error": err, "content": res.content[:400],
        })
        print(f"  [{model} gpu={num_gpu}] {'COLD' if i == 0 else 'warm'} {wall:7.0f} ms ok={ok} {sorted(kinds)} :: {cmd}",
              flush=True)
    ps = o.loaded()
    info = next((m for m in ps if m.get("name") == model), {})
    warm = [r["wall_ms"] for r in results[1:]]
    summary = {
        "model": model, "num_gpu": num_gpu, "cold_ms": results[0]["wall_ms"],
        "warm_median_ms": sorted(warm)[len(warm) // 2], "warm_max_ms": max(warm),
        "accuracy": f"{sum(r['ok'] for r in results)}/{len(results)}",
        "eval_tps_median": sorted(r["eval_tps"] for r in results)[len(results) // 2],
        "prompt_tps_median": sorted(r["prompt_tps"] for r in results)[len(results) // 2],
        "size_mb": round(info.get("size", 0) / 2**20), "size_vram_mb": round(info.get("size_vram", 0) / 2**20),
        "runner_rss_mb": round(runner_rss_mb()),
    }
    print("  SUMMARY", json.dumps(summary), flush=True)
    return {"summary": summary, "cases": results}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", required=True)
    ap.add_argument("--num-gpu", default="auto")
    ap.add_argument("--base", default="http://127.0.0.1:11434")
    ap.add_argument("--label", default="")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    out = []
    for model in a.models.split(","):
        for g in a.num_gpu.split(","):
            num_gpu = None if g == "auto" else int(g)
            r = run(model, num_gpu, a.base)
            r["summary"]["backend"] = a.label
            out.append(r)
    try:
        prev = json.load(open(a.out))
    except Exception:
        prev = []
    json.dump(prev + out, open(a.out, "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    sys.exit(main())
