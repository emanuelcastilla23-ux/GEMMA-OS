"""Ventana de la encuesta de correo asistido (R4A.3). Solo presentación: no envía correos."""
import json
import os
import sys

from PySide6.QtCore import QObject, QProcess, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QDialog, QFileDialog, QMessageBox, QVBoxLayout

import correo_asistente
import correo_credenciales
import correo_intencion

BASE = os.path.dirname(os.path.abspath(__file__))
_PREFIJO = "__GEMMA__"
_URL_VINCULADOR = "http://127.0.0.1:8765/"


def _error_programacion_gmail(almacen):
    import correo_gmail

    estado = almacen.resumen_cuentas()
    return "" if estado["gmail"]["apps_script_configurado"] else correo_gmail.ERROR_APPS_SCRIPT


class _PaginaCorreo(QWebEnginePage):
    def __init__(self, dialogo, parent=None):
        super().__init__(parent)
        self._dialogo = dialogo

    def javaScriptConsoleMessage(self, nivel, mensaje, linea, origen):
        if mensaje.startswith(_PREFIJO):
            try:
                datos = json.loads(mensaje[len(_PREFIJO):])
            except ValueError:
                return
            QTimer.singleShot(0, lambda d=datos: self._dialogo.al_evento(d))


def _ejecutor_ia(prompt):
    import motor

    r = motor.ejecutar(prompt, solo_lectura=True)
    return getattr(r, "stdout", "") or ""


class DialogoCorreo(QDialog):
    def __init__(self, borrador=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Correo asistido · GEMMA OS")
        self.resize(900, 820)
        self._borrador = borrador or {}
        self._listo = False
        import correo_cola
        import plataforma

        self.almacen = correo_credenciales.AlmacenCuentas()
        cola = correo_cola.ColaCorreos(
            os.path.join(plataforma.carpeta_asistente(), "correos_cola.sqlite"),
            correo_cola.DespachadorReal(self.almacen),
        )
        self.controlador = correo_asistente.ControladorCorreo(
            correo_asistente.AsistenteRedaccion(_ejecutor_ia), cola=cola
        )
        self._web = QWebEngineView(self)
        pagina = _PaginaCorreo(self, self._web)
        self._web.setPage(pagina)
        ajustes = pagina.settings()
        ajustes.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        ajustes.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        pagina.setBackgroundColor(QColor("#0c0e14"))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self._web)
        self._web.load(QUrl.fromLocalFile(os.path.join(BASE, "correo_asistido.html")))
        self._proceso_vinculador = QProcess(self)
        self._proceso_vinculador.readyReadStandardError.connect(self._leer_error_vinculador)
        self._proceso_vinculador.finished.connect(self._vinculador_finalizado)
        self._proceso_vinculador.errorOccurred.connect(self._fallo_inicio_vinculador)

    def _js(self, funcion, *args):
        codigo = "if(window.gemmaCorreo&&gemmaCorreo.%s)gemmaCorreo.%s(%s);" % (
            funcion, funcion, ",".join(json.dumps(a, ensure_ascii=False) for a in args))
        self._web.page().runJavaScript(codigo)

    def al_evento(self, d):
        accion = d.get("a")
        if accion == "correo_listo":
            self._listo = True
            self._js("init", self._borrador)
            for func, args in self.controlador.manejar(d):
                self._js(func, *args)
            self._actualizar_estado_cuentas()
        elif accion == "correo_actualizar_cuentas":
            self._actualizar_estado_cuentas()
        elif accion == "correo_vincular":
            self._lanzar_vinculador()
        elif accion == "correo_confirmar":
            payload = d.get("payload") or {}
            if (
                isinstance(payload, dict)
                and payload.get("provider") == "gmail"
                and payload.get("send_mode") == "scheduled"
            ):
                try:
                    error = _error_programacion_gmail(self.almacen)
                except (correo_credenciales.CuentaNoVinculada, OSError):
                    self._js("toast", "No se pudo verificar Gmail", "Revisa la configuración local de cuentas.", "error")
                    return
                if error:
                    self._js("programacionGmailNoDisponible")
                    return
            for func, args in self.controlador.manejar(d):
                self._js(func, *args)
        elif accion == "correo_cerrar":
            self.close()
        elif accion == "correo_adjuntar":
            rutas, _f = QFileDialog.getOpenFileNames(self, "Adjuntar archivos al correo")
            for func, args in self.controlador.adjuntos_desde_rutas(rutas):
                self._js(func, *args)
        else:
            for func, args in self.controlador.manejar(d):
                self._js(func, *args)

    def _actualizar_estado_cuentas(self):
        try:
            estado = self.almacen.resumen_cuentas()
        except (correo_credenciales.CuentaNoVinculada, OSError):
            self._js("toast", "No se pudo cargar el estado de cuentas", "Revisa la configuración local.", "error")
            return
        self._js("setAccountStatus", estado)

    def _lanzar_vinculador(self):
        if self._proceso_vinculador.state() != QProcess.ProcessState.NotRunning:
            QDesktopServices.openUrl(QUrl(_URL_VINCULADOR))
            return
        self._proceso_vinculador.start(sys.executable, [os.path.join(BASE, "vincular_correo.py")])

    def _leer_error_vinculador(self):
        mensaje = bytes(self._proceso_vinculador.readAllStandardError()).decode("utf-8", "replace")
        if "puerto 8765 ocupado" in mensaje.lower():
            QMessageBox.warning(self, "Vincular cuenta", "El puerto 8765 está ocupado. Cierra la otra encuesta e inténtalo de nuevo.")
        elif mensaje.startswith("Abre esta dirección en tu navegador:"):
            QDesktopServices.openUrl(QUrl(_URL_VINCULADOR))
        elif mensaje:
            QMessageBox.warning(self, "Vincular cuenta", "No se pudo iniciar la encuesta de correo.")

    def _fallo_inicio_vinculador(self, _error):
        QMessageBox.warning(self, "Vincular cuenta", "No se pudo iniciar la encuesta de correo.")

    def _vinculador_finalizado(self, codigo, _estado):
        self._leer_error_vinculador()
        if codigo == 0:
            self._actualizar_estado_cuentas()

    def closeEvent(self, evento):
        if self._proceso_vinculador.state() != QProcess.ProcessState.NotRunning:
            self._proceso_vinculador.kill()
        super().closeEvent(evento)

    def precargar(self, borrador):
        self._borrador = borrador or {}
        if self._listo:
            self._js("init", self._borrador)


class GestorCorreo(QObject):
    """Abre el modal pre-llenado desde el chat. Seguro entre hilos (señal Qt)."""

    abrir = Signal(dict)

    def __init__(self, ventana):
        super().__init__(ventana)
        self._ventana = ventana
        self._dialogo = None
        self.abrir.connect(self._abrir)
        correo_intencion.registrar_abridor_modal(self.abrir.emit)

    def _abrir(self, borrador):
        if self._dialogo is None:
            self._dialogo = DialogoCorreo(borrador, self._ventana)
            self._dialogo.finished.connect(lambda *_: setattr(self, "_dialogo", None))
        else:
            self._dialogo.precargar(borrador)
        self._dialogo.show()
        self._dialogo.raise_()
        self._dialogo.activateWindow()
