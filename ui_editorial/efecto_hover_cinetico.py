from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QAbstractButton, QWidget


class CapaHoverCinetico(QWidget):
    """Superposición vectorial que sigue el cursor con spotlight, borde hairline reactivo y barrido cinético."""

    def __init__(self, target: QWidget, color_acento: str = "#38BDF8", radio: float = 10.0):
        super().__init__(target)
        self._target = target
        self._color = QColor(color_acento)
        self._radio = float(radio)
        self._progreso = 0.0
        self._pos = QPointF(target.width() / 2.0, target.height() / 2.0)

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setGeometry(target.rect())

        target.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        target.setMouseTracking(True)
        target.installEventFilter(self)

        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._actualizar_progreso)
        self.raise_()

    def _actualizar_progreso(self, valor) -> None:
        self._progreso = float(valor)
        self.update()

    def _animar_a(self, destino: float) -> None:
        self._anim.stop()
        self._anim.setDuration(170 if destino > self._progreso else 240)
        self._anim.setStartValue(self._progreso)
        self._anim.setEndValue(destino)
        self._anim.setEasingCurve(
            QEasingCurve.Type.OutCubic if destino > self._progreso else QEasingCurve.Type.OutQuad
        )
        self._anim.start()

    def eventFilter(self, obj, event):
        if obj is self._target:
            tipo = event.type()
            if tipo == QEvent.Type.HoverEnter:
                self._pos = event.position()
                self.raise_()
                self._animar_a(1.0)
            elif tipo == QEvent.Type.HoverMove:
                self._pos = event.position()
                self.update()
            elif tipo == QEvent.Type.HoverLeave:
                self._animar_a(0.0)
            elif tipo in (QEvent.Type.Resize, QEvent.Type.Show):
                self.setGeometry(self._target.rect())
                self.raise_()
        return super().eventFilter(obj, event)

    def paintEvent(self, event) -> None:
        if self._progreso <= 0.001 or self.width() <= 2 or self.height() <= 2:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        path = QPainterPath()
        path.addRoundedRect(rect, self._radio, self._radio)
        painter.setClipPath(path)

        # 1. Spotlight radial que sigue el cursor
        radio_luz = max(self.width(), self.height()) * 0.85
        grad_fondo = QRadialGradient(self._pos, radio_luz)
        c_centro = QColor(self._color)
        c_centro.setAlpha(int(34 * self._progreso))
        c_borde = QColor(self._color)
        c_borde.setAlpha(0)
        grad_fondo.setColorAt(0.0, c_centro)
        grad_fondo.setColorAt(1.0, c_borde)
        painter.fillPath(path, grad_fondo)

        # 2. Barrido cinético superior centrado en la coordenada X del mouse
        ancho_barrido = self.width() * 0.65 * self._progreso
        if ancho_barrido > 4.0:
            x0 = max(2.0, self._pos.x() - ancho_barrido / 2.0)
            x1 = min(self.width() - 2.0, self._pos.x() + ancho_barrido / 2.0)
            grad_linea = QLinearGradient(x0, 0.0, x1, 0.0)
            c_transparente = QColor(self._color)
            c_transparente.setAlpha(0)
            c_brillo = QColor(self._color)
            c_brillo.setAlpha(int(210 * self._progreso))
            grad_linea.setColorAt(0.0, c_transparente)
            grad_linea.setColorAt(0.5, c_brillo)
            grad_linea.setColorAt(1.0, c_transparente)
            painter.setPen(QPen(grad_linea, 1.6))
            painter.drawLine(QPointF(x0, 1.0), QPointF(x1, 1.0))

        # 3. Borde hairline iluminado alrededor del puntero
        painter.setClipping(False)
        grad_borde = QRadialGradient(self._pos, 95.0)
        c_pen_activo = QColor(self._color)
        c_pen_activo.setAlpha(int(220 * self._progreso))
        c_pen_suave = QColor(self._color)
        c_pen_suave.setAlpha(int(35 * self._progreso))
        grad_borde.setColorAt(0.0, c_pen_activo)
        grad_borde.setColorAt(1.0, c_pen_suave)
        painter.setPen(QPen(grad_borde, 1.2))
        painter.drawRoundedRect(rect, self._radio, self._radio)


def aplicar_hover_cinetico(widget: QWidget, color_acento: str = "#38BDF8", radio: float = 10.0) -> CapaHoverCinetico:
    """Adjunta el efecto hover cinético a cualquier botón, tarjeta o burbuja sin alterar su layout."""
    existente = getattr(widget, "_capa_hover_cinetico", None)
    if existente is not None:
        return existente
    capa = CapaHoverCinetico(widget, color_acento=color_acento, radio=radio)
    widget._capa_hover_cinetico = capa
    return capa


def aplicar_hover_a_botones(contenedor: QWidget, color_acento: str = "#38BDF8", radio: float = 9.0) -> None:
    """Aplica el efecto hover cinético a todos los botones hijos dentro de un contenedor o barra."""
    for boton in contenedor.findChildren(QAbstractButton):
        aplicar_hover_cinetico(boton, color_acento=color_acento, radio=radio)
