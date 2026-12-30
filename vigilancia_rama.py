import re, sys
_ILEGALES = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]')
import glob
import json
import math
import os
import random
import re
import signal
import subprocess_compat as subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import zipfile
from datetime import date, datetime, timedelta
from xml.sax.saxutils import escape

import bitacora_ejecucion
import calendario_judicial
import degradacion_servicios
import plataforma
import resiliencia
import terminos_rama

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_JSON = os.path.join(BASE, "radicados.json")
RUTA_ESTADO = os.path.join(BASE, "estado_vigilancia.json")
RUTA_ALERTA = os.path.join(BASE, "alerta_rama_pendiente.txt")
def _ruta_lock_global():
    base_cache = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base_cache, "gemma", "vigilancia.lock")


RUTA_LOCK = _ruta_lock_global()
RUTA_CHAT_LOCK = os.path.join(BASE, ".vigilancia_chat.lock")
CARPETA_INFORMES = plataforma.carpeta_asistente("Informes_Rama")

MAX_PRESUPUESTO_PARED_CICLO_S = 900.0
MAX_DIAS_HABILES_DESCARGA_AUTO = 7
MAX_NOVEDADES_VISTAS_HIST = 500
_LOCK_CICLO_MEMORIA = threading.Lock()
_PROC_ACTIVO_LOCK = threading.Lock()
_PROC_ACTIVO = None

MESES = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
]


def _fecha_iso_item(item):
    """Extrae la fecha ISO YYYY-MM-DD más reciente válida de un registro o diccionario."""
    if not isinstance(item, dict):
        return ""
    candidatas = []
    for k in ("fecha_iso", "fechaISO", "fecha", "ultima_actuacion_fecha", "ultima_publicacion_fecha", "fecha_detectada"):
        val = str(item.get(k) or "").strip()
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", val)
        if m:
            try:
                datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                candidatas.append(m.group(0))
            except ValueError:
                pass
    for lista_k in ("historial_portal", "novedades", "ultimas_publicaciones_visibles"):
        sub = item.get(lista_k)
        if isinstance(sub, list):
            for s in sub:
                f = _fecha_iso_item(s)
                if f:
                    candidatas.append(f)
    return max(candidatas) if candidatas else ""


def ordenar_por_fecha_reciente(items):
    """Ordena descendente por fecha ISO real; los elementos sin fecha van SIEMPRE al final."""
    lista = list(items or [])
    con_fecha = []
    sin_fecha = []
    for it in lista:
        f = _fecha_iso_item(it)
        if f:
            con_fecha.append((f, it))
        else:
            sin_fecha.append(it)
    con_fecha.sort(key=lambda par: par[0], reverse=True)
    return [it for _, it in con_fecha] + sin_fecha


def limpiar_jerga_detalle_rama(texto):
    """Convierte mensajes técnicos heredados de la revisión en español claro."""
    s = str(texto or "").strip()
    if not s:
        return "Revisión parcial: no se alcanzó a completar todo el periodo o quedaron documentos pendientes por leer."
    s = re.sub(
        r"Revisión parcial/incompleta:\s*fase\s+\w+\s+truncada\s*\((\d+)/(\d+)\s+revisados\s+en\s+(\d+)\s+pág\(s\)\)\s*(?:sin corte seguro por fecha\.?)?",
        r"Se alcanzaron a revisar \1 de \2 publicaciones en \3 pág(s), sin completar todo el periodo.",
        s,
        flags=re.I,
    )
    s = re.sub(r"fase\s+\w+\s+truncada", "revisión incompleta", s, flags=re.I)
    s = re.sub(r"\s*sin corte seguro por fecha\.?", "", s, flags=re.I)
    s = re.sub(r"en el subconjunto leído", "en lo revisado", s, flags=re.I)
    s = re.sub(r"Requiere verificación manual o ajuste de filtro\.?", "Conviene verificar manualmente si esperas una actuación reciente.", s, flags=re.I)
    return re.sub(r"\s{2,}", " ", s).strip()


def formatear_resumen_revision(
    hora,
    completos=0,
    parciales=None,
    errores=None,
    novedades=None,
    ocr_pendientes=0,
    sin_cambios=None,
):
    """Genera un resumen estructurado y legible en español claro para notificaciones."""
    hora_txt = str(hora or "").strip()
    m_hora = re.search(r"(\d{2}:\d{2})", hora_txt)
    hora_corta = m_hora.group(1) if m_hora else hora_txt

    parciales_l = ordenar_por_fecha_reciente(parciales or [])
    errores_l = list(errores or [])
    novedades_l = ordenar_por_fecha_reciente(novedades or [])
    ocr_n = int(ocr_pendientes or 0)

    partes_cab = [f"{int(completos)} completos"]
    if parciales_l:
        n_p = len(parciales_l)
        partes_cab.append(f"{n_p} parcial" if n_p == 1 else f"{n_p} parciales")
    if errores_l:
        n_e = len(errores_l)
        partes_cab.append(f"{n_e} sin confirmar")
    cabecera = (
        f"Revisión Rama Judicial · {hora_corta} — {', '.join(partes_cab)}"
        if hora_corta
        else f"Revisión Rama Judicial — {', '.join(partes_cab)}"
    )

    secciones = [cabecera]
    if novedades_l:
        lineas_nov = ["Novedades"]
        for n in novedades_l:
            f_iso = _fecha_iso_item(n)
            f_lbl = _fecha_corta_es(f_iso) if f_iso and "_fecha_corta_es" in globals() else (f_iso or "Sin fecha")
            desc = str(n.get("titulo") or n.get("actuacion") or n.get("descripcion") or "Publicación procesal").strip()
            lineas_nov.append(f"• {f_lbl} — {desc}")
        secciones.append("\n".join(lineas_nov))

    lineas_pend = []
    for p in parciales_l:
        if isinstance(p, dict):
            nombre_p = str(p.get("proceso") or p.get("nombre") or p.get("radicado") or "Proceso").strip()
            mot_raw = str(p.get("motivo") or p.get("detalle_estado") or "").strip()
            if not mot_raw and ocr_n > 0:
                mot_p = "PDF(s) pendiente(s) de OCR."
            elif "ocr pendiente" in mot_raw.lower() and "truncad" not in mot_raw.lower():
                mot_p = mot_raw if mot_raw.endswith(".") else mot_raw + "."
            else:
                mot_p = limpiar_jerga_detalle_rama(mot_raw)
        else:
            nombre_p = "Proceso"
            mot_p = limpiar_jerga_detalle_rama(p)
        lineas_pend.append(f"• {nombre_p}: {mot_p}")
    for e in errores_l:
        if isinstance(e, dict):
            nombre_e = str(e.get("proceso") or e.get("nombre") or e.get("radicado") or "Proceso").strip()
            mot_e = str(e.get("motivo") or "No se pudo confirmar la consulta en el portal").strip()
        else:
            nombre_e = str(e).strip()
            mot_e = "No se pudo confirmar la consulta en el portal"
        lineas_pend.append(f"• {nombre_e}: {mot_e}")
    if ocr_n > 0:
        lbl_ocr = "1 documento PDF pendiente de OCR." if ocr_n == 1 else f"{ocr_n} documentos PDF pendientes de OCR."
        lineas_pend.append(f"• {lbl_ocr}")
    if lineas_pend:
        secciones.append("Pendientes de revisar\n" + "\n".join(lineas_pend))

    if sin_cambios is None:
        sin_cambios_n = max(0, int(completos) - len(novedades_l))
    else:
        sin_cambios_n = max(0, int(sin_cambios))
    if sin_cambios_n > 0 or not (novedades_l or lineas_pend):
        secciones.append(f"Al día / sin cambios: {sin_cambios_n} proceso(s)")

    return "\n\n".join(secciones)


def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()


def _fecha_larga_es(fecha_iso):
    if not fecha_iso:
        return "Sin fecha registrada"
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(fecha_iso).strip())
    if not m:
        return str(fecha_iso)
    anio, mes, dia = int(m.group(1)), int(m.group(2)), int(m.group(3))
    nom_mes = MESES[mes - 1] if 1 <= mes <= 12 else str(mes)
    return f"{dia:02d} de {nom_mes} de {anio}"


def _validar_fecha_iso(valor):
    s = str(valor or "").strip()[:10]
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return ""
    try:
        date.fromisoformat(s)
        return s
    except ValueError:
        return ""


def dias_habiles_retraso(fecha_publicacion_iso, fecha_deteccion_iso):
    """Cuenta días hábiles judiciales entre fecha_publicacion y fecha_deteccion."""
    f_pub = _validar_fecha_iso(fecha_publicacion_iso)
    f_det = _validar_fecha_iso(fecha_deteccion_iso)
    if not f_pub or not f_det or f_det <= f_pub:
        return 0
    cur = calendario_judicial.a_fecha(f_pub)
    fin = calendario_judicial.a_fecha(f_det)
    cuenta = 0
    while cur < fin:
        cur += timedelta(days=1)
        if calendario_judicial.es_dia_habil(cur):
            cuenta += 1
    return cuenta


def formatear_linea_hallazgo(h):
    """Formatea una línea de notificación sin paréntesis vacíos y con retraso si supera 1 día hábil."""
    h = h or {}
    fecha_pub = _validar_fecha_iso(h.get("fecha_publicacion") or h.get("fecha"))
    fecha_det = _validar_fecha_iso(h.get("fecha_deteccion") or h.get("fecha_detectada"))
    if fecha_pub and fecha_det:
        retraso = dias_habiles_retraso(fecha_pub, fecha_det)
    else:
        retraso = int(h.get("retraso_dias") or 0)
    if fecha_pub:
        rotulo = (
            f"{fecha_pub} · Detectada con {retraso} días de retraso"
            if retraso > 1
            else fecha_pub
        )
    elif fecha_det:
        rotulo = f"fecha de publicación desconocida · detectada {fecha_det}"
    else:
        rotulo = "fecha desconocida"
    return f"• {h.get('nombre', '')} ({rotulo}): {h.get('titulo', '')}"


def _lock_reciente(ruta_lock, seg_cooldown):
    now = time.time()
    if os.path.exists(ruta_lock):
        try:
            with open(ruta_lock, encoding="utf-8") as f:
                ts = float(f.read().strip() or "0")
            if now - ts < seg_cooldown:
                return True
        except Exception:
            pass
    try:
        tmp = f"{ruta_lock}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(str(now))
        plataforma.reemplazar_atomico(tmp, ruta_lock)
    except Exception:
        pass
    return False


