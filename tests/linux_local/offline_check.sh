#!/usr/bin/env bash
# Offline proof: run the model server, a GNOME desktop, the assistant and its end-to-end
# suites inside a network namespace that only has a loopback interface (no internet at
# all, no root needed), and record every connect() made by Ollama and by the assistant.
#
#   tests/linux_local/offline_check.sh            → bench/offline/{summary.json,*.strace}
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
if [ "${1:-}" != "--inside" ]; then
  exec unshare -rn bash -c 'ip link set lo up && exec unshare -U --map-user='"$(id -u)"' --map-group='"$(id -g)"' bash "$0" --inside' "$0"
fi

cd "$ROOT"
OUT="$ROOT/bench/offline"
rm -rf "$OUT"; mkdir -p "$OUT"
{
  echo "interfaces: $(ip -brief addr | tr -s ' ' | paste -sd ';')"
  if curl -s -m 5 -o /dev/null https://ollama.com; then echo "internet: REACHABLE (not a valid offline test)"; else echo "internet: unreachable"; fi
} | tee "$OUT/namespace.txt"

OLLAMA="$HOME/.local/opt/ollama/bin/ollama"
TRACE=(strace -f -qq -e trace=connect,execve -s 200)
"${TRACE[@]}" -o "$OUT/ollama.strace" env OLLAMA_HOST=127.0.0.1:11434 OLLAMA_NO_CLOUD=1 OLLAMA_CONTEXT_LENGTH=4096 OLLAMA_NUM_PARALLEL=1 \
    OLLAMA_MAX_LOADED_MODELS=2 OLLAMA_VULKAN=0 \
    "$OLLAMA" serve >"$OUT/ollama.log" 2>&1 &
OPID=$!
for _ in $(seq 60); do curl -fs http://127.0.0.1:11434/api/version >/dev/null && break; sleep 0.5; done
echo "ollama in namespace: $(curl -fs http://127.0.0.1:11434/api/version)"

rc=0
tests/linux_local/gnome_sandbox.sh -- "${TRACE[@]}" -o "$OUT/desktop.strace" \
  .venv/bin/python tests/linux_local/e2e_desktop.py --real-apps --out "$OUT/e2e_desktop.json" || rc=1
tests/linux_local/gnome_sandbox.sh -- "${TRACE[@]}" -o "$OUT/voice.strace" \
  .venv/bin/python tests/linux_local/e2e_voice.py --out "$OUT/e2e_voice.json" || rc=1
grep -h "inference compute\|library=" "$OUT/ollama.log" | head -3 > "$OUT/acceleration.txt"
# $OPID is strace; stop the traced server itself so strace exits with it.
pkill -TERM -P "$OPID" 2>/dev/null; sleep 1; kill "$OPID" 2>/dev/null; wait "$OPID" 2>/dev/null

.venv/bin/python - "$OUT" <<'EOF'
import json, re, sys
from collections import defaultdict
out = sys.argv[1]
summary = {}
for name in ("ollama", "desktop", "voice"):
    progs, conns = {}, defaultdict(set)
    for line in open(f"{out}/{name}.strace", errors="replace"):
        m = re.match(r"(\d+)\s+(.*)", line)
        if not m:
            continue
        pid, rest = m.groups()
        e = re.match(r'execve\("([^"]+)"', rest)
        if e and "= 0" in rest:
            progs[pid] = e.group(1).rsplit("/", 1)[-1]
        c = re.match(r"connect\(\d+, \{sa_family=(AF_\w+), (.*?)\}, \d+\)", rest)
        if c:
            fam, addr = c.groups()
            if fam == "AF_UNIX":
                key = "unix"
            else:
                ip = re.search(r'inet_(?:addr|pton)\((?:AF_INET6, )?"([^"]+)"', addr)
                port = re.search(r"sin6?_port=htons\((\d+)\)", addr)
                key = f"{fam} {ip.group(1) if ip else addr}:{port.group(1) if port else '?'}"
            conns[progs.get(pid, pid)].add(key)
    flat = {p: sorted(k) for p, k in conns.items()}
    nonlocal_ = {p: [k for k in ks if k != "unix" and not re.search(r" (127\.\d+\.\d+\.\d+|::1|::ffff:127\.0\.0\.1):", k)]
                 for p, ks in flat.items()}
    summary[name] = {"connections_by_program": flat,
                     "non_local_attempts": {p: v for p, v in nonlocal_.items() if v}}
for name in ("desktop", "voice"):
    try:
        d = json.load(open(f"{out}/e2e_{name}.json"))
        summary[name]["e2e"] = f'{d["passed"]}/{d["total"]}'
    except Exception as e:
        summary[name]["e2e"] = f"missing ({e})"
json.dump(summary, open(f"{out}/summary.json", "w"), indent=1)
print(json.dumps(summary, indent=1))
EOF
exit $rc
