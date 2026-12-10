import math
from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QConicalGradient, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QWidget


class NucleoAuraWidget(QWidget):
    """Núcleo Aura con paleta original GEMMA OS y física fluida."""

    ESTADOS = {
        "reposo": ("#38BDF8", "#6366F1", 1.8, 0.04, 0.08),
        "escribiendo": ("#38BDF8", "#10B981", 4.5, 0.11, 0.14),
        "procesando": ("#6366F1", "#10B981", 9.0, 0.17, 0.22),
        "exito": ("#10B981", "#38BDF8", 3.0, 0.08, 0.12),
        "error": ("#F43F5E", "#F59E0B", 7.5, 0.20, 0.20),
    }

    def __init__(self, size: int = 38, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._angulo = 0.0
        self._fase = 0.0
        self._boost = 0.0
        self._c1 = QColor("#38BDF8")
        self._c2 = QColor("#6366F1")
        self._t1 = QColor("#38BDF8")
        self._t2 = QColor("#6366F1")
        self._color_nucleo = QColor("#FFFFFF")
        self._vel = 1.8
        self._t_vel = 1.8
        self._amp = 0.08
        self._t_amp = 0.08
        self._vp = 0.04
        self._t_vp = 0.04

        self._activo_deseado = True
        self._timer = QTimer(self, interval=16, timeout=self._tick)
        if self.isVisible():
            self._timer.start()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._activo_deseado and not self._timer.isActive():
            self._timer.start()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        if self._timer.isActive():
            self._timer.stop()

    def set_estado(self, estado: str, acento_override: str | None = None) -> None:
        c1, c2, vel, vp, amp = self.ESTADOS.get(estado, self.ESTADOS["reposo"])
        self._t1 = QColor(acento_override if acento_override and estado == "reposo" else c1)
        self._t2 = QColor(c2)
        self._t_vel = vel
        self._t_vp = vp
        self._t_amp = amp
        self._activo_deseado = True
        if self.isVisible() and not self._timer.isActive():
            self._timer.start()

    def impulsar_cambio(self, hex_color: str) -> None:
        self._t1 = QColor(hex_color)
        self._boost = 1.0
        self._activo_deseado = True
        if self.isVisible() and not self._timer.isActive():
            self._timer.start()

    def aplicar_tema(self, paleta: dict) -> None:
        self._color_nucleo = QColor(
            paleta["texto"] if paleta["es_claro"] else "#FFFFFF"
        )
        self.update()

    def detener(self) -> None:
        self._activo_deseado = False
        self._timer.stop()

    def _lerp_color(self, a: QColor, b: QColor, k: float) -> QColor:
        return QColor(
            int(a.red() + (b.red() - a.red()) * k),
            int(a.green() + (b.green() - a.green()) * k),
            int(a.blue() + (b.blue() - a.blue()) * k),
        )

    def _tick(self) -> None:
        self._c1 = self._lerp_color(self._c1, self._t1, 0.14)
        self._c2 = self._lerp_color(self._c2, self._t2, 0.14)
        self._vel += (self._t_vel - self._vel) * 0.14
        self._vp += (self._t_vp - self._vp) * 0.14
        self._amp += (self._t_amp - self._amp) * 0.14
        self._boost = max(0.0, self._boost - 0.035)
        self._angulo = (self._angulo + self._vel + 13.0 * (self._boost ** 2)) % 360.0
        self._fase = (self._fase + self._vp) % math.tau
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            s = float(self.width())
            c = QPointF(s / 2.0, s / 2.0)
            pulso = 1.0 + self._amp * math.sin(self._fase) + 0.12 * self._boost
            r_ext = (s * 0.34) * pulso

            halo = QRadialGradient(c, s * 0.48)
            h1 = QColor(self._c1)
            h1.setAlpha(int(105 + 75 * self._boost))
            h2 = QColor(self._c2)
            h2.setAlpha(0)
            halo.setColorAt(0.0, h1)
            halo.setColorAt(1.0, h2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(halo))
            p.drawEllipse(c, s * 0.48, s * 0.48)

            ring = QConicalGradient(c, -self._angulo)
            c_fade = QColor(self._c1)
            c_fade.setAlpha(35)
            ring.setColorAt(0.0, self._c1)
            ring.setColorAt(0.32, self._color_nucleo)
            ring.setColorAt(0.65, self._c2)
            ring.setColorAt(0.85, c_fade)
            ring.setColorAt(1.0, self._c1)

            pen = QPen(QBrush(ring), max(2.2, s * 0.075))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(c, r_ext, r_ext)

            core = QRadialGradient(c, s * 0.16)
            core.setColorAt(0.0, self._color_nucleo)
            core.setColorAt(1.0, self._c1)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(core))
            p.drawEllipse(c, s * 0.13, s * 0.13)
        finally:
            p.end()
