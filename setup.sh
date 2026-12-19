#!/usr/bin/env bash
# Open Skydive Linux Local — one-command setup for Ubuntu (X11 session).
#
#   curl -fsSL https://raw.githubusercontent.com/ObadaAllan2000/open-skydive-linux-local/main/setup.sh | bash
#
# or, from a clone:   ./setup.sh [installer options]
#
# What it does: downloads (or updates) this project into ~/open-skydive-linux-local, then runs
# install-linux-local.sh, which installs everything in your home folder (no sudo): a Python
# environment, the local Ollama model server, the free local models and an Applications-menu
# entry. Re-running it updates and repairs. Options are passed to the installer:
#   --check  --cpu-only  --with-turbo  --enable-a11y
# Set OSL_DIR to install somewhere else.
set -euo pipefail

REPO="https://github.com/ObadaAllan2000/open-skydive-linux-local.git"
DIR="${OSL_DIR:-$HOME/open-skydive-linux-local}"

say() { printf '\033[1m%s\033[0m\n' "$*"; }
die() { printf '\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" != 0 ] || die "Run this as your normal user, not root (nothing here needs sudo)."
[ "$(uname -s)" = Linux ] || die "This assistant runs on Linux (Ubuntu, X11 session)."
command -v git >/dev/null || die "git is missing: sudo apt install git"
command -v curl >/dev/null || die "curl is missing: sudo apt install curl"

# Already inside a clone (./setup.sh)? Use it.
HERE=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then  # empty when piped: curl … | bash
  HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
fi
if [ -n "$HERE" ] && [ -f "$HERE/install-linux-local.sh" ]; then
  DIR="$HERE"
elif [ -d "$DIR/.git" ]; then
  say "Updating $DIR"
  git -C "$DIR" pull --ff-only || die "Could not update $DIR (local changes?). Fix it or set OSL_DIR to another folder."
elif [ -e "$DIR" ]; then
  die "$DIR exists but is not a clone of this project. Move it away or set OSL_DIR=/another/folder."
else
  say "Downloading Open Skydive Linux Local into $DIR"
  git clone --depth 1 "$REPO" "$DIR"
fi

say "Installing (user space only; safe to re-run)"
cd "$DIR"
exec ./install-linux-local.sh "$@"
