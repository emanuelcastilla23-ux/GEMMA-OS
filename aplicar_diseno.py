#!/usr/bin/env python3
"""Aplica el diseño GEMMA OS v1.1.2 (4 temas) a ~/avatar/ui_editorial.

Uso:  cd ~/avatar && python3 aplicar_diseno.py
- Hace respaldo (.bak_diseno) de temas_ui.py y ventana.py.
- No toca el funcionamiento: solo paletas y un selector de tema.
- Se puede deshacer con:  python3 aplicar_diseno.py --deshacer
"""
import json
import os
import shutil
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
UI = os.path.join(BASE, "ui_editorial")
TEMAS = os.path.join(UI, "temas_ui.py")
VENTANA = os.path.join(UI, "ventana.py")
CONFIG = os.path.join(BASE, "config_ui.json")
SUFIJO = ".bak_diseno"


def deshacer():
    for ruta in (TEMAS, VENTANA, CONFIG):
        if os.path.exists(ruta + SUFIJO):
            shutil.copy2(ruta + SUFIJO, ruta)
            print("restaurado:", ruta)
    print("Listo. Reinicia el avatar.")


def reemplazar(texto, viejo, nuevo, veces=1):
    n = texto.count(viejo)
    if n != veces:
        sys.exit("No pude parchear (esperaba %d coincidencia(s), hallé %d) con:\n%s" % (veces, n, viejo[:120]))
    return texto.replace(viejo, nuevo)


PALETAS = '''
# --- Diseño GEMMA OS v1.1.2: 4 temas ---
MODOS_BASE.update({
    "obsidian": {
        "nombre": "Obsidian & Champagne", "es_claro": False,
        "bg_app": "#111113", "bg_card": "#18181B", "bg_sub": "#202024",
        "borde": "#27272A", "texto": "#F4F4F5", "texto_sec": "#A1A1AA",
        "acento_def": "#E2C285",
    },
    "nordic": {
        "nombre": "Nordic Slate & Iris", "es_claro": False,
        "bg_app": "#0F1117", "bg_card": "#161922", "bg_sub": "#1E222E",
        "borde": "#262B3A", "texto": "#F1F5F9", "texto_sec": "#94A3B8",
        "acento_def": "#8B8DF8",
    },
    "forest": {
        "nombre": "Deep Forest & Mist", "es_claro": False,
        "bg_app": "#0C1210", "bg_card": "#131C19", "bg_sub": "#192521",
        "borde": "#21302B", "texto": "#ECFDF5", "texto_sec": "#A7B8B2",
        "acento_def": "#6EE7B7",
    },
    "alabaster": {
        "nombre": "Alabaster & Graphite", "es_claro": True,
        "bg_app": "#F7F7F5", "bg_card": "#FFFFFF", "bg_sub": "#F0F0EC",
        "borde": "#E2E2DC", "texto": "#18181B", "texto_sec": "#52525B",
        "acento_def": "#2563EB",
    },
})
TEMAS_GEMMA = ("obsidian", "nordic", "forest", "alabaster")

'''

SELECTOR = '''
    # --- Selector de 4 temas (diseño GEMMA OS v1.1.2) ---
    def _crear_selector_temas(self, layout):
        self._theme_dots = {}
        caja = QFrame()
        caja.setObjectName("themeDots")
        fila = QHBoxLayout(caja)
        fila.setContentsMargins(8, 4, 8, 4)
        fila.setSpacing(6)
        for modo in TEMAS_GEMMA:
            boton = QPushButton()
            boton.setFixedSize(16, 16)
            boton.setCursor(Qt.CursorShape.PointingHandCursor)
            boton.setToolTip(MODOS_BASE[modo]["nombre"] + "  (Alt+T)")
            boton.clicked.connect(lambda _=False, m=modo: self.temas.set_modo(m))
            fila.addWidget(boton)
            self._theme_dots[modo] = boton
        self.theme_dots_box = caja
        layout.addWidget(caja)

    def _actualizar_selector_temas(self, palette):
        caja = getattr(self, "theme_dots_box", None)
        if caja is None:
            return
        caja.setStyleSheet(
            "QFrame#themeDots{background:%s;border:1px solid %s;border-radius:11px}"
            % (palette["bg_sub"], palette["borde"])
        )
        for modo, boton in self._theme_dots.items():
            activo = palette.get("modo") == modo
            boton.setStyleSheet(
                "QPushButton{background:%s;border-radius:8px;border:2px solid %s}"
                "QPushButton:hover{border-color:%s}"
                % (
                    MODOS_BASE[modo]["acento_def"],
                    palette["texto"] if activo else palette["borde"],
                    palette["texto"],
                )
            )

    def _siguiente_tema(self):
        actual = self.temas.modo
        if actual in TEMAS_GEMMA:
            siguiente = TEMAS_GEMMA[(TEMAS_GEMMA.index(actual) + 1) % len(TEMAS_GEMMA)]
        else:
            siguiente = TEMAS_GEMMA[0]
        self.temas.set_modo(siguiente)

'''


