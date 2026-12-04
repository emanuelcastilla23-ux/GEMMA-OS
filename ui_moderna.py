from ui_dialogos import FocusDialog, QuickConnectDialog
from ui_editorial.ventana import EditorialAvatarWindow


class ModernAvatarWindow(EditorialAvatarWindow):
    def set_copilot(self, active, specialty="juridico"):
        boton = getattr(self, "copilot_button", None)
        if boton is not None:
            texto = "Debate" if "debate" in specialty else "Jurídico"
            boton.setText("Copiloto: " + (texto if active else "off"))
            boton.setCheckable(True)
            boton.setChecked(bool(active))
