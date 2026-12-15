"""Manejo degradado limpio, conservación de estado y reanudación ante fallos externos.

Cuando un servicio externo (CPNU, portal de Publicaciones Procesales, descarga de autos,
actualizaciones, etc.) falla tras agotar reintentos:
1. Diagnostica la causa real en lenguaje claro para el usuario (sin trazas crudas ni secretos).
2. Conserva el progreso parcial alcanzado en un checkpoint atómico seguro (por operación).
3. Permite reanudar exactamente los elementos pendientes (`reanudar_operacion`) sin repetir
   ni perder los elementos ya completados.
"""

from __future__ import annotations

import os
import re
import socket
import ssl
import time
import urllib.error
from datetime import datetime, timezone
from typing import Any, Callable

import bitacora_ejecucion
import resiliencia

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_CHECKPOINTS_DEFECTO = os.path.join(BASE, "runtime", "estado_degradado.json")
ENV_RUTA_CHECKPOINTS = "GEMMA_ESTADO_DEGRADADO"

NOMBRES_SERVICIOS = {
    "cpnu": "Consulta de Procesos Nacional Unificada (CPNU)",
    "rama_portal": "Portal de Publicaciones Procesales de la Rama Judicial",
    "rama_script": "Consulta del Portal de la Rama Judicial",
    "descarga": "Descarga de providencias y adjuntos de la Rama Judicial",
    "actualizacion": "Servidor de actualizaciones (GitHub)",
    "ocr_tesseract": "Motor local de reconocimiento óptico (Tesseract OCR)",
    "ocr_poppler": "Extractor local de documentos PDF (Poppler)",
    "http": "Servicio externo de red",
    "externo": "Servicio externo",
}


def resolver_ruta_checkpoints(ruta: str | None = None) -> str:
    return os.path.abspath(str(ruta or os.environ.get(ENV_RUTA_CHECKPOINTS) or RUTA_CHECKPOINTS_DEFECTO))


def nombre_servicio_legible(servicio: str) -> str:
    clave = str(servicio or "externo").strip().lower()
    return NOMBRES_SERVICIOS.get(clave, f"Servicio externo ({clave})")


