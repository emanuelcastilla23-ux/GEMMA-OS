import json
import os
import shutil
import subprocess_compat as subprocess
import tempfile
import time

CARPETA = os.path.join(tempfile.gettempdir(), "avatar_mira")
ANCHO_MAX = 1600


def usa_grim():
    # grim cuando NO se esta en KDE (Spectacle sigue siendo lo mejor en KDE)
    escritorio = os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
    return bool(shutil.which("grim")) and "KDE" not in escritorio


def salida_enfocada():
    # Nombre de la pantalla enfocada en niri (None si no se puede saber)
    try:
        r = subprocess.run(["niri", "msg", "--json", "focused-output"],
                           capture_output=True, text=True, timeout=5)
        return json.loads(r.stdout).get("name")
    except Exception:
        return None


def capturar_png(opcion):
    # Misma idea que Spectacle: "-m" = pantalla enfocada, "-f" = todas las pantallas.
    # Devuelve (ruta_png, error).
    if not shutil.which("grim"):
        return None, "No encuentro grim (Arch: sudo pacman -S grim). En ChromeOS usa la captura del Chromebook (Ctrl+Mayús+Ver ventanas)."
    os.makedirs(CARPETA, exist_ok=True)
    png = os.path.join(CARPETA, "captura_%d.png" % int(time.time() * 1000))
    cmd = ["grim"]
    if opcion == "-m":
        nombre = salida_enfocada()
        if nombre:
            cmd += ["-o", nombre]
    cmd.append(png)
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
    except Exception as e:
        return None, "No pude capturar la pantalla: " + str(e)
    if not os.path.exists(png) or os.path.getsize(png) == 0:
        return None, "grim no pudo capturar la pantalla: " + (r.stderr or "").strip()[-150:]
    return png, ""


def capturar_reducida(opcion="-m"):
    # Captura + reduccion a ANCHO_MAX + JPG. Devuelve (ruta_jpg, error).
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage

    png, error = capturar_png(opcion)
    if not png:
        return None, error
    img = QImage(png)
    try:
        os.remove(png)
    except OSError:
        pass
    if img.isNull():
        return None, "La captura quedó vacía."
    if img.width() > ANCHO_MAX:
        img = img.scaledToWidth(ANCHO_MAX, Qt.SmoothTransformation)
    jpg = os.path.join(CARPETA, "vista_%d.jpg" % int(time.time() * 1000))
    img.save(jpg, "JPG", 80)
    return jpg, ""


def enganchar(mira, vigia):
    # Sustituye Spectacle por grim cuando corresponde. mira o vigia pueden ser None.
    if not usa_grim():
        return
    if mira is not None:
        mira._capturar_png = capturar_png
    if vigia is not None:
        vigia.capturar = lambda: capturar_reducida("-m")
    print("[captura] usando grim (no es KDE)", flush=True)
