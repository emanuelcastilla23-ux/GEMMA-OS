"""Bitácora unificada de ejecución para GEMMA-OS y avatar.

Provee registro estructurado JSONL con:
- Niveles estrictos claros (`INFO`, `WARN`, `ERROR`).
- Escritura atómica/segura ante concurrencia multihilo y multiproceso (`RLock` + `plataforma.bloquear` + `mkstemp` + `fsync` + `os.replace`).
- Rotación básica por tamaño máximo (`max_bytes`) y retención de respaldos (`max_archivos`).
- Sanitización obligatoria que redacta secretos (API keys, Bearer tokens, claves, cabeceras) y elimina bloques/fugas de prompts internos jamás volcándolos al disco.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
import threading
from datetime import datetime, timezone
from typing import Any

import plataforma

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_DEFECTO = os.path.join(BASE, "runtime", "bitacora_ejecucion.jsonl")
ENV_BITACORA_RUTA = "GEMMA_BITACORA_EJECUCION"
ENV_BITACORA_MAX_BYTES = "GEMMA_BITACORA_MAX_BYTES"
ENV_BITACORA_MAX_ARCHIVOS = "GEMMA_BITACORA_MAX_ARCHIVOS"

MAX_BYTES_DEFECTO = 512 * 1024
MAX_ARCHIVOS_DEFECTO = 3
MAX_CHARS_MENSAJE = 1600
MAX_CHARS_CAMPO_CTX = 800

NIVELES_VALIDOS = ("INFO", "WARN", "ERROR")
_ALIAS_NIVELES = {
    "INFO": "INFO",
    "INFORMATION": "INFO",
    "DEBUG": "INFO",
    "OK": "INFO",
    "WARN": "WARN",
    "WARNING": "WARN",
    "AVISO": "WARN",
    "ALERTA": "WARN",
    "ERROR": "ERROR",
    "ERR": "ERROR",
    "CRITICAL": "ERROR",
    "FATAL": "ERROR",
}

_LOCK_MEMORIA = threading.RLock()

# Claves sensibles en diccionarios de contexto que siempre se redactan
_CLAVES_SECRETAS_RE = re.compile(
    r"(?:api[_-]?key|secret|token|password|passwd|pwd|clave|authorization|x-api-key|bearer|cookie|session|credential|private[_-]?key)",
    re.I,
)

#Claves que indican prompts internos / instrucciones de sistema que jamás deben volcarse
_CLAVES_PROMPT_INTERNO_RE = re.compile(
    r"(?:system[_-]?prompt|prompt[_-]?interno|prompt[_-]?sistema|instrucciones[_-]?internas|raw[_-]?prompt|full[_-]?prompt)",
    re.I,
)

# Patrones de secretos en texto libre
_PATRONES_SECRETOS = (
    (re.compile(r"\bBearer\s+[A-Za-z0-9._\-+/=]{8,}\b", re.I), "Bearer [SECRETO_REDACTADO]"),
    (re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{8,}\b"), "[SECRETO_REDACTADO]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}\b"), "[SECRETO_REDACTADO]"),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b"), "[SECRETO_REDACTADO]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}\b"), "[SECRETO_REDACTADO]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}\b"), "[SECRETO_REDACTADO]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"), "[SECRETO_REDACTADO]"),
    (
        re.compile(
            r"(?i)\b(ANTHROPIC_API_KEY|OPENAI_API_KEY|GEMINI_API_KEY|GOOGLE_API_KEY|GITHUB_TOKEN|DISCORD_TOKEN|API_KEY|SECRET_KEY|ACCESS_TOKEN|PASSWORD|CLAVE_WEB|WEB_CLAVE|x-api-key|Authorization)\s*([:=])\s*(['\"]?)[^\s'\",;]{4,}\3"
        ),
        r"\1\2[SECRETO_REDACTADO]",
    ),
    # R4B: credenciales de correo (OAuth2 Gmail/Outlook) en texto libre
    (
        re.compile(
            r"(?i)\b(access_token|refresh_token|id_token|client_secret|code_verifier)\s*([:=])\s*(['\"]?)[^\s'\",;}]{4,}\3"
        ),
        r"\1\2[SECRETO_REDACTADO]",
    ),
    (re.compile(r"\bya29\.[A-Za-z0-9_\-\.]{12,}"), "[SECRETO_REDACTADO]"),
    (
        re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
        "[SECRETO_REDACTADO]",
    ),
    (
        re.compile(r"(?i)(https?://[^/\s:@]+:)([^@\s/]+)(@)"),
        r"\1[SECRETO_REDACTADO]\3",
    ),
)

# Bloques e instrucciones internas del prompt que jamás deben escribirse en bitácora
_PATRONES_PROMPT_INTERNO = (
    re.compile(r"(?:```(?:xml|json)?\s*)?<gemma_actions>.*?</gemma_actions>(?:\s*```)?", re.S | re.I),
    re.compile(r"<gemma_actions>.*$", re.S | re.I),
    re.compile(r"</gemma_actions>", re.I),
    re.compile(r"\[ACCIONES INTERNAS DEL EXPEDIENTE\].*?(?=\n\n|\Z)", re.S | re.I),
    re.compile(r"\[AUTOCONOCIMIENTO DEL SISTEMA\].*?\[FIN AUTOCONOCIMIENTO[^\]]*\]", re.S | re.I),
    re.compile(r"\[CONOCIMIENTO INTEGRAL Y APRENDIZAJE ACUMULADO\].*?\[FIN CONOCIMIENTO INTEGRAL\]", re.S | re.I),
    re.compile(r"\[Comprensi[oó]n integral:[^\]]*\]", re.S | re.I),
    re.compile(r"\[Contexto:\s*conversaci[oó]n reciente\.[^\]]*\].*?\[Mensaje actual\]", re.S | re.I),
    re.compile(r"\[Recuerdos recuperados de la memoria local[^\]]*\].*?\[Fin de recuerdos\]", re.S | re.I),
    re.compile(r"<system[-_]prompt>.*?</system[-_]prompt>", re.S | re.I),
    re.compile(r"Instrucci[oó]n estricta:\s*NO abras navegadores[^\n]*", re.I),
)

_FRASES_PROMPT_INTERNO = (
    "al final agrega un solo bloque exacto",
    "carpetas validas providencias memoriales correos otros",
    "todas las acciones aplican al proceso activo salvo que anadas",
    "emite acciones unicamente por lo que pide el usuario en este mensaje",
    "no existen acciones de borrado el usuario revisa todo resultado juridico",
    "reglas json valido sin comentarios no inventes fechas",
)


def normalizar_nivel(nivel: str | None) -> str:
    """Normaliza cualquier etiqueta de severidad a `INFO`, `WARN` o `ERROR`."""
    clave = str(nivel or "INFO").strip().upper()
    if clave in _ALIAS_NIVELES:
        return _ALIAS_NIVELES[clave]
    raise ValueError(f"Nivel de bitácora inválido: {nivel!r}. Niveles soportados: {NIVELES_VALIDOS}")


def resolver_ruta(ruta: str | None = None) -> str:
    return os.path.abspath(str(ruta or os.environ.get(ENV_BITACORA_RUTA) or RUTA_DEFECTO))


def _limite_bytes(max_bytes: int | None = None) -> int:
    if max_bytes is not None:
        return max(512, int(max_bytes))
    raw = os.environ.get(ENV_BITACORA_MAX_BYTES, "").strip()
    if raw:
        try:
            return max(512, int(raw))
        except ValueError:
            pass
    return MAX_BYTES_DEFECTO


def _limite_archivos(max_archivos: int | None = None) -> int:
    if max_archivos is not None:
        return max(1, int(max_archivos))
    raw = os.environ.get(ENV_BITACORA_MAX_ARCHIVOS, "").strip()
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    return MAX_ARCHIVOS_DEFECTO


def sanitizar_texto(texto: Any, max_chars: int = MAX_CHARS_MENSAJE) -> str:
    """Elimina secretos, tokens y bloques de prompts internos antes de persistir."""
    s = str(texto if texto is not None else "")
    if not s:
        return ""

    for rx in _PATRONES_PROMPT_INTERNO:
        s = rx.sub("[PROMPT_INTERNO_OMITIDO]", s)

    lineas_limpias = []
    for ln in s.splitlines():
        ln_low = ln.lower()
        if any(fr in ln_low for fr in _FRASES_PROMPT_INTERNO):
            continue
        lineas_limpias.append(ln)
    s = "\n".join(lineas_limpias)

    for rx, reemplazo in _PATRONES_SECRETOS:
        s = rx.sub(reemplazo, s)

    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if max_chars and len(s) > max_chars:
        s = s[:max_chars] + "...[truncado]"
    return s


def sanitizar_estructura(valor: Any, _profundidad: int = 0) -> Any:
    """Sanitiza recursivamente diccionarios/listas redactando claves secretas y prompts."""
    if _profundidad > 5:
        return "[estructura_truncada]"
    if valor is None or isinstance(valor, (bool, int, float)):
        return valor
    if isinstance(valor, str):
        return sanitizar_texto(valor, max_chars=MAX_CHARS_CAMPO_CTX)
    if isinstance(valor, dict):
        out: dict[str, Any] = {}
        for k, v in list(valor.items())[:50]:
            k_str = str(k)
            if _CLAVES_SECRETAS_RE.search(k_str):
                out[k_str] = "[SECRETO_REDACTADO]"
            elif _CLAVES_PROMPT_INTERNO_RE.search(k_str):
                out[k_str] = "[PROMPT_INTERNO_OMITIDO]"
            else:
                out[k_str] = sanitizar_estructura(v, _profundidad + 1)
        return out
    if isinstance(valor, (list, tuple, set)):
        return [sanitizar_estructura(x, _profundidad + 1) for x in list(valor)[:50]]
    return sanitizar_texto(str(valor), max_chars=MAX_CHARS_CAMPO_CTX)


@contextlib.contextmanager
def bloqueo_bitacora(ruta_objetivo: str):
    """Bloqueo exclusivo entre hilos y procesos para cualquier archivo de bitácora."""
    objetivo = os.path.abspath(ruta_objetivo)
    carpeta = os.path.dirname(objetivo) or "."
    os.makedirs(carpeta, exist_ok=True)
    ruta_lock = objetivo + ".lock"
    with _LOCK_MEMORIA:
        with open(ruta_lock, "a+", encoding="utf-8") as f_lock:
            plataforma.bloquear(f_lock)
            try:
                yield objetivo
            finally:
                plataforma.desbloquear(f_lock)


def escribir_bytes_atomico(ruta_objetivo: str, datos: bytes) -> None:
    """Escribe bytes en un archivo temporal único del mismo directorio, hace fsync y reemplaza atómicamente."""
    objetivo = os.path.abspath(ruta_objetivo)
    carpeta = os.path.dirname(objetivo) or "."
    os.makedirs(carpeta, exist_ok=True)
    pref = f".{os.path.basename(objetivo)}_"
    fd, tmp = tempfile.mkstemp(prefix=pref, suffix=".tmp", dir=carpeta)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(datos)
            f.flush()
            os.fsync(f.fileno())
        plataforma.reemplazar_atomico(tmp, objetivo)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise


def _rotar_bajo_bloqueo(objetivo: str, max_archivos: int) -> None:
    """Rota `objetivo` -> `objetivo.1` -> ... -> `objetivo.<max_archivos>` bajo bloqueo activo."""
    mas_viejo = f"{objetivo}.{max_archivos}"
    if os.path.exists(mas_viejo):
        try:
            os.remove(mas_viejo)
        except OSError:
            pass
    for idx in range(max_archivos - 1, 0, -1):
        src = f"{objetivo}.{idx}"
        dst = f"{objetivo}.{idx + 1}"
        if os.path.exists(src):
            plataforma.reemplazar_atomico(src, dst)
    if os.path.exists(objetivo):
        plataforma.reemplazar_atomico(objetivo, f"{objetivo}.1")


def registrar(
    nivel: str,
    modulo: str,
    mensaje: str,
    *,
    evento: str = "ejecucion",
    contexto: dict[str, Any] | None = None,
    ruta: str | None = None,
    max_bytes: int | None = None,
    max_archivos: int | None = None,
) -> dict[str, Any]:
    """Registra una entrada estructurada en la bitácora con escritura atómica, rotación y redacción."""
    niv = normalizar_nivel(nivel)
    objetivo = resolver_ruta(ruta)
    lim_bytes = _limite_bytes(max_bytes)
    lim_arch = _limite_archivos(max_archivos)

    entrada = {
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "nivel": niv,
        "modulo": sanitizar_texto(modulo or "general", max_chars=80) or "general",
        "evento": sanitizar_texto(evento or "ejecucion", max_chars=80) or "ejecucion",
        "pid": os.getpid(),
        "mensaje": sanitizar_texto(mensaje, max_chars=MAX_CHARS_MENSAJE),
    }
    if contexto:
        ctx_limpio = sanitizar_estructura(contexto)
        if isinstance(ctx_limpio, dict) and ctx_limpio:
            entrada["contexto"] = ctx_limpio

    linea_bytes = (json.dumps(entrada, ensure_ascii=False) + "\n").encode("utf-8")

    with bloqueo_bitacora(objetivo) as dest:
        existente = b""
        if os.path.isfile(dest):
            try:
                with open(dest, "rb") as f_prev:
                    existente = f_prev.read()
            except OSError:
                existente = b""

        if existente and (len(existente) + len(linea_bytes) > lim_bytes):
            _rotar_bajo_bloqueo(dest, lim_arch)
            existente = b""

        escribir_bytes_atomico(dest, existente + linea_bytes)

    return entrada


def info(modulo: str, mensaje: str, *, evento: str = "info", contexto: dict[str, Any] | None = None, ruta: str | None = None) -> dict[str, Any]:
    return registrar("INFO", modulo, mensaje, evento=evento, contexto=contexto, ruta=ruta)


def warn(modulo: str, mensaje: str, *, evento: str = "alerta", contexto: dict[str, Any] | None = None, ruta: str | None = None) -> dict[str, Any]:
    return registrar("WARN", modulo, mensaje, evento=evento, contexto=contexto, ruta=ruta)


def error(modulo: str, mensaje: str, *, evento: str = "error", contexto: dict[str, Any] | None = None, ruta: str | None = None) -> dict[str, Any]:
    return registrar("ERROR", modulo, mensaje, evento=evento, contexto=contexto, ruta=ruta)


def leer_entradas(
    *,
    ruta: str | None = None,
    nivel: str | None = None,
    modulo: str | None = None,
    limite: int | None = None,
    incluir_rotados: bool = False,
) -> list[dict[str, Any]]:
    """Lee entradas JSONL de la bitácora de forma segura bajo bloqueo."""
    objetivo = resolver_ruta(ruta)
    niv_filtro = normalizar_nivel(nivel) if nivel else None
    mod_filtro = str(modulo or "").strip().lower()

    archivos: list[str] = []
    with bloqueo_bitacora(objetivo) as dest:
        if incluir_rotados:
            lim_arch = _limite_archivos()
            for idx in range(lim_arch, 0, -1):
                cand = f"{dest}.{idx}"
                if os.path.isfile(cand):
                    archivos.append(cand)
        if os.path.isfile(dest):
            archivos.append(dest)

        entradas: list[dict[str, Any]] = []
        for arch in archivos:
            try:
                with open(arch, encoding="utf-8", errors="replace") as f:
                    for ln in f:
                        ln = ln.strip()
                        if not ln:
                            continue
                        try:
                            item = json.loads(ln)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(item, dict):
                            continue
                        if niv_filtro and item.get("nivel") != niv_filtro:
                            continue
                        if mod_filtro and str(item.get("modulo", "")).lower() != mod_filtro:
                            continue
                        entradas.append(item)
            except OSError:
                continue

    if limite is not None and limite >= 0:
        return entradas[-int(limite):] if limite > 0 else []
    return entradas
