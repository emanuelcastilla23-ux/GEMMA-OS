import time
from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QAbstractButton, QLabel, QWidget


class CapaLaserTelemetria(QWidget):
    """Láser hairline y cronómetro tabular mientras un motor CLI procesa la consulta."""

    def __init__(self, target: QWidget, color_acento: str = "#38BDF8", radio: float = 10.0):
        super().__init__(target)
        self._target = target
        self._color = QColor(color_acento)
        self._radio = float(radio)
        self._fase = 0.0
        self._activo = False
        self._inicio = 0.0
        self._label_tiempo: QLabel | None = None

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setGeometry(target.rect())
        target.installEventFilter(self)

        self._anim = QVariantAnimation(self)
        self._anim.setDuration(1300)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setLoopCount(-1)
        self._anim.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._anim.valueChanged.connect(self._on_tick)

        self._timer_seg = QTimer(self)
        self._timer_seg.setInterval(100)
        self._timer_seg.timeout.connect(self._actualizar_tiempo)
        self.raise_()

    def _on_tick(self, valor) -> None:
        self._fase = float(valor)
        self.update()

    def _actualizar_tiempo(self) -> None:
        if not self._activo:
            return
        transcurrido = max(0.0, time.monotonic() - self._inicio)
        if self._label_tiempo is not None:
            self._label_tiempo.setText(f"{transcurrido:04.1f}s")
        self.update()

    def iniciar(self, color_acento: str | None = None, label_tiempo: QLabel | None = None) -> None:
        if color_acento:
            self._color = QColor(color_acento)
        if label_tiempo is not None:
            self._label_tiempo = label_tiempo
        self._inicio = time.monotonic()
        self._activo = True
        self.setGeometry(self._target.rect())
        self.raise_()
        if self._anim.state() != QVariantAnimation.State.Running:
            self._anim.start()
        if not self._timer_seg.isActive():
            self._timer_seg.start()
        self._actualizar_tiempo()

    def detener(self) -> None:
        self._activo = False
        self._anim.stop()
        self._timer_seg.stop()
        if self._label_tiempo is not None:
            self._label_tiempo.setText("")
        self.update()

    def eventFilter(self, obj, event):
        if obj is self._target:
            tipo = event.type()
            if tipo in (QEvent.Type.Resize, QEvent.Type.Show):
                self.setGeometry(self._target.rect())
                self.raise_()
            elif tipo == QEvent.Type.Hide:
                self.detener()
        return super().eventFilter(obj, event)

    def paintEvent(self, event) -> None:
        if not self._activo or self.width() <= 6 or self.height() <= 6:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        clip = QPainterPath()
        clip.addRoundedRect(rect, self._radio, self._radio)
        painter.setClipPath(clip)

        # Barrido láser continuo sobre la línea hairline superior e inferior
        ancho_haz = max(60.0, self.width() * 0.34)
        centro_x = -ancho_haz * 0.5 + (self.width() + ancho_haz) * self._fase
        x0 = centro_x - ancho_haz * 0.5
        x1 = centro_x + ancho_haz * 0.5

        grad = QLinearGradient(x0, 0.0, x1, 0.0)
        c_cero = QColor(self._color)
        c_cero.setAlpha(0)
        c_pico = QColor(self._color)
        c_pico.setAlpha(235)
        grad.setColorAt(0.0, c_cero)
        grad.setColorAt(0.5, c_pico)
        grad.setColorAt(1.0, c_cero)

        painter.setPen(QPen(grad, 2.0))
        painter.drawLine(QPointF(max(1.0, x0), 1.0), QPointF(min(self.width() - 1.0, x1), 1.0))

        # Sutil estela vertical acompañando el láser
        c_estela = QColor(self._color)
        c_estela.setAlpha(18)
        painter.fillRect(QRectF(max(0.0, x0), 0.0, ancho_haz, self.height()), c_estela)

        # Contador tabular 00.0s si no se pasó un QLabel externo
        if self._label_tiempo is None:
            transcurrido = max(0.0, time.monotonic() - self._inicio)
            texto = f"CLI · {transcurrido:04.1f}s"
            fuente = QFont("JetBrains Mono", 9, QFont.Weight.Bold)
            fuente.setStyleHint(QFont.StyleHint.Monospace)
            painter.setFont(fuente)
            pill = QRectF(self.width() * 0.5 - 46.0, 6.0, 92.0, 18.0)
            c_pill = QColor("#0B1220")
            c_pill.setAlpha(215)
            painter.setBrush(c_pill)
            c_borde = QColor(self._color)
            c_borde.setAlpha(150)
            painter.setPen(QPen(c_borde, 1.0))
            painter.drawRoundedRect(pill, 5.0, 5.0)
            painter.setPen(self._color)
            painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, texto)


