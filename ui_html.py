"""Ventana de GEMMA OS con el diseño HTML (v1.1.2, 7 temas).

Reutiliza toda la lógica de EditorialAvatarWindow (envío, comandos, historial,
callbacks hacia avatar.py) y solo cambia lo que se ve: la vista clásica queda
oculta y se muestra gemma_ui.html dentro de un QWebEngineView.
Si algo falla al montar el HTML, se queda la ventana clásica.
"""
import json
import os
import re
import signal
import sys
import time
from datetime import date, datetime

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QFileDialog, QMainWindow

from ui_editorial.editorial_hud import info_motor_editorial
from ui_editorial.temas_ui import MODOS_BASE
from ui_editorial.ventana import EditorialAvatarWindow

BASE = os.path.dirname(os.path.abspath(__file__))
_PREFIJO = "__GEMMA__"
_TEMAS_HTML = ("obsidian", "nordic", "forest", "alabaster", "espresso", "plum", "sandstone")
_COLORES = {
    "auto": "#8B8DF8",
    "codex": "#5EEAD4",
    "copilot": "#60A5FA",
    "antigravity": "#FBBF24",
    "claude": "#D97757",
    "themis": "#E2C285",
    "opencode": "#38BDF8",
}
_MESES = ("Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic")


_TIMEOUT_DESCARGA_PROVIDENCIA_MS = 120_000
_ERRORES_QPROCESS_ES = {
    QProcess.ProcessError.FailedToStart: "no se pudo iniciar el proceso de descarga",
    QProcess.ProcessError.Crashed: "el proceso de descarga finalizó de forma inesperada",
    QProcess.ProcessError.Timedout: "tiempo de espera del proceso agotado",
    QProcess.ProcessError.WriteError: "error de escritura hacia el proceso de descarga",
    QProcess.ProcessError.ReadError: "error de lectura desde el proceso de descarga",
    QProcess.ProcessError.UnknownError: "error desconocido en el proceso de descarga",
}


class _Aviso(QObject):
    listo = Signal(str, str)


class _SenalMapaProcesal(QObject):
    refresco_listo = Signal(object)


def _fecha_es(iso):
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", str(iso or ""))
    if not m or not 1 <= int(m.group(2)) <= 12:
        return str(iso or "")
    return "%s %s %s" % (m.group(3), _MESES[int(m.group(2)) - 1], m.group(1))