def diagnosticar_fallo_externo(exc_o_texto: BaseException | str, servicio: str = "externo") -> dict[str, Any]:
    """Traduce una excepción o texto de error en una causa real, clara y accionable para el usuario."""
    srv = str(servicio or "externo").strip().lower()
    etiqueta_srv = nombre_servicio_legible(srv)

    codigo_http: int | None = None
    es_timeout = False
    transitorio = False
    intentos = 1
    detalle_bruto = ""

    if isinstance(exc_o_texto, resiliencia.ErrorResiliencia):
        codigo_http = exc_o_texto.codigo_http
        es_timeout = exc_o_texto.es_timeout
        transitorio = exc_o_texto.transitorio
        intentos = exc_o_texto.intentos
        causa_base = exc_o_texto.causa if exc_o_texto.causa is not None else exc_o_texto
        detalle_bruto = str(causa_base)
    elif isinstance(exc_o_texto, BaseException):
        info = resiliencia.clasificar_error_externo(exc_o_texto)
        codigo_http = info.get("codigo_http")
        es_timeout = bool(info.get("es_timeout"))
        transitorio = bool(info.get("transitorio"))
        detalle_bruto = str(getattr(exc_o_texto, "reason", None) or exc_o_texto)
    else:
        detalle_bruto = str(exc_o_texto or "").strip()
        low = detalle_bruto.lower()
        m_http = re.search(r"\bhttp\s*(\d{3})\b|\b(408|429|500|502|503|504)\b", low)
        if m_http:
            codigo_http = int(m_http.group(1) or m_http.group(2))
        es_timeout = any(p in low for p in ("timed out", "timeout", "tiempo agotado", "tiempo de espera", "excedido"))
        transitorio = es_timeout or (codigo_http in resiliencia.HTTP_ESTADOS_REINTENTABLES if codigo_http else False) or any(
            p in low for p in ("connection", "conexión", "conexion", "red", "unavailable", "no disponible", "refused", "reset")
        )

    detalle_limpio = bitacora_ejecucion.sanitizar_texto(detalle_bruto, max_chars=280)
    low_det = detalle_limpio.lower()

    # Clasificación semántica de la causa real
    if es_timeout or codigo_http in (408, 504):
        categoria = "timeout"
        causa_real = f"Tiempo de espera agotado al consultar {etiqueta_srv} (el servidor tardó demasiado en responder)."
        accion = "Puedes reanudar la consulta más tarde; los datos previos y el avance parcial se conservaron intactos."
        transitorio = True
    elif codigo_http == 429:
        categoria = "limite_tasa"
        causa_real = f"{etiqueta_srv} limitó temporalmente las solicitudes (HTTP 429: demasiadas consultas seguidas)."
        accion = "Espera unos minutos y reanuda los pendientes sin perder lo ya procesado."
        transitorio = True
    elif codigo_http in (500, 502, 503):
        categoria = "servidor_caido"
        causa_real = f"{etiqueta_srv} presenta una falla o mantenimiento del servidor (HTTP {codigo_http})."
        accion = "El estado local quedó resguardado; puedes reanudar solo los pendientes cuando el portal se estabilice."
        transitorio = True
    elif codigo_http in (401, 403):
        categoria = "acceso_denegado"
        causa_real = f"{etiqueta_srv} rechazó el acceso o bloqueó la petición (HTTP {codigo_http})."
        accion = "Verifica permisos/red o consulta manualmente; se mantuvo la información en caché."
    elif codigo_http == 404:
        categoria = "recurso_no_encontrado"
        causa_real = f"El recurso o endpoint solicitado no existe en {etiqueta_srv} (HTTP 404)."
        accion = "Verifica el radicado o enlace antes de reintentar."
    elif isinstance(exc_o_texto, ssl.SSLError) or "ssl" in low_det or "certificate" in low_det or "certificado" in low_det:
        categoria = "error_ssl"
        causa_real = f"Error de seguridad SSL/TLS al conectar con {etiqueta_srv} ({detalle_limpio or 'certificado inválido'})."
        accion = "Verifica la conexión de red o el estado del certificado del portal judicial."
    elif (
        isinstance(exc_o_texto, socket.gaierror)
        or any(p in low_det for p in ("name or service not known", "temporary failure in name resolution", "nodename nor servname", "getaddrinfo", "dns"))
    ):
        categoria = "sin_red_dns"
        causa_real = f"No se pudo resolver el dominio de {etiqueta_srv} (sin conexión a Internet o fallo DNS)."
        accion = "Comprueba tu conexión a Internet y reanuda la operación pendiente."
        transitorio = True
    elif any(
        p in low_det
        for p in ("connection refused", "conexión rechazada", "conexion rechazada", "connection reset", "network is unreachable", "no route to host", "fallo de red")
    ):
        categoria = "error_conexion"
        causa_real = f"Conexión interrumpida o rechazada por {etiqueta_srv} ({detalle_limpio})."
        accion = "Revisa tu red o espera a que el servidor vuelva a aceptar conexiones para reanudar."
        transitorio = True
    elif "json" in low_det and ("inválid" in low_det or "invalid" in low_det or "decode" in low_det):
        categoria = "respuesta_invalida"
        causa_real = f"{etiqueta_srv} devolvió una respuesta incompleta o con formato inesperado."
        accion = "Se conservó la última información válida en caché; puedes reanudar más tarde."
        transitorio = True
    else:
        categoria = "fallo_servicio"
        suf = f": {detalle_limpio}" if detalle_limpio else "."
        causa_real = f"Fallo en {etiqueta_srv}{suf}"
        accion = "El estado previo se conservó sin cambios; puedes reintentar o reanudar la operación."

    mensaje_usuario = (
        f"⚠️ Modo degradado ({etiqueta_srv}): {causa_real} "
        f"{accion}"
    )

    return {
        "degradado": True,
        "servicio": srv,
        "servicio_nombre": etiqueta_srv,
        "categoria": categoria,
        "codigo_http": codigo_http,
        "es_timeout": es_timeout,
        "transitorio": transitorio,
        "intentos": intentos,
        "causa_real": causa_real,
        "detalle_tecnico": detalle_limpio,
        "accion_sugerida": accion,
        "mensaje_usuario": mensaje_usuario,
        "reanudable": True,
    }