class CapaRetrocesoCinetico(QWidget):
    """Micro-compresión táctil con rebote elástico OutBack al hacer clic."""

    def __init__(self, target: QAbstractButton, color_acento: str = "#38BDF8", radio: float = 9.0):
        super().__init__(target)
        self._target = target
        self._color = QColor(color_acento)
        self._radio = float(radio)
        self._escala = 0.0  # >0 compresión al presionar, <0 rebote al soltar

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setGeometry(target.rect())
        target.installEventFilter(self)

        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._on_tick)
        self.raise_()

    def _on_tick(self, valor) -> None:
        self._escala = float(valor)
        self.update()

    def _animar(self, inicio: float, fin: float, duracion: int, curva: QEasingCurve.Type) -> None:
        self._anim.stop()
        self._anim.setDuration(duracion)
        self._anim.setStartValue(inicio)
        self._anim.setEndValue(fin)
        self._anim.setEasingCurve(curva)
        self._anim.start()

    def eventFilter(self, obj, event):
        if obj is self._target:
            tipo = event.type()
            if tipo == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self.raise_()
                self._animar(self._escala, 1.0, 80, QEasingCurve.Type.OutQuad)
            elif tipo == QEvent.Type.MouseButtonRelease:
                self._animar(self._escala, 0.0, 175, QEasingCurve.Type.OutBack)
            elif tipo in (QEvent.Type.Resize, QEvent.Type.Show):
                self.setGeometry(self._target.rect())
                self.raise_()
            elif tipo == QEvent.Type.Hide:
                self._anim.stop()
                self._escala = 0.0
        return super().eventFilter(obj, event)

    def paintEvent(self, event) -> None:
        if abs(self._escala) <= 0.005 or self.width() <= 4 or self.height() <= 4:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        inset = 1.0 + 2.4 * self._escala
        rect = QRectF(inset, inset, max(2.0, self.width() - inset * 2.0), max(2.0, self.height() - inset * 2.0))
        alpha = min(230, int(abs(self._escala) * 190))

        c_flash = QColor(self._color)
        c_flash.setAlpha(int(alpha * 0.16))
        painter.setBrush(c_flash)

        c_pen = QColor(self._color)
        c_pen.setAlpha(alpha)
        painter.setPen(QPen(c_pen, 1.4))
        painter.drawRoundedRect(rect, max(3.0, self._radio - inset * 0.5), max(3.0, self._radio - inset * 0.5))


