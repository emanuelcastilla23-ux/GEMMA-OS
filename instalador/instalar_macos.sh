#!/usr/bin/env bash
set -euo pipefail

# Instalador idempotente y cero-terminal para GEMMA OS en macOS.
# Tolerante a espacios en $HOME y en la ruta de instalación.

REPO="emanuelcastilla23-ux/GEMMA-OS"
RAMA="main"
REPO_ZIP_URL="https://github.com/${REPO}/archive/refs/heads/${RAMA}.zip"
COMMIT_API_URL="https://api.github.com/repos/${REPO}/commits/${RAMA}"
DEST="${GEMMA_INSTALL_DIR:-$HOME/GEMMA-OS}"
TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/gemma_os_mac_XXXXXX")"

limpiar() {
  rm -rf "$TMP_DIR" >/dev/null 2>&1 || true
}
trap limpiar EXIT

echo ""
echo "  ========================================"
echo "   GEMMA OS - Instalador para macOS"
echo "  ========================================"
echo ""

# 1/5 Descargar o actualizar código oficial vía HTTPS (sin exigir git)
echo "  [1/5] Descargando archivos oficiales de GEMMA OS..."
ZIP_FILE="$TMP_DIR/gemma.zip"
EXT_DIR="$TMP_DIR/ext"
mkdir -p "$EXT_DIR" "$DEST"

curl -fsSL "$REPO_ZIP_URL" -o "$ZIP_FILE"
if command -v unzip >/dev/null 2>&1; then
  unzip -q -o "$ZIP_FILE" -d "$EXT_DIR"
elif command -v ditto >/dev/null 2>&1; then
  ditto -x -k "$ZIP_FILE" "$EXT_DIR"
else
  python3 - "$ZIP_FILE" "$EXT_DIR" <<'PY'
import sys, zipfile
with zipfile.ZipFile(sys.argv[1], "r") as zf:
    zf.extractall(sys.argv[2])
PY
fi

SRC_DIR="$(find "$EXT_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
if [ -z "$SRC_DIR" ] || [ ! -d "$SRC_DIR" ]; then
  echo "  Error: el paquete descargado no contiene archivos validos." >&2
  exit 1
fi

# Copiar preservando datos locales sensibles si ya existían
if command -v rsync >/dev/null 2>&1; then
  rsync -a \
    --exclude='.git' \
    --exclude='.venv' \
    --exclude='venv' \
    --exclude='.env' \
    --exclude='.env.*' \
    --exclude='radicados.json' \
    --exclude='terminos.json' \
    --exclude='historial_chat.json' \
    --exclude='reglas_permanentes.json' \
    --exclude='config_ui.json' \
    --exclude='Casos/' \
    --exclude='historial/' \
    --exclude='Descargas_Rama/' \
    --exclude='*.db' \
    "$SRC_DIR/" "$DEST/"
else
  python3 - "$SRC_DIR" "$DEST" <<'PY'
import shutil, sys
from pathlib import Path
src, dst = Path(sys.argv[1]), Path(sys.argv[2])
omitir = {
    ".git", ".venv", "venv", ".env", "radicados.json", "terminos.json",
    "historial_chat.json", "reglas_permanentes.json", "config_ui.json",
    "Casos", "historial", "Descargas_Rama",
}
for item in src.rglob("*"):
    rel = item.relative_to(src)
    if rel.parts[0] in omitir or rel.name.startswith(".env.") or rel.suffix == ".db":
        continue
    target = dst / rel
    if item.is_dir():
        target.mkdir(parents=True, exist_ok=True)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)
PY
fi

# 2/5 Detectar Python 3.11-3.13 y preparar .venv
echo "  [2/5] Preparando entorno Python (3.11 - 3.13)..."
PY_CAND=""
for cand in \
  "/opt/homebrew/bin/python3.12" \
  "/opt/homebrew/bin/python3.13" \
  "/opt/homebrew/bin/python3.11" \
  "/usr/local/bin/python3.12" \
  "/usr/local/bin/python3.13" \
  "/usr/local/bin/python3.11" \
  "python3.12" \
  "python3.13" \
  "python3.11" \
  "python3"
