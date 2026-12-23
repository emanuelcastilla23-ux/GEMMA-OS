import os
import persistencia_json
from PySide6.QtCore import QObject, QPointF, QRectF, Signal, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget

# Paleta original GEMMA OS conservada intacta
MODOS_BASE = {
    "oscuro": {
        "nombre": "Oscuro HUD",
        "es_claro": False,
        "bg_app": "#0B101B",
        "bg_card": "#111927",
        "bg_sub": "#162033",
        "borde": "#22304A",
        "texto": "#E2E8F0",
        "texto_sec": "#94A3B8",
    },
    "claro": {
        "nombre": "Claro Nítido",
        "es_claro": True,
        "bg_app": "#F8FAFC",
        "bg_card": "#FFFFFF",
        "bg_sub": "#F1F5F9",
        "borde": "#CBD5E1",
        "texto": "#0F172A",
        "texto_sec": "#475569",
    },
    "lectura": {
        "nombre": "Lectura",
        "es_claro": True,
        "bg_app": "#FAF8F4",
        "bg_card": "#F3EFE6",
        "bg_sub": "#EAE4D7",
        "borde": "#D6CFC2",
        "texto": "#1E293B",
        "texto_sec": "#475569",
    },
}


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
MODOS_BASE.update({
    "espresso": {
        "nombre": "Espresso & Copper", "es_claro": False,
        "bg_app": "#120F0E", "bg_card": "#1A1513", "bg_sub": "#231C19",
        "borde": "#2C2420", "texto": "#F5EFEA", "texto_sec": "#B5A89E",
        "acento_def": "#E0916C",
    },
    "plum": {
        "nombre": "Midnight Plum & Silk", "es_claro": False,
        "bg_app": "#110E15", "bg_card": "#18141E", "bg_sub": "#211B29",
        "borde": "#2A2234", "texto": "#F5F0F8", "texto_sec": "#B0A3BC",
        "acento_def": "#D99AC5",
    },
    "sandstone": {
        "nombre": "Sandstone & Olive", "es_claro": True,
        "bg_app": "#F3EFEA", "bg_card": "#FAF8F5", "bg_sub": "#EAE4DC",
        "borde": "#D8D0C5", "texto": "#1F2421", "texto_sec": "#4F5652",
        "acento_def": "#3A6B5C",
    },
})
TEMAS_GEMMA = ("obsidian", "nordic", "forest", "alabaster", "espresso", "plum", "sandstone")

ACENTOS_PRESET = [
    ("Cian", "#38BDF8"),
    ("Esmeralda", "#10B981"),
    ("Índigo", "#6366F1"),
    ("Ámbar", "#F59E0B"),
    ("Coral", "#F43F5E"),
]


def _luminancia(hex_color: str) -> float:
    color = QColor(hex_color)
    if not color.isValid():
        return 0.0
    canales = []
    for componente in (color.red(), color.green(), color.blue()):
        normalizado = componente / 255.0
        canales.append(
            normalizado / 12.92
            if normalizado <= 0.04045
            else ((normalizado + 0.055) / 1.055) ** 2.4
        )
    return 0.2126 * canales[0] + 0.7152 * canales[1] + 0.0722 * canales[2]


def contraste(color_a: str, color_b: str) -> float:
    clara, oscura = sorted(
        (_luminancia(color_a), _luminancia(color_b)), reverse=True
    )
    return (clara + 0.05) / (oscura + 0.05)


def color_texto_sobre(hex_color: str) -> str:
    fondo = QColor(hex_color)
    if not fondo.isValid():
        return "#FFFFFF"
    oscuro, claro = "#0F172A", "#FFFFFF"
    return oscuro if contraste(oscuro, fondo.name()) >= contraste(claro, fondo.name()) else claro


def color_texto_legible(hex_color: str, fondo: str) -> str:
    color = QColor(hex_color)
    if not color.isValid() or contraste(color.name(), fondo) >= 4.5:
        return color.name() if color.isValid() else "#0F172A"
    oscurecer = _luminancia(fondo) > 0.18
    for factor in range(110, 301, 10):
        candidato = color.darker(factor) if oscurecer else color.lighter(factor)
        if contraste(candidato.name(), fondo) >= 4.5:
            return candidato.name()
    return "#0F172A" if oscurecer else "#FFFFFF"


