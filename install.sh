#!/usr/bin/env bash
# Instalador de GEMMA OS para Linux y macOS. Se puede repetir sin romper nada.
#   ./install.sh                 instala el avatar y, opcionalmente, los agentes de terminal
#   ./install.sh --sin-agentes   solo el avatar
#   ./install.sh --solo-agentes  solo los agentes de terminal
# No usa sudo, no pide ni guarda credenciales. El detalle queda en instalacion.log.
set -u
cd "$(dirname "$(readlink -f "$0" 2>/dev/null || echo "$0")")" || exit 1
RAIZ="$PWD"
LOG="$RAIZ/instalacion.log"
: > "$LOG"
SISTEMA="$(uname -s)"
AGENTES=1
[ "${1:-}" = "--sin-agentes" ] && AGENTES=0
[ "${GEMMA_SIN_AGENTES:-0}" = "1" ] && AGENTES=0
SOLO=0
[ "${1:-}" = "--solo-agentes" ] && SOLO=1

say() { printf '%s\n' "$*"; }
fallo() { say ""; say "Algo falló. Detalle en: $LOG"; exit 1; }

say "== GEMMA OS: instalación =="

if [ "$SOLO" = "0" ]; then
# ---------- 1. Python 3.11-3.14
ok_python() { "$1" -c 'import sys; sys.exit(0 if (3,11) <= sys.version_info[:2] <= (3,14) else 1)' >/dev/null 2>&1; }
PY=""
for c in python3.12 python3.13 python3.14 python3.11 /opt/homebrew/bin/python3.12 /usr/local/bin/python3.12 python3 python; do
  if command -v "$c" >/dev/null 2>&1 && ok_python "$c"; then PY="$(command -v "$c")"; break; fi
done
if [ -z "$PY" ] && [ "$SISTEMA" = "Darwin" ] && command -v brew >/dev/null 2>&1; then
  say "[1/4] Instalando Python 3.12 con Homebrew..."
  brew install python@3.12 >> "$LOG" 2>&1 && PY="$(brew --prefix python@3.12)/bin/python3.12"
fi
if [ -z "$PY" ]; then
  say "Falta Python 3.11–3.14. Instálalo con tu gestor (apt, dnf, pacman, brew) o desde"
  say "https://www.python.org/downloads/ y vuelve a ejecutar ./install.sh"
  exit 1
fi

# ---------- 2. Entorno y dependencias
say "[2/4] Entorno Python ($("$PY" -V 2>&1))..."
VENV_DIR=".venv"
[ -x venv/bin/python ] && [ ! -x .venv/bin/python ] && VENV_DIR="venv"
[ -x "$VENV_DIR/bin/python" ] || "$PY" -m venv "$VENV_DIR" >> "$LOG" 2>&1 || fallo
say "[3/4] Dependencias (la primera vez tarda)..."
"$VENV_DIR/bin/python" -m pip install --disable-pip-version-check -q --upgrade pip >> "$LOG" 2>&1
"$VENV_DIR/bin/python" -m pip install --disable-pip-version-check -q -r requirements.txt >> "$LOG" 2>&1 || fallo

# ---------- 3. Acceso directo
say "[4/4] Acceso directo..."
if [ "$SISTEMA" = "Darwin" ]; then
  APP="$HOME/Applications/GEMMA OS.app"
  rm -rf "$APP"
  mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
  cat > "$APP/Contents/MacOS/gemma" <<EOF
#!/bin/bash
export PATH="/opt/homebrew/bin:/usr/local/bin:\$HOME/.local/bin:\$HOME/.npm-global/bin:\$PATH"
cd "$RAIZ"
exec "$RAIZ/$VENV_DIR/bin/python" "$RAIZ/lanzar.pyw"
EOF
  chmod +x "$APP/Contents/MacOS/gemma"
  [ -f assets/gemma_os.icns ] && cp assets/gemma_os.icns "$APP/Contents/Resources/gemma_os.icns"
  cat > "$APP/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>GEMMA OS</string>
<key>CFBundleExecutable</key><string>gemma</string>
<key>CFBundleIdentifier</key><string>com.gemmaos.app</string>
<key>CFBundleIconFile</key><string>gemma_os</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>NSMicrophoneUsageDescription</key><string>GEMMA OS usa el micrófono para escucharte.</string>
</dict></plist>
EOF
  xattr -dr com.apple.quarantine "$APP" 2>/dev/null
  say "    App creada en ~/Applications/GEMMA OS.app"
else
  DESK="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
  mkdir -p "$DESK"
  cat > "$DESK/gemma-os.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=GEMMA OS
Comment=Asistente de escritorio GEMMA OS
Exec="$RAIZ/$VENV_DIR/bin/python" "$RAIZ/lanzar.pyw"
Path=$RAIZ
Icon=$RAIZ/assets/gemma_os.png
Terminal=false
Categories=Office;Utility;
StartupWMClass=gemma-os
EOF
  say "    Entrada de menú: GEMMA OS"
