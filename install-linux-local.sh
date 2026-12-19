#!/usr/bin/env bash
# Open Skydive Linux Local — installer (user space only, no sudo, safe to re-run).
#
#   ./install-linux-local.sh                 install / repair
#   ./install-linux-local.sh --check         only report what is missing
#   ./install-linux-local.sh --with-turbo    also fetch Whisper large-v3-turbo (more accurate Arabic, ~4x slower)
#   ./install-linux-local.sh --enable-a11y   turn on GNOME toolkit-accessibility (lets Firefox expose its buttons)
#   ./install-linux-local.sh --cpu-only      never use the GPU
#
# Network is used only here (Ollama, models, Python packages). Daily use is offline.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$ROOT/.venv"
OLLAMA_DIR="$HOME/.local/opt/ollama"
OLLAMA="$OLLAMA_DIR/bin/ollama"
UNIT_DIR="$HOME/.config/systemd/user"
APPS="$HOME/.local/share/applications"
ICONS="$HOME/.local/share/icons/hicolor/scalable/apps"
BIN="$HOME/.local/bin"
BACKUP="$HOME/.local/share/openskydive-local/backup-$(date +%Y%m%d-%H%M%S)"
PLANNER_MODEL="qwen2.5:1.5b"
VISION_MODEL="qwen3-vl:2b-instruct"
CHECK=0 TURBO=0 A11Y=0 CPU=0
for arg in "$@"; do
  case "$arg" in
    --check) CHECK=1 ;;
    --with-turbo) TURBO=1 ;;
    --enable-a11y) A11Y=1 ;;
    --cpu-only) CPU=1 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done

ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
fail() { printf '  \033[31m✗\033[0m %s\n' "$*"; MISSING=1; }
step() { printf '\n\033[1m%s\033[0m\n' "$*"; }
backup() { # backup FILE...
  for f in "$@"; do
    if [ -e "$f" ]; then mkdir -p "$BACKUP"; cp -a "$f" "$BACKUP/"; fi
  done
}
MISSING=0

step "1. Checking this computer"
. /etc/os-release 2>/dev/null || true
[ "${ID:-}" = "ubuntu" ] && ok "Ubuntu ${VERSION_ID:-}" || warn "Not Ubuntu (${PRETTY_NAME:-unknown}); continuing"
PY=python3
PYV=$($PY -c 'import sys; print("%d.%d" % sys.version_info[:2])')
case "$PYV" in 3.12|3.13) ok "Python $PYV" ;; *) fail "Python 3.12 or 3.13 needed for local speech (found $PYV)";; esac
$PY -c 'import gi; gi.require_version("Gtk","3.0"); gi.require_version("Atspi","2.0"); from gi.repository import Gtk, Atspi' 2>/dev/null \
  && ok "GTK 3 and AT-SPI Python bindings (python3-gi, gir1.2-gtk-3.0, gir1.2-atspi-2.0)" \
  || fail "Missing GTK/AT-SPI bindings: sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-atspi-2.0 at-spi2-core"
$PY -c 'import venv' 2>/dev/null && ok "python3-venv" || fail "Missing venv: sudo apt install python3-venv"
command -v pw-record >/dev/null && ok "PipeWire recorder (pw-record)" || { command -v arecord >/dev/null && ok "ALSA recorder (arecord)" || fail "No microphone recorder: sudo apt install pipewire-bin"; }
command -v wpctl >/dev/null && ok "wpctl (volume commands)" || warn "wpctl not found: volume commands will not work"
command -v systemctl >/dev/null && ok "systemd user services" || fail "systemd user session needed"
case "${XDG_SESSION_TYPE:-}" in
  x11) ok "X11 session" ;;
  wayland) warn "Wayland session: desktop control needs 'Ubuntu on Xorg' (pick it at the login screen)" ;;
  *) warn "Session type unknown (${XDG_SESSION_TYPE:-unset})" ;;
esac
FREE_GB=$(df -Pk "$HOME" | awk 'NR==2{print int($4/1048576)}')
[ "$FREE_GB" -ge 6 ] && ok "Disk: ${FREE_GB} GB free" || fail "Need ~6 GB free for models (have ${FREE_GB} GB)"
MEM_GB=$(awk '/MemTotal/{print int($2/1048576)}' /proc/meminfo)
[ "$MEM_GB" -ge 7 ] && ok "RAM: ${MEM_GB} GB" || warn "RAM ${MEM_GB} GB: models need ~3 GB while in use"
GPU="cpu"
if [ "$CPU" = 0 ] && command -v nvidia-smi >/dev/null && nvidia-smi -L >/dev/null 2>&1; then
  GPU="cuda"; ok "NVIDIA GPU: $(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader | head -1)"
