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