class GestorTemasHUD(QObject):
    """Gestor persistente de apariencia y temperatura del modelo (v0.1.5)."""

    tema_cambiado = Signal(dict)

    def __init__(self, ruta_config: str | None = None):
        super().__init__()
        self._ruta = ruta_config or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "config_ui.json"
        )
        self.modo = "nordic"
        self.acento = "#8B8DF8"
        self.fondo_tipo = "degradado"
        self.imagen_path = ""
        self.velo_imagen = 0.78
        self.opacidad_hud = 1.0
        self.font_size = 13
        self.temperatura = 0.3
        self.sonidos_activos = True
        self.cargar()

    def pal(self) -> dict:
        d = dict(MODOS_BASE.get(self.modo, MODOS_BASE["oscuro"]))
        d["modo"] = self.modo
        d["acento"] = self.acento
        d["texto_acento"] = color_texto_sobre(self.acento)
        d["acento_texto"] = color_texto_legible(self.acento, d["bg_app"])
        d["alpha_hud"] = int(255 * self.opacidad_hud)
        d["font_size"] = self.font_size
        d["temperatura"] = self.temperatura
        return d

    def cargar(self) -> None:
        if not os.path.exists(self._ruta):
            return
        try:
            data, ok = persistencia_json.leer_json_seguro(
                self._ruta,
                dict,
                tipo_esperado=dict,
                respaldar_corrupto=True,
            )
            if not ok:
                return
            if data.get("modo") in MODOS_BASE:
                self.modo = data["modo"]
            if isinstance(data.get("acento"), str) and QColor(data["acento"]).isValid():
                self.acento = data["acento"]
            if data.get("fondo_tipo") in ("solido", "degradado", "puntos", "imagen"):
                self.fondo_tipo = data["fondo_tipo"]
            if isinstance(data.get("imagen_path"), str):
                self.imagen_path = data["imagen_path"]
            if isinstance(data.get("velo_imagen"), (int, float)):
                self.velo_imagen = max(0.35, min(0.95, float(data["velo_imagen"])))
            if isinstance(data.get("opacidad_hud"), (int, float)):
                self.opacidad_hud = max(0.75, min(1.0, float(data["opacidad_hud"])))
            if isinstance(data.get("font_size"), int):
                self.font_size = max(11, min(17, data["font_size"]))
            if isinstance(data.get("temperatura"), (int, float)):
                self.temperatura = max(0.0, min(1.0, float(data["temperatura"])))
            if isinstance(data.get("sonidos_activos"), bool):
                self.sonidos_activos = data["sonidos_activos"]
        except Exception:
            pass

    def guardar(self) -> None:
        try:
            persistencia_json.escribir_json_atomico(
                self._ruta,
                {
                    "modo": self.modo,
                    "acento": self.acento,
                    "fondo_tipo": self.fondo_tipo,
                    "imagen_path": self.imagen_path,
                    "velo_imagen": self.velo_imagen,
                    "opacidad_hud": self.opacidad_hud,
                    "font_size": self.font_size,
                    "temperatura": self.temperatura,
                    "sonidos_activos": self.sonidos_activos,
                },
                usar_lock=True,
                indent=2,
                ensure_ascii=False,
            )
        except Exception:
            pass

    def _notificar(self) -> None:
        self.guardar()
        self.tema_cambiado.emit(self.pal())

    def set_modo(self, modo: str) -> None:
        if modo in MODOS_BASE:
            self.modo = modo
            if modo in TEMAS_GEMMA:
                self.acento = MODOS_BASE[modo]["acento_def"]
            self._notificar()

    def set_acento(self, hex_color: str) -> None:
        if QColor(hex_color).isValid():
            self.acento = hex_color
            self._notificar()

    def set_fondo(self, tipo: str, imagen: str | None = None) -> None:
        if tipo in ("solido", "degradado", "puntos", "imagen"):
            self.fondo_tipo = tipo
            if imagen is not None:
                self.imagen_path = imagen
            self._notificar()

    def set_velo(self, val: float) -> None:
        self.velo_imagen = max(0.35, min(0.95, float(val)))
        self._notificar()

    def set_opacidad_hud(self, val: float) -> None:
        self.opacidad_hud = max(0.75, min(1.0, float(val)))
        self._notificar()

    def set_font_size(self, px: int) -> None:
        self.font_size = max(11, min(17, int(px)))
        self._notificar()

    def set_temperatura(self, val: float) -> None:
        self.temperatura = round(max(0.0, min(1.0, float(val))), 2)
        self._notificar()

    def set_sonidos_activos(self, activo: bool) -> None:
        self.sonidos_activos = bool(activo)
        self._notificar()

    def restablecer(self) -> None:
        self.modo = "nordic"
        self.acento = "#8B8DF8"
        self.fondo_tipo = "degradado"
        self.imagen_path = ""
        self.velo_imagen = 0.78
        self.opacidad_hud = 1.0
        self.font_size = 13
        self.temperatura = 0.3
        self.sonidos_activos = True
        self._notificar()


