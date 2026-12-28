"""Funciones que cambian según el sistema operativo (Linux, Windows, macOS)."""

import errno
import json
import os
import shutil
import subprocess_compat as subprocess
import sys
import tempfile
import time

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


def python_app(raiz=None):
    """Ejecutable Python del entorno virtual de GEMMA-OS (.venv -> venv -> sys.executable)."""
    base = os.path.abspath(str(raiz)) if raiz else RAIZ_APP
    sub = ("Scripts", "python.exe") if ES_WIN else ("bin", "python")
    for carpeta in (".venv", "venv"):
        cand = os.path.join(base, carpeta, *sub)
        if os.path.isfile(cand):
            return cand
    return sys.executable


def python_gui_app(raiz=None):
    """Ejecutable Python sin consola en Windows (pythonw.exe) o python_app en Linux/macOS."""
    base = os.path.abspath(str(raiz)) if raiz else RAIZ_APP
    if ES_WIN:
        for carpeta in (".venv", "venv"):
            cand = os.path.join(base, carpeta, "Scripts", "pythonw.exe")
            if os.path.isfile(cand):
                return cand
    return python_app(base)


def entrada_reinicio(raiz=None):
    """Script de arranque principal para reiniciar la app (lanzar.pyw en Windows si existe, si no avatar.py)."""
    base = os.path.abspath(str(raiz)) if raiz else RAIZ_APP
    if ES_WIN:
        lanzar = os.path.join(base, "lanzar.pyw")
        if os.path.isfile(lanzar):
            return lanzar
    return os.path.join(base, "avatar.py")


_CODIGO_TRAMPOLIN = r"""
import json, os, subprocess, sys, time

cfg = json.loads(sys.argv[1])
pid = int(cfg.get("pid") or 0)
raiz = cfg["raiz"]
py_gui = cfg["py_gui"]
entrada = cfg["entrada"]
argv_extra = list(cfg.get("argv") or [])
pendientes = list(cfg.get("pendientes") or [])

if pid > 0:
    fin = time.monotonic() + 8.0
    if sys.platform.startswith("win"):
        try:
            import ctypes
            SYNCHRONIZE = 0x00100000
            handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, pid)
            if handle:
                try:
                    while time.monotonic() < fin:
                        res = ctypes.windll.kernel32.WaitForSingleObject(handle, 120)
                        if res == 0:
                            break
                finally:
                    ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            time.sleep(1.2)
    else:
        while time.monotonic() < fin:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            except PermissionError:
                break
            except OSError:
                break
            time.sleep(0.08)

for par in pendientes:
    if not isinstance(par, (list, tuple)) or len(par) != 2:
        continue
    src, dst = par[0], par[1]
    if not os.path.exists(src):
        continue
    for _ in range(20):
        try:
            os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
            os.replace(src, dst)
            break
        except OSError:
            time.sleep(0.15)
    if os.path.exists(src):
        try:
            os.remove(src)
        except OSError:
            pass

cmd = [py_gui, "-X", "utf8", entrada] + argv_extra
kw = {
    "cwd": raiz,
    "stdin": subprocess.DEVNULL,
    "stdout": subprocess.DEVNULL,
    "stderr": subprocess.DEVNULL,
    "close_fds": True,
}
if sys.platform.startswith("win"):
    kw["creationflags"] = 0x08000000 | 0x00000200 | 0x00000008
else:
    kw["start_new_session"] = True
subprocess.Popen(cmd, **kw)
""".strip()