do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; raise SystemExit(0 if (3,11) <= sys.version_info[:2] <= (3,13) else 1)' >/dev/null 2>&1; then
      PY_CAND="$(command -v "$cand")"
      break
    fi
  fi
done

if [ -z "$PY_CAND" ]; then
  echo "  Error: no se encontro Python 3.11, 3.12 o 3.13." >&2
  echo "  Instala Python 3.12 desde python.org y vuelve a abrir este instalador." >&2
  exit 1
fi

if [ ! -x "$DEST/.venv/bin/python" ]; then
  "$PY_CAND" -m venv "$DEST/.venv"
fi

"$DEST/.venv/bin/python" -m pip install --disable-pip-version-check --upgrade pip
"$DEST/.venv/bin/python" -m pip install --disable-pip-version-check -r "$DEST/requirements.txt"

# 3/5 Detectar / configurar Tesseract + idioma español (spa)
echo "  [3/5] Verificando Tesseract OCR (espanol)..."
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
TESS_BIN="$(command -v tesseract || true)"
if [ -z "$TESS_BIN" ]; then
  for p in "/opt/homebrew/bin/tesseract" "/usr/local/bin/tesseract"; do
    if [ -x "$p" ]; then
      TESS_BIN="$p"
      break
    fi
  done
fi

if [ -z "$TESS_BIN" ] && command -v brew >/dev/null 2>&1; then
  echo "    Instalando Tesseract OCR y paquete de idiomas con Homebrew..."
  brew install tesseract tesseract-lang >/dev/null 2>&1 || true
  TESS_BIN="$(command -v tesseract || true)"
fi

if [ -n "$TESS_BIN" ]; then
  SPA_OK=0
  for d in "/opt/homebrew/share/tessdata" "/usr/local/share/tessdata" "$HOME/.local/share/tessdata"; do
    if [ -f "$d/spa.traineddata" ]; then
      SPA_OK=1
      break
    fi
  done
  if [ "$SPA_OK" -eq 0 ]; then
    echo "    Aviso: Tesseract instalado, pero falta spa.traineddata (OCR en espanol opcional)."
  else
    echo "    Tesseract OCR (spa) listo."
  fi
else
  echo "    Aviso: Tesseract OCR no encontrado (OCR local opcional)."
fi

# 4/5 Sembrar .gemma_commit en UTF-8 sin BOM desde commits/main
echo "  [4/5] Registrando huella de version..."
if [ "${GEMMA_SKIP_COMMIT_SEED:-0}" != "1" ]; then
  SHA_JSON="$TMP_DIR/commit.json"
  if curl -fsSL "$COMMIT_API_URL" -o "$SHA_JSON" 2>/dev/null; then
    "$DEST/.venv/bin/python" - "$SHA_JSON" "$DEST/.gemma_commit" <<'PY'
import json, sys
from pathlib import Path
data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
sha = str(data.get("sha") or "").strip().lower()
if len(sha) >= 7:
    Path(sys.argv[2]).write_text(sha + "\n", encoding="utf-8")
PY
  fi
fi

# 5/5 Crear/reparar GEMMA OS.app y abrir
echo "  [5/5] Creando acceso en Aplicaciones..."
chmod +x "$DEST/instalador/crear_app_macos.sh" "$DEST/instalador/instalar_macos.sh"
"$DEST/instalador/crear_app_macos.sh" "$DEST"

APP_BUNDLE="$HOME/Applications/GEMMA OS.app"
if [ "${GEMMA_NO_OPEN:-0}" != "1" ] && [ -d "$APP_BUNDLE" ]; then
  open "$APP_BUNDLE" >/dev/null 2>&1 || true
fi

echo ""
echo "  Listo. GEMMA OS ya esta instalado y abriendose."