def cargar_procesos():
    if not os.path.exists(RUTA_JSON):
        return []
    try:
        with open(RUTA_JSON, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data.get("procesos", [])
        if isinstance(data, list):
            return data
    except Exception:
        pass
    return []


def _clave_novedad_pendiente(radicado, fuente, fecha_pub, titulo):
    rad_dig = re.sub(r"\D", "", str(radicado or "")) or str(radicado or "").strip()
    fnt = _norm(fuente or "publicaciones")
    f_iso = _validar_fecha_iso(fecha_pub) or str(fecha_pub or "").strip()[:10]
    tit = _norm(titulo or "")[:160]
    return f"{rad_dig}|{fnt}|{f_iso}|{tit}"


def es_avance_reciente_descargable(item, hoy=None, max_dias_habiles=MAX_DIAS_HABILES_DESCARGA_AUTO):
    """Solo permite auto-descarga Playwright para avances nuevos recientes (<= 7 días hábiles)."""
    if not isinstance(item, dict):
        return False
    if item.get("es_historico") is True:
        return False
    if item.get("tiene_providencia_suelta") is False:
        return False
    fuente = _norm(item.get("fuente") or "")
    if fuente == "cpnu":
        return False
    hoy_iso = _validar_fecha_iso(hoy) or calendario_judicial.hoy_bogota().isoformat()
    fecha_pub = _validar_fecha_iso(
        item.get("fecha_publicacion") or item.get("fecha_iso") or item.get("fecha")
    )
    if fecha_pub:
        return dias_habiles_retraso(fecha_pub, hoy_iso) <= int(max_dias_habiles)
    retraso = int(item.get("retraso_dias") or 0)
    return retraso <= int(max_dias_habiles)


def obtener_novedades_pendientes(ruta_estado=None):
    """Fuente única de verdad (1C): lee novedades_pendientes desde estado_vigilancia.json."""
    import persistencia_json

    ruta = ruta_estado or RUTA_ESTADO
    if not ruta or not os.path.exists(ruta):
        return []
    data, ok = persistencia_json.leer_json_seguro(
        ruta, dict, tipo_esperado=dict, respaldar_corrupto=False
    )
    if not ok or not isinstance(data, dict):
        return []
    raw = data.get("novedades_pendientes")
    if not isinstance(raw, list):
        return []
    return [dict(x) for x in raw if isinstance(x, dict)]


def marcar_novedad_vista(radicado, clave=None, ruta_estado=None):
    """Marca como vistas las novedades pendientes de un radicado (o una clave específica)."""
    import persistencia_json

    ruta = ruta_estado or RUTA_ESTADO
    rad_obj = re.sub(r"\D", "", str(radicado or "")) or str(radicado or "").strip()
    clave_obj = str(clave or "").strip()
    if not ruta or (not rad_obj and not clave_obj):
        return 0
    eliminadas = {"n": 0}

    def _mutar(est):
        pend = est.get("novedades_pendientes")
        pend_lista = [x for x in pend if isinstance(x, dict)] if isinstance(pend, list) else []
        vistas = est.get("novedades_vistas")
        vistas_lista = [str(v) for v in vistas if str(v).strip()] if isinstance(vistas, list) else []
        vistas_set = set(vistas_lista)
        restantes = []
        for item in pend_lista:
            rad_i = re.sub(r"\D", "", str(item.get("radicado") or "")) or str(item.get("radicado") or "").strip()
            cl_i = str(item.get("clave") or "").strip() or _clave_novedad_pendiente(
                item.get("radicado"), item.get("fuente"), item.get("fecha_publicacion") or item.get("fecha"), item.get("titulo")
            )
            coincide = (clave_obj and cl_i == clave_obj) or (rad_obj and rad_i == rad_obj)
            if coincide:
                eliminadas["n"] += 1
                if cl_i and cl_i not in vistas_set:
                    vistas_lista.append(cl_i)
                    vistas_set.add(cl_i)
            else:
                restantes.append(item)
        est["novedades_pendientes"] = restantes
        est["novedades_pendientes_count"] = len(restantes)
        est["novedades_vistas"] = vistas_lista[-MAX_NOVEDADES_VISTAS_HIST:]

    try:
        persistencia_json.actualizar_json_atomico(
            ruta,
            _mutar,
            dict,
            tipo_esperado=dict,
            respaldar_corrupto=True,
            indent=2,
            ensure_ascii=False,
        )
    except Exception:
        return 0
    return eliminadas["n"]


def _extraer_avances_nuevos_ciclo(procesos_post, res_cpnu, vistas_prev=None, pendientes_prev=None, hoy_iso=None):
    """Construye la lista de avances reales nuevos del ciclo desde revisar_rama.py + CPNU (excluye históricos)."""
    vistas_set = set(vistas_prev or [])
    pend_claves = {
        str(x.get("clave") or "").strip()
        for x in (pendientes_prev or [])
        if isinstance(x, dict) and str(x.get("clave") or "").strip()
    }
    hoy_ref = _validar_fecha_iso(hoy_iso) or calendario_judicial.hoy_bogota().isoformat()
    hallazgos = []
    claves_ciclo = set()

    por_rad_cpnu = (res_cpnu or {}).get("por_radicado") if isinstance(res_cpnu, dict) else {}
    if not isinstance(por_rad_cpnu, dict):
        por_rad_cpnu = {}

    for p in procesos_post or []:
        if not isinstance(p, dict) or p.get("activo", True) is False:
            continue
        rad = str(p.get("radicado") or "").strip()
        if not rad:
            continue
        rad_dig = re.sub(r"\D", "", rad) or rad
        nombre = str(p.get("nombre") or rad).strip()
        despacho = str(p.get("despacho") or "").strip()

        # 1) Publicaciones verificadas nuevas (de revisar_rama.py -> avances_nuevos)
        for it in (p.get("avances_nuevos") or []):
            if not isinstance(it, dict) or it.get("es_historico") is True:
                continue
            titulo = str(it.get("titulo") or it.get("archivo") or "Publicación procesal").strip()
            fecha_pub = _validar_fecha_iso(it.get("fecha_publicacion") or it.get("fecha_iso") or it.get("fecha"))
            fecha_det = _validar_fecha_iso(it.get("fecha_deteccion") or it.get("fecha_detectada")) or hoy_ref
            clave = _clave_novedad_pendiente(rad, "publicaciones", fecha_pub, titulo)
            if clave in vistas_set or clave in pend_claves or clave in claves_ciclo:
                continue
            claves_ciclo.add(clave)
            retraso = dias_habiles_retraso(fecha_pub, fecha_det) if (fecha_pub and fecha_det) else int(it.get("retraso_dias") or 0)
            hallazgos.append({
                "clave": clave,
                "nombre": nombre,
                "radicado": rad,
                "despacho": despacho,
                "fuente": "Publicaciones",
                "tipo": "publicacion",
                "fecha": fecha_pub,
                "fecha_iso": fecha_pub,
                "fecha_publicacion": fecha_pub,
                "fecha_deteccion": fecha_det,
                "fecha_publicacion_conocida": bool(fecha_pub),
                "retraso_dias": retraso,
                "titulo": titulo,
                "es_historico": False,
                "tiene_providencia_suelta": it.get("tiene_providencia_suelta"),
            })

        # 2) Actuaciones nuevas de CPNU (excluyendo anteriores a ultimo_avance_confirmado)
        info_c = por_rad_cpnu.get(rad_dig) or {}
        ult_conf = p.get("ultimo_avance_confirmado") if isinstance(p.get("ultimo_avance_confirmado"), dict) else {}
        fecha_conf = _validar_fecha_iso(
            p.get("ultima_fecha_confirmada") or ult_conf.get("fecha_iso") or ult_conf.get("fecha_publicacion")
        )
        for act in (info_c.get("nuevas_cpnu") or []):
            if not isinstance(act, dict):
                continue
            act_txt = str(act.get("actuacion") or "").strip()
            anot_txt = str(act.get("anotacion") or "").strip()
            if not act_txt:
                continue
            fecha_act = _validar_fecha_iso(act.get("fecha_actuacion") or act.get("fecha_registro"))
            if fecha_conf and fecha_act and fecha_act < fecha_conf:
                continue
            titulo_c = f"{act_txt} — {anot_txt}" if anot_txt and anot_txt.lower() != act_txt.lower() else act_txt
            if len(titulo_c) > 180:
                titulo_c = titulo_c[:177].rstrip() + "..."
            clave = _clave_novedad_pendiente(rad, "cpnu", fecha_act, act_txt)
            if clave in vistas_set or clave in pend_claves or clave in claves_ciclo:
                continue
            claves_ciclo.add(clave)
            retraso = dias_habiles_retraso(fecha_act, hoy_ref) if fecha_act else 0
            hallazgos.append({
                "clave": clave,
                "nombre": nombre,
                "radicado": rad,
                "despacho": despacho,
                "fuente": "CPNU",
                "tipo": "actuacion",
                "fecha": fecha_act,
                "fecha_iso": fecha_act,
                "fecha_publicacion": fecha_act,
                "fecha_deteccion": hoy_ref,
                "fecha_publicacion_conocida": bool(fecha_act),
                "retraso_dias": retraso,
                "titulo": titulo_c,
                "es_historico": False,
                "tiene_providencia_suelta": False,
            })

    return ordenar_por_fecha_reciente(hallazgos)


def _presupuesto_pared_ciclo(valor=None):
    if valor is not None:
        try:
            v = float(valor)
            if v > 0:
                return v
        except (TypeError, ValueError):
            pass
    crudo = os.environ.get("GEMMA_VIGILANCIA_MAX_PARED_S")
    if crudo:
        try:
            v = float(crudo)
            if v > 0:
                return v
        except (TypeError, ValueError):
            pass
    return MAX_PRESUPUESTO_PARED_CICLO_S


def _terminar_grupo_proceso(proc, gracia_s=1.5):
    if proc is None:
        return
    try:
        if proc.poll() is not None:
            return
    except Exception:
        pass
    pid = getattr(proc, "pid", None)
    if os.name != "nt" and isinstance(pid, int) and pid > 0:
        try:
            pgid = os.getpgid(pid)
            os.killpg(pgid, signal.SIGTERM)
        except OSError:
            try:
                proc.terminate()
            except Exception:
                pass
        gracia_eff = max(0.05, float(gracia_s))
        limite = time.monotonic() + gracia_eff
        iter_max = max(1, int(gracia_eff / 0.05) + 5)
        for _ in range(iter_max):
            if time.monotonic() >= limite:
                break
            try:
                if proc.poll() is not None:
                    return
            except Exception:
                return
            time.sleep(0.05)
        try:
            pgid = os.getpgid(pid)
            os.killpg(pgid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except Exception:
                pass
    else:
        try:
            proc.terminate()
        except Exception:
            pass
        try:
            if hasattr(proc, "wait"):
                proc.wait(timeout=max(0.05, float(gracia_s)))
                return
        except Exception:
            pass
        try:
            proc.kill()
        except Exception:
            pass
    try:
        if hasattr(proc, "wait"):
            proc.wait(timeout=1.0)
    except Exception:
        pass


def terminar_proceso_activo(gracia_s=0.8):
    global _PROC_ACTIVO
    with _PROC_ACTIVO_LOCK:
        proc = _PROC_ACTIVO
    if proc is not None:
        _terminar_grupo_proceso(proc, gracia_s=gracia_s)


def _ejecutar_comando_con_reloj_pared(cmd, timeout_s, deadline_pared=None, cwd=None, env=None, poll_interval=0.2):
    global _PROC_ACTIVO
    inicio_pared = time.time()
    inicio_mono = time.monotonic()
    t_eff = max(0.01, float(timeout_s))
    lim_mono = inicio_mono + t_eff
    lim_pared = float(deadline_pared) if deadline_pared is not None else (inicio_pared + t_eff)

    kw = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name != "nt":
        kw["start_new_session"] = True
    if cwd is not None:
        kw["cwd"] = cwd
    if env is not None:
        kw["env"] = env

    proc = subprocess.Popen(list(cmd), **kw)
    with _PROC_ACTIVO_LOCK:
        _PROC_ACTIVO = proc

    out_chunks = []
    err_chunks = []

    def _drenar(stream, destino):
        if stream is None:
            return
        try:
            data = stream.read()
            if data:
                destino.append(data)
        except Exception:
            pass

    t_out = threading.Thread(target=_drenar, args=(proc.stdout, out_chunks), daemon=True)
    t_err = threading.Thread(target=_drenar, args=(proc.stderr, err_chunks), daemon=True)
    t_out.start()
    t_err.start()

    vencido = False
    try:
        while proc.poll() is None:
            if time.time() >= lim_pared or time.monotonic() >= lim_mono:
                vencido = True
                _terminar_grupo_proceso(proc)
                break
            rest_pared = lim_pared - time.time()
            rest_mono = lim_mono - time.monotonic()
            pausa = max(0.01, min(float(poll_interval), rest_pared, rest_mono))
            time.sleep(pausa)
        t_out.join(timeout=1.5)
        t_err.join(timeout=1.5)
    finally:
        with _PROC_ACTIVO_LOCK:
            if _PROC_ACTIVO is proc:
                _PROC_ACTIVO = None
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    if vencido:
        raise subprocess.TimeoutExpired(cmd=list(cmd), timeout=t_eff)
    return proc.returncode, "".join(out_chunks), "".join(err_chunks)


def _ejecutar_script(nombre_script, args=None, timeout=240, deadline_pared=None):
    ruta = os.path.join(BASE, nombre_script)
    if not os.path.exists(ruta):
        return False, f"No existe {nombre_script}"
    t_eff = resiliencia.validar_timeout(timeout, defecto=240.0)
    lim_pared = float(deadline_pared) if deadline_pared is not None else (time.time() + t_eff)
    restante = lim_pared - time.time()
    if restante <= 0:
        return False, f"Tiempo agotado ejecutando {nombre_script}"
    t_eff = min(t_eff, restante)
    try:
        env = dict(
            os.environ,
            AGENTMEMORY_NO_AUTOSTART="1",
            PYTHONUTF8="1",
            PYTHONIOENCODING="utf-8",
            RAMA_DEADLINE_PARED=str(lim_pared),
        )
        cmd = [sys.executable, ruta] + list(args or [])
        rc, stdout, stderr = _ejecutar_comando_con_reloj_pared(
            cmd,
            timeout_s=t_eff,
            deadline_pared=lim_pared,
            cwd=BASE,
            env=env,
        )
        salida = (stdout or "").strip() or (stderr or "").strip()
        return rc == 0, salida
    except (resiliencia.ErrorServicioTimeout, subprocess.TimeoutExpired):
        return False, f"Tiempo agotado ejecutando {nombre_script}"
    except Exception as e:
        return False, str(e)


def _notificar_escritorio(titulo, cuerpo):
    try:
        import plataforma
        ok = bool(plataforma.notificar(titulo, cuerpo, app="Asistente Jurídico USB"))
        if not ok:
            try:
                bitacora_ejecucion.registrar(
                    "WARN",
                    "vigilancia_rama",
                    "Notificación de escritorio no disponible o falló.",
                    evento="notificacion_fallida",
                    contexto={"motivo": "no_disponible"},
                )
            except Exception:
                pass
        return ok
    except Exception as exc:
        try:
            bitacora_ejecucion.registrar(
                "WARN",
                "vigilancia_rama",
                "Notificación de escritorio no disponible o falló.",
                evento="notificacion_fallida",
                contexto={"tipo": type(exc).__name__},
            )
        except Exception:
            pass
        return False


COOLDOWN_NOTIF_TERMINOS_HORAS = 24


def _clave_alerta_termino(item):
    """Clave estable de deduplicación por (id, fecha_vencimiento, estado)."""
    if not isinstance(item, dict):
        return ""
    tid = str(item.get("id") or "").strip()
    venc = str(item.get("fecha_vencimiento") or "").strip()
    estado = str(item.get("estado") or "activo").strip().lower()
    if not tid:
        rad = re.sub(r"\D", "", str(item.get("radicado") or ""))
        tid = f"{rad}:{str(item.get('concepto') or '')[:40]}"
    return f"{tid}|{venc}|{estado}"


def _formatear_alerta_termino(item):
    proc_n = item.get("proceso", "Proceso")
    venc = item.get("fecha_vencimiento", "")
    rest = item.get("dias_restantes", 0)
    if isinstance(rest, (int, float)) and rest < 0:
        return f"{proc_n}: término vencido hace {abs(int(rest))} día(s) hábil(es) ({venc})"
    if rest == 0:
        return f"{proc_n}: ¡VENCE HOY! ({venc}, 5:00 p. m.)"
    return f"{proc_n}: vence {venc} ({int(rest)} día(s) hábil(es))"


def _items_alerta_terminos_relevantes(todos, umbral_dias=2):
    """Devuelve SIEMPRE términos vencidos (rest < 0) y próximos (0..umbral_dias), sin que uno oculte al otro."""
    items = []
    vistos = set()
    for item in todos or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("estado") or "activo").strip().lower() != "activo":
            continue
        rest = item.get("dias_restantes")
        if isinstance(rest, (int, float)) and rest <= umbral_dias:
            clave = _clave_alerta_termino(item)
            if clave and clave not in vistos:
                vistos.add(clave)
                items.append(item)
    items.sort(key=lambda x: (float(x.get("dias_restantes", 0)), str(x.get("fecha_vencimiento") or "")))
    return items


def _serializar_item_alerta_termino(item):
    return {
        "id": str(item.get("id") or "").strip(),
        "radicado": str(item.get("radicado") or "").strip(),
        "proceso": str(item.get("proceso") or "Proceso").strip(),
        "fecha_vencimiento": str(item.get("fecha_vencimiento") or "").strip(),
        "dias_restantes": item.get("dias_restantes"),
        "estado": str(item.get("estado") or "activo").strip().lower(),
        "semaforo": str(item.get("semaforo") or "").strip(),
        "clave": _clave_alerta_termino(item),
        "texto": _formatear_alerta_termino(item),
    }


def filtrar_alertas_terminos_nuevas(items, registro_previo=None, ahora=None, cooldown_horas=COOLDOWN_NOTIF_TERMINOS_HORAS):
    """Filtra alertas de términos nuevas o fuera de cooldown por (id, fecha_vencimiento, estado)."""
    tz_bog = calendario_judicial.TZ_BOGOTA
    ref = ahora if isinstance(ahora, datetime) else calendario_judicial.ahora_bogota()
    if ref.tzinfo is not None:
        ref = ref.astimezone(tz_bog)
    else:
        ref = ref.replace(tzinfo=tz_bog)
    reg = dict(registro_previo) if isinstance(registro_previo, dict) else {}
    nuevas = []
    for item in items or []:
        clave = _clave_alerta_termino(item) if isinstance(item, dict) else str(item or "").strip()
        if not clave:
            continue
        ts_prev = reg.get(clave)
        en_cooldown = False
        if ts_prev:
            try:
                dt_prev = datetime.fromisoformat(str(ts_prev).replace("Z", "+00:00"))
                if dt_prev.tzinfo is not None:
                    dt_prev = dt_prev.astimezone(tz_bog)
                else:
                    dt_prev = dt_prev.replace(tzinfo=tz_bog)
                trans = (ref - dt_prev).total_seconds()
                if 0 <= trans < float(cooldown_horas) * 3600.0:
                    en_cooldown = True
            except ValueError:
                en_cooldown = False
        if not en_cooldown:
            nuevas.append(item)
    return nuevas


def notificar_alertas_terminos_con_cooldown(items, ahora=None, cooldown_horas=COOLDOWN_NOTIF_TERMINOS_HORAS, ruta_estado=None):
    """Notifica en escritorio alertas de términos con cooldown persistido por (id, fecha_vencimiento, estado)."""
    if not items:
        return False, []
    import persistencia_json
    ruta = ruta_estado or RUTA_ESTADO
    data = {}
    if ruta:
        data, _ = persistencia_json.leer_json_seguro(
            ruta, dict, tipo_esperado=dict, respaldar_corrupto=True
        )
    reg = data.get("alertas_terminos_notificadas")
    reg = dict(reg) if isinstance(reg, dict) else {}
    pendientes = filtrar_alertas_terminos_nuevas(
        items, registro_previo=reg, ahora=ahora, cooldown_horas=cooldown_horas
    )
    if not pendientes:
        return False, []
    lineas = [
        (x.get("texto") or _formatear_alerta_termino(x)) if isinstance(x, dict) else str(x)
        for x in pendientes[:4]
    ]
    if not _notificar_escritorio("⏳ Términos Procesales", "\n".join(lineas)):
        return False, []
    tz_bog = calendario_judicial.TZ_BOGOTA
    ref = ahora if isinstance(ahora, datetime) else calendario_judicial.ahora_bogota()
    if ref.tzinfo is not None:
        ref = ref.astimezone(tz_bog)
    else:
        ref = ref.replace(tzinfo=tz_bog)
    marca = ref.isoformat()
    marcas_nuevas = {}
    for x in pendientes:
        clave = _clave_alerta_termino(x) if isinstance(x, dict) else str(x or "").strip()
        if clave:
            marcas_nuevas[clave] = marca
    if ruta:
        def _actualizar_reg(est):
            reg_actual = est.get("alertas_terminos_notificadas")
            reg_actual = dict(reg_actual) if isinstance(reg_actual, dict) else {}
            reg_actual.update(marcas_nuevas)
            est["alertas_terminos_notificadas"] = reg_actual

        try:
            persistencia_json.actualizar_json_atomico(
                ruta,
                _actualizar_reg,
                dict,
                tipo_esperado=dict,
                respaldar_corrupto=True,
            )
        except Exception as exc:
            print(
                f"[vigilancia_rama] Error guardando cooldown de alertas de términos: {exc.__class__.__name__}: {exc}",
                file=sys.stderr,
            )
    return True, pendientes


def _recopilar_alertas_terminos(persistir=True):
    """Evalúa términos procesales sin generar .md ni .docx y devuelve alertas legibles (vencidos + próximos)."""
    proximos, todos = terminos_rama.evaluar_alertas(umbral_dias=2, persistir=persistir)
    items = _items_alerta_terminos_relevantes(todos or proximos, umbral_dias=2)
    alertas = [_formatear_alerta_termino(item) for item in items]
    return True, alertas, todos


def _persistir_estado_vigilancia(estado):
    import gestion_radicados

    with gestion_radicados.bloqueo_radicados(RUTA_JSON):
        activos = gestion_radicados.radicados_activos()
        resultado = dict(estado)
        resultado["procesos_activos"] = len(activos)
        resultado["hallazgos_nuevos"] = [
            item for item in estado.get("hallazgos_nuevos", [])
            if isinstance(item, dict) and re.sub(r"\D", "", str(item.get("radicado", ""))) in activos
        ]
        resultado["novedades_pendientes"] = [
            item for item in estado.get("novedades_pendientes", [])
            if isinstance(item, dict) and re.sub(r"\D", "", str(item.get("radicado", ""))) in activos
        ]
        resultado["novedades_pendientes_count"] = len(resultado["novedades_pendientes"])
        resultado["radicados_pendientes"] = [
            rad for rad in estado.get("radicados_pendientes", [])
            if re.sub(r"\D", "", str(rad)) in activos
        ]
        resultado["radicados_no_confirmados"] = [
            rad for rad in estado.get("radicados_no_confirmados", [])
            if re.sub(r"\D", "", str(rad)) in activos
        ]
        resultado["procesos_no_confirmados"] = [
            item for item in estado.get("procesos_no_confirmados", [])
            if isinstance(item, dict) and re.sub(r"\D", "", str(item.get("radicado", ""))) in activos
        ]
        resultado["descargas_pendientes"] = [
            pendiente for pendiente in estado.get("descargas_pendientes", [])
            if re.sub(r"\D", "", str(pendiente).split("|", 1)[0]) in activos
        ]
        ocr_pend_activos = [
            item for item in estado.get("pdfs_ocr_pendientes", [])
            if isinstance(item, dict) and re.sub(r"\D", "", str(item.get("radicado", ""))) in activos
        ]
        resultado["pdfs_ocr_pendientes"] = ocr_pend_activos
        resultado["pdfs_ocr_pendientes_count"] = len(ocr_pend_activos)
        _, alertas, todos_term = _recopilar_alertas_terminos(persistir=False)
        items_alerta = _items_alerta_terminos_relevantes(todos_term, umbral_dias=2)
        resultado["alertas_terminos"] = alertas[:8]
        resultado["alertas_terminos_items"] = [_serializar_item_alerta_termino(it) for it in items_alerta[:8]]
        ruta_xlsx, total, con_nov, meta = exportar_excel_publicaciones(
            resultado["hallazgos_nuevos"], retornar_meta=True
        )
        resultado["excel_generado"] = ruta_xlsx or ""
        resultado["total_excel"] = total
        resultado["con_novedad_excel"] = con_nov
        resultado["resumen_excel"] = meta

        import persistencia_json

        def _mutar_estado(prev_est):
            if isinstance(prev_est, dict):
                for clave_pres in (
                    "alertas_terminos_notificadas",
                    "ultimo_aviso_atraso_ts",
                    "fallos_consecutivos_fondo",
                    "novedades_vistas",
                ):
                    if clave_pres not in resultado and clave_pres in prev_est:
                        resultado[clave_pres] = prev_est[clave_pres]
            return resultado

        persistencia_json.actualizar_json_atomico(
            RUTA_ESTADO,
            _mutar_estado,
            dict,
            tipo_esperado=dict,
            respaldar_corrupto=True,
            indent=2,
            ensure_ascii=False,
        )

    return resultado


def construir_pdfs_ocr_pendientes(procesos):
    """Extrae solo metadatos operativos mínimos de PDFs con OCR pendiente (sin titulo, enlace ni nombres de partes)."""
    salida = []
    vistos = set()
    for p in procesos or []:
        if not isinstance(p, dict) or p.get("activo", True) is False:
            continue
        rad = str(p.get("radicado") or "").strip()
        for it in p.get("pdfs_ocr_pendientes") or []:
            if not isinstance(it, dict):
                continue
            reg = {
                "radicado": rad,
                "paginas": int(it.get("paginas") or 0),
                "motivo": str(it.get("motivo") or "tamano").strip(),
            }
            if it.get("ruta"):
                reg["ruta"] = str(it.get("ruta")).strip()
            clave = (rad, reg.get("ruta", ""), reg["paginas"], reg["motivo"])
            if clave not in vistos:
                vistos.add(clave)
                salida.append(reg)
    return salida


def construir_procesos_no_confirmados(procesos):
    """Extrae los procesos activos que quedaron sin confirmar (tras 3 fallos) con su nombre y desde cuándo no se verifican."""
    salida = []
    for p in procesos or []:
        if not isinstance(p, dict) or p.get("activo", True) is False:
            continue
        if p.get("estado_consulta") != "error_portal":
            continue
        rad = str(p.get("radicado") or "").strip()
        nom = str(p.get("nombre") or rad or "Proceso").strip()
        desde = str(
            p.get("sin_verificar_desde")
            or p.get("ultima_verificacion")
            or "sin verificación previa"
        ).strip()
        salida.append({
            "radicado": rad,
            "nombre": nom,
            "sin_verificar_desde": desde,
        })
    return salida


def formatear_alerta_no_confirmados(procesos_no_confirmados):
    """Construye texto legible de alerta nombrando cada proceso no confirmado y desde cuándo no se verifica."""
    items = [x for x in (procesos_no_confirmados or []) if isinstance(x, dict)]
    if not items:
        return ""
    partes = [
        f"{x.get('nombre') or x.get('radicado') or 'Proceso'} (no se verifica desde {x.get('sin_verificar_desde') or x.get('desde') or 'sin verificación previa'})"
        for x in items
    ]
    if len(partes) == 1:
        return f"Proceso sin confirmar: {partes[0]}"
    return f"{len(partes)} procesos sin confirmar: " + "; ".join(partes)


def _estado_ciclo_en_curso():
    if os.path.exists(RUTA_ESTADO):
        try:
            with open(RUTA_ESTADO, encoding="utf-8") as f_est:
                est_prev = json.load(f_est)
            est_prev["en_curso"] = True
            est_prev["omitido_por_ciclo_activo"] = True
            est_prev["aviso"] = "Otra copia ya está vigilando"
            return est_prev
        except Exception:
            pass
    return {
        "revisar_ok": False,
        "en_curso": True,
        "omitido_por_ciclo_activo": True,
        "aviso": "Otra copia ya está vigilando",
        "hallazgos_nuevos": [],
        "resumen_excel": {"errores_portal": 0},
    }


def ciclo_vigilancia(
    notificar=True,
    forzar_completo=False,
    solo_pendientes=False,
    esperas_reintento_ciclo=None,
    sleep_fn=time.sleep,
    presupuesto_pared_s=None,
    radicados_filtro=None,
):
    if not _LOCK_CICLO_MEMORIA.acquire(blocking=False):
        return _estado_ciclo_en_curso()
    candado = None
    try:
        os.makedirs(os.path.dirname(RUTA_LOCK) or ".", exist_ok=True)
        candado = open(RUTA_LOCK, "a+", encoding="utf-8")
        try:
            plataforma.bloquear(candado, no_bloquear=True)
        except (BlockingIOError, OSError):
            candado.close()
            candado = None
            return _estado_ciclo_en_curso()
        try:
            candado.seek(0)
            candado.truncate()
            candado.write(json.dumps({"pid": os.getpid(), "inicio": datetime.now().isoformat()}))
            candado.flush()
        except Exception:
            pass
        return _ciclo_vigilancia_bloqueado(
            notificar=notificar,
            forzar_completo=forzar_completo,
            solo_pendientes=solo_pendientes,
            esperas_reintento_ciclo=esperas_reintento_ciclo,
            sleep_fn=sleep_fn,
            presupuesto_pared_s=presupuesto_pared_s,
            radicados_filtro=radicados_filtro,
        )
    finally:
        if candado is not None:
            try:
                plataforma.desbloquear(candado)
            except Exception:
                pass
            candado.close()
        _LOCK_CICLO_MEMORIA.release()


def _radicados_con_reintento_ciclo(procesos):
    return [
        str(p.get("radicado") or "").strip()
        for p in (procesos or [])
        if isinstance(p, dict)
        and p.get("activo", True) is not False
        and str(p.get("radicado") or "").strip()
        and (
            p.get("estado_consulta") == "reintento_pendiente"
            or (
                p.get("estado_consulta") == "error_portal"
                and int(p.get("fallos_consecutivos", 0) or 0) < 3
            )
        )
    ]


CPNU_TIMEOUT_S = 15
CPNU_TTL_S = 900
CPNU_MAX_PAGINAS = 2
CPNU_PACING_RANGO_S = (0.35, 0.75)


def _es_fallo_breaker_cpnu(res):
    """Indica si el fallo CPNU debe contabilizarse en el disyuntor (503/429/timeout/red)."""
    if not isinstance(res, dict) or res.get("ok"):
        return False
    diag = res.get("diagnostico") or {}
    cod = diag.get("codigo_http")
    if cod in (429, 500, 502, 503, 504, 408):
        return True
    if diag.get("es_timeout") or diag.get("transitorio"):
        return True
    txt = f"{res.get('causa_real') or ''} {res.get('error') or ''}".lower()
    return any(k in txt for k in (
        "503", "502", "504", "429", "timeout", "timed out", "tiempo",
        "connection", "conexión", "conexion", "temporarily unavailable",
        "too many requests", "service unavailable",
    ))


def _compactar_actuacion_cpnu(act, fecha_consulta=""):
    if not isinstance(act, dict):
        return None
    return {
        "fecha_actuacion": str(act.get("fecha_actuacion") or "").strip()[:10],
        "actuacion": str(act.get("actuacion") or "").strip()[:240],
        "anotacion": str(act.get("anotacion") or "").strip()[:400],
        "fecha_registro": str(act.get("fecha_registro") or "").strip()[:10],
        "con_documentos": bool(act.get("con_documentos")),
        "id_reg_actuacion": str(act.get("id_reg_actuacion") or "").strip(),
        "fecha_consulta": fecha_consulta,
    }


def _consultar_cpnu_procesos(
    procesos,
    ruta_db=None,
    ttl_segundos=CPNU_TTL_S,
    timeout=CPNU_TIMEOUT_S,
    max_paginas=CPNU_MAX_PAGINAS,
    fetcher_json=None,
    guardar_radicados=True,
    ruta_radicados=None,
    forzar_completo=False,
    breaker=None,
    pacing_rango=CPNU_PACING_RANGO_S,
    sleep_fn=time.sleep,
    rng_fn=random.uniform,
    clock_fn=None,
):
    """Consulta CPNU v2 de forma acotada y con caché SQLite/memoria para procesos activos de 23 dígitos.

    Aplica disyuntor por fuente ("cpnu") y pacing suave solo entre llamadas de red reales.
    Nunca bloquea ni rompe el ciclo si CPNU está lento o caído.
    """
    import cpnu_cache
    import gestion_radicados

    breaker_eff = breaker if breaker is not None else resiliencia.BREAKER_FUENTES
    ahora_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    por_radicado = {}
    errores = []
    consultados = 0
    cache_hits = 0
    omitidos_breaker = 0
    breaker_abierto = False
    hubo_llamada_red_previa = False

    def _aplicar_pacing_si_corresponde():
        if not hubo_llamada_red_previa:
            return
        if not pacing_rango or len(pacing_rango) != 2:
            return
        lo, hi = float(pacing_rango[0] or 0.0), float(pacing_rango[1] or 0.0)
        if hi < lo:
            lo, hi = hi, lo
        if hi <= 0.0:
            return
        espera = max(0.0, float(rng_fn(lo, hi)))
        if espera > 0.0:
            sleep_fn(espera)

    for p in (procesos or []):
        if not isinstance(p, dict) or p.get("activo", True) is False:
            continue
        rad_raw = str(p.get("radicado") or "").strip()
        rad_dig = re.sub(r"\D", "", rad_raw)
        if len(rad_dig) != 23:
            continue

        if breaker_eff.esta_abierto("cpnu"):
            breaker_abierto = True
            omitidos_breaker += 1
            rest_b = breaker_eff.segundos_restantes("cpnu")
            msg_b = f"CPNU degradado temporalmente (disyuntor abierto; {rest_b:.0f}s restantes)"
            errores.append({"radicado": rad_raw or rad_dig, "error": msg_b})
            por_radicado[rad_dig] = {
                "ok": False,
                "degradado": True,
                "circuit_breaker_abierto": True,
                "estado_cpnu": "cpnu_degradado_temporal",
                "proceso_privado": False,
                "nota": msg_b,
                "error": msg_b,
                "desde_cache": False,
                "total_cache": 0,
                "fecha_consulta": ahora_iso,
                "ultima_actuacion_cpnu": None,
                "ultimas_actuaciones_cpnu": [],
                "nuevas_cpnu": [],
            }
            continue

        # Evitar pacing si ya hay hit en caché de memoria o SQLite (TTL corto/vigente)
        consultados += 1
        ttl_eff = 0 if forzar_completo else float(ttl_segundos or 0.0)
        kw_cpnu = {
            "fetcher_json": fetcher_json,
            "ruta_db": ruta_db,
            "ttl_segundos": ttl_eff,
            "max_paginas": max_paginas,
            "forzar_completo": forzar_completo,
            "timeout": timeout,
            "max_intentos": 1,
        }
        if clock_fn is not None:
            kw_cpnu["clock_fn"] = clock_fn

        tiene_cache_vigente = (
            not forzar_completo
            and ttl_eff > 0.0
            and (
                cpnu_cache.tiene_cache_memoria_valida(
                    rad_dig,
                    ruta_db=ruta_db,
                    max_paginas=max_paginas,
                    clock_fn=clock_fn,
                )
                or cpnu_cache.tiene_cache_sqlite_valida(
                    rad_dig,
                    ruta_db=ruta_db,
                    ttl_segundos=ttl_eff,
                )
            )
        )
        if not tiene_cache_vigente:
            _aplicar_pacing_si_corresponde()
        try:
            res = cpnu_cache.consultar_cpnu_incremental(rad_dig, **kw_cpnu)
        except Exception as exc:
            err_txt = f"{type(exc).__name__}: {exc}"
            res = {
                "ok": False,
                "degradado": True,
                "error": err_txt,
                "causa_real": err_txt,
                "actuaciones": [],
                "desde_cache": False,
                "total_cache": 0,
            }

        es_cache_hit = bool(
            res.get("desde_cache") or res.get("desde_cache_memoria") or res.get("desde_cache_sqlite")
        )
        if es_cache_hit and res.get("ok"):
            cache_hits += 1
        else:
            hubo_llamada_red_previa = True
            if res.get("ok") or res.get("proceso_privado"):
                breaker_eff.registrar_exito("cpnu")
            elif _es_fallo_breaker_cpnu(res):
                if breaker_eff.registrar_fallo("cpnu"):
                    breaker_abierto = True

        acts = res.get("actuaciones") or []
        nuevas_cpnu = [
            c for c in (_compactar_actuacion_cpnu(a, fecha_consulta=ahora_iso) for a in (res.get("nuevas") or []))
            if c
        ]
        ult_compacta = _compactar_actuacion_cpnu(acts[0], fecha_consulta=ahora_iso) if acts else None
        ultimas_3 = [c for c in (_compactar_actuacion_cpnu(a, fecha_consulta=ahora_iso) for a in acts[:3]) if c]
        es_privado = bool(res.get("proceso_privado") or str(res.get("estado") or "").strip().lower() == "proceso_privado")
        cpnu_nota = str(res.get("nota") or res.get("mensaje_usuario") or "").strip()
        if es_privado:
            estado_cpnu = "proceso_privado"
            err_msg = ""
        elif not res.get("ok"):
            estado_cpnu = "error_cpnu"
            err_msg = str(res.get("causa_real") or res.get("error") or "Error consultando CPNU").strip()
            errores.append({"radicado": rad_raw or rad_dig, "error": err_msg})
        elif ult_compacta:
            estado_cpnu = "ok"
            err_msg = ""
        else:
            estado_cpnu = "sin_resultados"
            err_msg = ""

        por_radicado[rad_dig] = {
            "ok": True if es_privado else bool(res.get("ok")),
            "degradado": False if es_privado else bool(res.get("degradado") or not res.get("ok")),
            "estado_cpnu": estado_cpnu,
            "proceso_privado": es_privado,
            "nota": cpnu_nota,
            "error": err_msg,
            "desde_cache": bool(res.get("desde_cache")),
            "total_cache": int(res.get("total_cache") or len(acts)),
            "fecha_consulta": ahora_iso,
            "ultima_actuacion_cpnu": ult_compacta,
            "ultimas_actuaciones_cpnu": ultimas_3,
            "nuevas_cpnu": nuevas_cpnu,
        }

    if guardar_radicados and por_radicado:
        ruta_obj = ruta_radicados or RUTA_JSON
        with gestion_radicados.bloqueo_radicados(ruta_obj) as ruta_segura:
            datos = gestion_radicados.cargar_db(ruta_segura)
            if isinstance(datos, dict) and isinstance(datos.get("procesos"), list):
                cambio = False
                for p in datos["procesos"]:
                    if not isinstance(p, dict):
                        continue
                    rad_dig = re.sub(r"\D", "", str(p.get("radicado") or ""))
                    info_c = por_radicado.get(rad_dig)
                    if not info_c:
                        continue
                    p["estado_cpnu"] = info_c["estado_cpnu"]
                    p["proceso_privado_cpnu"] = bool(info_c["proceso_privado"])
                    p["cpnu_nota"] = info_c["nota"]
                    p["cpnu_ultima_consulta"] = info_c["fecha_consulta"]
                    p["cpnu_error"] = info_c["error"]
                    p["cpnu_desde_cache"] = info_c["desde_cache"]
                    if info_c["ultima_actuacion_cpnu"]:
                        ult_reg = dict(info_c["ultima_actuacion_cpnu"])
                        ult_reg["estado_consulta"] = info_c["estado_cpnu"]
                        ult_reg["proceso_privado"] = bool(info_c["proceso_privado"])
                        ult_reg["nota"] = info_c["nota"]
                        ult_reg["error"] = info_c["error"]
                        p["ultima_actuacion_cpnu"] = ult_reg
                        p["ultimas_actuaciones_cpnu"] = info_c["ultimas_actuaciones_cpnu"]
                    elif isinstance(p.get("ultima_actuacion_cpnu"), dict):
                        p["ultima_actuacion_cpnu"]["estado_consulta"] = info_c["estado_cpnu"]
                        p["ultima_actuacion_cpnu"]["proceso_privado"] = bool(info_c["proceso_privado"])
                        p["ultima_actuacion_cpnu"]["nota"] = info_c["nota"]
                        p["ultima_actuacion_cpnu"]["error"] = info_c["error"]
                        p["ultima_actuacion_cpnu"]["fecha_consulta"] = info_c["fecha_consulta"]
                    else:
                        p["ultima_actuacion_cpnu"] = {
                            "fecha_actuacion": "",
                            "actuacion": "",
                            "anotacion": "",
                            "fecha_registro": "",
                            "fecha_consulta": info_c["fecha_consulta"],
                            "estado_consulta": info_c["estado_cpnu"],
                            "proceso_privado": bool(info_c["proceso_privado"]),
                            "nota": info_c["nota"],
                            "error": info_c["error"],
                        }
                    cambio = True
                if cambio:
                    gestion_radicados.guardar_db(datos, ruta=ruta_segura, _ya_bloqueado=True)

    return {
        "ok": len(errores) == 0,
        "degradado": len(errores) > 0,
        "consultados": consultados,
        "con_error": len(errores),
        "cache_hits": cache_hits,
        "omitidos_breaker": omitidos_breaker,
        "circuit_breaker_abierto": breaker_abierto,
        "por_radicado": por_radicado,
        "errores": errores,
    }


def _filtrar_procesos_selectivo(procesos, solo_pendientes=False, radicados_filtro=None):
    """Filtra procesos para reintento selectivo sin volver a consultar los que ya dieron OK."""
    activos = [
        p for p in (procesos or [])
        if isinstance(p, dict)
        and p.get("activo", True) is not False
        and str(p.get("radicado") or "").strip()
    ]
    rads_exp = {
        str(r).strip() for r in (radicados_filtro or [])
        if str(r).strip()
    }
    if rads_exp:
        return [p for p in activos if str(p.get("radicado") or "").strip() in rads_exp]
    if solo_pendientes:
        return [
            p for p in activos
            if p.get("estado_consulta") in ("error_portal", "reintento_pendiente", "revision_parcial")
        ]
    return activos


def _construir_resumen_fuentes(
    *,
    ok_rev,
    total_activos,
    completos_n,
    parciales_n,
    no_conf_eff,
    causa_real_ciclo,
    res_cpnu,
    cpnu_ok,
    causa_cpnu,
    rad_pendientes_portal,
    total_objetivo=None,
    es_reintento_selectivo=False,
):
    """Construye resumen estructurado por fuente (retrocompatible) para estado y bitácora."""
    total_obj = int(total_objetivo) if total_objetivo is not None else int(total_activos)
    if not ok_rev or (total_obj > 0 and no_conf_eff >= total_obj):
        est_pub = "error"
    elif no_conf_eff > 0 or parciales_n > 0:
        est_pub = "parcial"
    else:
        est_pub = "ok"
    return {
        "total_objetivo": total_obj,
        "es_reintento_selectivo": bool(es_reintento_selectivo),
        "publicaciones": {
            "estado": est_pub,
            "ok": bool(ok_rev and no_conf_eff == 0),
            "completos": int(completos_n),
            "parciales": int(parciales_n),
            "no_confirmadas": int(no_conf_eff),
            "total_objetivo": total_obj,
            "error": "" if est_pub == "ok" else str(causa_real_ciclo or ""),
        },
        "cpnu": {
            "estado": (
                "degradado_temporal"
                if (res_cpnu or {}).get("circuit_breaker_abierto")
                else ("ok" if cpnu_ok else "degradado")
            ),
            "ok": bool(cpnu_ok),
            "consultados": int((res_cpnu or {}).get("consultados") or 0),
            "con_error": int((res_cpnu or {}).get("con_error") or 0),
            "desde_cache": int((res_cpnu or {}).get("cache_hits") or 0),
            "omitidos_breaker": int((res_cpnu or {}).get("omitidos_breaker") or 0),
            "breaker_abierto": bool((res_cpnu or {}).get("circuit_breaker_abierto")),
            "total_objetivo": total_obj,
            "error": str(causa_cpnu or ""),
        },
        "radicados_pendientes_publicaciones": list(rad_pendientes_portal or []),
    }


def _ciclo_vigilancia_bloqueado(
    notificar=True,
    forzar_completo=False,
    solo_pendientes=False,
    esperas_reintento_ciclo=None,
    sleep_fn=None,
    presupuesto_pared_s=None,
    radicados_filtro=None,
):
    del esperas_reintento_ciclo, sleep_fn  # Sin sleep bloqueante en el ciclo activo
    import persistencia_json

    est_prev, _ = persistencia_json.leer_json_seguro(
        RUTA_ESTADO, dict, tipo_esperado=dict, respaldar_corrupto=False
    )
    est_prev = est_prev if isinstance(est_prev, dict) else {}
    pendientes_prev = [
        dict(x) for x in (est_prev.get("novedades_pendientes") or [])
        if isinstance(x, dict)
    ]
    vistas_prev = [
        str(v) for v in (est_prev.get("novedades_vistas") or [])
        if str(v).strip()
    ]

    presupuesto_eff = _presupuesto_pared_ciclo(presupuesto_pared_s)
    limite_pared = time.time() + presupuesto_eff

    # 1. Revisar publicaciones en el portal (sin bloqueos sleep(120); si queda parcial, el siguiente tick continúa desde caché)
    rads_filtro_limpios = [
        str(r).strip() for r in (radicados_filtro or [])
        if str(r).strip()
    ]
    es_reintento_selectivo = bool(solo_pendientes or rads_filtro_limpios)
    rads_objetivo_list = []
    rads_objetivo_set = set()
    if es_reintento_selectivo:
        procesos_pre_rev = cargar_procesos()
        rads_objetivo_list = [
            str(p.get("radicado") or "").strip()
            for p in _filtrar_procesos_selectivo(
                procesos_pre_rev,
                solo_pendientes=solo_pendientes,
                radicados_filtro=rads_filtro_limpios,
            )
            if str(p.get("radicado") or "").strip()
        ]
        rads_objetivo_set = set(rads_objetivo_list)
    if rads_filtro_limpios:
        args_rev = ["--radicados", ",".join(rads_filtro_limpios)]
    elif solo_pendientes:
        args_rev = ["--solo-pendientes"]
    else:
        args_rev = []
    restante_ini = limite_pared - time.time()
    if restante_ini <= 0:
        ok_rev, salida_rev = False, "Tiempo máximo global agotado antes de iniciar revisión"
    else:
        ok_rev, salida_rev = _ejecutar_script(
            "revisar_rama.py",
            args=args_rev,
            timeout=min(720.0, restante_ini),
            deadline_pared=limite_pared,
        )

    procesos_post_rev = cargar_procesos()

    # 1b. Consultar últimas actuaciones en CPNU (con caché SQLite/memoria, disyuntor y timeout acotado)
    procesos_cpnu_obj = (
        []
        if (es_reintento_selectivo and not rads_objetivo_list)
        else _filtrar_procesos_selectivo(
            procesos_post_rev,
            solo_pendientes=False if es_reintento_selectivo else solo_pendientes,
            radicados_filtro=rads_objetivo_list if es_reintento_selectivo else rads_filtro_limpios,
        )
    )
    try:
        res_cpnu = _consultar_cpnu_procesos(
            procesos_cpnu_obj,
            ttl_segundos=0 if forzar_completo else CPNU_TTL_S,
            forzar_completo=forzar_completo,
            timeout=CPNU_TIMEOUT_S,
        )
        procesos_post_rev = cargar_procesos()
    except Exception as exc_cpnu:
        res_cpnu = {
            "ok": False,
            "degradado": True,
            "consultados": 0,
            "con_error": 1,
            "cache_hits": 0,
            "omitidos_breaker": 0,
            "circuit_breaker_abierto": False,
            "por_radicado": {},
            "errores": [{"radicado": "", "error": f"{type(exc_cpnu).__name__}: {exc_cpnu}"}],
        }

    # Fuente única de verdad (1C): solo avances reales nuevos (PDF verificados + CPNU), nunca hallazgos históricos
    hallazgos = _extraer_avances_nuevos_ciclo(
        procesos_post_rev,
        res_cpnu,
        vistas_prev=vistas_prev,
        pendientes_prev=pendientes_prev,
    )

    # Lista única acumulada novedades_pendientes (sin límite arbitrario de 24 h; persiste hasta revisión del usuario)
    novedades_pendientes_map = {}
    for it in pendientes_prev:
        cl = str(it.get("clave") or "").strip() or _clave_novedad_pendiente(
            it.get("radicado"), it.get("fuente"), it.get("fecha_publicacion") or it.get("fecha"), it.get("titulo")
        )
        if cl and cl not in set(vistas_prev):
            novedades_pendientes_map[cl] = dict(it, clave=cl)
    for it in hallazgos:
        cl = str(it.get("clave") or "").strip()
        if cl:
            novedades_pendientes_map[cl] = dict(it)
    novedades_pendientes = ordenar_por_fecha_reciente(list(novedades_pendientes_map.values()))

    # 2. Descargar PDFs vía Playwright SOLO para avances_nuevos recientes (<= 7 días hábiles); nunca históricos
    chk_desc_prev = degradacion_servicios.obtener_checkpoint("vigilancia_rama:descargas")
    pend_desc_prev = []
    for item_p in (chk_desc_prev or {}).get("pendientes") or []:
        if isinstance(item_p, str) and "|" in item_p:
            r_p, f_p = item_p.split("|", 1)
            cand_p = {"radicado": r_p, "fecha": f_p, "fecha_publicacion": f_p, "fuente": "Publicaciones"}
            if es_avance_reciente_descargable(cand_p):
                pend_desc_prev.append(cand_p)

    cola_descargas = [h for h in hallazgos if es_avance_reciente_descargable(h)] + pend_desc_prev
    hubo_descargas = False
    ok_desc = True
    descargas_fallidas = []
    descargas_ok = []
    diag_desc = None
    if cola_descargas:
        hubo_descargas = True
        vistas_desc = set()
        for h in cola_descargas:
            clave_d = (h.get("radicado", ""), h.get("fecha", ""))
            if not clave_d[0] or clave_d in vistas_desc:
                continue
            vistas_desc.add(clave_d)
            token_d = f"{clave_d[0]}|{clave_d[1]}"
            consulta_d = f"Descarga el auto del radicado {clave_d[0]}" + (f" del {clave_d[1]}" if clave_d[1] else "")
            ok_i, sal_i = _ejecutar_script("descargar_rama.py", args=[consulta_d], timeout=320)
            es_sin_suelta = False
            if sal_i:
                try:
                    pos_json = sal_i.find("{")
                    if pos_json >= 0:
                        obj_sal = json.loads(sal_i[pos_json:])
                        es_sin_suelta = bool(isinstance(obj_sal, dict) and obj_sal.get("sin_providencia_suelta"))
                except Exception:
                    es_sin_suelta = "no tiene providencia suelta" in sal_i.lower()
            if ok_i or es_sin_suelta:
                descargas_ok.append(token_d)
            else:
                ok_desc = False
                descargas_fallidas.append(token_d)
                diag_desc = degradacion_servicios.diagnosticar_fallo_externo(sal_i or "Fallo descargando providencia", servicio="descarga")

    if descargas_fallidas:
        degradacion_servicios.guardar_checkpoint(
            "vigilancia_rama:descargas",
            servicio="descarga",
            pendientes=descargas_fallidas,
            completados=descargas_ok,
            diagnostico=diag_desc or {},
        )
    elif chk_desc_prev:
        degradacion_servicios.limpiar_checkpoint("vigilancia_rama:descargas")

    # 3. Evaluar términos y clasificar conteos reales (completos vs parciales vs no confirmados)
    hubo_terminos = True
    try:
        ok_term, alertas_terminos, _ = _recopilar_alertas_terminos()
    except Exception:
        ok_term, alertas_terminos = False, []

    activos_post = [
        p for p in procesos_post_rev
        if isinstance(p, dict) and p.get("activo", True) is not False
    ]
    if es_reintento_selectivo:
        procesos_objetivo = [
            p for p in activos_post
            if str(p.get("radicado") or "").strip() in rads_objetivo_set
        ]
    else:
        procesos_objetivo = activos_post
    total_activos = len(activos_post)
    total_objetivo = len(procesos_objetivo)
    no_conf_procs = [
        p for p in procesos_objetivo
        if p.get("estado_consulta") in ("error_portal", "reintento_pendiente")
    ]
    parciales_procs = [
        p for p in procesos_objetivo
        if p.get("estado_consulta") == "revision_parcial"
        or (
            p.get("estado_consulta") in ("ok_con_resultados", "ok_sin_resultados", "posible_coincidencia")
            and bool(p.get("pdfs_ocr_pendientes"))
        )
    ]
    completos_n = max(0, total_objetivo - len(no_conf_procs) - len(parciales_procs))
    parciales_n = len(parciales_procs)
    no_conf_eff = len(no_conf_procs)

    rad_pendientes_portal = [
        str(p.get("radicado") or "").strip()
        for p in (no_conf_procs + parciales_procs)
        if str(p.get("radicado") or "").strip()
    ]
    procesos_no_conf = construir_procesos_no_confirmados(procesos_post_rev)
    radicados_no_conf = [x["radicado"] for x in procesos_no_conf]
    pdfs_ocr_pend = construir_pdfs_ocr_pendientes(procesos_post_rev)
    reintentos_pend_n = sum(
        1 for p in procesos_objetivo
        if p.get("estado_consulta") == "reintento_pendiente"
    )
    cpnu_ok = bool(res_cpnu.get("ok", True))
    cpnu_degradado = bool(res_cpnu.get("degradado"))
    causa_cpnu = ""
    if not cpnu_ok:
        err0 = (res_cpnu.get("errores") or [{}])[0]
        causa_cpnu = str(err0.get("error") or "CPNU sin respuesta o con timeout").strip()

    hay_presupuesto_local = any(
        bool(p.get("presupuesto_agotado")) or str(p.get("causa_parcial") or "").strip().lower() == "presupuesto_agotado"
        for p in parciales_procs
    )
    hay_error_portal = (not ok_rev) or (no_conf_eff > 0) or (not cpnu_ok)
    presupuesto_agotado_ciclo = bool(hay_presupuesto_local and not hay_error_portal)

    causa_real_ciclo = ""
    if not ok_rev:
        diag_rev = degradacion_servicios.diagnosticar_fallo_externo(
            salida_rev or "Fallo al ejecutar revisar_rama.py", servicio="rama_portal"
        )
        causa_real_ciclo = diag_rev["causa_real"]
    elif presupuesto_agotado_ciclo:
        causa_real_ciclo = (
            "presupuesto_agotado: límite de tiempo local leyendo PDFs del despacho "
            "(el portal respondió; el siguiente ciclo continuará desde caché)."
        )
    elif no_conf_procs:
        det_nc = next(
            (
                (p.get("causa_degradacion") or p.get("detalle_estado"))
                for p in no_conf_procs
                if (p.get("causa_degradacion") or p.get("detalle_estado"))
            ),
            "Sin respuesta confirmada del portal.",
        )
        causa_real_ciclo = degradacion_servicios.diagnosticar_fallo_externo(det_nc, servicio="rama_portal")["causa_real"]
    elif parciales_procs:
        det_p = next(
            (
                (p.get("causa_parcial") or p.get("detalle_estado"))
                for p in parciales_procs
                if (p.get("causa_parcial") or p.get("detalle_estado"))
            ),
            "Revisión parcial en el despacho.",
        )
        causa_real_ciclo = limpiar_jerga_detalle_rama(det_p)
    elif not ok_desc and diag_desc:
        causa_real_ciclo = diag_desc["causa_real"]

    if not cpnu_ok and causa_cpnu:
        if causa_real_ciclo:
            causa_real_ciclo = f"Publicaciones Procesales: {causa_real_ciclo} | CPNU falló: {causa_cpnu}"
        else:
            causa_real_ciclo = f"Publicaciones Procesales respondió, pero CPNU falló: {causa_cpnu}"
    elif causa_real_ciclo and hay_error_portal and cpnu_ok and int(res_cpnu.get("consultados") or 0) > 0:
        causa_real_ciclo = f"CPNU respondió, pero Publicaciones Procesales falló: {causa_real_ciclo}"

    if not ok_rev or (total_objetivo > 0 and no_conf_eff >= total_objetivo):
        estado_rev = "error_externo"
        motivo_ciclo = "error_portal"
    elif presupuesto_agotado_ciclo:
        estado_rev = "parcial"
        motivo_ciclo = "presupuesto_agotado"
    elif no_conf_eff > 0 or not cpnu_ok:
        estado_rev = "parcial"
        motivo_ciclo = "error_portal"
    elif parciales_n > 0 or pdfs_ocr_pend or not ok_desc:
        estado_rev = "parcial"
        motivo_ciclo = "ocr_pendiente" if pdfs_ocr_pend else "parcial"
    elif len(hallazgos) > 0:
        estado_rev = "novedades"
        motivo_ciclo = "novedades"
    else:
        estado_rev = "ok"
        motivo_ciclo = "ok"

    degradado_ciclo = estado_rev in ("error_externo", "parcial")
    revisar_ok_ciclo = bool(ok_rev and cpnu_ok and no_conf_eff == 0 and parciales_n == 0 and not pdfs_ocr_pend)
    resumen_fuentes = _construir_resumen_fuentes(
        ok_rev=ok_rev,
        total_activos=total_activos,
        completos_n=completos_n,
        parciales_n=parciales_n,
        no_conf_eff=no_conf_eff,
        causa_real_ciclo=causa_real_ciclo,
        res_cpnu=res_cpnu,
        cpnu_ok=cpnu_ok,
        causa_cpnu=causa_cpnu,
        rad_pendientes_portal=rad_pendientes_portal,
        total_objetivo=total_objetivo,
        es_reintento_selectivo=es_reintento_selectivo,
    )
    estado = {
        "ultima_revision": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "procesos_activos": total_activos,
        "total_objetivo": total_objetivo,
        "es_reintento_selectivo": es_reintento_selectivo,
        "completos": completos_n,
        "parciales": parciales_n,
        "no_confirmadas": no_conf_eff,
        "estado_revision": estado_rev,
        "motivo_ciclo": motivo_ciclo,
        "presupuesto_agotado": presupuesto_agotado_ciclo,
        "revisar_ok": revisar_ok_ciclo,
        "descargar_ok": ok_desc,
        "terminos_ok": ok_term,
        "cpnu_ok": cpnu_ok,
        "cpnu_degradado": cpnu_degradado,
        "cpnu_errores_count": int(res_cpnu.get("con_error") or 0),
        "cpnu_consultados_count": int(res_cpnu.get("consultados") or 0),
        "resumen_fuentes": resumen_fuentes,
        "degradado": degradado_ciclo,
        "reanudable": bool(rad_pendientes_portal or descargas_fallidas or not ok_rev or pdfs_ocr_pend),
        "procesos_con_fallo_count": len(rad_pendientes_portal),
        "procesos_no_confirmados_count": len(procesos_no_conf),
        "reintentos_pendientes_count": reintentos_pend_n,
        "radicados_pendientes": rad_pendientes_portal,
        "radicados_no_confirmados": radicados_no_conf,
        "procesos_no_confirmados": procesos_no_conf,
        "descargas_pendientes": descargas_fallidas,
        "pdfs_ocr_pendientes": pdfs_ocr_pend,
        "pdfs_ocr_pendientes_count": len(pdfs_ocr_pend),
        "causa_real": causa_real_ciclo,
        "hallazgos_nuevos": hallazgos,
        "novedades_pendientes": novedades_pendientes,
        "novedades_pendientes_count": len(novedades_pendientes),
        "alertas_terminos": alertas_terminos[:8],
        "detalle_error": causa_real_ciclo if causa_real_ciclo else ("" if revisar_ok_ciclo else (salida_rev or "Fallo o revisión incompleta en revisar_rama.py")[-400:]),
    }

    estado = _persistir_estado_vigilancia(estado)
    hallazgos = estado["hallazgos_nuevos"]
    novedades_pendientes = estado["novedades_pendientes"]
    alertas_terminos = estado["alertas_terminos"]
    procesos_no_conf = estado.get("procesos_no_confirmados") or []
    txt_no_conf = formatear_alerta_no_confirmados(procesos_no_conf)
    ruta_xlsx = estado["excel_generado"]
    total = estado["total_excel"]
    con_nov = estado["con_novedad_excel"]
    meta_resumen = estado["resumen_excel"]

    try:
        import aprendizaje_autonomo
        aprendizaje_autonomo.registrar_resultado_procesos(
            hallazgos=hallazgos,
            hubo_descargas=hubo_descargas,
            hubo_terminos=hubo_terminos,
            ruta_excel=ruta_xlsx or "",
        )
    except Exception:
        pass

    parciales_post = ordenar_por_fecha_reciente([
        p for p in parciales_procs
        if str(p.get("radicado") or "").strip() in set(estado["radicados_pendientes"])
    ])
    hallazgos_ord = ordenar_por_fecha_reciente(hallazgos)
    bloques_alerta = []
    if hallazgos_ord:
        resumen_lineas = [formatear_linea_hallazgo(h) for h in hallazgos_ord]
        bloques_alerta.append("Novedades\n" + "\n".join(resumen_lineas))
    if parciales_post:
        parciales_lineas = [
            f"• {p.get('nombre', p.get('radicado', 'Proceso'))}: {limpiar_jerga_detalle_rama(p.get('detalle_estado') or '')}"
            for p in parciales_post
        ]
        bloques_alerta.append(
            "Pendientes de revisar\n"
            + "\n".join(parciales_lineas)
        )
    if procesos_no_conf:
        no_conf_lineas = [
            f"• {x['nombre']} (no se verifica desde {x['sin_verificar_desde']})"
            for x in procesos_no_conf
        ]
        bloques_alerta.append(
            "Procesos sin confirmar\n" + "\n".join(no_conf_lineas)
        )
    if bloques_alerta:
        with open(RUTA_ALERTA, "w", encoding="utf-8") as f:
            f.write("\n\n".join(bloques_alerta))
    if notificar and hallazgos_ord:
        cuerpo = resumen_lineas[:3]
        titulo = "⚖️ Novedad en Rama Judicial"
        if parciales_post:
            cuerpo.append(f"Pendientes de revisar: {len(parciales_post)} proceso(s) requieren verificación manual.")
        if txt_no_conf:
            cuerpo.append(f"⚠️ {txt_no_conf}")
        _notificar_escritorio(titulo, "\n".join(cuerpo))
    elif notificar and parciales_post:
        cuerpo_parc = (
            f"{len(parciales_post)} proceso(s) pendientes de revisar manualmente: "
            + ", ".join(p.get("nombre", p.get("radicado", "")) for p in parciales_post[:3])
        )
        if txt_no_conf:
            cuerpo_parc += f"\n⚠️ {txt_no_conf}"
        _notificar_escritorio("Pendientes de revisar · Rama Judicial", cuerpo_parc)
    elif notificar and procesos_no_conf:
        _notificar_escritorio("⚠️ Procesos sin confirmar en Rama Judicial", txt_no_conf)
    elif notificar and ruta_xlsx:
        _notificar_escritorio(
            "📊 Informe de Procesos (7:00 p. m.)",
            f"Excel actualizado: {total} proceso(s), {con_nov} novedad(es) hoy, {meta_resumen.get('errores_portal', 0)} consulta(s) no confirmada(s).",
        )
    if notificar:
        items_notif_term = estado.get("alertas_terminos_items") or []
        if not items_notif_term and alertas_terminos:
            items_notif_term = list(alertas_terminos)
        if items_notif_term:
            notificar_alertas_terminos_con_cooldown(items_notif_term)

    try:
        err_meta = int(meta_resumen.get("errores_portal", 0))
        niv_vig = "INFO" if estado_rev in ("ok", "novedades") else ("WARN" if estado_rev == "parcial" else "ERROR")
        explicacion_rev = ""
        if estado_rev in ("error_externo", "parcial"):
            try:
                from vigilancia_fondo import explicar_error_externo
                causa_raw = str(estado.get("causa_real") or estado.get("detalle_error") or "").strip()
                explicacion_rev = explicar_error_externo(causa_raw, estado=estado_rev)
            except Exception:
                explicacion_rev = str(estado.get("causa_real") or "")
        elif estado_rev == "novedades":
            explicacion_rev = f"Revisión completada con {len(hallazgos)} novedad(es) en {estado['procesos_activos']} proceso(s)."
        else:
            explicacion_rev = f"Revisión completada: {completos_n}/{estado['procesos_activos']} proceso(s) completo(s) sin novedades."
        bitacora_ejecucion.registrar(
            niv_vig,
            "vigilancia_rama",
            f"Ciclo vigilancia completado: activos={estado['procesos_activos']}, completos={completos_n}, parciales={parciales_n}, no_confirmadas={no_conf_eff}, novedades={len(hallazgos)}",
            evento="ciclo_vigilancia",
            contexto={
                "estado_revision": estado_rev,
                "motivo_ciclo": motivo_ciclo,
                "presupuesto_agotado": presupuesto_agotado_ciclo,
                "causa_real": causa_real_ciclo,
                "explicacion": explicacion_rev,
                "activos": int(estado["procesos_activos"]),
                "completos": completos_n,
                "verificados": completos_n,
                "parciales": parciales_n,
                "revisiones_parciales": parciales_n,
                "novedades": len(hallazgos),
                "novedades_pendientes_count": len(novedades_pendientes),
                "no_confirmadas": no_conf_eff,
                "revisar_ok": revisar_ok_ciclo,
                "descargar_ok": ok_desc,
                "terminos_ok": ok_term,
                "degradado": degradado_ciclo,
                "errores_portal": err_meta,
                "reintentos_pendientes": reintentos_pend_n,
                "pdfs_ocr_pendientes": len(pdfs_ocr_pend),
                "resumen_fuentes": resumen_fuentes,
            },
        )
    except Exception:
        pass
    try:
        import bitacora_consultorio
        bitacora_consultorio.registrar_evento(
            modulo="Vigilancia Rama Judicial",
            accion="Verificación de publicaciones procesales",
            detalle=f"Procesos monitoreados: {estado['procesos_activos']} | Completos: {completos_n} | Parciales: {parciales_n} | Novedades: {len(hallazgos)} | Sin confirmar: {no_conf_eff}",
            nivel="INFO" if estado_rev in ("ok", "novedades") else "WARN",
        )
    except Exception:
        pass

    return estado


def _col_letra(idx):
    s = ""
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        s = chr(65 + rem) + s
    return s


def _recopilar_publicaciones_proceso(proc):
    """Combina novedades, historial_portal y ultimas_publicaciones_visibles sin duplicados."""
    pubs = []
    vistos = set()

    def _agregar(fecha_iso, titulo, detalle, origen):
        f = str(fecha_iso or "").strip()[:10]
        tit = re.sub(r"\s+", " ", str(titulo or "")).strip()
        det = re.sub(r"\s+", " ", str(detalle or "")).strip()
        clave = (f, _norm(tit))
        if not (f or tit):
            return
        if clave in vistos:
            return
        vistos.add(clave)
        pubs.append({
            "fecha_iso": f,
            "titulo": tit or "Publicación procesal",
            "detalle": det,
            "origen": origen,
        })

    for item in (proc.get("novedades") or []):
        if isinstance(item, dict):
            _agregar(item.get("fecha_iso") or item.get("fecha"), item.get("titulo"), item.get("texto"), "Novedad detectada")

    for item in (proc.get("historial_portal") or []):
        if isinstance(item, dict):
            _agregar(item.get("fecha_iso") or item.get("fecha"), item.get("titulo"), item.get("texto"), "Portal en vivo")

    for item in (proc.get("ultimas_publicaciones_visibles") or []):
        if isinstance(item, dict):
            _agregar(item.get("fecha") or item.get("fecha_iso"), item.get("archivo") or item.get("descripcion"), item.get("descripcion"), "Registro histórico")

    pubs.sort(key=lambda x: x.get("fecha_iso") or "", reverse=True)
    return pubs


def _mapa_terminos_por_radicado(hoy=None):
    """Agrupa términos activos/vencidos de terminos.json por radicado con semáforo de urgencia."""
    hoy_d = terminos_rama.a_fecha(hoy) if hoy is not None else date.today()
    por_rad = {}
    conteos = {
        "vencidos": 0, "hoy": 0, "alerta": 0, "curso": 0,
        "vencido": 0, "rojo": 0, "amarillo": 0, "verde": 0,
    }
    sev_por_nivel = {"vencido": 4, "rojo": 3, "amarillo": 2, "verde": 1}
    data = terminos_rama.cargar_terminos()
    for t in data.get("terminos", []):
        if t.get("estado", "activo") != "activo":
            continue
        rad = str(t.get("radicado") or "").strip()
        try:
            sem = terminos_rama.calcular_semaforo_urgencia(
                fecha_vencimiento_iso=t["fecha_vencimiento"],
                hoy=hoy_d,
                incluir_vacancia=t.get("incluir_vacancia", True),
            )
        except Exception:
            continue
        nivel = sem["nivel"]
        rest = sem["dias_restantes"]
        conteos[nivel] += 1
        if nivel == "vencido":
            conteos["vencidos"] += 1
            etiq = f"[VENCIDO] hace {abs(rest)}d ({t.get('fecha_vencimiento', '')})"
        elif nivel == "rojo":
            if sem["vence_hoy"]:
                conteos["hoy"] += 1
                etiq = f"[ROJO] ¡VENCE HOY! ({t.get('fecha_vencimiento', '')} 5:00 p. m.)"
            else:
                conteos["alerta"] += 1
                etiq = f"[ROJO] Urgente: {rest}d hábil(es) ({t.get('fecha_vencimiento', '')})"
        elif nivel == "amarillo":
            conteos["alerta"] += 1
            etiq = f"[AMARILLO] Próximo: {rest}d hábiles ({t.get('fecha_vencimiento', '')})"
        else:
            conteos["curso"] += 1
            etiq = f"[VERDE] En término: {rest}d hábiles ({t.get('fecha_vencimiento', '')})"

        sev = sev_por_nivel[nivel]
        entry = por_rad.setdefault(
            rad,
            {"etiquetas": [], "sev": 0, "nivel": "", "semaforo": None, "terminos": []},
        )
        entry["etiquetas"].append(etiq)
        entry["terminos"].append({
            "concepto": t.get("concepto") or "Actuación procesal",
            "fecha_vencimiento": t.get("fecha_vencimiento") or "",
            "dias_restantes": rest,
            "semaforo": sem,
        })
        if sev > entry["sev"]:
            entry["sev"] = sev
            entry["nivel"] = nivel
            entry["semaforo"] = sem
    return por_rad, conteos


def exportar_excel_publicaciones(hallazgos_recientes=None, retornar_meta=False):
    procesos = cargar_procesos()
    if not procesos:
        if retornar_meta:
            return None, 0, 0, {"errores_portal": 0, "revisiones_parciales": 0, "con_resultados": 0, "sin_indexar": 0, "pendientes": 0}
        return None, 0, 0

    est = {}
    if os.path.exists(RUTA_ESTADO):
        try:
            with open(RUTA_ESTADO, encoding="utf-8") as f:
                est = json.load(f)
        except Exception:
            est = {}

    hallazgos = hallazgos_recientes if hallazgos_recientes is not None else (est.get("hallazgos_nuevos") or [])
    hoy_iso = calendario_judicial.hoy_bogota().isoformat()
    ahora_txt = calendario_judicial.ahora_bogota().strftime("%Y-%m-%d %H:%M")

    terminos_rad, conteos_term = _mapa_terminos_por_radicado()

    filas_s1 = []
    filas_historial = []
    con_novedad_hoy = 0
    cnt_con_pub = 0
    cnt_sin_indexar = 0
    cnt_error_portal = 0
    cnt_parciales = 0
    cnt_pendientes = 0

    for idx, proc in enumerate(procesos, 1):
        nombre = (proc.get("nombre") or "SIN NOMBRE").strip().upper()
        rad = str(proc.get("radicado") or "SIN RADICADO").strip()
        despacho = (proc.get("despacho") or "JUZGADO NO ESPECIFICADO").strip().upper()
        desde = str(proc.get("desde") or "").strip()
        ult_rev = str(proc.get("ultima_revision") or "Sin corte registrado").strip()
        estado_consulta = str(proc.get("estado_consulta") or "").strip()
        detalle_estado = str(proc.get("detalle_estado") or "").strip()

        pubs_ord = _recopilar_publicaciones_proceso(proc)
        for p_it in pubs_ord:
            filas_historial.append((
                len(filas_historial) + 1,
                nombre,
                rad,
                p_it["fecha_iso"] or "Sin fecha",
                p_it["titulo"],
                p_it["detalle"][:280] if p_it["detalle"] else p_it["titulo"],
                p_it["origen"],
            ))

        novedades_rad = [
            h for h in hallazgos
            if str(h.get("radicado", "")).strip() == rad
            and str(
                h.get("fecha_iso")
                or h.get("fecha")
                or h.get("fecha_deteccion")
                or h.get("fecha_detectada")
                or ""
            ).strip()[:10] == hoy_iso
        ]
        pubs_de_hoy = [x for x in pubs_ord if str(x.get("fecha_iso", "")).strip()[:10] == hoy_iso]

        if pubs_ord:
            ult = pubs_ord[0]
            fecha_txt = _fecha_larga_es(ult.get("fecha_iso", ""))
            tit_ult = ult.get("titulo") or "Actuación procesal"
            det_ult = ult.get("detalle") or ""
            if det_ult and _norm(tit_ult) not in _norm(det_ult):
                act_txt = f"{fecha_txt} — {tit_ult} ({det_ult[:110]})"
            else:
                act_txt = f"{fecha_txt} — {tit_ult}"
        else:
            ult_cpnu_p = proc.get("ultima_actuacion_cpnu") if isinstance(proc.get("ultima_actuacion_cpnu"), dict) else {}
            if ult_cpnu_p.get("actuacion") or ult_cpnu_p.get("fecha_actuacion"):
                anot_c = str(ult_cpnu_p.get("anotacion") or "").strip()[:110]
                act_txt = (
                    f"CPNU {ult_cpnu_p.get('fecha_actuacion') or 's/f'} — {ult_cpnu_p.get('actuacion') or 'Actuación'}"
                    + (f" ({anot_c})" if anot_c else "")
                )
            elif estado_consulta in ("error_portal", "reintento_pendiente", "revision_parcial"):
                act_txt = f"Consulta incompleta en portal externo ({detalle_estado or 'fallo/bloqueo no confirmado'})"
            elif str(proc.get("estado_cpnu") or "") == "error_cpnu":
                act_txt = f"Sin publicaciones visibles; CPNU falló ({proc.get('cpnu_error') or 'sin respuesta'})"
            else:
                act_txt = "Sin publicaciones indexadas ni historial previo registrado"

        tiene_nov = False
        if novedades_rad:
            desc_nov = "; ".join(n.get("titulo", "actuación nueva") for n in novedades_rad)
            nov_txt = f"Sí (se lanzó: {desc_nov})"
            tiene_nov = True
            con_novedad_hoy += 1
        elif pubs_de_hoy:
            desc_nov = "; ".join(x.get("titulo", "actuación nueva") for x in pubs_de_hoy)
            nov_txt = f"Sí (publicada hoy: {desc_nov})"
            tiene_nov = True
            con_novedad_hoy += 1
        else:
            nov_txt = f"No (vigilado desde {desde})" if desde else "No"

        if estado_consulta == "error_portal":
            desde_no_verif = proc.get("sin_verificar_desde") or proc.get("ultima_verificacion") or "sin verificación previa"
            estado_lbl = f"CONSULTA NO CONFIRMADA (desde {desde_no_verif})"
            st_estado = 9  # Rojo suave
            cnt_error_portal += 1
            explicacion = (
                f"No se pudo confirmar la lectura de Publicaciones Procesales tras 3 intentos (no se verifica desde {desde_no_verif}; "
                f"{detalle_estado or 'sin detalle'}). Se conservan los datos históricos previos; no confirma ausencia de autos hoy."
            )
        elif estado_consulta == "reintento_pendiente":
            intentos_f = int(proc.get("fallos_consecutivos", 1) or 1)
            estado_lbl = f"REINTENTO EN CURSO ({intentos_f}/3)"
            st_estado = 8  # Ámbar
            cnt_pendientes += 1
            explicacion = (
                f"Intento {intentos_f}/3 con fallo temporal ({proc.get('causa_degradacion') or detalle_estado or 'sin respuesta'}); "
                f"pendiente de reintento antes de marcar sin confirmar."
            )
        elif estado_consulta == "revision_parcial":
            estado_lbl = "REVISIÓN PARCIAL / INCOMPLETA (pendiente de revisar)"
            st_estado = 8  # Ámbar alerta
            cnt_parciales += 1
            explicacion = (
                f"{limpiar_jerga_detalle_rama(detalle_estado)} "
                f"No descarta novedades: conviene revisar manualmente en el portal."
            )
            if pubs_ord:
                explicacion += f" Último registro conocido: {pubs_ord[0].get('fecha_iso') or 'previo'}."
        elif estado_consulta in ("ok_con_resultados", "ok_sin_resultados") and proc.get("pdfs_ocr_pendientes"):
            estado_lbl = "REVISIÓN PARCIAL / INCOMPLETA (PDF pendiente de OCR)"
            st_estado = 8  # Ámbar alerta
            cnt_parciales += 1
            explicacion = (
                "La consulta tiene PDF(s) omitido(s) por OCR pendiente. "
                "No confirma ausencia de actuaciones dentro de esos documentos."
            )
            if pubs_ord:
                explicacion += f" Último registro conocido: {pubs_ord[0].get('fecha_iso') or 'previo'}."
        elif estado_consulta == "ok_con_resultados":
            estado_lbl = f"VERIFICADO CON PUBLICACIONES ({len(proc.get('historial_portal') or pubs_ord)})"
            st_estado = 6  # Verde
            cnt_con_pub += 1
            explicacion = (
                "Consulta exitosa en Publicaciones Procesales. "
                + ("Revisa y descarga el PDF si corresponde calcular términos." if tiene_nov or pubs_ord else "")
            ).strip()
        elif estado_consulta == "ok_sin_resultados":
            estado_lbl = "VERIFICADO SIN INDEXAR (0 resultados)"
            st_estado = 7  # Azul informativo
            cnt_sin_indexar += 1
            explicacion = (
                "El buscador del portal respondió 0 resultados indexados para este radicado. "
                "Esto NO garantiza ausencia de providencias si el juzgado publicó estado en PDF sin indexar el número."
            )
            if pubs_ord:
                explicacion += f" Se conserva última actuación histórica del {pubs_ord[0].get('fecha_iso') or 'registro previo'}."
        else:
            estado_lbl = "PENDIENTE DE REVISIÓN"
            st_estado = 8  # Ámbar
            cnt_pendientes += 1
            explicacion = "Expediente aún sin corte de verificación en el portal. Di «verifica publicaciones en vivo»."

        info_term = terminos_rad.get(rad)
        if info_term:
            term_txt = " | ".join(info_term["etiquetas"][:2])
            nivel_term = info_term.get("nivel") or ""
            st_term = 9 if nivel_term in ("vencido", "rojo") else (8 if nivel_term == "amarillo" else 6)
        else:
            term_txt = "Sin términos activos"
            st_term = None

        carp_info = terminos_rama._resumen_carpeta_seguro(rad, crear=False)
        if carp_info and (carp_info.get("total_documentos", 0) > 0 or (info_term and info_term.get("nivel") in ("vencido", "rojo", "amarillo"))):
            explicacion = (
                f"{explicacion} Carpeta probatoria ({carp_info.get('total_documentos', 0)} doc(s)): {carp_info.get('ruta', '')}"
            ).strip()

        filas_s1.append((
            idx, nombre, rad, despacho, estado_lbl, st_estado,
            act_txt, nov_txt, tiene_nov, term_txt, st_term, explicacion, ult_rev,
        ))

    os.makedirs(CARPETA_INFORMES, exist_ok=True)
    ruta_xlsx = os.path.join(CARPETA_INFORMES, "Publicaciones_Procesales_USB.xlsx")

    # Estilos:
    # 0: Default
    # 1: Banner Navy #1B365D, blanco bold 12pt, centrado
    # 2: Subtítulo KPI #E8EEF5, navy bold 10pt, izquierda
    # 3: Cabecera Tabla #1B365D, blanco bold 10pt, centrado
    # 4: Fila par texto izq (#FFFFFF)
    # 5: Fila impar texto izq (#F8FAFC)
    # 6: Semáforo Verde (#E6F4EA, texto #137333 bold)
    # 7: Semáforo Azul info (#E8F0FE, texto #1967D2 bold)
    # 8: Semáforo Ámbar (#FEF7E0, texto #B06000 bold)
    # 9: Semáforo Rojo (#FCE8E6, texto #C5221F bold)
    # 10: Fila par centrada (#FFFFFF)
    # 11: Fila impar centrada (#F8FAFC)
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="8">'
        '<font><sz val="10"/><color rgb="FF1F2937"/><name val="Arial"/></font>'
        '<font><b/><sz val="12"/><color rgb="FFFFFFFF"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FF1B365D"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FF137333"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FF1967D2"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FFB06000"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FFC5221F"/><name val="Arial"/></font>'
        '</fonts>'
        '<fills count="10">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF1B365D"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFE8EEF5"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFFFFFFF"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFF8FAFC"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFE6F4EA"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFE8F0FE"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFFEF7E0"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFFCE8E6"/><bgColor indexed="64"/></patternFill></fill>'
        '</fills>'
        '<borders count="2">'
        '<border><left/><right/><top/><bottom/><diagonal/></border>'
        '<border>'
        '<left style="thin"><color rgb="FFCBD5E1"/></left>'
        '<right style="thin"><color rgb="FFCBD5E1"/></right>'
        '<top style="thin"><color rgb="FFCBD5E1"/></top>'
        '<bottom style="thin"><color rgb="FFCBD5E1"/></bottom>'
        '<diagonal/>'
        '</border>'
        '</borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="12">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="2" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="3" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="4" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="5" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="4" fillId="6" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="5" fillId="7" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="6" fillId="8" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="7" fillId="9" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="4" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="5" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '</cellXfs>'
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        '</styleSheet>'
    )

    def _celda(col_idx, row_idx, val, style_id):
        ref = f"{_col_letra(col_idx)}{row_idx}"
        txt = escape(_ILEGALES.sub("", str(val if val is not None else "")))
        return f'<c r="{ref}" s="{style_id}" t="inlineStr"><is><t>{txt}</t></is></c>'

    for _viejo in glob.glob(os.path.join(CARPETA_INFORMES, "Publicaciones_Procesales_USB_*.xlsx")):
        try:
            os.remove(_viejo)
        except Exception:
            pass

    # --- HOJA 1: Publicaciones_Rama (10 columnas A..J) ---
    rows_s1 = []
    tit_banner = "CONSULTORIO JURÍDICO USB CARTAGENA — CONTROL DE PUBLICACIONES PROCESALES"
    c_r1 = [_celda(1, 1, tit_banner, 1)] + [_celda(c, 1, "", 1) for c in range(2, 11)]
    rows_s1.append(f'<row r="1" ht="30" customHeight="1">{"".join(c_r1)}</row>')

    sub_banner = (
        f"Corte: {ahora_txt}   |   Expedientes: {len(filas_s1)}   |   "
        f"Con publicaciones: {cnt_con_pub}   |   Sin indexar: {cnt_sin_indexar}   |   "
        f"Parciales/incompletas: {cnt_parciales}   |   "
        f"Consultas no confirmadas: {cnt_error_portal}   |   Novedades hoy: {con_novedad_hoy}"
    )
    c_r2 = [_celda(1, 2, sub_banner, 2)] + [_celda(c, 2, "", 2) for c in range(2, 11)]
    rows_s1.append(f'<row r="2" ht="24" customHeight="1">{"".join(c_r2)}</row>')
    rows_s1.append('<row r="3" ht="8" customHeight="1"/>')

    headers_s1 = [
        "N°",
        "Parte / Cliente",
        "Radicado Número",
        "Juzgado / Despacho",
        "Estado de Verificación",
        "Última Actuación / Publicación Conocida",
        "¿Novedad Hoy?",
        "Términos Procesales (Art. 118 CGP)",
        "Explicación y Acción Sugerida",
        "Última Revisión",
    ]
    c_r4 = [_celda(i, 4, h, 3) for i, h in enumerate(headers_s1, 1)]
    rows_s1.append(f'<row r="4" ht="28" customHeight="1">{"".join(c_r4)}</row>')

    for idx_fila, fila in enumerate(filas_s1, start=5):
        (num, nombre, rad, despacho, estado_lbl, st_estado,
         act_txt, nov_txt, tiene_nov, term_txt, st_term, explicacion, ult_rev) = fila
        st_txt = 4 if (idx_fila % 2 == 1) else 5
        st_ctr = 10 if (idx_fila % 2 == 1) else 11
        st_nov = 6 if tiene_nov else st_txt
        st_term_celda = st_term if st_term is not None else st_ctr

        lineas_est = max(
            2,
            math.ceil(len(act_txt) / 40),
            math.ceil(len(explicacion) / 48),
            math.ceil(len(despacho) / 30),
        )
        alto = max(38, min(145, lineas_est * 15 + 12))

        celdas = [
            _celda(1, idx_fila, num, st_ctr),
            _celda(2, idx_fila, nombre, st_txt),
            _celda(3, idx_fila, rad, st_ctr),
            _celda(4, idx_fila, despacho, st_txt),
            _celda(5, idx_fila, estado_lbl, st_estado),
            _celda(6, idx_fila, act_txt, st_txt),
            _celda(7, idx_fila, nov_txt, st_nov),
            _celda(8, idx_fila, term_txt, st_term_celda),
            _celda(9, idx_fila, explicacion, st_txt),
            _celda(10, idx_fila, ult_rev, st_ctr),
        ]
        rows_s1.append(f'<row r="{idx_fila}" ht="{alto}" customHeight="1">{"".join(celdas)}</row>')

    ultima_s1 = 4 + len(filas_s1)
    cols_s1 = (
        '<cols>'
        '<col min="1" max="1" width="5" customWidth="1"/>'
        '<col min="2" max="2" width="24" customWidth="1"/>'
        '<col min="3" max="3" width="26" customWidth="1"/>'
        '<col min="4" max="4" width="32" customWidth="1"/>'
        '<col min="5" max="5" width="28" customWidth="1"/>'
        '<col min="6" max="6" width="44" customWidth="1"/>'
        '<col min="7" max="7" width="28" customWidth="1"/>'
        '<col min="8" max="8" width="28" customWidth="1"/>'
        '<col min="9" max="9" width="50" customWidth="1"/>'
        '<col min="10" max="10" width="18" customWidth="1"/>'
        '</cols>'
    )
    sheet1_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="4" topLeftCell="A5" activePane="bottomLeft" state="frozen"/>'
        '</sheetView></sheetViews>'
        f'{cols_s1}'
        f'<sheetData>{"".join(rows_s1)}</sheetData>'
        f'<autoFilter ref="A4:J{ultima_s1}"/>'
        '<mergeCells count="2">'
        '<mergeCell ref="A1:J1"/>'
        '<mergeCell ref="A2:J2"/>'
        '</mergeCells>'
        '</worksheet>'
    )

    # --- HOJA 2: Historial_Publicaciones (7 columnas A..G) ---
    rows_s2 = [
        f'<row r="1" ht="28" customHeight="1">{"".join([_celda(1, 1, "HISTORIAL CONSOLIDADO DE PUBLICACIONES DETECTADAS", 1)] + [_celda(c, 1, "", 1) for c in range(2, 8)])}</row>',
        '<row r="2" ht="8" customHeight="1"/>',
        f'<row r="3" ht="26" customHeight="1">{"".join(_celda(i, 3, h, 3) for i, h in enumerate(["N°", "Parte / Cliente", "Radicado", "Fecha", "Documento / Título", "Descripción / Extracto", "Origen"], 1))}</row>',
    ]
    if not filas_historial:
        rows_s2.append(
            f'<row r="4" ht="28" customHeight="1">{"".join([_celda(1, 4, "Aún no hay publicaciones registradas en el historial.", 4)] + [_celda(c, 4, "", 4) for c in range(2, 8)])}</row>'
        )
        merges_s2 = '<mergeCells count="2"><mergeCell ref="A1:G1"/><mergeCell ref="A4:G4"/></mergeCells>'
        ultima_s2 = 4
    else:
        for idx_h, fh in enumerate(filas_historial, start=4):
            num_h, nom_h, rad_h, f_h, tit_h, det_h, ori_h = fh
            st_txt = 4 if (idx_h % 2 == 0) else 5
            st_ctr = 10 if (idx_h % 2 == 0) else 11
            alto_h = max(30, min(110, math.ceil(len(det_h) / 52) * 15 + 10))
            celdas_h = [
                _celda(1, idx_h, num_h, st_ctr),
                _celda(2, idx_h, nom_h, st_txt),
                _celda(3, idx_h, rad_h, st_ctr),
                _celda(4, idx_h, f_h, st_ctr),
                _celda(5, idx_h, tit_h, st_txt),
                _celda(6, idx_h, det_h, st_txt),
                _celda(7, idx_h, ori_h, st_ctr),
            ]
            rows_s2.append(f'<row r="{idx_h}" ht="{alto_h}" customHeight="1">{"".join(celdas_h)}</row>')
        merges_s2 = '<mergeCells count="1"><mergeCell ref="A1:G1"/></mergeCells>'
        ultima_s2 = 3 + len(filas_historial)

    cols_s2 = (
        '<cols>'
        '<col min="1" max="1" width="5" customWidth="1"/>'
        '<col min="2" max="2" width="24" customWidth="1"/>'
        '<col min="3" max="3" width="26" customWidth="1"/>'
        '<col min="4" max="4" width="14" customWidth="1"/>'
        '<col min="5" max="5" width="34" customWidth="1"/>'
        '<col min="6" max="6" width="56" customWidth="1"/>'
        '<col min="7" max="7" width="20" customWidth="1"/>'
        '</cols>'
    )
    sheet2_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="3" topLeftCell="A4" activePane="bottomLeft" state="frozen"/>'
        '</sheetView></sheetViews>'
        f'{cols_s2}'
        f'<sheetData>{"".join(rows_s2)}</sheetData>'
        f'<autoFilter ref="A3:G{ultima_s2}"/>'
        f'{merges_s2}'
        '</worksheet>'
    )

    # --- HOJA 3: Resumen_y_Terminos ---
    resumen_term_txt = (
        f"{conteos_term['vencidos']} vencido(s) | {conteos_term['hoy']} hoy | "
        f"{conteos_term['alerta']} alerta | {conteos_term['curso']} en curso"
    )
    rows_s3 = [
        f'<row r="1" ht="28" customHeight="1">{_celda(1, 1, "RESUMEN EJECUTIVO DE VIGILANCIA JUDICIAL Y TÉRMINOS", 1)}{_celda(2, 1, "", 1)}</row>',
        '<row r="2" ht="8" customHeight="1"/>',
        f'<row r="3" ht="24" customHeight="1">{_celda(1, 3, "Indicador / Criterio", 3)}{_celda(2, 3, "Valor / Detalle", 3)}</row>',
        f'<row r="4" ht="24" customHeight="1">{_celda(1, 4, "Fecha y hora del corte", 4)}{_celda(2, 4, ahora_txt, 4)}</row>',
        f'<row r="5" ht="24" customHeight="1">{_celda(1, 5, "Total de expedientes monitoreados", 5)}{_celda(2, 5, len(filas_s1), 5)}</row>',
        f'<row r="6" ht="24" customHeight="1">{_celda(1, 6, "Verificados con publicaciones indexadas", 4)}{_celda(2, 6, cnt_con_pub, 6 if cnt_con_pub else 4)}</row>',
        f'<row r="7" ht="24" customHeight="1">{_celda(1, 7, "Verificados sin resultados indexados", 5)}{_celda(2, 7, cnt_sin_indexar, 7 if cnt_sin_indexar else 5)}</row>',
        f'<row r="8" ht="24" customHeight="1">{_celda(1, 8, "Revisiones parciales / incompletas (verificar manual)", 4)}{_celda(2, 8, cnt_parciales, 8 if cnt_parciales else 4)}</row>',
        f'<row r="9" ht="24" customHeight="1">{_celda(1, 9, "Consultas no confirmadas", 5)}{_celda(2, 9, cnt_error_portal, 9 if cnt_error_portal else 5)}</row>',
        f'<row r="10" ht="24" customHeight="1">{_celda(1, 10, "Novedades detectadas hoy", 4)}{_celda(2, 10, con_novedad_hoy, 6 if con_novedad_hoy else 4)}</row>',
        f'<row r="11" ht="24" customHeight="1">{_celda(1, 11, "Términos vencidos / vencen hoy / alerta ≤2d / en curso", 5)}{_celda(2, 11, resumen_term_txt, 5)}</row>',
        f'<row r="12" ht="38" customHeight="1">{_celda(1, 12, "Interpretación de '0 resultados'", 4)}{_celda(2, 12, "Cuando el portal muestra 0 resultados indexados, significa que el buscador Liferay no indexó ese radicado en texto; no equivale a garantía de ausencia de autos si el juzgado subió PDF consolidado.", 4)}</row>',
        f'<row r="13" ht="32" customHeight="1">{_celda(1, 13, "Programación automática", 5)}{_celda(2, 13, "Revisión automática cada día hábil judicial a las 7:00 p. m. (descontando fines de semana, festivos y vacancia judicial).", 5)}</row>',
    ]
    sheet3_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<cols><col min="1" max="1" width="44" customWidth="1"/><col min="2" max="2" width="76" customWidth="1"/></cols>'
        f'<sheetData>{"".join(rows_s3)}</sheetData>'
        '<mergeCells count="1"><mergeCell ref="A1:B1"/></mergeCells>'
        '</worksheet>'
    )

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets>'
        '<sheet name="Publicaciones_Rama" sheetId="1" r:id="rId1"/>'
        '<sheet name="Historial_Publicaciones" sheetId="2" r:id="rId2"/>'
        '<sheet name="Resumen_y_Terminos" sheetId="3" r:id="rId3"/>'
        '</sheets>'
        '</workbook>'
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    wb_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet3.xml"/>'
        '<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats.org/spreadsheetml/worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats.org/spreadsheetml/worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet3.xml" ContentType="application/vnd.openxmlformats.org/spreadsheetml/worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '</Types>'
    )

    tmp_xlsx = f"{ruta_xlsx}.tmp.{os.getpid()}"
    with zipfile.ZipFile(tmp_xlsx, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels_xml)
        z.writestr("xl/workbook.xml", workbook_xml)
        z.writestr("xl/_rels/workbook.xml.rels", wb_rels_xml)
        z.writestr("xl/styles.xml", styles_xml)
        z.writestr("xl/worksheets/sheet1.xml", sheet1_xml)
        z.writestr("xl/worksheets/sheet2.xml", sheet2_xml)
        z.writestr("xl/worksheets/sheet3.xml", sheet3_xml)
    plataforma.reemplazar_atomico(tmp_xlsx, ruta_xlsx)

    alertas_proximas = []
    for p_al in procesos:
        rad_al = str(p_al.get("radicado") or "").strip()
        info_al = terminos_rad.get(rad_al)
        if info_al and info_al.get("nivel") in ("vencido", "rojo", "amarillo"):
            alertas_proximas.append({
                "proceso": p_al.get("nombre") or "Proceso",
                "radicado": rad_al,
                "nivel": info_al["nivel"],
                "semaforo": info_al.get("semaforo"),
                "etiquetas": info_al.get("etiquetas") or [],
                "carpeta_probatoria": terminos_rama._resumen_carpeta_seguro(rad_al, crear=False),
            })

    meta = {
        "errores_portal": cnt_error_portal,
        "revisiones_parciales": cnt_parciales,
        "con_resultados": cnt_con_pub,
        "sin_indexar": cnt_sin_indexar,
        "pendientes": cnt_pendientes,
        "terminos": conteos_term,
        "alertas_proximas": alertas_proximas,
    }
    if retornar_meta:
        return ruta_xlsx, len(filas_s1), con_novedad_hoy, meta
    return ruta_xlsx, len(filas_s1), con_novedad_hoy


