"""Resolucion portable de recursos incluida en instalacion y paquete PyInstaller."""

import os
import sys
from pathlib import Path


def base_aplicacion() -> Path:
    empaquetado = getattr(sys, "_MEIPASS", None)
    if empaquetado:
        return Path(empaquetado)
    return Path(__file__).resolve().parent


def resolver_ruta_asset(ruta_relativa: str) -> str:
    if not isinstance(ruta_relativa, str) or not ruta_relativa.strip():
        return ""
    limpia = ruta_relativa.strip().replace("\\", "/").lstrip("/")
    ruta = base_aplicacion() / limpia
    if ruta.is_file():
        return str(ruta)
    ruta_proyecto = Path(__file__).resolve().parent / limpia
    return str(ruta_proyecto if ruta_proyecto.is_file() else ruta)


def ruta_icono() -> str:
    """Icono de la app según el sistema (.ico en Windows, .icns en macOS, .png en Linux)."""
    if sys.platform.startswith("win"):
        nombre = "gemma_os.ico"
    elif sys.platform == "darwin":
        nombre = "gemma_os.icns"
    else:
        nombre = "gemma_os.png"
    return resolver_ruta_asset("assets/" + nombre)


def fijar_id_windows(app_id: str = "GemmaOS.Avatar") -> None:
    """En Windows, evita que la barra de tareas agrupe la app bajo Python. Llamar antes de crear ventanas."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:
        pass
