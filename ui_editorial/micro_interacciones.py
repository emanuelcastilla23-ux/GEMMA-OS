from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

try:
    from ui_editorial.fuentes_macos import crear_fuente_mac
    from ui_editorial.temas_ui import MODOS_BASE
except ImportError:
    from fuentes_macos import crear_fuente_mac
    from temas_ui import MODOS_BASE


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _lerp_c(c1: QColor, c2: QColor, t: float) -> QColor:
    return QColor(
        int(_lerp(c1.red(), c2.red(), t)),
        int(_lerp(c1.green(), c2.green(), t)),
        int(_lerp(c1.blue(), c2.blue(), t)),
        int(_lerp(c1.alpha(), c2.alpha(), t)),
    )


class BotonGlowHUD(QPushButton):
    """Botón con colores originales (#162033 -> #38BDF8), halo radial y contracción táctil 0.95x."""

    def __init__(self, texto: str, variante: str = "neutral", acento: str = "#38BDF8", parent=None):
        super().__init__(texto, parent)
        self._variante = variante
        self._acento = QColor(acento)
        self._tema = {
            **MODOS_BASE["oscuro"],
            "acento": acento,
            "texto_acento": "#0F172A",
        }
        self._hover = 0.0
        self._target_hover = 0.0
        self._scale = 1.0
        self._target_scale = 1.0
        self._cursor = QPointF(0.0, 0.0)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(31)
        self._timer = QTimer(self, interval=16, timeout=self._step)

    def set_acento(self, hex_color: str) -> None:
        self._acento = QColor(hex_color)
        self._tema["acento"] = hex_color
        self.update()

    def aplicar_tema(self, paleta: dict) -> None:
        self._tema = dict(paleta)
        self.update()

    def enterEvent(self, e) -> None:
        self._target_hover = 1.0
        if not self._timer.isActive():
            self._timer.start()
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        self._target_hover = 0.0
        self._target_scale = 1.0
        if not self._timer.isActive():
            self._timer.start()
        super().leaveEvent(e)

    def mouseMoveEvent(self, e) -> None:
        self._cursor = e.position()
        if self._hover > 0.01:
            self.update()
        super().mouseMoveEvent(e)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            self._target_scale = 0.95
            if not self._timer.isActive():
                self._timer.start()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        self._target_scale = 1.0
        if not self._timer.isActive():
            self._timer.start()
        super().mouseReleaseEvent(e)

    def _step(self) -> None:
        self._hover += (self._target_hover - self._hover) * 0.24
        self._scale += (self._target_scale - self._scale) * 0.30
        if abs(self._target_hover - self._hover) < 0.01 and abs(self._target_scale - self._scale) < 0.005:
            self._hover = self._target_hover
            self._scale = self._target_scale
            self._timer.stop()
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            w, h = float(self.width()), float(self.height())
            p.translate(w / 2.0, h / 2.0)
            p.scale(self._scale, self._scale)
            p.translate(-w / 2.0, -h / 2.0)

            r = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
            t = self._hover

            if self._variante == "peligro":
                bg = _lerp_c(
                    QColor("#FEE2E2" if self._tema["es_claro"] else "#2A141D"),
                    QColor("#FECACA" if self._tema["es_claro"] else "#3D1927"),
                    t,
                )
                borde = _lerp_c(
                    QColor("#FCA5A5" if self._tema["es_claro"] else "#5E2336"),
                    QColor("#F43F5E"),
                    t,
                )
                fg = QColor("#9F1239" if self._tema["es_claro"] else "#FECDD3")
            elif self._variante == "primario":
                bg = QColor(self._acento)
                borde = _lerp_c(QColor(self._acento), QColor("#FFFFFF"), 0.35 * t)
                fg = QColor(self._tema["texto_acento"])
            else:
                bg = _lerp_c(
                    QColor(self._tema["bg_sub"]),
                    QColor(self._tema["bg_card"]),
                    t,
                )
                borde = _lerp_c(QColor(self._tema["borde"]), self._acento, t)
                fg = _lerp_c(
                    QColor(self._tema["texto_sec"]),
                    QColor(self._tema["texto"]),
                    t,
                )

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(bg))
            p.drawRoundedRect(r, 9.0, 9.0)

            if t > 0.02 and self._variante == "neutral":
                glow = QRadialGradient(self._cursor, max(48.0, w * 0.65))
                c_in = QColor(self._acento)
                c_in.setAlpha(int(48 * t))
                c_out = QColor(self._acento)
                c_out.setAlpha(0)
                glow.setColorAt(0.0, c_in)
                glow.setColorAt(1.0, c_out)
                p.setBrush(QBrush(glow))
                p.drawRoundedRect(r, 9.0, 9.0)

            p.setPen(QPen(borde, 1.1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r, 9.0, 9.0)

            p.setFont(crear_fuente_mac(10, QFont.Weight.DemiBold, 99.0))
            p.setPen(QPen(fg))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text())
        finally:
            p.end()


