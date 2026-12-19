#!/usr/bin/env bash
# Open Skydive Linux Local — uninstaller.
#
#   ./uninstall-linux-local.sh                 remove launchers, menu entry, model-server unit
#   ./uninstall-linux-local.sh --purge-models  also delete the downloaded models (Ollama + Whisper)
#   ./uninstall-linux-local.sh --purge-config  also delete settings and run logs
#
# Keeps: this source folder, Ollama itself (~/.local/opt/ollama), and the backups in
# ~/.local/share/openskydive-local/backup-* (restore the old prototype from there if wanted).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PURGE_MODELS=0 PURGE_CONFIG=0
for arg in "$@"; do
  case "$arg" in
    --purge-models) PURGE_MODELS=1 ;;
    --purge-config) PURGE_CONFIG=1 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 2 ;;
  esac
done
"$ROOT/.venv/bin/skydive-local" stop --quit >/dev/null 2>&1 || true
if [ "$PURGE_MODELS" = 1 ] && [ -x "$HOME/.local/opt/ollama/bin/ollama" ]; then
  systemctl --user start ollama-local.service 2>/dev/null || true
  sleep 2
  for m in qwen2.5:1.5b qwen3-vl:2b-instruct; do "$HOME/.local/opt/ollama/bin/ollama" rm "$m" 2>/dev/null || true; done
  "$ROOT/.venv/bin/openskydive" speech-model remove whisper:small 2>/dev/null || true
  "$ROOT/.venv/bin/openskydive" speech-model remove whisper:turbo 2>/dev/null || true
  rm -rf "${OPENSKYDIVE_MODELS_DIR:-$HOME/.openskydive/models}/faster-whisper-small"
  echo "Removed models."
fi
systemctl --user stop ollama-local.service 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/ollama-local.service"
rm -rf "$HOME/.config/systemd/user/ollama-local.service.d"
systemctl --user daemon-reload
rm -f "$HOME/.local/share/applications/open-skydive-linux-local.desktop" \
      "$HOME/.local/share/icons/hicolor/scalable/apps/open-skydive-linux-local.svg" \
      "$HOME/.local/bin/open-skydive-local" "$HOME/.local/bin/open-skydive-local-stop" "$HOME/.local/bin/skydive-local"
for link in openskydive-local openskydive-local-stop; do
  [ -L "$HOME/.local/bin/$link" ] && rm -f "$HOME/.local/bin/$link"
done
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
if [ "$PURGE_CONFIG" = 1 ]; then
  rm -rf "$HOME/.config/openskydive-local" "$HOME/.local/state/openskydive-local"
  echo "Removed settings and logs."
fi
echo "Uninstalled. Backups (if any): $(ls -d "$HOME"/.local/share/openskydive-local/backup-* 2>/dev/null | tr '\n' ' ')"
echo "To remove everything else: rm -rf \"$ROOT\" ~/.local/opt/ollama"