def _fecha_iso_valida(fecha_iso):
    try:
        return datetime.strptime(str(fecha_iso)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def cargar_novedades_pendientes_ui(ruta_estado=None):
    """Lee la lista única novedades_pendientes desde estado_vigilancia.json (fuente 1C)."""
    try:
        import vigilancia_rama as _vr
        return _vr.obtener_novedades_pendientes(ruta_estado=ruta_estado)
    except Exception:
        return []


_CAMPOS_VERIF_PUBLICACION = ("fase", "despacho_confirmado", "radicado_completo", "verificado_en")


def _es_publicacion_sin_verificar_despacho(item):
    """Indica si una publicación visible carece de trazabilidad o confirmación de despacho."""
    if not isinstance(item, dict):
        return True
    return (
        not all(k in item for k in _CAMPOS_VERIF_PUBLICACION)
        or item.get("despacho_confirmado") is not True
    )


def _formatear_publicacion_visible_ui(item):
    """Prepara una publicación visible para la UI marcando entradas antiguas sin verificar despacho."""
    sin_verificar = _es_publicacion_sin_verificar_despacho(item)
    vigente = item.get("vigente") is not False
    fecha_txt = _fecha_es(str(item.get("fecha") or item.get("fecha_iso") or "")[:10])
    return {
        "titulo": str(item.get("archivo") or item.get("descripcion") or "Publicación procesal"),
        "fecha": fecha_txt,
        "vigente": vigente,
        "fase": str(item.get("fase") or ""),
        "despachoConfirmado": False if sin_verificar else bool(item.get("despacho_confirmado")),
        "radicadoCompleto": bool(item.get("radicado_completo")),
        "verificadoEn": str(item.get("verificado_en") or ""),
        "sinVerificarDespacho": sin_verificar,
        "estadoEtiqueta": "sin verificar despacho" if sin_verificar else ("Vigente" if vigente else "Histórico"),
        "tono": "gris" if sin_verificar else "normal",
    }


def _fecha_orden_proceso(proceso, resumen_rama=None):
    """Devuelve la fecha ISO YYYY-MM-DD más reciente entre actuaciones y publicaciones del proceso."""
    candidatas = []
    if isinstance(resumen_rama, dict):
        f_res = str(resumen_rama.get("fechaISO") or "").strip()[:10]
        if _fecha_iso_valida(f_res):
            candidatas.append(f_res)
    if isinstance(proceso, dict):
        for k in ("fecha_iso", "fechaISO", "fecha", "ultima_actuacion_fecha", "ultima_publicacion_fecha"):
            f_k = str(proceso.get(k) or "").strip()[:10]
            if _fecha_iso_valida(f_k):
                candidatas.append(f_k)
        for lista_k in ("historial_portal", "novedades", "ultimas_publicaciones_visibles"):
            items = proceso.get(lista_k) or []
            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    if _es_publicacion_sin_verificar_despacho(item):
                        continue
                    for k in ("fecha_iso", "fechaISO", "fecha"):
                        f_i = str(item.get(k) or "").strip()[:10]
                        if _fecha_iso_valida(f_i):
                            candidatas.append(f_i)
    return max(candidatas) if candidatas else ""


def _resumen_rama_proceso(proceso):
    """Resume la consulta actual sin confundir publicaciones visibles con actuaciones."""
    estado = str(proceso.get("estado_consulta") or "").strip().lower()
    estado_cpnu = str(proceso.get("estado_cpnu") or "").strip().lower()
    ult_cpnu = proceso.get("ultima_actuacion_cpnu") if isinstance(proceso.get("ultima_actuacion_cpnu"), dict) else {}
    cpnu_act = str(ult_cpnu.get("actuacion") or "").strip()
    cpnu_anot = str(ult_cpnu.get("anotacion") or "").strip()
    cpnu_fecha = str(ult_cpnu.get("fecha_actuacion") or "").strip()[:10]
    cpnu_fecha_val = _fecha_iso_valida(cpnu_fecha)
    cpnu_error = str(proceso.get("cpnu_error") or ult_cpnu.get("error") or "").strip()
    cpnu_privado = bool(proceso.get("proceso_privado_cpnu")) or bool(ult_cpnu.get("proceso_privado")) or (
        estado_cpnu == "proceso_privado"
    )
    cpnu_degradado = (not cpnu_privado) and (
        estado_cpnu in ("error_cpnu", "error", "degradado") or bool(cpnu_error)
    )
    portal_degradado = bool(estado) and (
        estado.startswith("error")
        or "timeout" in estado
        or estado in ("degradado", "parcial", "revision_parcial", "reintento_pendiente")
    )
    resumen_cpnu = None
    if cpnu_act:
        texto_cpnu = f"{cpnu_act} — {cpnu_anot}" if cpnu_anot and cpnu_anot.lower() != cpnu_act.lower() else cpnu_act
        if len(texto_cpnu) > 140:
            texto_cpnu = texto_cpnu[:137].rstrip() + "..."
        fecha_cpnu_txt = _fecha_es(cpnu_fecha) if cpnu_fecha_val else ""
        resumen_cpnu = {
            "actuacion": texto_cpnu,
            "fechaISO": cpnu_fecha if cpnu_fecha_val else "",
            "fecha": fecha_cpnu_txt,
            "tipoActuacion": "actuacion",
            "estadoActuacion": "cpnu",
            "fuente": "CPNU",
            "conNovedad": False,
            "etiquetaEstado": f"CPNU · {fecha_cpnu_txt}" if fecha_cpnu_txt else "CPNU",
            "numeroEstado": "",
            "fechaDetectada": str(ult_cpnu.get("fecha_consulta") or "").strip()[:10],
            "fechaPublicacionConocida": bool(cpnu_fecha_val),
            "sinVerificarDespacho": False,
        }

    consulta_actual = (estado.startswith("ok_") and estado != "ok_sin_resultados") or estado == "revision_parcial"
    historial = [
        item for item in (proceso.get("historial_portal") or [])
        if isinstance(item, dict) and not _es_publicacion_sin_verificar_despacho(item)
    ] if consulta_actual else []
    claves_actuales = {
        (str(item.get("titulo") or "").strip(), str(item.get("fecha_iso") or item.get("fecha") or "").strip()[:10])
        for item in historial if isinstance(item, dict)
    }
    novedades_actuales = [
        item for item in (proceso.get("novedades") or [])
        if isinstance(item, dict)
        and not _es_publicacion_sin_verificar_despacho(item)
        and (str(item.get("titulo") or "").strip(), str(item.get("fecha_iso") or item.get("fecha") or "").strip()[:10]) in claves_actuales
    ]
    publicaciones = [item for item in historial if isinstance(item, dict)] + novedades_actuales
    unicas = {}
    for item in publicaciones:
        titulo = str(item.get("titulo") or item.get("archivo") or "").strip()
        fecha = str(item.get("fecha_iso") or item.get("fecha") or "").strip()[:10]
        if titulo:
            unicas[(titulo, fecha)] = item
    if unicas:
        titulo, fecha = max(unicas, key=lambda clave: (_fecha_iso_valida(clave[1]) or date.min, clave[0]))
        item_sel = unicas[(titulo, fecha)]
        fecha_valida = _fecha_iso_valida(fecha)
        es_archivo = bool(re.search(r"\.[a-z0-9]{2,5}$", titulo, re.I))
        es_pub_titulo = es_archivo or bool(item_sel.get("numero_estado")) or bool(
            re.match(r"^(?:estado|traslado|edicto|aviso|fijaci|lista|planilla|publicaci[oó]n)\b", titulo, re.I)
        )
        es_pub = es_pub_titulo or (fecha_valida is None)
        fecha_det = str(item_sel.get("fecha_detectada") or "").strip()[:10]
        numero_estado = str(item_sel.get("numero_estado") or "").strip()
        if not numero_estado:
            from revisar_rama import _extraer_numero_estado
            numero_estado = _extraer_numero_estado(
                str(item_sel.get("archivo") or ""),
                nombre_doc=str(item_sel.get("titulo") or titulo),
            )
        res_portal = {
            "actuacion": titulo,
            "fechaISO": fecha if fecha_valida else "",
            "fecha": _fecha_es(fecha) if fecha_valida else "",
            "tipoActuacion": "publicacion" if es_pub else "actuacion",
            "estadoActuacion": "consulta_actual",
            "fuente": "Publicaciones",
            "conNovedad": False,
            "etiquetaEstado": "Publicación" if es_pub else "Última actuación",
            "numeroEstado": numero_estado,
            "fechaDetectada": fecha_det if _fecha_iso_valida(fecha_det) else "",
            "fechaPublicacionConocida": bool(fecha_valida),
            "sinVerificarDespacho": _es_publicacion_sin_verificar_despacho(item_sel),
        }
        if resumen_cpnu and (cpnu_fecha_val or date.min) >= (fecha_valida or date.min):
            return resumen_cpnu
        return res_portal

    visibles = [
        item for item in (proceso.get("ultimas_publicaciones_visibles") or [])
        if isinstance(item, dict) and not _es_publicacion_sin_verificar_despacho(item)
    ]
    visible = (
        max(
            visibles,
            key=lambda it: (
                _fecha_iso_valida(str(it.get("fecha") or it.get("fecha_iso") or "").strip()[:10]) or date.min
            ),
        )
        if visibles
        else None
    )
    if visible:
        fecha = str(visible.get("fecha") or visible.get("fecha_iso") or "").strip()[:10]
        fecha_valida = _fecha_iso_valida(fecha)
        fecha_txt = _fecha_es(fecha) if fecha_valida else "fecha no disponible"
        fecha_det = str(visible.get("fecha_detectada") or "").strip()[:10]
        titulo_vis = str(visible.get("archivo") or visible.get("descripcion") or "Publicación procesal").strip()
        numero_estado_vis = str(visible.get("numero_estado") or "").strip()
        if not numero_estado_vis:
            from revisar_rama import _extraer_numero_estado
            numero_estado_vis = _extraer_numero_estado(
                str(visible.get("archivo") or ""),
                nombre_doc=str(visible.get("titulo") or visible.get("descripcion") or ""),
            )
        res_vis = {
            "actuacion": titulo_vis,
            "fechaISO": fecha if fecha_valida else "",
            "fecha": _fecha_es(fecha) if fecha_valida else "",
            "tipoActuacion": "publicacion",
            "estadoActuacion": "publicacion_estado",
            "fuente": "Publicaciones",
            "conNovedad": False,
            "etiquetaEstado": (
                f"Publicación en estado: {fecha_txt}"
                if fecha_valida
                else "Publicación sin fecha"
            ),
            "numeroEstado": numero_estado_vis,
            "fechaDetectada": fecha_det if _fecha_iso_valida(fecha_det) else "",
            "fechaPublicacionConocida": bool(fecha_valida),
            "sinVerificarDespacho": _es_publicacion_sin_verificar_despacho(visible),
        }
        if resumen_cpnu and (cpnu_fecha_val or date.min) >= (fecha_valida or date.min):
            return resumen_cpnu
        return res_vis
    if resumen_cpnu:
        return resumen_cpnu
    if cpnu_privado and not portal_degradado:
        nota_priv = (
            str(ult_cpnu.get("nota") or proceso.get("cpnu_nota") or "").strip()
            or "Proceso privado en CPNU (actuaciones restringidas; vigilancia vía Publicaciones Procesales)"
        )
        return {
            "actuacion": "No hay actuaciones registradas",
            "cpnuNota": nota_priv,
            "fechaISO": "",
            "fecha": "",
            "tipoActuacion": "ninguna",
            "estadoActuacion": "proceso_privado",
            "fuente": "CPNU",
            "conNovedad": False,
            "etiquetaEstado": "Proceso privado en CPNU",
            "numeroEstado": "",
            "fechaDetectada": "",
            "fechaPublicacionConocida": False,
            "sinVerificarDespacho": False,
        }
    if cpnu_degradado or portal_degradado:
        aviso = (
            "Consulta parcial / CPNU no disponible"
            if cpnu_degradado
            else "Consulta parcial / portal no disponible"
        )
        return {
            "actuacion": aviso,
            "fechaISO": "",
            "fecha": "",
            "tipoActuacion": "ninguna",
            "estadoActuacion": "consulta_parcial",
            "fuente": "CPNU" if cpnu_degradado else "Publicaciones",
            "conNovedad": False,
            "etiquetaEstado": aviso,
            "numeroEstado": "",
            "fechaDetectada": "",
            "fechaPublicacionConocida": False,
            "sinVerificarDespacho": False,
        }
    return {
        "actuacion": "Sin actuaciones registradas",
        "fechaISO": "",
        "fecha": "",
        "tipoActuacion": "ninguna",
        "estadoActuacion": "sin_actuaciones",
        "fuente": "",
        "conNovedad": False,
        "etiquetaEstado": "Sin actuaciones registradas",
        "numeroEstado": "",
        "fechaDetectada": "",
        "fechaPublicacionConocida": False,
        "sinVerificarDespacho": False,
    }


def _formatear_publicacion_ui(resumen_rama):
    """Aplica reglas de presentación de publicaciones para _lista_procesos."""
    resumen = dict(resumen_rama)
    if resumen.get("tipoActuacion") != "publicacion":
        return resumen
    fecha_iso = resumen.get("fechaISO") or ""
    fecha_valida = _fecha_iso_valida(fecha_iso)
    fecha_det = str(resumen.get("fechaDetectada") or "").strip()[:10]
    fecha_det_val = fecha_det if _fecha_iso_valida(fecha_det) else ""
    num_estado = str(resumen.get("numeroEstado") or "").strip()
    if resumen.get("estadoActuacion") == "publicacion_estado":
        if fecha_valida:
            fecha_txt = _fecha_es(fecha_iso)
            if num_estado:
                etiqueta = f"Publicación en estado {num_estado}: {fecha_txt}"
            else:
                etiqueta = f"Publicación en estado: {fecha_txt}"
        elif fecha_det_val:
            etiqueta = f"Publicación sin fecha · detectada {fecha_det_val}"
        elif num_estado:
            etiqueta = f"Publicación sin fecha · estado {num_estado}"
        else:
            etiqueta = "Publicación sin fecha"
    elif fecha_valida:
        fecha_txt = _fecha_es(fecha_iso)
        if num_estado:
            etiqueta = f"Publicación · estado {num_estado} · {fecha_txt}"
        else:
            etiqueta = f"Publicación · {fecha_txt}"
    elif fecha_det_val:
        etiqueta = f"Publicación sin fecha · detectada {fecha_det_val}"
    else:
        etiqueta = "Publicación sin fecha"
    resumen["actuacion"] = "Publicación"
    resumen["etiquetaEstado"] = etiqueta
    resumen["fechaISO"] = fecha_iso if fecha_valida else ""
    resumen["fecha"] = _fecha_es(fecha_iso) if fecha_valida else ""
    return resumen


def evaluar_aviso_ocr_pendientes(info_vig):
    """Construye aviso para PDFs con OCR pendiente registrados en estado_vigilancia.json."""
    info = info_vig if isinstance(info_vig, dict) else {}
    raw = info.get("pdfs_ocr_pendientes")
    if not isinstance(raw, list):
        raw = []
    pendientes = [x for x in raw if x is not None and str(x).strip()]
    cantidad = len(pendientes)
    if cantidad <= 0:
        return {"mostrar": False, "cantidad": 0, "mensaje": "", "pendientes": []}
    mensaje = (
        "1 PDF pendiente de OCR manual."
        if cantidad == 1
        else f"{cantidad} PDFs pendientes de OCR manual."
    )
    return {
        "mostrar": True,
        "cantidad": cantidad,
        "mensaje": mensaje,
        "pendientes": pendientes,
    }


def _es_ruta_ocr_temporal_segura(ruta_pdf, base_dir=None):
    if not ruta_pdf:
        return False
    base = base_dir or os.path.dirname(os.path.abspath(__file__))
    carpeta_permitida = os.path.realpath(os.path.join(base, "runtime", "ocr_pendientes"))
    ruta_real = os.path.realpath(ruta_pdf)
    try:
        dentro = os.path.commonpath([carpeta_permitida, ruta_real]) == carpeta_permitida
    except ValueError:
        return False
    if not dentro or ruta_real == carpeta_permitida:
        return False
    nombre = os.path.basename(ruta_real)
    return bool(re.fullmatch(r"[0-9a-f]{64}\.pdf", nombre))


import threading as _threading

TIMEOUT_OCR_PDF_SEGUNDOS = 120
_OCR_REPROCESO_LOCK = _threading.Lock()
_OCR_AUTO_FALLIDOS = set()


def reprocesar_pdfs_ocr_pendientes(
    ruta_estado,
    extractor=None,
    timeout_segundos=TIMEOUT_OCR_PDF_SEGUNDOS,
    modo="manual",
    fallidos_auto=None,
    lock=None,
    ruta_cache=None,
):
    """Reprocesa los PDFs listados en pdfs_ocr_pendientes y limpia los completados en estado_vigilancia.json."""
    import concurrent.futures
    import json
    import logging
    import subprocess
    import tempfile

    _log = logging.getLogger(__name__)
    candado = lock if lock is not None else _OCR_REPROCESO_LOCK
    fallidos_set = fallidos_auto if fallidos_auto is not None else _OCR_AUTO_FALLIDOS
    es_auto = (modo == "auto")

    if not candado.acquire(blocking=False):
        return {"ok": False, "procesados": 0, "restantes": 0, "omitidos": 0, "error": "en_proceso"}

    try:
        return _reprocesar_pdfs_ocr_pendientes_impl(
            ruta_estado,
            extractor=extractor,
            timeout_segundos=timeout_segundos,
            es_auto=es_auto,
            fallidos_set=fallidos_set,
            _log=_log,
            ruta_cache=ruta_cache,
        )
    finally:
        candado.release()


def _reprocesar_pdfs_ocr_pendientes_impl(
    ruta_estado,
    extractor=None,
    timeout_segundos=TIMEOUT_OCR_PDF_SEGUNDOS,
    es_auto=False,
    fallidos_set=None,
    _log=None,
    ruta_cache=None,
):
    import concurrent.futures
    import json
    import logging
    import subprocess
    import tempfile

    if _log is None:
        _log = logging.getLogger(__name__)
    if fallidos_set is None:
        fallidos_set = _OCR_AUTO_FALLIDOS

    if not ruta_estado or not os.path.exists(ruta_estado):
        return {"ok": False, "procesados": 0, "restantes": 0, "omitidos": 0, "error": "estado_no_disponible"}
    try:
        with open(ruta_estado, encoding="utf-8") as f:
            info = json.load(f)
    except Exception:
        return {"ok": False, "procesados": 0, "restantes": 0, "omitidos": 0, "error": "estado_invalido"}

    if not isinstance(info, dict):
        return {"ok": False, "procesados": 0, "restantes": 0, "omitidos": 0, "error": "estado_invalido"}

    raw = info.get("pdfs_ocr_pendientes")
    pendientes = list(raw) if isinstance(raw, list) else []
    if not pendientes:
        return {"ok": True, "procesados": 0, "restantes": 0, "omitidos": 0}

    if extractor is None:
        import ocr_pdf_rama

        def extractor(ruta_pdf):
            return ocr_pdf_rama.extraer_texto_pdf(
                ruta_pdf,
                habilitar_ocr=True,
                saltar_si_excede_paginas=False,
                max_segundos_ocr=timeout_segundos,
            )

    def _clave_ocr_item(it):
        if isinstance(it, dict):
            ruta_i = str(it.get("ruta") or it.get("path") or it.get("archivo") or "").strip()
            return ("dict", ruta_i, str(it.get("radicado") or "").strip(), str(it.get("motivo") or "").strip())
        return ("str", str(it or "").strip())

    procesados = 0
    omitidos = 0
    restantes_count = 0
    procesados_claves = set()
    motivos_fallo = []

    def _agregar_motivo(m):
        m_txt = str(m or "").strip()
        if m_txt and m_txt not in motivos_fallo:
            motivos_fallo.append(m_txt)

    for item in pendientes:
        if isinstance(item, dict):
            ruta_pdf = str(item.get("ruta") or item.get("path") or item.get("archivo") or "").strip()
        else:
            ruta_pdf = str(item or "").strip()
        if not ruta_pdf:
            omitidos += 1
            procesados_claves.add(_clave_ocr_item(item))
            continue
        if not os.path.isfile(ruta_pdf):
            omitidos += 1
            restantes_count += 1
            _agregar_motivo("archivo_no_encontrado")
            if es_auto:
                fallidos_set.add(os.path.basename(ruta_pdf) or ruta_pdf)
            continue
        clave_fallo = os.path.basename(ruta_pdf) or ruta_pdf
        if es_auto and clave_fallo in fallidos_set:
            omitidos += 1
            restantes_count += 1
            continue
        max_bytes_ocr = 50 * 1024 * 1024
        try:
            tamano_pdf = os.path.getsize(ruta_pdf)
        except OSError:
            omitidos += 1
            restantes_count += 1
            _agregar_motivo("archivo_no_encontrado")
            if es_auto:
                fallidos_set.add(clave_fallo)
            continue
        if tamano_pdf > max_bytes_ocr:
            omitidos += 1
            restantes_count += 1
            _agregar_motivo("archivo_demasiado_grande")
            if es_auto:
                fallidos_set.add(clave_fallo)
            continue
        try:
            pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            fut = pool.submit(extractor, ruta_pdf)
            try:
                res = fut.result(timeout=timeout_segundos)
            finally:
                pool.shutdown(wait=False, cancel_futures=True)
            if isinstance(res, dict) and res.get("ocr_pendiente"):
                restantes_count += 1
                _agregar_motivo(res.get("ocr_omitido_motivo") or "ocr_pendiente")
                if es_auto:
                    fallidos_set.add(clave_fallo)
            else:
                texto_extraido = res.get("texto", "") if isinstance(res, dict) else str(res or "")
                with open(ruta_pdf, "rb") as f_pdf:
                    raw_pdf_bytes = f_pdf.read()
                if raw_pdf_bytes:
                    import revisar_rama

                    revisar_rama.guardar_estado_pdf_cacheado(
                        raw_pdf_bytes,
                        texto_extraido,
                        nombre_doc=os.path.basename(ruta_pdf),
                        ruta_cache=ruta_cache,
                    )
                procesados += 1
                procesados_claves.add(_clave_ocr_item(item))
                fallidos_set.discard(clave_fallo)
                if _es_ruta_ocr_temporal_segura(ruta_pdf):
                    try:
                        os.remove(ruta_pdf)
                    except OSError:
                        pass
        except (concurrent.futures.TimeoutError, TimeoutError, subprocess.TimeoutExpired):
            restantes_count += 1
            _agregar_motivo("timeout_ocr")
            if es_auto:
                fallidos_set.add(clave_fallo)
            _log.warning("Timeout OCR (%ss) en %s", timeout_segundos, os.path.basename(ruta_pdf))
        except Exception as exc:
            restantes_count += 1
            _agregar_motivo(type(exc).__name__ or "error_ocr")
            if es_auto:
                fallidos_set.add(clave_fallo)

    import persistencia_json

    res_ocr = {"restantes": restantes_count}

    def _limpiar_ocr(info_actual):
        actual_raw = info_actual.get("pdfs_ocr_pendientes")
        actual_lista = list(actual_raw) if isinstance(actual_raw, list) else []
        if procesados_claves:
            restantes_merged = [it for it in actual_lista if _clave_ocr_item(it) not in procesados_claves]
        else:
            restantes_merged = actual_lista
        info_actual["pdfs_ocr_pendientes"] = restantes_merged
        info_actual["pdfs_ocr_pendientes_count"] = len(restantes_merged)
        res_ocr["restantes"] = len(restantes_merged)

    try:
        actualizado = persistencia_json.actualizar_json_atomico(
            ruta_estado,
            _limpiar_ocr,
            dict,
            tipo_esperado=dict,
            respaldar_corrupto=True,
        )
    except Exception:
        return {"ok": False, "procesados": procesados, "restantes": restantes_count, "omitidos": omitidos, "error": "escritura_fallida"}

    if not actualizado:
        return {"ok": False, "procesados": procesados, "restantes": restantes_count, "omitidos": omitidos, "error": "estado_invalido"}

    return {
        "ok": True,
        "procesados": procesados,
        "restantes": res_ocr["restantes"],
        "omitidos": omitidos,
        "motivos_fallo": motivos_fallo,
    }


def evaluar_aviso_terminos(info_vig, ultimas_claves_avisadas=None):
    """Construye aviso visible deduplicado de alertas de términos (vencidos y próximos)."""
    info = info_vig if isinstance(info_vig, dict) else {}
    raw_items = info.get("alertas_terminos_items")
    raw_txt = info.get("alertas_terminos")
    claves = []
    textos = []
    vistos = set()
    if isinstance(raw_items, list) and raw_items:
        for it in raw_items:
            if not isinstance(it, dict):
                continue
            clave = str(it.get("clave") or "").strip()
            if not clave:
                tid = str(it.get("id") or "").strip()
                venc = str(it.get("fecha_vencimiento") or "").strip()
                estado = str(it.get("estado") or "activo").strip().lower()
                clave = f"{tid}|{venc}|{estado}" if (tid or venc) else str(it.get("texto") or "").strip()
            if clave and clave not in vistos:
                vistos.add(clave)
                claves.append(clave)
                txt = str(it.get("texto") or "").strip()
                if txt:
                    textos.append(txt)
    elif isinstance(raw_txt, list) and raw_txt:
        for t in raw_txt:
            txt = str(t or "").strip()
            if txt and txt not in vistos:
                vistos.add(txt)
                claves.append(txt)
                textos.append(txt)
    prev = set(ultimas_claves_avisadas or [])
    if not claves:
        return {
            "mostrar": False,
            "cantidad": 0,
            "mensaje": "",
            "claves": [],
            "emitir_toast": False,
        }
    nuevas = [c for c in claves if c not in prev]
    resumen = "; ".join(textos[:2]) if textos else f"{len(claves)} alerta(s) de términos"
    if len(claves) > 2:
        resumen += f" (+{len(claves) - 2} más)"
    return {
        "mostrar": True,
        "cantidad": len(claves),
        "mensaje": f"⏳ Términos: {resumen}",
        "claves": claves,
        "emitir_toast": bool(nuevas),
    }


def evaluar_aviso_atraso_vigilancia(info_vig, ultimo_ciclo_atraso="", umbral_horas=24, ahora=None):
    """Construye aviso visible si ultima_revision supera el umbral o hay fallos repetidos."""
    import vigilancia_fondo
    res = vigilancia_fondo.evaluar_atraso_vigilancia(info_vig, umbral_horas=umbral_horas, ahora=ahora)
    if res["atrasada"]:
        clave = f"atraso:{res['ultima_revision']}|{res['fallos_consecutivos']}"
        return {
            "mostrar": True,
            "atrasada": True,
            "horas_atraso": res["horas_atraso"],
            "mensaje": res["mensaje"],
            "ciclo_id": clave,
            "emitir_toast": clave != str(ultimo_ciclo_atraso or ""),
        }
    return {
        "mostrar": False,
        "atrasada": False,
        "horas_atraso": res["horas_atraso"],
        "mensaje": "",
        "ciclo_id": "",
        "emitir_toast": False,
    }


def _formatear_fecha_bitacora(ts_raw):
    from datetime import datetime
    txt = str(ts_raw or "").strip()
    if not txt:
        return "sin hora"
    try:
        dt = datetime.fromisoformat(txt.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt.strftime("%d/%m %H:%M")
    except ValueError:
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}:\d{2})", txt)
        if m:
            return f"{m.group(3)}/{m.group(2)} {m.group(4)}"
        return txt[:16]


def _extraer_int_msg(mensaje, clave):
    m = re.search(rf"\b{re.escape(clave)}\s*=\s*(\d+)", str(mensaje or ""))
    return int(m.group(1)) if m else 0


