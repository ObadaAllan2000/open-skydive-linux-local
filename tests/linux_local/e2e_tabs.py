"""Browser tab commands against a real Google Chrome (throw-away profile, local pages only).

Checks "go to the YouTube tab", a Jordanian "close everything but YouTube", closing one named
tab, and that a command inside the browser brings the browser forward first.

  tests/linux_local/gnome_sandbox.sh -- .venv/bin/python tests/linux_local/e2e_tabs.py --out /tmp/tabs.json
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from e2e_desktop import TestUI  # noqa: E402

from skydive_local.config import Config  # noqa: E402
from skydive_local.engine import Engine, _page_title  # noqa: E402

PAGES = ["Alpha page", "Funny cats - YouTube", "Gamma page", "Delta page"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        print("No Chrome/Chromium installed; skipping.")
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="skydive-tabs-"))
    urls = []
    for i, title in enumerate(PAGES):
        f = tmp / f"p{i}.html"
        f.write_text(f"<!doctype html><title>{title}</title><h1>{title}</h1>", "utf-8")
        urls.append(f.as_uri())
    proc = subprocess.Popen([chrome, f"--user-data-dir={tmp / 'profile'}", "--no-first-run", "--no-default-browser-check",
                             "--disable-sync", "--password-store=basic", "--disable-features=Translate",
                             "--disable-gpu", "--new-window", *urls],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cfg = Config.load()
    cfg.behavior.log_runs = False
    ui = TestUI()
    eng = Engine(cfg, ui)
    results = []

    def check(name, ok, **info):
        results.append({"test": name, "ok": bool(ok), **info})
        print(f"{'PASS' if ok else 'FAIL'}  {name}  {json.dumps(info, ensure_ascii=False)[:300]}", flush=True)

    def browser():
        for w in reversed(eng.x11.windows()):
            if "chrom" in w.wm_class.lower():
                return w
        return None

    def title():
        w = browser()
        return _page_title(w.title) if w else ""

    def tabs() -> list[str]:
        """All tab titles, by cycling once (titles here are unique)."""
        w = browser()
        eng.x11.activate(w.wid)
        start, seen = title(), []
        cur = start
        for _ in range(12):
            seen.append(cur)
            eng.x11.key_combo("ctrl+Page_Down")
            end = time.monotonic() + 0.8
            nxt = cur
            while time.monotonic() < end and nxt == cur:
                time.sleep(0.05)
                nxt = title()
            cur = nxt
            if cur == start:
                break
        return seen

    def run(text, **kw):
        eng.target = None
        return eng.run(text, execute=True, **kw)

    try:
        end = time.monotonic() + 30
        while time.monotonic() < end and not (browser() and title() in PAGES):
            time.sleep(0.3)
        time.sleep(1.5)
        check("chrome opened with the test pages", browser() is not None and len(tabs()) == 4, tabs=tabs())

        # a window that is not the browser is in front: the command must find the browser itself
        r = run("روح على تاب اليوتيوب", from_voice=True)
        check("روح على تاب اليوتيوب → the YouTube tab", r.ok and "YouTube" in title(), title=title(), msg=r.message,
              steps=[s.describe() for s in r.steps])
        r = run("go to the gamma tab")
        check("go to the gamma tab", r.ok and title() == "Gamma page", title=title(), msg=r.message)
        r = run("go to the zebra tab")
        check("a tab that does not exist fails cleanly", not r.ok and "zebra" in r.message, msg=r.message)
        r = run("close the delta tab")
        left = tabs()
        check("close one named tab", r.ok and "Delta page" not in left and len(left) == 3, tabs=left, msg=r.message)
        r = run("سكر كل التابات الا اليوتيوب", from_voice=True)
        left = tabs()
        check("سكر كل التابات الا اليوتيوب → only YouTube left", r.ok and left == ["Funny cats - YouTube"],
              tabs=left, msg=r.message, asked=ui.asked[-1:])
        r = run("في كروم افتح تاب جديد")
        time.sleep(0.8)
        check("في كروم افتح تاب جديد → a new tab in Chrome", r.ok and len(tabs()) == 2, tabs=tabs(), msg=r.message)
    finally:
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)
    passed = sum(r["ok"] for r in results)
    print(f"\n{passed}/{len(results)} passed")
    Path(a.out).write_text(json.dumps({"passed": passed, "total": len(results), "results": results},
                                      ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
