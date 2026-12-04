from datetime import datetime
from PySide6.QtCore import QEasingCurve, QParallelAnimationGroup, QPoint, QPropertyAnimation, QRectF, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import QGraphicsOpacityEffect, QHBoxLayout, QLabel, QVBoxLayout, QWidget

try:
    from ui_editorial.editorial_hud import TituloBlockWipeHUD
    from ui_editorial.fuentes_macos import crear_fuente_mac
    from ui_editorial.micro_interacciones import BotonGlowHUD
except ImportError:
    from editorial_hud import TituloBlockWipeHUD
    from fuentes_macos import crear_fuente_mac
    from micro_interacciones import BotonGlowHUD


def _saludo_hora() -> str:
    h = datetime.now().hour
    if 5 <= h < 12:
        return "BUENOS DÍAS"
    if 12 <= h < 19:
        return "BUENAS TARDES"
    return "BUENAS NOCHES"


class BienvenidaHUDWidget(QWidget):
    """Tarjeta de bienvenida editorial con reloj tabular, Block-Wipe y divisores hairline."""

    accion_rapida = Signal(str)

    def __init__(self, version: str = "v0.1.5", parent=None):
        super().__init__(parent)
        self._sweep = -0.3
        self._cerrando = False
        self._grupo = None
        self._sweep_timer = QTimer(self, interval=16, timeout=self._tick_sweep)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)

        top = QHBoxLayout()
        lbl_hora = QLabel(datetime.now().strftime("%H:%M"))
        lbl_hora.setFont(crear_fuente_mac(24, QFont.Weight.Bold, 95.0, display=True))
        lbl_hora.setStyleSheet("color:#F8FAFC;background:transparent;")

        lbl_tag = QLabel(f"00 · GEMMA OS {version.upper()}")
        lbl_tag.setFont(crear_fuente_mac(9, QFont.Weight.Bold, 104.0))
        lbl_tag.setStyleSheet("color:#38BDF8;background:transparent;")

        top.addWidget(lbl_hora)
        top.addSpacing(10)
        top.addWidget(lbl_tag)
        top.addStretch()
        lay.addLayout(top)

        self._titulo_wipe = TituloBlockWipeHUD(f"{_saludo_hora()} · LISTO PARA ASISTIRTE", "#38BDF8")
        lay.addWidget(self._titulo_wipe)

        sep = QWidget()
        sep.setFixedHeight(1)
        sep.setStyleSheet("background:#1E293B;")
        lay.addWidget(sep)

        lbl_sub = QLabel("Selecciona un acceso directo o escribe una consulta abajo:")
        lbl_sub.setWordWrap(True)
        lbl_sub.setFont(crear_fuente_mac(10, QFont.Weight.Normal, 99.0))
        lbl_sub.setStyleSheet("color:#94A3B8;background:transparent;")
        lay.addWidget(lbl_sub)

        chips = QHBoxLayout()
        chips.setSpacing(8)
        for texto in ("Consultar Rama Judicial", "Revisar procesos", "Exportar estados"):
            chip = BotonGlowHUD(texto, "neutral")
            chip.clicked.connect(lambda _=False, t=texto: self.accion_rapida.emit(t))
            chips.addWidget(chip)
        chips.addStretch()
        lay.addLayout(chips)

    def _tick_sweep(self) -> None:
        self._sweep += 0.032
        if self._sweep > 1.35:
            self._sweep_timer.stop()
        self.update()

    def animar_entrada(self) -> None:
        self._cerrando = False
        self._sweep = -0.3
        self.setMaximumHeight(16777215)
        self.setVisible(True)
        ef = QGraphicsOpacityEffect(self)
        ef.setOpacity(0.0)
        self.setGraphicsEffect(ef)
        p_fin = self.pos()
        p_ini = QPoint(p_fin.x(), p_fin.y() + 12)
        self.move(p_ini)
        a_op = QPropertyAnimation(ef, b"opacity", self, duration=280, startValue=0.0, endValue=1.0)
        a_op.setEasingCurve(QEasingCurve.Type.OutQuint)
        a_pos = QPropertyAnimation(self, b"pos", self, duration=280, startValue=p_ini, endValue=p_fin)
        a_pos.setEasingCurve(QEasingCurve.Type.OutQuint)
        self._grupo = QParallelAnimationGroup(self)
        self._grupo.addAnimation(a_op)
        self._grupo.addAnimation(a_pos)
        self._grupo.finished.connect(self._fin_entrada)
        self._grupo.start()
        self._sweep_timer.start()
        self._titulo_wipe.revelar(f"{_saludo_hora()} · LISTO PARA ASISTIRTE", "#38BDF8")

    def _fin_entrada(self) -> None:
        self._grupo = None
        try:
            self.setGraphicsEffect(None)
        except RuntimeError:
            pass

    def cerrar_suave(self) -> None:
        if self._cerrando or not self.isVisible():
            return
        self._cerrando = True
        self._sweep_timer.stop()
        if self._grupo is not None:
            self._grupo.stop()
        ef = QGraphicsOpacityEffect(self)
        ef.setOpacity(1.0)
        self.setGraphicsEffect(ef)
        a_op = QPropertyAnimation(ef, b"opacity", self, duration=200, startValue=1.0, endValue=0.0)
        a_op.setEasingCurve(QEasingCurve.Type.OutCubic)
        a_h = QPropertyAnimation(self, b"maximumHeight", self, duration=240, startValue=self.height(), endValue=0)
        a_h.setEasingCurve(QEasingCurve.Type.OutQuint)
        self._grupo = QParallelAnimationGroup(self)
        self._grupo.addAnimation(a_op)
        self._grupo.addAnimation(a_h)
        self._grupo.finished.connect(self._fin_cierre)
        self._grupo.start()

    def _fin_cierre(self) -> None:
        self._grupo = None
        try:
            self.setGraphicsEffect(None)
            self.setVisible(False)
        except RuntimeError:
            pass

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            w, h = float(self.width()), float(self.height())
            r = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
            bg = QLinearGradient(0.0, 0.0, 0.0, h)
            bg.setColorAt(0.0, QColor("#131D2E"))
            bg.setColorAt(1.0, QColor("#0E1522"))
            p.setPen(QPen(QColor("#22304A"), 1.0))
            p.setBrush(QBrush(bg))
            p.drawRoundedRect(r, 14.0, 14.0)

            if self._sweep_timer.isActive():
                cx = self._sweep * w
                beam = QLinearGradient(cx - 90.0, 0.0, cx + 90.0, 0.0)
                beam.setColorAt(0.0, QColor(56, 189, 248, 0))
                beam.setColorAt(0.5, QColor(56, 189, 248, 210))
                beam.setColorAt(1.0, QColor(56, 189, 248, 0))
                p.setPen(QPen(QBrush(beam), 1.8))
                p.drawLine(QPoint(14, 1), QPoint(int(w - 14), 1))
        finally:
            p.end()