def obtener_revisiones_recientes(ruta_bitacora=None, limite=5):
    """Lee las últimas `limite` revisiones desde bitacora_ejecucion.jsonl (más reciente primero)."""
    from datetime import datetime
    try:
        lim = max(0, int(limite))
    except (TypeError, ValueError):
        lim = 5
    if lim == 0:
        return []
    try:
        import bitacora_ejecucion as _be
        ruta = os.path.abspath(str(ruta_bitacora)) if ruta_bitacora else _be.resolver_ruta()
    except Exception:
        ruta = os.path.abspath(str(ruta_bitacora)) if ruta_bitacora else os.path.join(BASE, "runtime", "bitacora_ejecucion.jsonl")
    if not os.path.isfile(ruta):
        return []
    try:
        from vigilancia_fondo import explicar_error_externo, formatear_resumen_fuentes
    except Exception:
        def explicar_error_externo(raw_msg, estado="", resumen_fuentes=None, activos=0):
            return str(raw_msg or "No se pudo confirmar la consulta con el portal de la Rama Judicial.")

        def formatear_resumen_fuentes(_resumen_fuentes, activos=0):
            return ""

    parseadas = []
    try:
        with open(ruta, encoding="utf-8", errors="replace") as f:
            for idx, ln in enumerate(f):
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    item = json.loads(ln)
                except (ValueError, TypeError):
                    continue
                if not isinstance(item, dict):
                    continue
                evento = str(item.get("evento") or "").strip().lower()
                modulo = str(item.get("modulo") or "").strip().lower()
                mensaje = str(item.get("mensaje") or "").strip()
                if evento != "ciclo_vigilancia" and not (
                    modulo == "vigilancia_rama" and "ciclo vigilancia" in mensaje.lower()
                ):
                    continue
                ctx = item.get("contexto") if isinstance(item.get("contexto"), dict) else {}
                nivel = str(item.get("nivel") or "INFO").strip().upper()

                activos = ctx.get("activos")
                if activos is None:
                    activos = _extraer_int_msg(mensaje, "activos")
                novedades = ctx.get("novedades")
                if novedades is None:
                    novedades = _extraer_int_msg(mensaje, "novedades")
                no_conf = ctx.get("no_confirmadas")
                if no_conf is None:
                    no_conf = _extraer_int_msg(mensaje, "no_confirmadas")
                if not no_conf:
                    no_conf = int(ctx.get("errores_portal", 0) or 0) + int(ctx.get("reintentos_pendientes", 0) or 0)
                parciales = int(ctx.get("parciales", ctx.get("revisiones_parciales", _extraer_int_msg(mensaje, "parciales"))) or 0)
                activos = int(activos or 0)
                novedades = int(novedades or 0)
                no_conf = int(no_conf or 0)
                if ctx.get("completos") is not None:
                    completos = max(0, int(ctx.get("completos") or 0))
                else:
                    completos = max(0, activos - no_conf - parciales) if activos > 0 else 0
                verificados = completos

                crudo_estado = (
                    f"{ctx.get('causa_real') or ''} {ctx.get('detalle_error') or ''} {ctx.get('error') or ''} {mensaje}"
                ).lower()
                es_ocr_parcial = any(
                    k in crudo_estado
                    for k in ("ocr pendiente", "tesseract", "pdf escaneado", "sin motor ocr", "motor ocr", "sin ocr")
                )
                es_presupuesto_local = (
                    bool(ctx.get("presupuesto_agotado"))
                    or str(ctx.get("motivo_ciclo") or "").strip().lower() == "presupuesto_agotado"
                    or any(
                        k in crudo_estado
                        for k in (
                            "presupuesto_agotado", "límite de tiempo local", "limite de tiempo local",
                            "cuota local", "leyendo pdfs", "leyendo pdf",
                        )
                    )
                )
                resumen_fuentes = ctx.get("resumen_fuentes") if isinstance(ctx.get("resumen_fuentes"), dict) else None
                resumen_fuentes_linea = formatear_resumen_fuentes(resumen_fuentes, activos=activos) if resumen_fuentes else ""
                rads_pend_fuente = []
                if resumen_fuentes:
                    raw_rads = resumen_fuentes.get("radicados_pendientes_publicaciones") or ctx.get("radicados_pendientes") or []
                else:
                    raw_rads = ctx.get("radicados_pendientes") or []
                for _rad in raw_rads:
                    _rtxt = str(_rad or "").strip()
                    if _rtxt and _rtxt not in rads_pend_fuente:
                        rads_pend_fuente.append(_rtxt)

                fuente_falla = False
                pub_error_total = False
                if resumen_fuentes:
                    _pub = resumen_fuentes.get("publicaciones") if isinstance(resumen_fuentes.get("publicaciones"), dict) else {}
                    _cpnu = resumen_fuentes.get("cpnu") if isinstance(resumen_fuentes.get("cpnu"), dict) else {}
                    _pub_est = str(_pub.get("estado") or "").strip().lower()
                    _cpnu_est = str(_cpnu.get("estado") or "").strip().lower()
                    if _pub and (_pub.get("ok") is False or _pub_est in ("error", "parcial")):
                        fuente_falla = True
                        pub_error_total = (_pub_est == "error" and activos > 0 and no_conf >= activos)
                    if _cpnu and (_cpnu.get("ok") is False or _cpnu_est in ("degradado", "degradado_temporal")):
                        fuente_falla = True

                estado_raw = str(ctx.get("estado_revision") or "").strip().lower()
                if estado_raw in ("ok", "novedades", "parcial", "error_externo", "cancelada"):
                    if estado_raw == "error_externo" and (es_ocr_parcial or es_presupuesto_local) and (parciales > 0 or no_conf == 0):
                        estado = "parcial"
                    elif estado_raw in ("ok", "novedades") and fuente_falla:
                        estado = "error_externo" if pub_error_total else "parcial"
                    else:
                        estado = estado_raw
                elif "cancelad" in mensaje.lower():
                    estado = "cancelada"
                elif (es_ocr_parcial or es_presupuesto_local) and (parciales > 0 or no_conf < activos or activos == 0):
                    estado = "parcial"
                elif nivel == "ERROR" or (ctx.get("revisar_ok") is False and activos > 0 and no_conf >= activos):
                    estado = "error_externo"
                elif nivel == "WARN" or bool(ctx.get("degradado")) or no_conf > 0 or parciales > 0 or fuente_falla:
                    estado = "parcial"
                elif novedades > 0:
                    estado = "novedades"
                else:
                    estado = "ok"

                expl = str(ctx.get("explicacion") or "").strip()
                if resumen_fuentes_linea and estado in ("error_externo", "parcial"):
                    expl = resumen_fuentes_linea
                elif not expl:
                    if estado in ("error_externo", "parcial", "cancelada"):
                        crudo_err = str(ctx.get("causa_real") or ctx.get("detalle_error") or ctx.get("error") or mensaje).strip()
                        if crudo_err.lower().startswith("ciclo vigilancia completado"):
                            crudo_err = ""
                        expl = explicar_error_externo(crudo_err, estado=estado, resumen_fuentes=resumen_fuentes, activos=activos)
                    elif estado == "novedades":
                        expl = f"Revisión completada con {novedades} novedad(es) en {activos} proceso(s)."
                    else:
                        expl = (
                            f"Revisión completada: {activos} proceso(s) verificado(s) sin novedades."
                            if activos > 0 else "Revisión completada sin novedades."
                        )

                ts_raw = str(item.get("ts") or "").strip()
                try:
                    dt_sort = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                    if dt_sort.tzinfo is not None:
                        dt_sort = dt_sort.astimezone().replace(tzinfo=None)
                    sort_key = (1, dt_sort.timestamp(), idx)
                except ValueError:
                    sort_key = (0, 0.0, idx)

                parseadas.append((sort_key, {
                    "ts": ts_raw,
                    "fecha": _formatear_fecha_bitacora(ts_raw),
                    "estado": estado,
                    "verificados": verificados,
                    "completos": completos,
                    "parciales": parciales,
                    "activos": activos,
                    "no_confirmadas": no_conf,
                    "novedades": novedades,
                    "causa_real": str(ctx.get("causa_real") or "").strip(),
                    "explicacion": expl,
                    "resumen_fuentes": resumen_fuentes or {},
                    "resumen_fuentes_linea": resumen_fuentes_linea,
                    "radicados_pendientes": rads_pend_fuente,
                }))
    except OSError:
        return []

    parseadas.sort(key=lambda par: par[0], reverse=True)
    return [par[1] for par in parseadas[:lim]]


def evaluar_aviso_no_confirmadas(info_vig, ultimo_ciclo_avisado=""):
    """Construye aviso visible sin spam: solo avisa si pasa de 0 a >0 o cambia el conjunto no confirmado."""
    info = info_vig if isinstance(info_vig, dict) else {}
    resumen_xl = info.get("resumen_excel") if isinstance(info.get("resumen_excel"), dict) else {}
    detalles_no_conf = []
    raw_detalles = info.get("procesos_no_confirmados")
    if isinstance(raw_detalles, (list, tuple)) and raw_detalles and all(isinstance(x, dict) for x in raw_detalles):
        for item in raw_detalles:
            rad_i = str(item.get("radicado") or "").strip()
            nom_i = str(item.get("nombre") or rad_i or "Proceso").strip()
            desde_i = str(
                item.get("sin_verificar_desde")
                or item.get("desde")
                or item.get("ultima_verificacion")
                or "sin verificación previa"
            ).strip()
            detalles_no_conf.append({
                "radicado": rad_i,
                "nombre": nom_i,
                "sin_verificar_desde": desde_i,
            })

    procesos_raw = None
    for campo in ("radicados_no_confirmados", "procesos_no_confirmados", "radicados_pendientes"):
        val = info.get(campo)
        if isinstance(val, (list, tuple, set)):
            if campo == "procesos_no_confirmados" and detalles_no_conf:
                procesos_raw = [d["radicado"] or d["nombre"] for d in detalles_no_conf]
            else:
                procesos_raw = val
            break
    conjunto = sorted({str(x).strip() for x in (procesos_raw or []) if str(x).strip()})
    raw_err = info.get("errores_portal")
    if raw_err is None:
        raw_err = resumen_xl.get("errores_portal", 0)
    try:
        no_confirmadas = int(raw_err or 0)
    except (TypeError, ValueError):
        no_confirmadas = 0
    if no_confirmadas <= 0 and detalles_no_conf:
        no_confirmadas = len(detalles_no_conf)
    elif no_confirmadas <= 0 and isinstance(info.get("radicados_no_confirmados"), (list, tuple, set)):
        no_confirmadas = len(conjunto)
    if no_confirmadas > 0:
        if detalles_no_conf:
            partes = [
                f"{d['nombre']} (no se verifica desde {d['sin_verificar_desde']})"
                for d in detalles_no_conf
            ]
            if len(partes) == 1 and no_confirmadas == 1:
                mensaje = f"Proceso sin confirmar: {partes[0]}"
            else:
                mensaje = f"{no_confirmadas} procesos sin confirmar: " + "; ".join(partes)
        else:
            mensaje = f"{no_confirmadas} procesos no se pudieron confirmar en la última revisión"
        clave_estado = f"err:{no_confirmadas}|" + ",".join(conjunto) if conjunto else f"err:{no_confirmadas}"
        return {
            "mostrar": True,
            "no_confirmadas": no_confirmadas,
            "mensaje": mensaje,
            "procesos": detalles_no_conf,
            "ciclo_id": clave_estado,
            "emitir_toast": clave_estado != str(ultimo_ciclo_avisado or ""),
        }
    return {
        "mostrar": False,
        "no_confirmadas": 0,
        "mensaje": "",
        "procesos": [],
        "ciclo_id": "",
        "emitir_toast": False,
    }


class _Pagina(QWebEnginePage):
    def __init__(self, ventana, parent=None):
        super().__init__(parent)
        self._ventana = ventana

    def javaScriptConsoleMessage(self, nivel, mensaje, linea, origen):
        if mensaje.startswith(_PREFIJO):
            try:
                datos = json.loads(mensaje[len(_PREFIJO):])
            except ValueError:
                return
            QTimer.singleShot(0, lambda d=datos: self._ventana._al_evento_js(d))


class _ProxyBoton:
    """Reenvía todo al botón real y avisa a la página cuando cambia el texto."""

    def __init__(self, real, al_texto):
        self._real = real
        self._al_texto = al_texto

    def setText(self, texto):
        self._real.setText(texto)
        self._al_texto(texto)

    def __getattr__(self, nombre):
        return getattr(self._real, nombre)


class _ProxyEntrada:
    def __init__(self, real, al_foco):
        self._real = real
        self._al_foco = al_foco

    def setFocus(self, *args):
        self._al_foco()

    def __getattr__(self, nombre):
        return getattr(self._real, nombre)


