import os
import sys

try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:
    from PyQt6 import QtCore, QtGui, QtWidgets

Signal = getattr(QtCore, "Signal", None) or getattr(QtCore, "pyqtSignal")


ESTILO_AVISO_QSS = """
QDialog#VentanaActualizacion {
    background-color: #0A0E17;
    border: 1px solid #1E293B;
}
QFrame#ContenedorPrincipal {
    background-color: #0A0E17;
    border: 1px solid #334155;
    border-radius: 14px;
}
QLabel#MetaSuperior {
    color: #38BDF8;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 1.5px;
}
QLabel#BadgeOficial {
    background-color: rgba(16, 185, 129, 0.14);
    color: #10B981;
    border: 1px solid rgba(16, 185, 129, 0.45);
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 700;
}
QPushButton#BotonCerrar {
    background-color: transparent;
    color: #64748B;
    border: none;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 700;
    padding: 4px 8px;
}
QPushButton#BotonCerrar:hover {
    background-color: #1E293B;
    color: #F8FAFC;
}
QLabel#TituloPrincipal {
    color: #F8FAFC;
    font-size: 20px;
    font-weight: 800;
}
QLabel#Subtitulo {
    color: #94A3B8;
    font-size: 13px;
}
QFrame#TarjetaVersion, QFrame#TarjetaNovedades, QFrame#TarjetaRuta {
    background-color: #111827;
    border: 1px solid #1E293B;
    border-radius: 12px;
}
QLabel#EtiquetaCampo {
    color: #64748B;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1.2px;
}
QLabel#VersionActual {
    color: #CBD5E1;
    font-size: 14px;
    font-weight: 700;
}
QLabel#FlechaVersion {
    color: #38BDF8;
    font-size: 15px;
    font-weight: 800;
}
QLabel#VersionNueva {
    background-color: rgba(56, 189, 248, 0.14);
    color: #38BDF8;
    border: 1px solid rgba(56, 189, 248, 0.45);
    border-radius: 8px;
    padding: 3px 10px;
    font-size: 14px;
    font-weight: 800;
}
QLabel#RutaDestino {
    color: #94A3B8;
    font-family: monospace;
    font-size: 12px;
}
QScrollArea#ScrollNovedades {
    background-color: transparent;
    border: none;
}
QWidget#ContenidoNovedades {
    background-color: transparent;
}
QLabel#ItemCambio {
    color: #E2E8F0;
    font-size: 13px;
    padding: 3px 0px;
}
QLabel#EstadoProgreso {
    color: #94A3B8;
    font-size: 12px;
    font-weight: 600;
}
QProgressBar#BarraProgreso {
    background-color: #111827;
    border: 1px solid #1E293B;
    border-radius: 6px;
    height: 10px;
    text-align: center;
    color: transparent;
}
QProgressBar#BarraProgreso::chunk {
    background-color: qlineargradient(
        x1: 0, y1: 0, x2: 1, y2: 0,
        stop: 0 #0284C7, stop: 1 #10B981
    );
    border-radius: 5px;
}
QPushButton#BotonSecundario {
    background-color: #111827;
    color: #CBD5E1;
    border: 1px solid #334155;
    border-radius: 10px;
    padding: 10px 18px;
    font-size: 13px;
    font-weight: 700;
}
QPushButton#BotonSecundario:hover {
    background-color: #1E293B;
    border-color: #475569;
    color: #F8FAFC;
}
QPushButton#BotonPrimario {
    background-color: #0284C7;
    color: #F8FAFC;
    border: 1px solid #38BDF8;
    border-radius: 10px;
    padding: 10px 22px;
    font-size: 13px;
    font-weight: 800;
}
QPushButton#BotonPrimario:hover {
    background-color: #0369A1;
    border-color: #7DD3FC;
}
QPushButton#BotonPrimario:disabled, QPushButton#BotonSecundario:disabled {
    background-color: #1E293B;
    color: #64748B;
    border-color: #1E293B;
}
"""


