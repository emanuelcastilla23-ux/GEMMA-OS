#!/usr/bin/env bash
# Instala y activa el timer systemd --user para ejecutar vigilancia_fondo.py
# en segundo plano (Linux). Idempotente.
set -euo pipefail

RAIZ="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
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

UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$UNIT_DIR"

cat > "$UNIT_DIR/gemma-vigilancia.service" <<EOF
[Unit]
Description=GEMMA-OS vigilancia en segundo plano de la Rama Judicial
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
WorkingDirectory=%h/GEMMA-OS
Environment=PYTHONIOENCODING=utf-8
Environment=PYTHONUTF8=1
Environment=AGENTMEMORY_NO_AUTOSTART=1
Nice=10
ExecStart=${PY} %h/GEMMA-OS/vigilancia_fondo.py
EOF

cat > "$UNIT_DIR/gemma-vigilancia.timer" <<EOF
[Unit]
Description=Revision periodica en segundo plano de GEMMA-OS (Rama Judicial)

[Timer]
OnBootSec=3min
OnUnitActiveSec=30min
Persistent=true

[Install]
WantedBy=timers.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now gemma-vigilancia.timer
echo "OK: gemma-vigilancia.timer activo (Python: $PY)"
