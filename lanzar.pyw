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

# Que "python" en los comandos de los motores sea el del entorno de la app.
os.environ["PATH"] = os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", "")

# Archivos de datos mínimos para una instalación nueva.
for _nombre, _vacio in (("radicados.json", '{"procesos": []}'),):
    _ruta = RAIZ / _nombre
    if not _ruta.exists():
        try:
            _ruta.write_text(_vacio, encoding="utf-8")
        except Exception:
            pass
sys.path.insert(0, str(RAIZ))

# ChromeOS (Crostini): variables seguras para Qt/QtWebEngine antes de importar PySide6.
try:
    import plataforma as _plat
    _plat.preparar_entorno_qt()
except Exception:
    pass

# En Windows, reiniciar en modo UTF-8 (evita tildes rotas al leer archivos y procesos).
if sys.platform.startswith("win") and not sys.flags.utf8_mode and not os.environ.get("GEMMA_UTF8"):
    import subprocess
    _env = dict(os.environ, GEMMA_UTF8="1")
    subprocess.Popen(
        [sys.executable, "-X", "utf8", str(RAIZ / "lanzar.pyw")],
        env=_env,
        cwd=str(RAIZ),
        creationflags=0x08000000,
    )
    sys.exit(0)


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


def _escapar_osascript(texto):
    return (
        str(texto or "")
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", " ")
        .replace("\n", " ")
    )


def _avisar(texto):
    try:
        if sys.platform.startswith("win"):
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, texto, "GEMMA OS", 0x10)
        elif sys.platform == "darwin":
            import subprocess
            limpio = _escapar_osascript(texto)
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
