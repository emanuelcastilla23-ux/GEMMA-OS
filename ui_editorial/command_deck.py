from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

try:
    from ui_editorial.fuentes_macos import crear_fuente_mac
    from ui_editorial.temas_ui import MODOS_BASE, color_texto_legible
    from ui_editorial.efecto_hover_cinetico import aplicar_hover_a_botones
except ImportError:
    from fuentes_macos import crear_fuente_mac
    from temas_ui import MODOS_BASE, color_texto_legible
    from efecto_hover_cinetico import aplicar_hover_a_botones


class StepperAgenteHUD(QWidget):
    """Indicador editorial de fases 01 -> 02 -> 03 dentro del área de chat mientras procesa."""

    def __init__(self, pasos: list[str] | None = None, acento: str = "#38BDF8", parent=None):
        super().__init__(parent)
        self._pasos = pasos or ["01 · ANÁLISIS", "02 · MOTOR IA", "03 · SÍNTESIS"]
        self._activo = 0
        self._acento = QColor(acento)
        self._tema = dict(MODOS_BASE["oscuro"])
        self.setFixedHeight(32)
        self.setVisible(False)
        self._demo_timer = QTimer(self, interval=1400, timeout=self._avanzar_demo)

    def set_acento(self, hex_color: str) -> None:
        self._acento = QColor(hex_color)
        self.update()

    def aplicar_tema(self, paleta: dict) -> None:
        self._tema = dict(paleta)
        self.update()

    def iniciar(self, paso_inicial: int = 0) -> None:
        self._activo = max(0, min(len(self._pasos), paso_inicial))
        self.setVisible(True)
        self.update()

    def set_paso(self, indice: int) -> None:
        self._activo = max(0, min(len(self._pasos), indice))
        self.setVisible(True)
        self.update()

    def completar_y_ocultar(self, retardo_ms: int = 450) -> None:
        self._demo_timer.stop()
        self._activo = len(self._pasos)
        self.update()
        if retardo_ms > 0:
            QTimer.singleShot(retardo_ms, self.detener)
        else:
            self.detener()

    def detener(self) -> None:
        self._demo_timer.stop()
        self.setVisible(False)

    def iniciar_demo(self) -> None:
        self.iniciar(0)
        if not self._demo_timer.isActive():
            self._demo_timer.start()

    def _avanzar_demo(self) -> None:
        self._activo = (self._activo + 1) % (len(self._pasos) + 1)
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            w, h = float(self.width()), float(self.height())
            p.setPen(QPen(QColor(self._tema["borde"]), 1.0))
            p.setBrush(QBrush(QColor(self._tema["bg_card"])))
            p.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), 10.0, 10.0)

            n = max(1, len(self._pasos))
            sw = (w - 16.0) / n
            for i, texto in enumerate(self._pasos):
                rx = 8.0 + i * sw
                completado = i < self._activo
                en_curso = i == self._activo

                dot_c = QColor("#10B981") if completado else (self._acento if en_curso else QColor("#334155"))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(dot_c))
                p.drawEllipse(QPointF(rx + 10.0, h / 2.0), 3.4, 3.4)

                p.setFont(
                    crear_fuente_mac(
                        9,
                        QFont.Weight.DemiBold if (en_curso or completado) else QFont.Weight.Normal,
                        100.0,
                    )
                )
                txt_c = (
                    QColor("#047857" if self._tema["es_claro"] else "#A7F3D0")
                    if completado
                    else (
                        QColor(self._tema["texto"])
                        if en_curso
                        else QColor(self._tema["texto_sec"])
                    )
                )
                p.setPen(QPen(txt_c))
                p.drawText(QRectF(rx + 18.0, 0.0, sw - 22.0, h), Qt.AlignmentFlag.AlignVCenter, texto)
        finally:
            p.end()