def _abrir_excel_si_escritorio(ruta_xlsx):
    if not ruta_xlsx or os.environ.get("AVATAR_SIN_GUI"):
        return
    try:
        plataforma.abrir(ruta_xlsx)
    except Exception:
        pass


def _formatear_respuesta_chat(ruta_xlsx, total, con_nov, meta, dur, modo_nota="", forzar_vivo=False):
    procesos = cargar_procesos()
    errores = int((meta or {}).get("errores_portal", 0))
    parciales = int((meta or {}).get("revisiones_parciales", 0))
    sin_idx = int((meta or {}).get("sin_indexar", 0))
    con_res = int((meta or {}).get("con_resultados", 0))
    term_info = (meta or {}).get("terminos") or {}

    encabezado = f"Listo en {dur}s" + (f" ({modo_nota})" if modo_nota else "")
    lineas = [
        f"{encabezado}. Cuadro completo de procesos en Excel generado ({total} expediente(s), {con_nov} novedad(es) hoy):",
        f"- Archivo Excel: {ruta_xlsx}",
        f"- Estado del portal: {con_res} con publicaciones, {sin_idx} sin indexar en buscador, {parciales} parcial(es)/incompleta(s), {errores} consulta(s) no confirmada(s).",
    ]
    if any(term_info.get(k, 0) for k in ("vencido", "rojo", "amarillo", "verde", "vencidos", "hoy", "alerta")):
        lineas.append(
            f"- Semáforo de términos: {term_info.get('vencido', term_info.get('vencidos', 0))} vencido(s), "
            f"{term_info.get('rojo', term_info.get('hoy', 0))} rojo(s), "
            f"{term_info.get('amarillo', 0)} amarillo(s), {term_info.get('verde', 0)} verde(s)."
        )
    alertas_prox = (meta or {}).get("alertas_proximas") or []
    if alertas_prox:
        lineas.append("- Alertas de términos próximos y carpeta probatoria:")
        for al in alertas_prox[:5]:
            etq_al = (al.get("etiquetas") or [al.get("nivel", "").upper()])[0]
            carp_al = al.get("carpeta_probatoria") or {}
            ruta_c = carp_al.get("ruta") or ""
            n_docs = carp_al.get("total_documentos", 0)
            suf_c = f" | Carpeta probatoria ({n_docs} doc(s)): {ruta_c}" if ruta_c else ""
            lineas.append(f"  • {al.get('proceso', 'Proceso')} ({al.get('radicado', '')}): {etq_al}{suf_c}")
    reintentos_pend = sum(1 for p in procesos if p.get("estado_consulta") == "reintento_pendiente")
    for p in procesos[:6]:
        nom = p.get("nombre", "Proceso")
        rad_p = str(p.get("radicado") or "").strip()
        ec = p.get("estado_consulta", "")
        pubs = _recopilar_publicaciones_proceso(p)
        vis_p = [v for v in (p.get("ultimas_publicaciones_visibles") or []) if isinstance(v, dict)]
        if pubs:
            ult_txt = f"{pubs[0]['fecha_iso']} ({pubs[0]['titulo']})"
        elif vis_p:
            ult_txt = f"{vis_p[0].get('fecha_iso') or 's/f'} ({vis_p[0].get('titulo') or 'publicación'})"
        else:
            ult_txt = "sin publicaciones registradas"
        ult_cpnu = p.get("ultima_actuacion_cpnu") if isinstance(p.get("ultima_actuacion_cpnu"), dict) else {}
        est_cpnu = str(p.get("estado_cpnu") or ult_cpnu.get("estado_consulta") or "").strip()
        err_cpnu = str(p.get("cpnu_error") or ult_cpnu.get("error") or "").strip()
        if ult_cpnu.get("actuacion") or ult_cpnu.get("fecha_actuacion"):
            anot_c = str(ult_cpnu.get("anotacion") or "").strip()[:100]
            cpnu_txt = (
                f" | CPNU: {ult_cpnu.get('fecha_actuacion') or 's/f'} — {ult_cpnu.get('actuacion') or 'Actuación'}"
                + (f" ({anot_c})" if anot_c else "")
                + (f" [aviso CPNU: {err_cpnu}]" if err_cpnu else "")
            )
        elif est_cpnu == "error_cpnu" or err_cpnu:
            cpnu_txt = f" | CPNU: ⚠️ error ({err_cpnu or 'sin respuesta'})"
        else:
            cpnu_txt = ""
        carp_p = terminos_rama._resumen_carpeta_seguro(rad_p, crear=False)
        suf_carp_p = (
            f" | Carpeta probatoria ({carp_p['total_documentos']} doc(s)): {carp_p['ruta']}"
            if carp_p and carp_p.get("total_documentos", 0) > 0
            else ""
        )
        if ec == "error_portal":
            causa_p = p.get("causa_degradacion") or p.get("detalle_estado") or "portal sin respuesta"
            desde_p = p.get("sin_verificar_desde") or p.get("ultima_verificacion") or "sin verificación previa"
            lineas.append(
                f"  • {nom}: ⚠️ Publicaciones: consulta no confirmada (desde {desde_p}) — {causa_p} (último registro: {ult_txt}).{cpnu_txt}{suf_carp_p}"
            )
        elif ec == "reintento_pendiente":
            causa_p = p.get("causa_degradacion") or p.get("detalle_estado") or "portal sin respuesta"
            n_int = int(p.get("fallos_consecutivos", 1) or 1)
            lineas.append(
                f"  • {nom}: ⏳ Publicaciones: reintento programado ({n_int}/3) — {causa_p} (último registro: {ult_txt}).{cpnu_txt}{suf_carp_p}"
            )
        elif ec == "revision_parcial":
            det = p.get("detalle_estado") or "requiere verificación manual o ajuste de filtro"
            lineas.append(f"  • {nom}: ⚠️ Publicaciones: REVISIÓN PARCIAL/INCOMPLETA — {det} (último registro: {ult_txt}).{cpnu_txt}{suf_carp_p}")
        elif ec == "posible_coincidencia":
            lineas.append(f"  • {nom}: ⚠️ Publicaciones: posible coincidencia por nombre (verificar radicado; último registro: {ult_txt}).{cpnu_txt}{suf_carp_p}")
        elif ec == "ok_sin_resultados":
            lineas.append(f"  • {nom}: Publicaciones: 0 resultados indexados hoy (no garantiza ausencia de autos; último registro: {ult_txt}).{cpnu_txt}{suf_carp_p}")
        else:
            lineas.append(f"  • {nom}: Publicaciones: verificado — {ult_txt}.{cpnu_txt}{suf_carp_p}")
    if errores > 0 or parciales > 0 or reintentos_pend > 0:
        lineas.append(
            "⚠️ Modo degradado activo: el estado previo de tus procesos se conservó sin pérdidas. "
            "Di «reanuda pendientes de la rama» para reintentar únicamente los procesos que quedaron pendientes."
        )
    if not forzar_vivo and modo_nota:
        lineas.append("(Di «verifica publicaciones en vivo» si quieres forzar una consulta directa al portal ahora).")
    return "\n".join(lineas)


