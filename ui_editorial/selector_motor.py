import sys
from PySide6.QtCore import QEasingCurve, QParallelAnimationGroup, QPoint, QPointF, QPropertyAnimation, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QApplication, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QVBoxLayout, QWidget

try:
    from ui_editorial.fuentes_macos import aplicar_tipografia_macos, crear_fuente_mac
    from ui_editorial.nucleo_aura import NucleoAuraWidget
except ImportError:
    from fuentes_macos import aplicar_tipografia_macos, crear_fuente_mac
    from nucleo_aura import NucleoAuraWidget


# Colores significativos originales de cada motor
MOTORES_INFO = {
    "Auto": ("#38BDF8", "Selección inteligente automática"),
    "Claude Code": ("#F97316", "Agente Claude Code activo"),
    "Codex": ("#10B981", "Motor Codex listo"),
    "Antigravity": ("#A855F7", "Agente Antigravity conectado"),
    "Copilot": ("#6366F1", "GitHub Copilot listo"),
    "DeepSeek": ("#06B6D4", "DeepSeek conectado"),
}


def info_motor(nombre: str) -> tuple[str, str]:
    if nombre in MOTORES_INFO:
        return MOTORES_INFO[nombre]
    for clave, datos in MOTORES_INFO.items():
        if clave.lower() in nombre.lower():
            return datos
    return ("#38BDF8", f"Motor {nombre} activo")


class SelectorMotorHUD(QWidget):
    """Selector 2D con física de resorte macOS y cápsula luminosa con el color de cada motor."""

    motor_cambiado = Signal(str)

    def __init__(self, motores: list[str] | None = None, parent=None):
        super().__init__(parent)
        self._motores = motores or ["Auto", "Claude Code", "Codex", "Antigravity", "Copilot", "DeepSeek"]
        self._idx = 0
        self._hover_idx = -1
        self._vx = 0.0
        self._vy = 0.0
        self._flash = 0.0
        self._color_act = QColor(info_motor(self._motores[0])[0])
        self._color_obj = QColor(self._color_act)

        self._cols = len(self._motores) if len(self._motores) <= 4 else 3
        self._rows = max(1, (len(self._motores) + self._cols - 1) // self._cols)
        self.setFixedHeight(self._rows * 34 + (self._rows - 1) * 4 + 8)

        self._pill = QRectF(4.0, 4.0, 96.0, 34.0)
        self._target = QRectF(4.0, 4.0, 96.0, 34.0)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._timer = QTimer(self, interval=16, timeout=self._step)

    @property
    def motor_actual(self) -> str:
        return self._motores[self._idx]

    def _rect_slot(self, idx: int) -> QRectF:
        pad, gap = 4.0, 4.0
        col, row = idx % self._cols, idx // self._cols
        sw = max(1.0, (self.width() - 2 * pad - (self._cols - 1) * gap) / self._cols)
        sh = max(1.0, (self.height() - 2 * pad - (self._rows - 1) * gap) / self._rows)
        return QRectF(pad + col * (sw + gap), pad + row * (sh + gap), sw, sh)

    def _indice_en(self, pos: QPointF) -> int:
        for i in range(len(self._motores)):
            if self._rect_slot(i).contains(pos):
                return i
        return -1

    def seleccionar(self, nombre: str, emitir: bool = True) -> None:
        if nombre not in self._motores:
            return
        nuevo = self._motores.index(nombre)
        if nuevo == self._idx and not self._timer.isActive() and self._flash <= 0.01:
            return
        self._idx = nuevo
        self._target = self._rect_slot(self._idx)
        self._flash = 1.0
        self._color_obj = QColor(info_motor(nombre)[0])
        if not self._timer.isActive():
            self._timer.start()
        if emitir:
            self.motor_cambiado.emit(nombre)

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._target = self._rect_slot(self._idx)
        if not self._timer.isActive():
            self._pill = QRectF(self._target)

    def mouseMoveEvent(self, e) -> None:
        nh = self._indice_en(e.position())
        if nh != self._hover_idx:
            self._hover_idx = nh
            self.update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e) -> None:
        self._hover_idx = -1
        self.update()
        super().leaveEvent(e)

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.MouseButton.LeftButton:
            idx = self._indice_en(e.position())
            if 0 <= idx < len(self._motores):
                self.seleccionar(self._motores[idx], emitir=True)
        super().mousePressEvent(e)

    def _step(self) -> None:
        fx = (self._target.x() - self._pill.x()) * 0.24
        fy = (self._target.y() - self._pill.y()) * 0.24
        self._vx = (self._vx + fx) * 0.68
        self._vy = (self._vy + fy) * 0.68
        nx = self._pill.x() + self._vx
        ny = self._pill.y() + self._vy
        nw = self._pill.width() + (self._target.width() - self._pill.width()) * 0.25
        nh = self._pill.height() + (self._target.height() - self._pill.height()) * 0.25
        self._pill = QRectF(nx, ny, nw, nh)

        self._flash = max(0.0, self._flash - 0.05)
        self._color_act = QColor(
            int(self._color_act.red() + (self._color_obj.red() - self._color_act.red()) * 0.22),
            int(self._color_act.green() + (self._color_obj.green() - self._color_act.green()) * 0.22),
            int(self._color_act.blue() + (self._color_obj.blue() - self._color_act.blue()) * 0.22),
        )

        if (
            abs(self._target.x() - nx) < 0.2
            and abs(self._target.y() - ny) < 0.2
            and abs(self._vx) < 0.2
            and abs(self._vy) < 0.2
            and self._flash <= 0.01
        ):
            self._pill = QRectF(self._target)
            self._vx = 0.0
            self._vy = 0.0
            self._flash = 0.0
            self._color_act = QColor(self._color_obj)
            self._timer.stop()
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            w, h = float(self.width()), float(self.height())
            p.setPen(QPen(QColor("#22304A"), 1.0))
            p.setBrush(QBrush(QColor("#0D1422")))
            p.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), 11.0, 11.0)

            if 0 <= self._hover_idx < len(self._motores) and self._hover_idx != self._idx:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(255, 255, 255, 13)))
                p.drawRoundedRect(self._rect_slot(self._hover_idx), 8.0, 8.0)

            # Cápsula iluminada con el color significativo del motor activo
            fill = QColor(self._color_act)
            fill.setAlpha(int(38 + 44 * self._flash))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(fill))
            p.drawRoundedRect(self._pill, 8.0, 8.0)

            if self._flash > 0.02:
                glow = QRadialGradient(self._pill.center(), max(self._pill.width(), self._pill.height()) * 0.78)
                g_in = QColor(self._color_act)
                g_in.setAlpha(int(95 * self._flash))
                g_out = QColor(self._color_act)
                g_out.setAlpha(0)
                glow.setColorAt(0.0, g_in)
                glow.setColorAt(1.0, g_out)
                p.setBrush(QBrush(glow))
                p.drawRoundedRect(self._pill, 8.0, 8.0)

            borde_pill = QColor(self._color_act)
            borde_pill.setAlpha(int(185 + 70 * self._flash))
            p.setPen(QPen(borde_pill, 1.25))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(self._pill, 8.0, 8.0)

            for i, nombre in enumerate(self._motores):
                sr = self._rect_slot(i)
                activo = i == self._idx
                p.setFont(crear_fuente_mac(9, QFont.Weight.DemiBold if activo else QFont.Weight.Medium, 98.5))

                dot_c = QColor(info_motor(nombre)[0])
                if not activo:
                    dot_c.setAlpha(155)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(dot_c))
                p.drawEllipse(QPointF(sr.left() + 12.0, sr.center().y()), 3.3 if activo else 2.6, 3.3 if activo else 2.6)

                p.setPen(QPen(QColor("#F8FAFC") if activo else QColor("#94A3B8")))
                tr = QRectF(sr.left() + 18.0, sr.top(), sr.width() - 22.0, sr.height())
                p.drawText(tr, Qt.AlignmentFlag.AlignCenter, nombre)
        finally:
            p.end()