class TarjetaActuacionHairlineHUD(QFrame):
    """Ficha editorial en el chat para resultados de Rama Judicial con divisores 1px."""

    exportar_pulsado = Signal()

    def __init__(
        self,
        numero: int = 1,
        titulo: str = "ACTUACIÓN PROCESAL · RAMA JUDICIAL",
        filas: list[tuple[str, str]] | None = None,
        acento: str = "#38BDF8",
        parent=None,
    ):
        super().__init__(parent)
        self._tema = dict(MODOS_BASE["oscuro"])
        self._acento = acento
        self.setStyleSheet("QFrame{background:#111927;border:1px solid #22304A;border-radius:14px}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)

        top = QHBoxLayout()
        tag = QLabel(f"ACT · {numero:02d}   RAMA JUDICIAL")
        tag.setFont(crear_fuente_mac(9, QFont.Weight.DemiBold, 103.0))
        tag.setStyleSheet(f"color:{acento};border:none;background:transparent;")
        self._tag = tag

        btn_xlsx = QPushButton("Exportar XLSX")
        btn_xlsx.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_xlsx.setFont(crear_fuente_mac(9, QFont.Weight.DemiBold, 99.0))
        btn_xlsx.setStyleSheet(
            "QPushButton{background:#0F2922;color:#34D399;border:1px solid #1E5646;border-radius:8px;padding:3px 9px}"
            "QPushButton:hover{border-color:#10B981;color:#ECFDF5}"
        )
        btn_xlsx.clicked.connect(self.exportar_pulsado.emit)
        self._btn_xlsx = btn_xlsx
        top.addWidget(tag)
        top.addStretch()
        top.addWidget(btn_xlsx)
        lay.addLayout(top)

        lbl_titulo = QLabel(titulo.upper())
        lbl_titulo.setWordWrap(True)
        lbl_titulo.setFont(crear_fuente_mac(12, QFont.Weight.Bold, 97.0, display=True))
        lbl_titulo.setStyleSheet("color:#F8FAFC;border:none;background:transparent;")
        self._lbl_titulo = lbl_titulo
        lay.addWidget(lbl_titulo)

        datos = filas or [
            ("RADICADO", "Sin radicado especificado"),
            ("DESPACHO", "Consulta Rama Judicial"),
            ("FECHA ESTADO", "Actualizado"),
        ]
        self._filas = []
        for idx, (k, v) in enumerate(datos):
            row_w = QWidget()
            row_w.setStyleSheet("border-bottom:1px solid #1E293B;" if idx < len(datos) - 1 else "border:none;")
            rl = QHBoxLayout(row_w)
            rl.setContentsMargins(0, 6, 0, 6)
            lk = QLabel(k.upper())
            lk.setFont(crear_fuente_mac(9, QFont.Weight.Medium, 102.0))
            lk.setStyleSheet("color:#64748B;border:none;background:transparent;")
            lv = QLabel(v)
            lv.setWordWrap(True)
            lv.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            lv.setFont(crear_fuente_mac(10, QFont.Weight.DemiBold, 98.5))
            lv.setStyleSheet("color:#E2E8F0;border:none;background:transparent;")
            self._filas.append((row_w, lk, lv))
            rl.addWidget(lk)
            rl.addStretch()
            rl.addWidget(lv)
            lay.addWidget(row_w)

    def aplicar_tema(self, paleta: dict) -> None:
        self._tema = dict(paleta)
        self.setStyleSheet(
            "QFrame{background:%s;border:1px solid %s;border-radius:14px}"
            % (paleta["bg_card"], paleta["borde"])
        )
        self._tag.setStyleSheet(
            "color:%s;border:none;background:transparent;"
            % color_texto_legible(self._acento, paleta["bg_card"])
        )
        self._lbl_titulo.setStyleSheet(
            "color:%s;border:none;background:transparent;" % paleta["texto"]
        )
        self._btn_xlsx.setStyleSheet(
            "QPushButton{background:%s;color:%s;border:1px solid %s;"
            "border-radius:8px;padding:3px 9px}"
            "QPushButton:hover{border-color:#10B981}"
            % (
                paleta["bg_sub"],
                "#047857" if paleta["es_claro"] else "#34D399",
                paleta["borde"],
            )
        )
        for idx, (row, clave, valor) in enumerate(self._filas):
            row.setStyleSheet(
                "border-bottom:1px solid %s;" % paleta["borde"]
                if idx < len(self._filas) - 1
                else "border:none;"
            )
            clave.setStyleSheet(
                "color:%s;border:none;background:transparent;" % paleta["texto_sec"]
            )
            valor.setStyleSheet(
                "color:%s;border:none;background:transparent;" % paleta["texto"]
            )


class MenuComandosEditorialHUD(QFrame):
    """Paleta rápida flotante justo encima del Command Deck al escribir '/'."""

    comando_elegido = Signal(str)

    COMANDOS = [
        ("/rama", "Consultar actuaciones en Rama Judicial", "F1"),
        ("/excel", "Generar Publicaciones_Procesales.xlsx", "F2"),
        ("/motor", "Rotar vitrina de motores IA", "TAB"),
        ("/razonamiento", "Nivel por motor: low / medium / high", ""),
        ("/limpiar", "Limpiar conversación actual", "CTRL+L"),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tema = dict(MODOS_BASE["oscuro"])
        self.setVisible(False)
        self.setStyleSheet("QFrame{background:#0E1522;border:1px solid #22304A;border-radius:12px}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(2)

        self._botones: list[tuple[str, QPushButton]] = []
        for cmd, desc, atajo in self.COMANDOS:
            btn = QPushButton(f"  {cmd:<10}  {desc}   [{atajo}]")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFont(crear_fuente_mac(10, QFont.Weight.Medium, 98.5))
            btn.setStyleSheet(
                "QPushButton{text-align:left;background:transparent;color:#CBD5E1;border:none;"
                "border-bottom:1px solid #162033;padding:6px 8px;border-radius:6px}"
                "QPushButton:hover{background:#162033;color:#38BDF8}"
            )
            btn.clicked.connect(lambda _=False, c=cmd: self.comando_elegido.emit(c))
            lay.addWidget(btn)
            self._botones.append((cmd, btn))

    def aplicar_tema(self, paleta: dict) -> None:
        self._tema = dict(paleta)
        self.setStyleSheet(
            "QFrame{background:%s;border:1px solid %s;border-radius:12px}"
            % (paleta["bg_card"], paleta["borde"])
        )
        for _cmd, button in self._botones:
            button.setStyleSheet(
                "QPushButton{text-align:left;background:transparent;color:%s;border:none;"
                "border-bottom:1px solid %s;padding:6px 8px;border-radius:6px}"
                "QPushButton:hover{background:%s;color:%s}"
                % (
                    paleta["texto"],
                    paleta["borde"],
                    paleta["bg_sub"],
                    paleta["acento_texto"],
                )
            )

    def filtrar(self, texto: str) -> None:
        if not texto.startswith("/"):
            self.setVisible(False)
            return
        q = texto.lower().strip()
        visibles = 0
        for cmd, btn in self._botones:
            ok = cmd.startswith(q)
            btn.setVisible(ok)
            if ok:
                visibles += 1
        self.setVisible(visibles > 0)
        if visibles:
            self.adjustSize()


class _EditorConsulta(QPlainTextEdit):
    enviar = Signal()
    tamano_cambiado = Signal()

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, texto: str) -> None:
        self.setPlainText(texto)

    def keyPressEvent(self, event) -> None:
        if (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self.enviar.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.tamano_cambiado.emit()


class CommandDeckEditorialHUD(QWidget):
    """Compositor de dos filas con editor multilínea y acciones compactas."""

    enviado = Signal(str)
    texto_cambiado = Signal(str)
    adjuntar_solicitado = Signal()

    def __init__(self, acento: str = "#38BDF8", parent=None):
        super().__init__(parent)
        self._acento = QColor(acento)
        self._tema = {
            **MODOS_BASE["oscuro"],
            "acento": acento,
            "texto_acento": "#0F172A",
            "font_size": 13,
        }
        self._foco = 0.0
        self._target_foco = 0.0
        self._timer = QTimer(self, interval=16, timeout=self._step)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(6)

        self._input = _EditorConsulta()
        self._input.setPlaceholderText(
            "Escribe tu consulta…  Enter para enviar · Shift + Enter para nueva línea"
        )
        self._input.setFont(crear_fuente_mac(12, QFont.Weight.Normal, 98.5))
        self._input.setMinimumHeight(48)
        self._input.setMaximumHeight(140)
        self._input.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._input.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._input.setTabChangesFocus(True)
        self._input.document().setDocumentMargin(5)
        self._input.installEventFilter(self)
        self._input.textChanged.connect(self._editor_text_changed)
        self._input.tamano_cambiado.connect(self._adjust_editor_height)
        self._input.enviar.connect(self._emitir)

        bottom = QHBoxLayout()
        bottom.setSpacing(8)
        self._btn_attach = QPushButton("＋ Adjuntar")
        self._btn_attach.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_attach.setFont(crear_fuente_mac(9, QFont.Weight.Medium, 98.5))
        self._btn_attach.setFixedHeight(30)
        self._btn_attach.clicked.connect(self.adjuntar_solicitado.emit)
        self._lbl_hint = QLabel("/ · COMANDOS")
        self._lbl_hint.setFont(crear_fuente_mac(8, QFont.Weight.Medium, 103.0))
        self._lbl_hint.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self._btn_send = QPushButton("ENVIAR ↵")
        self._btn_send.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_send.setFont(crear_fuente_mac(9, QFont.Weight.Bold, 102.0))
        self._btn_send.setFixedSize(104, 30)
        self._btn_send.clicked.connect(self._emitir)

        self._lbl_cnt = QLabel("000 CHR")
        self._lbl_cnt.setFont(crear_fuente_mac(8, QFont.Weight.DemiBold, 103.0))
        self._lbl_cnt.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lbl_cnt.setFixedSize(58, 30)
        bottom.addWidget(self._btn_attach)
        bottom.addWidget(self._lbl_hint)
        bottom.addStretch()
        bottom.addWidget(self._lbl_cnt)
        bottom.addWidget(self._btn_send)
        lay.addWidget(self._input)
        lay.addLayout(bottom)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        aplicar_hover_a_botones(self)

        self.set_acento(acento)
        self._adjust_editor_height()

    def set_acento(self, hex_color: str) -> None:
        self._acento = QColor(hex_color)
        self.aplicar_tema(self._tema)

    def aplicar_tema(self, paleta: dict) -> None:
        self._tema = dict(paleta)
        self._input.setStyleSheet(
            "QPlainTextEdit{background:transparent;border:none;color:%s;"
            "selection-background-color:%s}"
            % (paleta["texto"], paleta["acento"])
        )
        self._btn_attach.setStyleSheet(
            "QPushButton{background:%s;color:%s;border:1px solid %s;"
            "border-radius:8px;padding:3px 9px}"
            "QPushButton:hover{border-color:%s}"
            % (
                paleta["bg_sub"],
                paleta["texto"],
                paleta["borde"],
                paleta["acento"],
            )
        )
        self._btn_send.setStyleSheet(
            "QPushButton{background:%s;color:%s;border:1px solid transparent;"
            "border-radius:8px;padding:4px 10px}"
            "QPushButton:hover{border-color:%s}"
            % (
                self._acento.name(),
                paleta["texto_acento"],
                paleta["borde"],
            )
        )
        self._lbl_hint.setStyleSheet(
            "color:%s;background:transparent;" % paleta["texto_sec"]
        )
        self._lbl_cnt.setStyleSheet(
            "color:%s;background:transparent;border:1px solid %s;border-radius:7px;"
            % (
                color_texto_legible(self._acento.name(), paleta["bg_card"]),
                paleta["borde"],
            )
        )
        self.update()

    def text(self) -> str:
        return self._input.toPlainText()

    def clear(self) -> None:
        self._input.clear()

    def set_comando(self, cmd: str) -> None:
        self._input.setText(cmd + " ")
        self._input.setFocus()

    def set_processing(self, active: bool) -> None:
        self._btn_send.setText("ENVIAR ..." if active else "ENVIAR ↵")

    def _on_text(self, txt: str) -> None:
        self._lbl_cnt.setText(f"{len(txt):03d} CHR")
        self.texto_cambiado.emit(txt)

    def _editor_text_changed(self) -> None:
        self._on_text(self.text())
        self._adjust_editor_height()

    def _adjust_editor_height(self) -> None:
        doc = self._input.document()
        doc.adjustSize()
        contenido = int(doc.size().height()) + 16
        self._input.setFixedHeight(max(48, min(140, contenido)))

    def _emitir(self) -> None:
        txt = self.text().strip()
        if txt:
            self.enviado.emit(txt)
            self._input.clear()

    def eventFilter(self, obj, event) -> bool:
        if obj is self._input:
            if event.type() == event.Type.FocusIn:
                self._target_foco = 1.0
                if not self._timer.isActive():
                    self._timer.start()
            elif event.type() == event.Type.FocusOut:
                self._target_foco = 0.0
                if not self._timer.isActive():
                    self._timer.start()
        return super().eventFilter(obj, event)

    def _step(self) -> None:
        self._foco += (self._target_foco - self._foco) * 0.22
        if abs(self._target_foco - self._foco) < 0.01:
            self._foco = self._target_foco
            self._timer.stop()
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            w, h = float(self.width()), float(self.height())
            r = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
            c0, c1 = QColor(self._tema["borde"]), self._acento
            bd = QColor(
                int(c0.red() + (c1.red() - c0.red()) * self._foco),
                int(c0.green() + (c1.green() - c0.green()) * self._foco),
                int(c0.blue() + (c1.blue() - c0.blue()) * self._foco),
            )
            p.setPen(QPen(bd, 1.2))
            p.setBrush(QBrush(QColor(self._tema["bg_card"])))
            p.drawRoundedRect(r, 13.0, 13.0)
        finally:
            p.end()
