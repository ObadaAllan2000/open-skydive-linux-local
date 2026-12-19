#!/usr/bin/env bash
# Run a command inside a disposable GNOME desktop: a private virtual X display (Xvfb)
# managed by a real GNOME Shell (mutter WM, Activities overview, app search), its own
# D-Bus session (own accessibility bus) and throw-away settings directories.
# Your real session, its settings and its windows are never touched.
#
#   tests/linux_local/gnome_sandbox.sh [--display :98] -- COMMAND ARGS...
#
# Inside COMMAND, DISPLAY points at the sandbox. Ollama and PipeWire are the real ones.
set -uo pipefail
DISP=:98
while [ $# -gt 0 ]; do
  case "$1" in
    --display) DISP="$2"; shift 2 ;;
    --) shift; break ;;
    *) break ;;
  esac
done
[ $# -gt 0 ] || { echo "usage: $0 [--display :98] -- command..." >&2; exit 2; }
SB=$(mktemp -d "${TMPDIR:-/tmp}/skydive-gnome-sandbox.XXXXXX")
mkdir -p "$SB/config" "$SB/data" "$SB/cache" "$SB/state"
Xvfb "$DISP" -screen 0 1600x900x24 +extension GLX -nolisten tcp >"$SB/xvfb.log" 2>&1 &
XPID=$!
cleanup() { kill "$XPID" 2>/dev/null || true; wait "$XPID" 2>/dev/null || true; rm -rf "$SB"; }
trap cleanup EXIT
for _ in $(seq 40); do [ -e "/tmp/.X11-unix/X${DISP#:}" ] && break; sleep 0.25; done

export DISPLAY="$DISP" XDG_SESSION_TYPE=x11 XDG_CURRENT_DESKTOP=GNOME
export XDG_CONFIG_HOME="$SB/config" XDG_DATA_HOME="$SB/data" XDG_CACHE_HOME="$SB/cache" XDG_STATE_HOME="$SB/state"
# Installed launchers live in the real ~/.local/share; read it as a data dir (read-only use).
export XDG_DATA_DIRS="$HOME/.local/share:/usr/local/share:/usr/share"
export SKYDIVE_SANDBOX_LOG="$SB/shell.log"
unset WAYLAND_DISPLAY NO_AT_BRIDGE GNOME_SHELL_SESSION_MODE XDG_SESSION_ID
export -n DBUS_SESSION_BUS_ADDRESS 2>/dev/null || true

# Test output goes to the caller (fds 3/4); desktop-service chatter goes to a log.
exec 3>&1 4>&2
dbus-run-session -- bash -c '
  set -u
  # Private dconf: no lock screen, no idle blanking, no animations, no welcome tour.
  gsettings set org.gnome.desktop.screensaver lock-enabled false
  gsettings set org.gnome.desktop.lockdown disable-lock-screen true
  gsettings set org.gnome.desktop.session idle-delay 0
  gsettings set org.gnome.desktop.interface enable-animations false
  gsettings set org.gnome.shell welcome-dialog-last-shown-version "999"
  gnome-shell --x11 --sm-disable --display="$DISPLAY" >"$SKYDIVE_SANDBOX_LOG" 2>&1 &
  SP=$!
  for _ in $(seq 80); do
    xprop -root _NET_SUPPORTING_WM_CHECK 2>/dev/null | grep -q "window id" && break; sleep 0.25
  done
  sleep 2   # shell finishes its startup animation / overview
  # GNOME starts in the Activities overview: leave it so windows get focus.
  gdbus call --session --dest org.gnome.Shell --object-path /org/gnome/Shell \
    --method org.freedesktop.DBus.Properties.Set org.gnome.Shell OverviewActive "<false>" >/dev/null 2>&1 || true
  # A real session already runs the desktop portal; start it here (takes ~25 s in a
  # private bus) so it does not distort the timings of the command under test.
  gdbus call --session --dest org.freedesktop.portal.Desktop --object-path /org/freedesktop/portal/desktop \
    --method org.freedesktop.portal.Settings.ReadOne org.freedesktop.appearance color-scheme >/dev/null 2>&1 || true
  sleep 0.5
  "$@" 1>&3 2>&4; rc=$?
  kill $SP 2>/dev/null; wait $SP 2>/dev/null
  exit $rc
' sandbox "$@" >"$SB/services.log" 2>&1
rc=$?
[ "${KEEP_SANDBOX_LOGS:-}" ] && cp "$SB/shell.log" "$SB/services.log" "$KEEP_SANDBOX_LOGS/" 2>/dev/null
exit $rc
