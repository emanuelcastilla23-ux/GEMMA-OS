#!/usr/bin/env bash
set -u
cd "$(dirname "$(readlink -f "$0")")" || exit 1
RAIZ="$PWD"
export DISPLAY="${DISPLAY:-:0}"
export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=/run/user/$(id -u)/bus}"

if [ -x "$RAIZ/.venv/bin/python" ]; then
    PY="$RAIZ/.venv/bin/python"
elif [ -x "$RAIZ/venv/bin/python" ]; then
    PY="$RAIZ/venv/bin/python"
else
    PY="$(command -v python3 || command -v python)"
fi

LOG_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/GemmaOS"
mkdir -p "$LOG_DIR"
exec "$PY" "$RAIZ/vigilancia_rama.py" --daemon >> "$LOG_DIR/vigilancia_rama.log" 2>&1
