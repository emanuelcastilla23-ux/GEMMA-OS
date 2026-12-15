"""Detección determinista de la intención «correo asistido» en el chat (R4A.2).

No envía nada ni dispara revisiones de la Rama: solo extrae datos opcionales
(destinatarios, asunto, fecha/hora, modo) y notifica a la UI para abrir el modal pre-llenado.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta
from typing import Any, Callable

import email_schema

_RE_ORDEN_CORREO = re.compile(
    r"\b(?:envia|enviar|enviame|envie|manda|mandar|mandame|programa|programar|agenda|agendar|redacta|escribe)"
    r"\s+(?:un|el|este|otro)\s+(?:correo|e-?mail|mail|email)\b"
)
_RE_PREGUNTA = re.compile(r"^(?:como|que|cual|por que|puedes explicar|explica|donde|cuando)\b")
_RE_PROGRAMAR = re.compile(r"\b(?:programa|programar|agenda|agendar|programado|programada)\b")
_RE_CORREO = re.compile(r"[^\s@<>\"',;:()]+@[^\s@<>\"',;:()]+\.[A-Za-z0-9\-]{2,}")
_RE_ASUNTO = re.compile(
    r"\b(?:asunto|con\s+asunto|titulado|sobre)\s*[:：]?\s*[\"“«']?(?P<a>[^\"”»'\n]+?)[\"”»']?"
    r"(?=\s*(?:,|\.|;|$|\s+(?:para|a|con\s+cuerpo|el|ma[nñ]ana|hoy|a\s+las|pasado)\b))",
    re.I,
)
_RE_HORA = re.compile(r"\ba\s+las\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?", re.I)
_RE_FECHA_ISO = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")

_ABRIR_MODAL: Callable[[dict[str, Any]], None] | None = None
_ULTIMO_BORRADOR: dict[str, Any] | None = None


def _norm(texto: str) -> str:
    t = unicodedata.normalize("NFD", (texto or "").casefold())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", t).strip()


def es_orden_correo(texto: str) -> bool:
    """True solo ante una orden explícita de enviar/programar un correo (no preguntas)."""
    original = (texto or "").strip()
    t = _norm(original)
    if not t or "?" in original or "¿" in original or _RE_PREGUNTA.match(t):
        return False
    return bool(_RE_ORDEN_CORREO.search(t))


def extraer_datos_correo(texto: str, *, ahora: datetime | None = None) -> dict[str, Any]:
    """Extrae datos opcionales de la frase. Solo incluye lo que realmente aparece."""
    original = (texto or "").strip()
    t = _norm(original)
    datos: dict[str, Any] = {"send_mode": "now"}

    correos = email_schema.normalizar_lista_correos(_RE_CORREO.findall(original))
    correos = [c for c in correos if email_schema.es_correo_valido(c)]
    if correos:
        datos["to"] = correos

    m = _RE_ASUNTO.search(original)
    if m:
        asunto = m.group("a").strip(" .,:;")
        if asunto and not _RE_CORREO.fullmatch(asunto):
            datos["subject"] = asunto

    if "outlook" in t:
        datos["provider"] = "outlook"
    elif "gmail" in t:
        datos["provider"] = "gmail"

    programa = bool(_RE_PROGRAMAR.search(t))
    base = email_schema.ahora_bogota(ahora)
    fecha = None
    mi = _RE_FECHA_ISO.search(original)
    if mi:
        fecha = datetime.fromisoformat(mi.group(1)).date()
    elif "pasado manana" in t:
        fecha = (base + timedelta(days=2)).date()
    elif re.search(r"\bmanana\b", t):
        fecha = (base + timedelta(days=1)).date()
    elif re.search(r"\bhoy\b", t):
        fecha = base.date()
    mh = _RE_HORA.search(original)
    if fecha is not None or mh:
        hora, minuto = 8, 0
        if mh:
            hora, minuto = int(mh.group(1)), int(mh.group(2) or 0)
            suf = (mh.group(3) or "").lower().replace(".", "")
            if suf == "pm" and hora < 12:
                hora += 12
            elif suf == "am" and hora == 12:
                hora = 0
        if 0 <= hora <= 23 and 0 <= minuto <= 59:
            dia = fecha or base.date()
            dt = datetime(dia.year, dia.month, dia.day, hora, minuto, tzinfo=base.tzinfo)
            datos["scheduled_at"] = email_schema.formatear_iso_bogota(dt)
            programa = True
    if programa:
        datos["send_mode"] = "scheduled"
    return datos


def registrar_abridor_modal(callback: Callable[[dict[str, Any]], None] | None) -> None:
    """La UI registra aquí la función que abre el modal pre-llenado (None para quitarla)."""
    global _ABRIR_MODAL
    _ABRIR_MODAL = callback


def borrador_pendiente() -> dict[str, Any] | None:
    return dict(_ULTIMO_BORRADOR) if _ULTIMO_BORRADOR else None


def interceptar_chat(texto: str) -> str | None:
    """Abre el modal pre-llenado. Nunca envía, ni revisa la Rama, ni toca la cola."""
    global _ULTIMO_BORRADOR
    if not es_orden_correo(texto):
        return None
    borrador = extraer_datos_correo(texto)
    _ULTIMO_BORRADOR = borrador
    abierto = False
    if _ABRIR_MODAL is not None:
        try:
            _ABRIR_MODAL(dict(borrador))
            abierto = True
        except Exception:
            abierto = False
    if abierto:
        return "Abrí el asistente de correo con los datos que detecté. Revísalo y confirma; no se enviará nada sin tu confirmación."
    return "Preparé el borrador de correo, pero no pude abrir el asistente en esta vista. No se envió nada."
