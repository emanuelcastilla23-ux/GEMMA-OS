"""Actualización: revisa GitHub, muestra el aviso y descarga en carpeta aparte.

Uso en avatar.py (después de crear ui_window):
    import actualizacion
    actualizacion.iniciar(ui_window)

Necesita un token de solo lectura en .env:
    GITHUB_TOKEN=github_pat_xxx
"""

import json
import os
import re
import urllib.request
import zipfile
from pathlib import Path

try:
    from PySide6 import QtCore
except ImportError:
    from PyQt6 import QtCore

import plataforma

Signal = getattr(QtCore, "Signal", None) or getattr(QtCore, "pyqtSignal")

REPO = "emanuelcastilla23-ux/GEMMA-OS"
RAMA = "main"
RAIZ = Path(__file__).resolve().parent
INTERVALO_MS = 6 * 60 * 60 * 1000  # revisa cada 6 horas
PRIMERA_REVISION_MS = 5000

_vivos = []  # evita que Python borre hilos y ventanas en uso


def _carpeta_descarga():
    home = Path.home()
    base = home / "Descargas"
    if not base.exists():
        base = home / "Downloads"
    return base / "gemma_os_updates"


def _token():
    t = os.environ.get("GITHUB_TOKEN")
    if t:
        return t.strip()
    env = RAIZ / ".env"
    if env.exists():
        for linea in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            if linea.strip().startswith("GITHUB_TOKEN="):
                return linea.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def version_local():
    f = RAIZ / "VERSION"
    try:
        return f.read_text(encoding="utf-8").strip() or "0.0.0"
    except Exception:
        return "0.0.0"


__version__ = version_local()


def _tupla(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)) or (0,)


def _pedir(url, aceptar="application/vnd.github+json"):
    cab = {
        "Accept": aceptar,
        "User-Agent": "gemma-os-actualizador",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    tok = _token()
    if tok:
        cab["Authorization"] = "Bearer " + tok
    return urllib.request.urlopen(urllib.request.Request(url, headers=cab), timeout=20)


class Revisor(QtCore.QThread):
    hay_nueva = Signal(str, list)
    sin_novedad = Signal()
    fallo = Signal(str)

    def run(self):
        try:
            url = "https://api.github.com/repos/%s/contents/VERSION?ref=%s" % (REPO, RAMA)
            remota = _pedir(url, "application/vnd.github.raw+json").read().decode().strip()
            if _tupla(remota) <= _tupla(version_local()):
                self.sin_novedad.emit()
                return
            novedades = []
            try:
                url = "https://api.github.com/repos/%s/commits/%s" % (REPO, RAMA)
                msg = json.loads(_pedir(url).read().decode())["commit"]["message"]
                novedades = [x.strip("-• ").strip() for x in msg.splitlines() if x.strip()]
            except Exception:
                pass
            self.hay_nueva.emit(remota, novedades or ["Mejoras y correcciones."])
        except Exception as e:
            self.fallo.emit(str(e))


class Descargador(QtCore.QThread):
    progreso = Signal(int, str)
    terminado = Signal(bool, str)

    def __init__(self, version, carpeta, parent=None):
        super().__init__(parent)
        self.version = version
        self.carpeta = Path(carpeta)

    def run(self):
        try:
            self.carpeta.mkdir(parents=True, exist_ok=True)
            zip_ruta = self.carpeta / ("GEMMA-OS-v%s.zip" % self.version)
            self.progreso.emit(5, "Conectando con GitHub...")
            url = "https://api.github.com/repos/%s/zipball/%s" % (REPO, RAMA)
            resp = _pedir(url, "application/vnd.github+json")
            total = int(resp.headers.get("Content-Length") or 0)
            hecho = 0
            with open(zip_ruta, "wb") as out:
                while True:
                    bloque = resp.read(64 * 1024)
                    if not bloque:
                        break
                    out.write(bloque)
                    hecho += len(bloque)
                    if total:
                        self.progreso.emit(
                            5 + int(75 * hecho / total),
                            "Descargando... %.1f MB" % (hecho / 1048576),
                        )
                    else:
                        self.progreso.emit(40, "Descargando... %.1f MB" % (hecho / 1048576))
            self.progreso.emit(85, "Descomprimiendo...")
            destino = self.carpeta / ("GEMMA-OS-v%s" % self.version)
            with zipfile.ZipFile(zip_ruta) as z:
                z.extractall(destino)
            self.terminado.emit(True, "Listo en %s. Tu instalación actual sigue intacta." % destino)
            plataforma.abrir(destino)
        except Exception as e:
            self.terminado.emit(False, "Falló la descarga: %s" % e)


def _mostrar_aviso(padre, version_nueva, novedades):
    from aviso_actualizacion import VentanaAvisoActualizacion

    carpeta = str(_carpeta_descarga())
    dlg = VentanaAvisoActualizacion(
        version_actual=version_local(),
        version_nueva=version_nueva,
        novedades=novedades,
        carpeta_descarga=carpeta,
        parent=padre,
    )
    _vivos.append(dlg)

    def descargar(ruta):
        d = Descargador(version_nueva, ruta, dlg)
        _vivos.append(d)
        d.progreso.connect(dlg.set_progreso)
        d.terminado.connect(dlg.finalizar_actualizacion)
        d.start()

    dlg.actualizar_solicitado.connect(descargar)
    dlg.show()
    dlg.raise_()


def verificar(padre=None):
    r = Revisor()
    _vivos.append(r)
    r.hay_nueva.connect(lambda v, n: _mostrar_aviso(padre, v, n))
    r.fallo.connect(lambda e: print("[actualizacion] no pude revisar:", e, flush=True))
    r.start()


def iniciar(padre=None):
    """Revisa 5 segundos después de abrir y luego cada 6 horas."""
    QtCore.QTimer.singleShot(PRIMERA_REVISION_MS, lambda: verificar(padre))
    t = QtCore.QTimer(padre)
    t.timeout.connect(lambda: verificar(padre))
    t.start(INTERVALO_MS)
    _vivos.append(t)


def buscar_manual(padre=None):
    """Búsqueda desde el botón: siempre muestra el resultado."""
    from PySide6 import QtWidgets

    def aviso(texto, grave=False):
        icono = QtWidgets.QMessageBox.Icon.Warning if grave else QtWidgets.QMessageBox.Icon.Information
        m = QtWidgets.QMessageBox(icono, "GEMMA OS · Actualizaciones", texto, parent=padre)
        _vivos.append(m)
        m.show()

    r = Revisor()
    _vivos.append(r)
    r.hay_nueva.connect(lambda v, n: _mostrar_aviso(padre, v, n))
    r.sin_novedad.connect(lambda: aviso("Ya tienes la última versión (%s)." % version_local()))
    r.fallo.connect(lambda e: aviso("No pude consultar GitHub:\n%s" % e, True))
    r.start()
