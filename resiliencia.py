""" Capa estandarizada de resiliencia, reintentos con backoff exponencial y timeouts explícitos.

Unifica llamadas externas (CPNU, portal Rama Judicial, red HTTP y servicios auxiliares por CLI)
evitando bloqueos silenciosos (ninguna llamada sale sin timeout explícito > 0) y diferenciando
fallos transitorios reintentables de errores definitivos.
"""

from __future__ import annotations

import errno
import http.client
import json
import math
import os
import random
import signal
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

try:
    import subprocess_compat as subprocess
except Exception:
    import subprocess


TIMEOUT_MIN_SEG = 0.05
TIMEOUT_DEFECTO_HTTP = 25.0
TIMEOUT_DEFECTO_CPNU = 25.0
TIMEOUT_DEFECTO_PORTAL = 30.0
TIMEOUT_DEFECTO_DESCARGA = 40.0
TIMEOUT_DEFECTO_PROCESO = 30.0
MAX_BYTES_DESCARGA_DEFECTO = 50 * 1024 * 1024

HTTP_ESTADOS_REINTENTABLES = frozenset({408, 425, 429, 500, 502, 503, 504})

ENV_BASE_DELAY = "GEMMA_RESILIENCIA_BASE_DELAY"
ENV_MAX_DELAY = "GEMMA_RESILIENCIA_MAX_DELAY"
ENV_MAX_INTENTOS = "GEMMA_RESILIENCIA_MAX_INTENTOS"
ENV_JITTER = "GEMMA_RESILIENCIA_JITTER"

UMBRALES_BREAKER_DEFECTO: dict[str, int] = {
    "cpnu": 2,
    "rama_portal": 3,
}
ENFRIAMIENTO_BREAKER_DEFECTO: dict[str, float] = {
    "cpnu": 150.0,
    "rama_portal": 90.0,
}


class CircuitBreakerPorFuente:
    """Disyuntor ligero y thread-safe por fuente independiente basado en time.monotonic()."""

    def __init__(
        self,
        umbrales: dict[str, int] | None = None,
        enfriamientos: dict[str, float] | None = None,
        *,
        clock_fn: Callable[[], float] = time.monotonic,
    ):
        self._lock = threading.RLock()
        self._umbrales = {
            str(k).strip().lower(): max(1, int(v))
            for k, v in {**UMBRALES_BREAKER_DEFECTO, **(umbrales or {})}.items()
        }
        self._enfriamientos = {
            str(k).strip().lower(): max(0.0, float(v))
            for k, v in {**ENFRIAMIENTO_BREAKER_DEFECTO, **(enfriamientos or {})}.items()
        }
        self._clock_fn = clock_fn
        self._fallos: dict[str, int] = {}
        self._abierto_hasta: dict[str, float] = {}

    def _norm_fuente(self, fuente: str) -> str:
        return str(fuente or "externo").strip().lower()

    def _umbral(self, f: str) -> int:
        return self._umbrales.get(f, 3)

    def _enfriamiento(self, f: str) -> float:
        return self._enfriamientos.get(f, 90.0)

    def _actualizar_si_expirado(self, f: str, ahora: float) -> float:
        hasta = self._abierto_hasta.get(f, 0.0)
        if hasta > 0.0 and ahora >= hasta:
            self._abierto_hasta.pop(f, None)
            self._fallos[f] = 0
            return 0.0
        return hasta

    def esta_abierto(self, fuente: str) -> bool:
        f = self._norm_fuente(fuente)
        with self._lock:
            ahora = float(self._clock_fn())
            hasta = self._actualizar_si_expirado(f, ahora)
            return hasta > ahora

    def segundos_restantes(self, fuente: str) -> float:
        f = self._norm_fuente(fuente)
        with self._lock:
            ahora = float(self._clock_fn())
            hasta = self._actualizar_si_expirado(f, ahora)
            return round(max(0.0, hasta - ahora), 3)

    def registrar_exito(self, fuente: str) -> None:
        f = self._norm_fuente(fuente)
        with self._lock:
            self._fallos[f] = 0
            self._abierto_hasta.pop(f, None)

    def registrar_fallo(self, fuente: str) -> bool:
        f = self._norm_fuente(fuente)
        with self._lock:
            ahora = float(self._clock_fn())
            self._actualizar_si_expirado(f, ahora)
            n = self._fallos.get(f, 0) + 1
            self._fallos[f] = n
            if n >= self._umbral(f):
                enfriamiento = self._enfriamiento(f)
                self._abierto_hasta[f] = ahora + enfriamiento
                return enfriamiento > 0.0
            return False

    def reset(self, fuente: str | None = None) -> None:
        with self._lock:
            if fuente is None:
                self._fallos.clear()
                self._abierto_hasta.clear()
            else:
                f = self._norm_fuente(fuente)
                self._fallos.pop(f, None)
                self._abierto_hasta.pop(f, None)