class HtmlAvatarWindow(EditorialAvatarWindow):
    _web_ok = False
    _web_listo = False
    _cola_js = None
    _rad_original = None
    _estado_enviado = None
    _motor_enviado = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._cola_js = []
        self._rad_original = {}
        self._estado_enviado = {}
        try:
            self._montar_web()
        except Exception as error:  # se queda la ventana clásica
            self._web_ok = False
            print("[ui_html] no pude montar la interfaz HTML:", error, flush=True)
        try:
            from ui_correo import GestorCorreo
            self._gestor_correo = GestorCorreo(self)
        except Exception as error:
            print("[ui_html] correo asistido no disponible:", error, flush=True)
        # Vigilancia de Rama Judicial: primera revisión a los 2 min, luego cada 15 min
        try:
            if not hasattr(self, "_vig_timer"):
                self._iniciar_vigilancia()
        except Exception as error:
            print("[ui_html] vigilancia no iniciada:", error, flush=True)

    # ------------------------------------------------------------------ montaje
    def _montar_web(self):
        ruta = os.path.join(BASE, "gemma_ui.html")
        if not os.path.exists(ruta):
            raise FileNotFoundError(ruta)
        web = QWebEngineView(self)
        pagina = _Pagina(self, web)
        web.setPage(pagina)
        ajustes = pagina.settings()
        ajustes.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, True)
        ajustes.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        ajustes.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        try:
            ajustes.setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
        except Exception:
            pass
        pagina.setBackgroundColor(QColor("#0F1117"))
        web.setAcceptDrops(False)
        self._web = web
        self._pagina = pagina

        self.mira_button = _ProxyBoton(self.mira_button, lambda t: self._js_estado("setMira", t))
        self.input = _ProxyEntrada(self.input, self._foco_web)

        viejo = self.takeCentralWidget()
        if viejo is not None:
            viejo.hide()
        self._vista_clasica = viejo  # se mantiene viva: la lógica sigue usando sus widgets
        self._detener_animaciones_clasicas()
        self.setCentralWidget(web)
        self.setMinimumSize(560, 640)
        self.resize(720, 860)
        web.load(QUrl.fromLocalFile(os.path.abspath(ruta)))
        self._web_ok = True

        self.system_mode.currentIndexChanged.connect(lambda *_: self._sincronizar())
        self._reloj = QTimer(self)
        self._reloj.timeout.connect(self._sincronizar)
        self._reloj.start(5000)

        from PySide6.QtWidgets import QApplication
        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.aboutToQuit.connect(self.cerrar_recursos_web)

    def _detener_animaciones_clasicas(self):
        """Detiene todos los timers a 60 FPS de la vista clásica oculta."""
        if hasattr(self, "aura") and hasattr(self.aura, "detener"):
            try:
                self.aura.detener()
            except Exception:
                pass
        for attr in ("command_deck", "skeleton", "stepper", "title", "splash", "engine_banner"):
            widget = getattr(self, attr, None)
            if widget is None:
                continue
            for fn in ("detener", "ocultar"):
                metodo = getattr(widget, fn, None)
                if callable(metodo) and attr in ("command_deck", "skeleton", "engine_banner"):
                    try:
                        metodo()
                    except Exception:
                        pass
            for tname in ("_timer", "_sweep_timer", "_demo_timer", "_timer_seg", "_timer_dash", "_auto_hide"):
                timer = getattr(widget, tname, None)
                if timer is not None and hasattr(timer, "stop"):
                    try:
                        timer.stop()
                    except Exception:
                        pass

    def cerrar_recursos_web(self):
        """Libera timers, procesos y QWebEnginePage en orden seguro al salir."""
        for tname in ("_reloj", "_vig_timer", "_vig_watchdog", "_vig_reintento_timer"):
            timer = getattr(self, tname, None)
            if timer is not None and hasattr(timer, "stop"):
                try:
                    timer.stop()
                except Exception:
                    pass
        proc = getattr(self, "_vig_proc", None)
        if proc is not None:
            self._terminar_vig_proc(proc)
            self._vig_proc = None
            self._vig_inicio_pared = None
        self._web_ok = False
        self._web_listo = False
        pagina = getattr(self, "_pagina", None)
        web = getattr(self, "_web", None)
        self._pagina = None
        self._web = None
        if pagina is not None:
            try:
                pagina.triggerAction(QWebEnginePage.WebAction.Stop)
            except Exception:
                pass
        if web is not None:
            try:
                web.setPage(None)
            except Exception:
                pass
        if pagina is not None:
            try:
                pagina.deleteLater()
            except Exception:
                pass

    def showEvent(self, event):
        if self._web_ok:
            QMainWindow.showEvent(self, event)  # sin la cortina de la ventana clásica
            if hasattr(self, "_reloj") and not self._reloj.isActive():
                self._reloj.start(5000)
            self._sincronizar()
        else:
            super().showEvent(event)

    def hideEvent(self, event):
        if hasattr(self, "_reloj") and self._reloj.isActive():
            self._reloj.stop()
        super().hideEvent(event)

    def _foco_web(self):
        if self._web_ok:
            self._web.setFocus()
            self._js("foco")

    # ------------------------------------------------------------------ utilidades
    def _js(self, funcion, *args):
        if not self._web_ok:
            return
        codigo = "if(window.gemmaPy&&gemmaPy.%s)gemmaPy.%s(%s);" % (
            funcion,
            funcion,
            ",".join(json.dumps(a, ensure_ascii=False) for a in args),
        )
        if self._web_listo:
            self._pagina.runJavaScript(codigo)
        else:
            self._cola_js.append(codigo)

    def _js_mapa_procesal(self, metodo, *args):
        if not self._web_ok:
            return
        codigo = "if(window.MapaProcesal&&window.MapaProcesal.%s)window.MapaProcesal.%s(%s);" % (
            metodo,
            metodo,
            ",".join(json.dumps(a, ensure_ascii=False) for a in args),
        )
        if self._web_listo:
            self._pagina.runJavaScript(codigo)
        else:
            self._cola_js.append(codigo)

    def _js_estado(self, funcion, *args):
        """Como _js, pero omite el envío si el estado no cambió (se sincroniza cada segundo)."""
        if not self._web_ok:
            return
        clave = funcion + (str(args[0]) if funcion == "setControl" else "")
        valor = json.dumps(args, ensure_ascii=False)
        if self._estado_enviado.get(clave) == valor:
            return
        self._estado_enviado[clave] = valor
        self._js(funcion, *args)

    def _nivel_razonamiento(self, modo):
        try:
            nivel = self._call("reasoning_effort", (modo, None))
            return nivel if nivel in ("low", "medium", "high") else "medium"
        except Exception:
            return "medium"

    def _mensajes_js(self):
        salida = []
        for m in list(self._messages)[-100:]:
            motor = m.get("motor", "")
            salida.append({
                "rol": m.get("rol", "assistant"),
                "texto": str(m.get("texto", "")),
                "fuente": self._label_by_mode.get(motor, motor),
            })
        return salida

    def _push_adjuntos(self):
        self._js("adjuntos", [os.path.basename(p) for p in self._attached])

    def _version_local(self):
        try:
            with open(os.path.join(BASE, "VERSION"), encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""

    def _payload_historial(self):
        sesiones = self.history.listar_sesiones(100)
        return [
            {
                "id": str(s.get("id", "")),
                "titulo": str(s.get("titulo", "Consulta")),
                "motor": str(s.get("motor", "")),
                "fecha": str(s.get("fecha", "")),
                "n": len(s.get("mensajes", [])),
            }
            for s in sesiones
        ]

    def _push_historial(self):
        self._js("historial", self._payload_historial(), self._session_id)

    def _enviar_init(self):
        motores = []
        for modo, etiqueta in self.engines:
            _color, desc = info_motor_editorial(etiqueta)
            motores.append({
                "mode": modo,
                "label": etiqueta,
                "color": _COLORES.get(modo, "#94A3B8"),
                "desc": desc,
            })
        actual = self._engine_current_mode
        self._motor_enviado = actual
        tema = self.temas.modo if self.temas.modo in _TEMAS_HTML else "nordic"
        self._js("init", {
            "engines": motores,
            "current": actual,
            "nivel": self._nivel_razonamiento(actual),
            "theme": tema,
            "version": self._version_local() or "1.1.2",
            "fuente": self.system_mode.currentData(),
            "mensajes": self._mensajes_js(),
            "sesion_id": self._session_id,
            "historial": self._payload_historial(),
        })
        for nombre, boton in (("voice", self.voice_button), ("companion", self.companion_button)):
            self._js_estado("setControl", nombre, boton.isChecked())
        self.set_control("active", True)
        self._js_estado("setControl", "active", True)
        self._js_estado("setMira", self.mira_button.text())
        self._js_estado("setListening", self.mic_button.isChecked())

    def _sincronizar(self):
        if self._web_listo:
            self._js_estado("setFuente", self.system_mode.currentData())

    def _listar_terminos_ui(self):
        import gestion_radicados
        import terminos_rama
        procesos = gestion_radicados.cargar_db().get("procesos", [])
        guardados = terminos_rama.cargar_terminos()
        terminos = guardados.get("terminos", guardados.get("items", []))
        for termino in terminos:
            if isinstance(termino, dict) and termino.get("fecha_vencimiento"):
                terminos_rama.enriquecer_termino_semaforo(termino)
        self._js("terminosLista", {"terminos": terminos, "procesos": procesos})

    # ------------------------------------------------------------------ eventos desde el HTML
    def _al_evento_js(self, d):
        accion = d.get("a")
        try:
            if accion == "listo":
                self._web_listo = True
                self._estado_enviado = {}
                self._enviar_init()
                for codigo in self._cola_js:
                    self._pagina.runJavaScript(codigo)
                self._cola_js = []
            elif accion == "enviar":
                self._submit_text(str(d.get("t", "")))
                self._push_adjuntos()
            elif accion == "quick":
                self._run_quick_action(str(d.get("t", "")))
            elif accion == "motor":
                indice = self.engine.findData(d.get("mode"))
                if indice >= 0:
                    self.engine.setCurrentIndex(indice)
                    self._resumen()
            elif accion == "razon":
                self._ciclar_razonamiento()
            elif accion == "ctl":
                self._control(str(d.get("n", "")), d)
            elif accion == "fuente":
                indice = self.system_mode.findData(d.get("v"))
                if indice >= 0 and indice != self.system_mode.currentIndex():
                    self.system_mode.setCurrentIndex(indice)
            elif accion == "historial":
                self._push_historial()
            elif accion == "sesion":
                self._load_session(str(d.get("id", "")))
                self._js("restore", self._mensajes_js())
                self._push_historial()
            elif accion == "eliminar_sesion":
                self._delete_session(str(d.get("id", "")))
                self._push_historial()
            elif accion == "nueva":
                self._new_session()
                self._push_historial()
            elif accion == "limpiar":
                self._clear_chat()
                self._push_historial()
            elif accion == "reglas":
                self._toggle_rules()
            elif accion == "api":
                self._call("configure_engine", self.current_engine_mode())
            elif accion == "adjuntar":
                rutas, _filtro = QFileDialog.getOpenFileNames(self, "Adjuntar archivos a la consulta")
                self.attach_paths(rutas)
                self._push_adjuntos()
            elif accion == "quitar_adj":
                i = int(d.get("i", -1))
                if 0 <= i < len(self._attached):
                    del self._attached[i]
                self._push_adjuntos()
            elif accion == "tema":
                modo = str(d.get("modo", ""))
                if modo in MODOS_BASE:
                    self.temas.set_modo(modo)
            elif accion == "procesos":
                self._js("procesos", self._lista_procesos())
                self._js("revision_en_curso", self._revision_en_curso())
            elif accion == "ocr_reprocesar":
                self._iniciar_reproceso_ocr()
            elif accion == "terminos_listar":
                self._listar_terminos_ui()
            elif accion == "terminos_analizar":
                rutas, _ = QFileDialog.getOpenFileNames(self, "Analizar documento del juzgado", "", "Documentos (*.pdf *.docx *.txt)")
                if rutas:
                    import auditor_memorial
                    import terminos_rama
                    ruta = rutas[0]
                    archivo = os.path.basename(ruta)
                    try:
                        texto = auditor_memorial._leer_documento(ruta)
                    except Exception as error:
                        self._js("terminosAnalisis", {
                            "ok": False,
                            "archivo": archivo,
                            "texto": "",
                            "concepto": "",
                            "fecha_notificacion": "",
                            "dias_habiles": None,
                            "radicado": "",
                            "vencimiento": "",
                            "dias_restantes": None,
                            "confianza": "baja",
                            "aviso": f"No pude leer '{archivo}' ({type(error).__name__}).",
                        })
                    else:
                        self._js("terminosAnalisis", terminos_rama.analizar_documento_juzgado(
                            texto, archivo=archivo
                        ))
            elif accion == "terminos_calcular":
                import terminos_rama
                _, vencimiento = terminos_rama.calcular_vencimiento(str(d.get("fecha", "")), int(d.get("dias", 0)))
                restantes = terminos_rama.dias_habiles_restantes(vencimiento)
                self._js("terminosVencimiento", vencimiento, restantes)
            elif accion == "terminos_crear":
                import terminos_rama
                creado = terminos_rama.registrar_termino(
                    str(d.get("proceso", "")), str(d.get("radicado", "")),
                    str(d.get("despacho", "")), str(d.get("fecha_notificacion", "")),
                    int(d.get("dias_habiles", 0)), str(d.get("concepto", "")),
                )
                if d.get("estado") == "subsanado":
                    terminos_rama.cambiar_estado_termino(creado["id"], "subsanado")
                self._listar_terminos_ui()
                self._js("toast", "Término guardado", "accent")
            elif accion == "terminos_estado":
                import terminos_rama
                terminos_rama.cambiar_estado_termino(d.get("id"), d.get("estado"))
                self._listar_terminos_ui()
            elif accion == "marcar_novedad_vista":
                self._marcar_novedad_vista(str(d.get("rad", "")), str(d.get("clave", "")))
            elif accion == "terminos_eliminar":
                import terminos_rama
                terminos_rama.eliminar_termino(d.get("id"))
                self._listar_terminos_ui()
            elif accion == "formato":
                self._guardar_formatos({str(d.get("r", "")): d.get("f", "auto")})
            elif accion == "revisar_formatos":
                self._revisar_formatos(d.get("m") or {})
            elif accion == "reintentar_pendientes":
                self._reintentar_pendientes_manual(d.get("rads"))
            elif accion == "cancelar_revision":
                self._cancelar_revision()
            elif accion == "eliminar":
                self._eliminar_proceso(str(d.get("rad", "")))
            elif accion == "providencia":
                self._descargar_providencia(str(d.get("rad", "")))
            elif accion == "registrar":
                self._registrar(d)
            elif accion == "resumen":
                self._resumen()
            elif accion == "compacto":
                self._aplicar_modo_compacto(bool(d.get("on")))
            elif accion == "agy_modelos":
                self._agy_modelos_enviar()
            elif accion == "agy_modelo":
                import motor
                mid = str(d.get("id", ""))
                if motor.guardar_modelo_agy(mid):
                    nombre = dict(motor.modelos_agy_cache() or motor.MODELOS_AGY_RESPALDO).get(mid, "por defecto")
                    self._js("toast", "Antigravity usará: " + nombre, "accent")
            elif accion in ("caso_get", "caso_set", "tarea_add", "tarea_toggle", "tarea_del",
                            "evento_add", "evento_del", "archivo_abrir", "archivo_clasificar",
                            "carpeta_abrir", "carpeta_probatoria_abrir", "agenda_get", "ics_exportar", "termino_del", "archivo_eliminar",
                            "archivo_mover", "caso_activo", "importar_carpeta"):
                self._caso_accion(accion, d)
            elif accion == "update_info":
                self._info_actualizacion()
            elif accion == "update_check":
                self._buscar_actualizacion()
            elif accion == "update_install":
                self._instalar_actualizacion()
            elif accion == "update_later":
                self._posponer_actualizacion()
            elif accion == "mapa_procesal_cargar":
                self._mapa_procesal_cargar(d)
            elif accion == "mapa_procesal_guardar":
                self._mapa_procesal_guardar(d)
            elif accion == "mapa_procesal_refrescar_rama":
                self._mapa_procesal_refrescar_rama(d)
            elif accion == "mapa_procesal_abrir_pdf":
                self._mapa_procesal_abrir_pdf(d)
            elif accion == "copilot_audiencias":
                self._abrir_copilot_audiencias()
        except Exception as error:
            print("[ui_html] error en '%s': %s" % (accion, error), flush=True)
            self._js("toast", "No pude completar la acción (%s)" % accion, "accent")

    def _abrir_copilot_audiencias(self):
        import subprocess
        ruta_launcher = os.path.join(BASE, "copilot", "launcher.py")
        if not os.path.isfile(ruta_launcher):
            self._js("toast", "No encontré copilot/launcher.py", "accent")
            return False
        subprocess.Popen(
            [sys.executable, ruta_launcher],
            cwd=BASE,
            start_new_session=True,
        )
        self._js("toast", "Abriendo Copilot de Audiencias…", "accent")
        return True

    def _control(self, nombre, datos=None):
        if nombre == "listen":
            modo_req = (datos or {}).get("modo") if isinstance(datos, dict) else None
            if modo_req:
                indice = self.system_mode.findData(modo_req)
                if indice >= 0 and indice != self.system_mode.currentIndex():
                    self.system_mode.setCurrentIndex(indice)
            self._call("listen", modo_req or self.system_mode.currentData())
        elif nombre == "listen_start":
            modo_req = ((datos or {}).get("modo") if isinstance(datos, dict) else None) or self.system_mode.currentData()
            indice = self.system_mode.findData(modo_req)
            if indice >= 0 and indice != self.system_mode.currentIndex():
                self.system_mode.setCurrentIndex(indice)
            if not self.mic_button.isChecked():
                self._call("listen", modo_req)
        elif nombre == "listen_stop":
            if self.mic_button.isChecked():
                self._call("listen", self.system_mode.currentData())
        elif nombre == "paste":
            self._call("paste")
            self._push_adjuntos()
        elif nombre in ("active", "voice", "mira", "forget", "undo_forget", "copilot", "companion", "prompt"):
            self._call(nombre)

    def _aplicar_modo_compacto(self, activo):
        if activo:
            self._geom_expandida = (self.width(), self.height())
            self.setMinimumSize(520, 138)
            self.resize(max(620, self.width()), 144)
        else:
            self.setMinimumSize(560, 640)
            ancho, alto = getattr(self, "_geom_expandida", (720, 860))
            self.resize(max(560, ancho), max(640, alto))

    def _ciclar_razonamiento(self):
        modo = self.current_engine_mode()
        niveles = ["low", "medium", "high"]
        actual = self._nivel_razonamiento(modo)
        siguiente = niveles[(niveles.index(actual) + 1) % 3]
        nuevo = self._call("reasoning_effort", (modo, siguiente))
        self._js("nivel", nuevo or siguiente)

    # ------------------------------------------------------------------ procesos
    def _lista_procesos(self):
        import gestion_radicados as g
        if not hasattr(self, "_vig_timer"):
            self._iniciar_vigilancia()

        try:
            g.reconciliar_procesos_activos()
        except Exception as error:
            self._js("toast", f"No se pudo reconciliar la caché CPNU ({type(error).__name__})", "danger")
        registros = g.cargar_db().get("procesos", [])
        vr = None
        base_vr = {}
        try:
            import vigilancia_rama as vr  # noqa: F811

            base_vr = {}
            for x in vr.cargar_procesos():
                rx = str(x.get("radicado", "")).strip()
                if rx:
                    base_vr[rx] = x
                    dx = re.sub(r"\D", "", rx)
                    if len(dx) in (21, 23):
                        base_vr.setdefault(dx, x)
        except Exception:
            vr = None
        self._rad_original = {}
        salida = []
        from datetime import datetime
        novedades_pend = cargar_novedades_pendientes_ui()
        nov_por_rad = {}
        for item_n in novedades_pend:
            if not isinstance(item_n, dict):
                continue
            r_raw = str(item_n.get("radicado") or "").strip()
            r_dig = re.sub(r"\D", "", r_raw) or r_raw
            if r_raw and r_raw not in nov_por_rad:
                nov_por_rad[r_raw] = item_n
            if r_dig and r_dig not in nov_por_rad:
                nov_por_rad[r_dig] = item_n
        import casos as _c
        _prox = {}
        _sem_por_rad = {}
        _alertas_por_rad = {}
        try:
            _hoy = datetime.now().strftime("%Y-%m-%d")
            for _i in _c.agenda(dias=3650):
                if _i["fecha"][:10] >= _hoy:
                    _prox.setdefault(_i["radicado"], _i["fecha"][:10])
        except Exception:
            pass
        try:
            _agrup_t = {}
            for _t in _c._terminos():
                _agrup_t.setdefault(_t.get("radicado", ""), []).append(_t)
            for _rk, _lista_t in _agrup_t.items():
                _res_sem = _c.semaforo_proceso(_rk)
                if _res_sem.get("peor_semaforo"):
                    _sem_por_rad[_rk] = _res_sem["peor_semaforo"]
            import terminos_rama as _tr
            for _al in _tr.alertas_terminos_radicado(incluir_amarillo=True):
                _rk = re.sub(r"\D", "", str(_al.get("radicado", ""))) or str(_al.get("radicado", "")).strip()
                _alertas_por_rad.setdefault(_rk, []).append({
                    "concepto": _al.get("concepto", ""),
                    "fecha_vencimiento": _al.get("fecha_vencimiento", ""),
                    "dias_restantes": _al.get("dias_restantes"),
                    "semaforo": _al.get("semaforo", ""),
                    "etiqueta": _al.get("etiqueta_semaforo", ""),
                })
        except Exception:
            pass
        _cp = None
        try:
            import carpeta_probatoria as _cp
        except Exception:
            _cp = None
        for p in registros:
            crudo = str(p.get("radicado", "")).strip()
            digitos = re.sub(r"\D", "", crudo) or crudo
            clave_rad = digitos if len(digitos) == 23 else crudo
            self._rad_original[clave_rad] = crudo
            raw_p = (
                base_vr.get(crudo)
                or base_vr.get(clave_rad)
                or (base_vr.get(digitos) if len(digitos) in (21, 23) else None)
                or p
            )
            resumen_rama = _formatear_publicacion_ui(_resumen_rama_proceso(raw_p))
            actuacion = resumen_rama["actuacion"]
            fecha = resumen_rama["fechaISO"]
            fecha_orden = _fecha_orden_proceso(raw_p, resumen_rama)
            _carp_info = None
            if _cp is not None:
                try:
                    _carp_info = _cp.resumen_carpeta_probatoria(clave_rad, crear=False)
                except Exception:
                    _carp_info = None
            _als_proc = _alertas_por_rad.get(digitos) or _alertas_por_rad.get(clave_rad) or []
            _sem_proc = _sem_por_rad.get(digitos)
            _alerta_txt = _als_proc[0]["etiqueta"] if _als_proc else ""
            if _alerta_txt and isinstance(_sem_proc, dict):
                _sem_etq = str(_sem_proc.get("etiqueta") or "").strip().lower()
                if _sem_etq and _alerta_txt.strip().lower().startswith(_sem_etq):
                    _alerta_txt = ""
            nov_pend_proc = nov_por_rad.get(digitos) or nov_por_rad.get(clave_rad) or nov_por_rad.get(crudo)
            salida.append({
                "radicado": clave_rad,
                "activo": bool(p.get("activo", True)),
                "despacho": str(p.get("despacho") or p.get("juzgado") or ""),
                "clase": str(p.get("clase") or p.get("area") or p.get("tipo") or "Proceso"),
                "partes": str(p.get("nombre") or p.get("cliente") or p.get("partes") or ""),
                "actuacion": str(actuacion),
                "tipoActuacion": resumen_rama["tipoActuacion"],
                "estadoActuacion": resumen_rama["estadoActuacion"],
                "etiquetaEstado": resumen_rama["etiquetaEstado"],
                "cpnuNota": str(resumen_rama.get("cpnuNota") or ""),
                "fuenteActuacion": resumen_rama.get("fuente", ""),
                "fecha": _fecha_es(fecha),
                "fechaISO": fecha[:10] if _fecha_iso_valida(fecha) else "",
                "conNovedad": bool(nov_pend_proc),
                "novedadPendiente": nov_pend_proc,
                "prioridad": _c.get_meta(digitos)["prioridad"],
                "proximo": _prox.get(digitos, ""),
                "semaforo": _sem_proc,
                "alertas_terminos": _als_proc,
                "alertaTexto": _alerta_txt,
                "carpetaProbatoria": _carp_info,
                "sinVerificarDespacho": bool(resumen_rama.get("sinVerificarDespacho")),
                "publicacionesHistoricas": [
                    _formatear_publicacion_visible_ui(item)
                    for item in (raw_p.get("ultimas_publicaciones_visibles") or [])
                    if isinstance(item, dict)
                ],
                "_orden": (1, fecha_orden) if fecha_orden else (0, ""),
                "formato": str(p.get("formato") or raw_p.get("formato") or "auto").lower(),
            })
        salida.sort(key=lambda x: x["_orden"], reverse=True)
        for x in salida:
            x.pop("_orden", None)
        if hasattr(self, "_sincronizar_aviso_vigilancia"):
            self._sincronizar_aviso_vigilancia()
        return salida

    def _sincronizar_aviso_vigilancia(self, info_vig=None):
        import json
        if info_vig is None:
            ruta_est = os.path.join(BASE, "estado_vigilancia.json")
            if not os.path.exists(ruta_est):
                return
            try:
                with open(ruta_est, encoding="utf-8") as f:
                    info_vig = json.load(f)
            except Exception:
                return
        aviso = evaluar_aviso_no_confirmadas(info_vig, getattr(self, "_ultimo_ciclo_no_confirmadas", ""))
        aviso_atraso = evaluar_aviso_atraso_vigilancia(info_vig, getattr(self, "_ultimo_ciclo_atraso", ""))
        aviso_ocr = evaluar_aviso_ocr_pendientes(info_vig)
        aviso_term = evaluar_aviso_terminos(info_vig, getattr(self, "_ultimas_claves_terminos_avisadas", None))
        self._ultimo_ciclo_no_confirmadas = aviso["ciclo_id"]
        self._ultimo_ciclo_atraso = aviso_atraso["ciclo_id"]
        self._ultimas_claves_terminos_avisadas = set(aviso_term["claves"])
        if hasattr(self, "_js"):
            partes_vig = [x["mensaje"] for x in (aviso, aviso_atraso, aviso_term) if x["mostrar"] and x["mensaje"]]
            mostrar_vig = bool(partes_vig)
            msg_vig = " · ".join(partes_vig)
            self._js(
                "vigilanciaAviso",
                {
                    "mostrar": mostrar_vig,
                    "mensaje": msg_vig,
                    "noConfirmadas": aviso["no_confirmadas"],
                    "atrasada": aviso_atraso["atrasada"],
                    "alertasTerminos": aviso_term["cantidad"],
                },
            )
            msg_ocr = aviso_ocr["mensaje"]
            ultimo_motivo = str(getattr(self, "_ultimo_motivo_ocr", "") or "").strip()
            if not aviso_ocr["mostrar"]:
                self._ultimo_motivo_ocr = ""
            elif ultimo_motivo:
                msg_ocr = f"{msg_ocr} Último motivo: {ultimo_motivo}."
            self._js(
                "ocrPendientesAviso",
                {
                    "mostrar": aviso_ocr["mostrar"],
                    "cantidad": aviso_ocr["cantidad"],
                    "mensaje": msg_ocr,
                    "enProceso": bool(getattr(self, "_ocr_en_proceso", False)),
                },
            )
            if aviso["emitir_toast"]:
                self._js("toast", aviso["mensaje"], "accent")
            elif aviso_atraso["emitir_toast"]:
                self._js("toast", aviso_atraso["mensaje"], "accent")
            if aviso_term["emitir_toast"]:
                self._js("toast", aviso_term["mensaje"], "accent")
        return aviso

    def _iniciar_reproceso_ocr(self, modo="manual"):
        import threading
        from PySide6.QtCore import QTimer

        if getattr(self, "_ocr_en_proceso", False) or _OCR_REPROCESO_LOCK.locked():
            if modo != "auto" and hasattr(self, "_js"):
                self._js("toast", "Reproceso OCR ya en curso...", "accent")
                self._js(
                    "ocrPendientesAviso",
                    {
                        "mostrar": True,
                        "cantidad": 0,
                        "mensaje": "Reproceso OCR ya en curso...",
                        "enProceso": True,
                    },
                )
            return
        self._ocr_en_proceso = True
        if hasattr(self, "_js"):
            self._js(
                "ocrPendientesAviso",
                {
                    "mostrar": True,
                    "cantidad": 0,
                    "mensaje": "Reprocesando PDFs con OCR pendiente...",
                    "enProceso": True,
                },
            )

        ruta_est = os.path.join(BASE, "estado_vigilancia.json")
        nombre_hilo = "ocr_reproceso_auto" if modo == "auto" else "ocr_reproceso_manual"

        def _worker():
            res = reprocesar_pdfs_ocr_pendientes(ruta_est, modo=modo)
            QTimer.singleShot(0, self, lambda r=res, m=modo: self._ocr_reproceso_fin(r, modo=m))

        threading.Thread(target=_worker, daemon=True, name=nombre_hilo).start()

    def _ocr_reproceso_fin(self, res, modo="manual"):
        import logging
        self._ocr_en_proceso = False
        if isinstance(res, dict) and res.get("ok"):
            proc = int(res.get("procesados", 0) or 0)
            rest = int(res.get("restantes", 0) or 0)
            omit = int(res.get("omitidos", 0) or 0)
            motivos = [str(m).strip() for m in (res.get("motivos_fallo") or []) if str(m).strip()]
            if rest > 0 and motivos:
                self._ultimo_motivo_ocr = ", ".join(motivos[:3])
            elif rest <= 0:
                self._ultimo_motivo_ocr = ""
            if hasattr(self, "_sincronizar_aviso_vigilancia"):
                self._sincronizar_aviso_vigilancia()
            if hasattr(self, "_js") and hasattr(self, "_lista_procesos"):
                self._js("procesos", self._lista_procesos())
            logging.getLogger(__name__).info(
                "OCR %s completado: %d procesado(s), %d pendiente(s), %d omitido(s)%s",
                modo, proc, rest, omit,
                f" — motivo: {', '.join(motivos[:3])}" if motivos else "",
            )
            if modo != "auto" and hasattr(self, "_js"):
                msg = f"OCR completado: {proc} procesado(s), {rest} pendiente(s)"
                if rest > 0 and motivos:
                    msg += f" — motivo: {', '.join(motivos[:3])}."
                else:
                    msg += "."
                self._js("toast", msg, "accent")
        else:
            err = res.get("error") if isinstance(res, dict) else "desconocido"
            if err and err != "en_proceso":
                self._ultimo_motivo_ocr = str(err).strip()
            if hasattr(self, "_sincronizar_aviso_vigilancia"):
                self._sincronizar_aviso_vigilancia()
            if hasattr(self, "_js") and hasattr(self, "_lista_procesos"):
                self._js("procesos", self._lista_procesos())
            logging.getLogger(__name__).warning("OCR %s no completado: %s", modo, err)
            if modo != "auto" and hasattr(self, "_js"):
                self._js("toast", "No se pudo completar el reproceso OCR.", "danger")

    def _marcar_novedad_vista(self, radicado, clave=""):
        """Limpia la novedad pendiente del proceso en la fuente única (1C) y refresca la UI."""
        try:
            import vigilancia_rama as _vr
            quitadas = _vr.marcar_novedad_vista(radicado, clave=clave)
        except Exception:
            quitadas = 0
        if quitadas > 0:
            if hasattr(self, "_js") and hasattr(self, "_lista_procesos"):
                self._js("procesos", self._lista_procesos())
            if hasattr(self, "_resumen"):
                self._resumen()
        return quitadas

    # ------------------------------------------------------------------ mapa procesal
    def _mapa_procesal_cargar(self, d):
        import mapa_procesal as _mp

        rad = str((d or {}).get("rad", "")).strip()
        if rad and bool((d or {}).get("marcar_vista")):
            self._marcar_novedad_vista(rad)
        datos = _mp.cargar_mapa_procesal(rad, ui_en_curso=self._revision_en_curso())
        self._js_mapa_procesal("recibirDatos", datos)

    def _mapa_procesal_guardar(self, d):
        import mapa_procesal as _mp

        rad = str((d or {}).get("rad", "")).strip()
        payload = (d or {}).get("datos")
        if payload is None:
            payload = (d or {}).get("payload")
        if payload is None:
            payload = d if isinstance(d, dict) else {}
        res = _mp.guardar_mapa_procesal(rad, payload)
        self._js_mapa_procesal("recibirGuardado", res)

    def _mapa_procesal_refrescar_rama(self, d):
        import threading
        import mapa_procesal as _mp

        rad = str((d or {}).get("rad", "")).strip()
        if _mp.vigilancia_activa(ui_en_curso=self._revision_en_curso()):
            self._js_mapa_procesal(
                "recibirRefresco",
                {
                    "estado": "en_cola_vigilancia",
                    "vigilancia_en_curso": True,
                    "radicado": _mp._digitos(rad),
                },
            )
            return

        en_curso = getattr(self, "_mapa_procesal_refrescando", None)
        if en_curso is None:
            en_curso = set()
            self._mapa_procesal_refrescando = en_curso
        rad_dig = _mp._digitos(rad)
        if not rad_dig:
            self._js_mapa_procesal(
                "recibirRefresco",
                {
                    "ok": False,
                    "estado": "error",
                    "vigilancia_en_curso": False,
                    "radicado": "",
                    "error": "Radicado inválido.",
                },
            )
            return
        if rad_dig in en_curso:
            return
        en_curso.add(rad_dig)

        if not hasattr(self, "_mapa_procesal_senal"):
            self._mapa_procesal_senal = _SenalMapaProcesal(self)
            self._mapa_procesal_senal.refresco_listo.connect(self._mapa_procesal_refresco_fin)
        senal = self._mapa_procesal_senal

        def _worker():
            try:
                res = _mp.refrescar_radicado_puntual(rad_dig, ui_en_curso=False)
            except Exception as exc:
                res = {
                    "ok": False,
                    "estado": "error",
                    "vigilancia_en_curso": False,
                    "radicado": rad_dig,
                    "error": f"{type(exc).__name__}: {exc}",
                    "mapa": _mp.cargar_mapa_procesal(rad_dig, ui_en_curso=False),
                }
            senal.refresco_listo.emit(res)

        threading.Thread(target=_worker, daemon=True, name=f"mapa_refresco_{rad_dig[-6:]}").start()

    def _mapa_procesal_refresco_fin(self, res):
        en_curso = getattr(self, "_mapa_procesal_refrescando", None)
        if isinstance(en_curso, set) and isinstance(res, dict):
            en_curso.discard(str(res.get("radicado") or ""))
        self._js_mapa_procesal("recibirRefresco", res)

    def _mapa_procesal_abrir_pdf(self, d):
        import mapa_procesal as _mp

        rad = str((d or {}).get("rad", "")).strip()
        ruta_sol = str((d or {}).get("ruta", "")).strip()
        ruta_segura = _mp.resolver_pdf_seguro(rad, ruta_sol)
        if ruta_segura:
            QDesktopServices.openUrl(QUrl.fromLocalFile(ruta_segura))
        else:
            self._js("toast", "Archivo PDF no disponible o fuera de la carpeta del caso.", "accent")

    VIGILANCIA_MAX_PARED_S = 900.0
    VIGILANCIA_WATCHDOG_MS = 5000

    def _limite_pared_vigilancia(self):
        crudo = os.environ.get("GEMMA_VIGILANCIA_MAX_PARED_S")
        if crudo:
            try:
                val = float(crudo)
                if val > 0:
                    return val
            except (TypeError, ValueError):
                pass
        return float(getattr(self, "VIGILANCIA_MAX_PARED_S", 900.0))

    def _detener_watchdog_vig(self):
        wd = getattr(self, "_vig_watchdog", None)
        if wd is not None and hasattr(wd, "stop"):
            try:
                wd.stop()
            except Exception:
                pass

    def _terminar_vig_proc(self, proc):
        if proc is None:
            return
        try:
            corriendo = proc.state() != QProcess.ProcessState.NotRunning
        except Exception:
            corriendo = True
        if not corriendo:
            return
        pid = 0
        try:
            if hasattr(proc, "processId"):
                pid = int(proc.processId() or 0)
        except Exception:
            pid = 0
        if os.name != "nt" and pid > 0:
            try:
                pgid = os.getpgid(pid)
                os.killpg(pgid, signal.SIGTERM)
            except OSError:
                try:
                    proc.terminate()
                except Exception:
                    pass
            terminado = False
            try:
                terminado = bool(proc.waitForFinished(2500))
            except Exception:
                terminado = False
            if not terminado:
                try:
                    pgid = os.getpgid(pid)
                    os.killpg(pgid, signal.SIGKILL)
                except OSError:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            return
        try:
            proc.terminate()
            if not proc.waitForFinished(2500):
                proc.kill()
        except Exception:
            pass

    VIGILANCIA_REINTENTO_DIFERIDO_MS = 300_000

    @staticmethod
    def _es_error_reintentable_servidor(info_vig, ok_proc=True, err_txt=""):
        info = info_vig if isinstance(info_vig, dict) else {}
        rf = info.get("resumen_fuentes") if isinstance(info.get("resumen_fuentes"), dict) else {}
        pub = rf.get("publicaciones") if isinstance(rf.get("publicaciones"), dict) else {}
        cpnu = rf.get("cpnu") if isinstance(rf.get("cpnu"), dict) else {}
        texto = " ".join([
            str(info.get("causa_real") or ""),
            str(info.get("detalle_error") or ""),
            str(info.get("resumen_fuentes_linea") or ""),
            str(pub.get("error") or ""),
            str(cpnu.get("error") or ""),
            str(err_txt or ""),
        ]).lower()
        if not texto.strip() and ok_proc:
            return False
        if re.search(r"\b(?:http[/\s\d.]*)?(500|502|503|504|429)\b", texto):
            return True
        claves = (
            "timeout", "timed out", "deadline", "tiempo de espera",
            "service unavailable", "bad gateway", "gateway timeout",
            "internal server error", "too many requests", "rate limit",
            "connection refused", "connection reset", "connection aborted",
            "connectionerror", "connection error", "network unreachable",
            "sin conexión", "sin conexion", "sin internet", "inaccesible",
            "dns", "socket", "ssl", "no disponible", "breaker",
        )
        return any(k in texto for k in claves)

    @staticmethod
    def _extraer_radicados_pendientes_vig(info_vig):
        info = info_vig if isinstance(info_vig, dict) else {}
        rf = info.get("resumen_fuentes") if isinstance(info.get("resumen_fuentes"), dict) else {}
        fuentes = (
            info.get("radicados_pendientes_publicaciones"),
            info.get("radicados_pendientes"),
            info.get("radicados_no_confirmados"),
            rf.get("radicados_pendientes_publicaciones"),
        )
        out = []
        vistos = set()
        for lista in fuentes:
            if not isinstance(lista, (list, tuple, set)):
                continue
            for item in lista:
                rad = str(item or "").strip()
                if rad and rad not in vistos:
                    vistos.add(rad)
                    out.append(rad)
        return out

    def _cancelar_reintento_diferido(self):
        timer = getattr(self, "_vig_reintento_timer", None)
        if timer is not None and hasattr(timer, "stop"):
            try:
                timer.stop()
            except Exception:
                pass
        self._vig_reintento_pendientes = []

    def _agendar_reintento_diferido(self, radicados):
        rads = []
        vistos = set()
        for item in radicados or []:
            rad = str(item or "").strip()
            if rad and rad not in vistos:
                vistos.add(rad)
                rads.append(rad)
        if not rads:
            return False
        if getattr(self, "_vig_reintento_usado", False):
            return False
        timer = getattr(self, "_vig_reintento_timer", None)
        if timer is None:
            from PySide6.QtCore import QTimer
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._ejecutar_reintento_diferido)
            self._vig_reintento_timer = timer
        self._vig_reintento_pendientes = rads
        self._vig_reintento_usado = True
        espera_ms = int(getattr(self, "VIGILANCIA_REINTENTO_DIFERIDO_MS", 300_000) or 300_000)
        try:
            timer.start(espera_ms)
        except Exception:
            return False
        return True

    def _ejecutar_reintento_diferido(self):
        rads = list(getattr(self, "_vig_reintento_pendientes", []) or [])
        self._vig_reintento_pendientes = []
        if not rads:
            return
        if self._revision_en_curso():
            return
        self._vigilancia_tick(radicados=rads, es_reintento_auto=True)

    def _reintentar_pendientes_manual(self, rads=None):
        self._cancelar_reintento_diferido()
        if self._revision_en_curso():
            self._js("revision_en_curso", True)
            self._js("toast", "Ya hay una revisión en curso; espera a que termine", "accent")
            return
        fuente = rads if isinstance(rads, (list, tuple)) else getattr(self, "_vig_pendientes_ui", [])
        rads_limpios = []
        vistos = set()
        for item in fuente or []:
            rad = str(item or "").strip()
            if rad and rad not in vistos:
                vistos.add(rad)
                rads_limpios.append(rad)
        if not rads_limpios:
            return
        self._vig_manual = True
        self._js("revision_en_curso", True)
        self._js("toast", "Reintentando procesos pendientes...", "accent")
        self._vigilancia_tick(radicados=rads_limpios, es_reintento_auto=False)

    def _iniciar_vigilancia(self):
        from PySide6.QtCore import QTimer
        intervalo_min = 15
        self._vig_proc = None
        self._vig_inicio_pared = None
        self._vig_reintento_pendientes = []
        self._vig_reintento_usado = False
        self._vig_en_reintento_selectivo = False
        self._vig_pendientes_ui = []
        self._vig_reintento_timer = QTimer(self)
        self._vig_reintento_timer.setSingleShot(True)
        self._vig_reintento_timer.timeout.connect(self._ejecutar_reintento_diferido)
        self._vig_watchdog = QTimer(self)
        self._vig_watchdog.setInterval(self.VIGILANCIA_WATCHDOG_MS)
        self._vig_watchdog.timeout.connect(self._vigilancia_watchdog_tick)
        self._vig_timer = QTimer(self)
        self._vig_timer.setInterval(intervalo_min * 60 * 1000)
        self._vig_timer.timeout.connect(self._vigilancia_tick)
        self._vig_timer.start()
        QTimer.singleShot(120000, self._vigilancia_tick)

    def _revision_en_curso(self):
        proc = getattr(self, "_vig_proc", None)
        if proc is None:
            return False
        try:
            return proc.state() != QProcess.ProcessState.NotRunning
        except Exception:
            return False

    def _vigilancia_watchdog_tick(self):
        proc = getattr(self, "_vig_proc", None)
        inicio_pared = getattr(self, "_vig_inicio_pared", None)
        if proc is None:
            self._detener_watchdog_vig()
            self._vig_inicio_pared = None
            return
        if inicio_pared is None:
            return
        try:
            if proc.state() == QProcess.ProcessState.NotRunning:
                self._vigilancia_fin(proc)
                return
        except Exception:
            pass
        if (time.time() - float(inicio_pared)) >= self._limite_pared_vigilancia():
            self._detener_watchdog_vig()
            self._vig_proc = None
            self._vig_manual = False
            self._vig_inicio_pared = None
            self._terminar_vig_proc(proc)
            self._js("revision_en_curso", False)
            self._js("procesos", self._lista_procesos())
            self._js(
                "toast",
                "⚠️ Revisión detenida: se superó el límite de tiempo o el equipo estuvo suspendido",
                "accent",
            )

    def _vigilancia_error(self, proc, _err=None):
        actual = getattr(self, "_vig_proc", None)
        if actual is None or proc is not actual:
            return
        detener = getattr(self, "_detener_watchdog_vig", None)
        if callable(detener):
            detener()
        self._vig_proc = None
        self._vig_manual = False
        self._vig_inicio_pared = None
        self._js("revision_en_curso", False)
        self._js("procesos", self._lista_procesos())
        self._js("toast", "⚠️ Error al ejecutar la revisión de procesos", "accent")

    def _cancelar_revision(self):
        self._cancelar_reintento_diferido()
        self._vig_en_reintento_selectivo = False
        proc = getattr(self, "_vig_proc", None)
        detener = getattr(self, "_detener_watchdog_vig", None)
        if callable(detener):
            detener()
        self._vig_proc = None
        self._vig_manual = False
        self._vig_inicio_pared = None
        if proc is not None:
            self._terminar_vig_proc(proc)
        self._js("revision_en_curso", False)
        self._js("procesos", self._lista_procesos())
        self._js("toast", "Revisión cancelada", "accent")

    def _vigilancia_tick(self, radicados=None, es_reintento_auto=False):
        import sys
        from PySide6.QtCore import QProcess, QProcessEnvironment
        if not es_reintento_auto:
            self._cancelar_reintento_diferido()
            if not radicados:
                self._vig_reintento_usado = False
        if self._vig_proc is not None and \
                self._vig_proc.state() != QProcess.ProcessState.NotRunning:
            self._vigilancia_watchdog_tick()
            return
        self._vig_en_reintento_selectivo = bool(es_reintento_auto)
        proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "utf-8")
        env.insert("PYTHONUTF8", "1")
        env.insert("AGENTMEMORY_NO_AUTOSTART", "1")
        proc.setProcessEnvironment(env)
        proc.setWorkingDirectory(BASE)
        if os.name != "nt" and hasattr(proc, "setChildProcessModifier") and hasattr(os, "setsid"):
            try:
                proc.setChildProcessModifier(os.setsid)
            except Exception:
                pass
        proc.finished.connect(lambda *_: self._vigilancia_fin(proc))
        if hasattr(proc, "errorOccurred"):
            proc.errorOccurred.connect(lambda err: self._vigilancia_error(proc, err))
        self._vig_proc = proc
        self._vig_inicio_pared = time.time()
        self._js("revision_en_curso", True)
        wd = getattr(self, "_vig_watchdog", None)
        if wd is not None and hasattr(wd, "start"):
            try:
                wd.start()
            except Exception:
                pass
        args = [os.path.join(BASE, "vigilancia_fondo.py")]
        rads_limpios = [str(r).strip() for r in (radicados or []) if str(r).strip()]
        if rads_limpios:
            args.extend(["--solo-pendientes", "--radicados", ",".join(rads_limpios)])
        proc.start(sys.executable, args)

    def _notificar_sonido_revision(self, con_novedades=False):
        try:
            if getattr(self, "_web_ok", False):
                self._js("revision_terminada", bool(con_novedades))
                return
        except Exception:
            pass
        try:
            from PySide6.QtWidgets import QApplication
            QApplication.beep()
        except Exception:
            pass

    def _notificar_escritorio_async(self, titulo, cuerpo):
        """Dispara notificación de escritorio sin bloquear el hilo de Qt."""
        import threading

        def _enviar():
            try:
                import vigilancia_rama as vr
                vr._notificar_escritorio(titulo, cuerpo)
            except Exception:
                pass

        try:
            hilo = threading.Thread(target=_enviar, daemon=True)
            hilo.start()
            return hilo
        except Exception:
            return None

    def _vigilancia_fin(self, proc):
        import json
        from datetime import date, datetime
        actual = getattr(self, "_vig_proc", None)
        if actual is None or proc is not actual:
            return
        detener = getattr(self, "_detener_watchdog_vig", None)
        if callable(detener):
            detener()
        self._vig_proc = None
        self._vig_inicio_pared = None
        salida = bytes(proc.readAllStandardOutput()).decode("utf-8", "replace")
        err_txt = bytes(proc.readAllStandardError()).decode("utf-8", "replace").strip()
        ok_proc = (proc.exitStatus() == QProcess.ExitStatus.NormalExit and proc.exitCode() == 0)
        hallazgos = []
        info_vig = None
        for linea in salida.splitlines():
            if linea.startswith("__VIGILANCIA__"):
                try:
                    info_vig = json.loads(linea[len("__VIGILANCIA__"):])
                except Exception:
                    pass
            elif linea.startswith("__HALLAZGOS__"):
                try:
                    hallazgos = json.loads(linea[len("__HALLAZGOS__"):])
                except Exception:
                    pass
        if info_vig and not hallazgos:
            hallazgos = info_vig.get("hallazgos") or []
        es_manual = getattr(self, "_vig_manual", False)
        fue_reintento_auto = bool(getattr(self, "_vig_en_reintento_selectivo", False))
        self._vig_manual = False
        self._vig_en_reintento_selectivo = False
        aviso_vig = None
        if not (info_vig and info_vig.get("en_curso")):
            aviso_vig = self._sincronizar_aviso_vigilancia(info_vig or {})
            if evaluar_aviso_ocr_pendientes(info_vig or {}).get("cantidad", 0) > 0:
                self._iniciar_reproceso_ocr(modo="auto")
            pendientes_vig = self._extraer_radicados_pendientes_vig(info_vig or {})
            errores_chk = int((info_vig or {}).get("errores_portal", 0) or 0)
            ok_portal_chk = bool(ok_proc and info_vig is not None and info_vig.get("ok", False))
            if not pendientes_vig or (ok_portal_chk and errores_chk == 0):
                self._vig_pendientes_ui = []
                self._vig_reintento_usado = False
                self._cancelar_reintento_diferido()
            else:
                self._vig_pendientes_ui = list(pendientes_vig)
                if not fue_reintento_auto and self._es_error_reintentable_servidor(
                    info_vig or {}, ok_proc=ok_proc, err_txt=err_txt
                ):
                    self._agendar_reintento_diferido(pendientes_vig)
        if not hallazgos:
            self._js("revision_en_curso", False)
            self._js("procesos", self._lista_procesos())
            if hasattr(self, "_resumen"):
                self._resumen()
            if info_vig and info_vig.get("en_curso"):
                aviso = str(info_vig.get("aviso") or "Otra copia ya está vigilando").strip()
                if es_manual:
                    self._js("toast", aviso, "accent")
                return
            errores = int((info_vig or {}).get("errores_portal", 0) or 0)
            ok_portal = bool(ok_proc and info_vig is not None and info_vig.get("ok", False))
            if not ok_portal or errores > 0:
                causa_real = str((info_vig or {}).get("causa_real") or "").strip()
                detalle_err = str((info_vig or {}).get("detalle_error") or err_txt or "").strip()
                if detalle_err:
                    print("[ui_html] vigilancia error:", detalle_err[:300], flush=True)
                expl_fuentes = str((info_vig or {}).get("resumen_fuentes_linea") or "").strip()
                if expl_fuentes:
                    expl_err = expl_fuentes
                else:
                    try:
                        from vigilancia_fondo import explicar_error_externo
                        est_err = "error_externo" if not ok_portal else "parcial"
                        expl_err = explicar_error_externo(
                            causa_real or detalle_err,
                            estado=est_err,
                            resumen_fuentes=(info_vig or {}).get("resumen_fuentes"),
                            activos=int((info_vig or {}).get("procesos_activos") or 0),
                        )
                    except Exception:
                        expl_err = causa_real[:140] if causa_real else "No se pudo confirmar la consulta con el portal de Rama Judicial."
                if not (aviso_vig and aviso_vig.get("mostrar")):
                    if not ok_portal or expl_fuentes:
                        detalle = f"⚠️ {expl_err}"
                    else:
                        detalle = f"⚠️ Revisión parcial ({errores} sin confirmar): {expl_err}"
                    self._js("toast", detalle, "accent")
            else:
                revisados = (
                    (info_vig or {}).get("total_revisados")
                    or (info_vig or {}).get("revisados")
                    or (info_vig or {}).get("procesos_revisados")
                )
                if isinstance(revisados, (int, float)) and int(revisados) > 0:
                    msg_ok = f"Revisión terminada: {int(revisados)} proceso(s) verificado(s) sin novedades nuevas"
                else:
                    msg_ok = "Revisión terminada: portal verificado sin novedades nuevas"
                self._js("toast", msg_ok, "active")
                if callable(getattr(self, "_notificar_sonido_revision", None)):
                    self._notificar_sonido_revision(False)
                else:
                    self._js("revision_terminada", False)
                self._notificar_escritorio_async("Rama Judicial", msg_ok)
            return
        self._js("revision_en_curso", False)
        self._js("procesos", self._lista_procesos())
        if hasattr(self, "_resumen"):
            self._resumen()
        self._js("toast", "Novedad: %s" % hallazgos[0].get("nombre", "proceso"), "active")
        if callable(getattr(self, "_notificar_sonido_revision", None)):
            self._notificar_sonido_revision(True)
        else:
            self._js("revision_terminada", True)

    def _guardar_formatos(self, mapa):
        import gestion_radicados as g
        return g.guardar_formatos_procesos(mapa)

    def _revisar_formatos(self, mapa):
        self._guardar_formatos(mapa if isinstance(mapa, dict) else {})
        if not hasattr(self, "_vig_timer"):
            self._iniciar_vigilancia()
        if getattr(self, "_vig_proc", None) is not None and \
                self._vig_proc.state() != QProcess.ProcessState.NotRunning:
            self._js("revision_en_curso", True)
            self._js("procesos", self._lista_procesos())
            self._js("toast", "Ya hay una revisión en curso; espera a que termine", "accent")
            return
        self._cancelar_reintento_diferido()
        self._vig_manual = True
        self._js("revision_en_curso", True)
        self._js("toast", "Revisión iniciada con los formatos elegidos", "accent")
        self._vigilancia_tick()

    def _refrescar_procesos_agenda(self):
        self._js("procesos", self._lista_procesos())
        self._resumen()
        import casos
        self._js("agenda", casos.agenda(dias=90))

    def _eliminar_proceso(self, digitos):
        import gestion_radicados as g

        crudo = self._rad_original.get(digitos, digitos)
        resultado = g.eliminar_proceso_definitivo(crudo)
        self._refrescar_procesos_agenda()
        detalle = "; ".join(resultado.get("errores", []))
        if resultado.get("ok"):
            self._js("toast", "Eliminación definitiva completada", "accent")
        elif resultado.get("parcial"):
            self._js("toast", "Borrado parcial: " + detalle, "danger")
        else:
            self._js("toast", "No se pudo eliminar: " + detalle, "danger")

    def _descargar_providencia(self, digitos):
        proc_prev = getattr(self, "_proc_descarga", None)
        if proc_prev is not None and proc_prev.state() in (
            QProcess.ProcessState.Running,
            QProcess.ProcessState.Starting,
        ):
            self.append_assistant(
                "Ya hay una descarga de providencia en curso. Espera a que termine antes de iniciar otra.",
                source="Rama Judicial",
            )
            return

        crudo = self._rad_original.get(digitos, digitos)
        self._marcar_novedad_vista(crudo or digitos)
        self.append_assistant(
            "Descargando la providencia de la última actuación de %s... (puede tardar unos minutos)" % crudo,
            source="Rama Judicial",
        )
        proceso = QProcess(self)
        entorno = QProcessEnvironment.systemEnvironment()
        entorno.insert("PYTHONIOENCODING", "utf-8")
        entorno.insert("PYTHONUTF8", "1")
        proceso.setProcessEnvironment(entorno)
        proceso.setWorkingDirectory(BASE)

        timer = QTimer(self)
        timer.setSingleShot(True)
        estado = {"cerrado": False}

        def _limpiar():
            try:
                timer.stop()
            except Exception:
                pass
            if getattr(self, "_proc_descarga", None) is proceso:
                self._proc_descarga = None
            if getattr(self, "_timer_descarga", None) is timer:
                self._timer_descarga = None

        def _fin(_codigo, _estado):
            if estado["cerrado"]:
                return
            estado["cerrado"] = True
            _limpiar()
            salida = bytes(proceso.readAllStandardOutput()).decode("utf-8", "replace")
            res, dec = None, json.JSONDecoder()
            for i, car in enumerate(salida):
                if car == "{":
                    try:
                        cand, _pos = dec.raw_decode(salida[i:])
                    except ValueError:
                        continue
                    if isinstance(cand, dict) and "ok" in cand:
                        res = cand
                        break
            if res and res.get("ok") and res.get("archivo_guardado"):
                ruta = res["archivo_guardado"]
                self.append_assistant(
                    "Providencia descargada (%s):\n%s" % (res.get("documento_descargado", ""), ruta),
                    source="Rama Judicial",
                )
                QDesktopServices.openUrl(QUrl.fromLocalFile(ruta))
            else:
                motivo = (res or {}).get("mensaje_usuario") or (res or {}).get("mensaje") or "El descargador no devolvió respuesta."
                self.append_assistant("No pude descargarla: " + str(motivo)[:500], source="Rama Judicial")

        def _error(err):
            if estado["cerrado"]:
                return
            estado["cerrado"] = True
            _limpiar()
            desc = _ERRORES_QPROCESS_ES.get(err, "error en el proceso de descarga")
            detalle_sys = ""
            try:
                detalle_sys = str(proceso.errorString() or "").strip()
            except Exception:
                detalle_sys = ""
            msg = f"{desc} ({detalle_sys})" if detalle_sys else desc
            self.append_assistant("Error al descargar la providencia: " + msg[:500], source="Rama Judicial")

        def _timeout():
            if estado["cerrado"]:
                return
            estado["cerrado"] = True
            try:
                if proceso.state() != QProcess.ProcessState.NotRunning:
                    proceso.terminate()
                    if not proceso.waitForFinished(1500) and proceso.state() != QProcess.ProcessState.NotRunning:
                        proceso.kill()
            except Exception:
                try:
                    proceso.kill()
                except Exception:
                    pass
            _limpiar()
            segs = max(1, int(_TIMEOUT_DESCARGA_PROVIDENCIA_MS // 1000))
            self.append_assistant(
                "La descarga de la providencia excedió el tiempo máximo de espera (%ds) y fue detenida." % segs,
                source="Rama Judicial",
            )

        proceso.finished.connect(_fin)
        proceso.errorOccurred.connect(_error)
        timer.timeout.connect(_timeout)
        self._proc_descarga = proceso
        self._timer_descarga = timer
        timer.start(int(_TIMEOUT_DESCARGA_PROVIDENCIA_MS))
        proceso.start(
            sys.executable,
            [os.path.join(BASE, "descargar_rama.py"),
             "Descarga el auto de la última actuación del radicado %s" % crudo],
        )

    def _registrar(self, d):
        import gestion_radicados as g

        radicado = str(d.get("rad", "")).strip()
        despacho = str(d.get("despacho", "")).strip()
        clase = str(d.get("clase", "")).strip()
        cliente = str(d.get("partes", "")).strip() or "EXPEDIENTE EN VIGILANCIA"
        res = g.registrar_datos(nombre=cliente, radicado=radicado, despacho=despacho, clase=clase)
        self._js("procesos", self._lista_procesos())
        self.append_assistant(res, source="Gestión de Procesos")

    # ------------------------------------------------------------------ actualización
    def _agy_modelos_enviar(self):
        """Lista de modelos: caché, o `agy models` en segundo plano (8 s máx.); respaldo fijo si falla."""
        import motor

        def _enviar(lista):
            self._js("agyModelos", {"actual": motor.modelo_agy(), "lista": [list(m) for m in lista]})

        cache = motor.modelos_agy_cache()
        if cache:
            return _enviar(cache)
        proc = QProcess(self)
        self._agy_proc = proc
        listo = {"v": False}

        def _fin(*_a):
            if listo["v"]:
                return
            listo["v"] = True
            lista = []
            try:
                texto = bytes(proc.readAllStandardOutput()).decode("utf-8", "replace")
                if proc.exitStatus() == QProcess.ExitStatus.NormalExit and proc.exitCode() == 0:
                    lista = motor.parsear_modelos_agy(texto)
            except Exception:
                lista = []
            if lista:
                motor.guardar_cache_modelos_agy(lista)
            _enviar(lista or motor.MODELOS_AGY_RESPALDO)
            proc.deleteLater()

        proc.finished.connect(_fin)
        proc.errorOccurred.connect(_fin)
        QTimer.singleShot(8000, lambda: proc.state() != QProcess.ProcessState.NotRunning and proc.kill())
        env = QProcessEnvironment.systemEnvironment()
        proc.setProcessEnvironment(env)
        proc.start(motor._agy_bin(), ["models"])

    def _caso_accion(self, accion, d):
        import casos as c

        rad = re.sub(r"\D", "", str(d.get("rad", "")))

        def _enviar_caso():
            error_tareas = ""
            try:
                lista_tareas = c.tareas(rad)
            except c.ArchivoTareasCorruptoError as err:
                lista_tareas = []
                error_tareas = str(err)
                self._js("toast", error_tareas, "accent")
            try:
                lista_agenda = c.agenda(rad=rad)
            except c.ArchivoTareasCorruptoError as err:
                lista_agenda = []
                if not error_tareas:
                    error_tareas = str(err)
                    self._js("toast", error_tareas, "accent")
            rad_crudo = getattr(self, "_rad_original", {}).get(rad, str(d.get("rad", "")).strip() or rad)
            alertas_rad = []
            carpeta_prob = None
            try:
                import terminos_rama as _tr
                alertas_rad = _tr.alertas_terminos_radicado(rad_crudo, incluir_amarillo=True)
            except Exception:
                alertas_rad = []
            try:
                import carpeta_probatoria as _cp
                carpeta_prob = _cp.resumen_carpeta_probatoria(rad_crudo, crear=True)
            except Exception:
                carpeta_prob = None
            payload = {
                "rad": rad,
                "meta": c.get_meta(rad),
                "archivos": c.listar_archivos(rad, str(d.get("q", ""))),
                "tareas": lista_tareas,
                "eventos": c.eventos(rad),
                "agenda": lista_agenda,
                "semaforo": c.semaforo_proceso(rad),
                "alertas_terminos": alertas_rad,
                "carpeta_probatoria": carpeta_prob,
            }
            if error_tareas:
                payload["error_tareas"] = error_tareas
            self._js("casoDatos", payload)

        if accion == "caso_get":
            if rad:
                self._marcar_novedad_vista(rad)
            _enviar_caso()
        elif accion == "caso_set":
            c.set_meta(rad, **(d.get("campos") or {}))
            _enviar_caso()
        elif accion == "tarea_add":
            try:
                if str(d.get("texto", "")).strip():
                    c.tarea_add(rad, d.get("texto", ""), d.get("fecha", ""))
            except c.ArchivoTareasCorruptoError as err:
                self._js("toast", str(err), "accent")
                self.append_assistant(str(err), source="Casos")
                return
            _enviar_caso()
        elif accion == "tarea_toggle":
            try:
                c.tarea_toggle(str(d.get("id", "")))
            except c.ArchivoTareasCorruptoError as err:
                self._js("toast", str(err), "accent")
                self.append_assistant(str(err), source="Casos")
                return
            _enviar_caso()
        elif accion == "tarea_del":
            try:
                c.tarea_del(str(d.get("id", "")))
            except c.ArchivoTareasCorruptoError as err:
                self._js("toast", str(err), "accent")
                self.append_assistant(str(err), source="Casos")
                return
            _enviar_caso()
        elif accion == "evento_add":
            if str(d.get("titulo", "")).strip() and str(d.get("inicio", "")).strip():
                c.evento_add(rad, d.get("titulo", ""), d.get("inicio", ""), d.get("fin", ""),
                             d.get("lugar", ""), d.get("tipo", "audiencia"))
            _enviar_caso()
        elif accion == "evento_del":
            c.evento_del(str(d.get("id", "")))
            _enviar_caso()
        elif accion == "archivo_abrir":
            ruta = os.path.realpath(str(d.get("ruta", "")))
            raiz = os.path.realpath(c.CARPETA_CASOS)
            if ruta.startswith(raiz + os.sep) and os.path.isfile(ruta):
                QDesktopServices.openUrl(QUrl.fromLocalFile(ruta))
        elif accion == "carpeta_abrir":
            QDesktopServices.openUrl(QUrl.fromLocalFile(c.carpeta_caso(rad)))
        elif accion == "carpeta_probatoria_abrir":
            import carpeta_probatoria as _cp
            rad_obj = getattr(self, "_rad_original", {}).get(rad, str(d.get("rad", "")).strip() or rad)
            ruta_cp = _cp.ruta_carpeta_probatoria(rad_obj, crear=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(ruta_cp))
            self._js("toast", "Carpeta probatoria abierta", "active")
        elif accion == "archivo_clasificar":
            rutas, _f = QFileDialog.getOpenFileNames(self, "Agregar archivos al caso")
            for r in rutas:
                c.clasificar_archivo(rad, r, str(d.get("sub", "Otros")))
            _enviar_caso()
        elif accion == "termino_del":
            c.termino_del(str(d.get("id", "")))
            self._js("agenda", c.agenda(dias=90))
            if rad:
                _enviar_caso()
            self._js("toast", "Término eliminado", "accent")
        elif accion == "archivo_eliminar":
            n = c.archivos_del(rad, d.get("rutas") or [])
            _enviar_caso()
            self._js("toast", "Archivos eliminados: %d" % n, "accent")
        elif accion == "archivo_mover":
            n = c.archivos_mover(rad, d.get("rutas") or [], str(d.get("sub", "")))
            _enviar_caso()
            self._js("toast", "Archivos movidos: %d" % n, "accent")
        elif accion == "caso_activo":
            self._caso_activo = rad
        elif accion == "importar_carpeta":
            carpeta = QFileDialog.getExistingDirectory(self, "Importar carpeta al caso")
            if carpeta:
                res = c.importar_carpeta(rad, carpeta)
                _enviar_caso()
                self._js("toast", "Importados: %d · ya existían: %d" % (res["copiados"], res["omitidos"]), "accent")
                if res["dudosos"]:
                    self._js("toast", "Clasificando %d archivo(s) con IA…" % len(res["dudosos"]), "accent")
                    self._clasificar_dudosos(rad, res["dudosos"])
        elif accion == "agenda_get":
            try:
                self._js("agenda", c.agenda(dias=int(d.get("dias", 90) or 90)))
            except c.ArchivoTareasCorruptoError as err:
                self._js("toast", str(err), "accent")
                self.append_assistant(str(err), source="Casos")
        elif accion == "ics_exportar":
            try:
                ruta = c.exportar_ics()
            except c.ArchivoTareasCorruptoError as err:
                self._js("toast", str(err), "accent")
                self.append_assistant(str(err), source="Casos")
                return
            QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(ruta)))
            self._js("toast", "Agenda exportada: " + os.path.basename(ruta), "accent")

    def _clasificar_dudosos(self, rad, rutas):
        import threading
        if not hasattr(self, "_aviso"):
            self._aviso = _Aviso(self)
            self._aviso.listo.connect(self._fin_clasificar)

        def _trabajo():
            msg = "No pude clasificar con IA; esos archivos quedaron en Otros"
            try:
                import acciones_ia
                msg = "IA clasificó %d archivo(s)" % acciones_ia.clasificar_dudosos(rad, rutas)
            except Exception as error:
                print("[ui_html] clasificación IA: %s" % error, flush=True)
            self._aviso.listo.emit(rad, msg)

        threading.Thread(target=_trabajo, daemon=True).start()

    def _fin_clasificar(self, rad, msg):
        self.refrescar_casos(rad)
        self._js("toast", msg, "accent")

    def refrescar_casos(self, rad=""):
        self._js("casoRefrescar", str(rad or ""))

    def consultar_rama(self, rad):
        import gestion_radicados as g
        self._marcar_novedad_vista(rad)
        nombre = ""
        for p in g.cargar_db().get("procesos", []):
            if re.sub(r"\D", "", str(p.get("radicado", ""))) == rad:
                nombre = str(p.get("nombre", ""))
        self._submit_text("Revisar en vivo el proceso de %s (radicado %s) en Rama Judicial y sus últimas actuaciones." % (nombre or "este cliente", rad))

    def _resumen(self):
        from datetime import date, datetime
        import gestion_radicados as g

        novedades_pend = cargar_novedades_pendientes_ui()
        out = {
            "portal_ok": 0, "portal_total": 0, "portal_parciales": 0, "revision": "", "c7": 0, "c14": 0,
            "motor": {}, "semaforo_terminos": {}, "alertas_terminos": [], "revisiones_recientes": [],
            "novedades_pendientes": novedades_pend,
            "novedades_pendientes_count": len(novedades_pend),
            "radicados_pendientes": [],
        }
        try:
            out["revisiones_recientes"] = obtener_revisiones_recientes(limite=5)
        except Exception:
            out["revisiones_recientes"] = []
        pend_ui = list(getattr(self, "_vig_pendientes_ui", []) or [])
        if not pend_ui and out["revisiones_recientes"]:
            ult = out["revisiones_recientes"][0]
            if isinstance(ult, dict) and str(ult.get("estado") or "").lower() not in ("ok", "novedades", "cancelada"):
                pend_ui = list(ult.get("radicados_pendientes") or [])
        out["radicados_pendientes"] = pend_ui
        try:
            import casos as _c_res
            out["semaforo_terminos"] = _c_res.semaforo_proceso()
        except Exception:
            pass
        try:
            import terminos_rama as _tr_res
            out["alertas_terminos"] = _tr_res.alertas_terminos_radicado(incluir_amarillo=True)[:8]
        except Exception:
            pass
        try:
            ps = [p for p in g.cargar_db().get("procesos", []) if p.get("activo", True) is not False]
            out["portal_total"] = len(ps)
            out["portal_parciales"] = sum(
                1 for p in ps
                if str(p.get("estado_consulta", "")).strip().lower() == "revision_parcial"
                or bool(p.get("pdfs_ocr_pendientes"))
            )
            out["portal_ok"] = sum(
                1 for p in ps
                if (
                    str(p.get("estado_consulta", "")).strip().lower().startswith("ok")
                    or str(p.get("estado_consulta", "")).strip().lower() == "posible_coincidencia"
                )
                and not bool(p.get("pdfs_ocr_pendientes"))
            )
            rev_est = ""
            ruta_est = os.path.join(BASE, "estado_vigilancia.json")
            if os.path.exists(ruta_est):
                try:
                    with open(ruta_est, encoding="utf-8") as _f_est:
                        _est_vig = json.load(_f_est)
                    if isinstance(_est_vig, dict):
                        rev_est = str(_est_vig.get("ultima_revision") or "").strip()
                except Exception:
                    rev_est = ""
            revs = [str(p.get("ultima_revision", "")) for p in ps if p.get("ultima_revision")]
            out["revision"] = rev_est or (max(revs) if revs else "")
        except Exception:
            pass
        try:
            from calendario_judicial import TZ_BOGOTA, ahora_bogota
            ahora = ahora_bogota()

            def _parsear_fecha_bogota(valor):
                txt = str(valor or "").strip()
                if not txt:
                    return None
                iso_txt = txt[:-1] + "+00:00" if txt.endswith("Z") else txt
                try:
                    dt = datetime.fromisoformat(iso_txt)
                    return dt.astimezone(TZ_BOGOTA) if dt.tzinfo is not None else dt.replace(tzinfo=TZ_BOGOTA)
                except Exception:
                    pass
                for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
                    try:
                        return datetime.strptime(txt[:19], fmt).replace(tzinfo=TZ_BOGOTA)
                    except Exception:
                        continue
                return None

            # Contar mensajes del usuario tanto en sesiones de historial/ como en historial_chat.json
            vistos_ts = set()
            carpeta_h = os.path.join(BASE, "historial")
            if os.path.isdir(carpeta_h):
                for fn in os.listdir(carpeta_h):
                    if not fn.endswith(".json"):
                        continue
                    ruta_h = os.path.join(carpeta_h, fn)
                    try:
                        with open(ruta_h, encoding="utf-8") as _fh:
                            s = json.load(_fh)
                        if not isinstance(s, dict):
                            continue
                        f_raw = s.get("actualizado") or s.get("creado") or s.get("fecha") or ""
                        fecha = _parsear_fecha_bogota(f_raw)
                        if fecha is None:
                            if fn.lower() == "legado_historial_anterior.json":
                                continue
                            fecha = datetime.fromtimestamp(os.path.getmtime(ruta_h), tz=TZ_BOGOTA)
                        n_user = sum(
                            1 for m in (s.get("mensajes") or [])
                            if isinstance(m, dict)
                            and str(m.get("rol") or m.get("role") or "").lower() in ("user", "usuario")
                        )
                        if n_user <= 0:
                            continue
                        dias = (ahora - fecha).total_seconds() / 86400
                        if 0 <= dias <= 7:
                            out["c7"] += n_user
                        elif 7 < dias <= 14:
                            out["c14"] += n_user
                        vistos_ts.add(fn)
                    except Exception:
                        continue
            if not vistos_ts and os.path.exists(os.path.join(BASE, "historial_chat.json")):
                with open(os.path.join(BASE, "historial_chat.json"), encoding="utf-8") as f:
                    data = json.load(f)
                for m in (data if isinstance(data, list) else []):
                    if not isinstance(m, dict) or str(m.get("role", "")).lower() not in ("user", "usuario"):
                        continue
                    fecha = _parsear_fecha_bogota(m.get("iso") or m.get("fecha") or "")
                    if fecha is None:
                        continue
                    dias = (ahora - fecha).total_seconds() / 86400
                    if 0 <= dias <= 7:
                        out["c7"] += 1
                    elif 7 < dias <= 14:
                        out["c14"] += 1
        except Exception:
            pass
        try:
            import telemetria_motores as t
            etiqueta = self._label_by_mode.get(self._engine_current_mode, "")
            nombre = t.normalizar_motor(etiqueta)
            st = t.stats(nombre)
            seg = t.segundos_restantes(nombre)
            out["motor"] = {
                "nombre": etiqueta,
                "tokens": int(st.get("tokens_totales", 0) or 0),
                "peticiones": int(st.get("peticiones_sesion", 0) or 0),
                "pausa": t.formatear_tiempo(seg) if seg and seg > 0 else "",
            }
        except Exception:
            out["motor"] = {"nombre": self._label_by_mode.get(self._engine_current_mode, ""), "tokens": 0, "peticiones": 0, "pausa": ""}
        self._js("resumen", out)

    def _info_actualizacion(self):
        local = self._version_local()
        py_ver = "%d.%d.%d" % sys.version_info[:3]
        disp = None
        pospuesta = False
        bloqueada = False
        msg_bloqueo = "Las actualizaciones remotas están deshabilitadas en esta instalación."
        try:
            import actualizacion as au
            bloqueada = au.actualizacion_remota_bloqueada()
            msg_bloqueo = getattr(au, "_MSG_BLOQUEO_REMOTO", msg_bloqueo)
            if not bloqueada:
                disp = au.ultima_disponible()
                pospuesta = au.fue_pospuesta_en_sesion()
        except Exception:
            pass
        if bloqueada:
            self._js("updateInfo", {
                "local": local,
                "titulo": "GEMMA OS " + ("v" + local.lstrip("vV") if local else ""),
                "estado": "Deshabilitada",
                "remoto": "Bloqueado",
                "runtime": "Python %s · PySide6" % py_ver,
                "notas": [msg_bloqueo],
                "nueva": False,
                "boton": "Deshabilitada",
            })
            return
        if disp and disp.get("remota") and not pospuesta:
            rem = str(disp["remota"]).lstrip("vV")
            self._js("updateInfo", {
                "local": local,
                "remota": rem,
                "titulo": "v%s (Instalada) → v%s (Disponible)" % (local.lstrip("vV"), rem),
                "estado": "Nueva versión disponible",
                "remoto": "v" + rem,
                "runtime": "Python %s · PySide6" % py_ver,
                "notas": disp.get("notas") or ["Mejoras y correcciones de GEMMA OS."],
                "nueva": True,
                "boton": "Instalar ahora",
            })
            return
        self._js("updateInfo", {
            "local": local,
            "titulo": "GEMMA OS " + ("v" + local.lstrip("vV") if local else ""),
            "estado": "Instalada",
            "remoto": "Sin consultar",
            "runtime": "Python %s · PySide6" % py_ver,
            "notas": ["Pulsa «Buscar actualización» para comparar con GitHub."],
            "nueva": False,
            "boton": "Buscar actualización",
        })

    def _buscar_actualizacion(self):
        import actualizacion as au
        if au.actualizacion_remota_bloqueada():
            self._js("toast", au._MSG_BLOQUEO_REMOTO, "accent")
            self._info_actualizacion()
            return
        au.buscar_manual(self)

    def _instalar_actualizacion(self):
        import actualizacion as au
        if au.actualizacion_remota_bloqueada():
            self.error_actualizacion(au._MSG_BLOQUEO_REMOTO)
            return
        au.iniciar_instalacion(self)

    def _posponer_actualizacion(self):
        import actualizacion as au
        au.posponer_en_sesion()
        self._js("updateDismissed")

    def mostrar_aviso_actualizacion(self, version_actual, version_nueva, notas=None):
        self._js("updatePrompt", {
            "local": str(version_actual or self._version_local()),
            "remota": str(version_nueva or ""),
            "notas": list(notas or []),
        })

    def progreso_actualizacion(self, porcentaje, estado, fase=""):
        self._js("updateProgress", {
            "pct": int(porcentaje),
            "estado": str(estado or ""),
            "fase": str(fase or ""),
        })

    def error_actualizacion(self, mensaje):
        self._js("updateError", {"mensaje": str(mensaje or "")})

    def reiniciar_aplicacion(self, pendientes=None):
        cb = getattr(self, "reiniciar_app", None)
        if callable(cb):
            cb(pendientes)
            return
        self.cerrar_recursos_web()
        import plataforma
        plataforma.programar_reinicio_app(
            argv_extra=sys.argv[1:],
            pendientes_reemplazo=pendientes,
            pid_espera=os.getpid(),
        )
        from PySide6.QtWidgets import QApplication
        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.quit()

    # ------------------------------------------------------------------ interfaz usada por avatar.py
    def _ask_clear(self):
        if self._web_ok:
            self._js("pedirLimpiar")
        else:
            super()._ask_clear()

    def _clear_chat(self):
        super()._clear_chat()
        self._js("clear")
        self._push_historial()

    def append_user(self, text, attachments=None):
        turno = super().append_user(text, attachments)
        try:
            cuerpo = self._messages[-1]["texto"]
        except (IndexError, KeyError):
            cuerpo = str(text)
        self._js("addUser", cuerpo)
        self._push_historial()
        return turno

    def append_assistant(self, text, source=None, turn_id=None):
        modo = self._turn_sources.get(turn_id, self._engine_current_mode)
        etiqueta = self._label_by_mode.get(modo, modo)
        if turn_id in self._turn_widgets:
            fuente = source or etiqueta
        else:
            fuente = source or self._label_by_mode.get(self._pending_source, self._pending_source) or etiqueta
        super().append_assistant(text, source=source, turn_id=turn_id)
        self._js("addAssistant", str(text), fuente)

    def append_separator(self, text="Nueva sesión"):
        super().append_separator(text)
        self._js("addSeparator", text)

    def append_engine_notice(self, text):
        self._js("addAssistant", str(text), "MOTOR · CONFIGURACIÓN")

    def set_processing(self, active, source=None, turn_id=None):
        super().set_processing(active, source=source, turn_id=turn_id)
        if self._web_ok:
            self._detener_animaciones_clasicas()
        etiqueta = source or self._pending_source or self._label_by_mode.get(self._engine_current_mode, "")
        self._js("proceso", bool(self._processing), etiqueta)

    def set_engine(self, mode, animated=False):
        super().set_engine(mode, animated=False if self._web_ok else animated)
        if self._web_ok:
            self._detener_animaciones_clasicas()
        modo = self._engine_current_mode
        if self._web_ok and modo != self._motor_enviado:
            self._motor_enviado = modo
            self._js("setEngine", modo, self._nivel_razonamiento(modo))
            self._resumen()

    def set_control(self, name, active, label=None):
        super().set_control(name, active, label)
        self._js_estado("setControl", name, bool(active))

    def set_listening(self, active):
        super().set_listening(active)
        self._js_estado("setListening", bool(active))

    def set_copilot(self, active, specialty="juridico"):
        texto = "Debate" if "debate" in specialty else "Jurídico"
        self._js_estado("setCopilot", bool(active), texto)

    def set_status(self, text):
        super().set_status(text)
        self._js("toast", str(text), "accent")
