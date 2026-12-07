import json
import os
import sys

try:
    from PySide6 import QtCore, QtGui, QtWidgets
except ImportError:
    from PyQt6 import QtCore, QtGui, QtWidgets

Signal = getattr(QtCore, "Signal", None) or getattr(QtCore, "pyqtSignal")


ESTILO_SELECTOR_QSS = """
QDialog#DialogoSelectorProcesos {
    background-color: #0A0E17;
    border: 1px solid #334155;
}
QFrame#ContenedorHUD {
    background-color: #0A0E17;
    border: 1px solid #334155;
    border-radius: 14px;
}
QLabel#MetaHUD {
    color: #38BDF8;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 1.5px;
}
QLabel#BadgeConteo {
    background-color: rgba(16, 185, 129, 0.14);
    color: #10B981;
    border: 1px solid rgba(16, 185, 129, 0.45);
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 700;
}
QPushButton#BtnCerrar {
    background-color: transparent;
    color: #64748B;
    border: none;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 700;
    padding: 4px 8px;
}
QPushButton#BtnCerrar:hover {
    background-color: #1E293B;
    color: #F8FAFC;
}
QLabel#TituloSelector {
    color: #F8FAFC;
    font-size: 20px;
    font-weight: 800;
}
QLabel#SubtituloSelector {
    color: #94A3B8;
    font-size: 13px;
}
QLineEdit#InputFiltro {
    background-color: #111827;
    color: #F8FAFC;
    border: 1px solid #1E293B;
    border-radius: 10px;
    padding: 9px 14px;
    font-size: 13px;
    selection-background-color: #0284C7;
}
QLineEdit#InputFiltro:focus {
    border: 1px solid #38BDF8;
    background-color: #0F172A;
}
QListWidget#ListaProcesos {
    background-color: #0B1120;
    border: 1px solid #1E293B;
    border-radius: 12px;
    padding: 8px;
    outline: none;
}
QListWidget#ListaProcesos::item {
    background-color: transparent;
    border: none;
    padding: 0px;
}
QFrame#TarjetaProceso {
    background-color: #111827;
    border: 1px solid #1E293B;
    border-radius: 10px;
}
QFrame#TarjetaProceso[seleccionado="true"] {
    background-color: #0F1E33;
    border: 1px solid #38BDF8;
}
QLabel#IndicadorRadio {
    color: #64748B;
    font-size: 16px;
    font-weight: 800;
}
QLabel#IndicadorRadio[seleccionado="true"] {
    color: #38BDF8;
}
QLabel#NombreProceso {
    color: #F8FAFC;
    font-size: 14px;
    font-weight: 700;
}
QLabel#EstadoActivo {
    background-color: rgba(16, 185, 129, 0.14);
    color: #10B981;
    border: 1px solid rgba(16, 185, 129, 0.4);
    border-radius: 7px;
    padding: 2px 8px;
    font-size: 10px;
    font-weight: 700;
}
QLabel#EstadoPausado {
    background-color: rgba(245, 158, 11, 0.14);
    color: #FBBF24;
    border: 1px solid rgba(245, 158, 11, 0.4);
    border-radius: 7px;
    padding: 2px 8px;
    font-size: 10px;
    font-weight: 700;
}
QLabel#RadicadoTexto {
    color: #38BDF8;
    font-family: monospace;
    font-size: 13px;
    font-weight: 700;
    letter-spacing: 0.8px;
}
QLabel#JuzgadoTexto {
    color: #94A3B8;
    font-size: 12px;
}
QFrame#BarraSeleccion {
    background-color: #111827;
    border: 1px solid #1E293B;
    border-radius: 10px;
}
QLabel#TextoSeleccion {
    color: #CBD5E1;
    font-size: 12px;
    font-weight: 600;
}
QFrame#BannerConfirmacion {
    background-color: rgba(127, 29, 29, 0.35);
    border: 1px solid rgba(239, 68, 68, 0.55);
    border-radius: 10px;
}
QLabel#TextoConfirmacion {
    color: #FCA5A5;
    font-size: 12px;
    font-weight: 700;
}
QLabel#FeedbackAccion {
    color: #38BDF8;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#BtnCerrarInferior {
    background-color: #111827;
    color: #CBD5E1;
    border: 1px solid #334155;
    border-radius: 10px;
    padding: 10px 14px;
    font-size: 12px;
    font-weight: 700;
}
QPushButton#BtnCerrarInferior:hover {
    background-color: #1E293B;
    color: #F8FAFC;
}
QPushButton#BtnEliminar {
    background-color: rgba(153, 27, 27, 0.35);
    color: #FCA5A5;
    border: 1px solid rgba(239, 68, 68, 0.55);
    border-radius: 10px;
    padding: 10px 14px;
    font-size: 12px;
    font-weight: 800;
}
QPushButton#BtnEliminar:hover {
    background-color: #B91C1C;
    border-color: #F87171;
    color: #FFFFFF;
}
QPushButton#BtnDescargarProvidencia {
    background-color: rgba(6, 95, 70, 0.45);
    color: #6EE7B7;
    border: 1px solid rgba(16, 185, 129, 0.55);
    border-radius: 10px;
    padding: 10px 14px;
    font-size: 12px;
    font-weight: 800;
}
QPushButton#BtnDescargarProvidencia:hover {
    background-color: #059669;
    border-color: #34D399;
    color: #FFFFFF;
}
QPushButton#BtnVerificar {
    background-color: #0284C7;
    color: #F8FAFC;
    border: 1px solid #38BDF8;
    border-radius: 10px;
    padding: 10px 16px;
    font-size: 12px;
    font-weight: 800;
}
QPushButton#BtnVerificar:hover {
    background-color: #0369A1;
    border-color: #7DD3FC;
}
QPushButton#BtnEliminar:disabled,
QPushButton#BtnDescargarProvidencia:disabled,
QPushButton#BtnVerificar:disabled {
    background-color: #1E293B;
    color: #475569;
    border-color: #1E293B;
}
QPushButton#BtnConfirmarSi {
    background-color: #DC2626;
    color: #FFFFFF;
    border: 1px solid #F87171;
    border-radius: 8px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 800;
}
QPushButton#BtnConfirmarSi:hover {
    background-color: #B91C1C;
}
QPushButton#BtnConfirmarNo {
    background-color: #1E293B;
    color: #E2E8F0;
    border: 1px solid #475569;
    border-radius: 8px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 700;
}
"""