BREAKER_FUENTES = CircuitBreakerPorFuente()


class ErrorResiliencia(RuntimeError):
    """Error enriquecido tras fallar una operación externa con timeout o reintentos agotados."""

    def __init__(
        self,
        mensaje: str,
        *,
        servicio: str = "externo",
        operacion: str = "",
        intentos: int = 1,
        transitorio: bool = False,
        es_timeout: bool = False,
        codigo_http: int | None = None,
        causa: BaseException | None = None,
        duracion_s: float = 0.0,
    ):
        super().__init__(mensaje)
        self.servicio = str(servicio or "externo")
        self.operacion = str(operacion or "")
        self.intentos = max(1, int(intentos or 1))
        self.transitorio = bool(transitorio)
        self.es_timeout = bool(es_timeout)
        self.codigo_http = int(codigo_http) if codigo_http is not None else None
        self.causa = causa
        self.duracion_s = round(max(0.0, float(duracion_s or 0.0)), 4)

    def to_dict(self) -> dict[str, Any]:
        return {
            "servicio": self.servicio,
            "operacion": self.operacion,
            "mensaje": str(self),
            "intentos": self.intentos,
            "transitorio": self.transitorio,
            "es_timeout": self.es_timeout,
            "codigo_http": self.codigo_http,
            "causa_tipo": type(self.causa).__name__ if self.causa is not None else "",
            "causa": str(self.causa) if self.causa is not None else "",
            "duracion_s": self.duracion_s,
        }


class ErrorServicioTimeout(ErrorResiliencia, TimeoutError):
    """Timeout explícito alcanzado esperando respuesta de red o proceso externo."""

    def __init__(self, mensaje: str, **kwargs):
        kwargs["es_timeout"] = True
        kwargs.setdefault("transitorio", True)
        super().__init__(mensaje, **kwargs)


@dataclass(frozen=True)
class PoliticaResiliencia:
    """Política declarativa de reintentos, backoff exponencial y timeout obligatorio."""

    servicio: str = "externo"
    max_intentos: int = 3
    base_delay: float = 0.5
    factor_backoff: float = 2.0
    max_delay: float = 12.0
    jitter: float = 0.15
    timeout: float = TIMEOUT_DEFECTO_HTTP

    def __post_init__(self):
        if int(self.max_intentos or 0) < 1:
            raise ValueError("max_intentos debe ser >= 1")
        validar_timeout(self.timeout, defecto=None)