class CapaReticulaArrastre(QWidget):
    """Retícula magnética y borde punteado animado al arrastrar archivos sobre el dropzone."""

    def __init__(self, target: QWidget, color_acento: str = "#38BDF8", radio: float = 10.0):
        super().__init__(target)
        self._target = target
        self._color = QColor(color_acento)
        self._radio = float(radio)
        self._progreso = 0.0
        self._dash_offset = 0.0

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setGeometry(target.rect())
        target.installEventFilter(self)

        self._anim = QVariantAnimation(self)
        self._anim.valueChanged.connect(self._on_tick)

        self._timer_dash = QTimer(self)
        self._timer_dash.setInterval(33)
        self._timer_dash.timeout.connect(self._avanzar_guiones)
        self.raise_()

    def _on_tick(self, valor) -> None:
        self._progreso = float(valor)
        if self._progreso <= 0.005 and not self._timer_dash.isActive():
            self.update()
            return
        self.update()

    def _avanzar_guiones(self) -> None:
        self._dash_offset = (self._dash_offset - 0.8) % 16.0
        self.update()

    def activar(self, estado: bool) -> None:
        self.setGeometry(self._target.rect())
        self.raise_()
        self._anim.stop()
        self._anim.setDuration(190 if estado else 160)
        self._anim.setStartValue(self._progreso)
        self._anim.setEndValue(1.0 if estado else 0.0)
        self._anim.setEasingCurve(QEasingCurve.Type.OutBack if estado else QEasingCurve.Type.OutQuad)
        self._anim.start()
        if estado:
            if not self._timer_dash.isActive():
                self._timer_dash.start()
        else:
            self._timer_dash.stop()

    def eventFilter(self, obj, event):
        if obj is self._target:
            tipo = event.type()
            if tipo == QEvent.Type.DragEnter:
                self.activar(True)
            elif tipo in (QEvent.Type.DragLeave, QEvent.Type.Drop):
                self.activar(False)
            elif tipo in (QEvent.Type.Resize, QEvent.Type.Show):
                self.setGeometry(self._target.rect())
                self.raise_()
            elif tipo == QEvent.Type.Hide:
                self.activar(False)
        return super().eventFilter(obj, event)

    def paintEvent(self, event) -> None:
        if self._progreso <= 0.005 or self.width() <= 8 or self.height() <= 8:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        p = self._progreso
        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)

        # Fondo radial suave
        grad = QRadialGradient(rect.center(), max(self.width(), self.height()) * 0.55)
        c_centro = QColor(self._color)
        c_centro.setAlpha(int(36 * p))
        c_borde = QColor(self._color)
        c_borde.setAlpha(int(8 * p))
        grad.setColorAt(0.0, c_centro)
        grad.setColorAt(1.0, c_borde)
        painter.setBrush(grad)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(rect, self._radio, self._radio)

        # Borde punteado en movimiento continuo
        pen_dash = QPen(QColor(self._color.red(), self._color.green(), self._color.blue(), int(205 * p)), 1.4)
        pen_dash.setStyle(Qt.PenStyle.CustomDashLine)
        pen_dash.setDashPattern([6.0, 5.0])
        pen_dash.setDashOffset(self._dash_offset)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(pen_dash)
        painter.drawRoundedRect(rect, self._radio, self._radio)

        # 4 escuadras de mira magnéticas que se cierran hacia el centro
        margen = 5.0 + 7.0 * p
        largo = 13.0
        x0, y0 = margen, margen
        x1, y1 = self.width() - margen, self.height() - margen

        pen_mira = QPen(QColor(self._color.red(), self._color.green(), self._color.blue(), min(255, int(245 * p))), 2.0)
        pen_mira.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen_mira)

        # Superior izquierda
        painter.drawLine(QPointF(x0, y0 + largo), QPointF(x0, y0))
        painter.drawLine(QPointF(x0, y0), QPointF(x0 + largo, y0))
        # Superior derecha
        painter.drawLine(QPointF(x1 - largo, y0), QPointF(x1, y0))
        painter.drawLine(QPointF(x1, y0), QPointF(x1, y0 + largo))
        # Inferior izquierda
        painter.drawLine(QPointF(x0, y1 - largo), QPointF(x0, y1))
        painter.drawLine(QPointF(x0, y1), QPointF(x0 + largo, y1))
        # Inferior derecha
        painter.drawLine(QPointF(x1 - largo, y1), QPointF(x1, y1))
        painter.drawLine(QPointF(x1, y1), QPointF(x1, y1 - largo))


def obtener_laser_telemetria(tarjeta_motor: QWidget, color_acento: str = "#38BDF8") -> CapaLaserTelemetria:
    capa = getattr(tarjeta_motor, "_capa_laser_telemetria", None)
    if capa is None:
        capa = CapaLaserTelemetria(tarjeta_motor, color_acento=color_acento)
        tarjeta_motor._capa_laser_telemetria = capa
    return capa


def aplicar_retroceso_a_botones(contenedor: QWidget, color_acento: str = "#38BDF8", radio: float = 9.0) -> None:
    for boton in contenedor.findChildren(QAbstractButton):
        if getattr(boton, "_capa_retroceso_cinetico", None) is None:
            boton._capa_retroceso_cinetico = CapaRetrocesoCinetico(boton, color_acento=color_acento, radio=radio)


def instalar_reticula_arrastre(dropzone: QWidget, color_acento: str = "#38BDF8") -> CapaReticulaArrastre:
    capa = getattr(dropzone, "_capa_reticula_arrastre", None)
    if capa is None:
        capa = CapaReticulaArrastre(dropzone, color_acento=color_acento)
        dropzone._capa_reticula_arrastre = capa
    return capa
