#!/usr/bin/env bash
# Instala y activa el timer systemd --user para ejecutar vigilancia_fondo.py
# en segundo plano (Linux). Idempotente.
set -euo pipefail

RAIZ="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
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

UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$UNIT_DIR"

cat > "$UNIT_DIR/gemma-vigilancia.service" <<EOF
[Unit]
Description=GEMMA-OS vigilancia en segundo plano de la Rama Judicial
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
WorkingDirectory=${RAIZ}
TimeoutStartSec=900
KillMode=control-group
Environment=PYTHONIOENCODING=utf-8
Environment=PYTHONUTF8=1
Environment=AGENTMEMORY_NO_AUTOSTART=1
Nice=10
ExecStart=${PY} ${RAIZ}/vigilancia_fondo.py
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