def validar_timeout(timeout: float | int | None, defecto: float | None = TIMEOUT_DEFECTO_HTTP) -> float:
    """Garantiza un timeout explícito positivo; rechaza <= 0, NaN/inf o None sin defecto."""
    val = defecto if timeout is None else timeout
    if val is None or isinstance(val, bool):
        raise ValueError("Se requiere un timeout explícito mayor que 0 para evitar bloqueos silenciosos.")
    try:
        t = float(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Timeout inválido: {timeout!r}") from exc
    if not (t > 0.0) or t != t or t == float("inf"):
        raise ValueError(f"El timeout debe ser finito y > 0 (recibido: {timeout!r}).")
    return max(TIMEOUT_MIN_SEG, t)


def _env_float(nombre: str, defecto: float) -> float:
    raw = os.environ.get(nombre, "").strip()
    if not raw:
        return defecto
    try:
        val = float(raw)
        return val if val >= 0.0 else defecto
    except ValueError:
        return defecto


def _env_int(nombre: str, defecto: int) -> int:
    raw = os.environ.get(nombre, "").strip()
    if not raw:
        return defecto
    try:
        val = int(raw)
        return val if val >= 1 else defecto
    except ValueError:
        return defecto


def politica_servicio(
    servicio: str = "externo",
    *,
    timeout: float | None = None,
    max_intentos: int | None = None,
    base_delay: float | None = None,
    max_delay: float | None = None,
    jitter: float | None = None,
) -> PoliticaResiliencia:
    """Construye la política estándar según el tipo de servicio externo."""
    srv = str(servicio or "externo").strip().lower()
    perfiles = {
        "cpnu": (TIMEOUT_DEFECTO_CPNU, 3, 0.5, 8.0),
        "rama_portal": (TIMEOUT_DEFECTO_PORTAL, 3, 0.6, 10.0),
        "descarga": (TIMEOUT_DEFECTO_DESCARGA, 3, 0.6, 12.0),
        "actualizacion": (TIMEOUT_DEFECTO_HTTP, 3, 0.5, 8.0),
        "proceso_auxiliar": (TIMEOUT_DEFECTO_PROCESO, 2, 0.25, 3.0),
        "http": (TIMEOUT_DEFECTO_HTTP, 3, 0.5, 8.0),
    }
    t_def, n_def, b_def, m_def = perfiles.get(srv, (TIMEOUT_DEFECTO_HTTP, 3, 0.5, 10.0))
    t_eff = validar_timeout(timeout, defecto=t_def)
    n_eff = int(max_intentos) if max_intentos is not None else _env_int(ENV_MAX_INTENTOS, n_def)
    b_eff = float(base_delay) if base_delay is not None else _env_float(ENV_BASE_DELAY, b_def)
    m_eff = float(max_delay) if max_delay is not None else _env_float(ENV_MAX_DELAY, m_def)
    j_eff = float(jitter) if jitter is not None else _env_float(ENV_JITTER, 0.15)
    return PoliticaResiliencia(
        servicio=srv,
        max_intentos=max(1, n_eff),
        base_delay=max(0.0, b_eff),
        factor_backoff=2.0,
        max_delay=max(0.0, m_eff),
        jitter=max(0.0, min(1.0, j_eff)),
        timeout=t_eff,
    )


def calcular_backoff(
    intento: int,
    *,
    base_delay: float = 0.5,
    factor_backoff: float = 2.0,
    max_delay: float = 12.0,
    jitter: float = 0.0,
    rng: Callable[[float, float], float] | None = None,
    retry_after: float | None = None,
) -> float:
    """Calcula la espera exponencial para el intento fallido `intento` (1-indexed)."""
    n = max(1, int(intento or 1))
    base = max(0.0, float(base_delay))
    factor = max(1.0, float(factor_backoff))
    tope = max(0.0, float(max_delay))
    crudo = base * (factor ** (n - 1))
    espera = min(tope, crudo) if tope > 0 else crudo
    if retry_after is not None:
        try:
            ra = float(retry_after)
            if ra > 0:
                espera = min(tope if tope > 0 else ra, max(espera, ra))
        except (TypeError, ValueError):
            pass
    jit = max(0.0, min(1.0, float(jitter or 0.0)))
    if jit > 0.0 and espera > 0.0:
        fn_rand = rng or random.uniform
        delta = espera * jit
        espera = max(0.0, espera + fn_rand(-delta, delta))
        if tope > 0:
            espera = min(tope, espera)
    return round(espera, 6)


def _extraer_retry_after(exc: BaseException) -> float | None:
    if isinstance(exc, urllib.error.HTTPError) and getattr(exc, "headers", None):
        raw = exc.headers.get("Retry-After")
        if raw:
            try:
                val = float(str(raw).strip())
                return val if (math.isfinite(val) and val >= 0) else None
            except ValueError:
                return None
    return None


def _es_timeout_exc(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, socket.timeout, subprocess.TimeoutExpired)):
        return True
    if isinstance(exc, urllib.error.URLError):
        razon = getattr(exc, "reason", None)
        if isinstance(razon, (TimeoutError, socket.timeout)):
            return True
        if "timed out" in str(razon or "").lower():
            return True
    txt = str(exc or "").lower()
    return "timed out" in txt or "timeout" in txt or "tiempo agotado" in txt