class InsigniaVersionHUD(QWidget):
    """Indicador estático de la versión instalada."""

    def __init__(self, version: str = "v0.1.5", parent=None):
        super().__init__(parent)
        self._tema = dict(MODOS_BASE["oscuro"])
        self._base = version
        self._texto = "v" + _version_app()
        self.setFixedSize(138, 26)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAccessibleName("Versión oficial de GEMMA OS")

    def aplicar_tema(self, paleta: dict) -> None:
        self._tema = dict(paleta)
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            r = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
            p.setPen(QPen(QColor(self._tema["borde"]), 1.0))
            p.setBrush(QBrush(QColor(self._tema["bg_card"])))
            p.drawRoundedRect(r, 12.0, 12.0)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(self._tema["acento"])))
            p.drawEllipse(QPointF(14.0, self.height() / 2.0), 3.4, 3.4)

            p.setFont(crear_fuente_mac(9, QFont.Weight.Medium, 99.0))
            p.setPen(QPen(QColor(self._tema["texto_sec"])))
            p.drawText(QRectF(24.0, 0.0, self.width() - 28.0, self.height()), Qt.AlignmentFlag.AlignVCenter, self._texto)
        finally:
            p.end()


class InsigniaExportacionHUD(QWidget):
    """Píldora temporal con check animado al exportar Excel."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tema = dict(MODOS_BASE["oscuro"])
        self._texto = "Publicaciones_Procesales.xlsx exportado"
        self._prog = 1.0
        self.setFixedHeight(32)
        self.setVisible(False)
        self._timer = QTimer(self, interval=16, timeout=self._tick)

    def aplicar_tema(self, paleta: dict) -> None:
        self._tema = dict(paleta)
        self.update()

    def disparar(self, texto: str = "Publicaciones_Procesales.xlsx exportado", auto_ocultar_ms: int = 3200) -> None:
        self._texto = texto
        self._prog = 0.0
        self.setVisible(True)
        if not self._timer.isActive():
            self._timer.start()
        self.update()
        if auto_ocultar_ms > 0:
            QTimer.singleShot(auto_ocultar_ms, self.ocultar)

    def ocultar(self) -> None:
        self._timer.stop()
        self.setVisible(False)

    def _tick(self) -> None:
        self._prog = min(1.0, self._prog + 0.055)
        if self._prog >= 1.0:
            self._timer.stop()
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            r = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
            p.setPen(QPen(QColor("#10B981" if self._tema["es_claro"] else "#1E5646"), 1.0))
            p.setBrush(
                QBrush(QColor("#D1FAE5" if self._tema["es_claro"] else "#0F2922"))
            )
            p.drawRoundedRect(r, 10.0, 10.0)

            cx, cy = 18.0, self.height() / 2.0
            p1, p2, p3 = QPointF(cx - 5.0, cy), QPointF(cx - 1.5, cy + 4.0), QPointF(cx + 6.0, cy - 4.0)
            path = QPainterPath(p1)
            if self._prog <= 0.45:
                t = self._prog / 0.45
                path.lineTo(QPointF(_lerp(p1.x(), p2.x(), t), _lerp(p1.y(), p2.y(), t)))
            else:
                t = (self._prog - 0.45) / 0.55
                path.lineTo(p2)
                path.lineTo(QPointF(_lerp(p2.x(), p3.x(), t), _lerp(p2.y(), p3.y(), t)))

            pen = QPen(
                QColor("#047857" if self._tema["es_claro"] else "#34D399"), 2.1
            )
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.drawPath(path)

            p.setFont(crear_fuente_mac(10, QFont.Weight.Medium, 98.5))
            p.setPen(
                QPen(QColor("#065F46" if self._tema["es_claro"] else "#D1FAE5"))
            )
            p.drawText(QRectF(32.0, 0.0, self.width() - 40.0, self.height()), Qt.AlignmentFlag.AlignVCenter, self._texto)
        finally:
            p.end()


class HojaConfirmacionMac(QWidget):
    """Hoja de confirmación fluida con paleta original GEMMA OS."""

    confirmado = Signal()
    cancelado = Signal()

    def __init__(self, titulo: str = "¿Estás seguro?", detalle: str = "Esta acción no se puede deshacer.", parent=None):
        super().__init__(parent)
        self._tema = dict(MODOS_BASE["oscuro"])
        self.setVisible(False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(8)

        self._lbl_t = QLabel(titulo)
        self._lbl_t.setFont(crear_fuente_mac(13, QFont.Weight.DemiBold, 98.0))
        self._lbl_t.setStyleSheet("color:#E2E8F0;background:transparent;")

        self._lbl_d = QLabel(detalle)
        self._lbl_d.setWordWrap(True)
        self._lbl_d.setFont(crear_fuente_mac(11, QFont.Weight.Normal, 99.0))
        self._lbl_d.setStyleSheet("color:#94A3B8;background:transparent;")

        row = QHBoxLayout()
        row.setSpacing(8)
        b_cancel = BotonGlowHUD("Cancelar", "neutral")
        b_ok = BotonGlowHUD("Confirmar", "peligro")
        b_cancel.clicked.connect(self._on_cancel)
        b_ok.clicked.connect(self._on_ok)
        row.addStretch()
        row.addWidget(b_cancel)
        row.addWidget(b_ok)

        lay.addWidget(self._lbl_t)
        lay.addWidget(self._lbl_d)
        lay.addLayout(row)

    def aplicar_tema(self, paleta: dict) -> None:
        self._tema = dict(paleta)
        self._lbl_t.setStyleSheet(
            "color:%s;background:transparent;" % paleta["texto"]
        )
        self._lbl_d.setStyleSheet(
            "color:%s;background:transparent;" % paleta["texto_sec"]
        )
        for button in self.findChildren(BotonGlowHUD):
            button.aplicar_tema(paleta)
        self.update()

    def _on_cancel(self) -> None:
        self.setVisible(False)
        self.cancelado.emit()

    def _on_ok(self) -> None:
        self.setVisible(False)
        self.confirmado.emit()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            w, h = float(self.width()), float(self.height())
            bg = QLinearGradient(0.0, 0.0, 0.0, h)
            bg.setColorAt(0.0, QColor(self._tema["bg_card"]))
            bg.setColorAt(1.0, QColor(self._tema["bg_app"]))
            p.setPen(QPen(QColor(self._tema["borde"]), 1.0))
            p.setBrush(QBrush(bg))
            p.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), 14.0, 14.0)
        finally:
            p.end()


def _version_app():
    """Versión actual, leída del archivo VERSION de la raíz del proyecto."""
    from pathlib import Path
    try:
        ruta = Path(__file__).resolve().parent.parent / "VERSION"
        return ruta.read_text(encoding="utf-8").strip() or "?"
    except Exception:
        return "?"