def programar_reinicio_app(argv_extra=None, pendientes_reemplazo=None, pid_espera=None, raiz=None, entrada_override=None):
    """Lanza un trampolín Python independiente (sin /bin/sh) que espera el cierre actual, aplica pendientes y relanza."""
    base = os.path.abspath(str(raiz)) if raiz else RAIZ_APP
    py_worker = python_app(base)
    py_gui = python_gui_app(base)
    entrada = os.path.abspath(str(entrada_override)) if entrada_override else entrada_reinicio(base)
    payload = {
        "pid": int(os.getpid() if pid_espera is None else pid_espera),
        "raiz": base,
        "py_gui": py_gui,
        "entrada": entrada,
        "argv": [str(a) for a in (argv_extra or [])],
        "pendientes": [[str(a), str(b)] for a, b in (pendientes_reemplazo or [])],
    }
    kw = {
        "cwd": base,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if ES_WIN:
        kw["creationflags"] = 0x08000000 | 0x00000200 | 0x00000008
    else:
        kw["start_new_session"] = True
    return subprocess.Popen([py_worker, "-X", "utf8", "-c", _CODIGO_TRAMPOLIN, json.dumps(payload)], **kw)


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


def _escapar_osascript(texto):
    """Escapa barras invertidas, comillas dobles y saltos de línea para osascript."""
    return (
        str(texto or "")
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", " ")
        .replace("\n", " ")
    )


def notificar(titulo, cuerpo="", urgente=False, app="Asistente"):
    """Notificación de escritorio."""
    try:
        if ES_MAC:
            texto = _escapar_osascript(cuerpo)
            tit = _escapar_osascript(titulo)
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
        elif not ES_MAC and not ES_WIN:
            if (
                (not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"))
                or not os.environ.get("DBUS_SESSION_BUS_ADDRESS")
            ):
                return False
            if not shutil.which("notify-send"):
                return False
            nivel = "critical" if urgente else "normal"
            try:
                r = subprocess.run(
                    ["notify-send", "-u", nivel, "-a", app, titulo, cuerpo],
                    timeout=3,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return r.returncode == 0
            except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
                return False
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


_ERRNOS_LOCK_TRANSITORIOS = frozenset(
    code for code in (
        getattr(errno, "EACCES", None),
        getattr(errno, "EDEADLK", None),
        getattr(errno, "EAGAIN", None),
    )
    if code is not None
)


def _es_error_reemplazo_transitorio(exc):
    if isinstance(exc, PermissionError):
        return True
    if isinstance(exc, OSError):
        if getattr(exc, "winerror", None) in (5, 32):
            return True
        if exc.errno == errno.EACCES:
            return True
    return False


def reemplazar_atomico(src, dst, reintentos=6, espera_base=0.05):
    """os.replace tolerante a bloqueos temporales de Windows (WinError 5/32, EACCES)."""
    intentos = max(1, int(reintentos))
    base = max(0.0, float(espera_base))
    for intento in range(intentos):
        try:
            os.replace(src, dst)
            return
        except OSError as e:
            if intento >= intentos - 1 or not _es_error_reemplazo_transitorio(e):
                raise
            if base > 0:
                time.sleep(base * (2 ** intento))


def bloquear(f, no_bloquear=False, timeout=15.0):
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
    limite = max(0.0, float(timeout))
    fin = time.monotonic() + limite
    espera = 0.02
    while True:
        try:
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            return
        except OSError as e:
            if e.errno not in _ERRNOS_LOCK_TRANSITORIOS:
                raise
            if time.monotonic() >= fin:
                raise TimeoutError(f"No se pudo adquirir bloqueo de archivo en {limite:.1f}s") from e
            time.sleep(min(espera, max(0.0, fin - time.monotonic())))
            espera = min(espera * 1.5, 0.25)


def proceso_activo(pid, plataforma=None):
    """True si el proceso con PID dado sigue activo, de forma segura en win32/darwin/linux."""
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        return False
    if pid_int <= 0:
        return False
    plat = sys.platform if plataforma is None else str(plataforma)
    if plat.startswith("win"):
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            SYNCHRONIZE = 0x00100000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, pid_int)
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return int(exit_code.value) == STILL_ACTIVE
                return kernel32.WaitForSingleObject(handle, 0) == 258
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            try:
                r = subprocess.run(
                    ["tasklist", "/FI", f"PID eq {pid_int}", "/NH"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    **subprocess.kwargs_subproceso_oculto(plat),
                )
                return str(pid_int) in (r.stdout or "")
            except Exception:
                return False
    try:
        os.kill(pid_int, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def terminar_proceso(pid_o_proc, forzar=False, plataforma=None):
    """Termina un proceso o Popen de forma segura en win32/darwin/linux."""
    if pid_o_proc is None:
        return False
    plat = sys.platform if plataforma is None else str(plataforma)
    es_proc = hasattr(pid_o_proc, "terminate") or hasattr(pid_o_proc, "kill")
    pid = getattr(pid_o_proc, "pid", pid_o_proc)
    try:
        pid_int = int(pid)
    except (TypeError, ValueError):
        pid_int = 0

    if plat.startswith("win"):
        if pid_int > 0:
            cmd = ["taskkill", "/PID", str(pid_int), "/T"]
            if forzar:
                cmd.append("/F")
            try:
                r = subprocess.run(
                    cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    **subprocess.kwargs_subproceso_oculto(plat),
                )
                if r.returncode == 0:
                    return True
            except Exception:
                pass
        if es_proc:
            try:
                (pid_o_proc.kill if forzar else pid_o_proc.terminate)()
                return True
            except Exception:
                return False
        return False

    import signal as _signal
    sig = _signal.SIGKILL if forzar else _signal.SIGTERM
    if es_proc:
        try:
            pid_o_proc.send_signal(sig)
            return True
        except Exception:
            try:
                (pid_o_proc.kill if forzar else pid_o_proc.terminate)()
                return True
            except Exception:
                return False
    if pid_int <= 0:
        return False
    try:
        os.kill(pid_int, sig)
        return True
    except OSError:
        return False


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
