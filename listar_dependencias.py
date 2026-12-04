"""Genera requirements.txt solo con lo que el proyecto realmente importa.

Uso:  python listar_dependencias.py
"""

import ast
import sys
from importlib import metadata
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
OMITIR = {"venv", ".git", "__pycache__", "_archivo_scripts", "tests"}
SOLO_LINUX = {"evdev", "dbus", "gi", "pyudev", "btrfsutil"}

locales = set()
for p in RAIZ.iterdir():
    if p.suffix == ".py":
        locales.add(p.stem)
    elif p.is_dir():
        locales.add(p.name)

usados = {}
for f in sorted(RAIZ.rglob("*.py")):
    if any(x in OMITIR for x in f.parts):
        continue
    if ".bak" in f.name:
        continue
    try:
        arbol = ast.parse(f.read_text(encoding="utf-8", errors="ignore"))
    except SyntaxError:
        continue
    for nodo in ast.walk(arbol):
        nombre = None
        if isinstance(nodo, ast.Import):
            for a in nodo.names:
                usados.setdefault(a.name.split(".")[0], set()).add(f.name)
        elif isinstance(nodo, ast.ImportFrom) and nodo.level == 0 and nodo.module:
            usados.setdefault(nodo.module.split(".")[0], set()).add(f.name)

stdlib = set(sys.stdlib_module_names)
mapa = metadata.packages_distributions()

lineas, sin_instalar, linux = [], [], []
for mod in sorted(usados):
    if mod in stdlib or mod in locales:
        continue
    if mod in SOLO_LINUX:
        linux.append(mod)
        continue
    dists = mapa.get(mod)
    if not dists:
        sin_instalar.append(mod)
        continue
    d = dists[0]
    lineas.append("%s==%s" % (d, metadata.version(d)))

(RAIZ / "requirements.txt").write_text("\n".join(sorted(set(lineas))) + "\n", encoding="utf-8")

print("Escribí requirements.txt con %d paquetes:\n" % len(set(lineas)))
print("\n".join(sorted(set(lineas))))
if linux:
    print("\nSOLO LINUX (no van en Windows/macOS):", ", ".join(linux))
if sin_instalar:
    print("\nNO ENCONTRADOS (revisar a mano):", ", ".join(sin_instalar))
