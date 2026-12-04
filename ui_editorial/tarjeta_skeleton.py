import math
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QWidget

try:
    from ui_editorial.fuentes_macos import crear_fuente_mac
    from ui_editorial.temas_ui import MODOS_BASE, color_texto_legible
except ImportError:
    from fuentes_macos import crear_fuente_mac
    from temas_ui import MODOS_BASE, color_texto_legible


class TarjetaSkeletonWidget(QWidget):
    """Tarjeta de carga estilo editorial con cabecera hairline 1px y barrido sedoso."""

    def __init__(self, mensaje: str = "PROCESANDO SOLICITUD", acento: str = "#38BDF8", parent=None):
        super().__init__(parent)
        self._mensaje = mensaje.upper()
        self._acento = QColor(acento)
        self._tema = dict(MODOS_BASE["oscuro"])
        self._t = 0.0
        self.setFixedHeight(92)
        self.setVisible(False)
        self._timer = QTimer(self, interval=16, timeout=self._tick)

    def iniciar(self, mensaje: str | None = None, acento: str | None = None) -> None:
        if mensaje:
            self._mensaje = mensaje.upper()
        if acento:
            self._acento = QColor(acento)
        self._t = 0.0
        self.setVisible(True)
        if not self._timer.isActive():
            self._timer.start()

    def detener(self) -> None:
        self._timer.stop()
        self.setVisible(False)

    def aplicar_tema(self, paleta: dict) -> None:
        self._tema = dict(paleta)
        self.update()

    def _tick(self) -> None:
        self._t = (self._t + 0.018) % 1.0
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            w, h = float(self.width()), float(self.height())
            r = QRectF(1.0, 1.0, w - 2.0, h - 2.0)

            p.setPen(QPen(QColor(self._tema["borde"]), 1.0))
            p.setBrush(QBrush(QColor(self._tema["bg_card"])))
            p.drawRoundedRect(r, 14.0, 14.0)

            # Punto indicador + etiqueta editorial superior
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(self._acento))
            p.drawEllipse(QPointF(18.0, 17.0), 3.2, 3.2)

            p.setFont(crear_fuente_mac(9, QFont.Weight.Bold, 103.0))
            p.setPen(
                QPen(
                    color_texto_legible(
                        self._acento.name(), self._tema["bg_card"]
                    )
                )
            )
            p.drawText(QRectF(28.0, 8.0, w - 42.0, 18.0), Qt.AlignmentFlag.AlignVCenter, self._mensaje)

            # Línea divisoria hairline 1px
            p.setPen(QPen(QColor(self._tema["borde"]), 1.0))
            p.drawLine(14, 31, int(w - 14), 31)

            sweep_x = (-0.25 + 1.5 * (0.5 - 0.5 * math.cos(math.pi * self._t))) * w
            shimmer = QLinearGradient(sweep_x - 90.0, 0.0, sweep_x + 90.0, 0.0)
            shimmer.setColorAt(0.0, QColor(self._tema["bg_sub"]))
            shimmer.setColorAt(0.5, QColor(self._tema["borde"]))
            shimmer.setColorAt(1.0, QColor(self._tema["bg_sub"]))

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(shimmer))
            p.drawRoundedRect(QRectF(16.0, 41.0, (w - 32.0) * 0.86, 10.0), 5.0, 5.0)
            p.drawRoundedRect(QRectF(16.0, 58.0, (w - 32.0) * 0.62, 10.0), 5.0, 5.0)
            p.drawRoundedRect(QRectF(16.0, 74.0, (w - 32.0) * 0.38, 8.0), 4.0, 4.0)
        finally:
            p.end()