class TarjetaProcesoItem(QtWidgets.QFrame):
    """Tarjeta visual seleccionable para cada expediente."""

    def __init__(self, datos: dict, parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        self.datos = datos
        self.setObjectName("TarjetaProceso")
        self.setProperty("seleccionado", False)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(12)

        self.lbl_radio = QtWidgets.QLabel("○")
        self.lbl_radio.setObjectName("IndicadorRadio")
        self.lbl_radio.setProperty("seleccionado", False)
        self.lbl_radio.setFixedWidth(20)
        self.lbl_radio.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)

        col_info = QtWidgets.QVBoxLayout()
        col_info.setSpacing(4)

        fila_superior = QtWidgets.QHBoxLayout()
        fila_superior.setSpacing(8)

        nombre = datos.get("nombre") or datos.get("alias") or "Sin nombre asignado"
        lbl_nombre = QtWidgets.QLabel(nombre)
        lbl_nombre.setObjectName("NombreProceso")

        activo = datos.get("activo", True)
        lbl_estado = QtWidgets.QLabel("ACTIVO" if activo else "PAUSADO")
        lbl_estado.setObjectName("EstadoActivo" if activo else "EstadoPausado")

        fila_superior.addWidget(lbl_nombre)
        fila_superior.addStretch()
        fila_superior.addWidget(lbl_estado)

        radicado = str(datos.get("radicado", ""))
        lbl_radicado = QtWidgets.QLabel(radicado)
        lbl_radicado.setObjectName("RadicadoTexto")

        juzgado = datos.get("juzgado") or "Despacho no especificado"
        lbl_juzgado = QtWidgets.QLabel(juzgado)
        lbl_juzgado.setObjectName("JuzgadoTexto")
        lbl_juzgado.setWordWrap(True)

        col_info.addLayout(fila_superior)
        col_info.addWidget(lbl_radicado)
        col_info.addWidget(lbl_juzgado)

        layout.addWidget(self.lbl_radio)
        layout.addLayout(col_info, 1)

    def set_seleccionado(self, estado: bool) -> None:
        self.setProperty("seleccionado", estado)
        self.lbl_radio.setProperty("seleccionado", estado)
        self.lbl_radio.setText("◉" if estado else "○")
        self.style().unpolish(self)
        self.style().polish(self)
        self.lbl_radio.style().unpolish(self.lbl_radio)
        self.lbl_radio.style().polish(self.lbl_radio)


