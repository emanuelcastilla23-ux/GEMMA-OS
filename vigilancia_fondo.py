from datetime import datetime
import json
import os
import re
import signal
import sys
import tempfile
import vigilancia_rama as vr

UMBRAL_ATRASO_HORAS = 24
UMBRAL_FALLOS_FONDO = 3
COOLDOWN_NOTIF_ATRASO_HORAS = 6


def _sanitizar_error_externo(raw_msg):
    """Limpia tracebacks, rutas internas y ruido técnico antes de mostrar al usuario."""
    txt = str(raw_msg or "").strip()
    if not txt:
        return ""
    if "Traceback (most recent call last):" in txt:
        lineas = [ln.strip() for ln in txt.splitlines() if ln.strip()]
        ultima = next(
            (ln for ln in reversed(lineas) if not ln.startswith("File ") and not ln.startswith("^")),
            "",
        )
        txt = ultima or ""
    txt = re.sub(r'File\s+"[^"]+",\s*line\s*\d+[^,\n]*,?', "", txt, flags=re.I)
    txt = re.sub(r"(?:/home/[^\s'\",;:]+|[A-Za-z]:\\[^\s'\",;:]+|/(?:usr|var|tmp|opt|etc)/[^\s'\",;:]+)", "", txt)
    txt = re.sub(r"(Authorization\s*:\s*(?:Bearer|Basic|Token)\s+)\S+", r"\1[REDACTED]", txt, flags=re.I)
    txt = re.sub(r"(Bearer\s+)\S+", r"\1[REDACTED]", txt, flags=re.I)
    txt = re.sub(
        r"""(\b(?:api_key|apikey|access_token|refresh_token|client_secret|token|password|passwd|pwd|secret)\s*[:=]\s*)(["']?)[^\s"',;)]+\2""",
        r"\1[REDACTED]",
        txt,
        flags=re.I,
    )
    txt = re.sub(r"[\x00-\x1f\x7f]+", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip(" .,:;-")
    return txt


def _clasificar_motivo_corto_fuente(raw_msg):
    """Devuelve un motivo breve y sanitizado en español para una fuente/portal."""
    limpio = _sanitizar_error_externo(raw_msg)
    low = (str(raw_msg or "") + " " + limpio).lower()
    if not low.strip():
        return "no disponible"
    if any(k in low for k in (
        "presupuesto_agotado", "límite de tiempo local", "limite de tiempo local",
        "cuota local", "leyendo pdfs", "leyendo pdf",
    )):
        return "límite de tiempo local"
    if any(k in low for k in (
        "timeout", "timed out", "read timed out", "connect timeout",
        "deadline", "tiempo de espera", "superó el límite de tiempo",
    )):
        return "con timeout"
    m_5xx = re.search(r"\b(?:http[/\s\d.]*)?(500|502|503|504)\b", low)
    if m_5xx or any(k in low for k in (
        "internal server error", "bad gateway", "service unavailable", "gateway timeout",
    )):
        return f"no disponible (HTTP {m_5xx.group(1)})" if m_5xx else "no disponible (HTTP 5xx)"
    m_4xx = re.search(r"\b(?:http[/\s\d.]*)?(403|429)\b", low)
    if m_4xx or any(k in low for k in ("forbidden", "too many requests", "rate limit")):
        return f"limitado (HTTP {m_4xx.group(1)})" if m_4xx else "limitado temporalmente"
    if any(k in low for k in (
        "dns", "name or service", "nodename", "getaddrinfo",
        "connection refused", "connection reset", "connection aborted",
        "connectionerror", "connection error", "max retries",
        "network is unreachable", "network unreachable", "no route to host",
        "sin internet", "sin conexión", "sin conexion", "failed to establish",
        "ssl", "socket", "urlopen error", "servidor inaccesible",
        "error de red", "no se pudo conectar",
    )):
        return "sin conexión"
    if any(k in low for k in (
        "ocr pendiente", "sin ocr", "sin motor ocr", "motor ocr",
        "tesseract", "pdf escaneado", "no se pudo leer con ocr", "omitido por ocr",
    )):
        return "PDF pendiente de OCR"
    if limpio:
        return limpio[:90]
    return "no disponible"


def formatear_resumen_fuentes(resumen_fuentes, activos=0, es_reintento_selectivo=False):
    """Construye una sola línea discriminada por portal a partir de resumen_fuentes."""
    if not isinstance(resumen_fuentes, dict):
        return ""
    pub = resumen_fuentes.get("publicaciones") if isinstance(resumen_fuentes.get("publicaciones"), dict) else None
    cpnu = resumen_fuentes.get("cpnu") if isinstance(resumen_fuentes.get("cpnu"), dict) else None
    if pub is None and cpnu is None:
        return ""

    es_sel = bool(es_reintento_selectivo or resumen_fuentes.get("es_reintento_selectivo"))
    total_obj_raw = resumen_fuentes.get("total_objetivo")
    try:
        total_obj_n = int(total_obj_raw) if total_obj_raw is not None else 0
    except (TypeError, ValueError):
        total_obj_n = 0
    if total_obj_n > 0:
        base_denom = total_obj_n
    elif es_sel:
        base_denom = 0
    else:
        base_denom = int(activos or 0)
    rads_pub = [
        str(r).strip()
        for r in (resumen_fuentes.get("radicados_pendientes_publicaciones") or [])
        if str(r).strip()
    ]

    parte_pub = None
    pub_ok = True
    if pub is not None:
        completos = int(pub.get("completos") or 0)
        parciales = int(pub.get("parciales") or 0)
        no_conf = int(pub.get("no_confirmadas") or 0)
        total_pub = base_denom if base_denom > 0 else (completos + parciales + no_conf)
        est_pub = str(pub.get("estado") or ("ok" if pub.get("ok") else "error")).strip().lower()
        err_pub = str(pub.get("error") or "").strip()
        if est_pub == "ok" and pub.get("ok", True) and no_conf == 0 and parciales == 0:
            txt_pub = f"Publicaciones Procesales OK ({completos}/{total_pub})" if total_pub > 0 else "Publicaciones Procesales OK"
            pub_ok = True
        else:
            pub_ok = False
            motivo_p = _clasificar_motivo_corto_fuente(err_pub)
            if no_conf > 0:
                proc_lbl = "1 proceso" if no_conf == 1 else f"{no_conf} procesos"
                txt_pub = f"Publicaciones Procesales: {proc_lbl} {motivo_p}"
            elif parciales > 0:
                proc_lbl = "1 proceso parcial" if parciales == 1 else f"{parciales} procesos parciales"
                txt_pub = f"Publicaciones Procesales: {proc_lbl} ({motivo_p})" if err_pub else f"Publicaciones Procesales: {proc_lbl}"
            else:
                txt_pub = f"Publicaciones Procesales {motivo_p}"
            if rads_pub:
                muestra = ", ".join(rads_pub[:3])
                extra = f" (+{len(rads_pub) - 3})" if len(rads_pub) > 3 else ""
                txt_pub += f" ({muestra}{extra})"
        parte_pub = txt_pub

    parte_cpnu = None
    cpnu_ok = True
    if cpnu is not None:
        cons = int(cpnu.get("consultados") or 0)
        con_err = int(cpnu.get("con_error") or 0)
        omit_b = int(cpnu.get("omitidos_breaker") or 0)
        breaker = bool(cpnu.get("breaker_abierto"))
        est_cpnu = str(cpnu.get("estado") or ("ok" if cpnu.get("ok") else "degradado")).strip().lower()
        err_cpnu = str(cpnu.get("error") or "").strip()
        total_cpnu = base_denom if base_denom > 0 else (cons + con_err + omit_b)
        if est_cpnu == "ok" and cpnu.get("ok", True) and con_err == 0 and not breaker:
            ok_n = cons if cons > 0 else total_cpnu
            txt_cpnu = f"CPNU OK ({ok_n}/{total_cpnu})" if total_cpnu > 0 else "CPNU OK"
            cpnu_ok = True
        else:
            cpnu_ok = False
            if breaker or est_cpnu == "degradado_temporal":
                motivo_c = _clasificar_motivo_corto_fuente(err_cpnu) if err_cpnu else "en pausa temporal"
                txt_cpnu = f"CPNU {motivo_c}"
            else:
                motivo_c = _clasificar_motivo_corto_fuente(err_cpnu)
                txt_cpnu = f"CPNU {motivo_c}"
        parte_cpnu = txt_cpnu

    if parte_pub and parte_cpnu:
        if cpnu_ok and not pub_ok:
            return f"{parte_cpnu} · {parte_pub}"
        return f"{parte_pub} · {parte_cpnu}"
    return parte_pub or parte_cpnu or ""


def explicar_error_externo(raw_msg, estado="", resumen_fuentes=None, activos=0, es_reintento_selectivo=False):
    """Convierte errores técnicos/externos en explicación clara en español sin tracebacks ni rutas."""
    linea_fuentes = formatear_resumen_fuentes(
        resumen_fuentes,
        activos=activos,
        es_reintento_selectivo=es_reintento_selectivo,
    )
    if linea_fuentes:
        return linea_fuentes
    est = str(estado or "").strip().lower()
    crudo = str(raw_msg or "").strip()
    limpio = _sanitizar_error_externo(crudo)
    low = (crudo + " " + limpio).lower()

    if est == "cancelada" or any(k in low for k in ("cancelad", "sigterm", "interrumpid")):
        return "Revisión cancelada manualmente antes de terminar."

    if any(k in low for k in (
        "presupuesto_agotado", "límite de tiempo local", "limite de tiempo local",
        "cuota local", "leyendo pdfs", "leyendo pdf",
    )):
        return (
            "Revisión parcial: se alcanzó el límite de tiempo local leyendo PDFs "
            "(el portal respondió; el siguiente ciclo continuará desde la caché)."
        )

    if any(k in low for k in (
        "timeout", "timed out", "read timed out", "connect timeout",
        "deadline", "tiempo de espera", "superó el límite de tiempo",
    )):
        return "El portal de la Rama Judicial tardó demasiado en responder (tiempo de espera agotado)."

    m_5xx = re.search(r"\b(?:http[/\s\d.]*)?(500|502|503|504)\b", low)
    if m_5xx or any(k in low for k in (
        "internal server error", "bad gateway", "service unavailable", "gateway timeout",
    )):
        if m_5xx:
            return f"El portal de la Rama Judicial devolvió un error temporal del servidor (HTTP {m_5xx.group(1)})."
        return "El portal de la Rama Judicial devolvió un error temporal del servidor (HTTP 5xx)."

    m_4xx = re.search(r"\b(?:http[/\s\d.]*)?(403|429)\b", low)
    if m_4xx or any(k in low for k in ("forbidden", "too many requests", "rate limit")):
        if m_4xx:
            return f"El portal de la Rama Judicial rechazó o limitó temporalmente las consultas (HTTP {m_4xx.group(1)})."
        return "El portal de la Rama Judicial rechazó o limitó temporalmente las consultas."

    if any(k in low for k in (
        "dns", "name or service", "nodename", "getaddrinfo",
        "connection refused", "connection reset", "connection aborted",
        "connectionerror", "connection error", "max retries",
        "network is unreachable", "network unreachable", "no route to host",
        "sin internet", "sin conexión", "sin conexion", "failed to establish",
        "ssl", "socket", "urlopen error", "servidor inaccesible",
        "error de red", "no se pudo conectar",
    )):
        return "No se pudo conectar con el portal de la Rama Judicial (sin conexión a internet o servidor inaccesible)."

    if any(k in low for k in (
        "html", "parseo", "parse error", "beautifulsoup", "bs4",
        "selector", "formato", "jsondecodeerror", "expecting value",
        "unexpected token", "markup", "lxml", "pagina distinta", "página distinta",
    )):
        return "El portal de la Rama Judicial respondió con una página distinta a la esperada y no se pudieron leer las actuaciones."

    if any(k in low for k in (
        "ocr pendiente", "sin ocr", "sin motor ocr", "motor ocr",
        "tesseract", "pdf escaneado", "no se pudo leer con ocr", "omitido por ocr",
    )):
        if "tesseract" in low or "sin motor ocr" in low or "motor ocr" in low:
            return "Revisión parcial: el portal respondió, pero hay PDF(s) escaneado(s) sin OCR disponible (falta Tesseract en este equipo)."
        return "Revisión parcial: el portal respondió, pero hay documento(s) PDF pendiente(s) de OCR."

    if limpio and limpio.lower() not in ("error externo", "error_externo", "error", "fallo"):
        return f"Fallo al consultar el portal de la Rama Judicial: {limpio[:180]}."

    if est == "parcial":
        return "Revisión parcial: algunas consultas no pudieron confirmarse con el portal de la Rama Judicial."

    return "No se pudo confirmar la consulta con el portal de la Rama Judicial (respuesta vacía o incompleta)."


def _emitir(linea):
    if sys.stdout is not None:
        try:
            print(linea, flush=True)
        except Exception:
            pass


def _parsear_fecha_revision(valor):
    txt = str(valor or "").strip()
    if not txt:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(txt[:19] if " " in fmt or "T" in fmt else txt[:10], fmt)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(txt.replace("Z", "+00:00"))
        return dt.replace(tzinfo=None) if dt.tzinfo else dt
    except ValueError:
        return None


def evaluar_atraso_vigilancia(info_vig, umbral_horas=UMBRAL_ATRASO_HORAS, ahora=None):
    """Detecta vigilancia atrasada por antigüedad de ultima_revision o fallos repetidos."""
    info = info_vig if isinstance(info_vig, dict) else {}
    ult_rev = str(info.get("ultima_revision") or "").strip()
    try:
        fallos = int(info.get("fallos_consecutivos_fondo", info.get("fallos_fondo", 0)) or 0)
    except (TypeError, ValueError):
        fallos = 0
    ref = ahora if isinstance(ahora, datetime) else datetime.now()
    if ref.tzinfo is not None:
        ref = ref.replace(tzinfo=None)
    dt_rev = _parsear_fecha_revision(ult_rev)
    horas = None
    if dt_rev is not None:
        horas = max(0.0, (ref - dt_rev).total_seconds() / 3600.0)
        if horas > float(umbral_horas):
            return {
                "atrasada": True,
                "horas_atraso": round(horas, 2),
                "ultima_revision": ult_rev,
                "fallos_consecutivos": fallos,
                "mensaje": (
                    f"Vigilancia atrasada: última revisión hace {int(horas)}h "
                    f"({ult_rev}), supera el umbral de {int(umbral_horas)}h."
                ),
            }
    if fallos >= UMBRAL_FALLOS_FONDO:
        return {
            "atrasada": True,
            "horas_atraso": round(horas, 2) if horas is not None else None,
            "ultima_revision": ult_rev,
            "fallos_consecutivos": fallos,
            "mensaje": (
                f"Vigilancia atrasada: {fallos} fallos consecutivos en segundo plano."
            ),
        }
    return {
        "atrasada": False,
        "horas_atraso": round(horas, 2) if horas is not None else None,
        "ultima_revision": ult_rev,
        "fallos_consecutivos": fallos,
        "mensaje": "",
    }


def _leer_estado_vigilancia():
    ruta = getattr(vr, "RUTA_ESTADO", "")
    if not ruta:
        return {}
    import persistencia_json
    data, _ = persistencia_json.leer_json_seguro(
        ruta, dict, tipo_esperado=dict, respaldar_corrupto=True
    )
    return data if isinstance(data, dict) else {}


def _guardar_estado_vigilancia(estado):
    ruta = getattr(vr, "RUTA_ESTADO", "")
    if not ruta or not isinstance(estado, dict):
        return False
    import persistencia_json
    try:
        return persistencia_json.escribir_json_atomico(
            ruta,
            estado,
            usar_lock=True,
            indent=2,
            ensure_ascii=False,
            prefix=".estado_vigilancia.",
        )
    except Exception:
        return False


def _actualizar_fallos_fondo(fallo):
    ruta = getattr(vr, "RUTA_ESTADO", "")
    resultado = {"nuevo": 0}

    def _mutar(data):
        if fallo:
            try:
                actual = int(data.get("fallos_consecutivos_fondo", 0) or 0)
            except (TypeError, ValueError):
                actual = 0
            nuevo = actual + 1
        else:
            nuevo = 0
        data["fallos_consecutivos_fondo"] = nuevo
        resultado["nuevo"] = nuevo

    if not ruta:
        return 0
    import persistencia_json
    try:
        ok = persistencia_json.actualizar_json_atomico(
            ruta,
            _mutar,
            dict,
            tipo_esperado=dict,
            respaldar_corrupto=True,
        )
        return resultado["nuevo"] if ok else 0
    except Exception:
        return 0


def _leer_ultima_revision_estado():
    return str(_leer_estado_vigilancia().get("ultima_revision") or "").strip()


def _notificar_atraso(aviso_atraso, ahora=None, cooldown_horas=COOLDOWN_NOTIF_ATRASO_HORAS):
    if not aviso_atraso:
        return False
    _emitir(aviso_atraso)
    ref = ahora if isinstance(ahora, datetime) else datetime.now()
    if ref.tzinfo is not None:
        ref = ref.replace(tzinfo=None)
    data = _leer_estado_vigilancia()
    dt_prev = _parsear_fecha_revision(data.get("ultimo_aviso_atraso_ts"))
    if dt_prev is not None:
        transcurrido_seg = (ref - dt_prev).total_seconds()
        if 0 <= transcurrido_seg < float(cooldown_horas) * 3600.0:
            return False
    try:
        vr._notificar_escritorio("Vigilancia de Rama Judicial atrasada", aviso_atraso)
    except Exception:
        return False
    marca_atraso = ref.strftime("%Y-%m-%d %H:%M:%S")
    ruta = getattr(vr, "RUTA_ESTADO", "")
    if ruta:
        import persistencia_json
        def _marcar_atraso(est):
            est["ultimo_aviso_atraso_ts"] = marca_atraso
        try:
            persistencia_json.actualizar_json_atomico(
                ruta, _marcar_atraso, dict, tipo_esperado=dict, respaldar_corrupto=True
            )
        except Exception:
            pass
    return True


def _asegurar_grupo_proceso():
    if os.name != "nt" and hasattr(os, "setsid"):
        try:
            os.setsid()
        except OSError:
            pass


def _manejador_sigterm(_signum, _frame):
    try:
        fn = getattr(vr, "terminar_proceso_activo", None)
        if callable(fn):
            fn()
    except Exception:
        pass
    raise SystemExit(143)


def _instalar_manejador_sigterm():
    try:
        signal.signal(signal.SIGTERM, _manejador_sigterm)
    except Exception:
        pass


def _parsear_args_cli(argv=None):
    """Extrae flags selectivos (--solo-pendientes, --radicados) de manera retrocompatible."""
    args = list(sys.argv[1:] if argv is None else argv)
    solo_pend = False
    rads = []
    vistos = set()
    i = 0
    while i < len(args):
        tok = str(args[i] or "").strip()
        if tok == "--solo-pendientes":
            solo_pend = True
        elif tok == "--radicados" and i + 1 < len(args):
            i += 1
            for item in str(args[i] or "").split(","):
                rad = item.strip()
                if rad and rad not in vistos:
                    vistos.add(rad)
                    rads.append(rad)
        elif tok.startswith("--radicados="):
            for item in tok.split("=", 1)[1].split(","):
                rad = item.strip()
                if rad and rad not in vistos:
                    vistos.add(rad)
                    rads.append(rad)
        i += 1
    return solo_pend, rads


def main(argv=None):
    _asegurar_grupo_proceso()
    _instalar_manejador_sigterm()
    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    solo_pend, rads_filtro = _parsear_args_cli(argv)
    kwargs_ciclo = {"notificar": False}
    if solo_pend:
        kwargs_ciclo["solo_pendientes"] = True
    if rads_filtro:
        kwargs_ciclo["radicados_filtro"] = rads_filtro
    try:
        est = vr.ciclo_vigilancia(**kwargs_ciclo)
    except Exception as exc:
        ult_rev = _leer_ultima_revision_estado()
        fallos_fondo = _actualizar_fallos_fondo(fallo=True)
        payload = {
            "ok": False,
            "ultima_revision": ult_rev,
            "en_curso": False,
            "errores_portal": 1,
            "fallos_consecutivos_fondo": fallos_fondo,
            "procesos_activos": 0,
            "hallazgos": [],
            "detalle_error": str(exc)[:400],
            "resumen_fuentes": {},
            "resumen_fuentes_linea": "",
            "radicados_pendientes": [],
            "radicados_pendientes_publicaciones": [],
        }
        atraso = evaluar_atraso_vigilancia(payload)
        payload["atrasada"] = atraso["atrasada"]
        payload["horas_atraso"] = atraso["horas_atraso"]
        payload["aviso_atraso"] = atraso["mensaje"]
        if atraso["atrasada"]:
            _notificar_atraso(atraso["mensaje"])
        _emitir("__VIGILANCIA__" + json.dumps(payload, ensure_ascii=False))
        _emitir("__HALLAZGOS__[]")
        return 1

    h = est.get("hallazgos_nuevos") or []
    meta = est.get("resumen_excel") or {}
    errores = int(meta.get("errores_portal", 0) or 0)
    en_curso = bool(est.get("en_curso", False))
    aviso = str(est.get("aviso") or "").strip()
    if en_curso and not aviso:
        aviso = "Otra copia ya está vigilando"
    if en_curso:
        _emitir(aviso)
    if h:
        cuerpo = "\n".join(vr.formatear_linea_hallazgo(x) for x in h[:3])
        try:
            vr._notificar_escritorio("Novedad en Rama Judicial", cuerpo)
        except Exception:
            pass
    alertas_term = est.get("alertas_terminos") or []
    alertas_term_items = est.get("alertas_terminos_items") or []
    items_notif_term = alertas_term_items if alertas_term_items else alertas_term
    if items_notif_term:
        try:
            vr.notificar_alertas_terminos_con_cooldown(items_notif_term)
        except Exception:
            pass
    revisar_ok = bool(est.get("revisar_ok", False))
    motivo_ciclo = str(est.get("motivo_ciclo") or "").strip().lower()
    presupuesto_agotado = bool(est.get("presupuesto_agotado", False)) or (motivo_ciclo == "presupuesto_agotado")
    no_conf_count = int(est.get("no_confirmadas", est.get("procesos_no_confirmados_count", 0)) or 0)
    es_solo_presupuesto_local = bool(
        presupuesto_agotado and errores == 0 and no_conf_count == 0 and bool(est.get("cpnu_ok", True))
    )
    if en_curso or es_solo_presupuesto_local:
        fallos_fondo = int(_leer_estado_vigilancia().get("fallos_consecutivos_fondo", 0) or 0)
    else:
        fallos_fondo = _actualizar_fallos_fondo(fallo=not revisar_ok)
    resumen_fuentes = est.get("resumen_fuentes") if isinstance(est.get("resumen_fuentes"), dict) else {}
    procesos_activos_n = int(est.get("procesos_activos", 0) or 0)
    es_sel_cli = bool(solo_pend or rads_filtro or est.get("es_reintento_selectivo"))
    resumen_fuentes_linea = formatear_resumen_fuentes(
        resumen_fuentes,
        activos=procesos_activos_n,
        es_reintento_selectivo=es_sel_cli,
    )
    rad_pend_pub = [
        str(r).strip()
        for r in (resumen_fuentes.get("radicados_pendientes_publicaciones") or est.get("radicados_pendientes") or [])
        if str(r).strip()
    ]
    rad_pend = [
        str(r).strip()
        for r in (est.get("radicados_pendientes") or rad_pend_pub)
        if str(r).strip()
    ]
    payload = {
        "ok": revisar_ok,
        "ultima_revision": str(est.get("ultima_revision") or ""),
        "en_curso": en_curso,
        "aviso": aviso,
        "degradado": bool(est.get("degradado", False)),
        "reanudable": bool(est.get("reanudable", False)),
        "motivo_ciclo": motivo_ciclo,
        "presupuesto_agotado": presupuesto_agotado,
        "completos": int(est.get("completos", 0) or 0),
        "parciales": int(est.get("parciales", 0) or 0),
        "causa_real": str(est.get("causa_real") or "")[:320],
        "errores_portal": errores,
        "fallos_consecutivos_fondo": fallos_fondo,
        "radicados_no_confirmados": est.get("radicados_no_confirmados") or [],
        "procesos_no_confirmados": est.get("procesos_no_confirmados") or [],
        "radicados_pendientes": rad_pend,
        "radicados_pendientes_publicaciones": rad_pend_pub,
        "resumen_fuentes": resumen_fuentes,
        "resumen_fuentes_linea": resumen_fuentes_linea,
        "es_reintento_selectivo": bool(solo_pend or rads_filtro),
        "procesos_activos": procesos_activos_n,
        "hallazgos": h,
        "novedades_pendientes": est.get("novedades_pendientes") or [],
        "alertas_terminos": alertas_term,
        "alertas_terminos_items": alertas_term_items,
        "detalle_error": str(est.get("detalle_error") or "")[:400],
    }
    if not en_curso:
        atraso = evaluar_atraso_vigilancia(payload)
        payload["atrasada"] = atraso["atrasada"]
        payload["horas_atraso"] = atraso["horas_atraso"]
        payload["aviso_atraso"] = atraso["mensaje"]
        if atraso["atrasada"]:
            _notificar_atraso(atraso["mensaje"])
    _emitir("__VIGILANCIA__" + json.dumps(payload, ensure_ascii=False))
    _emitir("__HALLAZGOS__" + json.dumps(h, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
