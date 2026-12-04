"""Reemplaza xdg-open y /tmp por plataforma.abrir() y plataforma.tmp().

Uso:
    python aplicar_plataforma.py            (solo muestra cambios)
    python aplicar_plataforma.py --aplicar  (escribe los cambios)
"""

import re
import sys
from pathlib import Path

APLICAR = "--aplicar" in sys.argv
RAIZ = Path(__file__).resolve().parent
OMITIR = {"venv", ".git", "__pycache__", "_archivo_scripts"}

RE_POPEN = re.compile(
    r'subprocess\.Popen\(\["xdg-open", (.+?)\], '
    r'stdout=subprocess\.DEVNULL, stderr=subprocess\.DEVNULL\)'
)
RE_RUN = re.compile(r'subprocess\.run\(\["xdg-open", (.+?)\]\)')
RE_TMP = re.compile(r'"/tmp/([^"/]+)"')


def procesar(ruta: Path) -> int:
    if ruta.name in ("plataforma.py", "aplicar_plataforma.py"):
        return 0
    texto = ruta.read_text(encoding="utf-8")
    nuevo, n1 = RE_POPEN.subn(r"plataforma.abrir(\1)", texto)
    nuevo, n2 = RE_RUN.subn(r"plataforma.abrir(\1)", nuevo)
    nuevo, n3 = RE_TMP.subn(r'plataforma.tmp("\1")', nuevo)
    total = n1 + n2 + n3
    if total == 0:
        return 0
    if "import plataforma" not in nuevo:
        m = re.search(r"^(import |from )", nuevo, re.M)
        pos = m.start() if m else 0
        nuevo = nuevo[:pos] + "import plataforma\n" + nuevo[pos:]
    print("%-45s %d cambio(s)" % (ruta.relative_to(RAIZ), total))
    if APLICAR:
        ruta.write_text(nuevo, encoding="utf-8")
    return total


def main():
    total = 0
    for ruta in sorted(RAIZ.rglob("*.py")):
        if any(p in OMITIR for p in ruta.parts):
            continue
        total += procesar(ruta)
    print("\nTotal: %d cambio(s). %s" % (
        total, "Aplicado." if APLICAR else "Solo prueba. Usa --aplicar."))


main()