def aplicar():
    for ruta in (TEMAS, VENTANA):
        if not os.path.exists(ruta):
            sys.exit("No encuentro " + ruta + ". Ejecuta esto dentro de ~/avatar.")
    t = open(TEMAS, encoding="utf-8").read()
    if "TEMAS_GEMMA" in t:
        sys.exit("El diseño ya está aplicado.")
    for ruta in (TEMAS, VENTANA, CONFIG):
        if os.path.exists(ruta) and not os.path.exists(ruta + SUFIJO):
            shutil.copy2(ruta, ruta + SUFIJO)

    # ---------- temas_ui.py ----------
    t = reemplazar(t, "ACENTOS_PRESET = [", PALETAS + "ACENTOS_PRESET = [")
    t = reemplazar(
        t,
        "    def set_modo(self, modo: str) -> None:\n        if modo in MODOS_BASE:\n            self.modo = modo\n            self._notificar()",
        "    def set_modo(self, modo: str) -> None:\n        if modo in MODOS_BASE:\n            self.modo = modo\n"
        "            if modo in TEMAS_GEMMA:\n                self.acento = MODOS_BASE[modo][\"acento_def\"]\n"
        "            self._notificar()",
    )
    t = reemplazar(
        t,
        '        self.modo = "oscuro"\n        self.acento = "#38BDF8"\n        self.fondo_tipo = "degradado"',
        '        self.modo = "nordic"\n        self.acento = "#8B8DF8"\n        self.fondo_tipo = "degradado"',
        veces=2,
    )
    open(TEMAS, "w", encoding="utf-8").write(t)

    # ---------- ventana.py ----------
    v = open(VENTANA, encoding="utf-8").read()
    v = reemplazar(
        v,
        "from ui_editorial.temas_ui import ACENTOS_PRESET, GestorTemasHUD, LienzoChatTematizable",
        "from ui_editorial.temas_ui import (\n    ACENTOS_PRESET,\n    MODOS_BASE,\n    TEMAS_GEMMA,\n    GestorTemasHUD,\n    LienzoChatTematizable,\n)",
    )
    v = reemplazar(
        v,
        '(("Oscuro HUD", "oscuro"), ("Claro Nítido", "claro"), ("Lectura", "lectura"))',
        '(("Obsidian", "obsidian"), ("Nordic", "nordic"), ("Forest", "forest"), ("Alabaster", "alabaster"))',
    )
    v = reemplazar(
        v,
        "        identity.addWidget(self.version_badge)\n        identity.addStretch()\n",
        "        identity.addWidget(self.version_badge)\n        identity.addStretch()\n        self._crear_selector_temas(identity)\n",
    )
    v = reemplazar(
        v,
        '        QShortcut(QKeySequence("Escape"), self, activated=self._close_panels)\n',
        '        QShortcut(QKeySequence("Escape"), self, activated=self._close_panels)\n'
        '        QShortcut(QKeySequence("Alt+T"), self, activated=self._siguiente_tema)\n',
    )
    v = reemplazar(
        v,
        "        palette = palette or self.temas.pal()\n        self.chat_canvas.update()\n",
        "        palette = palette or self.temas.pal()\n        self._actualizar_selector_temas(palette)\n        self.chat_canvas.update()\n",
    )
    v = reemplazar(v, "    def _bind_shortcuts(self):\n", SELECTOR + "    def _bind_shortcuts(self):\n")
    open(VENTANA, "w", encoding="utf-8").write(v)

    # ---------- config guardada: arrancar en Nordic ----------
    try:
        datos = json.load(open(CONFIG, encoding="utf-8")) if os.path.exists(CONFIG) else {}
    except Exception:
        datos = {}
    datos["modo"] = "nordic"
    datos["acento"] = "#8B8DF8"
    json.dump(datos, open(CONFIG, "w", encoding="utf-8"), indent=2, ensure_ascii=False)

    print("Listo. Reinicia el avatar. Cambia de tema con los 4 puntos o Alt+T.")
    print("Para deshacer: python3 aplicar_diseno.py --deshacer")


if __name__ == "__main__":
    deshacer() if "--deshacer" in sys.argv else aplicar()