class VentanaAvisoActualizacion(QtWidgets.QDialog):
    actualizar_solicitado = Signal(str)
    pospuesto = Signal()

    def __init__(
        self,
        version_actual: str = "0.1.5",
        version_nueva: str = "0.1.6",
        novedades: list[str] | None = None,
        canal: str = "OFICIAL",
        carpeta_descarga: str = os.path.join(os.path.expanduser("~"), "Downloads", "gemma_os_updates"),
        parent: QtWidgets.QWidget | None = None,
    ):
        super().__init__(parent)
        self._arrastrando = False
        self._offset_arrastre = QtCore.QPoint()
        self._en_progreso = False
        self.carpeta_descarga = os.path.abspath(os.path.expanduser(carpeta_descarga))

        self.setObjectName("VentanaActualizacion")
        self.setWindowTitle("GEMMA OS · Actualización disponible")
        self.setWindowFlags(
            QtCore.Qt.WindowType.Dialog
            | QtCore.Qt.WindowType.FramelessWindowHint
        )
        self.setFixedWidth(510)

        self._construir_ui(
            version_actual=version_actual,
            version_nueva=version_nueva,
            novedades=novedades or [
                "Mejoras de estabilidad en el carrusel de motores y razonamiento.",
                "Optimización de animaciones cinéticas en la interfaz editorial.",
                "Descarga aislada en la carpeta de descargas sin modificar la instalación actual.",
            ],
            canal=canal,
            carpeta_visible=self.carpeta_descarga,
        )
        self.setStyleSheet(ESTILO_AVISO_QSS)

    def _construir_ui(
        self,
        version_actual: str,
        version_nueva: str,
        novedades: list[str],
        canal: str,
        carpeta_visible: str,
    ) -> None:
        layout_raiz = QtWidgets.QVBoxLayout(self)
        layout_raiz.setContentsMargins(0, 0, 0, 0)

        contenedor = QtWidgets.QFrame()
        contenedor.setObjectName("ContenedorPrincipal")

        layout = QtWidgets.QVBoxLayout(contenedor)
        layout.setContentsMargins(22, 20, 22, 22)
        layout.setSpacing(14)

        fila_top = QtWidgets.QHBoxLayout()
        fila_top.setSpacing(10)

        lbl_meta = QtWidgets.QLabel("01 · SISTEMA DE ACTUALIZACIÓN")
        lbl_meta.setObjectName("MetaSuperior")

        lbl_badge = QtWidgets.QLabel(f"● {canal.upper()}")
        lbl_badge.setObjectName("BadgeOficial")

        btn_cerrar = QtWidgets.QPushButton("✕")
        btn_cerrar.setObjectName("BotonCerrar")
        btn_cerrar.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        btn_cerrar.clicked.connect(self._on_posponer)

        fila_top.addWidget(lbl_meta)
        fila_top.addWidget(lbl_badge)
        fila_top.addStretch()
        fila_top.addWidget(btn_cerrar)
        layout.addLayout(fila_top)

        lbl_titulo = QtWidgets.QLabel("Nueva versión de GEMMA OS lista")
        lbl_titulo.setObjectName("TituloPrincipal")

        lbl_subtitulo = QtWidgets.QLabel(
            "La actualización se instalará automáticamente conservando tus datos privados y reiniciará la aplicación."
        )
        lbl_subtitulo.setObjectName("Subtitulo")
        lbl_subtitulo.setWordWrap(True)

        layout.addWidget(lbl_titulo)
        layout.addWidget(lbl_subtitulo)

        tarjeta_ver = QtWidgets.QFrame()
        tarjeta_ver.setObjectName("TarjetaVersion")
        lay_ver = QtWidgets.QHBoxLayout(tarjeta_ver)
        lay_ver.setContentsMargins(16, 12, 16, 12)
        lay_ver.setSpacing(12)

        col_act = QtWidgets.QVBoxLayout()
        col_act.setSpacing(2)
        lbl_etq_act = QtWidgets.QLabel("INSTALADA")
        lbl_etq_act.setObjectName("EtiquetaCampo")
        lbl_v_act = QtWidgets.QLabel(f"v{version_actual.lstrip('v')}")
        lbl_v_act.setObjectName("VersionActual")
        col_act.addWidget(lbl_etq_act)
        col_act.addWidget(lbl_v_act)

        lbl_flecha = QtWidgets.QLabel("→")
        lbl_flecha.setObjectName("FlechaVersion")
        lbl_flecha.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

        col_nueva = QtWidgets.QVBoxLayout()
        col_nueva.setSpacing(2)
        lbl_etq_nueva = QtWidgets.QLabel("DISPONIBLE")
        lbl_etq_nueva.setObjectName("EtiquetaCampo")
        lbl_v_nueva = QtWidgets.QLabel(f"v{version_nueva.lstrip('v')}")
        lbl_v_nueva.setObjectName("VersionNueva")
        col_nueva.addWidget(lbl_etq_nueva)
        col_nueva.addWidget(lbl_v_nueva)

        lay_ver.addLayout(col_act)
        lay_ver.addStretch()
        lay_ver.addWidget(lbl_flecha)
        lay_ver.addStretch()
        lay_ver.addLayout(col_nueva)
        layout.addWidget(tarjeta_ver)

        tarjeta_ruta = QtWidgets.QFrame()
        tarjeta_ruta.setObjectName("TarjetaRuta")
        lay_ruta = QtWidgets.QVBoxLayout(tarjeta_ruta)
        lay_ruta.setContentsMargins(16, 10, 16, 10)
        lay_ruta.setSpacing(4)

        lbl_etq_ruta = QtWidgets.QLabel("ACTUALIZACIÓN ATÓMICA EN SITIO")
        lbl_etq_ruta.setObjectName("EtiquetaCampo")
        lbl_ruta = QtWidgets.QLabel(
            f"Instalación directa con respaldo de datos locales ({carpeta_visible})"
        )
        lbl_ruta.setObjectName("RutaDestino")
        lbl_ruta.setWordWrap(True)
        lay_ruta.addWidget(lbl_etq_ruta)
        lay_ruta.addWidget(lbl_ruta)
        layout.addWidget(tarjeta_ruta)

        tarjeta_nov = QtWidgets.QFrame()
        tarjeta_nov.setObjectName("TarjetaNovedades")
        lay_nov = QtWidgets.QVBoxLayout(tarjeta_nov)
        lay_nov.setContentsMargins(16, 14, 16, 14)
        lay_nov.setSpacing(8)

        lbl_etq_nov = QtWidgets.QLabel("CAMBIOS INCLUIDOS")
        lbl_etq_nov.setObjectName("EtiquetaCampo")
        lay_nov.addWidget(lbl_etq_nov)

        scroll = QtWidgets.QScrollArea()
        scroll.setObjectName("ScrollNovedades")
        scroll.setWidgetResizable(True)
        scroll.setMaximumHeight(130)

        cont_items = QtWidgets.QWidget()
        cont_items.setObjectName("ContenidoNovedades")
        lay_items = QtWidgets.QVBoxLayout(cont_items)
        lay_items.setContentsMargins(0, 0, 4, 0)
        lay_items.setSpacing(4)

        for linea in novedades:
            item = QtWidgets.QLabel(f"•  {linea}")
            item.setObjectName("ItemCambio")
            item.setWordWrap(True)
            lay_items.addWidget(item)

        lay_items.addStretch()
        scroll.setWidget(cont_items)
        lay_nov.addWidget(scroll)
        layout.addWidget(tarjeta_nov)

        self.lbl_estado = QtWidgets.QLabel("Descargando actualización...")
        self.lbl_estado.setObjectName("EstadoProgreso")
        self.lbl_estado.hide()

        self.barra_progreso = QtWidgets.QProgressBar()
        self.barra_progreso.setObjectName("BarraProgreso")
        self.barra_progreso.setRange(0, 100)
        self.barra_progreso.setValue(0)
        self.barra_progreso.hide()

        layout.addWidget(self.lbl_estado)
        layout.addWidget(self.barra_progreso)

        fila_botones = QtWidgets.QHBoxLayout()
        fila_botones.setSpacing(10)

        self.btn_posponer = QtWidgets.QPushButton("Más tarde")
        self.btn_posponer.setObjectName("BotonSecundario")
        self.btn_posponer.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_posponer.clicked.connect(self._on_posponer)

        self.btn_actualizar = QtWidgets.QPushButton("Instalar ahora")
        self.btn_actualizar.setObjectName("BotonPrimario")
        self.btn_actualizar.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_actualizar.clicked.connect(self._on_actualizar)

        fila_botones.addStretch()
        fila_botones.addWidget(self.btn_posponer)
        fila_botones.addWidget(self.btn_actualizar)
        layout.addLayout(fila_botones)

        layout_raiz.addWidget(contenedor)

    def _on_posponer(self) -> None:
        if self._en_progreso:
            return
        self.pospuesto.emit()
        self.reject()

    def _on_actualizar(self) -> None:
        if self._en_progreso:
            return
        self._en_progreso = True
        self.btn_actualizar.setEnabled(False)
        self.btn_posponer.setEnabled(False)
        self.btn_actualizar.setText("Instalando...")
        self.lbl_estado.show()
        self.barra_progreso.show()
        self.actualizar_solicitado.emit("")

    def set_progreso(self, porcentaje: int, mensaje: str) -> None:
        self.barra_progreso.setValue(max(0, min(100, int(porcentaje))))
        self.lbl_estado.setText(mensaje)

    def finalizar_actualizacion(self, exito: bool, mensaje: str) -> None:
        self._en_progreso = False
        self.lbl_estado.setText(mensaje)
        if exito:
            self.barra_progreso.setValue(100)
            self.btn_actualizar.setText("Reiniciando...")
        else:
            self.btn_actualizar.setText("Instalar ahora")
            self.btn_actualizar.setEnabled(True)
            self.btn_posponer.setEnabled(True)

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._arrastrando = True
            self._offset_arrastre = (
                event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            )
            event.accept()

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        if self._arrastrando:
            self.move(event.globalPosition().toPoint() - self._offset_arrastre)
            event.accept()

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        self._arrastrando = False
        event.accept()


