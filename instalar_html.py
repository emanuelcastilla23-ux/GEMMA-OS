#!/usr/bin/env python3
"""Instala la interfaz HTML de GEMMA OS en ~/avatar.

Uso:  cd ~/avatar && python3 instalar_html.py
Deshacer:  python3 instalar_html.py --deshacer
Necesita estar junto a ui_html.py y gemma_ui.html.
"""
import os
import shutil
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
MODERNA = os.path.join(BASE, "ui_moderna.py")
RESPALDO = MODERNA + ".bak_html"

NUEVO = '''from ui_dialogos import FocusDialog, QuickConnectDialog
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
'''

if "--deshacer" in sys.argv:
    if os.path.exists(RESPALDO):
        shutil.copy2(RESPALDO, MODERNA)
        print("Restaurado ui_moderna.py. Reinicia el avatar.")
    else:
        print("No hay respaldo.")
    sys.exit(0)

for archivo in ("ui_html.py", "gemma_ui.html"):
    if not os.path.exists(os.path.join(BASE, archivo)):
        sys.exit("Falta %s en %s" % (archivo, BASE))
if not os.path.exists(MODERNA):
    sys.exit("No encuentro ui_moderna.py. Ejecuta esto dentro de ~/avatar.")
if "ui_html" in open(MODERNA, encoding="utf-8").read():
    sys.exit("Ya está instalado.")
if not os.path.exists(RESPALDO):
    shutil.copy2(MODERNA, RESPALDO)
open(MODERNA, "w", encoding="utf-8").write(NUEVO)
print("Listo. Reinicia el avatar.")
print("Para volver a la ventana anterior: python3 instalar_html.py --deshacer")