def reanudar_pendientes(notificar=False):
    """Reanuda únicamente los procesos y descargas que quedaron pendientes tras un fallo externo."""
    return ciclo_vigilancia(notificar=notificar, forzar_completo=True, solo_pendientes=True)


def interceptar_chat(texto):
    t = _norm(texto)

    if len(t.split()) < 2:
        return None
    if any(eco in t for eco in (
        "informe de publicaciones procesales",
        "publicaciones_procesales_usb",
        "abri el cuadro en excel",
        "revision parcial rama judicial",
        "revision rama judicial",
    )):
        return None
    if any(k in t for k in (
        "memorial", "impulso", "subsanacion", "reposicion", "sustitucion",
        "demanda", "tutela", "registra", "agrega", "elimina", "borra",
        "audiencia", "conciliacion", "audita", "auditar", "descarga", "descargame",
        "bajame", "bajar el auto", "que dice el auto", "resume el auto",
        "computo de terminos", "calculo de terminos", "control de terminos",
    )):
        return None

    # Solo órdenes explícitas de revisión/informe de Rama; nunca preguntas sobre errores o explicaciones
    import enrutador_intenciones
    if not enrutador_intenciones.es_orden_revision_rama(texto):
        return None

    procesos = cargar_procesos()
    if not procesos:
        return "No hay expedientes activos registrados en radicados.json para generar el cuadro en Excel."

    t0 = time.time()
    es_reanudacion = any(k in t for k in ("reanuda", "reanudar", "retoma", "retomar", "solo pendientes", "pendientes de la rama"))
    forzar_vivo = es_reanudacion or any(k in t for k in ("en vivo", "forzar", "fuerza", "ahora mismo", "de nuevo", "otra vez"))
    es_consulta_estado = (
        not forzar_vivo
        and any(k in t for k in (
            "como van los procesos", "como van mis procesos", "como va el proceso",
            "estado de los procesos", "estado de mis procesos", "estado del proceso",
            "ultimas actuaciones", "ultima actuacion",
        ))
    )

    if es_consulta_estado:
        ruta_xlsx, total, con_nov, meta = exportar_excel_publicaciones(retornar_meta=True)
        dur = round(time.time() - t0, 2)
        return _formatear_respuesta_chat(
            ruta_xlsx, total, con_nov, meta, dur,
            modo_nota="estado registrado (CPNU + Publicaciones Procesales)",
            forzar_vivo=False,
        )

    if not forzar_vivo and _lock_reciente(RUTA_CHAT_LOCK, 25):
        ruta_xlsx, total, con_nov, meta = exportar_excel_publicaciones(retornar_meta=True)
        _abrir_excel_si_escritorio(ruta_xlsx)
        dur = round(time.time() - t0, 2)
        return _formatear_respuesta_chat(ruta_xlsx, total, con_nov, meta, dur, modo_nota="corte reciente vigente")

    estrategia = {"modo_rapido": False, "razon": "consulta estándar"}
    if not forzar_vivo:
        try:
            import aprendizaje_autonomo
            estrategia = aprendizaje_autonomo.evaluar_estrategia_procesos(procesos)
        except Exception:
            pass

    if estrategia.get("modo_rapido"):
        ruta_xlsx, total, con_nov, meta = exportar_excel_publicaciones(retornar_meta=True)
        _abrir_excel_si_escritorio(ruta_xlsx)
        dur = round(time.time() - t0, 2)
        return _formatear_respuesta_chat(
            ruta_xlsx, total, con_nov, meta, dur,
            modo_nota=f"corte rápido — {estrategia['razon']}",
            forzar_vivo=False,
        )

    est = ciclo_vigilancia(
        notificar=False,
        forzar_completo=forzar_vivo,
        solo_pendientes=es_reanudacion,
        esperas_reintento_ciclo=(),
    )
    ruta_xlsx = est.get("excel_generado")
    total = est.get("total_excel", len(procesos))
    con_nov = est.get("con_novedad_excel", 0)
    meta = est.get("resumen_excel")
    if not ruta_xlsx or meta is None:
        ruta_xlsx, total, con_nov, meta = exportar_excel_publicaciones(est.get("hallazgos_nuevos") or [], retornar_meta=True)

    _abrir_excel_si_escritorio(ruta_xlsx)
    dur = round(time.time() - t0, 2)
    return _formatear_respuesta_chat(ruta_xlsx, total, con_nov, meta, dur, forzar_vivo=forzar_vivo)


if __name__ == "__main__":
    if "--daemon" in sys.argv:
        forzar = "--forzar" in sys.argv
        solo_pend = "--solo-pendientes" in sys.argv
        rads_cli = []
        for idx_a, arg_a in enumerate(sys.argv[1:]):
            if arg_a == "--radicados" and idx_a + 2 < len(sys.argv):
                rads_cli.extend(t.strip() for t in str(sys.argv[idx_a + 2]).split(",") if t.strip())
            elif arg_a.startswith("--radicados="):
                rads_cli.extend(t.strip() for t in arg_a.split("=", 1)[1].split(",") if t.strip())
        hoy = date.today()
        if not forzar and not terminos_rama.es_dia_habil(hoy, incluir_vacancia=True):
            print(json.dumps({
                "omitido": True,
                "fecha": hoy.isoformat(),
                "razon": "Día no hábil judicial (fin de semana, festivo en Colombia o vacancia judicial).",
            }, ensure_ascii=False))
            sys.exit(0)
        res = ciclo_vigilancia(
            notificar=True,
            solo_pendientes=solo_pend,
            radicados_filtro=rads_cli or None,
        )
        print(json.dumps(res, ensure_ascii=False))
    else:
        print(exportar_excel_publicaciones())
