"""Lanzador independiente para Copilot de Audiencias dentro de GEMMA-OS.

Configura las banderas de estabilidad de QtWebEngine/Wayland antes de importar
PySide6 o QtWebEngine y ejecuta la ventana en su propio proceso.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys

_REQUIRED_FLAGS = ("--disable-gpu-compositing", "--disable-gpu-vsync")


def _configurar_flags_qtwebengine() -> None:
    actual = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "").strip()
    partes = actual.split() if actual else []
    for flag in _REQUIRED_FLAGS:
        if flag not in partes:
            partes.append(flag)
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(partes)


def main() -> int:
    _configurar_flags_qtwebengine()
    raiz = str(Path(__file__).resolve().parent.parent)
    if raiz not in sys.path:
        sys.path.insert(0, raiz)

    from copilot.ui_web import main_web

    return main_web()


if __name__ == "__main__":
    raise SystemExit(main())
