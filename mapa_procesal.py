"""Backend aislado del Mapa Procesal por expediente.

Lectura estrictamente SOLO LECTURA de las fuentes oficiales de la Rama Judicial
(CPNU SQLite, radicados.json, terminos.json, estado_vigilancia.json y archivos
locales del caso) y persistencia 100% local de la capa mutable del usuario en
`<CARPETA_CASOS>/<radicado>/mapa_procesal.json`.
"""

from __future__ import annotations

import os
import re
import unicodedata
from datetime import date, datetime, timezone
from typing import Any

import casos
import persistencia_json
import plataforma

SCHEMA_VERSION = 1
VISTAS_VALIDAS = ("linea_tiempo", "tablero", "grafo")
_VISTA_DEFECTO = "linea_tiempo"
_CLAVES_USUARIO = (
    "schema_version",
    "vista_preferida",
    "notas_por_nodo",
    "etiquetas_por_nodo",
    "nodos_manuales",
    "enlaces",
    "posiciones",
    "actualizado_en",
)
_KW_TRASLADO = (
    "traslado",
    "fijacion en lista",
    "corre traslado",
    "lista de traslado",
)
_MESES_ES = {
    "enero": 1, "ene": 1,
    "febrero": 2, "feb": 2,
    "marzo": 3, "mar": 3,
    "abril": 4, "abr": 4,
    "mayo": 5, "may": 5,
    "junio": 6, "jun": 6,
    "julio": 7, "jul": 7,
    "agosto": 8, "ago": 8,
    "septiembre": 9, "setiembre": 9, "sept": 9, "sep": 9,
    "octubre": 10, "oct": 10,
    "noviembre": 11, "nov": 11,
    "diciembre": 12, "dic": 12,
}
_MESES_REGEX = "|".join(sorted(_MESES_ES.keys(), key=len, reverse=True))
_RE_FECHA_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)")
_RE_FECHA_DMY = re.compile(r"(?<!\d)(\d{1,2})[/-](\d{1,2})[/-](\d{4})(?!\d)")
_RE_FECHA_MES_DMY = re.compile(
    rf"\b({_MESES_REGEX})\.?\s+(\d{{1,2}})(?:\s*(?:de|del|,)\s*|\s+)(\d{{4}})\b"
)
_RE_FECHA_D_MES_Y = re.compile(
    rf"\b(\d{{1,2}})\s*(?:de\s+)?({_MESES_REGEX})\.?\s*(?:de|del)?\s*(\d{{4}})\b"
)
_RE_PDF_NOMBRE = re.compile(r"([^/\\:\"*?<>|\r\n]+\.pdf)\b", re.IGNORECASE)


def _ahora_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _digitos(radicado: Any) -> str:
    return re.sub(r"\D", "", str(radicado or ""))


def _norm(texto: Any) -> str:
    s = unicodedata.normalize("NFD", str(texto or "").lower())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _sin_tildes_lower(texto: Any) -> str:
    s = unicodedata.normalize("NFD", str(texto or "").lower())
    return "".join(ch for ch in s if unicodedata.category(ch) != "Mn")


def _validar_fecha_ymd(anio: int, mes: int, dia: int) -> str:
    if not (1900 <= anio <= 2100):
        return ""
    try:
        return date(anio, mes, dia).isoformat()
    except ValueError:
        return ""