fi

fi

# ---------- 4. Agentes de terminal (opcional; un fallo no detiene nada)
INSTALADOS=(); YA=(); FALLARON=(); MANUAL=()
if [ "$AGENTES" = "1" ]; then
  say ""
  say "== Agentes de terminal (opcional) =="
  mkdir -p "$HOME/.local/bin" "$HOME/.npm-global/bin"
  for d in "$HOME/.local/bin" "$HOME/.npm-global/bin"; do
    case ":$PATH:" in *":$d:"*) ;; *) PATH="$d:$PATH" ;; esac
  done
  export PATH
  # PATH permanente (solo si falta; una sola vez por archivo)
  MARCA="# GEMMA OS: agentes de terminal"
  LINEA='export PATH="$HOME/.local/bin:$HOME/.npm-global/bin:$PATH"'
  for rc in "$HOME/.profile" "$HOME/.zshrc" "$HOME/.bashrc"; do
    [ -f "$rc" ] || [ "$(basename "$rc")" = ".profile" ] || continue
    grep -qF "$MARCA" "$rc" 2>/dev/null || { printf '\n%s\n%s\n' "$MARCA" "$LINEA" >> "$rc"; say "    PATH añadido en $rc"; }
  done
  command -v fish >/dev/null 2>&1 && fish -c 'fish_add_path -g $HOME/.local/bin $HOME/.npm-global/bin' >> "$LOG" 2>&1

  NODE_OK=0
  if command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1; then
    [ "$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)" -ge 22 ] && NODE_OK=1
  fi
  [ "$NODE_OK" = "0" ] && say "    Node.js 22+ no encontrado: Codex y Copilot se omiten. Instálalo desde https://nodejs.org (o con nvm/brew) y repite ./install.sh"
  command -v git >/dev/null 2>&1 || say "    Aviso: git no está instalado; algunos agentes lo necesitan."

  # uso: agente <nombre> <comando> <npm|script> <paquete|url>
  agente() {
    local nombre="$1" cmd="$2" tipo="$3" origen="$4"
    if command -v "$cmd" >/dev/null 2>&1; then YA+=("$nombre"); say "    $nombre: ya estaba"; return; fi
    case "$tipo" in
      npm)
        if [ "$NODE_OK" != "1" ]; then FALLARON+=("$nombre (falta Node.js 22+)"); return; fi
        say "    $nombre: instalando..."
        npm install -g --prefix "$HOME/.npm-global" --fetch-retries=1 --fetch-timeout=60000 "$origen" >> "$LOG" 2>&1 ;;
      script)
        say "    $nombre: instalando..."
        local tmp; tmp="$(mktemp)"
        curl -fsSL "$origen" -o "$tmp" >> "$LOG" 2>&1 && bash "$tmp" >> "$LOG" 2>&1
        local rc=$?; rm -f "$tmp"; [ $rc -eq 0 ] ;;
    esac
    if command -v "$cmd" >/dev/null 2>&1; then INSTALADOS+=("$nombre"); else FALLARON+=("$nombre (ver instalacion.log)"); fi
  }

  agente "Antigravity CLI" agy    script https://antigravity.google/cli/install.sh
  agente "Codex CLI"       codex  npm    @openai/codex
  agente "Claude Code"     claude script https://claude.ai/install.sh
  agente "Copilot CLI"     copilot npm   @github/copilot
  if command -v opencode >/dev/null 2>&1; then YA+=("opencode"); say "    opencode: ya estaba"
  else MANUAL+=("opencode"); fi
fi

# ---------- Resumen
join() { local o="" x; for x in "$@"; do o="${o:+$o, }$x"; done; echo "$o"; }
say ""
say "== Resumen =="
[ "$SOLO" = "0" ] && say "Avatar: listo. Ábrelo desde el menú/Aplicaciones (GEMMA OS)."
if [ "$AGENTES" = "1" ]; then
  [ ${#INSTALADOS[@]} -gt 0 ] && say "Agentes instalados: $(join "${INSTALADOS[@]}")"
  [ ${#YA[@]} -gt 0 ]        && say "Ya estaban:         $(join "${YA[@]}")"
  [ ${#FALLARON[@]} -gt 0 ]  && say "Fallaron:           $(join "${FALLARON[@]}")"
  [ ${#MANUAL[@]} -gt 0 ]    && say "Instalar a mano:    opencode → https://opencode.ai/docs"
  say ""
  say "Inicio de sesión (manual, una vez; abre una terminal nueva):"
  say "  agy        → ejecuta: agy            (abre el navegador)"
  say "  Codex      → ejecuta: codex login"
  say "  Claude     → ejecuta: claude         (y sigue el inicio de sesión)"
  say "  Copilot    → ejecuta: copilot        (luego /login)"
  say "  opencode   → ejecuta: opencode auth login"
fi
exit 0
