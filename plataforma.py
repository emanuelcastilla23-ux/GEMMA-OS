"""Funciones que cambian según el sistema operativo (Linux, Windows, macOS)."""

import os
import shutil
import subprocess
import sys
import tempfile

ES_WIN = sys.platform.startswith("win")
ES_MAC = sys.platform == "darwin"
ES_LINUX = sys.platform.startswith("linux")

_SILENCIO = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}


def tmp(nombre=""):
    """Ruta en la carpeta temporal del sistema (reemplaza /tmp/...)."""
    return os.path.join(tempfile.gettempdir(), nombre)


def abrir(ruta):
    """Abre un archivo con el programa predeterminado."""
    ruta = str(ruta)
    try:
        if ES_WIN:
            os.startfile(ruta)  # noqa: S606
        elif ES_MAC:
            subprocess.Popen(["open", ruta], **_SILENCIO)
        else:
            subprocess.Popen(["xdg-open", ruta], **_SILENCIO)
        return True
    except Exception as e:
        print("[plataforma] no pude abrir %s: %s" % (ruta, e), flush=True)
        return False


def notificar(titulo, cuerpo="", urgente=False, app="Asistente"):
    """Notificación de escritorio."""
    try:
        if ES_MAC:
            texto = cuerpo.replace('"', "'")
            tit = titulo.replace('"', "'")
            subprocess.Popen(
                ["osascript", "-e", 'display notification "%s" with title "%s"' % (texto, tit)],
                **_SILENCIO
            )
        elif ES_WIN:
            # Sin dependencias extra: se muestra en consola.
            print("[notificación] %s: %s" % (titulo, cuerpo), flush=True)
        elif shutil.which("notify-send"):
            nivel = "critical" if urgente else "normal"
            subprocess.Popen(
                ["notify-send", "-u", nivel, "-a", app, titulo, cuerpo], **_SILENCIO
            )
        return True
    except Exception as e:
        print("[plataforma] notificación falló: %s" % e, flush=True)
        return False


def reproducir(ruta):
    """Reproduce un sonido. Devuelve el proceso si hay uno."""
    ruta = str(ruta)
    try:
        if ES_WIN:
            import winsound
            winsound.PlaySound(ruta, winsound.SND_FILENAME | winsound.SND_ASYNC)
            return None
        if ES_MAC:
            return subprocess.Popen(["afplay", ruta], **_SILENCIO)
        for cmd in ("pw-play", "paplay", "aplay", "ffplay"):
            if shutil.which(cmd):
                args = [cmd, ruta]
                if cmd == "ffplay":
                    args = [cmd, "-nodisp", "-autoexit", ruta]
                return subprocess.Popen(args, **_SILENCIO)
    except Exception as e:
        print("[plataforma] sonido falló: %s" % e, flush=True)
    return None
