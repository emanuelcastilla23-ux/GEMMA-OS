import os
import sys
from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QPropertyAnimation, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

try:
    from ui_editorial.fuentes_macos import crear_fuente_mac
    from ui_editorial.temas_ui import MODOS_BASE, color_texto_legible
except ImportError:
    from fuentes_macos import crear_fuente_mac
    from temas_ui import MODOS_BASE, color_texto_legible

MOTORES_EDITORIAL = {
    "Auto": ("#38BDF8", "Enrutamiento inteligente según complejidad"),
    "Claude Code": ("#F97316", "Agente de arquitectura y edición profunda"),
    "Codex": ("#10B981", "Ejecución rápida de código y parches"),
    "Themis": ("#E2C285", "Derecho colombiano: normas, jurisprudencia y cálculos"),
    "Antigravity": ("#A855F7", "Agente autónomo multi-archivo"),
    "Copilot": ("#6366F1", "Asistente integrado en flujo de trabajo"),
    "DeepSeek": ("#06B6D4", "Análisis lógico y síntesis técnica"),
    "OpenCode": ("#F59E0B", "Motor OpenCode configurado para el proyecto"),
}


def _resolver_logo_default() -> str:
    base = getattr(sys, "_MEIPASS", os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
    return os.path.join(base, "assets", "gemma_os.png")


def info_motor_editorial(nombre: str) -> tuple[str, str]:
    if nombre in MOTORES_EDITORIAL:
        return MOTORES_EDITORIAL[nombre]
    for clave, datos in MOTORES_EDITORIAL.items():
        if clave.lower() in nombre.lower():
            return datos
    return ("#38BDF8", f"Motor {nombre} activo")


class TituloBlockWipeHUD(QWidget):
    """Título con revelado cinético por barrido de bloque."""

    def __init__(self, texto: str = "GEMMA OS", color: str = "#38BDF8", parent=None):
        super().__init__(parent)
        self._texto = texto.upper()
        self._color = QColor(color)
        self._texto_color = QColor("#F8FAFC")
        self._prog = 1.0
        self.setFixedHeight(32)
        self.setMinimumWidth(120)
        self._timer = QTimer(self, interval=16, timeout=self._tick)

    def revelar(self, texto: str, color: str | None = None) -> None:
        self._texto = texto.upper()
        if color:
            self._color = QColor(color)
        self._prog = 0.0
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def aplicar_tema(self, paleta: dict) -> None:
        self._texto_color = QColor(paleta["texto"])
        self.update()

    def _tick(self) -> None:
        self._prog = min(1.0, self._prog + 0.048)
        if self._prog >= 1.0:
            self._timer.stop()
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
            w, h = float(self.width()), float(self.height())
            f = crear_fuente_mac(15, QFont.Weight.Bold, 96.0, display=True)
            p.setFont(f)
            tw = min(w - 8.0, float(QFontMetrics(f).horizontalAdvance(self._texto)) + 12.0)

            if self._prog < 0.5:
                k = self._prog / 0.5
                ease = 1.0 - (1.0 - k) ** 3
                bx, bw = 0.0, tw * ease
                mostrar_texto = False
            else:
                k = (self._prog - 0.5) / 0.5
                ease = 1.0 - (1.0 - k) ** 3
                bx, bw = tw * ease, tw * (1.0 - ease)
                mostrar_texto = True

            if mostrar_texto:
                p.setPen(QPen(self._texto_color))
                p.drawText(QRectF(2.0, 0.0, w - 4.0, h), Qt.AlignmentFlag.AlignVCenter, self._texto)

            if bw > 1.0:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(self._color))
                p.drawRoundedRect(QRectF(bx, 3.0, bw, h - 6.0), 4.0, 4.0)
        finally:
            p.end()