def _leer_todos_checkpoints_sin_lock(ruta: str) -> dict[str, Any]:
    if not os.path.isfile(ruta):
        return {"version": 1, "operaciones": {}}
    try:
        import json
        with open(ruta, encoding="utf-8") as f:
            datos = json.load(f)
        if isinstance(datos, dict) and isinstance(datos.get("operaciones"), dict):
            return datos
    except Exception:
        pass
    return {"version": 1, "operaciones": {}}


def guardar_checkpoint(
    operacion_id: str,
    *,
    servicio: str,
    pendientes: list[Any],
    completados: list[Any] | None = None,
    resultados_parciales: dict[str, Any] | None = None,
    diagnostico: dict[str, Any] | None = None,
    contexto: dict[str, Any] | None = None,
    ruta: str | None = None,
) -> dict[str, Any]:
    """Persiste de forma atómica el estado parcial de una operación degradada para permitir reanudación."""
    import json

    op_id = str(operacion_id or "").strip()
    if not op_id:
        raise ValueError("operacion_id es obligatorio para guardar checkpoint.")
    objetivo = resolver_ruta_checkpoints(ruta)
    ahora_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    lista_pend = list(pendientes or [])
    lista_comp = list(completados or [])
    estado_op = "pendiente_reanudar" if lista_pend else "completado"

    registro = {
        "operacion_id": op_id,
        "servicio": str(servicio or "externo"),
        "estado": estado_op,
        "actualizado_en": ahora_iso,
        "actualizado_ts": time.time(),
        "completados": bitacora_ejecucion.sanitizar_estructura(lista_comp),
        "pendientes": bitacora_ejecucion.sanitizar_estructura(lista_pend),
        "resultados_parciales": bitacora_ejecucion.sanitizar_estructura(resultados_parciales or {}),
        "diagnostico": bitacora_ejecucion.sanitizar_estructura(diagnostico or {}),
        "contexto": bitacora_ejecucion.sanitizar_estructura(contexto or {}),
        "reanudable": bool(lista_pend),
    }

    with bitacora_ejecucion.bloqueo_bitacora(objetivo) as dest:
        data = _leer_todos_checkpoints_sin_lock(dest)
        prev = data["operaciones"].get(op_id) or {}
        registro["creado_en"] = prev.get("creado_en") or ahora_iso
        registro["intentos_reanudacion"] = int(prev.get("intentos_reanudacion") or 0)
        data["operaciones"][op_id] = registro
        raw = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        bitacora_ejecucion.escribir_bytes_atomico(dest, raw)

    niv = "WARN" if lista_pend else "INFO"
    bitacora_ejecucion.registrar(
        niv,
        "degradacion",
        f"Checkpoint '{op_id}' ({estado_op}): {len(lista_comp)} completado(s), {len(lista_pend)} pendiente(s).",
        evento="guardar_checkpoint",
        contexto={"operacion_id": op_id, "servicio": servicio, "pendientes": len(lista_pend)},
    )
    return registro


def obtener_checkpoint(operacion_id: str, *, ruta: str | None = None) -> dict[str, Any] | None:
    """Obtiene el checkpoint de una operación si existe."""
    op_id = str(operacion_id or "").strip()
    if not op_id:
        return None
    objetivo = resolver_ruta_checkpoints(ruta)
    if not os.path.isfile(objetivo):
        return None
    with bitacora_ejecucion.bloqueo_bitacora(objetivo) as dest:
        data = _leer_todos_checkpoints_sin_lock(dest)
        reg = data["operaciones"].get(op_id)
        return dict(reg) if isinstance(reg, dict) else None


