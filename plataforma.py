"""Funciones que cambian según el sistema operativo (Linux, Windows, macOS)."""

import os
import shutil
import subprocess_compat as subprocess
import sys
import tempfile

ES_WIN = sys.platform.startswith("win")
ES_MAC = sys.platform == "darwin"
ES_LINUX = sys.platform.startswith("linux")


def _detectar_chromeos():
    """True dentro de Linux (Crostini) de un Chromebook."""
    if not ES_LINUX:
        return False
    if os.environ.get("GEMMA_CHROMEOS") == "1":
        return True
    return (os.path.exists("/dev/.cros_milestone")
            or os.path.exists("/opt/google/cros-containers")
            or os.path.isdir("/mnt/chromeos")
            or bool(shutil.which("garcon-url-handler")))


ES_CHROMEOS = _detectar_chromeos()
ES_ARCH = ES_LINUX and (os.path.exists("/etc/arch-release") or bool(shutil.which("pacman")))


def preparar_entorno_qt():
    """Variables seguras para Qt/QtWebEngine en Crostini. Llamar antes de crear QApplication."""
    if not ES_CHROMEOS:
        return
    os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    for f in ("--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage"):
        if f not in flags:
            flags += " " + f
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = flags.strip()
    os.environ.setdefault("QT_QUICK_BACKEND", "software")
    os.environ.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")
    os.environ.setdefault("QT_XCB_GL_INTEGRATION", "none")
    if not os.environ.get("QT_QPA_PLATFORM"):
        # Sommelier ofrece Wayland y X11; xcb es la opción más estable con QtWebEngine.
        os.environ["QT_QPA_PLATFORM"] = "xcb" if os.environ.get("DISPLAY") else "wayland"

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


# --- bloqueo de archivos multiplataforma ---
try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt


def _fd(f):
    return f if isinstance(f, int) else f.fileno()


def bloquear(f, no_bloquear=False):
    """Bloqueo exclusivo de un archivo abierto. Con no_bloquear, falla si está ocupado."""
    if fcntl:
        fcntl.flock(_fd(f), fcntl.LOCK_EX | (fcntl.LOCK_NB if no_bloquear else 0))
        return
    fd = _fd(f)
    os.lseek(fd, 0, os.SEEK_SET)
    if no_bloquear:
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError as e:
            raise BlockingIOError(*e.args) from e
        return
    while True:
        try:
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            return
        except OSError:
            continue


def desbloquear(f):
    """Libera el bloqueo de bloquear()."""
    if fcntl:
        fcntl.flock(_fd(f), fcntl.LOCK_UN)
        return
    fd = _fd(f)
    os.lseek(fd, 0, os.SEEK_SET)
    try:
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    except OSError:
        pass
