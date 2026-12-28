"""Persistencia JSON segura: lock multiproceso sobre .lock, escritura atómica con fsync y respaldo anti-corrupción."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import shutil
import tempfile
import threading
import time
from datetime import datetime
from typing import Any, Callable, Tuple

import plataforma

_log = logging.getLogger(__name__)
_MAPA_LOCKS_GUARD = threading.Lock()
_MAPA_LOCKS: dict[str, threading.RLock] = {}
_LOCAL = threading.local()


def _lock_hilo(ruta_abs: str) -> threading.RLock:
    with _MAPA_LOCKS_GUARD:
        lock = _MAPA_LOCKS.get(ruta_abs)
        if lock is None:
            lock = threading.RLock()
            _MAPA_LOCKS[ruta_abs] = lock
        return lock


def _profundidad_actual() -> dict[str, int]:
    mapa = getattr(_LOCAL, "profundidad", None)
    if mapa is None:
        mapa = {}
        _LOCAL.profundidad = mapa
    return mapa


@contextlib.contextmanager
def bloqueo_json(ruta: str | os.PathLike[str]):
    """Bloqueo exclusivo (hilos + procesos) sobre el archivo hermano <ruta>.lock.

    Nunca bloquea el JSON reemplazado por os.replace para evitar carreras de inodos.
    Reentrante dentro del mismo hilo para la misma ruta.
    """
    objetivo = os.path.abspath(str(ruta))
    carpeta = os.path.dirname(objetivo) or "."
    os.makedirs(carpeta, exist_ok=True)
    ruta_lock = objetivo + ".lock"
    hlock = _lock_hilo(objetivo)
    prof = _profundidad_actual()

    with hlock:
        actual = prof.get(objetivo, 0)
        if actual > 0:
            prof[objetivo] = actual + 1
            try:
                yield objetivo
            finally:
                prof[objetivo] = actual
            return

        with open(ruta_lock, "a+", encoding="utf-8") as f_lock:
            plataforma.bloquear(f_lock)
            prof[objetivo] = 1
            try:
                yield objetivo
            finally:
                prof.pop(objetivo, None)
                plataforma.desbloquear(f_lock)


def _podar_respaldos_corruptos(objetivo: str, max_respaldos: int = 5) -> None:
    """Conserva como máximo los `max_respaldos` archivos .corrupt.*.bak más recientes."""
    if max_respaldos < 1:
        return
    try:
        carpeta = os.path.dirname(objetivo) or "."
        prefijo = f"{os.path.basename(objetivo)}.corrupt."
        candidatos = []
        for nombre in os.listdir(carpeta):
            if not (nombre.startswith(prefijo) and nombre.endswith(".bak")):
                continue
            ruta = os.path.join(carpeta, nombre)
            if not os.path.isfile(ruta):
                continue
            try:
                mtime = os.path.getmtime(ruta)
            except OSError:
                mtime = 0.0
            candidatos.append((mtime, nombre, ruta))
        candidatos.sort(key=lambda it: (it[0], it[1]), reverse=True)
        for _, _, ruta_vieja in candidatos[max_respaldos:]:
            try:
                os.remove(ruta_vieja)
            except OSError:
                pass
    except OSError:
        pass


def _respaldar_archivo_corrupto(objetivo: str) -> str:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    destino = f"{objetivo}.corrupt.{ts}.bak"
    contador = 1
    while os.path.exists(destino):
        destino = f"{objetivo}.corrupt.{ts}_{contador}.bak"
        contador += 1
    try:
        shutil.copy2(objetivo, destino)
        _podar_respaldos_corruptos(objetivo, max_respaldos=5)
        return destino
    except OSError:
        try:
            with open(objetivo, "rb") as src, open(destino, "wb") as dst:
                dst.write(src.read())
            _podar_respaldos_corruptos(objetivo, max_respaldos=5)
            return destino
        except OSError:
            return ""


def _registrar_aviso(objetivo: str, motivo: str, respaldo: str) -> None:
    msg = (
        f"Archivo JSON inválido/corrupto ({motivo}): {objetivo}"
        + (f" -> respaldo en {respaldo}" if respaldo else " -> no se pudo respaldar")
    )
    _log.warning("%s", msg)
    try:
        import bitacora_ejecucion

        bitacora_ejecucion.registrar(
            "WARN",
            "persistencia_json",
            msg,
            evento="json_corrupto",
        )
    except Exception:
        pass


def escribir_json_atomico(
    ruta: str | os.PathLike[str],
    datos: Any,
    usar_lock: bool = True,
    indent: int | None = 2,
    ensure_ascii: bool = False,
    prefix: str | None = None,
) -> bool:
    """Escribe JSON de forma atómica (mkstemp en mismo dir + flush + fsync + os.replace)."""
    objetivo = os.path.abspath(str(ruta))
    carpeta = os.path.dirname(objetivo) or "."
    os.makedirs(carpeta, exist_ok=True)
    prefijo = prefix or f".{os.path.basename(objetivo)}."

    def _escribir() -> bool:
        tmp = ""
        try:
            fd, tmp = tempfile.mkstemp(prefix=prefijo, suffix=".tmp", dir=carpeta)
            with os.fdopen(fd, "w", encoding="utf-8") as archivo:
                json.dump(datos, archivo, ensure_ascii=ensure_ascii, indent=indent)
                archivo.flush()
                os.fsync(archivo.fileno())
            plataforma.reemplazar_atomico(tmp, objetivo)
            tmp = ""
            return True
        finally:
            if tmp and os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    if usar_lock:
        with bloqueo_json(objetivo):
            return _escribir()
    return _escribir()


def _leer_json_seguro_sin_lock(
    objetivo: str,
    default_factory: Callable[[], Any],
    tipo_esperado: type | tuple[type, ...] | None = dict,
    respaldar_corrupto: bool = True,
) -> Tuple[Any, bool]:
    if not os.path.exists(objetivo):
        return default_factory(), True

    try:
        tam = os.path.getsize(objetivo)
    except OSError as exc:
        _registrar_aviso(objetivo, f"stat_error:{type(exc).__name__}", "")
        return default_factory(), False

    motivo = ""
    datos = None
    if tam == 0:
        motivo = "0_bytes"
    else:
        try:
            with open(objetivo, encoding="utf-8") as archivo:
                datos = json.load(archivo)
        except Exception as exc:
            motivo = f"json_invalido:{type(exc).__name__}"
        else:
            if tipo_esperado is not None and not isinstance(datos, tipo_esperado):
                motivo = f"tipo_invalido:{type(datos).__name__}"

    if motivo:
        respaldo = _respaldar_archivo_corrupto(objetivo) if respaldar_corrupto else ""
        _registrar_aviso(objetivo, motivo, respaldo)
        return default_factory(), False

    return datos, True


def leer_json_seguro(
    ruta: str | os.PathLike[str],
    default_factory: Callable[[], Any],
    tipo_esperado: type | tuple[type, ...] | None = dict,
    respaldar_corrupto: bool = True,
    usar_lock: bool = False,
) -> Tuple[Any, bool]:
    """Lee un JSON devolviendo (datos, lectura_ok).

    - Inexistente: (default_factory(), True) sin crear .bak.
    - 0 bytes / JSON truncado / tipo raíz inválido: registra aviso, respalda
      <ruta>.corrupt.<ts>.bak y devuelve (default_factory(), False).
    """
    objetivo = os.path.abspath(str(ruta))
    if usar_lock:
        with bloqueo_json(objetivo):
            return _leer_json_seguro_sin_lock(
                objetivo,
                default_factory,
                tipo_esperado=tipo_esperado,
                respaldar_corrupto=respaldar_corrupto,
            )
    return _leer_json_seguro_sin_lock(
        objetivo,
        default_factory,
        tipo_esperado=tipo_esperado,
        respaldar_corrupto=respaldar_corrupto,
    )


def actualizar_json_atomico(
    ruta: str | os.PathLike[str],
    fn_modificar: Callable[[Any], Any],
    default_factory: Callable[[], Any],
    tipo_esperado: type | tuple[type, ...] | None = dict,
    respaldar_corrupto: bool = True,
    indent: int | None = 2,
    ensure_ascii: bool = False,
) -> bool:
    """Lee -> modifica -> escribe atómicamente bajo el mismo .lock.

    ABORTA el guardado (retorna False) si lectura_ok es False para evitar
    sobrescritura destructiva tras corrupción.
    Si fn_modificar retorna False explícitamente, omite el guardado y retorna False.
    Si fn_modificar retorna None o True, persiste el objeto datos (mutado in-place).
    Si fn_modificar retorna un objeto distinto válido de tipo_esperado, persiste ese objeto.
    """
    objetivo = os.path.abspath(str(ruta))
    with bloqueo_json(objetivo):
        datos, lectura_ok = _leer_json_seguro_sin_lock(
            objetivo,
            default_factory,
            tipo_esperado=tipo_esperado,
            respaldar_corrupto=respaldar_corrupto,
        )
        if not lectura_ok:
            return False

        resultado = fn_modificar(datos)
        if resultado is False:
            return False
        if resultado is None or resultado is True:
            payload = datos
        elif tipo_esperado is None or isinstance(resultado, tipo_esperado):
            payload = resultado
        else:
            payload = datos

        return escribir_json_atomico(
            objetivo,
            payload,
            usar_lock=False,
            indent=indent,
            ensure_ascii=ensure_ascii,
        )
