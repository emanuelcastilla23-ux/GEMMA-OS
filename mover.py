from PySide6.QtCore import QEvent, QObject, QTimer, Qt

# Pixeles de la parte baja (globo, caja de texto, tarjetas) que NO arrastran la ventana
ZONA_INFERIOR = 170


class Arrastre(QObject):
    def __init__(self, vista):
        super().__init__(vista)
        self.vista = vista

    def eventFilter(self, obj, event):
        if event.type() != QEvent.MouseButtonPress:
            return False
        try:
            if event.button() != Qt.LeftButton:
                return False
            if event.position().y() >= self.vista.height() - ZONA_INFERIOR:
                return False
            ventana = self.vista.windowHandle()
            if ventana is None:
                return False
            ventana.startSystemMove()
            return True
        except Exception:
            return False


def instalar(vista):
    """Permite mover la ventana arrastrando a la chica con el clic izquierdo."""
    filtro = Arrastre(vista)
    vista._arrastre = filtro

    def poner(_ok=True):
        destino = vista.focusProxy()
        if destino is not None and not getattr(vista, "_arrastre_listo", False):
            destino.installEventFilter(filtro)
            vista._arrastre_listo = True

    vista.loadFinished.connect(poner)
    QTimer.singleShot(1500, poner)
