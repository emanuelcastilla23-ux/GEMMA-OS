import math
from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QPropertyAnimation, QRect, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget


class CapaGlitchMotor(QWidget):
    """Superposición de aberración cromática y cortes cinéticos al cambiar de motor."""

    def __init__(self, target: QWidget, radio: float = 12.0):
        super().__init__(target)
        self._target = target
        self._radio = float(radio)
        self._intensidad = 0.0
        self._texto = ""
        self._color = QColor("#38BDF8")

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setGeometry(target.rect())
        target.installEventFilter(self)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(180)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_tick)
        self.raise_()

    def _on_tick(self, valor) -> None:
        self._intensidad = float(valor)
        self.update()

    def disparar(self, nombre_motor: str, color_acento: str = "#38BDF8") -> None:
        self._texto = (nombre_motor or "").strip().upper()
        self._color = QColor(color_acento or "#38BDF8")
        self.setGeometry(self._target.rect())
        self.raise_()
        self._anim.stop()
        self._intensidad = 1.0
        self._anim.start()

    def eventFilter(self, obj, event):
        if obj is self._target:
            tipo = event.type()
            if tipo in (QEvent.Type.Resize, QEvent.Type.Show):
                self.setGeometry(self._target.rect())
                self.raise_()
            elif tipo == QEvent.Type.Hide:
                self._anim.stop()
                self._intensidad = 0.0
        return super().eventFilter(obj, event)

    def paintEvent(self, event) -> None:
        if self._intensidad <= 0.005 or self.width() <= 4 or self.height() <= 4:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        clip = QPainterPath()
        clip.addRoundedRect(rect, self._radio, self._radio)
        painter.setClipPath(clip)

        t = self._intensidad
        dx = math.sin(t * 28.0) * 6.5 * t
        dy = math.cos(t * 21.0) * 2.0 * t

        # 1. Aberración cromática sobre el nombre gigante del motor (Cian vs Coral)
        if self._texto:
            tam_fuente = max(28, min(62, int(self.height() * 0.48)))
            fuente = QFont("Inter", tam_fuente, QFont.Weight.Black)
            fuente.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 108)
            painter.setFont(fuente)

            c_cian = QColor("#38BDF8")
            c_cian.setAlpha(int(125 * t))
            painter.setPen(c_cian)
            painter.drawText(rect.translated(-dx, -dy), Qt.AlignmentFlag.AlignCenter, self._texto)

            c_coral = QColor("#F43F5E")
            c_coral.setAlpha(int(125 * t))
            painter.setPen(c_coral)
            painter.drawText(rect.translated(dx, dy), Qt.AlignmentFlag.AlignCenter, self._texto)

        # 2. Micro-cortes horizontales estilo Spider-Verse
        y1 = self.height() * (0.28 + 0.14 * math.sin(t * 15.0))
        y2 = self.height() * (0.68 - 0.12 * math.cos(t * 17.0))

        barra_cian = QColor("#38BDF8")
        barra_cian.setAlpha(int(85 * t))
        painter.fillRect(QRectF(0.0, y1, self.width(), 2.0), barra_cian)

        barra_coral = QColor("#F43F5E")
        barra_coral.setAlpha(int(75 * t))
        painter.fillRect(QRectF(0.0, y2, self.width(), 1.5), barra_coral)

        # 3. Destello rápido en el borde hairline del contenedor
        painter.setClipping(False)
        c_borde = QColor(self._color)
        c_borde.setAlpha(int(175 * t))
        painter.setPen(QPen(c_borde, 1.3))
        painter.drawRoundedRect(rect, self._radio, self._radio)


def disparar_glitch_motor(contenedor_carrusel: QWidget, nombre_motor: str, color_acento: str = "#38BDF8") -> None:
    """Dispara la aberración cromática sobre el contenedor del carrusel de motores."""
    capa = getattr(contenedor_carrusel, "_capa_glitch_motor", None)
    if capa is None:
        capa = CapaGlitchMotor(contenedor_carrusel)
        contenedor_carrusel._capa_glitch_motor = capa
    capa.disparar(nombre_motor, color_acento=color_acento)


def animar_indicador_elastico(widget: QWidget, rect_destino: QRect, duracion: int = 210) -> None:
    """Anima con rebote elástico (OutBack) el guion indicador activo del carrusel."""
    anim = getattr(widget, "_anim_elastica_hud", None)
    if anim is None:
        anim = QPropertyAnimation(widget, b"geometry", widget)
        widget._anim_elastica_hud = anim
    anim.stop()
    anim.setDuration(duracion)
    anim.setStartValue(widget.geometry())
    anim.setEndValue(rect_destino)
    anim.setEasingCurve(QEasingCurve.Type.OutBack)
    anim.start()
