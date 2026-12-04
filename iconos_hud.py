from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_SVGS = {
    "activo": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 3v8"/>
          <path d="M6.4 6.6a8 8 0 1 0 11.2 0"/>
        </svg>
    """,
    "voz": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
          <polygon points="4,9 8.5,9 13.5,5 13.5,19 8.5,15 4,15"/>
          <path d="M16.5 9.2a4.2 4.2 0 0 1 0 5.6"/>
          <path d="M19 6.8a7.8 7.8 0 0 1 0 10.4"/>
        </svg>
    """,
    "mira": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
          <path d="M3 8V5h3M18 5h3v3M21 16v3h-3M6 19H3v-3"/>
          <path d="M4.5 12c2.1-3.3 4.7-5 7.5-5s5.4 1.7 7.5 5c-2.1 3.3-4.7 5-7.5 5s-5.4-1.7-7.5-5z"/>
          <circle cx="12" cy="12" r="2.2"/>
        </svg>
    """,
    "sistema": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
          <line x1="4" y1="6" x2="20" y2="6"/>
          <circle cx="9" cy="6" r="2" fill="#0F1726"/>
          <line x1="4" y1="12" x2="20" y2="12"/>
          <circle cx="15" cy="12" r="2" fill="#0F1726"/>
          <line x1="4" y1="18" x2="20" y2="18"/>
          <circle cx="10.5" cy="18" r="2" fill="#0F1726"/>
        </svg>
    """,
    "microfono": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
          <rect x="9" y="3" width="6" height="10" rx="3"/>
          <path d="M5.5 11.5a6.5 6.5 0 0 0 13 0"/>
          <line x1="12" y1="18" x2="12" y2="21"/>
          <line x1="8.5" y1="21" x2="15.5" y2="21"/>
        </svg>
    """,
    "olvidar": """
        <svg viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
          <path d="M15.5 4.5l4 4L9.5 18.5H5.5v-4l10-10z"/>
          <line x1="13" y1="7" x2="17" y2="11"/>
          <line x1="4" y1="21" x2="20" y2="21"/>
        </svg>
    """,
}


def obtener_icono_hud(nombre: str, activo: bool = False, size: int = 18) -> QIcon:
    clave = nombre.lower().strip()
    plantilla = _SVGS.get(clave)
    if not plantilla:
        return QIcon()
    color = "#08121E" if (clave == "activo" and activo) else ("#38BDF8" if activo else "#94A3B8")
    svg_bytes = QByteArray(plantilla.format(color=color).encode("utf-8"))
    renderer = QSvgRenderer(svg_bytes)
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    return QIcon(pixmap)
