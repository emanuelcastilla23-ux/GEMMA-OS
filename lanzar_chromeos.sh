#!/usr/bin/env bash
# Lanzador de GEMMA OS para ChromeOS (Crostini). Sin consola abierta.
cd "$(dirname "$(readlink -f "$0")")" || exit 1
export GEMMA_CHROMEOS=1
export QTWEBENGINE_DISABLE_SANDBOX=1
export PATH="$HOME/.local/bin:$HOME/.npm-global/bin:$PATH"
[ -f .venv/bin/activate ] && . .venv/bin/activate
if [ ! -x .venv/bin/python ]; then
  command -v notify-send >/dev/null 2>&1 && notify-send "GEMMA OS" "Falta instalar: ejecuta bash instalar_chromeos.sh"
  exit 1
fi
nohup python lanzar.pyw "$@" >/dev/null 2>&1 &
disown 2>/dev/null
exit 0
