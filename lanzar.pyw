"""Lanzador sin terminal.

Abre avatar.py. Si algo falla, guarda el detalle en un archivo de registro
y muestra una ventana clara, sin traceback en pantalla.
"""

import os
import runpy
import sys
import traceback
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
os.chdir(RAIZ)
sys.path.insert(0, str(RAIZ))


def _carpeta_log():
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Logs"
    else:
        base = Path.home() / ".local" / "share"
    d = base / "GemmaOS"
    d.mkdir(parents=True, exist_ok=True)
    return d


LOG = _carpeta_log() / "asistente.log"
try:
    _f = open(LOG, "a", encoding="utf-8", buffering=1)
    sys.stdout = _f
    sys.stderr = _f
except Exception:
    pass


def _avisar(texto):
    try:
        if sys.platform.startswith("win"):
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, texto, "GEMMA OS", 0x10)
        elif sys.platform == "darwin":
            import subprocess
            limpio = texto.replace('"', "'").replace("\n", " ")
            subprocess.run(
                ["osascript", "-e", 'display alert "GEMMA OS" message "%s"' % limpio]
            )
    except Exception:
        pass


try:
    runpy.run_path(str(RAIZ / "avatar.py"), run_name="__main__")
except SystemExit:
    raise
except BaseException:
    traceback.print_exc()
    _avisar(
        "GEMMA OS se cerro por un error.\n\n"
        "El detalle quedo guardado en:\n%s\n\n"
        "Envia ese archivo a quien te dio el asistente." % LOG
    )
    sys.exit(1)