def _codigo_http_exc(exc: BaseException) -> int | None:
    if isinstance(exc, urllib.error.HTTPError):
        try:
            return int(exc.code)
        except (TypeError, ValueError):
            return None
    cod = getattr(exc, "codigo_http", None)
    if cod is not None:
        try:
            return int(cod)
        except (TypeError, ValueError):
            return None
    return None


def clasificar_error_externo(exc: BaseException) -> dict[str, Any]:
    """Clasifica una excepción externa en timeout / HTTP / red / proceso y si es reintentable."""
    if isinstance(exc, ErrorResiliencia):
        return {
            "transitorio": exc.transitorio,
            "es_timeout": exc.es_timeout,
            "codigo_http": exc.codigo_http,
            "motivo": str(exc),
        }

    es_to = _es_timeout_exc(exc)
    if es_to:
        return {
            "transitorio": True,
            "es_timeout": True,
            "codigo_http": None,
            "motivo": f"Tiempo de espera agotado: {exc}",
        }

    cod_http = _codigo_http_exc(exc)
    if cod_http is not None:
        reintentable = cod_http in HTTP_ESTADOS_REINTENTABLES
        return {
            "transitorio": reintentable,
            "es_timeout": (cod_http in (408, 504)),
            "codigo_http": cod_http,
            "motivo": f"HTTP {cod_http}: {exc}",
        }

    if isinstance(
        exc,
        (
            urllib.error.URLError,
            http.client.HTTPException,
            ConnectionError,
            ssl.SSLError,
        ),
    ):
        if isinstance(exc, ssl.SSLCertVerificationError):
            return {
                "transitorio": False,
                "es_timeout": False,
                "codigo_http": None,
                "motivo": f"Error de certificado SSL: {exc}",
            }
        return {
            "transitorio": True,
            "es_timeout": False,
            "codigo_http": None,
            "motivo": f"Fallo de red/conexión: {getattr(exc, 'reason', exc)}",
        }

    if isinstance(exc, OSError):
        err_no = getattr(exc, "errno", None)
        transitorios_os = {
            errno.ECONNRESET,
            errno.ECONNREFUSED,
            errno.ECONNABORTED,
            errno.ETIMEDOUT,
            errno.EHOSTUNREACH,
            errno.ENETUNREACH,
            errno.EPIPE,
            errno.EAGAIN,
        }
        es_trans = (err_no in transitorios_os) or any(
            p in str(exc).lower()
            for p in ("http 500", "http 502", "http 503", "http 504", "connection", "temporarily unavailable", "reset")
        )
        return {
            "transitorio": es_trans,
            "es_timeout": (err_no == errno.ETIMEDOUT),
            "codigo_http": None,
            "motivo": str(exc),
        }

    return {
        "transitorio": False,
        "es_timeout": False,
        "codigo_http": None,
        "motivo": str(exc),
    }


def es_error_transitorio(exc: BaseException) -> bool:
    """Devuelve True si la excepción representa un fallo transitorio reintentable."""
    return bool(clasificar_error_externo(exc)["transitorio"])


def _notificar_bitacora_resiliencia(nivel: str, servicio: str, operacion: str, mensaje: str, extra: dict | None = None):
    """Registra eventos de reintentos/fallos en bitacora_ejecucion sin bloquear si no aplica."""
    try:
        import bitacora_ejecucion
        bitacora_ejecucion.registrar(
            nivel=nivel,
            modulo=f"resiliencia.{servicio}",
            evento=operacion or "llamada_externa",
            mensaje=mensaje,
            contexto=extra or {},
        )
    except Exception:
        pass