if __name__ == "__main__":
    app = QtWidgets.QApplication(sys.argv)
    dialogo = VentanaAvisoActualizacion(
        version_actual="0.1.5",
        version_nueva="0.1.6",
        carpeta_descarga=os.path.join(os.path.expanduser("~"), "Downloads", "gemma_os_updates"),
        novedades=[
            "Nuevas animaciones cinéticas y efectos hover en el panel HUD.",
            "Sincronización unificada del selector de razonamiento en todos los motores.",
            "Descarga aislada en la carpeta de descargas sin modificar la instalación actual.",
        ],
    )

    pasos = [
        (30, "Creando la carpeta de descargas..."),
        (65, "Descargando paquete en carpeta aislada..."),
        (100, "Listo en la carpeta de descargas (instalación actual intacta)."),
    ]
    indice = {"i": 0}
    timer = QtCore.QTimer()

    def avanzar():
        i = indice["i"]
        if i < len(pasos):
            pct, msg = pasos[i]
            if pct == 100:
                dialogo.finalizar_actualizacion(True, msg)
                timer.stop()
            else:
                dialogo.set_progreso(pct, msg)
            indice["i"] += 1

    dialogo.actualizar_solicitado.connect(lambda _: timer.start(650))
    timer.timeout.connect(avanzar)

    dialogo.show()
    dialogo.raise_()
    dialogo.activateWindow()
    sys.exit(app.exec())
