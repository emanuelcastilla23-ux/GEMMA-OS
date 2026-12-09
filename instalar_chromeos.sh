#!/usr/bin/env bash
# Instalador de GEMMA OS para ChromeOS (Linux / Crostini, Debian). Repetible.
#   ./instalar_chromeos.sh
# Pide sudo solo para instalar paquetes del sistema (apt). Detalle en instalacion.log.
set -u
cd "$(dirname "$(readlink -f "$0")")" || exit 1
RAIZ="$PWD"
LOG="$RAIZ/instalacion_chromeos.log"
: > "$LOG"

say()   { printf '%s\n' "$*"; }
PASO="0/4"
fallo() { say ""; say "Falló el paso [$PASO]: $*"; say "El detalle quedó en instalacion_chromeos.log"; exit 1; }

say "== GEMMA OS para ChromeOS =="
PASO="1/4"
say "[1/4] Preparando sistema, Python 3.12 y Node.js 22..."

# ---------- 0. Entorno
[ "$(id -u)" = "0" ] && fallo "no ejecutes esto como root; usa tu usuario normal."
command -v apt-get >/dev/null 2>&1 || fallo "esto requiere Debian/Ubuntu (el Linux de ChromeOS)."
SUDO=""; [ "$(id -u)" != "0" ] && SUDO="sudo"
case "$(uname -m)" in
  x86_64|amd64)  ARQ="x86_64"; NODE_ARQ="x64";   UV_ARQ="x86_64" ;;
  aarch64|arm64) ARQ="aarch64"; NODE_ARQ="arm64"; UV_ARQ="aarch64" ;;
  *) fallo "arquitectura no soportada: $(uname -m)" ;;
esac
EN_CROS=0
{ [ -e /dev/.cros_milestone ] || [ -d /opt/google/cros-containers ] || [ -d /mnt/chromeos ]; } && EN_CROS=1
export DEBIAN_FRONTEND=noninteractive
mkdir -p "$HOME/.local/bin"
export PATH="$HOME/.local/bin:$PATH"

# ---------- 1. Paquetes del sistema (Qt/XCB/EGL/audio)
$SUDO apt-get update >> "$LOG" 2>&1 || fallo "apt update falló (¿hay internet?)"

# Nombres que cambian entre Debian 12 y 13: se instalan solo si existen.
instalar_si_existe() {
  local p
  for p in "$@"; do
    if apt-cache show "$p" >/dev/null 2>&1; then
      $SUDO apt-get install -y --no-install-recommends "$p" >> "$LOG" 2>&1 || true
    fi
  done
}
$SUDO apt-get install -y curl ca-certificates git xz-utils xdg-utils unzip >> "$LOG" 2>&1 \
  || fallo "no pude instalar herramientas básicas"
instalar_si_existe \
  libgl1 libegl1 libgles2 libglx-mesa0 libgl1-mesa-dri libopengl0 libdrm2 libgbm1 \
  libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 \
  libxcb-shape0 libxcb-xinerama0 libxcb-xkb1 libxcb-xfixes0 libxcb-sync1 libxcb-util1 \
  libxkbcommon0 libxkbcommon-x11-0 libxkbfile1 libx11-xcb1 libxrender1 libxi6 libxrandr2 \
  libxcomposite1 libxdamage1 libxtst6 libxkbcommon-dev \
  libnss3 libnspr4 libasound2 libasound2t64 libasound2-plugins libpulse0 libpulse-mainloop-glib0 \
  libpipewire-0.3-0 pipewire-pulse pulseaudio-utils alsa-utils libportaudio2 libsndfile1 \
  libdbus-1-3 libfontconfig1 libfreetype6 fonts-dejavu-core fonts-noto-color-emoji \
  libcups2 libatk1.0-0 libatk-bridge2.0-0 libatspi2.0-0 libwayland-client0 libwayland-cursor0 \
  libwayland-egl1 libxshmfence1 libxss1 libxfixes3 libxext6 \
  ffmpeg poppler-utils libnotify-bin gstreamer1.0-plugins-base gstreamer1.0-pulseaudio

# ---------- 2. Python 3.12 (apt si trae 3.11-3.13; si no, uv)
ok_python() { "$1" -c 'import sys; sys.exit(0 if (3,11) <= sys.version_info[:2] <= (3,13) else 1)' >/dev/null 2>&1; }
PY=""
for c in python3.12 python3.13 python3.11 python3; do
  if command -v "$c" >/dev/null 2>&1 && ok_python "$c"; then PY="$(command -v "$c")"; break; fi
done
if [ -n "$PY" ]; then
  # venv y pip son paquetes aparte en Debian
  if ! "$PY" -c 'import ensurepip, venv' >/dev/null 2>&1; then
    V="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    $SUDO apt-get install -y python3-venv "python${V}-venv" python3-pip >> "$LOG" 2>&1
  fi
  "$PY" -c 'import ensurepip, venv' >/dev/null 2>&1 || PY=""