def listar_pendientes(*, servicio: str | None = None, ruta: str | None = None) -> list[dict[str, Any]]:
    """Lista todas las operaciones degradadas que tienen ítems pendientes por reanudar."""
    objetivo = resolver_ruta_checkpoints(ruta)
    if not os.path.isfile(objetivo):
        return []
    srv = str(servicio or "").strip().lower()
    with bitacora_ejecucion.bloqueo_bitacora(objetivo) as dest:
        data = _leer_todos_checkpoints_sin_lock(dest)
        out = []
        for reg in data["operaciones"].values():
            if not isinstance(reg, dict) or not reg.get("pendientes"):
                continue
            if srv and str(reg.get("servicio", "")).lower() != srv:
                continue
            out.append(dict(reg))
    out.sort(key=lambda r: float(r.get("actualizado_ts") or 0.0), reverse=True)
    return out


def limpiar_checkpoint(operacion_id: str, *, ruta: str | None = None) -> bool:
    """Elimina un checkpoint ya completado o descartado de forma atómica."""
    import json

    op_id = str(operacion_id or "").strip()
    if not op_id:
        return False
    objetivo = resolver_ruta_checkpoints(ruta)
    if not os.path.isfile(objetivo):
        return False
    with bitacora_ejecucion.bloqueo_bitacora(objetivo) as dest:
        data = _leer_todos_checkpoints_sin_lock(dest)
        if op_id not in data["operaciones"]:
            return False
        data["operaciones"].pop(op_id, None)
        raw = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        bitacora_ejecucion.escribir_bytes_atomico(dest, raw)
    return True


