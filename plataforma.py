"""Funciones que cambian según el sistema operativo (Linux, Windows, macOS)."""

import os
import shutil
import subprocess_compat as subprocess
import sys
import tempfile

ES_WIN = sys.platform.startswith("win")
ES_MAC = sys.platform == "darwin"
ES_LINUX = sys.platform.startswith("linux")
RAIZ_APP = os.path.dirname(os.path.abspath(__file__))
SOCKET_IPC = "gemma-os-ipc"


def carpeta_asistente(*partes):
    """Carpeta única de documentos del usuario (~/Documentos/Asistente, o ~/Documents/Asistente en Win/macOS en inglés)."""
    base = os.environ.get("GEMMA_DOCS_DIR") or os.environ.get("GEMMA_CASOS_DIR")
    if not base:
        doc_es = os.path.expanduser("~/Documentos")
        doc_en = os.path.expanduser("~/Documents")
        if (ES_WIN or ES_MAC) and not os.path.isdir(doc_es) and os.path.isdir(doc_en):
            base = os.path.join(doc_en, "Asistente")
        else:
            base = os.path.join(doc_es, "Asistente")
    return os.path.join(base, *partes) if partes else base


def ruta_estado(nombre):
    """Ruta de estado interno dentro de GEMMA-OS (aislada de ~/avatar y ~/.avatar_*)."""
    return os.path.join(RAIZ_APP, nombre)


def python_app():
    """Ejecutable Python del entorno virtual de GEMMA-OS (.venv -> venv -> sys.executable)."""
    sub = ("Scripts", "python.exe") if ES_WIN else ("bin", "python")
    for carpeta in (".venv", "venv"):
        cand = os.path.join(RAIZ_APP, carpeta, *sub)
        if os.path.isfile(cand):
            return cand
    return sys.executable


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
            mostrado = False
            try:
                from PySide6.QtWidgets import QApplication, QSystemTrayIcon
                app_qt = QApplication.instance()
                if app_qt is not None:
                    for obj in app_qt.children():
                        if isinstance(obj, QSystemTrayIcon) and obj.isVisible():
                            obj.showMessage(titulo, cuerpo, QSystemTrayIcon.MessageIcon.Information, 6000)
                            mostrado = True
                            break
            except Exception:
                pass
            if not mostrado and sys.stdout is not None:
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
