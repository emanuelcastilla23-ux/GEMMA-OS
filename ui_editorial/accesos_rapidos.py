from datetime import datetime
from PySide6.QtCore import Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel

try:
    from ui_editorial.fuentes_macos import crear_fuente_mac
    from ui_editorial.micro_interacciones import BotonGlowHUD
    from ui_editorial.temas_ui import MODOS_BASE
except ImportError:
    from fuentes_macos import crear_fuente_mac
    from micro_interacciones import BotonGlowHUD
    from temas_ui import MODOS_BASE


def saludo_hora_editorial() -> str:
    h = datetime.now().hour
    if 5 <= h < 12:
        return "BUENOS DÍAS"
    if 12 <= h < 19:
        return "BUENAS TARDES"
    return "BUENAS NOCHES"


class BarraAccesosRapidosHUD(QFrame):
    """Barra editorial de accesos rápidos ubicada encima del área de conversación."""

    accion_solicitada = Signal(str)
    actualizar_solicitado = Signal()

    def __init__(self, acciones: tuple[str, ...] = ("Consultar Rama Judicial", "Revisar procesos", "Exportar estados"), parent=None):
        super().__init__(parent)
        self._tema = dict(MODOS_BASE["oscuro"])
        self.setStyleSheet("QFrame{background:#111927;border:1px solid #22304A;border-radius:12px}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 7, 10, 7)
        lay.setSpacing(8)

        self._label = QLabel("ACCESOS RÁPIDOS")
        self._label.setFont(crear_fuente_mac(8, QFont.Weight.Bold, 104.0))
        self._label.setStyleSheet("color:#64748B;border:none;background:transparent;")
        lay.addWidget(self._label)

        self._botones = []
        for texto in acciones:
            btn = BotonGlowHUD(texto, "neutral")
            btn.clicked.connect(lambda _=False, t=texto: self.accion_solicitada.emit(t))
            lay.addWidget(btn)
            self._botones.append(btn)

        lay.addStretch()
        self.btn_actualizar = BotonGlowHUD("↻", "neutral")
        self.btn_actualizar.setToolTip("Buscar actualización")
        self.btn_actualizar.setFixedWidth(40)
        self.btn_actualizar.clicked.connect(lambda _=False: self.actualizar_solicitado.emit())
        lay.addWidget(self.btn_actualizar)
        self._botones.append(self.btn_actualizar)

    def aplicar_tema(self, paleta: dict) -> None:
        self._tema = dict(paleta)
        self.setStyleSheet(
            "QFrame{background:%s;border:1px solid %s;border-radius:12px}"
            % (paleta["bg_card"], paleta["borde"])
        )
        self._label.setStyleSheet(
            "color:%s;border:none;background:transparent;" % paleta["texto_sec"]
        )
        for button in self._botones:
            button.aplicar_tema(paleta)
