"""Caché incremental en SQLite para consultas CPNU de la Rama Judicial.

Almacena procesos, actuaciones y adjuntos vinculados sin duplicar actuaciones ya procesadas,
con deduplicación por idRegActuacion y huella de contenido SHA-256, modo WAL y corte temprano
de paginación incremental.
"""

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import unicodedata
import urllib.request
from datetime import datetime, timezone
from urllib.parse import quote

import degradacion_servicios
import resiliencia

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_CPNU_DB = os.path.join(BASE, "cpnu_cache.db")
ENV_CPNU_DB = "GEMMA_CPNU_DB"
ENV_CPNU_API_BASE = "GEMMA_CPNU_API_BASE"
API_BASE_DEFECTO = "https://consultaprocesos.ramajudicial.gov.co:448/api/v2"
TTL_CPNU_MEMORIA_S = 240.0

_LOCK = threading.RLock()
_CACHE_MEMORIA_LOCK = threading.RLock()
_CACHE_MEMORIA: dict[tuple, tuple[float, dict]] = {}


def limpiar_cache_memoria_cpnu(radicado=None):
    """Limpia la caché corta en memoria de CPNU (total o por radicado)."""
    rad_filtro = re.sub(r"\D", "", str(radicado or "")) if radicado is not None else ""
    with _CACHE_MEMORIA_LOCK:
        if not rad_filtro:
            _CACHE_MEMORIA.clear()
            return
        for k in [k for k in _CACHE_MEMORIA if len(k) >= 3 and k[2] == rad_filtro]:
            _CACHE_MEMORIA.pop(k, None)


def _clave_cache_memoria(rad, ruta_db=None, api_base=None, max_paginas=50, descargar_adjuntos=False):
    return (
        _ruta_db(ruta_db),
        _api_base(api_base),
        str(rad),
        int(max_paginas or 50),
        bool(descargar_adjuntos),
    )


def _leer_cache_memoria(clave, clock_fn=time.monotonic):
    ahora = float(clock_fn())
    with _CACHE_MEMORIA_LOCK:
        entrada = _CACHE_MEMORIA.get(clave)
        if not entrada:
            return None
        expira, valor = entrada
        if ahora >= expira:
            _CACHE_MEMORIA.pop(clave, None)
            return None
        copia = dict(valor)
        copia["desde_cache"] = True
        copia["desde_cache_memoria"] = True
        copia["nuevas"] = []
        copia["paginas_consultadas"] = 0
        return copia


def tiene_cache_memoria_valida(
    radicado,
    ruta_db=None,
    api_base=None,
    max_paginas=50,
    descargar_adjuntos=False,
    clock_fn=None,
):
    """Indica si existe una entrada vigente en la caché en memoria para el radicado."""
    rad = re.sub(r"\D", "", str(radicado or ""))
    if len(rad) != 23:
        return False
    clave = _clave_cache_memoria(
        rad,
        ruta_db=ruta_db,
        api_base=_api_base(api_base),
        max_paginas=max_paginas,
        descargar_adjuntos=descargar_adjuntos,
    )
    reloj = clock_fn or time.monotonic
    ahora = float(reloj())
    with _CACHE_MEMORIA_LOCK:
        entrada = _CACHE_MEMORIA.get(clave)
        if not entrada:
            return False
        expira, _ = entrada
        if ahora >= expira:
            _CACHE_MEMORIA.pop(clave, None)
            return False
        return True


def tiene_cache_sqlite_valida(
    radicado,
    ruta_db=None,
    ttl_segundos=0,
    ttl_memoria_s=TTL_CPNU_MEMORIA_S,
    ahora_ts=None,
):
    """Indica si existe una consulta exitosa vigente en SQLite dentro del TTL corto o TTL completo."""
    rad = re.sub(r"\D", "", str(radicado or ""))
    if len(rad) != 23:
        return False
    ttl_sec = float(ttl_segundos or 0.0)
    if ttl_sec <= 0.0:
        return False
    estado_prev = obtener_estado_proceso_cache(rad, ruta_db=ruta_db)
    if not estado_prev:
        return False
    ult_ts = float(estado_prev.get("ultima_consulta_ts") or 0.0)
    if ult_ts <= 0.0:
        return False
    ahora = float(time.time() if ahora_ts is None else ahora_ts)
    delta = ahora - ult_ts
    if delta < 0.0:
        return False
    ttl_mem = float(ttl_memoria_s or 0.0)
    ttl_corto = min(ttl_mem, ttl_sec) if ttl_mem > 0.0 else ttl_sec
    if delta < ttl_corto:
        return True
    if delta < ttl_sec and bool(obtener_actuaciones_cache(rad, ruta_db=ruta_db)):
        return True
    return False


def _guardar_cache_memoria(clave, resultado, ttl_memoria_s=TTL_CPNU_MEMORIA_S, clock_fn=time.monotonic):
    ttl = float(ttl_memoria_s or 0.0)
    if ttl <= 0.0 or not isinstance(resultado, dict):
        return
    if not resultado.get("ok") or resultado.get("degradado"):
        return
    expira = float(clock_fn()) + ttl
    with _CACHE_MEMORIA_LOCK:
        _CACHE_MEMORIA[clave] = (expira, dict(resultado))