def ejecutar_con_reintentos(
    fn: Callable[[], Any],
    *,
    politica: PoliticaResiliencia | None = None,
    servicio: str = "externo",
    operacion: str = "llamada_externa",
    max_intentos: int | None = None,
    base_delay: float | None = None,
    max_delay: float | None = None,
    jitter: float | None = None,
    timeout: float | None = None,
    es_reintentable: Callable[[BaseException], bool] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    on_retry: Callable[[int, BaseException, float], None] | None = None,
) -> Any:
    """Ejecuta `fn()` con reintentos acotados, backoff exponencial y clasificación limpia de fallos."""
    pol = politica or politica_servicio(
        servicio,
        timeout=timeout,
        max_intentos=max_intentos,
        base_delay=base_delay,
        max_delay=max_delay,
        jitter=jitter,
    )
    eval_reintentable = es_reintentable or es_error_transitorio
    t0 = time.monotonic()
    ultimo_exc: BaseException | None = None
    ultima_info: dict[str, Any] = {}

    for intento in range(1, pol.max_intentos + 1):
        try:
            return fn()
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            if isinstance(exc, urllib.error.HTTPError) and getattr(exc, "fp", None) is not None:
                try:
                    exc.close()
                except Exception:
                    pass
            ultimo_exc = exc
            ultima_info = clasificar_error_externo(exc)
            reintentar = bool(eval_reintentable(exc)) and (intento < pol.max_intentos)
            if not reintentar:
                break

            espera = calcular_backoff(
                intento,
                base_delay=pol.base_delay,
                factor_backoff=pol.factor_backoff,
                max_delay=pol.max_delay,
                jitter=pol.jitter,
                retry_after=_extraer_retry_after(exc),
            )
            if callable(on_retry):
                on_retry(intento, exc, espera)
            _notificar_bitacora_resiliencia(
                "WARN",
                pol.servicio,
                operacion,
                f"Intento {intento}/{pol.max_intentos} falló ({ultima_info.get('motivo', exc)}); reintento en {espera:.2f}s.",
                {"intento": intento, "max_intentos": pol.max_intentos, "espera_s": espera},
            )
            if espera > 0:
                sleep_fn(espera)

    duracion = time.monotonic() - t0
    motivo = ultima_info.get("motivo") or str(ultimo_exc or "Fallo desconocido")
    msg = f"[{pol.servicio}] {operacion} falló tras {intento} intento(s): {motivo}"
    cls_err = ErrorServicioTimeout if ultima_info.get("es_timeout") else ErrorResiliencia
    err_obj = cls_err(
        msg,
        servicio=pol.servicio,
        operacion=operacion,
        intentos=intento,
        transitorio=bool(ultima_info.get("transitorio")),
        es_timeout=bool(ultima_info.get("es_timeout")),
        codigo_http=ultima_info.get("codigo_http"),
        causa=ultimo_exc,
        duracion_s=duracion,
    )
    _notificar_bitacora_resiliencia(
        "ERROR",
        pol.servicio,
        operacion,
        msg,
        err_obj.to_dict(),
    )
    raise err_obj from ultimo_exc


