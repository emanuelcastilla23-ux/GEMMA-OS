import sys
from PySide6.QtCore import QEasingCurve, QParallelAnimationGroup, QPropertyAnimation
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class PanelPlegableHUD(QWidget):
    """Contenedor plegable con desaceleración OutExpo en altura y opacidad."""

    def __init__(self, contenido: QWidget, abierto: bool = True, duracion_ms: int = 240, parent=None):
        super().__init__(parent)
        self._contenido = contenido
        self._abierto = abierto
        self._duracion = duracion_ms
        self._grupo = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self._contenido)

        if not abierto:
            self.setMaximumHeight(0)
            self.setVisible(False)

    @property
    def esta_abierto(self) -> bool:
        return self._abierto

    def alternar(self) -> None:
        self.establecer_abierto(not self._abierto)

    def establecer_abierto(self, abrir: bool) -> None:
        if abrir == self._abierto and self._grupo is None:
            return
        self._abierto = abrir
        if self._grupo is not None:
            self._grupo.stop()

        self._contenido.adjustSize()
        alto_obj = max(1, self._contenido.sizeHint().height())
        alto_ini = self.height() if self.isVisible() else 0

        if abrir:
            self.setMaximumHeight(alto_ini)
            self.setVisible(True)

        efecto = QGraphicsOpacityEffect(self._contenido)
        efecto.setOpacity(0.0 if abrir else 1.0)
        self._contenido.setGraphicsEffect(efecto)

        anim_h = QPropertyAnimation(self, b"maximumHeight", self)
        anim_h.setDuration(self._duracion)
        anim_h.setStartValue(alto_ini)
        anim_h.setEndValue(alto_obj if abrir else 0)
        anim_h.setEasingCurve(QEasingCurve.Type.OutExpo)

        anim_op = QPropertyAnimation(efecto, b"opacity", self)
        anim_op.setDuration(int(self._duracion * 0.85))
        anim_op.setStartValue(0.0 if abrir else 1.0)
        anim_op.setEndValue(1.0 if abrir else 0.0)
        anim_op.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._grupo = QParallelAnimationGroup(self)
        self._grupo.addAnimation(anim_h)
        self._grupo.addAnimation(anim_op)
        self._grupo.finished.connect(self._al_terminar)
        self._grupo.start()

    def _al_terminar(self) -> None:
        self._grupo = None
        try:
            self._contenido.setGraphicsEffect(None)
            if self._abierto:
                self.setMaximumHeight(16777215)
            else:
                self.setVisible(False)
        except RuntimeError:
            pass


if __name__ == "__main__":
    app = QApplication(sys.argv)
    w = QWidget()
    w.setWindowTitle("GEMMA OS · Borrador Panel HUD")
    w.setFixedWidth(430)
    w.setStyleSheet(
        "QWidget{background:#0B101B;color:#E2E8F0;font-family:sans-serif}"
        "QLabel{background:transparent}"
        "QFrame#hud{background:#111927;border:1px solid #22304A;border-radius:14px}"
        "QFrame#caja{background:#0D1422;border:1px solid #1E293B;border-radius:10px}"
        "QPushButton{background:#162033;border:1px solid #26344E;border-radius:8px;padding:6px 11px;font-size:12px}"
        "QPushButton:hover{border-color:#38BDF8;background:#1C2942}"
    )

    outer = QVBoxLayout(w)
    outer.setSizeConstraint(QVBoxLayout.SizeConstraint.SetFixedSize)
    hud = QFrame(objectName="hud")
    outer.addWidget(hud)

    lay = QVBoxLayout(hud)
    lay.setContentsMargins(14, 12, 14, 12)
    lay.setSpacing(10)

    top = QHBoxLayout()
    top.addWidget(QLabel("<b>GEMMA OS</b> <span style='color:#38BDF8'>v0.1.4-beta</span>"))
    top.addStretch()
    btn_reglas = QPushButton("Mis reglas")
    btn_compactar = QPushButton("Compactar")
    top.addWidget(btn_reglas)
    top.addWidget(btn_compactar)
    lay.addLayout(top)

    caja_reglas = QFrame(objectName="caja")
    rl = QVBoxLayout(caja_reglas)
    rl.setContentsMargins(10, 8, 10, 8)
    rl.addWidget(QLabel("<span style='color:#38BDF8'>●</span> Modo jurídico activo · Respuestas directas"))
    rl.addWidget(QLabel("<span style='color:#10B981'>●</span> Exportación Excel ECMA-376 verificada"))
    panel_reglas = PanelPlegableHUD(caja_reglas, abierto=False)
    lay.addWidget(panel_reglas)

    caja_cuerpo = QFrame(objectName="caja")
    cl = QVBoxLayout(caja_cuerpo)
    cl.setContentsMargins(12, 12, 12, 12)
    cl.setSpacing(8)
    cl.addWidget(QLabel("Motor activo: <b>Copilot / Auto</b>"))
    cl.addWidget(QLabel("<span style='color:#94A3B8'>Despliegue fluido con curva OutExpo listo.</span>"))
    panel_cuerpo = PanelPlegableHUD(caja_cuerpo, abierto=True)
    lay.addWidget(panel_cuerpo)

    btn_reglas.clicked.connect(panel_reglas.alternar)

    def toggle_hud():
        panel_cuerpo.alternar()
        btn_compactar.setText("Compactar" if panel_cuerpo.esta_abierto else "Expandir")

    btn_compactar.clicked.connect(toggle_hud)
    w.show()
    sys.exit(app.exec())