def _norm(texto):
    t = unicodedata.normalize("NFD", str(texto or "").casefold())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", t).strip()


def _ruta_db(ruta_db=None):
    return os.path.abspath(str(ruta_db or os.environ.get(ENV_CPNU_DB) or RUTA_CPNU_DB))


def _api_base(api_base=None):
    return str(api_base or os.environ.get(ENV_CPNU_API_BASE) or API_BASE_DEFECTO).rstrip("/")


def _fecha_iso(valor):
    s = str(valor or "").strip()
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", s)
    return m.group(1) if m else s[:10]


def _conectar(ruta_db=None):
    destino = _ruta_db(ruta_db)
    os.makedirs(os.path.dirname(destino) or ".", exist_ok=True)
    conn = sqlite3.connect(destino, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    asegurar_esquema(conn)
    return conn


def asegurar_esquema(conn):
    """Crea tablas e índices del caché CPNU si aún no existen."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS procesos_cpnu (
            radicado TEXT PRIMARY KEY,
            id_proceso INTEGER,
            llave_proceso TEXT,
            despacho TEXT,
            departamento TEXT,
            sujetos TEXT,
            fecha_ultima_actuacion TEXT,
            ultima_consulta_ts REAL,
            metadata_json TEXT
        );

        CREATE TABLE IF NOT EXISTS actuaciones_cpnu (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            radicado TEXT NOT NULL,
            id_proceso INTEGER,
            clave_actuacion TEXT NOT NULL,
            huella_contenido TEXT NOT NULL,
            id_reg_actuacion TEXT,
            cons_actuacion INTEGER,
            fecha_actuacion TEXT,
            actuacion TEXT,
            anotacion TEXT,
            fecha_inicial TEXT,
            fecha_final TEXT,
            fecha_registro TEXT,
            con_documentos INTEGER DEFAULT 0,
            procesada INTEGER DEFAULT 1,
            hallada_en TEXT NOT NULL,
            raw_json TEXT,
            UNIQUE(radicado, clave_actuacion),
            UNIQUE(radicado, huella_contenido)
        );

        CREATE INDEX IF NOT EXISTS idx_act_cpnu_rad_fecha
            ON actuaciones_cpnu(radicado, fecha_actuacion DESC, cons_actuacion DESC);

        CREATE INDEX IF NOT EXISTS idx_act_cpnu_rad_idreg
            ON actuaciones_cpnu(radicado, id_reg_actuacion);

        CREATE TABLE IF NOT EXISTS adjuntos_cpnu (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            radicado TEXT NOT NULL,
            clave_actuacion TEXT NOT NULL,
            clave_adjunto TEXT NOT NULL,
            nombre TEXT,
            url TEXT,
            formato TEXT,
            sha256 TEXT,
            tamano_bytes INTEGER DEFAULT 0,
            texto_extraido TEXT,
            ruta_local TEXT,
            ocr_aplicado INTEGER DEFAULT 0,
            extraido_en TEXT NOT NULL,
            metadata_json TEXT,
            UNIQUE(radicado, clave_actuacion, clave_adjunto)
        );

        CREATE INDEX IF NOT EXISTS idx_adj_cpnu_rad_act
            ON adjuntos_cpnu(radicado, clave_actuacion);
        """
    )


def eliminar_radicado(radicado, ruta_db=None):
    """Elimina en una transacción todas las filas CPNU asociadas al radicado."""
    rad = re.sub(r"\D", "", str(radicado or ""))
    if not rad:
        raise ValueError("Radicado inválido para eliminar de la caché CPNU.")
    with _LOCK:
        conn = _conectar(ruta_db)
        try:
            conn.execute("BEGIN")
            eliminadas = 0
            for tabla in ("adjuntos_cpnu", "actuaciones_cpnu", "procesos_cpnu"):
                cursor = conn.execute(f"DELETE FROM {tabla} WHERE radicado = ?", (rad,))
                eliminadas += cursor.rowcount
            conn.commit()
            return eliminadas
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def reconciliar_radicados_activos(radicados_activos, ruta_db=None):
    """Retira de SQLite únicamente filas cuyos radicados no estén activos."""
    activos = sorted({re.sub(r"\D", "", str(rad or "")) for rad in radicados_activos} - {""})
    with _LOCK:
        conn = _conectar(ruta_db)
        try:
            conn.execute("BEGIN")
            eliminadas = {}
            for tabla in ("procesos_cpnu", "actuaciones_cpnu", "adjuntos_cpnu"):
                if activos:
                    placeholders = ", ".join("?" for _ in activos)
                    cursor = conn.execute(
                        f"DELETE FROM {tabla} WHERE radicado NOT IN ({placeholders})",
                        activos,
                    )
                else:
                    cursor = conn.execute(f"DELETE FROM {tabla}")
                eliminadas[tabla] = cursor.rowcount
            conn.commit()
            return eliminadas
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def normalizar_actuacion_cpnu(radicado, raw, id_proceso=None):
    """Normaliza una actuación cruda de CPNU y genera claves deterministas de deduplicación."""
    rad = re.sub(r"\D", "", str(radicado or "")) or str(radicado or "").strip()
    raw = raw if isinstance(raw, dict) else {}

    id_reg = str(raw.get("idRegActuacion") or raw.get("id_reg_actuacion") or "").strip()
    cons_raw = raw.get("consActuacion") if raw.get("consActuacion") is not None else raw.get("cons_actuacion")
    try:
        cons = int(cons_raw) if cons_raw not in (None, "") else None
    except (TypeError, ValueError):
        cons = None

    fecha_act = _fecha_iso(raw.get("fechaActuacion") or raw.get("fecha_actuacion") or "")
    actuacion = re.sub(r"\s+", " ", str(raw.get("actuacion") or "").strip())
    anotacion = re.sub(r"\s+", " ", str(raw.get("anotacion") or "").strip())
    fecha_ini = _fecha_iso(raw.get("fechaInicial") or raw.get("fecha_inicial") or "")
    fecha_fin = _fecha_iso(raw.get("fechaFinal") or raw.get("fecha_final") or "")
    fecha_reg = _fecha_iso(raw.get("fechaRegistro") or raw.get("fecha_registro") or "")
    con_docs = bool(raw.get("conDocumentos") if "conDocumentos" in raw else raw.get("con_documentos", False))

    firma_base = "|".join([
        rad,
        fecha_act,
        str(cons) if cons is not None else "",
        _norm(actuacion),
        _norm(anotacion),
    ])
    huella = hashlib.sha256(firma_base.encode("utf-8")).hexdigest()
    clave = f"reg:{id_reg}" if id_reg else f"sha:{huella[:24]}"

    return {
        "radicado": rad,
        "id_proceso": int(id_proceso) if id_proceso not in (None, "") else None,
        "clave_actuacion": clave,
        "huella_contenido": huella,
        "id_reg_actuacion": id_reg,
        "cons_actuacion": cons,
        "fecha_actuacion": fecha_act,
        "actuacion": actuacion,
        "anotacion": anotacion,
        "fecha_inicial": fecha_ini,
        "fecha_final": fecha_fin,
        "fecha_registro": fecha_reg,
        "con_documentos": con_docs,
        "raw": raw,
    }


