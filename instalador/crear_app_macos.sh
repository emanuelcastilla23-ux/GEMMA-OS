#!/usr/bin/env bash
set -euo pipefail

# Crea o repara el bundle macOS ~/Applications/GEMMA OS.app
# Tolerante a espacios en $HOME y en la ruta de instalación.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RAIZ_DEFECTO="$(cd "$SCRIPT_DIR/.." && pwd)"
RAIZ="${1:-$RAIZ_DEFECTO}"

APP_DIR="$HOME/Applications"
APP_BUNDLE="$APP_DIR/GEMMA OS.app"
CONTENTS_DIR="$APP_BUNDLE/Contents"
MACOS_DIR="$CONTENTS_DIR/MacOS"
RESOURCES_DIR="$CONTENTS_DIR/Resources"
EXECUTABLE="$MACOS_DIR/GEMMA_OS"
INFO_PLIST="$CONTENTS_DIR/Info.plist"

mkdir -p "$MACOS_DIR" "$RESOURCES_DIR"

# Copiar icono oficial si existe
ICONO_ORIGEN="$RAIZ/assets/gemma_os.icns"
ICONO_KEY=""
if [ -f "$ICONO_ORIGEN" ]; then
  cp -f "$ICONO_ORIGEN" "$RESOURCES_DIR/gemma_os.icns"
  ICONO_KEY=$'  <key>CFBundleIconFile</key>\n  <string>gemma_os</string>'
fi

# Generar Info.plist válido
cat > "$INFO_PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key>
  <string>GEMMA OS</string>
  <key>CFBundleDisplayName</key>
  <string>GEMMA OS</string>
  <key>CFBundleIdentifier</key>
  <string>com.gemmaos.desktop</string>
  <key>CFBundleVersion</key>
  <string>1.3.4</string>
  <key>CFBundleShortVersionString</key>
  <string>1.3.4</string>
  <key>CFBundleExecutable</key>
  <string>GEMMA_OS</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>LSMinimumSystemVersion</key>
  <string>12.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
${ICONO_KEY}
</dict>
</plist>
PLIST

# Escapar ruta absoluta para incrustarla de forma segura en el lanzador
RAIZ_ESCAPADA="$(printf '%s' "$RAIZ" | sed 's/\\/\\\\/g; s/"/\\"/g; s/\$/\\$/g; s/`/\\`/g')"

cat > "$EXECUTABLE" <<LAUNCHER
#!/usr/bin/env bash
set -euo pipefail

RAIZ="${RAIZ_ESCAPADA}"
export PATH="/opt/homebrew/bin:/usr/local/bin:\$PATH"

if [ -x "\$RAIZ/.venv/bin/python" ]; then
  PY_BIN="\$RAIZ/.venv/bin/python"
elif [ -x "\$RAIZ/venv/bin/python" ]; then
  PY_BIN="\$RAIZ/venv/bin/python"
else
  PY_BIN="\$(command -v python3 || true)"
fi

if [ -z "\$PY_BIN" ]; then
  /usr/bin/osascript -e 'display alert "GEMMA OS" message "No se encontro Python dentro de GEMMA OS. Ejecuta de nuevo el instalador para macOS." as critical' >/dev/null 2>&1 || true
  exit 1
fi

cd "\$RAIZ"
exec "\$PY_BIN" -X utf8 "\$RAIZ/lanzar.pyw"
LAUNCHER

chmod +x "$EXECUTABLE"
echo "Acceso de aplicacion macOS listo en: $APP_BUNDLE"
