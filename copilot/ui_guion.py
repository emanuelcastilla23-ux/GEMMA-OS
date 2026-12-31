"""Vista de preparación y edición de Guion de Audiencia (PySide6, estilo GEMMA OS)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .engine import generar_guion
from .reglas_procesales import crear_guion_desde_plantilla, listar_jurisdicciones
from .schemas import EtapaAudiencia, GuionAudiencia, PreguntaTestigo
from .storage import guardar_guion, listar_pdfs_radicado, listar_radicados_gemma


def _estilo_badge_interviniente(turno: str) -> tuple[str, str]:
    """Devuelve (etiqueta, style_qss) según el interviniente de la etapa."""
    t = (turno or "").lower()
    if "juez" in t or "despacho" in t or "jueza" in t:
        return (
            "JUEZ",
            "background:#1E1B4B; color:#A5B4FC; border:1px solid #4338CA; "
            "border-radius:8px; padding:2px 7px; font-size:10px; font-weight:700;",
        )
    if "contraparte" in t or "defensa" in t or "demandado" in t or "fiscal" in t:
        return (
            "CONTRAPARTE",
            "background:#2A1215; color:#FCA5A5; border:1px solid #991B1B; "
            "border-radius:8px; padding:2px 7px; font-size:10px; font-weight:700;",
        )
    if "testigo" in t or "perito" in t:
        return (
            "TESTIGO",
            "background:#291F0B; color:#FCD34D; border:1px solid #B45309; "
            "border-radius:8px; padding:2px 7px; font-size:10px; font-weight:700;",
        )
    return (
        "APODERADO",
        "background:#0C2D3A; color:#7DD3FC; border:1px solid #0284C7; "
        "border-radius:8px; padding:2px 7px; font-size:10px; font-weight:700;",
    )


class _TarjetaEtapa(QFrame):
    """Tarjeta seleccionable para una etapa del guion con badge por interviniente."""

    clicked = Signal(int)

    def __init__(self, idx: int, etapa: EtapaAudiencia, activa: bool = False) -> None:
        super().__init__()
        self._idx = idx
        self.setObjectName("etapaCard")
        self.setProperty("activa", "true" if activa else "false")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(4)

        top = QHBoxLayout()
        etiqueta, estilo = _estilo_badge_interviniente(etapa.turno_principal)
        lbl_badge = QLabel(etiqueta)
        lbl_badge.setStyleSheet(estilo)
        lbl_min = QLabel(f"{max(1, int(etapa.duracion_min))}m")
        lbl_min.setStyleSheet("color:#9CA3AF; font-size:11px; background:transparent;")
        top.addWidget(lbl_badge)
        top.addStretch(1)
        top.addWidget(lbl_min)

        lbl_nom = QLabel(f"{etapa.orden}. {etapa.nombre}")
        lbl_nom.setWordWrap(True)
        lbl_nom.setStyleSheet("color:#F3F4F6; font-weight:600; font-size:12px; background:transparent;")

        lay.addLayout(top)
        lay.addWidget(lbl_nom)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._idx)
        super().mousePressEvent(event)


class _GeneradorWorker(QThread):
    listo = Signal(object)  # GuionAudiencia
    fallo = Signal(str)

    def __init__(self, kwargs: dict) -> None:
        super().__init__()
        self._kwargs = kwargs

    def run(self) -> None:
        try:
            guion = generar_guion(**self._kwargs)
            self.listo.emit(guion)
        except Exception as exc:
            self.fallo.emit(str(exc))


class PrepararGuionWidget(QWidget):
    """Panel izquierdo compacto (insumos) + panel derecho (tarjetas por etapa, edición y Lanzar en Vivo)."""

    solicitar_volver = Signal()
    solicitar_lanzar_vivo = Signal(object)  # GuionAudiencia
    guion_guardado = Signal(object)  # GuionAudiencia

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._guion: GuionAudiencia | None = None
        self._etapa_actual_idx: int = -1
        self._cargando_etapa = False
        self._pdfs_sueltos: list[Path] = []
        self._pdfs_radicado: list[Path] = []
        self._worker: _GeneradorWorker | None = None
        self._chips_jur: dict[str, QPushButton] = {}
        self._jurisdiccion_actual = "civil"

        self._construir_ui()
        self._cargar_radicados()
        self.cargar_guion(
            crear_guion_desde_plantilla(
                titulo="Nueva Audiencia",
                jurisdiccion="civil",
                rol_procesal="Apoderado demandante",
            )
        )

    def _construir_ui(self) -> None:
        raiz = QVBoxLayout(self)
        raiz.setContentsMargins(16, 14, 16, 14)
        raiz.setSpacing(10)

        # Barra superior
        barra = QHBoxLayout()
        btn_volver = QPushButton("← Menú")
        btn_volver.clicked.connect(self.solicitar_volver.emit)
        lbl_top = QLabel("Preparar Guion de Audiencia")
        lbl_top.setObjectName("titulo")
        self.lbl_estado = QLabel("Listo")
        self.lbl_estado.setObjectName("badgeInfo")
        self.btn_lanzar_vivo = QPushButton("Lanzar en Vivo")
        self.btn_lanzar_vivo.setObjectName("enVivo")
        self.btn_lanzar_vivo.clicked.connect(self._lanzar_en_vivo)

        barra.addWidget(btn_volver)
        barra.addSpacing(8)
        barra.addWidget(lbl_top)
        barra.addStretch(1)
        barra.addWidget(self.lbl_estado)
        barra.addSpacing(6)
        barra.addWidget(self.btn_lanzar_vivo)
        raiz.addLayout(barra)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # ---------------- PANEL IZQUIERDO COMPACTO ----------------
        panel_izq = QFrame()
        panel_izq.setObjectName("panel")
        panel_izq.setMaximumWidth(400)
        lay_izq = QVBoxLayout(panel_izq)
        lay_izq.setContentsMargins(14, 14, 14, 14)
        lay_izq.setSpacing(10)

        lbl_ins = QLabel("1. Caso y Documentos")
        lbl_ins.setObjectName("seccion")
        lay_izq.addWidget(lbl_ins)

        form = QFormLayout()
        form.setSpacing(8)

        self.cmb_radicado = QComboBox()
        self.cmb_radicado.currentIndexChanged.connect(self._al_cambiar_radicado)

        self.txt_titulo = QLineEdit()
        self.txt_titulo.setPlaceholderText("Ej. Audiencia inicial proceso ejecutivo")

        self.txt_rol = QLineEdit()
        self.txt_rol.setPlaceholderText("Ej. Apoderado demandante, Defensa, Fiscalía")
        self.txt_rol.setText("Apoderado demandante")

        form.addRow("Radicado:", self.cmb_radicado)
        form.addRow("Título:", self.txt_titulo)
        form.addRow("Rol:", self.txt_rol)
        lay_izq.addLayout(form)

        # Chips de jurisdicción
        lbl_jur = QLabel("Jurisdicción:")
        lbl_jur.setObjectName("subtitulo")
        lay_izq.addWidget(lbl_jur)

        chips_row = QHBoxLayout()
        chips_row.setSpacing(6)
        self._grupo_jur = QButtonGroup(self)
        self._grupo_jur.setExclusive(True)
        for clave, etiqueta in listar_jurisdicciones():
            btn = QPushButton(etiqueta.split("—")[0].strip())
            btn.setObjectName("chipJur")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _checked, c=clave: self._seleccionar_jurisdiccion(c))
            self._grupo_jur.addButton(btn)
            self._chips_jur[clave] = btn
            chips_row.addWidget(btn)
        if "civil" in self._chips_jur:
            self._chips_jur["civil"].setChecked(True)
        lay_izq.addLayout(chips_row)

        # Combo oculto/sincronizado por compatibilidad interna
        self.cmb_jurisdiccion = QComboBox()
        for clave, etiqueta in listar_jurisdicciones():
            self.cmb_jurisdiccion.addItem(etiqueta, clave)
        self.cmb_jurisdiccion.setVisible(False)

        lay_izq.addWidget(QLabel("Testigos (coma o salto de línea):"))
        self.txt_testigos = QTextEdit()
        self.txt_testigos.setFixedHeight(56)
        self.txt_testigos.setPlaceholderText("Ej. María Pérez, Carlos Gómez")
        lay_izq.addWidget(self.txt_testigos)

        lay_izq.addWidget(QLabel("Hechos relevantes / objetivo:"))
        self.txt_hechos = QTextEdit()
        self.txt_hechos.setFixedHeight(86)
        self.txt_hechos.setPlaceholderText("Resume hechos clave, pretensiones o excepciones...")
        lay_izq.addWidget(self.txt_hechos)

        lay_izq.addWidget(QLabel("PDFs vinculados (expediente + sueltos):"))
        self.lista_pdfs = QListWidget()
        self.lista_pdfs.setFixedHeight(84)
        lay_izq.addWidget(self.lista_pdfs)

        fila_pdf = QHBoxLayout()
        btn_pdf = QPushButton("Cargar PDFs...")
        btn_pdf.clicked.connect(self._agregar_pdfs)
        btn_limpiar_pdf = QPushButton("Quitar sueltos")
        btn_limpiar_pdf.clicked.connect(self._limpiar_pdfs_sueltos)
        fila_pdf.addWidget(btn_pdf)
        fila_pdf.addWidget(btn_limpiar_pdf)
        lay_izq.addLayout(fila_pdf)

        fila_gen = QHBoxLayout()
        self.btn_plantilla = QPushButton("Plantilla base")
        self.btn_plantilla.clicked.connect(self._aplicar_plantilla_local)
        self.btn_generar = QPushButton("Generar con IA")
        self.btn_generar.setObjectName("primario")
        self.btn_generar.clicked.connect(self._generar_con_ia)
        fila_gen.addWidget(self.btn_plantilla)
        fila_gen.addWidget(self.btn_generar)
        lay_izq.addLayout(fila_gen)
        lay_izq.addStretch(1)

        # ---------------- PANEL DERECHO ----------------
        panel_der = QFrame()
        panel_der.setObjectName("panel")
        lay_der = QVBoxLayout(panel_der)
        lay_der.setContentsMargins(14, 14, 14, 14)
        lay_der.setSpacing(10)

        cab_der = QHBoxLayout()
        lbl_guion = QLabel("2. Guion por Etapas y Banco de Preguntas")
        lbl_guion.setObjectName("seccion")
        self.btn_guardar = QPushButton("Guardar Guion")
        self.btn_guardar.setObjectName("primario")
        self.btn_guardar.clicked.connect(self._guardar_actual)
        cab_der.addWidget(lbl_guion)
        cab_der.addStretch(1)
        cab_der.addWidget(self.btn_guardar)
        lay_der.addLayout(cab_der)

        cuerpo_der = QHBoxLayout()
        cuerpo_der.setSpacing(12)

        # Columna de tarjetas de etapa
        self.scroll_etapas = QScrollArea()
        self.scroll_etapas.setWidgetResizable(True)
        self.scroll_etapas.setMinimumWidth(225)
        self.scroll_etapas.setMaximumWidth(270)
        self._contenedor_etapas = QWidget()
        self._lay_etapas = QVBoxLayout(self._contenedor_etapas)
        self._lay_etapas.setContentsMargins(2, 2, 6, 2)
        self._lay_etapas.setSpacing(8)
        self._lay_etapas.addStretch(1)
        self.scroll_etapas.setWidget(self._contenedor_etapas)
        cuerpo_der.addWidget(self.scroll_etapas, 3)

        # Editor en línea de la etapa seleccionada
        editor_etapa = QVBoxLayout()
        editor_etapa.setSpacing(8)

        cab_etapa = QHBoxLayout()
        self.lbl_badge_activa = QLabel("APODERADO")
        self.lbl_badge_activa.setStyleSheet(_estilo_badge_interviniente("Apoderado")[1])
        self.txt_etapa_nombre = QLineEdit()
        self.txt_etapa_nombre.setPlaceholderText("Nombre de la etapa")
        self.spn_etapa_min = QSpinBox()
        self.spn_etapa_min.setRange(1, 240)
        self.spn_etapa_min.setSuffix(" min")
        cab_etapa.addWidget(self.lbl_badge_activa)
        cab_etapa.addWidget(self.txt_etapa_nombre, 1)
        cab_etapa.addWidget(self.spn_etapa_min)
        editor_etapa.addLayout(cab_etapa)

        form_etapa = QFormLayout()
        form_etapa.setSpacing(6)
        self.txt_etapa_turno = QLineEdit()
        self.txt_etapa_turno.editingFinished.connect(self._actualizar_badge_activa)
        self.txt_etapa_obj = QLineEdit()
        form_etapa.addRow("Interviniente:", self.txt_etapa_turno)
        form_etapa.addRow("Objetivo:", self.txt_etapa_obj)
        editor_etapa.addLayout(form_etapa)

        editor_etapa.addWidget(QLabel("Intervención sugerida / notas de etapa:"))
        self.txt_etapa_intervencion = QTextEdit()
        self.txt_etapa_intervencion.setFixedHeight(88)
        editor_etapa.addWidget(self.txt_etapa_intervencion)

        lbl_preg = QLabel("Banco de preguntas a testigos:")
        editor_etapa.addWidget(lbl_preg)

        self.tabla_preguntas = QTableWidget(0, 4)
        self.tabla_preguntas.setHorizontalHeaderLabels(["Testigo", "Pregunta", "Tipo", "Alerta / Objetivo"])
        header = self.tabla_preguntas.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        editor_etapa.addWidget(self.tabla_preguntas, 1)

        fila_preg = QHBoxLayout()
        btn_add_preg = QPushButton("+ Agregar pregunta")
        btn_add_preg.clicked.connect(self._agregar_pregunta)
        btn_del_preg = QPushButton("Quitar fila")
        btn_del_preg.setObjectName("peligro")
        btn_del_preg.clicked.connect(self._quitar_pregunta)
        fila_preg.addWidget(btn_add_preg)
        fila_preg.addWidget(btn_del_preg)
        fila_preg.addStretch(1)
        editor_etapa.addLayout(fila_preg)

        editor_etapa.addWidget(QLabel("Alertas de objeción de la jurisdicción:"))
        self.lista_alertas = QListWidget()
        self.lista_alertas.setFixedHeight(86)
        editor_etapa.addWidget(self.lista_alertas)

        cuerpo_der.addLayout(editor_etapa, 7)
        lay_der.addLayout(cuerpo_der, 1)

        splitter.addWidget(panel_izq)
        splitter.addWidget(panel_der)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 7)
        raiz.addWidget(splitter, 1)

    # ------------------------------------------------------------------
    # Jurisdicción, radicados y PDFs (solo lectura)
    # ------------------------------------------------------------------

    def _seleccionar_jurisdiccion(self, clave: str) -> None:
        self._jurisdiccion_actual = clave
        idx = self.cmb_jurisdiccion.findData(clave)
        if idx >= 0:
            self.cmb_jurisdiccion.setCurrentIndex(idx)
        btn = self._chips_jur.get(clave)
        if btn is not None and not btn.isChecked():
            btn.setChecked(True)

    def _actualizar_badge_activa(self) -> None:
        etiqueta, estilo = _estilo_badge_interviniente(self.txt_etapa_turno.text())
        self.lbl_badge_activa.setText(etiqueta)
        self.lbl_badge_activa.setStyleSheet(estilo)

    def _cargar_radicados(self) -> None:
        self.cmb_radicado.blockSignals(True)
        self.cmb_radicado.clear()
        self.cmb_radicado.addItem("— Sin radicado vinculado —", "")
        for proc in listar_radicados_gemma():
            etiqueta = f"{proc['radicado']} · {proc['nombre']}"
            self.cmb_radicado.addItem(etiqueta, proc["radicado"])
        self.cmb_radicado.blockSignals(False)

    def _al_cambiar_radicado(self) -> None:
        radicado = str(self.cmb_radicado.currentData() or "")
        self._pdfs_radicado = listar_pdfs_radicado(radicado) if radicado else []
        self._refrescar_lista_pdfs()

    def _agregar_pdfs(self) -> None:
        rutas, _ = QFileDialog.getOpenFileNames(
            self,
            "Seleccionar documentos PDF",
            "",
            "Archivos PDF (*.pdf)",
        )
        for ruta in rutas:
            path = Path(ruta)
            if path not in self._pdfs_sueltos:
                self._pdfs_sueltos.append(path)
        self._refrescar_lista_pdfs()

    def _limpiar_pdfs_sueltos(self) -> None:
        self._pdfs_sueltos.clear()
        self._refrescar_lista_pdfs()

    def _todos_pdfs(self) -> list[Path]:
        combinados: list[Path] = []
        vistos: set[str] = set()
        for ruta in self._pdfs_radicado + self._pdfs_sueltos:
            clave = str(ruta)
            if clave not in vistos:
                vistos.add(clave)
                combinados.append(ruta)
        return combinados

    def _refrescar_lista_pdfs(self) -> None:
        self.lista_pdfs.clear()
        todos = self._todos_pdfs()
        if not todos:
            self.lista_pdfs.addItem("Sin PDFs cargados.")
            return
        for ruta in todos:
            prefijo = "[Expediente]" if ruta in self._pdfs_radicado else "[Suelto]"
            self.lista_pdfs.addItem(f"{prefijo} {ruta.name}")

    def _parsear_testigos(self) -> list[str]:
        bruto = self.txt_testigos.toPlainText().replace("\n", ",")
        return [t.strip() for t in bruto.split(",") if t.strip()]

    # ------------------------------------------------------------------
    # Tarjetas de etapa, carga y edición
    # ------------------------------------------------------------------

    def _renderizar_tarjetas_etapas(self) -> None:
        while self._lay_etapas.count():
            item = self._lay_etapas.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        if self._guion is not None:
            for idx, etapa in enumerate(self._guion.etapas):
                card = _TarjetaEtapa(idx, etapa, activa=(idx == self._etapa_actual_idx))
                card.clicked.connect(self._seleccionar_etapa)
                self._lay_etapas.addWidget(card)
        self._lay_etapas.addStretch(1)

    def cargar_guion(self, guion: GuionAudiencia) -> None:
        self._guion = guion
        self._etapa_actual_idx = -1

        self.txt_titulo.setText(guion.titulo)
        self._seleccionar_jurisdiccion(guion.jurisdiccion)
        self.txt_rol.setText(guion.rol_procesal)
        self.txt_testigos.setPlainText(", ".join(guion.testigos))
        self.txt_hechos.setPlainText(guion.hechos_resumen)

        if guion.radicado:
            idx_rad = self.cmb_radicado.findData(guion.radicado)
            if idx_rad >= 0:
                self.cmb_radicado.setCurrentIndex(idx_rad)

        self.lista_alertas.clear()
        for alerta in guion.alertas_objecion:
            self.lista_alertas.addItem(
                f"[{alerta.codigo}] {alerta.nombre} — {alerta.fundamento}"
            )

        if guion.etapas:
            self._seleccionar_etapa(0)
        else:
            self._renderizar_tarjetas_etapas()
        self.lbl_estado.setText(f"ORIGEN: {guion.origen.upper()}")

    def _volcar_etapa_actual(self) -> None:
        if self._cargando_etapa or self._guion is None:
            return
        if not (0 <= self._etapa_actual_idx < len(self._guion.etapas)):
            return
        etapa: EtapaAudiencia = self._guion.etapas[self._etapa_actual_idx]
        etapa.nombre = self.txt_etapa_nombre.text().strip() or etapa.nombre
        etapa.turno_principal = self.txt_etapa_turno.text().strip()
        etapa.duracion_min = int(self.spn_etapa_min.value())
        etapa.objetivo = self.txt_etapa_obj.text().strip()
        etapa.intervencion_sugerida = self.txt_etapa_intervencion.toPlainText().strip()

        preguntas: list[PreguntaTestigo] = []
        for fila in range(self.tabla_preguntas.rowCount()):
            testigo = self._texto_celda(fila, 0)
            texto = self._texto_celda(fila, 1)
            tipo = self._texto_celda(fila, 2) or "directo"
            extra = self._texto_celda(fila, 3)
            if testigo or texto:
                preguntas.append(
                    PreguntaTestigo(
                        testigo=testigo,
                        texto=texto,
                        tipo=tipo,
                        objetivo=extra,
                        orden=fila + 1,
                    )
                )
        etapa.preguntas = preguntas

    def _texto_celda(self, fila: int, col: int) -> str:
        item = self.tabla_preguntas.item(fila, col)
        return item.text().strip() if item is not None else ""

    def _seleccionar_etapa(self, idx: int) -> None:
        if self._guion is None:
            return
        self._volcar_etapa_actual()
        self._etapa_actual_idx = idx
        if not (0 <= idx < len(self._guion.etapas)):
            return

        self._cargando_etapa = True
        try:
            etapa = self._guion.etapas[idx]
            self.txt_etapa_nombre.setText(etapa.nombre)
            self.txt_etapa_turno.setText(etapa.turno_principal)
            self._actualizar_badge_activa()
            self.spn_etapa_min.setValue(max(1, int(etapa.duracion_min)))
            self.txt_etapa_obj.setText(etapa.objetivo)
            self.txt_etapa_intervencion.setPlainText(etapa.intervencion_sugerida)

            self.tabla_preguntas.setRowCount(0)
            for p in etapa.preguntas:
                fila = self.tabla_preguntas.rowCount()
                self.tabla_preguntas.insertRow(fila)
                self.tabla_preguntas.setItem(fila, 0, QTableWidgetItem(p.testigo))
                self.tabla_preguntas.setItem(fila, 1, QTableWidgetItem(p.texto))
                self.tabla_preguntas.setItem(fila, 2, QTableWidgetItem(p.tipo))
                self.tabla_preguntas.setItem(
                    fila, 3, QTableWidgetItem(p.objetivo or p.alerta_objecion)
                )
        finally:
            self._cargando_etapa = False
        self._renderizar_tarjetas_etapas()

    def _agregar_pregunta(self) -> None:
        fila = self.tabla_preguntas.rowCount()
        self.tabla_preguntas.insertRow(fila)
        testigo_default = (self._parsear_testigos() or ["Testigo"])[0]
        self.tabla_preguntas.setItem(fila, 0, QTableWidgetItem(testigo_default))
        self.tabla_preguntas.setItem(fila, 1, QTableWidgetItem(""))
        self.tabla_preguntas.setItem(fila, 2, QTableWidgetItem("directo"))
        self.tabla_preguntas.setItem(fila, 3, QTableWidgetItem(""))

    def _quitar_pregunta(self) -> None:
        fila = self.tabla_preguntas.currentRow()
        if fila >= 0:
            self.tabla_preguntas.removeRow(fila)

    def obtener_guion_actual(self) -> GuionAudiencia | None:
        """Sincroniza los campos de la vista en el objeto GuionAudiencia y lo retorna."""
        if self._guion is None:
            return None
        self._volcar_etapa_actual()
        self._guion.titulo = self.txt_titulo.text().strip() or self._guion.titulo
        self._guion.jurisdiccion = self._jurisdiccion_actual
        self._guion.rol_procesal = self.txt_rol.text().strip() or self._guion.rol_procesal
        self._guion.radicado = str(self.cmb_radicado.currentData() or "")
        self._guion.hechos_resumen = self.txt_hechos.toPlainText().strip()
        self._guion.testigos = self._parsear_testigos()
        self._guion.documentos_fuente = [str(p) for p in self._todos_pdfs()]
        return self._guion

    # ------------------------------------------------------------------
    # Acciones principales
    # ------------------------------------------------------------------

    def _aplicar_plantilla_local(self) -> None:
        jur = self._jurisdiccion_actual
        guion = crear_guion_desde_plantilla(
            titulo=self.txt_titulo.text().strip() or f"Audiencia {jur.capitalize()}",
            jurisdiccion=jur,
            rol_procesal=self.txt_rol.text().strip() or "Apoderado",
            radicado=str(self.cmb_radicado.currentData() or ""),
            hechos_resumen=self.txt_hechos.toPlainText().strip(),
            testigos=self._parsear_testigos(),
            documentos_fuente=[str(p) for p in self._todos_pdfs()],
        )
        self.cargar_guion(guion)
        self.lbl_estado.setText("PLANTILLA LOCAL")

    def _generar_con_ia(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        jur = self._jurisdiccion_actual
        kwargs = {
            "titulo": self.txt_titulo.text().strip() or f"Audiencia {jur.capitalize()}",
            "jurisdiccion": jur,
            "rol_procesal": self.txt_rol.text().strip() or "Apoderado",
            "radicado": str(self.cmb_radicado.currentData() or ""),
            "hechos": self.txt_hechos.toPlainText().strip(),
            "testigos": self._parsear_testigos(),
            "rutas_pdf": self._todos_pdfs(),
            "permitir_respaldo": True,
        }
        self.btn_generar.setEnabled(False)
        self.lbl_estado.setText("GENERANDO...")
        self._worker = _GeneradorWorker(kwargs)
        self._worker.listo.connect(self._al_terminar_ia)
        self._worker.fallo.connect(self._al_fallar_ia)
        self._worker.start()

    def _al_terminar_ia(self, guion: GuionAudiencia) -> None:
        self.btn_generar.setEnabled(True)
        self.cargar_guion(guion)
        if guion.origen != "gemini" and guion.observaciones:
            self.lbl_estado.setText("RESPALDO LOCAL")
            QMessageBox.information(self, "Generación completada", guion.observaciones)
        else:
            self.lbl_estado.setText(f"IA: {guion.modelo_ia}")

    def _al_fallar_ia(self, error_msg: str) -> None:
        self.btn_generar.setEnabled(True)
        self.lbl_estado.setText("ERROR")
        QMessageBox.warning(self, "Error", f"No se pudo generar el guion:\n{error_msg}")

    def _guardar_actual(self) -> None:
        guion = self.obtener_guion_actual()
        if guion is None:
            return
        ruta = guardar_guion(guion)
        self.lbl_estado.setText(f"GUARDADO: {ruta.name}")
        self.guion_guardado.emit(guion)
        QMessageBox.information(self, "Guion guardado", f"Guardado en:\n{ruta}")

    def _lanzar_en_vivo(self) -> None:
        guion = self.obtener_guion_actual()
        if guion is not None:
            self.solicitar_lanzar_vivo.emit(guion)
