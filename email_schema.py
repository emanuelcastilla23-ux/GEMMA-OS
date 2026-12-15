"""Esquema y validador determinista de correo asistido para GEMMA-OS y avatar.

Valida:
- Proveedor de salida (`gmail` | `outlook`).
- Chips de correo electrónico en `to` (obligatorio, >= 1), `cc` y `bcc` (opcionales).
- `subject` y `body` obligatorios (no vacíos).
- Existencia real en disco de cada archivo en `attachments` y límite de peso total (20 MB).
- Modo de envío (`now` | `scheduled`) y fecha/hora estrictamente futura en ISO-8601
  normalizada a `America/Bogota` (UTC-5) cuando `send_mode == "scheduled"`.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

try:
    from zoneinfo import ZoneInfo

    TZ_BOGOTA = ZoneInfo("America/Bogota")
except Exception:  # pragma: no cover - respaldo sin base tzdata del sistema
    TZ_BOGOTA = timezone(timedelta(hours=-5), name="America/Bogota")

ZONA_HORARIA_BOGOTA = "America/Bogota"
PROVEEDORES_VALIDOS = ("gmail", "outlook")
MODOS_ENVIO_VALIDOS = ("now", "scheduled")
MAX_PESO_TOTAL_BYTES = 20 * 1024 * 1024  # 20 MB exactos

_EMAIL_BASICO_RE = re.compile(r"^[^\s@<>\"',;]+@[^\s@<>\"',;]+\.[A-Za-z0-9\-]{2,}$")
_ISO_CON_HORA_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})$"
)
_ARCHIVOS_SECRETOS = {
    "correo_cuentas.json",
    "credentials.json",
    "client_secret.json",
    "token.json",
    "oauth_tokens.json",
    "secrets.json",
}


class EmailValidationError(ValueError):
    """Error de validación del borrador/payload de correo con detalle por campo."""

    def __init__(self, errores: dict[str, str]):
        self.errores = dict(errores or {})
        resumen = "; ".join(f"{campo}: {detalle}" for campo, detalle in self.errores.items())
        super().__init__(resumen or "Datos de correo inválidos.")


@dataclass(frozen=True)
class EmailPayload:
    """Payload canónico confirmado para envío o programación en cola."""

    provider: str
    to: tuple[str, ...]
    cc: tuple[str, ...]
    bcc: tuple[str, ...]
    subject: str
    body: str
    attachments: tuple[str, ...]
    send_mode: str
    scheduled_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "to": list(self.to),
            "cc": list(self.cc),
            "bcc": list(self.bcc),
            "subject": self.subject,
            "body": self.body,
            "attachments": list(self.attachments),
            "send_mode": self.send_mode,
            "scheduled_at": self.scheduled_at,
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)


def ahora_bogota(referencia: datetime | None = None) -> datetime:
    """Devuelve la fecha/hora actual (o `referencia`) con zona horaria `America/Bogota`."""
    if referencia is None:
        return datetime.now(TZ_BOGOTA)
    if not isinstance(referencia, datetime):
        raise TypeError("La referencia temporal debe ser una instancia de datetime.")
    if referencia.tzinfo is None:
        return referencia.replace(tzinfo=TZ_BOGOTA)
    return referencia.astimezone(TZ_BOGOTA)


def formatear_iso_bogota(dt: datetime) -> str:
    """Formatea un datetime en ISO-8601 con offset de `America/Bogota` (segundos exactos)."""
    en_bogota = ahora_bogota(dt).replace(microsecond=0)
    return en_bogota.isoformat()


def formatear_bytes(num_bytes: int) -> str:
    """Formatea bytes en KB o MB legibles para la interfaz."""
    total = max(0, int(num_bytes or 0))
    if total < 1024 * 1024:
        return f"{total / 1024:.0f} KB"
    return f"{total / (1024 * 1024):.2f} MB"


def es_correo_valido(correo: Any) -> bool:
    """Valida estrictamente un chip individual de correo electrónico."""
    if not isinstance(correo, str):
        return False
    limpio = correo.strip()
    if not limpio or len(limpio) > 254:
        return False
    if ".." in limpio or not _EMAIL_BASICO_RE.match(limpio):
        return False
    local, _, dominio = limpio.partition("@")
    if not local or len(local) > 64 or local.startswith(".") or local.endswith("."):
        return False
    if not dominio or dominio.startswith(".") or dominio.endswith("."):
        return False
    etiquetas = dominio.split(".")
    if len(etiquetas) < 2:
        return False
    for etq in etiquetas:
        if not etq or etq.startswith("-") or etq.endswith("-"):
            return False
    tld = etiquetas[-1]
    if len(tld) < 2 or tld.isdigit():
        return False
    return True


def normalizar_lista_correos(valor: Any) -> list[str]:
    """Convierte cadena o secuencia de chips en lista deduplicada conservando inválidos para reporte."""
    if valor is None:
        return []
    fragmentos: list[str] = []
    if isinstance(valor, str):
        partes = [p.strip() for p in re.split(r"[,;\s]+", valor.strip()) if p.strip()]
        fragmentos.extend(partes)
    elif isinstance(valor, (list, tuple, set)):
        for item in valor:
            if item is None:
                continue
            if not isinstance(item, str):
                fragmentos.append(str(item).strip())
                continue
            texto = item.strip()
            if not texto:
                continue
            if "," in texto or ";" in texto:
                sub = [p.strip() for p in re.split(r"[,;]+", texto) if p.strip()]
                fragmentos.extend(sub)
            else:
                fragmentos.append(texto)
    else:
        raise TypeError("La lista de correos debe ser una lista o cadena de texto.")

    resultado: list[str] = []
    vistos: set[str] = set()
    for correo in fragmentos:
        clave = correo.casefold()
        if clave in vistos:
            continue
        vistos.add(clave)
        resultado.append(correo)
    return resultado


def parsear_fecha_programada_bogota(
    valor: str | datetime | None,
    *,
    ahora: datetime | None = None,
    exigir_futura: bool = True,
) -> datetime:
    """Parsea una fecha/hora ISO-8601, la normaliza a `America/Bogota` y verifica que sea futura."""
    if valor is None or (isinstance(valor, str) and not valor.strip()):
        raise ValueError("Selecciona una fecha y hora válidas para programar el envío.")

    if isinstance(valor, datetime):
        dt_raw = valor
    elif isinstance(valor, str):
        txt = valor.strip()
        if not _ISO_CON_HORA_RE.match(txt):
            raise ValueError(
                "La fecha programada debe estar en formato ISO-8601 con fecha y hora (ej. 2026-12-16T08:00:00-05:00)."
            )
        normalizado = txt.replace(" ", "T")
        if normalizado.endswith(("Z", "z")):
            normalizado = normalizado[:-1] + "+00:00"
        try:
            dt_raw = datetime.fromisoformat(normalizado)
        except ValueError as exc:
            raise ValueError("La fecha u hora programada no es una fecha calendario válida.") from exc
    else:
        raise ValueError("Formato de fecha programada no soportado.")

    if dt_raw.tzinfo is None or dt_raw.utcoffset() is None:
        raise ValueError("La fecha programada debe incluir una zona horaria explícita.")
    dt_bogota = ahora_bogota(dt_raw).replace(microsecond=0)
    if exigir_futura:
        ref = ahora_bogota(ahora)
        if dt_bogota <= ref:
            raise ValueError("La fecha y hora programada debe ser estrictamente futura.")
    return dt_bogota


def calcular_atajo_programacion(preset: str, *, ahora: datetime | None = None) -> str:
    """Calcula un atajo rápido (`1h`, `tomorrow8`, `nextMonday8`) en `America/Bogota`."""
    base = ahora_bogota(ahora).replace(second=0, microsecond=0)
    clave = str(preset or "").strip()
    if clave == "1h":
        objetivo = base + timedelta(hours=1)
    elif clave == "tomorrow8":
        objetivo = (base + timedelta(days=1)).replace(hour=8, minute=0, second=0, microsecond=0)
    elif clave == "nextMonday8":
        dias_hasta_lunes = (7 - base.weekday()) % 7
        if dias_hasta_lunes == 0:
            dias_hasta_lunes = 7
        objetivo = (base + timedelta(days=dias_hasta_lunes)).replace(
            hour=8, minute=0, second=0, microsecond=0
        )
    else:
        raise ValueError(f"Atajo de programación desconocido: {preset!r}")
    return formatear_iso_bogota(objetivo)


def _extraer_ruta_adjunto(item: Any) -> str:
    if isinstance(item, Path):
        return str(item).strip()
    if isinstance(item, str):
        return item.strip()
    if isinstance(item, dict):
        ruta = item.get("path") if item.get("path") is not None else item.get("ruta")
        return str(ruta or "").strip()
    return ""


def validar_adjuntos(
    adjuntos: Any,
    *,
    max_total_bytes: int = MAX_PESO_TOTAL_BYTES,
    exigir_existencia: bool = True,
) -> dict[str, Any]:
    """Valida existencia de archivos adjuntos y suma de tamaño frente al tope de 20 MB."""
    if adjuntos is None:
        lista_cruda: list[Any] = []
    elif isinstance(adjuntos, (list, tuple)):
        lista_cruda = list(adjuntos)
    else:
        return {
            "ok": False,
            "error": "El campo de adjuntos debe ser una lista de rutas de archivo.",
            "rutas": [],
            "detalle": [],
            "total_bytes": 0,
        }

    rutas_limpias: list[str] = []
    detalle: list[dict[str, Any]] = []
    faltantes: list[str] = []
    vistos: set[str] = set()
    total_bytes = 0

    for item in lista_cruda:
        ruta_raw = _extraer_ruta_adjunto(item)
        if not ruta_raw:
            faltantes.append("(ruta vacía)")
            continue
        ruta_abs = os.path.abspath(os.path.expanduser(ruta_raw))
        if ruta_abs in vistos:
            continue
        vistos.add(ruta_abs)

        nombre = os.path.basename(ruta_abs).casefold()
        if (
            nombre in _ARCHIVOS_SECRETOS
            or nombre == ".env"
            or nombre.startswith(".env.")
            or nombre.endswith((".pem", ".key"))
        ):
            return {
                "ok": False,
                "error": "No se permite adjuntar archivos de credenciales o secretos.",
                "rutas": rutas_limpias,
                "detalle": detalle,
                "total_bytes": total_bytes,
            }
        if os.path.islink(ruta_abs):
            return {
                "ok": False,
                "error": "No se permiten enlaces simbólicos como adjuntos.",
                "rutas": rutas_limpias,
                "detalle": detalle,
                "total_bytes": total_bytes,
            }
        if os.path.isfile(ruta_abs):
            modo = os.stat(ruta_abs, follow_symlinks=False).st_mode
            if not modo & 0o444 or not os.access(ruta_abs, os.R_OK):
                return {
                    "ok": False,
                    "error": "No se puede leer uno de los archivos adjuntos.",
                    "rutas": rutas_limpias,
                    "detalle": detalle,
                    "total_bytes": total_bytes,
                }
            tam = int(os.path.getsize(ruta_abs))
        elif os.path.isdir(ruta_abs):
            return {
                "ok": False,
                "error": "Los adjuntos deben ser archivos, no directorios.",
                "rutas": rutas_limpias,
                "detalle": detalle,
                "total_bytes": total_bytes,
            }
        elif exigir_existencia:
            faltantes.append(os.path.basename(ruta_abs) or ruta_raw)
            continue
        else:
            tam = int(item.get("size", 0) or 0) if isinstance(item, dict) else 0

        total_bytes += tam
        rutas_limpias.append(ruta_abs)
        detalle.append(
            {
                "path": ruta_abs,
                "name": os.path.basename(ruta_abs),
                "size": tam,
            }
        )

    if faltantes:
        return {
            "ok": False,
            "error": f"No se encontraron los archivos adjuntos: {', '.join(faltantes[:5])}.",
            "rutas": rutas_limpias,
            "detalle": detalle,
            "total_bytes": total_bytes,
        }

    if total_bytes > int(max_total_bytes):
        limite_mb = int(max_total_bytes) / (1024 * 1024)
        actual_mb = total_bytes / (1024 * 1024)
        return {
            "ok": False,
            "error": (
                f"El peso total de adjuntos ({actual_mb:.2f} MB) supera el límite seguro de {limite_mb:.0f} MB."
            ),
            "rutas": rutas_limpias,
            "detalle": detalle,
            "total_bytes": total_bytes,
        }

    return {
        "ok": True,
        "error": "",
        "rutas": rutas_limpias,
        "detalle": detalle,
        "total_bytes": total_bytes,
    }


def _tiene_salto_linea(valor: Any) -> bool:
    if isinstance(valor, str):
        return "\r" in valor or "\n" in valor
    if isinstance(valor, (list, tuple, set)):
        return any(isinstance(item, str) and ("\r" in item or "\n" in item) for item in valor)
    return False


def validar_borrador_correo(
    datos: dict[str, Any] | None,
    *,
    ahora: datetime | None = None,
    exigir_existencia_adjuntos: bool = True,
    max_total_bytes: int = MAX_PESO_TOTAL_BYTES,
) -> dict[str, Any]:
    """Valida todos los campos del formulario/payload de correo asistido sin lanzar excepción."""
    if not isinstance(datos, dict):
        return {
            "ok": False,
            "errores": {"payload": "Los datos del correo deben enviarse como un objeto JSON válido."},
            "payload": None,
            "total_bytes": 0,
            "max_bytes": int(max_total_bytes),
            "adjuntos_detalle": [],
        }

    errores: dict[str, str] = {}

    # 1. Proveedor
    proveedor = str(datos.get("provider") or "").strip().lower()
    if proveedor not in PROVEEDORES_VALIDOS:
        errores["provider"] = "Selecciona un proveedor válido ('gmail' u 'outlook')."

    # 2. Destinatarios Para / CC / CCO
    try:
        raw_to = datos.get("to")
        if _tiene_salto_linea(raw_to):
            raise TypeError("No se permiten saltos de línea en destinatarios.")
        lista_to = normalizar_lista_correos(raw_to)
    except TypeError as exc:
        lista_to = []
        errores["to"] = str(exc)

    if "to" not in errores:
        if not lista_to:
            errores["to"] = "Agrega al menos un correo destinatario en 'Para'."
        else:
            invalidos_to = [c for c in lista_to if not es_correo_valido(c)]
            if invalidos_to:
                errores["to"] = (
                    f"Hay correos con formato inválido en 'Para': {', '.join(invalidos_to[:4])}."
                )

    lista_cc: list[str] = []
    for campo_orig, etiqueta, destino in (
        ("cc", "CC", "cc"),
        ("bcc", "CCO", "bcc"),
    ):
        try:
            raw = datos.get(campo_orig)
            if _tiene_salto_linea(raw):
                raise TypeError("No se permiten saltos de línea en destinatarios.")
            chips = normalizar_lista_correos(raw)
        except TypeError as exc:
            errores[destino] = str(exc)
            chips = []
        else:
            inv = [c for c in chips if not es_correo_valido(c)]
            if inv:
                errores[destino] = (
                    f"Hay correos con formato inválido en '{etiqueta}': {', '.join(inv[:4])}."
                )
        if destino == "cc":
            lista_cc = chips
        else:
            lista_bcc = chips

    # 3. Asunto y cuerpo no vacíos
    asunto_raw = str(datos.get("subject") if datos.get("subject") is not None else "")
    asunto = asunto_raw.strip()
    if "\r" in asunto_raw or "\n" in asunto_raw:
        errores["subject"] = "No se permiten saltos de línea en el asunto."
    if not asunto:
        errores["subject"] = "El asunto es obligatorio."

    cuerpo = str(datos.get("body") if datos.get("body") is not None else "").strip()
    if not cuerpo:
        errores["body"] = "El cuerpo del mensaje no puede estar vacío."

    # 4. Adjuntos y peso máximo (20 MB)
    info_adj = validar_adjuntos(
        datos.get("attachments"),
        max_total_bytes=max_total_bytes,
        exigir_existencia=exigir_existencia_adjuntos,
    )
    if not info_adj["ok"]:
        errores["attachments"] = info_adj["error"]

    # 5. Modo de envío y fecha/hora futura en America/Bogota
    modo_envio = str(datos.get("send_mode") or "").strip().lower()
    scheduled_iso: str | None = None
    if modo_envio not in MODOS_ENVIO_VALIDOS:
        errores["send_mode"] = "El modo de envío debe ser 'now' o 'scheduled'."
    elif modo_envio == "scheduled":
        raw_sched = datos.get("scheduled_at")
        if not raw_sched and datos.get("schedule_date") and datos.get("schedule_time"):
            raw_sched = f"{str(datos['schedule_date']).strip()}T{str(datos['schedule_time']).strip()}:00-05:00"
        try:
            dt_prog = parsear_fecha_programada_bogota(raw_sched, ahora=ahora, exigir_futura=True)
            scheduled_iso = formatear_iso_bogota(dt_prog)
        except ValueError as exc:
            errores["scheduled_at"] = str(exc)

    if errores:
        return {
            "ok": False,
            "errores": errores,
            "payload": None,
            "total_bytes": info_adj["total_bytes"],
            "max_bytes": int(max_total_bytes),
            "adjuntos_detalle": info_adj["detalle"],
        }
    payload_obj = EmailPayload(
        provider=proveedor,
        to=tuple(lista_to),
        cc=tuple(lista_cc),
        bcc=tuple(lista_bcc),
        subject=asunto,
        body=cuerpo,
        attachments=tuple(info_adj["rutas"]),
        send_mode=modo_envio,
        scheduled_at=scheduled_iso if modo_envio == "scheduled" else None,
    )
    return {
        "ok": True,
        "errores": {},
        "payload": payload_obj.to_dict(),
        "payload_obj": payload_obj,
        "total_bytes": info_adj["total_bytes"],
        "max_bytes": int(max_total_bytes),
        "adjuntos_detalle": info_adj["detalle"],
    }


def construir_payload_correo(
    datos: dict[str, Any],
    *,
    ahora: datetime | None = None,
    max_total_bytes: int = MAX_PESO_TOTAL_BYTES,
) -> EmailPayload:
    """Construye un `EmailPayload` validado o lanza `EmailValidationError` con los errores por campo."""
    res = validar_borrador_correo(
        datos,
        ahora=ahora,
        exigir_existencia_adjuntos=True,
        max_total_bytes=max_total_bytes,
    )
    if not res["ok"]:
        raise EmailValidationError(res["errores"])
    return res["payload_obj"]