def guardar_actuaciones_incremental(radicado, actuaciones, id_proceso=None, meta_proceso=None, ruta_db=None):
    rad = re.sub(r"\D", "", str(radicado or "")) or str(radicado or "").strip()
    import gestion_radicados

    with gestion_radicados.bloqueo_radicados():
        if rad not in gestion_radicados.radicados_activos():
            return {"nuevas": [], "duplicadas_omitidas": 0, "total_cache": 0}
        return _guardar_actuaciones_incremental_activo(
            rad, actuaciones, id_proceso=id_proceso, meta_proceso=meta_proceso, ruta_db=ruta_db
        )


def _guardar_actuaciones_incremental_activo(radicado, actuaciones, id_proceso=None, meta_proceso=None, ruta_db=None):
    """Inserta solo actuaciones no vistas previamente en SQLite y retorna las nuevas."""
    rad = re.sub(r"\D", "", str(radicado or "")) or str(radicado or "").strip()
    ahora_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    ahora_ts = time.time()
    nuevas = []
    duplicadas = 0

    with _LOCK:
        conn = _conectar(ruta_db)
        try:
            with conn:
                if isinstance(meta_proceso, dict):
                    conn.execute(
                        """
                        INSERT INTO procesos_cpnu (
                            radicado, id_proceso, llave_proceso, despacho, departamento,
                            sujetos, fecha_ultima_actuacion, ultima_consulta_ts, metadata_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(radicado) DO UPDATE SET
                            id_proceso=COALESCE(excluded.id_proceso, procesos_cpnu.id_proceso),
                            llave_proceso=COALESCE(NULLIF(excluded.llave_proceso, ''), procesos_cpnu.llave_proceso),
                            despacho=COALESCE(NULLIF(excluded.despacho, ''), procesos_cpnu.despacho),
                            departamento=COALESCE(NULLIF(excluded.departamento, ''), procesos_cpnu.departamento),
                            sujetos=COALESCE(NULLIF(excluded.sujetos, ''), procesos_cpnu.sujetos),
                            fecha_ultima_actuacion=COALESCE(NULLIF(excluded.fecha_ultima_actuacion, ''), procesos_cpnu.fecha_ultima_actuacion),
                            ultima_consulta_ts=excluded.ultima_consulta_ts,
                            metadata_json=excluded.metadata_json
                        """,
                        (
                            rad,
                            id_proceso or meta_proceso.get("idProceso"),
                            str(meta_proceso.get("llaveProceso") or rad),
                            str(meta_proceso.get("despacho") or ""),
                            str(meta_proceso.get("departamento") or ""),
                            str(meta_proceso.get("sujetosProcesales") or ""),
                            _fecha_iso(meta_proceso.get("fechaUltimaActuacion") or ""),
                            ahora_ts,
                            json.dumps(meta_proceso, ensure_ascii=False),
                        ),
                    )

                for raw in actuaciones or []:
                    norm = normalizar_actuacion_cpnu(rad, raw, id_proceso=id_proceso)
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO actuaciones_cpnu (
                            radicado, id_proceso, clave_actuacion, huella_contenido,
                            id_reg_actuacion, cons_actuacion, fecha_actuacion,
                            actuacion, anotacion, fecha_inicial, fecha_final,
                            fecha_registro, con_documentos, procesada, hallada_en, raw_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                        """,
                        (
                            norm["radicado"],
                            norm["id_proceso"],
                            norm["clave_actuacion"],
                            norm["huella_contenido"],
                            norm["id_reg_actuacion"],
                            norm["cons_actuacion"],
                            norm["fecha_actuacion"],
                            norm["actuacion"],
                            norm["anotacion"],
                            norm["fecha_inicial"],
                            norm["fecha_final"],
                            norm["fecha_registro"],
                            1 if norm["con_documentos"] else 0,
                            ahora_iso,
                            json.dumps(norm["raw"], ensure_ascii=False),
                        ),
                    )
                    if cur.rowcount == 1:
                        item = dict(norm)
                        item.pop("raw", None)
                        item["hallada_en"] = ahora_iso
                        nuevas.append(item)
                    else:
                        duplicadas += 1

            total_cache = conn.execute(
                "SELECT COUNT(*) FROM actuaciones_cpnu WHERE radicado = ?",
                (rad,),
            ).fetchone()[0]
        finally:
            conn.close()

    return {
        "nuevas": nuevas,
        "duplicadas_omitidas": duplicadas,
        "total_cache": int(total_cache),
    }


def obtener_estado_proceso_cache(radicado, ruta_db=None):
    rad = re.sub(r"\D", "", str(radicado or "")) or str(radicado or "").strip()
    with _LOCK:
        conn = _conectar(ruta_db)
        try:
            row = conn.execute(
                "SELECT * FROM procesos_cpnu WHERE radicado = ?",
                (rad,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def obtener_actuaciones_cache(radicado, ruta_db=None, solo_con_documentos=False):
    rad = re.sub(r"\D", "", str(radicado or "")) or str(radicado or "").strip()
    sql = (
        "SELECT radicado, id_proceso, clave_actuacion, huella_contenido, id_reg_actuacion, "
        "cons_actuacion, fecha_actuacion, actuacion, anotacion, fecha_inicial, fecha_final, "
        "fecha_registro, con_documentos, procesada, hallada_en "
        "FROM actuaciones_cpnu WHERE radicado = ?"
    )
    if solo_con_documentos:
        sql += " AND con_documentos = 1"
    sql += " ORDER BY fecha_actuacion DESC, COALESCE(cons_actuacion, 0) DESC, id DESC"
    with _LOCK:
        conn = _conectar(ruta_db)
        try:
            rows = conn.execute(sql, (rad,)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["con_documentos"] = bool(d.get("con_documentos"))
                d["procesada"] = bool(d.get("procesada"))
                out.append(d)
            return out
        finally:
            conn.close()


def obtener_adjuntos_actuacion_cache(radicado, clave_actuacion=None, ruta_db=None):
    rad = re.sub(r"\D", "", str(radicado or "")) or str(radicado or "").strip()
    with _LOCK:
        conn = _conectar(ruta_db)
        try:
            if clave_actuacion:
                rows = conn.execute(
                    "SELECT * FROM adjuntos_cpnu WHERE radicado = ? AND clave_actuacion = ? ORDER BY id ASC",
                    (rad, str(clave_actuacion)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM adjuntos_cpnu WHERE radicado = ? ORDER BY id ASC",
                    (rad,),
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["ocr_aplicado"] = bool(d.get("ocr_aplicado"))
                out.append(d)
            return out
        finally:
            conn.close()


def _http_get_json(url, timeout=30):
    return resiliencia.http_get_json(
        url,
        timeout=resiliencia.validar_timeout(timeout, defecto=resiliencia.TIMEOUT_DEFECTO_CPNU),
        servicio="cpnu",
        operacion="cpnu_api_json",
    )


MSG_PROCESO_PRIVADO_CPNU = (
    "Proceso privado en CPNU (actuaciones restringidas; vigilancia vía Publicaciones Procesales)"
)


def _es_proceso_privado_cpnu(proc_info):
    if not isinstance(proc_info, dict):
        return False
    es_priv_raw = proc_info.get("esPrivado")
    if es_priv_raw is True:
        return True
    if isinstance(es_priv_raw, str) and es_priv_raw.strip().lower() in ("true", "1", "si", "sí"):
        return True
    sujetos = str(proc_info.get("sujetosProcesales") or "").upper()
    return "PROCESO PRIVADO" in sujetos


def _es_error_http_404(exc):
    if exc is None:
        return False
    info = resiliencia.clasificar_error_externo(exc)
    if info.get("codigo_http") == 404:
        return True
    msg = str(exc).lower()
    return "http 404" in msg or "error 404" in msg


def invalidar_id_proceso_cache(radicado, ruta_db=None):
    rad = re.sub(r"\D", "", str(radicado or "")) or str(radicado or "").strip()
    with _LOCK:
        conn = _conectar(ruta_db)
        try:
            with conn:
                conn.execute("UPDATE procesos_cpnu SET id_proceso = NULL WHERE radicado = ?", (rad,))
        finally:
            conn.close()


def _respuesta_proceso_privado(rad, proc_info, cache_prev, op_id_cpnu, ruta_db=None, ruta_checkpoints=None):
    id_proc = proc_info.get("idProceso") if isinstance(proc_info, dict) else None
    if isinstance(proc_info, dict):
        guardar_actuaciones_incremental(rad, [], id_proceso=id_proc, meta_proceso=proc_info, ruta_db=ruta_db)
    degradacion_servicios.limpiar_checkpoint(op_id_cpnu, ruta=ruta_checkpoints)
    return {
        "ok": True,
        "degradado": False,
        "reanudable": False,
        "proceso_privado": True,
        "estado": "proceso_privado",
        "nota": MSG_PROCESO_PRIVADO_CPNU,
        "mensaje_usuario": MSG_PROCESO_PRIVADO_CPNU,
        "radicado": rad,
        "id_proceso": id_proc,
        "desde_cache": False,
        "nuevas": [],
        "duplicadas_omitidas": 0,
        "actuaciones": cache_prev,
        "total_cache": len(cache_prev),
        "paginas_consultadas": 0,
    }


def _invocar_fetcher_cpnu(pedir_json, url, operacion="cpnu_api_json", timeout=30, max_intentos=None):
    t_eff = resiliencia.validar_timeout(timeout, defecto=resiliencia.TIMEOUT_DEFECTO_CPNU)
    if pedir_json is _http_get_json:
        return resiliencia.http_get_json(
            url,
            timeout=t_eff,
            servicio="cpnu",
            operacion=operacion,
            max_intentos=max_intentos,
        )
    return resiliencia.ejecutar_con_reintentos(
        lambda: pedir_json(url),
        servicio="cpnu",
        operacion=operacion,
        timeout=t_eff,
        max_intentos=max_intentos,
    )


def consultar_cpnu_incremental(
    radicado,
    fetcher_json=None,
    api_base=None,
    ruta_db=None,
    ttl_segundos=0,
    max_paginas=50,
    forzar_completo=False,
    descargar_adjuntos=False,
    fetcher_bytes=None,
    guardar_adjuntos_dir=None,
    timeout=30,
    max_intentos=None,
    ruta_checkpoints=None,
    usar_cache_memoria=True,
    ttl_memoria_s=TTL_CPNU_MEMORIA_S,
    clock_fn=None,
):
    """Consulta CPNU v2 de forma incremental usando SQLite como caché sin duplicados."""
    rad = re.sub(r"\D", "", str(radicado or ""))
    if len(rad) != 23:
        return {
            "ok": False,
            "error": "CPNU requiere un radicado completo de 23 dígitos.",
            "radicado": str(radicado or ""),
            "desde_cache": False,
            "nuevas": [],
            "actuaciones": [],
            "total_cache": 0,
            "paginas_consultadas": 0,
        }

    reloj_mono = clock_fn or time.monotonic
    base_url_norm = _api_base(api_base)
    ttl_sec = float(ttl_segundos or 0.0)
    ttl_mem_raw = float(ttl_memoria_s or 0.0)
    ttl_efectivo_mem = (
        min(ttl_mem_raw, ttl_sec)
        if (not forzar_completo and ttl_sec > 0.0 and ttl_mem_raw > 0.0)
        else 0.0
    )
    ttl_corto_sqlite = (
        min(TTL_CPNU_MEMORIA_S, ttl_sec)
        if (not forzar_completo and ttl_sec > 0.0)
        else 0.0
    )
    clave_mem = _clave_cache_memoria(
        rad,
        ruta_db=ruta_db,
        api_base=base_url_norm,
        max_paginas=max_paginas,
        descargar_adjuntos=descargar_adjuntos,
    )
    if usar_cache_memoria and not forzar_completo and ttl_efectivo_mem > 0.0:
        hit_mem = _leer_cache_memoria(clave_mem, clock_fn=reloj_mono)
        if hit_mem is not None:
            return hit_mem

    estado_prev = obtener_estado_proceso_cache(rad, ruta_db=ruta_db)
    cache_prev = obtener_actuaciones_cache(rad, ruta_db=ruta_db)
    ahora = time.time()

    ult_ts_prev = float(estado_prev.get("ultima_consulta_ts") or 0.0) if estado_prev else 0.0
    delta_sqlite = (ahora - ult_ts_prev) if ult_ts_prev > 0.0 else -1.0
    hit_sqlite_corto = bool(
        not forzar_completo
        and ttl_corto_sqlite > 0.0
        and estado_prev
        and 0.0 <= delta_sqlite < ttl_corto_sqlite
    )
    hit_sqlite_completo = bool(
        not forzar_completo
        and ttl_sec > 0.0
        and estado_prev
        and cache_prev
        and 0.0 <= delta_sqlite < ttl_sec
    )
    if hit_sqlite_corto or hit_sqlite_completo:
        meta_prev = {}
        raw_meta_prev = estado_prev.get("metadata_json") if isinstance(estado_prev, dict) else ""
        if raw_meta_prev:
            try:
                parsed_meta = json.loads(raw_meta_prev)
                if isinstance(parsed_meta, dict):
                    meta_prev = parsed_meta
            except Exception:
                meta_prev = {}
        if _es_proceso_privado_cpnu(meta_prev):
            return {
                "ok": True,
                "degradado": False,
                "reanudable": False,
                "proceso_privado": True,
                "estado": "proceso_privado",
                "nota": MSG_PROCESO_PRIVADO_CPNU,
                "mensaje_usuario": MSG_PROCESO_PRIVADO_CPNU,
                "radicado": rad,
                "id_proceso": estado_prev.get("id_proceso"),
                "desde_cache": True,
                "desde_cache_sqlite": True,
                "nuevas": [],
                "duplicadas_omitidas": 0,
                "actuaciones": cache_prev,
                "total_cache": len(cache_prev),
                "paginas_consultadas": 0,
            }
        return {
            "ok": True,
            "radicado": rad,
            "id_proceso": estado_prev.get("id_proceso"),
            "desde_cache": True,
            "desde_cache_sqlite": True,
            "nuevas": [],
            "duplicadas_omitidas": 0,
            "actuaciones": cache_prev,
            "total_cache": len(cache_prev),
            "paginas_consultadas": 0,
        }

    op_id_cpnu = f"cpnu:{rad}"
    chk_prev = degradacion_servicios.obtener_checkpoint(op_id_cpnu, ruta=ruta_checkpoints)
    pag_inicio_reanudacion = 1
    if chk_prev and not forzar_completo:
        ctx_chk = chk_prev.get("contexto") or {}
        try:
            pag_cand = int(ctx_chk.get("pagina_fallida") or 1)
            if pag_cand > 1:
                pag_inicio_reanudacion = pag_cand
        except (TypeError, ValueError):
            pag_inicio_reanudacion = 1

    t_eff = resiliencia.validar_timeout(timeout, defecto=resiliencia.TIMEOUT_DEFECTO_CPNU)
    pedir_json = fetcher_json or _http_get_json
    base = _api_base(api_base)
    url_proc = f"{base}/Procesos/Consulta/NumeroRadicacion?numero={quote(rad)}&SoloActivos=false&pagina=1"
    try:
        datos_proc = _invocar_fetcher_cpnu(
            pedir_json, url_proc, operacion="consulta_numero_radicacion", timeout=t_eff, max_intentos=max_intentos
        ) or {}
    except Exception as exc:
        diag = degradacion_servicios.diagnosticar_fallo_externo(exc, servicio="cpnu")
        chk = degradacion_servicios.guardar_checkpoint(
            op_id_cpnu,
            servicio="cpnu",
            pendientes=["consulta_radicado"],
            completados=[],
            resultados_parciales={"total_cache_conservado": len(cache_prev)},
            diagnostico=diag,
            contexto={"radicado": rad, "pagina_fallida": 1},
            ruta=ruta_checkpoints,
        )
        return {
            "ok": False,
            "degradado": True,
            "reanudable": True,
            "operacion_id": op_id_cpnu,
            "error": f"Error consultando CPNU ({rad}): {diag['causa_real']}",
            "causa_real": diag["causa_real"],
            "mensaje_usuario": diag["mensaje_usuario"],
            "diagnostico": diag,
            "checkpoint": chk,
            "radicado": rad,
            "desde_cache": bool(cache_prev),
            "nuevas": [],
            "actuaciones": cache_prev,
            "total_cache": len(cache_prev),
            "paginas_consultadas": 0,
        }

    lista_procs = datos_proc.get("procesos") or []
    if not lista_procs:
        guardar_actuaciones_incremental(
            rad,
            [],
            id_proceso=None,
            meta_proceso={"llaveProceso": rad, "sinResultados": True},
            ruta_db=ruta_db,
        )
        res_vacio = {
            "ok": True,
            "radicado": rad,
            "id_proceso": None,
            "desde_cache": False,
            "nuevas": [],
            "duplicadas_omitidas": 0,
            "actuaciones": cache_prev,
            "total_cache": len(cache_prev),
            "paginas_consultadas": 0,
        }
        if usar_cache_memoria and not forzar_completo and ttl_efectivo_mem > 0.0:
            _guardar_cache_memoria(clave_mem, res_vacio, ttl_memoria_s=ttl_efectivo_mem, clock_fn=reloj_mono)
        return res_vacio

    proc_info = lista_procs[0]
    if _es_proceso_privado_cpnu(proc_info):
        res_priv = _respuesta_proceso_privado(
            rad, proc_info, cache_prev, op_id_cpnu, ruta_db=ruta_db, ruta_checkpoints=ruta_checkpoints
        )
        if usar_cache_memoria and not forzar_completo and ttl_efectivo_mem > 0.0:
            _guardar_cache_memoria(clave_mem, res_priv, ttl_memoria_s=ttl_efectivo_mem, clock_fn=reloj_mono)
        return res_priv
    id_proceso = proc_info.get("idProceso")
    fecha_ult_remota = _fecha_iso(proc_info.get("fechaUltimaActuacion") or "")

    # Corte incremental por fechaUltimaActuacion si el proceso no cambió desde el último chequeo
    # (solo cuando no hay una paginación previa interrumpida pendiente de reanudar)
    if (
        not forzar_completo
        and not (chk_prev and chk_prev.get("pendientes"))
        and estado_prev
        and cache_prev
        and fecha_ult_remota
        and estado_prev.get("fecha_ultima_actuacion") == fecha_ult_remota
        and str(estado_prev.get("id_proceso") or "") == str(id_proceso or "")
    ):
        guardar_actuaciones_incremental(rad, [], id_proceso=id_proceso, meta_proceso=proc_info, ruta_db=ruta_db)
        res_corte = {
            "ok": True,
            "radicado": rad,
            "id_proceso": id_proceso,
            "desde_cache": True,
            "nuevas": [],
            "duplicadas_omitidas": 0,
            "actuaciones": cache_prev,
            "total_cache": len(cache_prev),
            "paginas_consultadas": 0,
        }
        if usar_cache_memoria and not forzar_completo and ttl_efectivo_mem > 0.0:
            _guardar_cache_memoria(clave_mem, res_corte, ttl_memoria_s=ttl_efectivo_mem, clock_fn=reloj_mono)
        return res_corte

    nuevas_totales = []
    duplicadas_totales = 0
    paginas_consultadas = 0
    total_paginas = max(1, pag_inicio_reanudacion)

    if pag_inicio_reanudacion > 1:
        try:
            ctx_tp = int(((chk_prev or {}).get("contexto") or {}).get("total_paginas") or pag_inicio_reanudacion)
            total_paginas = max(total_paginas, ctx_tp)
        except (TypeError, ValueError):
            pass

    revalidado_id_proceso = False
    for pagina in range(pag_inicio_reanudacion, max(1, int(max_paginas)) + 1):
        if pagina > total_paginas:
            break
        url_act = f"{base}/Proceso/Actuaciones/{id_proceso}?pagina={pagina}"
        try:
            payload = _invocar_fetcher_cpnu(
                pedir_json, url_act, operacion=f"consulta_actuaciones_pag_{pagina}", timeout=t_eff, max_intentos=max_intentos
            ) or {}
        except Exception as exc:
            if not revalidado_id_proceso and _es_error_http_404(exc):
                revalidado_id_proceso = True
                invalidar_id_proceso_cache(rad, ruta_db=ruta_db)
                try:
                    datos_reval = _invocar_fetcher_cpnu(
                        pedir_json, url_proc, operacion="revalidar_numero_radicacion", timeout=t_eff, max_intentos=max_intentos
                    ) or {}
                    lista_reval = datos_reval.get("procesos") or []
                    if lista_reval:
                        proc_reval = lista_reval[0]
                        if _es_proceso_privado_cpnu(proc_reval):
                            acts_conservadas = obtener_actuaciones_cache(rad, ruta_db=ruta_db)
                            return _respuesta_proceso_privado(
                                rad,
                                proc_reval,
                                acts_conservadas,
                                op_id_cpnu,
                                ruta_db=ruta_db,
                                ruta_checkpoints=ruta_checkpoints,
                            )
                        id_reval = proc_reval.get("idProceso")
                        if id_reval is not None:
                            proc_info = proc_reval
                            id_proceso = id_reval
                            url_act = f"{base}/Proceso/Actuaciones/{id_proceso}?pagina={pagina}"
                            payload = _invocar_fetcher_cpnu(
                                pedir_json,
                                url_act,
                                operacion=f"consulta_actuaciones_reval_pag_{pagina}",
                                timeout=t_eff,
                                max_intentos=max_intentos,
                            ) or {}
                        else:
                            raise exc
                    else:
                        raise exc
                except Exception as exc_reval:
                    exc = exc_reval
                else:
                    exc = None
            if exc is not None:
                diag = degradacion_servicios.diagnosticar_fallo_externo(exc, servicio="cpnu")
                acts_conservadas = obtener_actuaciones_cache(rad, ruta_db=ruta_db)
                chk = degradacion_servicios.guardar_checkpoint(
                    op_id_cpnu,
                    servicio="cpnu",
                    pendientes=[f"pagina_{pagina}"],
                    completados=[f"pagina_{p}" for p in range(1, pagina)],
                    resultados_parciales={
                        "nuevas_guardadas": len(nuevas_totales),
                        "total_cache": len(acts_conservadas),
                    },
                    diagnostico=diag,
                    contexto={
                        "radicado": rad,
                        "id_proceso": id_proceso,
                        "pagina_fallida": pagina,
                        "total_paginas": total_paginas,
                    },
                    ruta=ruta_checkpoints,
                )
                return {
                    "ok": False,
                    "degradado": True,
                    "reanudable": True,
                    "operacion_id": op_id_cpnu,
                    "error": f"Error leyendo actuaciones CPNU pág {pagina}: {diag['causa_real']}",
                    "causa_real": diag["causa_real"],
                    "mensaje_usuario": (
                        f"{diag['mensaje_usuario']} "
                        f"(Se guardaron {len(nuevas_totales)} actuación(es) nueva(s) antes del corte en pág. {pagina})."
                    ),
                    "diagnostico": diag,
                    "checkpoint": chk,
                    "radicado": rad,
                    "id_proceso": id_proceso,
                    "desde_cache": False,
                    "nuevas": nuevas_totales,
                    "duplicadas_omitidas": duplicadas_totales,
                    "actuaciones": acts_conservadas,
                    "total_cache": len(acts_conservadas),
                    "paginas_consultadas": paginas_consultadas,
                    "pagina_pendiente": pagina,
                }

        paginas_consultadas += 1
        pag_info = payload.get("paginacion") or {}
        try:
            cant_pags = int(pag_info.get("cantidadPaginas") or total_paginas)
            total_paginas = max(total_paginas, cant_pags)
        except (TypeError, ValueError):
            pass

        acts_pag = payload.get("actuaciones") or []
        if not acts_pag:
            if pagina == 1:
                guardar_actuaciones_incremental(
                    rad,
                    [],
                    id_proceso=id_proceso,
                    meta_proceso=proc_info,
                    ruta_db=ruta_db,
                )
            break

        res_inc = guardar_actuaciones_incremental(
            rad,
            acts_pag,
            id_proceso=id_proceso,
            meta_proceso=proc_info if pagina == 1 else None,
            ruta_db=ruta_db,
        )
        nuevas_totales.extend(res_inc["nuevas"])
        duplicadas_totales += res_inc["duplicadas_omitidas"]

        # Corte incremental: si toda la página ya estaba procesada en SQLite, no releer histórico antiguo
        # (salvo que estemos reanudando una página intermedia que quedó pendiente)
        if (
            not forzar_completo
            and pag_inicio_reanudacion == 1
            and not res_inc["nuevas"]
            and res_inc["duplicadas_omitidas"] > 0
        ):
            break

    degradacion_servicios.limpiar_checkpoint(op_id_cpnu, ruta=ruta_checkpoints)

    adjuntos_extraidos = []
    if descargar_adjuntos:
        try:
            import adjuntos_actuaciones
            objetivos = nuevas_totales if (not forzar_completo and nuevas_totales) else obtener_actuaciones_cache(
                rad, ruta_db=ruta_db, solo_con_documentos=True
            )
            for act in objetivos:
                if not act.get("con_documentos") or not act.get("id_reg_actuacion"):
                    continue
                url_docs = f"{base}/Proceso/DocumentosActuacion/{quote(str(act['id_reg_actuacion']))}"
                try:
                    raw_docs = _invocar_fetcher_cpnu(
                        pedir_json, url_docs, operacion="consulta_documentos_actuacion", timeout=t_eff, max_intentos=max_intentos
                    )
                except Exception:
                    continue
                descs = adjuntos_actuaciones.normalizar_documentos_cpnu(raw_docs, api_base=base)
                if descs:
                    ext = adjuntos_actuaciones.procesar_adjuntos_actuacion(
                        rad,
                        act["clave_actuacion"],
                        descs,
                        fetcher_bytes=fetcher_bytes,
                        guardar_dir=guardar_adjuntos_dir,
                        ruta_db=ruta_db,
                    )
                    adjuntos_extraidos.extend(ext)
        except ImportError:
            pass

    todas = obtener_actuaciones_cache(rad, ruta_db=ruta_db)
    res_final = {
        "ok": True,
        "degradado": False,
        "reanudable": False,
        "radicado": rad,
        "id_proceso": id_proceso,
        "desde_cache": False,
        "nuevas": nuevas_totales,
        "duplicadas_omitidas": duplicadas_totales,
        "actuaciones": todas,
        "total_cache": len(todas),
        "paginas_consultadas": paginas_consultadas,
    }
    if descargar_adjuntos:
        res_final["adjuntos"] = adjuntos_extraidos
    if usar_cache_memoria and not forzar_completo and ttl_efectivo_mem > 0.0:
        _guardar_cache_memoria(clave_mem, res_final, ttl_memoria_s=ttl_efectivo_mem, clock_fn=reloj_mono)
    return res_final


def reanudar_cpnu_pendientes(
    *,
    fetcher_json=None,
    api_base=None,
    ruta_db=None,
    ruta_checkpoints=None,
    timeout=30,
    max_intentos=None,
):
    """Reanuda todas las consultas CPNU que quedaron en estado degradado sin perder lo ya guardado."""
    pendientes = degradacion_servicios.listar_pendientes(servicio="cpnu", ruta=ruta_checkpoints)
    resultados = {}
    for chk in pendientes:
        op_id = str(chk.get("operacion_id") or "")
        rad = str((chk.get("contexto") or {}).get("radicado") or op_id.replace("cpnu:", "")).strip()
        if not rad:
            continue
        resultados[rad] = consultar_cpnu_incremental(
            rad,
            fetcher_json=fetcher_json,
            api_base=api_base,
            ruta_db=ruta_db,
            timeout=timeout,
            max_intentos=max_intentos,
            ruta_checkpoints=ruta_checkpoints,
        )
    aun_pendientes = [r for r, res in resultados.items() if not res.get("ok")]
    return {
        "ok": len(aun_pendientes) == 0,
        "degradado": len(aun_pendientes) > 0,
        "reanudados": [r for r, res in resultados.items() if res.get("ok")],
        "pendientes": aun_pendientes,
        "resultados": resultados,
    }


def actuaciones_a_items_portal(actuaciones):
    """Convierte actuaciones de CPNU al formato estándar de items de revisar_rama."""
    out = []
    for a in actuaciones or []:
        titulo = (a.get("actuacion") or "Actuación CPNU").strip()
        anot = (a.get("anotacion") or "").strip()
        fecha = a.get("fecha_actuacion") or ""
        texto = f"{titulo} · {anot}" if anot else titulo
        out.append({
            "titulo": titulo,
            "fecha_iso": fecha,
            "enlace": "",
            "posible": False,
            "largo": True,
            "tiene_rad": True,
            "origen": "cpnu",
            "id_reg_actuacion": a.get("id_reg_actuacion") or "",
            "con_documentos": bool(a.get("con_documentos")),
            "texto": texto[:500],
        })
    return out
