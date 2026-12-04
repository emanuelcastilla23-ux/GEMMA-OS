from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

FUENTES_MAC_STACK = [
    "SF Pro Display",
    "SF Pro Text",
    "Inter",
    "Plus Jakarta Sans",
    "SF Compact",
    "Helvetica Neue",
    "Segoe UI Variable",
    "Cantarell",
    "Noto Sans",
]


def detectar_familia_macos() -> str:
    try:
        disponibles = set(QFontDatabase.families())
        for familia in FUENTES_MAC_STACK:
            if familia in disponibles:
                return familia
    except Exception:
        pass
    return "sans-serif"


def crear_fuente_mac(
    size: int = 12,
    weight: QFont.Weight = QFont.Weight.Normal,
    tracking_pct: float = 98.5,
    display: bool = False,
) -> QFont:
    familia = detectar_familia_macos()
    try:
        if display and "SF Pro Display" in set(QFontDatabase.families()):
            familia = "SF Pro Display"
    except Exception:
        pass
    font = QFont(familia, size)
    font.setWeight(weight)
    font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, tracking_pct)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.PreferQuality)
    return font


def aplicar_tipografia_macos(app: QApplication, base_size: int = 12) -> str:
    familia = detectar_familia_macos()
    app.setFont(crear_fuente_mac(base_size, QFont.Weight.Normal, 98.5))
    return familia