def ejecutar_lote_resiliente(
    operacion_id: str,
    items: list[Any],
    procesar_item: Callable[[Any], Any],
    *,
    clave_item: Callable[[Any], str] | None = None,
    servicio: str = "externo",
    ruta_checkpoints: str | None = None,
    contexto: dict[str, Any] | None = None,
    limpiar_al_completar: bool = True,
) -> dict[str, Any]:
    """Ejecuta o reanuda un lote de ítems contra un servicio externo sin perder estado parcial.

    - Si ya existe un checkpoint previo para `operacion_id`, conserva los resultados ya completados
      y procesa únicamente los ítems pendientes.
    - Si algún ítem lanza excepción o devuelve `{"ok": False, "degradado": True, ...}`, registra
      el diagnóstico real, guarda el checkpoint atómico y continúa o informa limpiamente.
    """
    fn_key = clave_item or (lambda x: str(x))
    mapa_items = {fn_key(it): it for it in (items or [])}
    orden_claves = [fn_key(it) for it in (items or [])]

    prev = obtener_checkpoint(operacion_id, ruta=ruta_checkpoints)
    completados: list[str] = []
    resultados: dict[str, Any] = {}
    intentos_reanudacion = 0

    if prev and isinstance(prev.get("resultados_parciales"), dict):
        intentos_reanudacion = int(prev.get("intentos_reanudacion") or 0) + 1
        for k in prev.get("completados") or []:
            k_str = str(k)
            if k_str in prev["resultados_parciales"]:
                completados.append(k_str)
                resultados[k_str] = prev["resultados_parciales"][k_str]

    claves_a_procesar = [k for k in orden_claves if k not in set(completados)]
    fallidos: list[str] = []
    ultimo_diag: dict[str, Any] | None = None

    for k in claves_a_procesar:
        item = mapa_items[k]
        try:
            res = procesar_item(item)
            if isinstance(res, dict) and res.get("ok") is False:
                err_txt = res.get("causa_real") or res.get("error") or res.get("detalle") or "Fallo del servicio externo"
                ultimo_diag = res.get("diagnostico") or diagnosticar_fallo_externo(str(err_txt), servicio=servicio)
                fallidos.append(k)
            else:
                completados.append(k)
                resultados[k] = res
        except Exception as exc:
            ultimo_diag = diagnosticar_fallo_externo(exc, servicio=servicio)
            fallidos.append(k)

    if fallidos:
        chk = guardar_checkpoint(
            operacion_id,
            servicio=servicio,
            pendientes=fallidos,
            completados=completados,
            resultados_parciales=resultados,
            diagnostico=ultimo_diag or {},
            contexto=contexto,
            ruta=ruta_checkpoints,
        )
        if intentos_reanudacion > 0:
            # Actualizar contador de reanudaciones
            import json
            objetivo = resolver_ruta_checkpoints(ruta_checkpoints)
            with bitacora_ejecucion.bloqueo_bitacora(objetivo) as dest:
                d_all = _leer_todos_checkpoints_sin_lock(dest)
                if operacion_id in d_all["operaciones"]:
                    d_all["operaciones"][operacion_id]["intentos_reanudacion"] = intentos_reanudacion
                    chk["intentos_reanudacion"] = intentos_reanudacion
                    bitacora_ejecucion.escribir_bytes_atomico(dest, json.dumps(d_all, ensure_ascii=False, indent=2).encode("utf-8"))

        causa_txt = (ultimo_diag or {}).get("causa_real") or "Fallo en servicio externo."
        msg_usr = (
            f"⚠️ Operación parcial en {nombre_servicio_legible(servicio)}: "
            f"{len(completados)}/{len(orden_claves)} completado(s), {len(fallidos)} pendiente(s). "
            f"Causa real: {causa_txt} "
            f"El progreso quedó guardado y puedes reanudar sin perder estado."
        )
        return {
            "ok": False,
            "degradado": True,
            "reanudable": True,
            "operacion_id": operacion_id,
            "servicio": servicio,
            "completados": completados,
            "pendientes": fallidos,
            "resultados": resultados,
            "diagnostico": ultimo_diag,
            "causa_real": causa_txt,
            "mensaje_usuario": msg_usr,
            "checkpoint": chk,
        }

    if limpiar_al_completar:
        limpiar_checkpoint(operacion_id, ruta=ruta_checkpoints)
    else:
        guardar_checkpoint(
            operacion_id,
            servicio=servicio,
            pendientes=[],
            completados=completados,
            resultados_parciales=resultados,
            diagnostico={},
            contexto=contexto,
            ruta=ruta_checkpoints,
        )

    bitacora_ejecucion.info(
        "degradacion",
        f"Operación '{operacion_id}' completada limpiamente ({len(completados)} ítem(s)).",
        evento="lote_completado",
        contexto={"operacion_id": operacion_id, "servicio": servicio, "total": len(completados)},
    )
    return {
        "ok": True,
        "degradado": False,
        "reanudable": False,
        "operacion_id": operacion_id,
        "servicio": servicio,
        "completados": completados,
        "pendientes": [],
        "resultados": resultados,
        "diagnostico": None,
        "causa_real": "",
        "mensaje_usuario": f"Operación completada ({len(completados)}/{len(orden_claves)}).",
        "checkpoint": None,
    }


def reanudar_operacion(
    operacion_id: str,
    procesar_clave: Callable[[str], Any],
    *,
    ruta_checkpoints: str | None = None,
    limpiar_al_completar: bool = True,
) -> dict[str, Any]:
    """Reanuda una operación previamente degradada procesando solo las claves pendientes del checkpoint."""
    prev = obtener_checkpoint(operacion_id, ruta=ruta_checkpoints)
    if not prev:
        return {
            "ok": False,
            "degradado": False,
            "reanudable": False,
            "operacion_id": operacion_id,
            "completados": [],
            "pendientes": [],
            "resultados": {},
            "causa_real": "No existe una operación pendiente con ese identificador.",
            "mensaje_usuario": "No hay tareas pendientes por reanudar para esta operación.",
        }
    todas_claves = list(prev.get("completados") or []) + [
        p for p in (prev.get("pendientes") or []) if p not in set(prev.get("completados") or [])
    ]
    return ejecutar_lote_resiliente(
        operacion_id,
        todas_claves,
        procesar_clave,
        clave_item=lambda k: str(k),
        servicio=str(prev.get("servicio") or "externo"),
        ruta_checkpoints=ruta_checkpoints,
        contexto=prev.get("contexto") if isinstance(prev.get("contexto"), dict) else None,
        limpiar_al_completar=limpiar_al_completar,
    )