class CarruselMotorEditorialHUD(QWidget):
    """Vitrina giratoria con marca de agua gigante, profundidad lateral y contador editorial."""

    motor_cambiado = Signal(str)

    def __init__(self, motores: list[str] | None = None, parent=None):
        super().__init__(parent)
        self._motores = motores or list(MOTORES_EDITORIAL.keys())
        self._idx = 0
        self._pos_anim = 0.0
        self._vel = 0.0
        self._tema = dict(MODOS_BASE["oscuro"])
        self.setFixedHeight(106)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._timer = QTimer(self, interval=16, timeout=self._step)

    @property
    def motor_actual(self) -> str:
        return self._motores[self._idx]

    def siguiente_motor(self) -> None:
        self.seleccionar_idx(self._idx + 1, emitir=True)

    def seleccionar(self, nombre: str, emitir: bool = True) -> None:
        if nombre not in self._motores:
            return
        self.seleccionar_idx(self._motores.index(nombre), emitir=emitir)

    def aplicar_tema(self, paleta: dict) -> None:
        self._tema = dict(paleta)
        self.update()

    def seleccionar_idx(self, nuevo: int, emitir: bool = True) -> None:
        n = len(self._motores)
        if n == 0:
            return
        nuevo = nuevo % n
        if nuevo == self._idx:
            return
        diff = (nuevo - self._idx + n // 2) % n - n // 2
        self._pos_anim -= diff
        self._idx = nuevo
        if not self._timer.isActive():
            self._timer.start()
        if emitir:
            self.motor_cambiado.emit(self._motores[self._idx])

    def _step(self) -> None:
        fuerza = -self._pos_anim * 0.22
        self._vel = (self._vel + fuerza) * 0.68
        self._pos_anim += self._vel
        if abs(self._pos_anim) < 0.005 and abs(self._vel) < 0.005:
            self._pos_anim = 0.0
            self._vel = 0.0
            self._timer.stop()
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

            nombre_act = self._motores[self._idx]
            color_act, _ = info_motor_editorial(nombre_act)
            c_act = QColor(color_act)

            glow = QRadialGradient(QPointF(w / 2.0, h * 0.55), w * 0.45)
            g1 = QColor(c_act)
            g1.setAlpha(46)
            g2 = QColor(c_act)
            g2.setAlpha(0)
            glow.setColorAt(0.0, g1)
            glow.setColorAt(1.0, g2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(glow))
            p.drawRoundedRect(r, 14.0, 14.0)

            f_wm = crear_fuente_mac(32, QFont.Weight.Black, 94.0, display=True)
            p.setFont(f_wm)
            wm_col = QColor(c_act)
            wm_col.setAlpha(24)
            p.setPen(QPen(wm_col))
            p.drawText(QRectF(12.0, 2.0, w - 24.0, h * 0.62), Qt.AlignmentFlag.AlignCenter, nombre_act.upper())

            p.setFont(crear_fuente_mac(9, QFont.Weight.DemiBold, 102.0))
            p.setPen(QPen(QColor(self._tema["texto_sec"])))
            p.drawText(
                QRectF(w - 74.0, 8.0, 60.0, 18.0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{self._idx + 1:02d} / {len(self._motores):02d}",
            )

            n = len(self._motores)
            relativos = (-1, 1, 0) if n >= 3 else ((1, 0) if n == 2 else (0,))
            for rel in relativos:
                idx_item = (self._idx + rel) % n
                nom = self._motores[idx_item]
                col_hex, _ = info_motor_editorial(nom)
                offset = rel + self._pos_anim
                es_centro = rel == 0
                escala = 1.0 if es_centro else 0.80
                cw = 164.0 * escala
                ch = 44.0 * escala
                cx = w / 2.0 + offset * 148.0
                cy = h * 0.58
                card = QRectF(cx - cw / 2.0, cy - ch / 2.0, cw, ch)

                c_item = QColor(col_hex)
                bg = QColor(self._tema["bg_sub"] if es_centro else self._tema["bg_card"])
                if not es_centro:
                    bg.setAlpha(215 if self._tema["es_claro"] else 195)
                bd = c_item if es_centro else QColor(self._tema["borde"])
                p.setPen(QPen(bd, 1.4 if es_centro else 1.0))
                p.setBrush(QBrush(bg))
                p.drawRoundedRect(card, 11.0, 11.0)

                p.setPen(Qt.PenStyle.NoPen)
                dot_c = QColor(c_item)
                if not es_centro:
                    dot_c.setAlpha(140)
                p.setBrush(QBrush(dot_c))
                p.drawEllipse(QPointF(card.left() + 14.0 * escala, card.center().y()), 3.6 * escala, 3.6 * escala)

                p.setFont(crear_fuente_mac(10 if es_centro else 9, QFont.Weight.DemiBold if es_centro else QFont.Weight.Normal, 98.0))
                p.setPen(
                    QPen(
                        QColor(self._tema["texto"])
                        if es_centro
                        else QColor(self._tema["texto_sec"])
                    )
                )
                tr = QRectF(card.left() + 20.0 * escala, card.top(), card.width() - 24.0 * escala, card.height())
                p.drawText(tr, Qt.AlignmentFlag.AlignCenter, nom)

            bar_w, gap = 18.0, 5.0
            total_bw = n * bar_w + (n - 1) * gap
            bx0 = (w - total_bw) / 2.0
            for i in range(n):
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(
                    QBrush(c_act if i == self._idx else QColor(self._tema["borde"]))
                )
                p.drawRoundedRect(QRectF(bx0 + i * (bar_w + gap), h - 9.0, bar_w, 2.5), 1.2, 1.2)
        finally:
            p.end()

    def mousePressEvent(self, event):
        from PySide6.QtCore import Qt
        if event.button() == Qt.MouseButton.LeftButton:
            x = event.position().x()
            y = event.position().y()
            cx = self.width() / 2.0
            motores = next(
                (v for v in self.__dict__.values() if isinstance(v, list) and len(v) > 1 and all(isinstance(i, str) for i in v)),
                [],
            )
            if y >= self.height() - 26 and len(motores) > 1:
                ancho_total = len(motores) * 22
                inicio_x = cx - ancho_total / 2.0
                if inicio_x <= x <= inicio_x + ancho_total:
                    objetivo = max(0, min(len(motores) - 1, int((x - inicio_x) // 22)))
                    actual = getattr(self, "motor_actual", None)
                    if actual in motores and hasattr(self, "siguiente_motor"):
                        for _ in range((objetivo - motores.index(actual)) % len(motores)):
                            self.siguiente_motor()
                    event.accept()
                    return
            if x < cx - 70 and hasattr(self, "anterior_motor"):
                self.anterior_motor()
                event.accept()
                return
            if x > cx + 70 and hasattr(self, "siguiente_motor"):
                self.siguiente_motor()
                event.accept()
                return
        super().mousePressEvent(event)

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta > 0 and hasattr(self, "anterior_motor"):
            self.anterior_motor()
            event.accept()
            return
        if delta < 0 and hasattr(self, "siguiente_motor"):
            self.siguiente_motor()
            event.accept()
            return
        super().wheelEvent(event)

class FichaHairlineHUD(QFrame):
    """Ficha técnica limpia de 2 filas (Motor activo y Especialidad) con divisores 1px."""

    def __init__(self, filas_iniciales: list[tuple[str, str]] | None = None, parent=None):
        super().__init__(parent)
        self._tema = dict(MODOS_BASE["oscuro"])
        self._color_destacado = "#38BDF8"
        self.setStyleSheet(
            "QFrame{background:#111927;border:1px solid #22304A;border-radius:14px}"
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 8, 16, 8)
        lay.setSpacing(0)

        campos = filas_iniciales or [
            ("01 · MOTOR ACTIVO", "Auto"),
            ("02 · ESPECIALIDAD", "Enrutamiento inteligente según complejidad"),
        ]
        self._filas: list[tuple[QWidget, QLabel, QLabel]] = []
        for idx, (clave, valor) in enumerate(campos):
            fila = QWidget()
            fila.setStyleSheet("border-bottom: 1px solid #1E293B;" if idx < len(campos) - 1 else "border: none;")
            fl = QHBoxLayout(fila)
            fl.setContentsMargins(0, 7, 0, 7)
            lk = QLabel(clave)
            lk.setFont(crear_fuente_mac(9, QFont.Weight.Medium, 102.0))
            lk.setStyleSheet("color:#64748B;border:none;background:transparent;")
            lv = QLabel(valor)
            lv.setFont(crear_fuente_mac(10, QFont.Weight.DemiBold, 98.5))
            lv.setStyleSheet("color:#E2E8F0;border:none;background:transparent;")
            lv.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            fl.addWidget(lk)
            fl.addStretch()
            fl.addWidget(lv)
            lay.addWidget(fila)
            self._filas.append((fila, lk, lv))

    def aplicar_tema(self, paleta: dict) -> None:
        self._tema = dict(paleta)
        self.setStyleSheet(
            "QFrame{background:%s;border:1px solid %s;border-radius:14px}"
            % (paleta["bg_card"], paleta["borde"])
        )
        for idx, (fila, clave, valor) in enumerate(self._filas):
            fila.setStyleSheet(
                "border-bottom:1px solid %s;" % paleta["borde"]
                if idx < len(self._filas) - 1
                else "border:none;"
            )
            clave.setStyleSheet(
                "color:%s;border:none;background:transparent;" % paleta["texto_sec"]
            )
            valor.setStyleSheet(
                "color:%s;border:none;background:transparent;"
                % (
                    color_texto_legible(
                        self._color_destacado, paleta["bg_card"]
                    )
                    if idx == 0
                    else paleta["texto"]
                )
            )

    def actualizar_valores(self, valores: list[str], color_destacado: str = "#38BDF8") -> None:
        self._color_destacado = color_destacado
        for idx, ((_fila, _lk, lv), texto) in enumerate(zip(self._filas, valores)):
            QTimer.singleShot(
                idx * 45,
                lambda w_lbl=lv, txt=texto, c=color_destacado, i=idx: (
                    w_lbl.setText(txt),
                    w_lbl.setStyleSheet(
                        "color:%s;border:none;background:transparent;"
                        % (
                            color_texto_legible(c, self._tema["bg_card"])
                            if i == 0
                            else self._tema["texto"]
                        )
                    ),
                ),
            )


class CortinaSplashHUD(QWidget):
    """Cortina de arranque de 380 ms con el logo oficial que se levanta al iniciar."""

    def __init__(self, parent: QWidget, ruta_logo: str | None = None, version: str = "v0.1.5"):
        super().__init__(parent)
        self._version = version
        self._anim = None
        self.setGeometry(parent.rect())
        logo = ruta_logo or _resolver_logo_default()
        self._pm = QPixmap(logo) if os.path.exists(logo) else QPixmap()

    def levantar(self) -> None:
        if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
            self.hide()
            return
        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(380)
        self._anim.setStartValue(QPoint(0, 0))
        self._anim.setEndValue(QPoint(0, -self.height()))
        self._anim.setEasingCurve(QEasingCurve.Type.OutExpo)
        self._anim.finished.connect(self._fin)
        self._anim.start()

    def _fin(self) -> None:
        self._anim = None
        self.hide()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.fillRect(self.rect(), QColor("#0B101B"))
            cx, cy = self.width() // 2, self.height() // 2 - 14
            if not self._pm.isNull():
                scaled = self._pm.scaled(
                    72, 72, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
                p.drawPixmap(cx - scaled.width() // 2, cy - scaled.height() // 2, scaled)
            p.setFont(crear_fuente_mac(12, QFont.Weight.Bold, 106.0, display=True))
            p.setPen(QPen(QColor("#38BDF8")))
            p.drawText(QRectF(0, cy + 44, self.width(), 24), Qt.AlignmentFlag.AlignCenter, f"GEMMA OS · {self._version}")
        finally:
            p.end()
