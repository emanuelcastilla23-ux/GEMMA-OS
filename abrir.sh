#!/usr/bin/env bash
# Muestra GEMMA OS si ya está abierto; con --reiniciar lo cierra y arranca.
set -u

cd "$(dirname "$(readlink -f "$0")")" || exit 1
RAIZ="$PWD"
SCRIPT="$RAIZ/avatar.py"
PATRON="[Pp]ython([0-9.]*)? ${SCRIPT}( |$)"
REINICIAR=0
[ "${1:-}" = "--reiniciar" ] && REINICIAR=1

if [ -z "${WAYLAND_DISPLAY:-}" ] && [ -n "${DISPLAY:-}" ]; then
    export QT_QPA_PLATFORM=xcb
fi

if [ -x "$RAIZ/.venv/bin/python" ]; then
    PY="$RAIZ/.venv/bin/python"
elif [ -x "$RAIZ/venv/bin/python" ]; then
    PY="$RAIZ/venv/bin/python"
else
    PY="$(command -v python3 || command -v python)"
fi

if [ -z "$PY" ]; then
    echo "No encuentro python en .venv, venv ni en el sistema." >&2
    exit 1
fi

LOG_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/GemmaOS"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/asistente.log"

if [ "$REINICIAR" -eq 0 ] && pgrep -f "$PATRON" >/dev/null 2>&1; then
    timeout 10 "$PY" "$SCRIPT" >/dev/null 2>&1 || true
    echo "GEMMA OS ya abierto: ventana mostrada."
    exit 0
fi

pkill -f "$PATRON" 2>/dev/null || true
for _ in $(seq 1 40); do
    pgrep -f "$PATRON" >/dev/null 2>&1 || break
    sleep 0.25
done
if pgrep -f "$PATRON" >/dev/null 2>&1; then
    pkill -9 -f "$PATRON" 2>/dev/null || true
    sleep 0.5
fi

: > "$LOG"
nohup setsid "$PY" "$SCRIPT" >"$LOG" 2>&1 &

sleep 2
PID="$(pgrep -f "$PATRON" | head -n1)"
if [ -n "$PID" ]; then
    echo "GEMMA OS iniciado (PID $PID). Log: $LOG"
else
    echo "GEMMA OS no quedó vivo. Últimas líneas del log:" >&2
    tail -n 25 "$LOG" >&2
    exit 1
fi