class _RedirectSinDowngradeHTTPS(urllib.request.HTTPRedirectHandler):
    """Bloquea cualquier redirección que degrade https:// hacia http:// u otro esquema inseguro."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        esquema_orig = urllib.parse.urlsplit(req.full_url).scheme.lower()
        esquema_dest = urllib.parse.urlsplit(newurl).scheme.lower()
        if esquema_orig == "https" and esquema_dest != "https":
            raise ErrorResiliencia(
                f"Redirección insegura bloqueada: degradación de protocolo {esquema_orig}:// -> {esquema_dest or 'desconocido'}://.",
                servicio="http",
                operacion="http_redirect",
                transitorio=False,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener_sin_downgrade(opener: urllib.request.OpenerDirector | None):
    if opener is None:
        return urllib.request.build_opener(_RedirectSinDowngradeHTTPS())
    if isinstance(opener, urllib.request.OpenerDirector):
        nuevo = urllib.request.OpenerDirector()
        for h in opener.handlers:
            if isinstance(h, urllib.request.HTTPRedirectHandler) and not isinstance(h, _RedirectSinDowngradeHTTPS):
                continue
            nuevo.add_handler(h)
        if not any(isinstance(h, _RedirectSinDowngradeHTTPS) for h in nuevo.handlers):
            nuevo.add_handler(_RedirectSinDowngradeHTTPS())
        return nuevo
    return opener


def _leer_respuesta_con_limite(resp, max_bytes: int | None = None) -> bytes:
    if max_bytes is not None:
        tope = int(max_bytes)
        if tope <= 0:
            raise ValueError(f"max_bytes debe ser > 0 (recibido: {max_bytes!r}).")
        headers = getattr(resp, "headers", None)
        if headers is not None and hasattr(headers, "get"):
            raw_cl = headers.get("Content-Length")
            if raw_cl is not None:
                try:
                    cl_val = int(str(raw_cl).strip())
                except ValueError:
                    cl_val = None
                if cl_val is not None and cl_val > tope:
                    raise ErrorResiliencia(
                        f"La respuesta excedió el tamaño máximo permitido ({tope} bytes; Content-Length={cl_val}).",
                        servicio="http",
                        operacion="leer_respuesta",
                        transitorio=False,
                    )
    else:
        tope = None

    trozos = []
    total = 0
    while True:
        tam_lectura = 64 * 1024 if tope is None else min(64 * 1024, (tope - total) + 1)
        bloque = resp.read(tam_lectura)
        if not bloque:
            break
        total += len(bloque)
        if tope is not None and total > tope:
            raise ErrorResiliencia(
                f"La respuesta excedió el tamaño máximo permitido ({tope} bytes).",
                servicio="http",
                operacion="leer_respuesta",
                transitorio=False,
            )
        trozos.append(bloque)
    return b"".join(trozos)


def http_abrir(
    url_o_req: str | urllib.request.Request,
    *,
    headers: dict[str, str] | None = None,
    opener: urllib.request.OpenerDirector | None = None,
    timeout: float = TIMEOUT_DEFECTO_HTTP,
    servicio: str = "http",
    operacion: str = "http_open",
    politica: PoliticaResiliencia | None = None,
    max_intentos: int | None = None,
    base_delay: float | None = None,
    max_delay: float | None = None,
    jitter: float | None = None,
    bloquear_downgrade: bool = True,
    sleep_fn: Callable[[float], None] = time.sleep,
):
    """Abre una petición HTTP con timeout explícito obligatorio y reintentos con backoff."""
    t_eff = validar_timeout(timeout if politica is None else politica.timeout, defecto=None)
    pol = politica or politica_servicio(
        servicio,
        timeout=t_eff,
        max_intentos=max_intentos,
        base_delay=base_delay,
        max_delay=max_delay,
        jitter=jitter,
    )

    def _construir_req():
        if isinstance(url_o_req, urllib.request.Request):
            req = url_o_req
            for k, v in (headers or {}).items():
                req.add_header(k, v)
            return req
        cab = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) GEMMA-OS/1.0"}
        if headers:
            cab.update(headers)
        return urllib.request.Request(str(url_o_req), headers=cab)

    def _intento():
        req = _construir_req()
        esquema_inicial = urllib.parse.urlsplit(str(req.full_url)).scheme.lower()
        proteger_redirect = bloquear_downgrade or (esquema_inicial == "https")
        if bloquear_downgrade and esquema_inicial != "https":
            raise ErrorResiliencia(
                f"[{pol.servicio}] Descarga insegura bloqueada en {operacion}: se rechazó '{esquema_inicial or 'sin-esquema'}://' (se requiere https://).",
                servicio=pol.servicio,
                operacion=operacion,
                transitorio=False,
            )
        if proteger_redirect:
            op_seguro = _opener_sin_downgrade(opener)
            abrir = op_seguro.open
        else:
            abrir = opener.open if opener is not None else urllib.request.urlopen
        resp = abrir(req, timeout=pol.timeout)
        if proteger_redirect:
            url_final = ""
            if hasattr(resp, "geturl"):
                try:
                    url_final = str(resp.geturl() or "")
                except Exception:
                    url_final = ""
            if not url_final:
                url_final = str(getattr(resp, "url", "") or "")
            if url_final:
                esquema_final = urllib.parse.urlsplit(url_final).scheme.lower()
                if esquema_final and esquema_final != "https":
                    try:
                        resp.close()
                    except Exception:
                        pass
                    raise ErrorResiliencia(
                        f"[{pol.servicio}] Redirección insegura bloqueada en {operacion}: degradación https:// -> {esquema_final}://.",
                        servicio=pol.servicio,
                        operacion=operacion,
                        transitorio=False,
                    )
        status = getattr(resp, "status", None) or getattr(resp, "code", 200)
        if status and int(status) in HTTP_ESTADOS_REINTENTABLES:
            try:
                resp.close()
            except Exception:
                pass
            raise urllib.error.HTTPError(
                req.full_url, int(status), f"HTTP {status}", getattr(resp, "headers", None), None
            )
        return resp

    return ejecutar_con_reintentos(
        _intento,
        politica=pol,
        servicio=pol.servicio,
        operacion=operacion,
        sleep_fn=sleep_fn,
    )


def http_get_bytes(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    opener: urllib.request.OpenerDirector | None = None,
    timeout: float = TIMEOUT_DEFECTO_HTTP,
    servicio: str = "http",
    operacion: str = "http_get_bytes",
    politica: PoliticaResiliencia | None = None,
    max_intentos: int | None = None,
    base_delay: float | None = None,
    max_delay: float | None = None,
    jitter: float | None = None,
    max_bytes: int | None = None,
    bloquear_downgrade_https: bool = False,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> bytes:
    """Descarga bytes por HTTP/HTTPS con timeout explícito, límite max_bytes y bloqueo de downgrade HTTPS."""
    t_eff = validar_timeout(timeout if politica is None else politica.timeout, defecto=None)
    pol = politica or politica_servicio(
        servicio,
        timeout=t_eff,
        max_intentos=max_intentos,
        base_delay=base_delay,
        max_delay=max_delay,
        jitter=jitter,
    )
    if max_bytes is not None and int(max_bytes) <= 0:
        raise ValueError(f"max_bytes debe ser > 0 (recibido: {max_bytes!r}).")

    esquema_inicial = urllib.parse.urlsplit(str(url)).scheme.lower()
    if bloquear_downgrade_https and esquema_inicial != "https":
        raise ErrorResiliencia(
            f"[{pol.servicio}] Descarga insegura bloqueada en {operacion}: se rechazó '{esquema_inicial or 'sin-esquema'}://' (se requiere https://).",
            servicio=pol.servicio,
            operacion=operacion,
            transitorio=False,
        )
    proteger_redirect = bloquear_downgrade_https or (esquema_inicial == "https")

    def _intento() -> bytes:
        cab = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) GEMMA-OS/1.0"}
        if headers:
            cab.update(headers)
        if proteger_redirect:
            op_seguro = _opener_sin_downgrade(opener)
            abrir = op_seguro.open
        else:
            abrir = opener.open if opener is not None else urllib.request.urlopen
        req = urllib.request.Request(str(url), headers=cab)
        with abrir(req, timeout=pol.timeout) as resp:
            if proteger_redirect:
                url_final = ""
                if hasattr(resp, "geturl"):
                    try:
                        url_final = str(resp.geturl() or "")
                    except Exception:
                        url_final = ""
                if not url_final:
                    url_final = str(getattr(resp, "url", "") or "")
                if url_final:
                    esquema_final = urllib.parse.urlsplit(url_final).scheme.lower()
                    if esquema_final and esquema_final != "https":
                        raise ErrorResiliencia(
                            f"[{pol.servicio}] Redirección insegura bloqueada en {operacion}: degradación https:// -> {esquema_final}://.",
                            servicio=pol.servicio,
                            operacion=operacion,
                            transitorio=False,
                        )
            status = getattr(resp, "status", None) or getattr(resp, "code", 200)
            if status and int(status) in HTTP_ESTADOS_REINTENTABLES:
                raise urllib.error.HTTPError(
                    str(url), int(status), f"HTTP {status}", getattr(resp, "headers", None), None
                )
            return _leer_respuesta_con_limite(resp, max_bytes=max_bytes)

    return ejecutar_con_reintentos(
        _intento,
        politica=pol,
        servicio=pol.servicio,
        operacion=operacion,
        sleep_fn=sleep_fn,
    )


def http_get_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    opener: urllib.request.OpenerDirector | None = None,
    timeout: float = TIMEOUT_DEFECTO_CPNU,
    servicio: str = "cpnu",
    operacion: str = "http_get_json",
    politica: PoliticaResiliencia | None = None,
    max_intentos: int | None = None,
    base_delay: float | None = None,
    max_delay: float | None = None,
    jitter: float | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> Any:
    """Consulta un endpoint JSON con timeout explícito, reintentos ante fallos de red/5xx/429 y validación JSON."""
    cab = {"Accept": "application/json"}
    if headers:
        cab.update(headers)
    raw = http_get_bytes(
        url,
        headers=cab,
        opener=opener,
        timeout=timeout,
        servicio=servicio,
        operacion=operacion,
        politica=politica,
        max_intentos=max_intentos,
        base_delay=base_delay,
        max_delay=max_delay,
        jitter=jitter,
        sleep_fn=sleep_fn,
    )
    texto = raw.decode("utf-8", "replace").strip()
    if not texto:
        return {}
    try:
        return json.loads(texto)
    except json.JSONDecodeError as exc:
        raise ErrorResiliencia(
            f"[{servicio}] Respuesta JSON inválida en {operacion}: {exc}",
            servicio=servicio,
            operacion=operacion,
            intentos=1,
            transitorio=False,
            causa=exc,
        ) from exc


def _terminar_grupo_proceso(proc):
    """Termina el grupo de procesos completo (incl. QtWebEngineProcess hijos)."""
    if proc is None:
        return
    if os.name != "nt":
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGTERM)
        except OSError:
            try:
                proc.terminate()
            except OSError:
                pass
        try:
            proc.communicate(timeout=2.0)
            return
        except (subprocess.TimeoutExpired, OSError):
            pass
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
    else:
        if sys.platform == "win32":
            pid = getattr(proc, "pid", None)
            if pid:
                try:
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=5,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                except Exception:
                    try:
                        proc.kill()
                    except OSError:
                        pass
            else:
                try:
                    proc.kill()
                except OSError:
                    pass
        else:
            try:
                proc.kill()
            except OSError:
                pass
    try:
        proc.communicate(timeout=2.0)
    except Exception:
        pass


def ejecutar_proceso_auxiliar(
    cmd: list[str],
    *,
    timeout: float = TIMEOUT_DEFECTO_PROCESO,
    servicio: str = "proceso_auxiliar",
    operacion: str = "",
    max_intentos: int = 1,
    base_delay: float = 0.25,
    max_delay: float = 3.0,
    jitter: float = 0.1,
    reintentar_en_timeout: bool = False,
    codigos_reintentables: tuple[int, ...] = (),
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    capture_output: bool = True,
    text: bool = True,
    encoding: str | None = "utf-8",
    errors: str | None = "replace",
    sleep_fn: Callable[[float], None] = time.sleep,
):
    """Ejecuta un servicio auxiliar CLI en nueva sesión con timeout y killpg al vencer."""
    if not isinstance(cmd, (list, tuple)) or not cmd:
        raise ValueError("cmd debe ser una lista no vacía de argumentos.")
    t_eff = validar_timeout(timeout, defecto=None)
    op = operacion or os.path.basename(str(cmd[0]))
    pol = PoliticaResiliencia(
        servicio=servicio,
        max_intentos=max(1, int(max_intentos or 1)),
        base_delay=max(0.0, float(base_delay)),
        factor_backoff=2.0,
        max_delay=max(0.0, float(max_delay)),
        jitter=max(0.0, min(1.0, float(jitter))),
        timeout=t_eff,
    )

    class _CodigoProcesoReintentable(RuntimeError):
        pass

    def _es_reintentable_proc(exc: BaseException) -> bool:
        if isinstance(exc, _CodigoProcesoReintentable):
            return True
        if isinstance(exc, subprocess.TimeoutExpired):
            return bool(reintentar_en_timeout)
        return False

    def _intento():
        kw: dict[str, Any] = {
            "text": text,
        }
        if capture_output:
            kw["stdout"] = subprocess.PIPE
            kw["stderr"] = subprocess.PIPE
        if os.name != "nt":
            kw["start_new_session"] = True
        if cwd is not None:
            kw["cwd"] = cwd
        if env is not None:
            kw["env"] = env
        if text:
            if encoding:
                kw["encoding"] = encoding
            if errors:
                kw["errors"] = errors
        proc = subprocess.Popen(list(cmd), **kw)
        try:
            stdout, stderr = proc.communicate(timeout=pol.timeout)
        except subprocess.TimeoutExpired:
            _terminar_grupo_proceso(proc)
            raise
        res = subprocess.CompletedProcess(list(cmd), proc.returncode, stdout, stderr)
        if codigos_reintentables and res.returncode in codigos_reintentables:
            raise _CodigoProcesoReintentable(
                f"Proceso {op} terminó con código transitorio {res.returncode}"
            )
        return res

    return ejecutar_con_reintentos(
        _intento,
        politica=pol,
        servicio=servicio,
        operacion=op,
        es_reintentable=_es_reintentable_proc,
        sleep_fn=sleep_fn,
    )