class LienzoChatTematizable(QWidget):
    """Contenedor de chat con paleta original GEMMA OS y fondos personalizables."""

    def __init__(self, gestor: GestorTemasHUD, parent=None):
        super().__init__(parent)
        self._g = gestor
        self._pixmap_cache: tuple[str, QPixmap] | None = None
        self._g.tema_cambiado.connect(lambda _palette: self.update())

    def _obtener_pixmap(self) -> QPixmap | None:
        ruta = self._g.imagen_path
        if not ruta or not os.path.exists(ruta):
            return None
        if self._pixmap_cache and self._pixmap_cache[0] == ruta:
            return self._pixmap_cache[1]
        pm = QPixmap(ruta)
        if not pm.isNull():
            self._pixmap_cache = (ruta, pm)
            return pm
        return None

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            pal = self._g.pal()
            w, h = float(self.width()), float(self.height())
            r = QRectF(1.0, 1.0, w - 2.0, h - 2.0)

            base = QColor(pal["bg_card"])
            base.setAlpha(pal["alpha_hud"])
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(base))
            p.drawRoundedRect(r, 12.0, 12.0)

            tipo = self._g.fondo_tipo
            if tipo == "degradado":
                ac = QColor(pal["acento"])
                ac.setAlpha(34 if not pal["es_claro"] else 42)
                ac0 = QColor(pal["acento"])
                ac0.setAlpha(0)
                grad = QRadialGradient(QPointF(w * 0.85, h * 0.15), max(w, h) * 0.85)
                grad.setColorAt(0.0, ac)
                grad.setColorAt(1.0, ac0)
                p.setBrush(QBrush(grad))
                p.drawRoundedRect(r, 12.0, 12.0)
            elif tipo == "puntos":
                dot = QColor(pal["texto"])
                dot.setAlpha(26 if not pal["es_claro"] else 32)
                p.setBrush(QBrush(dot))
                for x in range(18, int(w) - 10, 22):
                    for y in range(18, int(h) - 10, 22):
                        p.drawEllipse(QPointF(float(x), float(y)), 1.2, 1.2)
            elif tipo == "imagen":
                pm = self._obtener_pixmap()
                if pm is not None:
                    scaled = pm.scaled(
                        self.size(),
                        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    sx = (scaled.width() - self.width()) // 2
                    sy = (scaled.height() - self.height()) // 2
                    p.drawPixmap(0, 0, scaled, sx, sy, self.width(), self.height())
                    velo = QColor(pal["bg_card"])
                    velo.setAlpha(int(255 * self._g.velo_imagen))
                    p.setBrush(QBrush(velo))
                    p.drawRoundedRect(r, 12.0, 12.0)

            p.setPen(QPen(QColor(pal["borde"]), 1.1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r, 12.0, 12.0)
        finally:
            p.end()