"""Persistencia local de guiones y adaptador de solo lectura para GEMMA OS."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import Any

from .schemas import GuionAudiencia

LAB_ROOT = Path(__file__).resolve().parent.parent
GUIONES_DIR = LAB_ROOT / "data" / "guiones"

GEMMA_OS_RADICADOS_JSON = LAB_ROOT / "radicados.json"
GEMMA_OS_CASOS_DIR = Path(os.path.expanduser("~/Documentos/Asistente/Casos"))


def _solo_digitos(valor: str) -> str:
    return re.sub(r"\D", "", str(valor or ""))


def _nombre_seguro(texto: str) -> str:
    limpio = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(texto or "").strip()).strip("_")
    return limpio or "guion"


def asegurar_dir_guiones(base_dir: Path | None = None) -> Path:
    carpeta = Path(base_dir) if base_dir is not None else GUIONES_DIR
    carpeta.mkdir(parents=True, exist_ok=True)
    return carpeta


def ruta_guion(guion_id: str, base_dir: Path | None = None) -> Path:
    carpeta = asegurar_dir_guiones(base_dir)
    return carpeta / f"{_nombre_seguro(guion_id)}.json"


def guardar_guion(guion: GuionAudiencia, base_dir: Path | None = None) -> Path:
    """Guarda un guion en JSON local y devuelve la ruta escrita."""
    guion.tocar()
    destino = ruta_guion(guion.guion_id, base_dir=base_dir)
    destino.write_text(guion.to_json(indent=2), encoding="utf-8")
    return destino


def cargar_guion(guion_id_o_ruta: str | Path, base_dir: Path | None = None) -> GuionAudiencia:
    """Carga un guion por su ID o ruta de archivo JSON."""
    candidato = Path(guion_id_o_ruta)
    if not candidato.exists():
        candidato = ruta_guion(str(guion_id_o_ruta), base_dir=base_dir)
    if not candidato.exists():
        raise FileNotFoundError(f"No se encontró el guion: {guion_id_o_ruta}")
    return GuionAudiencia.from_json(candidato.read_text(encoding="utf-8"))


def listar_guiones(base_dir: Path | None = None) -> list[GuionAudiencia]:
    """Lista guiones guardados ordenados del más reciente al más antiguo."""
    carpeta = asegurar_dir_guiones(base_dir)
    guiones: list[GuionAudiencia] = []
    for archivo in carpeta.glob("*.json"):
        try:
            guiones.append(GuionAudiencia.from_json(archivo.read_text(encoding="utf-8")))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
    guiones.sort(key=lambda g: g.actualizado_en, reverse=True)
    return guiones


def eliminar_guion(guion_id_o_ruta: str | Path, base_dir: Path | None = None) -> bool:
    """Elimina un guion local si existe."""
    candidato = Path(guion_id_o_ruta)
    if not candidato.exists():
        candidato = ruta_guion(str(guion_id_o_ruta), base_dir=base_dir)
    if candidato.exists() and candidato.is_file():
        candidato.unlink()
        return True
    return False


# ---------------------------------------------------------------------------
# Adaptador de SOLO LECTURA hacia ~/GEMMA-OS y ~/Documentos/Asistente/Casos
# ---------------------------------------------------------------------------

def listar_radicados_gemma(radicados_path: Path | None = None) -> list[dict[str, Any]]:
    """Lee radicados de GEMMA OS en modo solo lectura; devuelve [] si no existen."""
    ruta = Path(radicados_path) if radicados_path is not None else GEMMA_OS_RADICADOS_JSON
    if not ruta.is_file():
        return []
    try:
        contenido = json.loads(ruta.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []

    procesos = contenido.get("procesos") if isinstance(contenido, dict) else contenido
    if not isinstance(procesos, list):
        return []

    resultado: list[dict[str, Any]] = []
    for item in procesos:
        if not isinstance(item, dict):
            continue
        radicado = str(item.get("radicado") or "").strip()
        if not radicado:
            continue
        resultado.append(
            {
                "radicado": radicado,
                "digitos": _solo_digitos(radicado),
                "nombre": str(item.get("nombre") or "Proceso sin nombre").strip(),
                "despacho": str(item.get("despacho") or "").strip(),
                "clase": str(item.get("clase") or "").strip(),
                "activo": bool(item.get("activo", True)),
            }
        )
    return resultado


def listar_pdfs_radicado(radicado: str, casos_dir: Path | None = None) -> list[Path]:
    """Lista PDFs existentes en la carpeta del radicado (solo lectura)."""
    base = Path(casos_dir) if casos_dir is not None else GEMMA_OS_CASOS_DIR
    digitos = _solo_digitos(radicado)
    if not digitos or not base.is_dir():
        return []

    carpeta = base / digitos
    if not carpeta.is_dir():
        return []

    return sorted(p for p in carpeta.rglob("*.pdf") if p.is_file())