class BannerCambioMotorHUD(QWidget):
    """Píldora animada con barrido de luz en el color significativo del motor elegido."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._motor = "Auto"
        self._desc = info_motor("Auto")[1]
        self._color = QColor("#38BDF8")
        self._sweep = -0.3
        self._grupo = None
        self.setFixedHeight(34)
        self.setVisible(False)
        self._sweep_timer = QTimer(self, interval=16, timeout=self._tick_sweep)
        self._auto_hide = QTimer(self, singleShot=True, timeout=self.ocultar)

    def mostrar(self, motor: str) -> None:
        hex_c, desc = info_motor(motor)
        self._motor = motor
        self._desc = desc
        self._color = QColor(hex_c)
        self._sweep = -0.3
        if self._grupo is not None:
            self._grupo.stop()
        self._auto_hide.stop()

        self.setVisible(True)
        ef = QGraphicsOpacityEffect(self)
        ef.setOpacity(0.0)
        self.setGraphicsEffect(ef)

        p_fin = self.pos()
        p_ini = QPoint(p_fin.x(), p_fin.y() - 6)
        self.move(p_ini)

        a_op = QPropertyAnimation(ef, b"opacity", self, duration=190, startValue=0.0, endValue=1.0)
        a_op.setEasingCurve(QEasingCurve.Type.OutQuint)
        a_pos = QPropertyAnimation(self, b"pos", self, duration=190, startValue=p_ini, endValue=p_fin)
        a_pos.setEasingCurve(QEasingCurve.Type.OutQuint)

        self._grupo = QParallelAnimationGroup(self)
        self._grupo.addAnimation(a_op)
        self._grupo.addAnimation(a_pos)
        self._grupo.finished.connect(self._fin_mostrar)
        self._grupo.start()
        self._sweep_timer.start()
        self._auto_hide.start(1900)

    def _fin_mostrar(self) -> None:
        self._grupo = None
        try:
            self.setGraphicsEffect(None)
        except RuntimeError:
            pass

    def ocultar(self) -> None:
        if not self.isVisible():
            return
        if self._grupo is not None:
            self._grupo.stop()
        ef = QGraphicsOpacityEffect(self)
        ef.setOpacity(1.0)
        self.setGraphicsEffect(ef)
        a_op = QPropertyAnimation(ef, b"opacity", self, duration=200, startValue=1.0, endValue=0.0)
        a_op.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._grupo = a_op
        self._grupo.finished.connect(self._fin_ocultar)
        self._grupo.start()

    def _fin_ocultar(self) -> None:
        self._grupo = None
        self._sweep_timer.stop()
        try:
            self.setGraphicsEffect(None)
            self.setVisible(False)
        except RuntimeError:
            pass

    def _tick_sweep(self) -> None:
        self._sweep += 0.04
        if self._sweep > 1.35:
            self._sweep_timer.stop()
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            w, h = float(self.width()), float(self.height())
            r = QRectF(1.0, 1.0, w - 2.0, h - 2.0)

            bg = QColor(self._color)
            bg.setAlpha(28)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor("#0F172A")))
            p.drawRoundedRect(r, 10.0, 10.0)
            p.setBrush(QBrush(bg))
            p.drawRoundedRect(r, 10.0, 10.0)

            bd = QColor(self._color)
            bd.setAlpha(160)
            p.setPen(QPen(bd, 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r, 10.0, 10.0)

            if self._sweep_timer.isActive():
                cx = self._sweep * w
                beam = QLinearGradient(cx - 75.0, 0.0, cx + 75.0, 0.0)
                c0 = QColor(self._color)
                c0.setAlpha(0)
                c1 = QColor(self._color)
                c1.setAlpha(225)
                beam.setColorAt(0.0, c0)
                beam.setColorAt(0.5, c1)
                beam.setColorAt(1.0, c0)
                p.setPen(QPen(QBrush(beam), 1.6))
                p.drawLine(QPoint(12, 1), QPoint(int(w - 12), 1))

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(self._color))
            p.drawEllipse(QPointF(16.0, h / 2.0), 3.6, 3.6)

            f_b = crear_fuente_mac(9, QFont.Weight.DemiBold, 98.5)
            p.setFont(f_b)
            titulo = f"Motor: {self._motor}"
            tw = QFontMetrics(f_b).horizontalAdvance(titulo) + 10
            p.setPen(QPen(QColor("#F8FAFC")))
            p.drawText(QRectF(28.0, 0.0, float(tw), h), Qt.AlignmentFlag.AlignVCenter, titulo)

            p.setFont(crear_fuente_mac(9, QFont.Weight.Normal, 99.0))
            p.setPen(QPen(QColor("#CBD5E1")))
            p.drawText(QRectF(28.0 + tw, 0.0, w - 38.0 - tw, h), Qt.AlignmentFlag.AlignVCenter, f"·  {self._desc}")
        finally:
            p.end()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    aplicar_tipografia_macos(app, 12)

    w = QWidget()
    w.setWindowTitle("GEMMA OS v0.1.5 · Motores + Tipografía macOS")
    w.setFixedWidth(480)
    w.setStyleSheet("QWidget{background:#0B101B;color:#E2E8F0} QLabel{background:transparent}")

    lay = QVBoxLayout(w)
    lay.setContentsMargins(16, 16, 16, 16)
    lay.setSpacing(12)

    head = QFrame()
    head.setStyleSheet("QFrame{background:#111927;border:1px solid #22304A;border-radius:12px}")
    hl = QHBoxLayout(head)
    hl.setContentsMargins(12, 8, 12, 8)
    aura = NucleoAuraWidget(34)
    lbl_t = QLabel("GEMMA OS · v0.1.5")
    lbl_t.setFont(crear_fuente_mac(12, QFont.Weight.DemiBold, 98.0))
    hl.addWidget(aura)
    hl.addWidget(lbl_t)
    hl.addStretch()
    lay.addWidget(head)

    selector = SelectorMotorHUD(["Auto", "Claude Code", "Codex", "Antigravity", "Copilot", "DeepSeek"])
    lay.addWidget(selector)

    banner = BannerCambioMotorHUD()
    lay.addWidget(banner)

    def al_cambiar(nombre: str) -> None:
        aura.impulsar_cambio(info_motor(nombre)[0])
        banner.mostrar(nombre)

    selector.motor_cambiado.connect(al_cambiar)
    w.show()
    QTimer.singleShot(150, lambda: banner.mostrar("Auto"))
    sys.exit(app.exec())
