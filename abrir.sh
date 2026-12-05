#!/usr/bin/env bash
# Muestra el avatar si ya está abierto; con --reiniciar lo cierra y arranca.
set -u

cd "$(dirname "$(readlink -f "$0")")" || exit 1

SCRIPT="$PWD/avatar.py"
# Coincide con "python avatar.py" y con "python /ruta/avatar/avatar.py",
# pero no con otros scripts cuyo nombre solo termina en "_avatar.py".
PATRON='[Pp]ython ([^ ]*/)?avatar\.py( |$)'
REINICIAR=0
[ "${1:-}" = "--reiniciar" ] && REINICIAR=1

# En Wayland se usa el backend nativo; solo se fuerza X11 si no hay Wayland.
if [ -z "${WAYLAND_DISPLAY:-}" ] && [ -n "${DISPLAY:-}" ]; then
    export QT_QPA_PLATFORM=xcb
fi

PY="$(command -v python || command -v python3)"
if [ -z "$PY" ]; then
    echo "No encuentro python ni python3." >&2
    exit 1
fi

# Si ya hay una instancia viva, solo se le pide que muestre la ventana.
if [ "$REINICIAR" -eq 0 ] && pgrep -f "$PATRON" >/dev/null 2>&1; then
    timeout 10 "$PY" "$SCRIPT" >/dev/null 2>&1 || true
    echo "Avatar ya abierto: ventana mostrada."
    exit 0
fi

# Cierra la instancia anterior (solo el proceso principal del avatar).
pkill -f "$PATRON" 2>/dev/null
for _ in $(seq 1 40); do
    pgrep -f "$PATRON" >/dev/null 2>&1 || break
    sleep 0.25
done
if pgrep -f "$PATRON" >/dev/null 2>&1; then
    pkill -9 -f "$PATRON" 2>/dev/null
    sleep 0.5
fi

: > /tmp/avatar.log
nohup setsid "$PY" "$SCRIPT" >/tmp/avatar.log 2>&1 &

sleep 2
PID="$(pgrep -f "$PATRON" | head -n1)"
if [ -n "$PID" ]; then
    echo "Avatar iniciado (PID $PID). Log: /tmp/avatar.log"
else
    echo "El avatar no quedó vivo. Últimas líneas del log:" >&2
    tail -n 25 /tmp/avatar.log >&2
    exit 1
fi
