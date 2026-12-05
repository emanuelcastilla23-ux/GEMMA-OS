#!/bin/bash
cd "$(dirname "$0")" || exit 1
LOG="$PWD/instalacion.log"
: > "$LOG"

echo "=========================================="
echo "  Instalador de GEMMA OS"
echo "=========================================="
echo "Esto puede tardar varios minutos. No cierres esta ventana."
echo

ok_python() {
  "$1" -c 'import sys; sys.exit(0 if (3,11) <= sys.version_info[:2] <= (3,13) else 1)' >/dev/null 2>&1
}

PY=""
for c in python3.12 python3.13 python3.11 \
         /opt/homebrew/bin/python3.12 /usr/local/bin/python3.12 \
         /Library/Frameworks/Python.framework/Versions/3.12/bin/python3; do
  if command -v "$c" >/dev/null 2>&1 && ok_python "$c"; then
    PY="$(command -v "$c")"
    break
  fi
done

if [ -z "$PY" ]; then
  if command -v brew >/dev/null 2>&1; then
    echo "[1/4] Instalando Python 3.12..."
    brew install python@3.12 >>"$LOG" 2>&1
    PY="$(brew --prefix python@3.12)/bin/python3.12"
  else
    echo "Falta Python 3.12. Se abrira la pagina de descarga."
    echo "Instalalo y vuelve a abrir este instalador."
    open "https://www.python.org/downloads/macos/"
    read -n 1 -s -r -p "Presiona una tecla para cerrar..."
    exit 1
  fi
fi

fallo() {
  echo
  echo "Algo fallo. El detalle quedo guardado en:"
  echo "$LOG"
  echo "Envia ese archivo a quien te dio el asistente."
  read -n 1 -s -r -p "Presiona una tecla para cerrar..."
  exit 1
}

echo "[2/4] Preparando entorno..."
if [ ! -x ".venv/bin/python" ]; then
  "$PY" -m venv .venv >>"$LOG" 2>&1 || fallo
fi

echo "[3/4] Instalando componentes. La primera vez tarda..."
.venv/bin/python -m pip install --disable-pip-version-check --upgrade pip >>"$LOG" 2>&1
.venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt >>"$LOG" 2>&1 || fallo

echo "[4/4] Creando la app en Aplicaciones..."
APP="$HOME/Applications/GEMMA OS.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

cat > "$APP/Contents/MacOS/gemma" <<EOF
#!/bin/bash
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:\$PATH"
cd "$PWD"
exec "$PWD/.venv/bin/python" "$PWD/lanzar.pyw"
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
<key>NSMicrophoneUsageDescription</key><string>GEMMA OS usa el microfono para escucharte.</string>
</dict></plist>
EOF

xattr -dr com.apple.quarantine "$APP" 2>/dev/null

echo
echo "=========================================="
echo "  Listo. Abre GEMMA OS desde la carpeta Aplicaciones."
echo "=========================================="
open "$HOME/Applications"
read -n 1 -s -r -p "Presiona una tecla para cerrar..."