elif [ "$CPU" = 0 ] && ls /usr/share/vulkan/icd.d/*.json >/dev/null 2>&1; then
  GPU="vulkan"; ok "Vulkan available (Ollama will use it if it finds a usable GPU)"
else
  warn "No GPU acceleration: everything runs on the CPU (slower vision)"
fi
[ -x "$OLLAMA" ] && ok "Ollama at $OLLAMA ($("$OLLAMA" --version 2>/dev/null | grep -o '[0-9][0-9.]*[0-9]' | tail -1))" || warn "Ollama not installed yet (the installer downloads it)"
if [ "$MISSING" = 1 ]; then echo; echo "Fix the ✗ items above (they need sudo apt), then re-run."; exit 1; fi
[ "$CHECK" = 1 ] && { echo; echo "Check finished."; exit 0; }

step "2. Python environment ($VENV)"
if [ ! -x "$VENV/bin/python" ]; then
  $PY -m venv --system-site-packages "$VENV"   # system site: GTK/AT-SPI bindings come from Ubuntu
fi
PIPLOG="$(mktemp)"
EXTRAS="local-stt,linux-local,linux-local-fast"
[ "$GPU" = cuda ] && EXTRAS="$EXTRAS,linux-local-cuda" && echo "  NVIDIA GPU: also installing the CUDA 12 / cuDNN 9 user-space libraries for speech (~2 GB, once)"
if ! { "$VENV/bin/python" -m pip install -q --upgrade pip && "$VENV/bin/python" -m pip install -q -e "$ROOT[$EXTRAS]"; } >"$PIPLOG" 2>&1; then
  cat "$PIPLOG"; fail "pip install failed (log above)"; exit 1
fi
rm -f "$PIPLOG"
"$VENV/bin/python" -c 'import skydive_local, Xlib, onnx_asr' && ok "Python packages installed"
"$VENV/bin/python" -c 'import faster_whisper, rapidocr, bidi' && ok "Fast speech engine and screen text reader installed"

step "3. Ollama (local model server)"
if [ ! -x "$OLLAMA" ]; then
  TMPD=$(mktemp -d)
  echo "  downloading Ollama for Linux (amd64)…"
  curl -fL --progress-bar -o "$TMPD/ollama.tgz" "https://ollama.com/download/ollama-linux-amd64.tgz"
  mkdir -p "$OLLAMA_DIR"
  tar -xzf "$TMPD/ollama.tgz" -C "$OLLAMA_DIR"
  rm -rf "$TMPD"
fi
ok "Ollama $("$OLLAMA" --version 2>/dev/null | grep -o '[0-9][0-9.]*[0-9]' | tail -1)"
mkdir -p "$UNIT_DIR"
backup "$UNIT_DIR/ollama-local.service"
case "$GPU" in
  cuda) ACCEL=$'# NVIDIA: Ollama picks its CUDA build that supports the card (cuda_v12 for older\n# cards such as the MX230, compute 6.1). Vulkan off so the GPU is not used twice.\nEnvironment=OLLAMA_VULKAN=0' ;;
  vulkan) ACCEL=$'Environment=OLLAMA_VULKAN=1' ;;
  *) ACCEL=$'Environment=CUDA_VISIBLE_DEVICES=-1\nEnvironment=OLLAMA_VULKAN=0' ;;
esac
cat > "$UNIT_DIR/ollama-local.service" <<EOF
[Unit]
Description=Local-only Ollama model server for Open Skydive Linux Local
Documentation=file://$ROOT/docs/linux-local/README.md

[Service]
ExecStart=$OLLAMA serve
Environment=OLLAMA_HOST=127.0.0.1:11434
Environment=OLLAMA_NO_CLOUD=1
Environment=OLLAMA_CONTEXT_LENGTH=4096
Environment=OLLAMA_NUM_PARALLEL=1
Environment=OLLAMA_MAX_LOADED_MODELS=2
Environment=OLLAMA_KEEP_ALIVE=5m
$ACCEL
Restart=on-failure
EOF
systemctl --user daemon-reload
systemctl --user restart ollama-local.service
for _ in $(seq 1 40); do curl -fs http://127.0.0.1:11434/api/version >/dev/null && break; sleep 0.5; done
curl -fs http://127.0.0.1:11434/api/version >/dev/null && ok "ollama-local.service running on 127.0.0.1:11434 ($GPU)" || { fail "Ollama did not start: journalctl --user -u ollama-local.service"; exit 1; }

step "4. Models (downloaded once, used offline)"
for m in "$PLANNER_MODEL" "$VISION_MODEL"; do
  if "$OLLAMA" list | awk 'NR>1{print $1}' | grep -qx "$m"; then ok "$m already present"; else "$OLLAMA" pull "$m" && ok "$m"; fi
done
"$VENV/bin/openskydive" speech-model install whisper:small >/dev/null && ok "Whisper small (speech, ~240 MB)"
if [ "$GPU" = cuda ]; then
  if "$VENV/bin/python" -c 'from skydive_local.stt_fast import cuda_available as c; raise SystemExit(0 if c() else 1)' 2>/dev/null; then
    "$VENV/bin/python" -c 'from skydive_local.stt_fast import install_model as i; i("small")' >/dev/null 2>&1 \
      && ok "Whisper small for the GPU (faster-whisper int8, ~460 MB)" || warn "Could not download the GPU speech model; speech runs on the CPU"
  else
    warn "CUDA is not usable from Python here; speech runs on the CPU (ONNX)"
  fi
fi
"$VENV/bin/python" -c 'from skydive_local.ocr import ScreenOCR as O; O().warm()' >/dev/null 2>&1 && ok "Screen text reader (RapidOCR Arabic+English) ready" || warn "Screen text reader failed to start; clicks fall back to the vision model"
if [ "$TURBO" = 1 ]; then "$VENV/bin/openskydive" speech-model install whisper:turbo >/dev/null && ok "Whisper large-v3-turbo"; fi

step "5. Settings"
"$VENV/bin/python" -c 'from skydive_local.config import Config, CONFIG_PATH; Config.load(); print(CONFIG_PATH)' | sed 's/^/  ✓ /'

step "6. Launchers and Applications menu entry"
mkdir -p "$BIN" "$APPS" "$ICONS"
# The earlier prototype's entries are replaced (backed up first) so there is one clear app.
backup "$APPS/openskydive-local.desktop" "$APPS/openskydive-voice-local.desktop" "$BIN/openskydive-local" "$BIN/openskydive-voice-local" "$BIN/openskydive-local-stop"
rm -f "$APPS/openskydive-local.desktop" "$APPS/openskydive-voice-local.desktop"
if systemctl --user is-active --quiet openskydive-local.service 2>/dev/null; then
  systemctl --user stop openskydive-local.service; warn "Stopped the unused prototype brain service (openskydive-local.service)"
fi
cp "$ROOT/src/skydive_local/data/open-skydive-linux-local.svg" "$ICONS/open-skydive-linux-local.svg"
ln -sf "$VENV/bin/skydive-local" "$BIN/skydive-local"
cat > "$BIN/open-skydive-local" <<EOF
#!/bin/sh
# Start the local model server (if needed) and open the window.
systemctl --user start ollama-local.service 2>/dev/null || true
exec "$VENV/bin/skydive-local" gui "\$@"
EOF
cat > "$BIN/open-skydive-local-stop" <<EOF
#!/bin/sh
# Close the window and stop the model server (frees RAM and GPU memory).
"$VENV/bin/skydive-local" stop --quit 2>/dev/null || true
systemctl --user stop ollama-local.service
echo "Open Skydive Local stopped."
EOF
chmod +x "$BIN/open-skydive-local" "$BIN/open-skydive-local-stop"
# Old prototype command names now open the new app.
ln -sf "$BIN/open-skydive-local" "$BIN/openskydive-local"
ln -sf "$BIN/open-skydive-local-stop" "$BIN/openskydive-local-stop"
rm -f "$BIN/openskydive-voice-local"
cat > "$APPS/open-skydive-linux-local.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Open Skydive Local
Name[ar]=أوبن سكاي دايف المحلي
GenericName=Voice desktop assistant
GenericName[ar]=مساعد صوتي لسطح المكتب
Comment=Control Ubuntu by Arabic or English voice and text, with local models only
Comment[ar]=تحكّم بأوبونتو بالصوت أو الكتابة بالعربية أو الإنجليزية، بنماذج محلية فقط
Keywords=assistant;voice;arabic;skydive;مساعد;صوت;
Exec=$BIN/open-skydive-local
Icon=open-skydive-linux-local
Terminal=false
StartupNotify=true
StartupWMClass=open-skydive-linux-local
Categories=Utility;Accessibility;
Actions=stop;

[Desktop Action stop]
Name=Stop and free memory
Name[ar]=إيقاف وتحرير الذاكرة
Exec=$BIN/open-skydive-local-stop
EOF
command -v desktop-file-validate >/dev/null && desktop-file-validate "$APPS/open-skydive-linux-local.desktop" && ok "Desktop entry valid"
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" 2>/dev/null || true
gtk-update-icon-cache -q "$HOME/.local/share/icons/hicolor" 2>/dev/null || true
ok "Applications menu: “Open Skydive Local”"
ok "Commands: open-skydive-local, open-skydive-local-stop, skydive-local"

step "7. Accessibility"
A11Y_NOW=$(gsettings get org.gnome.desktop.interface toolkit-accessibility 2>/dev/null || echo unknown)
if [ "$A11Y" = 1 ] && [ "$A11Y_NOW" != "true" ]; then
  mkdir -p "$BACKUP"; echo "$A11Y_NOW" > "$BACKUP/toolkit-accessibility.previous"
  gsettings set org.gnome.desktop.interface toolkit-accessibility true && ok "toolkit-accessibility on (previous value saved in $BACKUP)"
else
  ok "toolkit-accessibility = $A11Y_NOW (GTK and Qt apps work either way; --enable-a11y helps Firefox)"
fi

step "8. Final check"
"$VENV/bin/skydive-local" doctor || true
[ -d "$BACKUP" ] && echo "  Backups of replaced files: $BACKUP"
echo
echo "Done. Open “Open Skydive Local” from the Applications menu, or run: open-skydive-local"
