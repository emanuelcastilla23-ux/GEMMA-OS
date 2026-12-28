#!/usr/bin/env bash
set -uo pipefail

# Instalador de doble clic para GEMMA OS en macOS (100% cero-terminal).
# Descarga y ejecuta instalador/instalar_macos.sh vía HTTPS desde GitHub.

SCRIPT_URL="https://raw.githubusercontent.com/emanuelcastilla23-ux/GEMMA-OS/main/instalador/instalar_macos.sh"
TMP_SCRIPT="$(mktemp "${TMPDIR:-/tmp}/instalar_gemma_macos_XXXXXX.sh")"

limpiar() {
  rm -f "$TMP_SCRIPT" >/dev/null 2>&1 || true
}
trap limpiar EXIT

echo ""
echo "  ========================================"
echo "   GEMMA OS - Instalador para macOS"
echo "  ========================================"
echo ""
echo "  Descargando instalador oficial por HTTPS..."

if ! curl -fsSL "$SCRIPT_URL" -o "$TMP_SCRIPT"; then
  echo ""
  echo "  Error: no se pudo descargar el instalador de GEMMA OS."
  echo "  Revisa tu conexion a Internet e intentalo de nuevo."
  echo ""
  read -r -p "  Presiona Enter para cerrar..." _
  exit 1
fi

chmod +x "$TMP_SCRIPT"
if ! bash "$TMP_SCRIPT"; then
  echo ""
  echo "  La instalacion de GEMMA OS no se pudo completar."
  echo "  Revisa tu conexion a Internet y que Python 3.11-3.13 este disponible."
  echo ""
  read -r -p "  Presiona Enter para cerrar..." _
  exit 1
fi

exit 0