def _fecha_iso(valor: Any) -> str:
    s = str(valor or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if not m:
        return ""
    return _validar_fecha_ymd(int(m.group(1)), int(m.group(2)), int(m.group(3)))


def _extraer_fecha_iso(*valores: Any) -> str:
    """Extrae fecha ISO YYYY-MM-DD desde formatos ISO, DD/MM/YYYY o español."""
    for valor in valores:
        s = str(valor or "").strip()
        if not s:
            continue
        directa = _fecha_iso(s)
        if directa:
            return directa

        m = _RE_FECHA_ISO.search(s)
        if m:
            ok = _validar_fecha_ymd(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if ok:
                return ok

        m = _RE_FECHA_DMY.search(s)
        if m:
            ok = _validar_fecha_ymd(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            if ok:
                return ok

        plano = _sin_tildes_lower(s)
        m = _RE_FECHA_MES_DMY.search(plano)
        if m:
            mes = _MESES_ES.get(m.group(1), 0)
            ok = _validar_fecha_ymd(int(m.group(3)), mes, int(m.group(2)))
            if ok:
                return ok

        m = _RE_FECHA_D_MES_Y.search(plano)
        if m:
            mes = _MESES_ES.get(m.group(2), 0)
            ok = _validar_fecha_ymd(int(m.group(3)), mes, int(m.group(1)))
            if ok:
                return ok

    return ""


def _extraer_nombre_pdf_norm(*valores: Any) -> str:
    for valor in valores:
        s = str(valor or "").strip()
        if not s:
            continue
        m = _RE_PDF_NOMBRE.search(s)
        if m:
            nombre = os.path.basename(m.group(1).strip())
            norm = _norm(nombre)
            if norm:
                return norm
    return ""


def _id_nodo_oficial(tipo: str, fecha_iso: str, titulo: str) -> str:
    tipo_norm = _norm(tipo) or "evento"
    fecha = _fecha_iso(fecha_iso) or "sin-fecha"
    titulo_norm = _norm(titulo)[:120] or "sin-titulo"
    return f"{tipo_norm}|{fecha}|{titulo_norm}"


def _clasificar_publicacion(titulo: str, detalle: str = "") -> str:
    texto = _norm(f"{titulo} {detalle}")
    if any(kw in texto for kw in _KW_TRASLADO):
        return "traslado"
    return "estado"


def _capa_usuario_defecto() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "vista_preferida": _VISTA_DEFECTO,
        "notas_por_nodo": {},
        "etiquetas_por_nodo": {},
        "nodos_manuales": [],
        "enlaces": [],
        "posiciones": {},
        "actualizado_en": "",
    }


def _sanitizar_capa_usuario(datos: Any) -> dict[str, Any]:
    base = _capa_usuario_defecto()
    if not isinstance(datos, dict):
        return base

    vista = str(datos.get("vista_preferida") or "").strip().lower()
    if vista in VISTAS_VALIDAS:
        base["vista_preferida"] = vista

    notas_raw = datos.get("notas_por_nodo")
    if isinstance(notas_raw, dict):
        notas = {}
        for k, v in notas_raw.items():
            clave = str(k or "").strip()
            if not clave:
                continue
            texto = str(v or "").strip()
            if texto:
                notas[clave] = texto
        base["notas_por_nodo"] = notas

    etiq_raw = datos.get("etiquetas_por_nodo")
    if isinstance(etiq_raw, dict):
        etiq = {}
        for k, v in etiq_raw.items():
            clave = str(k or "").strip()
            if not clave:
                continue
            if isinstance(v, (list, tuple)):
                limpias = []
                vistos = set()
                for item in v:
                    txt = str(item or "").strip()
                    if txt and txt.lower() not in vistos:
                        vistos.add(txt.lower())
                        limpias.append(txt[:48])
                if limpias:
                    etiq[clave] = limpias
        base["etiquetas_por_nodo"] = etiq

    manuales_raw = datos.get("nodos_manuales")
    if isinstance(manuales_raw, list):
        manuales = []
        vistos_ids = set()
        for idx, item in enumerate(manuales_raw):
            if not isinstance(item, dict):
                continue
            nid = str(item.get("id") or f"manual|{idx + 1}").strip()
            if not nid or nid in vistos_ids:
                continue
            vistos_ids.add(nid)
            etiquetas_m = []
            if isinstance(item.get("etiquetas"), list):
                etiquetas_m = [str(e).strip()[:48] for e in item["etiquetas"] if str(e).strip()]
            manuales.append({
                "id": nid,
                "tipo": str(item.get("tipo") or "manual").strip() or "manual",
                "fecha_iso": _fecha_iso(item.get("fecha_iso") or item.get("fecha") or ""),
                "titulo": str(item.get("titulo") or "Nota manual").strip()[:200],
                "detalle": str(item.get("detalle") or "").strip(),
                "nota": str(item.get("nota") or "").strip(),
                "etiquetas": etiquetas_m,
            })
        base["nodos_manuales"] = manuales

    enlaces_raw = datos.get("enlaces")
    if isinstance(enlaces_raw, list):
        enlaces = []
        vistos_enlaces = set()
        for item in enlaces_raw:
            if not isinstance(item, dict):
                continue
            origen = str(item.get("origen") or item.get("from") or "").strip()
            destino = str(item.get("destino") or item.get("to") or "").strip()
            if not origen or not destino or origen == destino:
                continue
            etiqueta = str(item.get("etiqueta") or item.get("label") or "").strip()[:80]
            clave_e = (origen, destino, etiqueta.lower())
            if clave_e in vistos_enlaces:
                continue
            vistos_enlaces.add(clave_e)
            enlaces.append({
                "id": str(item.get("id") or f"{origen}->{destino}").strip(),
                "origen": origen,
                "destino": destino,
                "etiqueta": etiqueta,
            })
        base["enlaces"] = enlaces

    pos_raw = datos.get("posiciones")
    if isinstance(pos_raw, dict):
        pos = {}
        for k, v in pos_raw.items():
            clave = str(k or "").strip()
            if not clave or not isinstance(v, dict):
                continue
            try:
                x = float(v.get("x", 0.0))
                y = float(v.get("y", 0.0))
            except (TypeError, ValueError):
                continue
            pos[clave] = {"x": round(x, 2), "y": round(y, 2)}
        base["posiciones"] = pos

    act = str(datos.get("actualizado_en") or "").strip()
    base["actualizado_en"] = act
    return base


def _esta_dentro_de(ruta: str, base: str) -> bool:
    base_norm = os.path.normcase(base)
    prefijo = base_norm if base_norm.endswith(os.sep) else base_norm + os.sep
    return os.path.normcase(ruta).startswith(prefijo)


def _carpeta_caso_segura(radicado: Any, crear: bool = False) -> str:
    rad = _digitos(radicado)
    if not rad:
        raise ValueError("Radicado inválido.")
    raiz_casos = os.path.realpath(casos.CARPETA_CASOS)
    if crear:
        carpeta = os.path.realpath(casos.carpeta_caso(rad))
    else:
        carpeta = os.path.realpath(os.path.join(casos.CARPETA_CASOS, rad))
    if not _esta_dentro_de(carpeta, raiz_casos):
        raise ValueError("Ruta de carpeta de caso fuera de CARPETA_CASOS.")
    return carpeta


def ruta_mapa_procesal(radicado: Any, crear_carpeta: bool = False) -> str:
    """Devuelve la ruta segura `<CARPETA_CASOS>/<radicado>/mapa_procesal.json`."""
    carpeta = _carpeta_caso_segura(radicado, crear=crear_carpeta)
    ruta = os.path.join(carpeta, "mapa_procesal.json")
    ruta_real = os.path.realpath(ruta)
    if not _esta_dentro_de(ruta_real, carpeta):
        raise ValueError("Ruta de mapa_procesal.json fuera de la carpeta del caso.")
    return ruta


def resolver_pdf_seguro(radicado: Any, ruta_solicitada: Any) -> str | None:
    """Valida con realpath que el archivo exista y esté dentro de la carpeta del caso."""
    rad = _digitos(radicado)
    solicitada = str(ruta_solicitada or "").strip()
    if not rad or not solicitada:
        return None
    try:
        carpeta = _carpeta_caso_segura(rad, crear=False)
    except ValueError:
        return None
    if not os.path.isdir(carpeta):
        return None
    candidata = solicitada if os.path.isabs(solicitada) else os.path.join(carpeta, solicitada)
    try:
        real = os.path.realpath(candidata)
    except OSError:
        return None
    if not _esta_dentro_de(real, carpeta):
        return None
    if not os.path.isfile(real):
        return None
    return real


def vigilancia_activa(ui_en_curso: bool = False) -> bool:
    """Detecta vigilancia activa sin bloquear el hilo UI ni alterar archivos oficiales."""
    if ui_en_curso:
        return True

    try:
        import vigilancia_rama
    except Exception:
        return False

    ruta_lock = getattr(vigilancia_rama, "RUTA_LOCK", "")
    if ruta_lock and os.path.exists(ruta_lock):
        try:
            with open(ruta_lock, "r+", encoding="utf-8") as f_lock:
                try:
                    plataforma.bloquear(f_lock, no_bloquear=True)
                except (BlockingIOError, PermissionError, OSError):
                    return True
                else:
                    try:
                        plataforma.desbloquear(f_lock)
                    except Exception:
                        pass
        except (PermissionError, BlockingIOError):
            return True
        except OSError:
            pass

    ruta_estado = getattr(vigilancia_rama, "RUTA_ESTADO", "")
    if ruta_estado and os.path.exists(ruta_estado):
        try:
            estado, _ok = persistencia_json.leer_json_seguro(
                ruta_estado,
                dict,
                tipo_esperado=dict,
                respaldar_corrupto=False,
                usar_lock=False,
            )
            if isinstance(estado, dict) and bool(estado.get("en_curso")):
                return True
        except Exception:
            pass

    return False


def _leer_proceso_radicados_ro(rad_digitos: str) -> dict[str, Any]:
    """Lee un proceso por radicado desde radicados.json en modo estrictamente solo lectura."""
    ruta_json = ""
    try:
        import gestion_radicados
        ruta_json = getattr(gestion_radicados, "RUTA_JSON", "")
    except Exception:
        pass
    if not ruta_json:
        try:
            import vigilancia_rama
            ruta_json = getattr(vigilancia_rama, "RUTA_JSON", "")
        except Exception:
            pass
    if not ruta_json or not os.path.exists(ruta_json):
        return {}

    datos, _ok = persistencia_json.leer_json_seguro(
        ruta_json,
        lambda: {"procesos": []},
        tipo_esperado=dict,
        respaldar_corrupto=False,
        usar_lock=False,
    )
    lista = datos.get("procesos", []) if isinstance(datos, dict) else []
    if not isinstance(lista, list):
        return {}
    for proc in lista:
        if isinstance(proc, dict) and _digitos(proc.get("radicado")) == rad_digitos:
            return proc
    return {}


def _leer_fuente_cpnu_ro(rad_digitos: str, proc: dict[str, Any]) -> tuple[dict[str, Any] | None, list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Lee estado, actuaciones y adjuntos desde cpnu_cache con respaldo en radicados.json."""
    estado_cache = None
    actuaciones: list[dict[str, Any]] = []
    adjuntos_por_clave: dict[str, list[dict[str, Any]]] = {}

    try:
        import cpnu_cache

        estado_cache = cpnu_cache.obtener_estado_proceso_cache(rad_digitos)
        acts = cpnu_cache.obtener_actuaciones_cache(rad_digitos)
        if isinstance(acts, list):
            actuaciones = [a for a in acts if isinstance(a, dict)]
        adjs = cpnu_cache.obtener_adjuntos_actuacion_cache(rad_digitos)
        if isinstance(adjs, list):
            for adj in adjs:
                if not isinstance(adj, dict):
                    continue
                clave = str(adj.get("clave_actuacion") or "").strip()
                if clave:
                    adjuntos_por_clave.setdefault(clave, []).append(adj)
    except Exception:
        pass

    if not actuaciones and isinstance(proc, dict):
        respaldo = proc.get("ultimas_actuaciones_cpnu")
        if isinstance(respaldo, list) and respaldo:
            actuaciones = [a for a in respaldo if isinstance(a, dict)]
        else:
            ult = proc.get("ultima_actuacion_cpnu")
            if isinstance(ult, dict) and (ult.get("actuacion") or ult.get("fecha_actuacion") or ult.get("fecha")):
                actuaciones = [ult]

    return estado_cache, actuaciones, adjuntos_por_clave


def _leer_publicaciones_ro(proc: dict[str, Any]) -> list[dict[str, Any]]:
    if not isinstance(proc, dict) or not proc:
        return []
    try:
        import vigilancia_rama
        pubs = vigilancia_rama._recopilar_publicaciones_proceso(proc)
        return [p for p in pubs if isinstance(p, dict)]
    except Exception:
        return []


def _leer_terminos_ro(rad_digitos: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    vacio_sem = {
        "total": 0, "vencido": 0, "rojo": 0, "amarillo": 0, "verde": 0,
        "vence_hoy": 0, "alertas": 0, "peor_nivel": "", "peor_semaforo": None,
    }
    try:
        import terminos_rama
        data = terminos_rama.cargar_terminos()
    except Exception:
        return [], vacio_sem

    lista = (data.get("terminos") or data.get("items") or []) if isinstance(data, dict) else []
    filtrados = []
    for item in lista:
        if not isinstance(item, dict):
            continue
        if _digitos(item.get("radicado")) != rad_digitos:
            continue
        copia = dict(item)
        if copia.get("fecha_vencimiento"):
            try:
                terminos_rama.enriquecer_termino_semaforo(copia)
            except Exception:
                pass
        filtrados.append(copia)

    activos = [t for t in filtrados if t.get("estado", "activo") == "activo" and t.get("fecha_vencimiento")]
    try:
        import terminos_rama
        resumen_sem = terminos_rama.resumir_semaforos(activos)
    except Exception:
        resumen_sem = vacio_sem

    return filtrados, resumen_sem


def _leer_documentos_locales_ro(rad_digitos: str) -> list[dict[str, Any]]:
    try:
        carpeta = _carpeta_caso_segura(rad_digitos, crear=False)
    except ValueError:
        return []
    if not os.path.isdir(carpeta):
        return []

    archivos: list[dict[str, Any]] = []
    try:
        lista = casos.listar_archivos(rad_digitos)
    except Exception:
        lista = []

    for item in lista:
        if not isinstance(item, dict):
            continue
        ruta_ok = resolver_pdf_seguro(rad_digitos, item.get("ruta"))
        if not ruta_ok:
            continue
        nombre = str(item.get("nombre") or os.path.basename(ruta_ok))
        archivos.append({
            "nombre": nombre,
            "subcarpeta": str(item.get("subcarpeta") or ""),
            "ruta": ruta_ok,
            "es_pdf": nombre.lower().endswith(".pdf"),
            "fecha": str(item.get("fecha") or ""),
            "tam": int(item.get("tam") or 0),
        })
    return archivos


def _coincide_doc_local(doc: dict[str, Any], fecha_iso: str, titulo: str, detalle: str) -> bool:
    nombre_norm = _norm(doc.get("nombre") or "")
    if not nombre_norm:
        return False
    tit_norm = _norm(titulo)
    if tit_norm and len(tit_norm) >= 6 and (tit_norm in nombre_norm or nombre_norm in tit_norm):
        return True
    if fecha_iso and fecha_iso.replace("-", "") in re.sub(r"\D", "", str(doc.get("nombre") or "")):
        return True
    tokens_ref = {tok for tok in _norm(f"{titulo} {detalle}").split() if len(tok) >= 5}
    tokens_doc = {tok for tok in nombre_norm.split() if len(tok) >= 5}
    if tokens_ref and len(tokens_ref & tokens_doc) >= 2:
        return True
    return False


def _coincide_termino_nodo(termino: dict[str, Any], nodo: dict[str, Any]) -> bool:
    f_not = _fecha_iso(termino.get("fecha_notificacion") or "")
    f_nodo = _fecha_iso(nodo.get("fecha_iso") or "")
    if f_not and f_nodo and f_not == f_nodo:
        return True
    conc_norm = _norm(termino.get("concepto") or "")
    if not conc_norm:
        return False
    texto_nodo = _norm(f"{nodo.get('titulo', '')} {nodo.get('detalle', '')}")
    if conc_norm in texto_nodo:
        return True
    tokens_c = {t for t in conc_norm.split() if len(t) >= 5}
    tokens_n = {t for t in texto_nodo.split() if len(t) >= 5}
    return bool(tokens_c and len(tokens_c & tokens_n) >= 2)


def _deduplicar_actuaciones_cpnu(actuaciones: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normaliza fechas y fusiona actuaciones CPNU duplicadas (incluyendo copias sin fecha)."""
    preparadas: list[dict[str, Any]] = []
    for act in actuaciones:
        titulo = str(act.get("actuacion") or act.get("titulo") or "Actuación CPNU").strip()
        detalle = str(act.get("anotacion") or act.get("detalle") or "").strip()
        fecha_iso = _extraer_fecha_iso(
            act.get("fecha_actuacion"),
            act.get("fecha"),
            act.get("fechaActuacion"),
            detalle,
        )
        clave_act = str(act.get("clave_actuacion") or "").strip()
        titulo_norm = _norm(titulo)
        preparadas.append({
            "fecha_iso": fecha_iso,
            "titulo": titulo,
            "detalle": detalle,
            "clave_act": clave_act,
            "claves_act": [clave_act] if clave_act else [],
            "titulo_norm": titulo_norm,
            "titulos_norm_alt": {titulo_norm} if titulo_norm else set(),
            "con_documentos": bool(act.get("con_documentos")),
            "variantes_match": [(fecha_iso, titulo, detalle)],
            "absorbio_sin_fecha": not fecha_iso,
        })

    # Procesar primero entradas con fecha para anclar cada copia sin fecha a su nodo canónico.
    preparadas.sort(key=lambda r: 0 if r["fecha_iso"] else 1)

    fusionadas: list[dict[str, Any]] = []
    for rec in preparadas:
        destino = None
        for cand in fusionadas:
            if not (rec["titulo_norm"] and rec["titulo_norm"] == cand["titulo_norm"]):
                continue
            if rec["fecha_iso"] and cand["fecha_iso"]:
                if rec["fecha_iso"] != cand["fecha_iso"]:
                    continue
                if rec["clave_act"] and cand["clave_act"] and rec["clave_act"] != cand["clave_act"]:
                    continue
            destino = cand
            break

        if destino is None:
            fusionadas.append(rec)
            continue

        if not destino["fecha_iso"] and rec["fecha_iso"]:
            destino["fecha_iso"] = rec["fecha_iso"]
        if len(rec["detalle"]) > len(destino["detalle"]):
            destino["detalle"] = rec["detalle"]
        if not destino["clave_act"] and rec["clave_act"]:
            destino["clave_act"] = rec["clave_act"]
        for cl in rec["claves_act"]:
            if cl and cl not in destino["claves_act"]:
                destino["claves_act"].append(cl)
        destino["con_documentos"] = destino["con_documentos"] or rec["con_documentos"]
        destino["variantes_match"].extend(rec["variantes_match"])
        destino["titulos_norm_alt"].update(rec["titulos_norm_alt"])
        if not rec["fecha_iso"]:
            destino["absorbio_sin_fecha"] = True

    return fusionadas


def _deduplicar_publicaciones(publicaciones: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normaliza fechas y fusiona publicaciones duplicadas sin mezclar documentos distintos."""
    preparadas: list[dict[str, Any]] = []
    for pub in publicaciones:
        titulo = str(pub.get("titulo") or "Publicación procesal").strip()
        detalle = str(pub.get("detalle") or "").strip()
        fecha_iso = _extraer_fecha_iso(
            pub.get("fecha_iso"),
            pub.get("fecha"),
            detalle,
            titulo,
        )
        titulo_norm = _norm(titulo)
        pdf_norm = _extraer_nombre_pdf_norm(
            titulo,
            pub.get("archivo"),
            pub.get("nombre_archivo"),
            pub.get("referencia_archivo"),
            pub.get("url"),
            pub.get("enlace"),
        )
        fuente = str(pub.get("origen") or "Publicaciones Procesales").strip() or "Publicaciones Procesales"
        docs_raw = [d for d in (pub.get("documentos") or []) if isinstance(d, dict)]
        preparadas.append({
            "fecha_iso": fecha_iso,
            "titulo": titulo,
            "detalle": detalle,
            "fuente": fuente,
            "titulo_norm": titulo_norm,
            "titulos_norm_alt": {titulo_norm} if titulo_norm else set(),
            "pdf_norm": pdf_norm,
            "documentos_extra": docs_raw,
            "variantes_match": [(fecha_iso, titulo, detalle)],
            "absorbio_sin_fecha": not fecha_iso,
        })

    preparadas.sort(key=lambda r: 0 if r["fecha_iso"] else 1)

    fusionadas: list[dict[str, Any]] = []
    for rec in preparadas:
        destino = None
        for cand in fusionadas:
            mismo_titulo = bool(rec["titulo_norm"] and rec["titulo_norm"] == cand["titulo_norm"])
            mismo_pdf = bool(rec["pdf_norm"] and cand["pdf_norm"] and rec["pdf_norm"] == cand["pdf_norm"])
            if not (mismo_titulo or mismo_pdf):
                continue
            if rec["fecha_iso"] and cand["fecha_iso"] and rec["fecha_iso"] != cand["fecha_iso"]:
                continue
            destino = cand
            break

        if destino is None:
            fusionadas.append(rec)
            continue

        if not destino["fecha_iso"] and rec["fecha_iso"]:
            destino["fecha_iso"] = rec["fecha_iso"]
        if destino["titulo"] == "Publicación procesal" and rec["titulo"] != "Publicación procesal":
            destino["titulo"] = rec["titulo"]
        if len(rec["detalle"]) > len(destino["detalle"]):
            destino["detalle"] = rec["detalle"]
        if destino["fuente"] == "Publicaciones Procesales" and rec["fuente"] != "Publicaciones Procesales":
            destino["fuente"] = rec["fuente"]
        if not destino["pdf_norm"] and rec["pdf_norm"]:
            destino["pdf_norm"] = rec["pdf_norm"]
        destino["documentos_extra"].extend(rec["documentos_extra"])
        destino["variantes_match"].extend(rec["variantes_match"])
        destino["titulos_norm_alt"].update(rec["titulos_norm_alt"])
        if not rec["fecha_iso"]:
            destino["absorbio_sin_fecha"] = True

    return fusionadas


def _migrar_capa_usuario_ids_sin_fecha(
    nodos_oficiales: list[dict[str, Any]],
    titulos_alt_por_id: dict[str, set[str]],
    absorbio_sin_fecha_ids: set[str],
    notas_usuario: dict[str, str],
    etiquetas_usuario: dict[str, list[str]],
    posiciones: dict[str, dict[str, float]],
    enlaces: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Reasigna notas, etiquetas, enlaces y posiciones desde IDs antiguos sin fecha al nodo canónico."""
    ids_activos = {n["id"] for n in nodos_oficiales}
    candidatos = [n for n in nodos_oficiales if n.get("fecha_iso")]
    candidatos.sort(
        key=lambda n: (
            1 if n["id"] in absorbio_sin_fecha_ids else 0,
            n.get("fecha_iso") or "",
            n.get("id") or "",
        ),
        reverse=True,
    )

    mapa_migracion: dict[str, str] = {}
    for nodo in candidatos:
        nid = nodo["id"]
        tipo_norm = _norm(nodo.get("tipo")) or "evento"
        titulos_cand = set(titulos_alt_por_id.get(nid) or set())
        t_principal = _norm(nodo.get("titulo"))[:120] or "sin-titulo"
        titulos_cand.add(t_principal)
        for t_raw in titulos_cand:
            t_norm = t_raw[:120] or "sin-titulo"
            for old_id in (f"{tipo_norm}||{t_norm}", f"{tipo_norm}|sin-fecha|{t_norm}"):
                if old_id != nid and old_id not in ids_activos and old_id not in mapa_migracion:
                    mapa_migracion[old_id] = nid

    if not mapa_migracion:
        return enlaces

    for old_id, new_id in mapa_migracion.items():
        if old_id in notas_usuario:
            nota_vieja = notas_usuario.pop(old_id)
            if new_id not in notas_usuario:
                notas_usuario[new_id] = nota_vieja
            elif nota_vieja and nota_vieja not in notas_usuario[new_id]:
                notas_usuario[new_id] = f"{notas_usuario[new_id]}\n{nota_vieja}"

        if old_id in etiquetas_usuario:
            etiq_viejas = etiquetas_usuario.pop(old_id)
            actuales = list(etiquetas_usuario.get(new_id, []))
            vistos = {e.lower() for e in actuales}
            for e in etiq_viejas:
                if e.lower() not in vistos:
                    vistos.add(e.lower())
                    actuales.append(e)
            if actuales:
                etiquetas_usuario[new_id] = actuales

        if old_id in posiciones:
            pos_vieja = posiciones.pop(old_id)
            if new_id not in posiciones:
                posiciones[new_id] = pos_vieja

    enlaces_migrados: list[dict[str, Any]] = []
    vistos_enlaces: set[tuple[str, str, str]] = set()
    for item in enlaces:
        orig_old = item["origen"]
        dest_old = item["destino"]
        orig = mapa_migracion.get(orig_old, orig_old)
        dest = mapa_migracion.get(dest_old, dest_old)
        if not orig or not dest or orig == dest:
            continue
        etiq = item.get("etiqueta") or ""
        clave_e = (orig, dest, etiq.lower())
        if clave_e in vistos_enlaces:
            continue
        vistos_enlaces.add(clave_e)
        eid = item.get("id") or f"{orig}->{dest}"
        if eid == f"{orig_old}->{dest_old}":
            eid = f"{orig}->{dest}"
        enlaces_migrados.append({
            "id": eid,
            "origen": orig,
            "destino": dest,
            "etiqueta": etiq,
        })
    return enlaces_migrados


def _registrar_id_unico(base_id: str, usados: set[str]) -> str:
    if base_id not in usados:
        usados.add(base_id)
        return base_id
    n = 2
    while f"{base_id}#{n}" in usados:
        n += 1
    unico = f"{base_id}#{n}"
    usados.add(unico)
    return unico


def cargar_mapa_procesal(radicado: Any, ui_en_curso: bool = False) -> dict[str, Any]:
    """Construye el modelo completo del Mapa Procesal fusionando fuentes oficiales y capa de usuario."""
    rad = _digitos(radicado)
    advertencias: list[str] = []
    vig_activa = vigilancia_activa(ui_en_curso=ui_en_curso)

    if not rad:
        return {
            "ok": False,
            "error": "Radicado inválido.",
            "schema_version": SCHEMA_VERSION,
            "radicado": "",
            "proceso": {
                "radicado": "",
                "radicado_original": str(radicado or ""),
                "nombre": "",
                "despacho": "",
                "tipo_proceso": "",
                "proceso_privado_cpnu": False,
                "cpnu_nota": "",
                "ultima_consulta_cpnu": None,
            },
            "vigilancia_en_curso": vig_activa,
            "vista_preferida": _VISTA_DEFECTO,
            "nodos": [],
            "enlaces": [],
            "posiciones": {},
            "terminos": [],
            "documentos_locales": [],
            "resumen": {
                "total_nodos": 0,
                "actuaciones": 0,
                "estados": 0,
                "traslados": 0,
                "manuales": 0,
                "archivados": 0,
                "terminos_activos": 0,
                "documentos_locales": 0,
                "proceso_privado_cpnu": False,
                "cpnu_nota": "",
                "semaforo": {
                    "total": 0, "vencido": 0, "rojo": 0, "amarillo": 0, "verde": 0,
                    "vence_hoy": 0, "alertas": 0, "peor_nivel": "", "peor_semaforo": None,
                },
            },
            "actualizado_en": "",
            "advertencias": ["Radicado inválido."],
        }

    # 1) Capa mutable del usuario (fail-safe con respaldo ante corrupción)
    capa_usuario = _capa_usuario_defecto()
    try:
        ruta_usuario = ruta_mapa_procesal(rad, crear_carpeta=False)
        if os.path.exists(ruta_usuario):
            datos_crudos, lectura_ok = persistencia_json.leer_json_seguro(
                ruta_usuario,
                _capa_usuario_defecto,
                tipo_esperado=dict,
                respaldar_corrupto=True,
                usar_lock=False,
            )
            if not lectura_ok:
                advertencias.append("mapa_procesal.json corrupto respaldado; se cargó estructura limpia.")
            capa_usuario = _sanitizar_capa_usuario(datos_crudos)
    except Exception as exc:
        advertencias.append(f"No se pudo leer mapa_procesal.json ({type(exc).__name__}).")

    # 2) Fuentes oficiales (estrictamente solo lectura)
    proc = _leer_proceso_radicados_ro(rad)
    estado_cpnu, actuaciones_cpnu, adjuntos_cpnu = _leer_fuente_cpnu_ro(rad, proc)
    publicaciones = _leer_publicaciones_ro(proc)
    terminos, resumen_sem = _leer_terminos_ro(rad)
    docs_locales = _leer_documentos_locales_ro(rad)

    ult_cpnu = proc.get("ultima_actuacion_cpnu") if isinstance(proc.get("ultima_actuacion_cpnu"), dict) else {}
    proceso_privado_cpnu = (
        bool(proc.get("proceso_privado_cpnu"))
        or bool(ult_cpnu.get("proceso_privado"))
        or str(ult_cpnu.get("estado_consulta") or "").strip().lower() == "privado"
    )
    cpnu_nota = str(proc.get("cpnu_nota") or ult_cpnu.get("nota") or "").strip()

    notas_usuario = capa_usuario["notas_por_nodo"]
    etiquetas_usuario = capa_usuario["etiquetas_por_nodo"]
    posiciones = capa_usuario["posiciones"]
    enlaces_usuario = capa_usuario["enlaces"]

    nodos: list[dict[str, Any]] = []
    ids_usados: set[str] = set()
    titulos_alt_por_id: dict[str, set[str]] = {}
    absorbio_sin_fecha_ids: set[str] = set()

    # 2a) Actuaciones CPNU (normalizadas y deduplicadas)
    for act in _deduplicar_actuaciones_cpnu(actuaciones_cpnu):
        fecha_iso = act["fecha_iso"]
        titulo = act["titulo"]
        detalle = act["detalle"]
        clave_act = act["clave_act"]
        nid = _registrar_id_unico(_id_nodo_oficial("actuacion", fecha_iso, titulo), ids_usados)
        titulos_alt_por_id[nid] = set(act["titulos_norm_alt"])
        if act["absorbio_sin_fecha"]:
            absorbio_sin_fecha_ids.add(nid)

        docs_nodo: list[dict[str, Any]] = []
        rutas_doc_vistas: set[str] = set()

        for cl in act["claves_act"]:
            for adj in adjuntos_cpnu.get(cl, []):
                ruta_local = resolver_pdf_seguro(rad, adj.get("ruta_local"))
                clave_ruta = os.path.normcase(ruta_local) if ruta_local else ""
                if ruta_local and clave_ruta not in rutas_doc_vistas:
                    rutas_doc_vistas.add(clave_ruta)
                    docs_nodo.append({
                        "nombre": str(adj.get("nombre") or os.path.basename(ruta_local)),
                        "ruta": ruta_local,
                        "origen": "cpnu_adjunto",
                        "es_pdf": ruta_local.lower().endswith(".pdf"),
                    })

        for dl in docs_locales:
            clave_ruta = os.path.normcase(dl["ruta"])
            if clave_ruta in rutas_doc_vistas:
                continue
            if any(_coincide_doc_local(dl, f_v, t_v, d_v) for f_v, t_v, d_v in act["variantes_match"]):
                rutas_doc_vistas.add(clave_ruta)
                docs_nodo.append({
                    "nombre": dl["nombre"],
                    "ruta": dl["ruta"],
                    "origen": "carpeta_caso",
                    "subcarpeta": dl["subcarpeta"],
                    "es_pdf": dl["es_pdf"],
                })

        nodos.append({
            "id": nid,
            "tipo": "actuacion",
            "origen": "cpnu",
            "oficial": True,
            "archivado": False,
            "manual": False,
            "fecha_iso": fecha_iso,
            "titulo": titulo,
            "detalle": detalle,
            "fuente": "CPNU",
            "clave_actuacion": clave_act,
            "con_documentos": bool(act["con_documentos"] or docs_nodo),
            "documentos": docs_nodo,
            "terminos": [],
            "nota": "",
            "etiquetas": [],
            "posicion": None,
        })

    # 2b) Publicaciones procesales (Estados y Traslados normalizados y deduplicados)
    for pub in _deduplicar_publicaciones(publicaciones):
        fecha_iso = pub["fecha_iso"]
        titulo = pub["titulo"]
        detalle = pub["detalle"]
        tipo_pub = _clasificar_publicacion(titulo, detalle)
        nid = _registrar_id_unico(_id_nodo_oficial(tipo_pub, fecha_iso, titulo), ids_usados)
        titulos_alt_por_id[nid] = set(pub["titulos_norm_alt"])
        if pub["absorbio_sin_fecha"]:
            absorbio_sin_fecha_ids.add(nid)

        docs_nodo = []
        rutas_doc_vistas = set()

        for doc_ext in pub["documentos_extra"]:
            ruta_local = resolver_pdf_seguro(rad, doc_ext.get("ruta") or doc_ext.get("ruta_local"))
            if not ruta_local:
                continue
            clave_ruta = os.path.normcase(ruta_local)
            if clave_ruta in rutas_doc_vistas:
                continue
            rutas_doc_vistas.add(clave_ruta)
            docs_nodo.append({
                "nombre": str(doc_ext.get("nombre") or os.path.basename(ruta_local)),
                "ruta": ruta_local,
                "origen": str(doc_ext.get("origen") or "publicaciones"),
                "es_pdf": ruta_local.lower().endswith(".pdf"),
            })

        for dl in docs_locales:
            clave_ruta = os.path.normcase(dl["ruta"])
            if clave_ruta in rutas_doc_vistas:
                continue
            if any(_coincide_doc_local(dl, f_v, t_v, d_v) for f_v, t_v, d_v in pub["variantes_match"]):
                rutas_doc_vistas.add(clave_ruta)
                docs_nodo.append({
                    "nombre": dl["nombre"],
                    "ruta": dl["ruta"],
                    "origen": "carpeta_caso",
                    "subcarpeta": dl["subcarpeta"],
                    "es_pdf": dl["es_pdf"],
                })

        nodos.append({
            "id": nid,
            "tipo": tipo_pub,
            "origen": "publicaciones",
            "oficial": True,
            "archivado": False,
            "manual": False,
            "fecha_iso": fecha_iso,
            "titulo": titulo,
            "detalle": detalle,
            "fuente": pub["fuente"],
            "referencia_archivo": titulo if "." in titulo else "",
            "con_documentos": bool(docs_nodo),
            "documentos": docs_nodo,
            "terminos": [],
            "nota": "",
            "etiquetas": [],
            "posicion": None,
        })

    # Reasignar notas/etiquetas/posiciones/enlaces guardados bajo IDs antiguos sin fecha
    enlaces_usuario = _migrar_capa_usuario_ids_sin_fecha(
        nodos,
        titulos_alt_por_id,
        absorbio_sin_fecha_ids,
        notas_usuario,
        etiquetas_usuario,
        posiciones,
        enlaces_usuario,
    )
    for nodo in nodos:
        nid = nodo["id"]
        nodo["nota"] = notas_usuario.get(nid, "")
        nodo["etiquetas"] = list(etiquetas_usuario.get(nid, []))
        nodo["posicion"] = posiciones.get(nid)

    # 2c) Vincular términos a nodos oficiales
    for term in terminos:
        vinculado = False
        for nodo in nodos:
            if _coincide_termino_nodo(term, nodo):
                nodo["terminos"].append({
                    "id": str(term.get("id") or ""),
                    "concepto": str(term.get("concepto") or ""),
                    "fecha_notificacion": _fecha_iso(term.get("fecha_notificacion") or ""),
                    "fecha_vencimiento": _fecha_iso(term.get("fecha_vencimiento") or ""),
                    "dias_habiles": term.get("dias_habiles"),
                    "dias_restantes": term.get("dias_restantes"),
                    "estado": str(term.get("estado") or "activo"),
                    "semaforo": str(term.get("semaforo") or ""),
                    "etiqueta_semaforo": str(term.get("etiqueta_semaforo") or ""),
                })
                if not vinculado:
                    term["nodo_id"] = nodo["id"]
                    vinculado = True

    # 2d) Nodos manuales del usuario
    for nm in capa_usuario["nodos_manuales"]:
        nid = nm["id"]
        if nid in ids_usados:
            nid = _registrar_id_unico(nid, ids_usados)
        else:
            ids_usados.add(nid)
        etiquetas_m = list(etiquetas_usuario.get(nid, nm.get("etiquetas") or []))
        nota_m = notas_usuario.get(nid, nm.get("nota") or "")
        nodos.append({
            "id": nid,
            "tipo": nm.get("tipo") or "manual",
            "origen": "manual",
            "oficial": False,
            "archivado": False,
            "manual": True,
            "fecha_iso": nm.get("fecha_iso") or "",
            "titulo": nm.get("titulo") or "Nota manual",
            "detalle": nm.get("detalle") or "",
            "fuente": "Usuario",
            "con_documentos": False,
            "documentos": [],
            "terminos": [],
            "nota": nota_m,
            "etiquetas": etiquetas_m,
            "posicion": posiciones.get(nid),
        })

    # 2e) Preservar notas/etiquetas huérfanas como nodos archivados (nunca perder notas)
    claves_anotadas = set(notas_usuario.keys()) | set(etiquetas_usuario.keys())
    for nid in sorted(claves_anotadas):
        if nid in ids_usados:
            continue
        ids_usados.add(nid)
        partes = nid.split("|", 2)
        fecha_arch = _fecha_iso(partes[1]) if len(partes) >= 2 else ""
        titulo_arch = partes[2] if len(partes) == 3 and partes[2] else nid
        nodos.append({
            "id": nid,
            "tipo": "archivado",
            "origen": "archivado",
            "oficial": False,
            "archivado": True,
            "manual": False,
            "fecha_iso": fecha_arch,
            "titulo": f"[Archivado] {titulo_arch}",
            "detalle": "Actuación no presente en caché actual; nota de usuario preservada.",
            "fuente": "Archivo local",
            "con_documentos": False,
            "documentos": [],
            "terminos": [],
            "nota": notas_usuario.get(nid, ""),
            "etiquetas": list(etiquetas_usuario.get(nid, [])),
            "posicion": posiciones.get(nid),
        })

    # Orden cronológico descendente estable
    nodos.sort(key=lambda n: (n.get("fecha_iso") or "", n.get("id") or ""), reverse=True)

    conteos = {
        "actuaciones": sum(1 for n in nodos if n["tipo"] == "actuacion"),
        "estados": sum(1 for n in nodos if n["tipo"] == "estado"),
        "traslados": sum(1 for n in nodos if n["tipo"] == "traslado"),
        "manuales": sum(1 for n in nodos if n["manual"]),
        "archivados": sum(1 for n in nodos if n["archivado"]),
    }
    terminos_activos = sum(1 for t in terminos if t.get("estado", "activo") == "activo")

    return {
        "ok": True,
        "schema_version": SCHEMA_VERSION,
        "radicado": rad,
        "proceso": {
            "radicado": rad,
            "radicado_original": str(proc.get("radicado") or radicado or ""),
            "nombre": str(proc.get("nombre") or ""),
            "despacho": str(proc.get("despacho") or (estado_cpnu or {}).get("despacho") or ""),
            "tipo_proceso": str(proc.get("tipo_proceso") or proc.get("formato") or ""),
            "proceso_privado_cpnu": proceso_privado_cpnu,
            "cpnu_nota": cpnu_nota,
            "ultima_consulta_cpnu": (estado_cpnu or {}).get("ultima_consulta_ts"),
        },
        "vigilancia_en_curso": vig_activa,
        "vista_preferida": capa_usuario["vista_preferida"],
        "nodos": nodos,
        "enlaces": enlaces_usuario,
        "posiciones": posiciones,
        "terminos": terminos,
        "documentos_locales": docs_locales,
        "resumen": {
            "total_nodos": len(nodos),
            **conteos,
            "terminos_activos": terminos_activos,
            "documentos_locales": len(docs_locales),
            "proceso_privado_cpnu": proceso_privado_cpnu,
            "cpnu_nota": cpnu_nota,
            "semaforo": resumen_sem,
        },
        "actualizado_en": capa_usuario["actualizado_en"],
        "advertencias": advertencias,
    }


def guardar_mapa_procesal(radicado: Any, datos_usuario: Any) -> dict[str, Any]:
    """Persiste únicamente la capa mutable del usuario en `<carpeta_caso>/mapa_procesal.json`."""
    rad = _digitos(radicado)
    if not rad:
        return {"ok": False, "guardado_en": "", "error": "Radicado inválido."}
    try:
        ruta = ruta_mapa_procesal(rad, crear_carpeta=True)
        limpio = _sanitizar_capa_usuario(datos_usuario)
        ahora = _ahora_iso()
        limpio["schema_version"] = SCHEMA_VERSION
        limpio["actualizado_en"] = ahora
        payload = {k: limpio[k] for k in _CLAVES_USUARIO}
        persistencia_json.escribir_json_atomico(
            ruta,
            payload,
            usar_lock=True,
            indent=2,
            ensure_ascii=False,
        )
        return {"ok": True, "guardado_en": ahora, "error": ""}
    except Exception as exc:
        return {"ok": False, "guardado_en": "", "error": f"{type(exc).__name__}: {exc}"}


def refrescar_radicado_puntual(radicado: Any, ui_en_curso: bool = False) -> dict[str, Any]:
    """Refresca un único radicado vía CPNU incremental sin interferir con la vigilancia global."""
    rad = _digitos(radicado)
    if not rad:
        return {
            "ok": False,
            "estado": "error",
            "vigilancia_en_curso": False,
            "radicado": "",
            "error": "Radicado inválido.",
            "mapa": None,
        }

    if vigilancia_activa(ui_en_curso=ui_en_curso):
        return {
            "ok": True,
            "estado": "en_cola_vigilancia",
            "vigilancia_en_curso": True,
            "radicado": rad,
        }

    res_cpnu: dict[str, Any] = {}
    error_cpnu = ""
    try:
        import cpnu_cache
        res_cpnu = cpnu_cache.consultar_cpnu_incremental(rad, ttl_segundos=0) or {}
        if not res_cpnu.get("ok"):
            error_cpnu = str(res_cpnu.get("error") or res_cpnu.get("nota") or "")
    except Exception as exc:
        error_cpnu = f"{type(exc).__name__}: {exc}"

    mapa = cargar_mapa_procesal(rad, ui_en_curso=False)
    return {
        "ok": bool(res_cpnu.get("ok")) or bool(mapa.get("ok")),
        "estado": "actualizado" if not error_cpnu else "parcial",
        "vigilancia_en_curso": False,
        "radicado": rad,
        "nuevas": len(res_cpnu.get("nuevas") or []) if isinstance(res_cpnu, dict) else 0,
        "proceso_privado_cpnu": bool(
            (isinstance(res_cpnu, dict) and res_cpnu.get("proceso_privado"))
            or mapa.get("proceso", {}).get("proceso_privado_cpnu")
        ),
        "error": error_cpnu,
        "mapa": mapa,
    }