class SelectorProcesosRadicados(QtWidgets.QDialog):
    """Ventana modal para seleccionar un proceso y verificarlo, descargar su última providencia o eliminarlo."""

    verificar_solicitado = Signal(dict)
    descargar_providencia_solicitado = Signal(dict)
    eliminar_solicitado = Signal(dict)

    def __init__(
        self,
        procesos: list[dict] | None = None,
        parent: QtWidgets.QWidget | None = None,
    ):
        super().__init__(parent)
        self._arrastrando = False
        self._offset_arrastre = QtCore.QPoint()
        self._procesos: list[dict] = list(procesos or [])

        self.setObjectName("DialogoSelectorProcesos")
        self.setWindowTitle("GEMMA OS · Procesos y Radicados")
        self.setWindowFlags(
            QtCore.Qt.WindowType.Dialog
            | QtCore.Qt.WindowType.FramelessWindowHint
        )
        self.setFixedWidth(680)
        self.setMinimumHeight(550)

        self._construir_ui()
        self.setStyleSheet(ESTILO_SELECTOR_QSS)
        self._poblar_lista(self._procesos)

    def _construir_ui(self) -> None:
        layout_raiz = QtWidgets.QVBoxLayout(self)
        layout_raiz.setContentsMargins(0, 0, 0, 0)

        contenedor = QtWidgets.QFrame()
        contenedor.setObjectName("ContenedorHUD")

        layout = QtWidgets.QVBoxLayout(contenedor)
        layout.setContentsMargins(22, 20, 22, 22)
        layout.setSpacing(13)

        # Cabecera HUD
        fila_top = QtWidgets.QHBoxLayout()
        fila_top.setSpacing(10)

        lbl_meta = QtWidgets.QLabel("02 · DIRECTORIO DE PROCESOS")
        lbl_meta.setObjectName("MetaHUD")

        self.lbl_conteo = QtWidgets.QLabel("● 0 PROCESOS")
        self.lbl_conteo.setObjectName("BadgeConteo")

        btn_cerrar = QtWidgets.QPushButton("✕")
        btn_cerrar.setObjectName("BtnCerrar")
        btn_cerrar.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        btn_cerrar.clicked.connect(self.reject)

        fila_top.addWidget(lbl_meta)
        fila_top.addWidget(self.lbl_conteo)
        fila_top.addStretch()
        fila_top.addWidget(btn_cerrar)
        layout.addLayout(fila_top)

        # Título y subtítulo
        lbl_titulo = QtWidgets.QLabel("Radicados y procesos registrados")
        lbl_titulo.setObjectName("TituloSelector")

        lbl_subtitulo = QtWidgets.QLabel(
            "Selecciona un expediente para verificar actuaciones, descargar la providencia de la última actuación procesal o eliminarlo."
        )
        lbl_subtitulo.setObjectName("SubtituloSelector")
        lbl_subtitulo.setWordWrap(True)

        layout.addWidget(lbl_titulo)
        layout.addWidget(lbl_subtitulo)

        # Buscador rápido
        self.input_filtro = QtWidgets.QLineEdit()
        self.input_filtro.setObjectName("InputFiltro")
        self.input_filtro.setPlaceholderText(
            "Filtrar por nombre del usuario, radicado o juzgado..."
        )
        self.input_filtro.textChanged.connect(self._filtrar_procesos)
        layout.addWidget(self.input_filtro)

        # Lista seleccionadora
        self.lista_procesos = QtWidgets.QListWidget()
        self.lista_procesos.setObjectName("ListaProcesos")
        self.lista_procesos.setSpacing(6)
        self.lista_procesos.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self.lista_procesos.setVerticalScrollMode(
            QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        self.lista_procesos.currentItemChanged.connect(self._on_cambio_seleccion)
        layout.addWidget(self.lista_procesos, 1)

        # Indicador de selección actual
        barra_sel = QtWidgets.QFrame()
        barra_sel.setObjectName("BarraSeleccion")
        lay_sel = QtWidgets.QHBoxLayout(barra_sel)
        lay_sel.setContentsMargins(14, 9, 14, 9)

        self.lbl_seleccion = QtWidgets.QLabel("Ningún proceso seleccionado")
        self.lbl_seleccion.setObjectName("TextoSeleccion")
        lay_sel.addWidget(self.lbl_seleccion)
        layout.addWidget(barra_sel)

        # Banner de confirmación inline para eliminar
        self.banner_confirmacion = QtWidgets.QFrame()
        self.banner_confirmacion.setObjectName("BannerConfirmacion")
        lay_conf = QtWidgets.QHBoxLayout(self.banner_confirmacion)
        lay_conf.setContentsMargins(14, 10, 14, 10)
        lay_conf.setSpacing(8)

        self.lbl_confirmacion = QtWidgets.QLabel("")
        self.lbl_confirmacion.setObjectName("TextoConfirmacion")
        self.lbl_confirmacion.setWordWrap(True)

        btn_si = QtWidgets.QPushButton("Sí, eliminar")
        btn_si.setObjectName("BtnConfirmarSi")
        btn_si.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        btn_si.clicked.connect(self._confirmar_eliminacion)

        btn_no = QtWidgets.QPushButton("Cancelar")
        btn_no.setObjectName("BtnConfirmarNo")
        btn_no.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        btn_no.clicked.connect(self.banner_confirmacion.hide)

        lay_conf.addWidget(self.lbl_confirmacion, 1)
        lay_conf.addWidget(btn_si)
        lay_conf.addWidget(btn_no)
        self.banner_confirmacion.hide()
        layout.addWidget(self.banner_confirmacion)

        # Mensaje de estado visual
        self.lbl_feedback = QtWidgets.QLabel("")
        self.lbl_feedback.setObjectName("FeedbackAccion")
        self.lbl_feedback.hide()
        layout.addWidget(self.lbl_feedback)

        # Botones de acción principales
        fila_botones = QtWidgets.QHBoxLayout()
        fila_botones.setSpacing(8)

        self.btn_cerrar = QtWidgets.QPushButton("Cerrar")
        self.btn_cerrar.setObjectName("BtnCerrarInferior")
        self.btn_cerrar.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_cerrar.clicked.connect(self.reject)

        self.btn_eliminar = QtWidgets.QPushButton("Eliminar proceso")
        self.btn_eliminar.setObjectName("BtnEliminar")
        self.btn_eliminar.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_eliminar.setEnabled(False)
        self.btn_eliminar.clicked.connect(self._solicitar_confirmacion_eliminar)

        self.btn_descargar_providencia = QtWidgets.QPushButton(
            "Descargar última providencia"
        )
        self.btn_descargar_providencia.setObjectName("BtnDescargarProvidencia")
        self.btn_descargar_providencia.setToolTip(
            "Descargar la providencia de la última actuación procesal"
        )
        self.btn_descargar_providencia.setCursor(
            QtCore.Qt.CursorShape.PointingHandCursor
        )
        self.btn_descargar_providencia.setEnabled(False)
        self.btn_descargar_providencia.clicked.connect(self._on_descargar_providencia)

        self.btn_verificar = QtWidgets.QPushButton("Verificar proceso")
        self.btn_verificar.setObjectName("BtnVerificar")
        self.btn_verificar.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_verificar.setEnabled(False)
        self.btn_verificar.clicked.connect(self._on_verificar)

        fila_botones.addWidget(self.btn_cerrar)
        fila_botones.addStretch()
        fila_botones.addWidget(self.btn_eliminar)
        fila_botones.addWidget(self.btn_descargar_providencia)
        fila_botones.addWidget(self.btn_verificar)
        layout.addLayout(fila_botones)

        layout_raiz.addWidget(contenedor)

    def _poblar_lista(self, lista: list[dict]) -> None:
        self.lista_procesos.clear()
        for proc in lista:
            item = QtWidgets.QListWidgetItem(self.lista_procesos)
            tarjeta = TarjetaProcesoItem(proc)
            item.setSizeHint(tarjeta.sizeHint())
            self.lista_procesos.addItem(item)
            self.lista_procesos.setItemWidget(item, tarjeta)

        total = len(self._procesos)
        etiqueta = "1 PROCESO" if total == 1 else f"{total} PROCESOS"
        self.lbl_conteo.setText(f"● {etiqueta}")
        self._actualizar_estado_botones()

    def _filtrar_procesos(self, texto: str) -> None:
        consulta = texto.strip().lower()
        self.banner_confirmacion.hide()
        if not consulta:
            self._poblar_lista(self._procesos)
            return

        filtrados = [
            p
            for p in self._procesos
            if consulta in str(p.get("radicado", "")).lower()
            or consulta in str(p.get("nombre", "")).lower()
            or consulta in str(p.get("alias", "")).lower()
            or consulta in str(p.get("juzgado", "")).lower()
        ]
        self._poblar_lista(filtrados)

    def _on_cambio_seleccion(
        self,
        actual: QtWidgets.QListWidgetItem | None,
        anterior: QtWidgets.QListWidgetItem | None,
    ) -> None:
        self.banner_confirmacion.hide()
        if anterior is not None:
            widget_ant = self.lista_procesos.itemWidget(anterior)
            if isinstance(widget_ant, TarjetaProcesoItem):
                widget_ant.set_seleccionado(False)

        if actual is not None:
            widget_act = self.lista_procesos.itemWidget(actual)
            if isinstance(widget_act, TarjetaProcesoItem):
                widget_act.set_seleccionado(True)

        self._actualizar_estado_botones()

    def _actualizar_estado_botones(self) -> None:
        datos = self.proceso_seleccionado()
        hay_seleccion = datos is not None
        self.btn_eliminar.setEnabled(hay_seleccion)
        self.btn_descargar_providencia.setEnabled(hay_seleccion)
        self.btn_verificar.setEnabled(hay_seleccion)
        if hay_seleccion:
            nombre = datos.get("nombre") or datos.get("alias") or "Expediente"
            radicado = datos.get("radicado", "")
            self.lbl_seleccion.setText(f"Seleccionado: {nombre}  ·  {radicado}")
        else:
            self.lbl_seleccion.setText("Ningún proceso seleccionado")

    def proceso_seleccionado(self) -> dict | None:
        item = self.lista_procesos.currentItem()
        if item is None:
            return None
        widget = self.lista_procesos.itemWidget(item)
        if isinstance(widget, TarjetaProcesoItem):
            return widget.datos
        return None

    def _on_verificar(self) -> None:
        datos = self.proceso_seleccionado()
        if not datos:
            return
        self.banner_confirmacion.hide()
        nombre = datos.get("nombre") or datos.get("alias") or "proceso"
        self.lbl_feedback.setText(
            f"Verificando proceso {datos.get('radicado', '')} ({nombre})..."
        )
        self.lbl_feedback.show()
        self.verificar_solicitado.emit(datos)

    def _on_descargar_providencia(self) -> None:
        datos = self.proceso_seleccionado()
        if not datos:
            return
        self.banner_confirmacion.hide()
        nombre = datos.get("nombre") or datos.get("alias") or "proceso"
        self.lbl_feedback.setText(
            f"Descargando providencia de la última actuación procesal · {nombre} ({datos.get('radicado', '')})..."
        )
        self.lbl_feedback.show()
        self.descargar_providencia_solicitado.emit(datos)

    def _solicitar_confirmacion_eliminar(self) -> None:
        datos = self.proceso_seleccionado()
        if not datos:
            return
        nombre = datos.get("nombre") or datos.get("alias") or "este proceso"
        radicado = datos.get("radicado", "")
        self.lbl_confirmacion.setText(
            f"¿Eliminar el proceso de {nombre} ({radicado})?"
        )
        self.banner_confirmacion.show()

    def _confirmar_eliminacion(self) -> None:
        datos = self.proceso_seleccionado()
        if not datos:
            return
        self.banner_confirmacion.hide()
        radicado_objetivo = datos.get("radicado")
        self._procesos = [
            p for p in self._procesos if p.get("radicado") != radicado_objetivo
        ]
        self._filtrar_procesos(self.input_filtro.text())
        self.lbl_feedback.setText(
            f"Proceso {radicado_objetivo} eliminado de la vista."
        )
        self.lbl_feedback.show()
        self.eliminar_solicitado.emit(datos)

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


def _cargar_procesos_demo() -> list[dict]:
    ruta_json = os.path.join(os.path.dirname(os.path.abspath(__file__)), "radicados.json")
    if os.path.exists(ruta_json):
        try:
            with open(ruta_json, "r", encoding="utf-8") as f:
                contenido = json.load(f)
            procesos = [dict(p, juzgado=p.get("juzgado") or p.get("despacho", "")) for p in contenido.get("procesos", [])]
            if procesos:
                return procesos
        except Exception:
            pass

    return [
        {
            "radicado": "13001400300920230041100",
            "nombre": "Jorge Luis Quintana Izquierdo",
            "juzgado": "Juzgado 009 Civil Municipal de Cartagena",
            "activo": True,
        },
        {
            "radicado": "13001310300420240011800",
            "nombre": "Inversiones Caribe S.A.S.",
            "juzgado": "Juzgado 004 Civil del Circuito de Cartagena",
            "activo": True,
        },
        {
            "radicado": "13001418900220220089500",
            "nombre": "María Fernanda Castellanos",
            "juzgado": "Juzgado 002 de Pequeñas Causas de Cartagena",
            "activo": False,
        },
    ]


if __name__ == "__main__":
    app = QtWidgets.QApplication(sys.argv)
    selector = SelectorProcesosRadicados(procesos=_cargar_procesos_demo())
    selector.verificar_solicitado.connect(
        lambda p: print("Verificar solicitado:", p)
    )
    selector.descargar_providencia_solicitado.connect(
        lambda p: print("Descargar última providencia solicitado:", p)
    )
    selector.eliminar_solicitado.connect(
        lambda p: print("Eliminar solicitado:", p)
    )
    selector.show()
    selector.raise_()
    selector.activateWindow()
    sys.exit(app.exec())