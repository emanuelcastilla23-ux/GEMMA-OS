#!/usr/bin/env bash
set -u
cd "$(dirname "$(readlink -f "$0")")" || exit 1
RAIZ="$PWD"
export DISPLAY="${DISPLAY:-:0}"
export DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS:-unix:path=/run/user/$(id -u)/bus}"

PY=""
for cand in "$RAIZ/.venv/bin/python" "$RAIZ/venv/bin/python" "$(command -v python3 || true)" "$(command -v python || true)"; do
    if [ -n "$cand" ] && [ -x "$cand" ] && "$cand" -c "import PySide6" >/dev/null 2>&1; then
        PY="$cand"
        break
    fi
done

if [ -z "$PY" ]; then
    echo "No encuentro un python con PySide6 en .venv, venv ni en el sistema." >&2
    exit 1
fi

LOG_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/GemmaOS"
mkdir -p "$LOG_DIR"
LOG_FILE="$LOG_DIR/vigilancia_rama.log"
if [ -f "$LOG_FILE" ] && [ "$(wc -c < "$LOG_FILE" 2>/dev/null || echo 0)" -gt 2097152 ]; then
    mv -f "$LOG_FILE" "${LOG_FILE}.1" 2>/dev/null || true
fi
exec "$PY" "$RAIZ/vigilancia_rama.py" --daemon >> "$LOG_FILE" 2>&1