fi
if [ -z "$PY" ]; then
    if ! command -v uv >/dev/null 2>&1; then
    curl -fsSL https://astral.sh/uv/install.sh -o /tmp/uv-install.sh >> "$LOG" 2>&1 \
      && env UV_NO_MODIFY_PATH=1 UV_INSTALL_DIR="$HOME/.local/bin" sh /tmp/uv-install.sh >> "$LOG" 2>&1 \
      || fallo "no pude instalar uv"
  fi
  uv python install 3.12 >> "$LOG" 2>&1 || fallo "uv no pudo instalar Python 3.12"
  PY="$(uv python find 3.12 2>>"$LOG")" || fallo "no encuentro Python 3.12 de uv"
fi

# ---------- 3. Node.js 22 (binario oficial, sin tocar apt)
NODE_MAYOR="$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)"
if [ "$NODE_MAYOR" -lt 22 ] || ! command -v npm >/dev/null 2>&1; then
  BASE_URL="https://nodejs.org/dist/latest-v22.x"
  ARCHIVO="$(curl -fsSL "$BASE_URL/SHASUMS256.txt" 2>>"$LOG" | awk -v a="linux-$NODE_ARQ.tar.xz" '$2 ~ a {print $2; exit}')"
  [ -n "$ARCHIVO" ] || fallo "no pude consultar la versión de Node.js 22"
  TMP="$(mktemp -d)"
  curl -fsSL "$BASE_URL/$ARCHIVO" -o "$TMP/node.tar.xz" >> "$LOG" 2>&1 || fallo "descarga de Node.js falló"
  ( cd "$TMP" && curl -fsSL "$BASE_URL/SHASUMS256.txt" 2>>"$LOG" | grep " $ARCHIVO\$" | sed "s| $ARCHIVO| node.tar.xz|" | sha256sum -c - ) >> "$LOG" 2>&1 \
    || fallo "la verificación SHA256 de Node.js falló"
  rm -rf "$HOME/.local/node22"; mkdir -p "$HOME/.local/node22"
  tar -xJf "$TMP/node.tar.xz" -C "$HOME/.local/node22" --strip-components=1 >> "$LOG" 2>&1 || fallo "no pude descomprimir Node.js"
  rm -rf "$TMP"
  for b in node npm npx; do ln -sf "$HOME/.local/node22/bin/$b" "$HOME/.local/bin/$b"; done
fi

# PATH permanente
MARCA="# GEMMA OS: PATH"
for rc in "$HOME/.profile" "$HOME/.bashrc"; do
  [ -f "$rc" ] || [ "$(basename "$rc")" = ".profile" ] || continue
  grep -qF "$MARCA" "$rc" 2>/dev/null || printf '\n%s\nexport PATH="$HOME/.local/bin:$HOME/.npm-global/bin:$PATH"\n' "$MARCA" >> "$rc"
done

# ---------- 4. Entorno virtual y dependencias
PASO="2/4"
say "[2/4] Instalando dependencias de GEMMA OS..."
if [ -x .venv/bin/python ] && ! ok_python .venv/bin/python; then rm -rf .venv; fi
[ -x .venv/bin/python ] || "$PY" -m venv .venv >> "$LOG" 2>&1 || fallo "no pude crear .venv"
.venv/bin/python -m pip install --disable-pip-version-check -q --upgrade pip wheel >> "$LOG" 2>&1
.venv/bin/python -m pip install --disable-pip-version-check -q -r requirements.txt >> "$LOG" 2>&1 \
  || fallo "pip no pudo instalar requirements.txt"
# Verifica que Qt cargue sin pantalla
QT_QPA_PLATFORM=offscreen .venv/bin/python -c 'from PySide6.QtWidgets import QApplication; from PySide6.QtWebEngineWidgets import QWebEngineView; from PySide6.QtMultimedia import QMediaDevices' >> "$LOG" 2>&1 \
  || fallo "PySide6/QtWebEngine no cargan (revisa las librerías del sistema)"

# ---------- 5. Acceso directo y lanzador
PASO="3/4"
say "[3/4] Creando acceso directo en el menú de ChromeOS..."
chmod +x "$RAIZ/lanzar_chromeos.sh"
DESK="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$DESK"
cat > "$DESK/gemma-os.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=GEMMA OS
Comment=Asistente de escritorio GEMMA OS
Exec=$RAIZ/lanzar_chromeos.sh
Path=$RAIZ
Icon=$RAIZ/assets/gemma_os.png
Terminal=false
Categories=Office;Utility;
StartupWMClass=avatar
EOF
update-desktop-database "$DESK" >> "$LOG" 2>&1 || true

PASO="4/4"
say "[4/4] Instalación completada."
say "Abre GEMMA OS desde el menú de aplicaciones de ChromeOS."
say "Micrófono: Configuración > Linux > Dispositivos > activar Micrófono (la app abre igual sin él)."
