from ui_dialogos import FocusDialog, QuickConnectDialog
from ui_editorial.ventana import EditorialAvatarWindow


class _VentanaClasica(EditorialAvatarWindow):
    def set_copilot(self, active, specialty="juridico"):
        boton = getattr(self, "copilot_button", None)
        if boton is not None:
            texto = "Debate" if "debate" in specialty else "Jurídico"
            boton.setText("Copiloto: " + (texto if active else "off"))
            boton.setCheckable(True)
            boton.setChecked(bool(active))


try:
    from ui_html import HtmlAvatarWindow as ModernAvatarWindow
except Exception as _error:  # si algo falla, vuelve la ventana clásica
    print("[ui_moderna] interfaz HTML no disponible, uso la clásica:", _error, flush=True)
    ModernAvatarWindow = _VentanaClasica
