import bitacora_ejecucion
import calendario_judicial
import degradacion_servicios
import descarga_providencias_capas
import plataforma
import radicado_flexible
import resiliencia
import terminos_rama
import base64, json, os, re, sys, tempfile, time, unicodedata, urllib.parse
from datetime import datetime, timedelta

if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PySide6.QtWidgets import QApplication
import shiboken6

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_JSON = os.path.join(BASE, "radicados.json")
CARPETA_DESCARGAS = plataforma.carpeta_asistente("Descargas_Rama")
_CARPETA_DESCARGAS_DEFAULT = CARPETA_DESCARGAS
RUTA_LOG = plataforma.tmp("descargar_rama.log")
URL_INICIO = "https://publicacionesprocesales.ramajudicial.gov.co/web/publicaciones-procesales/inicio"
PRESUPUESTO_GLOBAL_SEGUNDOS = 85.0
MARGEN_VENTANA_ADICIONAL_SEGUNDOS = 20.0
MAX_TARJETAS_CANDIDATAS = 5
MAX_TARJETAS_TOTAL_SESION = 5
MAX_PAGINAS_DT_DETALLE = 6
MAX_REINTENTOS_TABLA_VACIA = 2
_RE_NUM_ESTADO = re.compile(
    r"\bESTADOS?[\s._-]*(?:N(?:O\.?|RO\.?|\.?[°º]\.?|\.)?\s*|#\s*)?0*(\d{1,4})\b",
    re.I,
)
_PATRON_RAD_23_FLEX = re.compile(r"(?<!\d)(?:\d[\s._\-\u00a0]{0,2}){22}\d(?!\d)")
_CAPAS_CONTEXTO = []
_DEADLINE_GLOBAL_CONTEXTO = None
MENSAJE_ESTADOS_NO_LEIDOS = (
    "No pude leer los estados de ese despacho; no significa que no existan. Ábrelos manualmente."
)

DEPTOS = {k: v.upper() for k, v in radicado_flexible.DEPTOS_COLOMBIA.items()}
MUNICIPIOS = {k: v.upper() for k, v in radicado_flexible.MUNICIPIOS_COLOMBIA.items()}
ENTIDADES = {k: v.upper() for k, v in radicado_flexible.ENTIDADES_JUDICIALES.items()}
ESPECIALIDADES = {k: v.upper() for k, v in radicado_flexible.ESPECIALIDADES_JUDICIALES.items() if v != "general"}
MESES_LARGO = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9,
    "octubre": 10, "noviembre": 11, "diciembre": 12,
}

def _en_modo_aislado():
    """Retorna True si GEMMA_MODO_AISLADO=1 o GEMMA_DOCS_DIR apunta fuera de la carpeta Casos local."""
    if str(os.environ.get("GEMMA_MODO_AISLADO", "")).strip() == "1":
        return True
    docs_dir = str(os.environ.get("GEMMA_DOCS_DIR", "")).strip()
    if not docs_dir:
        return False
    try:
        docs_real = os.path.normcase(os.path.realpath(os.path.expanduser(docs_dir)))
        casos_real = os.path.normcase(os.path.realpath(os.path.join(BASE, "Casos")))
        if docs_real == casos_real or docs_real.startswith(casos_real + os.sep):
            return False
        return True
    except OSError:
        return True


def _carpeta_descargas_activa():
    """Retorna la carpeta de descargas respetando monkeypatches y GEMMA_DOCS_DIR dinámico."""
    if CARPETA_DESCARGAS != _CARPETA_DESCARGAS_DEFAULT:
        return CARPETA_DESCARGAS
    docs_dir = str(os.environ.get("GEMMA_DOCS_DIR", "")).strip()
    if docs_dir:
        return os.path.join(os.path.expanduser(docs_dir), "Descargas_Rama")
    return CARPETA_DESCARGAS


def _limpiar_checkpoint_seguro(operacion_id):
    if _en_modo_aislado():
        return None
    return degradacion_servicios.limpiar_checkpoint(operacion_id)


def _guardar_checkpoint_seguro(*args, **kwargs):
    if _en_modo_aislado():
        return {"ok": False, "aislado": True}
    return degradacion_servicios.guardar_checkpoint(*args, **kwargs)


def log(msg, nivel="INFO"):
    if _en_modo_aislado():
        docs_dir = str(os.environ.get("GEMMA_DOCS_DIR", "")).strip()
        if not docs_dir:
            return
        limpio = bitacora_ejecucion.sanitizar_texto(msg)
        niv = bitacora_ejecucion.normalizar_nivel(nivel)
        try:
            dest_tmp = os.path.join(os.path.expanduser(docs_dir), "descargar_rama.log")
            os.makedirs(os.path.dirname(dest_tmp) or ".", exist_ok=True)
            with open(dest_tmp, "a", encoding="utf-8") as f_out:
                f_out.write(f"[{datetime.now().strftime('%H:%M:%S')}] [{niv}] {limpio}\n")
        except Exception:
            pass
        return
    limpio = bitacora_ejecucion.sanitizar_texto(msg)
    niv = bitacora_ejecucion.normalizar_nivel(nivel)
    try:
        with bitacora_ejecucion.bloqueo_bitacora(RUTA_LOG) as dest:
            prev = b""
            if os.path.isfile(dest):
                with open(dest, "rb") as f_in:
                    prev = f_in.read()
            linea = f"[{datetime.now().strftime('%H:%M:%S')}] [{niv}] {limpio}\n".encode("utf-8")
            if prev and (len(prev) + len(linea) > 512 * 1024):
                bitacora_ejecucion._rotar_bajo_bloqueo(dest, 2)
                prev = b""
            bitacora_ejecucion.escribir_bytes_atomico(dest, prev + linea)
    except Exception:
        pass
    try:
        bitacora_ejecucion.registrar(niv, "descargar_rama", limpio, evento="descarga_auto")
    except Exception:
        pass

def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").upper())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()

def _slug(txt):
    s = re.sub(r"[^a-zA-Z0-9._-]+", "_", _norm(txt).lower()).strip("_")
    return s[:95] or "auto_rama"

def extraer_fecha_consulta(texto):
    t = _norm(texto).lower()
    m = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", t)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](20\d{2})\b", t)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return f"{y:04d}-{mo:02d}-{d:02d}"
    m = re.search(r"\b(\d{1,2})\s+de\s+([a-z]+)(?:\s+(?:de|del)\s+(20\d{2}))?\b", t)
    if m and m.group(2) in MESES_LARGO:
        d, mo = int(m.group(1)), MESES_LARGO[m.group(2)]
        y = int(m.group(3)) if m.group(3) else datetime.now().year
        return f"{y:04d}-{mo:02d}-{d:02d}"
    return ""

def derivar_filtros(proc):
    rad_raw = str(proc.get("radicado", "")).strip()
    info_rad = radicado_flexible.analizar_radicado(rad_raw)
    rad = info_rad.get("digitos", "") if info_rad else re.sub(r"\D", "", rad_raw)
    desp = _norm(proc.get("despacho", ""))
    if len(rad) == 23:
        cod_despacho = rad[:12]
        anio = rad[12:16]
        consecutivo = rad[16:21]
        depto = DEPTOS.get(rad[:2], "")
        muni = MUNICIPIOS.get(rad[:5], "") or (desp.split(" DE ")[-1].strip() if " DE " in desp else "")
        entidad = ENTIDADES.get(rad[5:7], "")
        esp = ESPECIALIDADES.get(rad[7:9], "")
    elif info_rad and info_rad.get("tipo") == "spoa_21":
        cod_despacho = ""
        anio = info_rad["anio"]
        consecutivo = info_rad["consecutivo"]
        depto = DEPTOS.get(rad[:2], "")
        muni = MUNICIPIOS.get(rad[:5], "")
        entidad = ENTIDADES.get(rad[5:7], "")
        esp = "PENAL"
    else:
        cod_despacho = ""
        anio = (info_rad or {}).get("anio", "")
        consecutivo = (info_rad or {}).get("consecutivo", "")
        depto = next((v for v in DEPTOS.values() if _norm(v) in desp), "")
        muni = next((v for v in MUNICIPIOS.values() if _norm(v) in desp), "")
        if not muni and " DE " in desp:
            muni = desp.split(" DE ")[-1].strip()
        entidad = next((v for v in ENTIDADES.values() if _norm(v) in desp), "")
        esp = "CONSTITUCIONAL" if (info_rad and info_rad.get("tipo") == "constitucional") else ""
    if not entidad:
        for pat_ent, lbl_ent in (
            ("PEQUENAS CAUSAS", "JUZGADO DE PEQUENAS CAUSAS"),
            ("EJECUCION DE PENAS", "JUZGADO DE EJECUCION DE PENAS"),
            ("EJECUCION", "JUZGADO DE EJECUCION CIVIL"),
            ("RESTITUCION DE TIERRAS", "JUZGADO DE RESTITUCION DE TIERRAS"),
            ("TRIBUNAL ADMINISTRATIVO", "TRIBUNAL ADMINISTRATIVO"),
            ("TRIBUNAL SUPERIOR", "TRIBUNAL SUPERIOR"),
            ("CONSEJO DE ESTADO", "CONSEJO DE ESTADO"),
            ("CORTE SUPREMA", "CORTE SUPREMA DE JUSTICIA"),
            ("CORTE CONSTITUCIONAL", "CORTE CONSTITUCIONAL"),
            ("DISCIPLINA JUDICIAL", "COMISION NACIONAL DE DISCIPLINA JUDICIAL"),
            ("ADMINISTRATIVO", "JUZGADO ADMINISTRATIVO"),
            ("MUNICIPAL", "JUZGADO MUNICIPAL"),
            ("CIRCUITO", "JUZGADO DE CIRCUITO"),
        ):
            if pat_ent in desp:
                entidad = lbl_ent
                break
    if not esp:
        for cat in radicado_flexible.CATEGORIAS_DESPACHO:
            if _norm(cat) in desp:
                esp = _norm(cat)
                break
    return {
        "radicado": (info_rad["normalizado"] if info_rad else rad_raw),
        "tipo_radicado": (info_rad["tipo"] if info_rad else "desconocido"),
        "cod_despacho": cod_despacho,
        "anio": anio,
        "consecutivo": consecutivo,
        "consecutivo_sin_ceros": consecutivo.lstrip("0") or "0" if consecutivo else "",
        "depto": depto, "muni": muni, "entidad": entidad, "esp": esp, "despacho_texto": desp,
    }

def seleccionar_proceso(consulta):
    if not os.path.exists(RUTA_JSON):
        return None, "No existe radicados.json."
    datos = json.load(open(RUTA_JSON, encoding="utf-8"))
    procesos = datos.get("procesos", [])
    t = _norm(consulta)
    m_rad = re.search(r"\b(\d{23})\b", t)
    if m_rad:
        p = next((x for x in procesos if x.get("radicado") == m_rad.group(1)), None)
        if p:
            return p, ""
    mejor, pts_max = None, 0
    for p in procesos:
        nom = _norm(p.get("nombre", ""))
        tokens = [w for w in nom.split() if len(w) >= 3]
        pts = sum(2 for w in tokens if w in t) + (5 if nom and nom in t else 0)
        if pts > pts_max:
            pts_max, mejor = pts, p
    return (mejor, "") if mejor else (None, "No identifiqué a cuál cliente o radicado corresponde la solicitud.")

def _validar_encabezado_pdf(datos, tam_total=None):
    """Valida encabezado %PDF- en los primeros 1024 bytes (acepta BOM UTF-8) y rechaza HTML de error."""
    if not isinstance(datos, (bytes, bytearray)):
        return False, "Archivo vacío o inválido."
    tam = len(datos) if tam_total is None else int(tam_total)
    if tam <= 500:
        return False, "Archivo vacío o demasiado pequeño para ser un PDF válido."
    inicio = bytes(datos)
    if inicio.startswith(b"\xef\xbb\xbf"):
        inicio = inicio[3:]
    inicio = inicio.lstrip()
    pref_low = inicio[:256].lower()
    if (
        pref_low.startswith(b"<!doctype html")
        or pref_low.startswith(b"<html")
        or pref_low.startswith(b"<head")
        or pref_low.startswith(b"<body")
        or b"<html" in pref_low
        or b"<!doctype html" in pref_low
    ):
        return False, "El portal devolvió una página HTML de error en lugar de un PDF."
    if b"%PDF-" in inicio[:1024]:
        return True, ""
    return False, "El archivo descargado no tiene encabezado PDF válido (%PDF-)."


def validar_bytes_pdf(raw):
    """Valida que los bytes descargados correspondan a un PDF real."""
    return _validar_encabezado_pdf(raw)


def validar_archivo_pdf(ruta_archivo):
    """Valida un archivo en disco comprobando tamaño y encabezado %PDF-."""
    if not ruta_archivo or not os.path.isfile(ruta_archivo):
        return False, "El archivo PDF no existe en disco."
    try:
        tam = os.path.getsize(ruta_archivo)
        if tam <= 500:
            return False, "Archivo vacío o demasiado pequeño para ser un PDF válido."
        with open(ruta_archivo, "rb") as f:
            head = f.read(4096)
    except OSError as exc:
        return False, f"No se pudo leer el archivo descargado: {exc}"
    return _validar_encabezado_pdf(head, tam_total=tam)


FETCH_TIMEOUT_MS = 45000


def _construir_js_fetch(url_doc, timeout_ms=FETCH_TIMEOUT_MS):
    ms = max(1000, int(timeout_ms or FETCH_TIMEOUT_MS))
    return (
        "(async function(u,ms){"
        "const ctrl=new AbortController();"
        "const t=setTimeout(()=>ctrl.abort(),ms);"
        "try{"
        "const r=await fetch(u,{credentials:'include',signal:ctrl.signal});"
        "if(!r.ok)return 'ERR:'+r.status;"
        "const b=new Uint8Array(await r.arrayBuffer());"
        "let s='';"
        "for(let i=0;i<b.byteLength;i+=8192)s+=String.fromCharCode.apply(null,b.subarray(i,i+8192));"
        "return 'B64:'+btoa(s);"
        "}catch(e){"
        "return (e&&e.name==='AbortError')?'ERR:TIMEOUT':'ERR:'+e;"
        "}finally{clearTimeout(t);}"
        "})(" + json.dumps(url_doc) + "," + str(ms) + ")"
    )


def guardar_pdf_atomico(ruta_dest, raw_bytes):
    """Valida bytes PDF, escribe en temporal del mismo directorio y reemplaza atómicamente."""
    valido_pdf, motivo_pdf = validar_bytes_pdf(raw_bytes)
    if not valido_pdf:
        return False, motivo_pdf
    ruta_abs = os.path.abspath(ruta_dest)
    dir_dest = os.path.dirname(ruta_abs) or "."
    os.makedirs(dir_dest, exist_ok=True)
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix=".dl_", suffix=".tmp", dir=dir_dest)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw_bytes)
                f.flush()
                os.fsync(f.fileno())
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        valido_arch, motivo_arch = validar_archivo_pdf(tmp_path)
        if not valido_arch:
            return False, motivo_arch
        plataforma.reemplazar_atomico(tmp_path, ruta_abs)
        tmp_path = None
        return True, ""
    except OSError as exc:
        return False, f"Error escribiendo PDF temporal: {exc}"
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def promover_tmp_pdf_atomico(tmp_path, ruta_dest):
    """Valida un archivo temporal descargado y lo promueve atómicamente a ruta_dest."""
    if not tmp_path:
        return False, "No existe archivo temporal descargado."
    ruta_abs = os.path.abspath(ruta_dest)
    try:
        valido_pdf, motivo_pdf = validar_archivo_pdf(tmp_path)
        if not valido_pdf:
            return False, motivo_pdf
        os.makedirs(os.path.dirname(ruta_abs) or ".", exist_ok=True)
        plataforma.reemplazar_atomico(tmp_path, ruta_abs)
        tmp_path = None
        return True, ""
    except OSError as exc:
        return False, f"Error promoviendo PDF temporal: {exc}"
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def guardar_archivo_atomico(ruta_dest, raw_bytes, nombre_sugerido="", solo_pdf=False):
    """Valida bytes con Capa 4 (PDF estricto o multi-formato controlado) y guarda atómicamente."""
    ruta_abs = os.path.abspath(str(ruta_dest or "").strip())
    dir_dest = os.path.dirname(ruta_abs) or "."
    base_dest = os.path.basename(ruta_abs)
    try:
        ruta_conf = descarga_providencias_capas.confinar_ruta_destino(dir_dest, base_dest)
    except ValueError as exc:
        return False, str(exc), ""

    nom_eval = str(nombre_sugerido or base_dest).strip()
    val = descarga_providencias_capas.validar_archivo_descargado(raw_bytes, nombre_sugerido=nom_eval)
    if not val.get("valido"):
        return False, str(val.get("motivo") or "archivo_invalido"), ""
    fmt = str(val.get("formato") or "")
    if solo_pdf and fmt != "pdf":
        return False, "El archivo descargado no tiene encabezado PDF válido (%PDF-).", ""

    os.makedirs(os.path.dirname(ruta_conf) or ".", exist_ok=True)
    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix=".dl_", suffix=".tmp", dir=os.path.dirname(ruta_conf) or ".")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw_bytes)
                f.flush()
                os.fsync(f.fileno())
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        val_disco = descarga_providencias_capas.validar_archivo_descargado(tmp_path, nombre_sugerido=nom_eval)
        if not val_disco.get("valido") or (solo_pdf and val_disco.get("formato") != "pdf"):
            return False, str(val_disco.get("motivo") or "archivo_invalido"), ""
        plataforma.reemplazar_atomico(tmp_path, ruta_conf)
        tmp_path = None
        return True, "", str(val_disco.get("formato") or fmt)
    except OSError as exc:
        return False, f"Error escribiendo archivo temporal: {exc}", ""
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def promover_tmp_archivo_atomico(tmp_path, ruta_dest, nombre_sugerido="", solo_pdf=False):
    """Valida archivo temporal con Capa 4 y lo promueve atómicamente a ruta_dest confinada."""
    if not tmp_path:
        return False, "No existe archivo temporal descargado.", ""
    ruta_abs = os.path.abspath(str(ruta_dest or "").strip())
    dir_dest = os.path.dirname(ruta_abs) or "."
    base_dest = os.path.basename(ruta_abs)
    try:
        ruta_conf = descarga_providencias_capas.confinar_ruta_destino(dir_dest, base_dest)
    except ValueError as exc:
        return False, str(exc), ""

    nom_eval = str(nombre_sugerido or base_dest).strip()
    try:
        val = descarga_providencias_capas.validar_archivo_descargado(tmp_path, nombre_sugerido=nom_eval)
        if not val.get("valido"):
            return False, str(val.get("motivo") or "archivo_invalido"), ""
        fmt = str(val.get("formato") or "")
        if solo_pdf and fmt != "pdf":
            return False, "El archivo descargado no tiene encabezado PDF válido (%PDF-).", ""
        os.makedirs(os.path.dirname(ruta_conf) or ".", exist_ok=True)
        plataforma.reemplazar_atomico(tmp_path, ruta_conf)
        tmp_path = None
        return True, "", fmt
    except OSError as exc:
        return False, f"Error promoviendo archivo temporal: {exc}", ""
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _construir_nombre_destino(proc, fecha_obj, nombre_doc, carpeta_destino=None, formato=""):
    """Construye y confina el nombre destino preservando extensión permitida."""
    carpeta = carpeta_destino or _carpeta_descargas_activa()
    fecha_tag = fecha_obj or "sin_fecha"
    nom_base = str(nombre_doc or "auto_rama.pdf").strip()
    stem, ext = os.path.splitext(nom_base)
    ext_low = ext.lower()
    if ext_low not in (".pdf", ".docx", ".xlsx", ".zip", ".eml"):
        fmt_low = str(formato or "").strip().lower().lstrip(".")
        ext_low = f".{fmt_low}" if f".{fmt_low}" in (".pdf", ".docx", ".xlsx", ".zip", ".eml") else ".pdf"
        stem = nom_base
    nombre_final = f"{_slug((proc or {}).get('nombre', 'proceso'))}_{fecha_tag}_{_slug(stem)}{ext_low}"
    return descarga_providencias_capas.confinar_ruta_destino(carpeta, nombre_final)


def _construir_resultado_exito(
    proc,
    rad,
    fecha_obj,
    ruta_final,
    nombre_doc,
    anotacion="",
    fila="",
    modo="incognito",
    capa_resuelta="capa_c_portal",
    capas_intentadas=None,
    formato="pdf",
    tarjetas_inspeccionadas=0,
    nav_search=0,
):
    """Construye el payload estándar de éxito preservando 100% la fachada CLI JSON."""
    aislado = _en_modo_aislado()
    fmt = str(formato or "").lower() or (os.path.splitext(str(ruta_final))[1].lstrip(".").lower() or "pdf")
    if fmt == "pdf":
        contenido = leer_pdf_completo(ruta_final)
        if aislado:
            terms = []
        else:
            terms = terminos_rama.registrar_desde_pdf(
                (proc or {}).get("nombre", ""),
                rad,
                (proc or {}).get("despacho", ""),
                fecha_obj,
                contenido,
                nombre_doc,
            )
    else:
        contenido = ""
        terms = []
    if aislado:
        info_prob = {"registro_probatorio": None, "carpeta_probatoria": None, "alertas_terminos": []}
    else:
        info_prob = registrar_descarga_probatoria(
            rad,
            ruta_final,
            nombre_doc=nombre_doc,
            fecha_publicacion=fecha_obj,
            descripcion=anotacion or str(fila or "")[:200],
        )
    _limpiar_checkpoint_seguro(f"descargar_rama:{rad}")
    return {
        "terminos_detectados_y_calculados": terms,
        "ok": True,
        "modo": modo,
        "capa_resuelta": capa_resuelta,
        "capas_intentadas": list(capas_intentadas or []),
        "formato_documento": fmt,
        "tarjetas_inspeccionadas": int(tarjetas_inspeccionadas or 0),
        "nav_search": int(nav_search or 0),
        "proceso": (proc or {}).get("nombre"),
        "radicado": rad,
        "despacho": (proc or {}).get("despacho"),
        "fecha_publicacion": fecha_obj,
        "anotacion_en_estado": anotacion or "No especificada",
        "fila_en_estado": fila,
        "documento_descargado": nombre_doc,
        "archivo_guardado": ruta_final,
        "registro_probatorio": info_prob.get("registro_probatorio"),
        "carpeta_probatoria": info_prob.get("carpeta_probatoria"),
        "alertas_terminos": info_prob.get("alertas_terminos") or [],
        "contenido_completo_pdf": contenido[:9000],
    }


def leer_pdf_completo(ruta_pdf):
    import ocr_pdf_rama
    return ocr_pdf_rama.leer_texto_pdf(ruta_pdf)

def extraer_pista_desde_estado(texto_estado, radicado, nombre_cliente):
    import radicado_flexible as rf
    extraer_pista_desde_estado.nivel = ""
    lineas = [re.sub(r"\s+", " ", ln).strip() for ln in (texto_estado or "").splitlines() if ln.strip()]
    toks_nom = [w for w in _norm(nombre_cliente).split() if len(w) >= 4]
    idx, nivel = None, ""
    corto_fallback = None
    for i, ln in enumerate(lineas):
        n = rf.coincide(ln, radicado)
        if n == "completo":
            idx, nivel = i, n
            break
        if n == "corto":
            ln_norm = _norm(ln)
            if not toks_nom or any(t in ln_norm for t in toks_nom):
                idx, nivel = i, "corto"
                break
            if corto_fallback is None:
                corto_fallback = i
    if idx is None and corto_fallback is not None:
        ventana_fb = _norm(" ".join(lineas[corto_fallback:min(len(lineas), corto_fallback + 2)]))
        if not toks_nom or any(t in ventana_fb for t in toks_nom):
            idx, nivel = corto_fallback, "corto"
    if idx is None:
        for i in range(len(lineas)):
            if rf.coincide(" ".join(lineas[i:i + 3]), radicado, nombre_cliente) == "partes":
                idx, nivel = i, "partes"
                break
    if idx is None:
        if rf.es_escaneado(texto_estado):
            extraer_pista_desde_estado.nivel = "escaneado"
            log("ESTADO ESCANEADO: requiere revision manual u OCR (radicado %s)" % radicado)
        return "", ""
    extraer_pista_desde_estado.nivel = nivel
    ventana = " ".join(lineas[idx:min(len(lineas), idx + 3)])
    m_auto = re.search(r"\b(AUTO\s+[A-ZÁÉÍÓÚÑ]+(?:\s+[A-ZÁÉÍÓÚÑ]+){0,3}|SENTENCIA(?:\s+[A-ZÁÉÍÓÚÑ]+){0,2})\b", _norm(ventana))
    return (m_auto.group(1) if m_auto else ""), ventana


def _validar_fecha_iso(valor):
    s = str(valor or "").strip()[:10]
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return ""
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return s
    except ValueError:
        return ""


def extraer_fecha_detectada(proc):
    """Obtiene la fecha_detectada más reciente cuando la publicación no tiene fecha propia."""
    if not isinstance(proc, dict):
        return ""
    fuentes = (
        (proc.get("historial_portal") or [])
        + (proc.get("ultimas_publicaciones_visibles") or [])
        + (proc.get("novedades") or [])
    )
    fechas = []
    for item in fuentes:
        if not isinstance(item, dict):
            continue
        for clave in ("fecha_detectada", "fecha_deteccion"):
            f_val = _validar_fecha_iso(item.get(clave))
            if f_val:
                fechas.append(f_val)
    return max(fechas) if fechas else ""


def es_documento_estado_general(nombre_doc):
    """Identifica planillas/estados generales del despacho (no providencias sueltas de un proceso)."""
    u = _norm(nombre_doc)
    if not u:
        return False
    return bool(
        re.search(
            r"^\s*\d*\s*ESTADOS?[\s._-]*(?:N(?:O\.?|RO\.?|\.?[°º]\.?|\.)?\s*|#\s*)?\d+|(?<![A-Z0-9])ESTADOS?_\d+",
            u,
        )
    )


def proceso_sin_providencia_suelta(proc, fecha_obj=""):
    """Indica si la publicación objetivo ya consta sin providencia suelta en el portal para esa fecha."""
    if not isinstance(proc, dict):
        return False, ""
    fecha_norm = _validar_fecha_iso(fecha_obj)
    if not fecha_norm:
        return False, ""
    fuentes = (
        (proc.get("novedades") or [])
        + (proc.get("historial_portal") or [])
        + (proc.get("ultimas_publicaciones_visibles") or [])
    )
    candidatos = []
    for item in fuentes:
        if not isinstance(item, dict):
            continue
        f_it = _validar_fecha_iso(item.get("fecha_iso") or item.get("fecha"))
        if f_it != fecha_norm:
            continue
        if "tiene_providencia_suelta" in item:
            candidatos.append(item)
    if candidatos and all(it.get("tiene_providencia_suelta") is False for it in candidatos):
        arch = str(candidatos[0].get("titulo") or candidatos[0].get("archivo") or "").strip()
        return True, arch
    return False, ""


def mensaje_sin_providencia_suelta(proc, filtros=None, archivos_visibles=None, anotacion=""):
    """Construye mensaje claro cuando el proceso no tiene providencia suelta publicada para descargar."""
    flt = filtros or derivar_filtros(proc or {})
    etq_proc = (
        f"{flt['anio']}-{flt['consecutivo']}"
        if flt.get("anio") and flt.get("consecutivo")
        else str((proc or {}).get("radicado") or (proc or {}).get("nombre") or "este proceso").strip()
    )
    visibles = [str(x).strip() for x in (archivos_visibles or []) if str(x).strip()]
    solo_estados = bool(visibles) and all(es_documento_estado_general(v) for v in visibles)
    if solo_estados:
        msg = (
            f"El proceso {etq_proc} no tiene providencia suelta en esta publicación: "
            f"el despacho solo subió el estado general ({', '.join(visibles[:5])}), sin adjuntar el auto por separado."
        )
    elif visibles:
        msg = (
            f"El proceso {etq_proc} no tiene providencia suelta adjunta en esta publicación del despacho "
            f"(archivos publicados: {', '.join(visibles[:10])})."
        )
    else:
        msg = (
            f"El proceso {etq_proc} no tiene providencia suelta publicada en el portal; "
            f"solo registra notificación en estado general sin auto adjunto por separado."
        )
    if anotacion:
        msg += f" Anotación registrada en el estado: {anotacion}."
    return msg


def calcular_rango_busqueda_fechas(fecha_obj="", fecha_detectada=""):
    """Devuelve (fecha_ini_iso, fecha_fin_iso). Sin fecha_obj usa fecha_detectada hasta 7 días hábiles atrás."""
    f_obj = _validar_fecha_iso(fecha_obj)
    if f_obj:
        dt = datetime.strptime(f_obj, "%Y-%m-%d")
        return (dt - timedelta(days=1)).strftime("%Y-%m-%d"), (dt + timedelta(days=2)).strftime("%Y-%m-%d")
    f_det = _validar_fecha_iso(fecha_detectada)
    if f_det:
        f_ini = calendario_judicial.sumar_dias_habiles(f_det, -7)
        return f_ini.isoformat(), f_det
    return "", ""


def extraer_encabezado_despacho(texto_estado):
    """Extrae el nombre del despacho desde el encabezado del PDF de estado, ignorando membretes genéricos."""
    lineas = [re.sub(r"\s+", " ", ln).strip() for ln in (texto_estado or "").splitlines() if ln.strip()]
    for ln in lineas[:20]:
        norm_ln = _norm(ln)
        if ("CONSEJO SUPERIOR DE LA JUDICATURA" in norm_ln or "CONSEJO SECCIONAL DE LA JUDICATURA" in norm_ln) and not re.search(
            r"\b(?:JUZGADO|TRIBUNAL|CORTE|DESPACHO)\b", norm_ln
        ):
            continue
        if re.search(r"\b(?:RAMA JUDICIAL|REPUBLICA DE COLOMBIA)\b", norm_ln) and not re.search(
            r"\b(?:JUZGADO|TRIBUNAL|CORTE|CONSEJO DE ESTADO|DESPACHO)\b", norm_ln
        ):
            continue
        if re.search(r"\b(?:JUZGADO|TRIBUNAL|CORTE|CONSEJO\s+DE\s+ESTADO|DESPACHO)\b", norm_ln):
            limpio = re.sub(r"^(?:SECRETARIA\s+(?:DEL?\s+)?)", "", ln.strip(), flags=re.I)
            limpio = re.sub(r"\s*[-–—]?\s*ESTADO\b.*$", "", limpio, flags=re.I).strip(" -–—:")
            return limpio or ln.strip()
    return ""


def verificar_despacho_estado(texto_estado, proc):
    """Comprueba si el encabezado del estado corresponde al despacho del proceso."""
    despacho_leido = extraer_encabezado_despacho(texto_estado)
    if not despacho_leido:
        return {"ok": True, "despacho_leido": ""}
    import revisar_rama

    perfil = revisar_rama.perfil_despacho(proc or {})
    norm_leido = revisar_rama._norm(despacho_leido)
    dig_leido = re.sub(r"\D", "", norm_leido)
    if revisar_rama._tiene_conflicto_despacho(norm_leido, dig_leido, perfil):
        return {
            "ok": False,
            "despacho_leido": despacho_leido,
            "motivo": f"El estado leído corresponde a '{despacho_leido}', no al despacho del proceso.",
        }
    num_leido = revisar_rama.extraer_numero_despacho(norm_leido)
    if perfil.get("num_juzgado") is not None and num_leido is not None and num_leido != perfil["num_juzgado"]:
        return {
            "ok": False,
            "despacho_leido": despacho_leido,
            "motivo": f"El estado leído corresponde a '{despacho_leido}', no al despacho del proceso.",
        }
    jerarquias = perfil.get("jerarquias") or set()
    if "municipal" in jerarquias and "circuito" in norm_leido and "municipal" not in norm_leido:
        return {
            "ok": False,
            "despacho_leido": despacho_leido,
            "motivo": f"El estado leído corresponde a '{despacho_leido}', no al despacho del proceso.",
        }
    if "circuito" in jerarquias and "municipal" in norm_leido and "circuito" not in norm_leido:
        return {
            "ok": False,
            "despacho_leido": despacho_leido,
            "motivo": f"El estado leído corresponde a '{despacho_leido}', no al despacho del proceso.",
        }
    return {"ok": True, "despacho_leido": despacho_leido}

JS_SELECT_FILTER = r"""(function(p) {
  const norm = s => (s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toUpperCase().replace(/\s+/g, ' ').trim();
  const v1 = norm(p.v1), v2 = norm(p.v2);
  const match = txt => {
    const u = norm(txt);
    if (!u || u.startsWith('SELECCION')) return false;
    return (v1 && u.includes(v1)) || (v2 && u.includes(v2));
  };
  const selects = Array.from(document.querySelectorAll('select'));
  for (const s of selects) {
    const hit = Array.from(s.options || []).find(o => match(o.text) || match(o.value));
    if (hit) {
      if (s.value !== hit.value) {
        s.value = hit.value;
        s.dispatchEvent(new Event('change', { bubbles: true }));
        s.dispatchEvent(new Event('input', { bubbles: true }));
        if (window.jQuery) window.jQuery(s).trigger('change');
      }
      return 'OK:' + hit.text.trim();
    }
  }
  return 'WAIT:selects=' + selects.length;
})"""

JS_SEARCH = r"""(function(p) {
  const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
  const inputs = Array.from(document.querySelectorAll('input')).filter(i => i.offsetParent !== null && (i.type === 'date' || i.type === 'text'));
  const dateInputs = inputs.filter(i => i.type === 'date' || /dd\/mm\/aaaa|fecha/i.test((i.placeholder || '') + ' ' + (i.id || '') + ' ' + (i.name || '')));
  if (dateInputs.length >= 2) {
    const setVal = (el, iso, es) => {
      el.focus();
      const v = p.usar_fechas ? ((el.type === 'date') ? iso : es) : '';
      nativeSetter.call(el, v);
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      if (window.jQuery) window.jQuery(el).trigger('change');
      el.blur();
    };
    setVal(dateInputs[0], p.f_ini_iso, p.f_ini_es);
    setVal(dateInputs[1], p.f_fin_iso, p.f_fin_es);
  }
  const btn = Array.from(document.querySelectorAll('button, a, input[type="button"], input[type="submit"]'))
    .find(el => el.offsetParent !== null && /^buscar$/i.test((el.innerText || el.value || '').trim()));
  if (btn) {
    btn.click();
    if (window.jQuery) window.jQuery(btn).trigger('click');
    return 'CLICKED';
  }
  return 'NO_BTN';
})"""

JS_FIND_CARD = r"""(function(p) {
  const botones = Array.from(document.querySelectorAll('a, button')).filter(el => el.offsetParent !== null && /ver\s+detalle/i.test(el.innerText || ''));
  if (!botones.length) {
    const cat = Array.from(document.querySelectorAll('a, button')).find(el => el.offsetParent !== null && /(?:notificaciones\s+por\s+estados|traslados|fijaci[oó]n\s+en\s+lista|edictos|avisos|sentencias|autos)/i.test(el.innerText || ''));
    if (cat) {
      cat.click();
      return JSON.stringify({ count: 0, clicked_cat: true });
    }
    return JSON.stringify({ count: 0, cards: [] });
  }
  const cards = botones.map((b, idx) => {
    let box = b.parentElement;
    for (let i = 0; i < 7 && box; i++) {
      if (/fecha\s+de\s+publicaci[oó]n/i.test(box.innerText || '')) break;
      box = box.parentElement;
    }
    const txt = (box ? box.innerText : (b.innerText || '')).trim();
    const headEl = box ? box.querySelector('h1, h2, h3, h4, h5, .card-title, .titulo, strong') : null;
    const primeraLinea = (txt.split(/\n+/).map(s => s.trim()).find(Boolean) || '').slice(0, 180);
    const titulo = (headEl && headEl.innerText ? headEl.innerText.trim() : primeraLinea).slice(0, 180);
    let href = '';
    const rawAttr = (b.getAttribute('href') || '').trim();
    if (b.tagName === 'A' && b.href && !/^javascript:/i.test(b.href) && rawAttr !== '#' && rawAttr !== '') {
      href = String(b.href).trim();
    } else if (box) {
      const aDet = Array.from(box.querySelectorAll('a[href]')).find(a => {
        const ra = (a.getAttribute('href') || '').trim();
        return ra && ra !== '#' && !/^javascript:/i.test(a.href) && (/ver\s+detalle/i.test(a.innerText || '') || /detalle/i.test(a.href));
      });
      if (aDet) href = String(aDet.href).trim();
    }
    const mFecha = txt.match(/\b(20\d{2}-\d{2}-\d{2}|\d{1,2}\/\d{1,2}\/20\d{2})\b/);
    return { index: idx, href, info: txt.slice(0, 500), titulo, fecha: mFecha ? mFecha[1] : '' };
  });
  const sig = Array.from(document.querySelectorAll('a, button')).find(el => el.offsetParent !== null && /^siguiente$/i.test((el.innerText || '').trim()));
  return JSON.stringify({
    count: botones.length,
    cards,
    has_next: Boolean(sig && (p.pagina || 1) < 8),
    url_actual: String(window.location.href || '')
  });
})"""

JS_CLICK_CARD_INDEX = r"""(function(p) {
  const botones = Array.from(document.querySelectorAll('a, button')).filter(el => el.offsetParent !== null && /ver\s+detalle/i.test(el.innerText || ''));
  const idx = Number(p && p.index);
  if (Number.isInteger(idx) && idx >= 0 && idx < botones.length) {
    botones[idx].click();
    return 'CLICKED';
  }
  return 'NOT_FOUND';
})"""

JS_CLICK_NEXT_PAGE = r"""(function() {
  const sig = Array.from(document.querySelectorAll('a, button')).find(el => el.offsetParent !== null && /^siguiente$/i.test((el.innerText || '').trim()));
  if (sig) {
    sig.click();
    return 'CLICKED';
  }
  return 'NOT_FOUND';
})()"""

JS_COLLECT_DOCS = r"""(function() {
  const out = [], seen = new Set();
  const hrefActual = String(window.location.href || '');
  const esSearch = /\/search(?:[/?#]|$)|SearchBarPortlet/i.test(hrefActual);
  const reExt = /\.(pdf|docx?|xlsx?|zip|eml|rtf|txt)(?:[?#]|$)/i;
  const reCloud = /(sharepoint\.com|onedrive\.live\.com|1drv\.ms|drive\.google\.com|docs\.google\.com)/i;
  const isVisible = el => {
    if (!el) return false;
    const st = window.getComputedStyle ? window.getComputedStyle(el) : null;
    if (st && (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0')) return false;
    return el.offsetParent !== null;
  };
  const enZonaGlobal = el => Boolean(
    el && el.closest('header, nav, footer, [id*="SearchBarPortlet"], [id*="SearchResultsPortlet"], .search-results, .lfr-search-container')
  );
  const contenedoresDetalle = Array.from(
    document.querySelectorAll('.dataTables_wrapper, table.dataTable, .detalle-publicacion, .card-detalle, [id*="detalle"] table, main table, table')
  ).filter(c => !enZonaGlobal(c));
  const enPortalOficial = /publicacionesprocesales\.ramajudicial\.gov\.co/i.test(hrefActual);
  const urlTieneDetalle = /detail\.jsp|\/detalle\b|p_p_lifecycle/i.test(hrefActual);
  const perdidaContexto = esSearch || (enPortalOficial && !urlTieneDetalle && contenedoresDetalle.length === 0);
  if (perdidaContexto) {
    return JSON.stringify({
      base_url: hrefActual,
      docs: [],
      estado_dom: {
        loaders: 0,
        cargando: false,
        filas_visibles: 0,
        mensaje_tabla: '',
        info_paginacion: '',
        texto_tabla: '',
        datatable_inicializado: false,
        perdida_contexto: true,
        motivo_contexto: esSearch ? 'navegacion_search' : 'fuera_de_detalle'
      }
    });
  }
  const pushItem = (item) => {
    const key = [item.tag || '', item.href || '', item['data-href'] || '', item.src || '', item.onclick || '', item.nombre || ''].join('|');
    if (seen.has(key)) return;
    seen.add(key);
    out.push(item);
  };
  const recolectarEn = (root) => {
    root.querySelectorAll('table a[href], a[href*="get_file"], a[href*="/documents/"], a[download], a[href*="sharepoint.com"], a[href*="onedrive.live.com"], a[href*="1drv.ms"], a[href*="drive.google.com"], a[href*="docs.google.com"]').forEach(a => {
      if (enZonaGlobal(a)) return;
      const href = String(a.href || '').trim();
      if (!href || /infografia\+publicaciones|utdi_portales_abc/i.test(href)) return;
      const txt = (a.innerText || '').trim();
      const title = (a.getAttribute('title') || a.getAttribute('download') || '').trim();
      const segs = href.split('?')[0].split('#')[0].split('/').filter(Boolean).map(s => {
        try { return decodeURIComponent(s).trim(); } catch (_) { return s.trim(); }
      }).filter(Boolean);
      const pdfSeg = [...segs].reverse().find(s => reExt.test(s)) || '';
      const pathSeg = pdfSeg || (segs.length ? segs[segs.length - 1] : '');
      const nombre = (reExt.test(title) ? title : (reExt.test(txt) ? txt : (reExt.test(pathSeg) ? pathSeg : (txt || title || pathSeg))));
      if (!nombre || /^(ver instructivo|ver abc)$/i.test(nombre)) return;
      if (!reExt.test(nombre) && !reExt.test(href) && !/get_file|\/documents\//i.test(href) && !reCloud.test(href)) return;
      pushItem({ tag: 'a', nombre, href, texto: txt, title, download: (a.getAttribute('download') || '').trim(), en_tabla: Boolean(a.closest('table, .dataTables_wrapper')) });
    });
    root.querySelectorAll('iframe[src]').forEach(ifr => {
      if (enZonaGlobal(ifr)) return;
      const src = String(ifr.src || '').trim();
      if (!src || /^(about:|javascript:|data:)/i.test(src)) return;
      pushItem({ tag: 'iframe', src, title: (ifr.getAttribute('title') || '').trim(), texto: '' });
    });
    root.querySelectorAll('button[data-href], button[onclick], a[data-href], a[onclick]').forEach(el => {
      if (el.offsetParent === null || enZonaGlobal(el)) return;
      const dh = (el.getAttribute('data-href') || '').trim();
      const oc = (el.getAttribute('onclick') || '').trim();
      const hr = (el.getAttribute('href') || '').trim();
      if (!dh && !oc) return;
      const txt = (el.innerText || '').trim();
      if (/^(buscar|siguiente|anterior|volver|cerrar|ver instructivo|ver abc)$/i.test(txt)) return;
      pushItem({
        tag: el.tagName.toLowerCase(),
        href: (hr && hr !== '#' && !/^javascript:/i.test(hr)) ? String(el.href || hr).trim() : '',
        'data-href': dh,
        onclick: oc,
        texto: txt,
        title: (el.getAttribute('title') || el.getAttribute('aria-label') || '').trim(),
        en_tabla: Boolean(el.closest('table, .dataTables_wrapper'))
      });
    });
  };
  contenedoresDetalle.forEach(recolectarEn);
  const loaders = Array.from(document.querySelectorAll('.dataTables_processing, .loading-animation, .lfr-loading-mask, .spinner-border, [aria-busy="true"]')).filter(isVisible).length;
  const emptyEl = document.querySelector('td.dataTables_empty, .dataTables_empty');
  const infoEl = document.querySelector('.dataTables_info');
  const tablaEl = document.querySelector('#tabla-docs-1-0, table.dataTable, .dataTables_wrapper table, table');
  const filasVisibles = tablaEl ? Array.from(tablaEl.querySelectorAll('tbody tr')).filter(tr => !tr.querySelector('.dataTables_empty') && (tr.innerText || '').trim().length > 0).length : null;
  const dtWrapper = Array.from(document.querySelectorAll('#tabla-docs-1-0_wrapper, .dataTables_wrapper')).find(w => !enZonaGlobal(w));
  let dtHasNext = false;
  let dtPaginaActual = 1;
  if (dtWrapper) {
    const curBtn = dtWrapper.querySelector('.dataTables_paginate .paginate_button.current, .dataTables_paginate li.active a, .dataTables_paginate li.active');
    if (curBtn) {
      const nCur = parseInt((curBtn.innerText || '').trim(), 10);
      if (!Number.isNaN(nCur) && nCur > 0) dtPaginaActual = nCur;
    }
    const nextBtn = dtWrapper.querySelector('.dataTables_paginate .paginate_button.next, .dataTables_paginate li.next, .dataTables_paginate a.next');
    if (nextBtn && isVisible(nextBtn)) {
      const cls = String(nextBtn.className || '');
      const ariaDis = String(nextBtn.getAttribute('aria-disabled') || '').toLowerCase() === 'true';
      const aChild = nextBtn.tagName === 'A' ? nextBtn : nextBtn.querySelector('a, button');
      const childDis = aChild ? (/\bdisabled\b/i.test(String(aChild.className || '')) || String(aChild.getAttribute('aria-disabled') || '').toLowerCase() === 'true') : false;
      dtHasNext = !(/\bdisabled\b/i.test(cls) || ariaDis || childDis);
    }
  }
  const estado_dom = {
    loaders,
    cargando: loaders > 0,
    filas_visibles: filasVisibles,
    mensaje_tabla: emptyEl ? (emptyEl.innerText || '').trim() : '',
    info_paginacion: infoEl ? (infoEl.innerText || '').trim() : '',
    texto_tabla: tablaEl ? (tablaEl.innerText || '').trim().slice(0, 600) : '',
    datatable_inicializado: Boolean(document.querySelector('table.dataTable, .dataTables_wrapper, .dataTables_info, .dataTables_empty')),
    dt_has_next: dtHasNext,
    dt_pagina_actual: dtPaginaActual,
    perdida_contexto: false
  };
  return JSON.stringify({ base_url: hrefActual, docs: out, estado_dom });
})()"""

JS_NEXT_DOCS_PAGE = r"""(function() {
  const href = String(window.location.href || '');
  const esSearch = /\/search(?:[/?#]|$)|SearchBarPortlet/i.test(href);
  const enPortalOficial = /publicacionesprocesales\.ramajudicial\.gov\.co/i.test(href);
  const urlTieneDetalle = /detail\.jsp|\/detalle\b|p_p_lifecycle/i.test(href);
  if (esSearch || (enPortalOficial && !urlTieneDetalle)) return 'CONTEXT_LOST';
  const enZonaGlobal = el => Boolean(
    el && el.closest('header, nav, footer, [id*="SearchBarPortlet"], [id*="SearchResultsPortlet"], .search-results, .lfr-search-container')
  );
  const dtWrapper = Array.from(document.querySelectorAll('#tabla-docs-1-0_wrapper, .dataTables_wrapper')).find(w => !enZonaGlobal(w));
  if (!dtWrapper) return 'NOT_FOUND';
  const nextBtn = dtWrapper.querySelector('.dataTables_paginate .paginate_button.next, .dataTables_paginate li.next, .dataTables_paginate a.next');
  if (!nextBtn || nextBtn.offsetParent === null || enZonaGlobal(nextBtn)) return 'NOT_FOUND';
  const cls = String(nextBtn.className || '');
  const ariaDis = String(nextBtn.getAttribute('aria-disabled') || '').toLowerCase() === 'true';
  const target = (nextBtn.tagName === 'A' || nextBtn.tagName === 'BUTTON') ? nextBtn : (nextBtn.querySelector('a, button') || nextBtn);
  const tCls = String(target.className || '');
  const tAriaDis = String(target.getAttribute('aria-disabled') || '').toLowerCase() === 'true';
  if (/\bdisabled\b/i.test(cls) || ariaDis || /\bdisabled\b/i.test(tCls) || tAriaDis) return 'DISABLED';
  target.click();
  return 'CLICKED';
})()"""

JS_FILTER_DOCS = r"""(function(q) {
  const href = String(window.location.href || '');
  if (/\/search(?:[/?#]|$)|SearchBarPortlet/i.test(href)) return false;
  const esGlobal = (el) => {
    if (!el) return true;
    const form = el.closest('form');
    const action = form ? String(form.getAttribute('action') || '') : '';
    if (/\/search(?:[/?#]|$)|SearchBarPortlet/i.test(action)) return true;
    if (el.closest('[id*="SearchBarPortlet"], [class*="search-bar"], header, nav')) return true;
    return false;
  };
  const cont = document.querySelector('.dataTables_wrapper .dataTables_filter');
  if (!cont || esGlobal(cont)) return false;
  const inp = Array.from(cont.querySelectorAll('input[type="text"], input[type="search"]')).find(
    i => i.offsetParent !== null && !esGlobal(i)
  );
  if (!inp) return false;
  inp.focus();
  const nativeSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value');
  if (nativeSetter && nativeSetter.set) {
    nativeSetter.set.call(inp, q);
  } else {
    inp.value = q;
  }
  inp.dispatchEvent(new Event('input', { bubbles: true }));
  inp.dispatchEvent(new Event('keyup', { bubbles: true }));
  inp.dispatchEvent(new Event('change', { bubbles: true }));
  if (window.jQuery) {
    window.jQuery(inp).trigger('input').trigger('keyup');
  }
  return true;
})"""

def _extraer_pistas_tarjetas(proc):
    """Extrae títulos, números de estado y fechas conocidas del expediente para priorizar tarjetas."""
    titulos = []
    fechas = set()
    estados_num = set()
    if not isinstance(proc, dict):
        return titulos, fechas, estados_num
    fuentes = (
        (proc.get("historial_portal") or [])
        + (proc.get("ultimas_publicaciones_visibles") or [])
        + (proc.get("novedades") or [])
    )
    for item in fuentes:
        if not isinstance(item, dict):
            continue
        f_it = _validar_fecha_iso(item.get("fecha_iso") or item.get("fecha"))
        if f_it:
            fechas.add(f_it)
        for campo in ("titulo", "archivo", "descripcion", "anotacion"):
            val = _norm(item.get(campo) or "")
            if len(val) >= 5:
                titulos.append(val)
                for m in _RE_NUM_ESTADO.finditer(val):
                    estados_num.add(m.group(1))
    return titulos, fechas, estados_num


def _ordenar_tarjetas_candidatas(tarjetas, proc, fecha_obj="", max_tarjetas=MAX_TARJETAS_CANDIDATAS):
    """Ordena y deduplica hasta `max_tarjetas` candidatas priorizando despacho, ESTADO N° y fecha."""
    if not isinstance(tarjetas, list):
        return []
    titulos_conocidos, fechas_conocidas, estados_num = _extraer_pistas_tarjetas(proc)
    flt_proc = derivar_filtros(proc) if isinstance(proc, dict) else {}
    cod_desp = str(flt_proc.get("cod_despacho") or "").strip()
    desp_txt = _norm(flt_proc.get("despacho_texto") or "")
    f_obj = _validar_fecha_iso(fecha_obj)
    f_obj_es = ""
    if f_obj:
        try:
            f_obj_es = datetime.strptime(f_obj, "%Y-%m-%d").strftime("%d/%m/%Y")
        except ValueError:
            f_obj_es = ""

    evaluadas = []
    vistos = set()
    for pos, raw_card in enumerate(tarjetas):
        if not isinstance(raw_card, dict):
            continue
        href = _normalizar_url_portal(raw_card.get("href") or "")
        info = str(raw_card.get("info") or "").strip()
        titulo = str(raw_card.get("titulo") or "").strip()
        fecha_card = str(raw_card.get("fecha") or "").strip()
        clave = (href, _norm(titulo or info)[:120])
        if clave in vistos:
            continue
        vistos.add(clave)

        txt_norm = _norm(f"{titulo} {info} {fecha_card}")
        pts = 0
        if f_obj and (f_obj in info or f_obj in fecha_card or (f_obj_es and (f_obj_es in info or f_obj_es in fecha_card))):
            pts += 120
        nums_card = {m.group(1) for m in _RE_NUM_ESTADO.finditer(txt_norm)}
        if estados_num and (nums_card & estados_num):
            pts += 160
        if (cod_desp and cod_desp in txt_norm) or (len(desp_txt) >= 12 and desp_txt in txt_norm):
            pts += 40
        if any(t in txt_norm for t in titulos_conocidos if len(t) >= 8):
            pts += 80
        for fk in fechas_conocidas:
            fk_es = ""
            try:
                fk_es = datetime.strptime(fk, "%Y-%m-%d").strftime("%d/%m/%Y")
            except ValueError:
                pass
            if fk in info or fk in fecha_card or (fk_es and (fk_es in info or fk_es in fecha_card)):
                pts += 45
                break
        if "ESTADO" in txt_norm or "NOTIFICACION" in txt_norm:
            pts += 15

        idx_orig = raw_card.get("index")
        try:
            idx_int = int(idx_orig)
        except (TypeError, ValueError):
            idx_int = pos

        evaluadas.append((
            pts,
            -pos,
            {
                "index": idx_int,
                "href": href,
                "info": info,
                "titulo": titulo or (info.splitlines()[0].strip()[:120] if info else f"Tarjeta {pos + 1}"),
                "fecha": fecha_card,
                "puntaje": pts,
            },
        ))

    evaluadas.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [c for _, _, c in evaluadas[: max(1, int(max_tarjetas or MAX_TARJETAS_CANDIDATAS))]]


def _url_fuera_de_detalle(url):
    """Retorna True si la URL salió del detalle de publicación hacia buscador global (/search)."""
    u = str(url or "").strip()
    if not u:
        return False
    return bool(re.search(r"/search(?:[/?#]|$)|SearchBarPortlet", u, re.I))


def _parsear_respuesta_collect_docs(raw, base_url_defecto=URL_INICIO):
    """Normaliza la salida de JS_COLLECT_DOCS (formato dict nuevo o lista legacy) con Capa 2."""
    try:
        parsed = json.loads(raw or "[]")
    except Exception:
        parsed = []

    if isinstance(parsed, dict):
        raw_docs = parsed.get("docs") if isinstance(parsed.get("docs"), list) else []
        estado_dom = dict(parsed.get("estado_dom")) if isinstance(parsed.get("estado_dom"), dict) else {}
        base_url = str(parsed.get("base_url") or base_url_defecto or URL_INICIO).strip()
    elif isinstance(parsed, list):
        raw_docs = parsed
        estado_dom = {}
        base_url = str(base_url_defecto or URL_INICIO).strip()
    else:
        raw_docs = []
        estado_dom = {}
        base_url = str(base_url_defecto or URL_INICIO).strip()

    if bool(estado_dom.get("perdida_contexto")) or _url_fuera_de_detalle(base_url):
        estado_dom["perdida_contexto"] = True
        estado_dom.setdefault("motivo_contexto", "navegacion_search")
        return [], estado_dom

    # Mapea metadatos originales (nombre/en_tabla) por URL normalizada
    meta_por_url = {}
    for d in raw_docs:
        if not isinstance(d, dict):
            continue
        for k_url in ("href", "url", "data-href", "src"):
            u = str(d.get(k_url) or "").strip()
            if u:
                u_abs = urllib.parse.urljoin(base_url, u) if base_url else u
                meta_por_url[u_abs] = d
                break

    normalizados = descarga_providencias_capas.normalizar_candidatos_dom(raw_docs, base_url=base_url)
    docs = []
    vistos = set()
    for item in normalizados:
        href_d = str(item.get("url") or "").strip()
        tipo_fuente = str(item.get("tipo_fuente") or "directo")
        ext_d = str(item.get("extension") or "")
        orig = meta_por_url.get(href_d) or {}
        en_tabla = bool(orig.get("en_tabla")) or ("en_tabla" not in orig)

        if not en_tabla and ("/documents/" in href_d.lower() or tipo_fuente in ("liferay", "directo")):
            continue
        if tipo_fuente == "directo" and not ext_d and not en_tabla:
            continue

        nom_d = str(orig.get("nombre") or item.get("nombre") or "").strip()
        if href_d and not os.path.splitext(nom_d.lower())[1] in (".pdf", ".docx", ".xlsx", ".zip", ".eml"):
            nom_url = _nombre_desde_url_portal(href_d)
            if os.path.splitext(nom_url.lower())[1] in (".pdf", ".docx", ".xlsx", ".zip", ".eml"):
                nom_d = nom_url
            elif item.get("nombre"):
                nom_d = str(item.get("nombre")).strip()
        if not nom_d:
            nom_d = str(item.get("texto") or "").strip() or f"documento_{len(docs) + 1}.pdf"
        if re.match(r"^(?:ver\s+instructivo|ver\s+abc)$", nom_d, re.I):
            continue

        clave = f"{href_d}|{nom_d}"
        if clave in vistos:
            continue
        vistos.add(clave)
        docs.append({
            "nombre": nom_d,
            "href": href_d,
            "tipo_fuente": tipo_fuente,
            "extension": ext_d,
            "texto": str(item.get("texto") or ""),
        })

    return docs, estado_dom


def _es_enlace_archivo_directo(url):
    """Indica si una URL apunta a un archivo descargable directo (PDF/Office/ZIP/EML/Cloud)."""
    u = str(url or "").strip()
    if not u:
        return False
    if _es_enlace_pdf_directo(u):
        return True
    tipo = descarga_providencias_capas._clasificar_fuente_url(u)
    if tipo in ("sharepoint", "onedrive", "gdrive"):
        return True
    try:
        path = (urllib.parse.urlsplit(u).path or "").lower()
    except Exception:
        path = u.split("?", 1)[0].split("#", 1)[0].lower()
    return os.path.splitext(path)[1] in (".pdf", ".docx", ".xlsx", ".zip", ".eml")


def navegar_y_descargar_auto(
    proc,
    fecha_obj,
    palabras_extra,
    fecha_detectada="",
    enlace_directo="",
    deadline_ts=None,
    presupuesto_segundos=None,
):
    filtros = derivar_filtros(proc)
    rad = filtros["radicado"]
    fecha_obj = _validar_fecha_iso(fecha_obj)
    sin_suelta, arch_estado = proceso_sin_providencia_suelta(proc, fecha_obj=fecha_obj)
    if sin_suelta:
        msg_claro = mensaje_sin_providencia_suelta(
            proc,
            filtros=filtros,
            archivos_visibles=[arch_estado] if arch_estado else None,
        )
        log(f"Sin providencia suelta para rad={rad}: {msg_claro}", nivel="INFO")
        return {
            "ok": False,
            "sin_providencia_suelta": True,
            "degradado": False,
            "reanudable": False,
            "radicado": rad,
            "nav_search": 0,
            "causa_real": msg_claro,
            "mensaje": msg_claro,
            "mensaje_usuario": msg_claro,
        }

    ahora_mono = time.monotonic()
    presupuesto_seg = float(
        PRESUPUESTO_GLOBAL_SEGUNDOS if presupuesto_segundos is None else max(0.05, float(presupuesto_segundos))
    )
    if deadline_ts is not None:
        deadline_mono = float(deadline_ts)
    elif presupuesto_segundos is not None:
        deadline_mono = ahora_mono + presupuesto_seg
    elif _DEADLINE_GLOBAL_CONTEXTO is not None:
        deadline_mono = float(_DEADLINE_GLOBAL_CONTEXTO)
    else:
        deadline_mono = ahora_mono + presupuesto_seg

    log("Iniciando sesión de descarga en Publicaciones Procesales", nivel="INFO")
    carpeta_dl = _carpeta_descargas_activa()
    os.makedirs(carpeta_dl, exist_ok=True)
    fecha_detectada = _validar_fecha_iso(fecha_detectada) or extraer_fecha_detectada(proc)
    log(f"Inicio incógnito | rad={rad} | fecha={fecha_obj} | detectada={fecha_detectada} | presupuesto={presupuesto_seg:.0f}s")

    app = QApplication.instance() or QApplication(sys.argv)
    profile = QWebEngineProfile()
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
    page = QWebEnginePage(profile)
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.PdfViewerEnabled, False)

    enlace_directo_norm = _normalizar_url_portal(enlace_directo)
    es_directo_pdf = bool(enlace_directo_norm and _es_enlace_archivo_directo(enlace_directo_norm))
    capas_ctx = list(_CAPAS_CONTEXTO) if _CAPAS_CONTEXTO else ["capa_c_portal"]
    st = {
        "profile": profile, "page": page,
        "fase": "directo_pdf" if es_directo_pdf else ("directo_detalle" if enlace_directo_norm else "inicio"),
        "done": False, "err": "",
        "timeout_presupuesto": False,
        "resultado": None, "descarga_dest": "", "descarga_ok": False, "recargado": False,
        "paso_filtro": 0, "reintentos_paso": 0, "docs_tabla": [], "busqueda_interna_hecha": False,
        "busqueda_nombre_hecha": False,
        "dt_pagina": 1, "dt_paginas_recorridas": 0, "dt_paginas_total": 0, "dt_firmas_pagina": set(),
        "cat_clicks": 0, "tmps_activos": set(),
        "despacho_confirmado": bool(enlace_directo_norm),
        "cola_tarjetas": [],
        "tarjetas_reserva": [],
        "tarjetas_acumuladas": [],
        "tarjetas_visitadas_claves": set(),
        "tarjetas_inspeccionadas": 0,
        "historial_tarjetas": [],
        "tarjeta_actual": None,
        "url_resultados": "",
        "esperando_back_tarjeta": None,
        "capas_intentadas": capas_ctx,
        "formato_descargado": "pdf",
        "filtro_portal_activo": not bool(enlace_directo_norm),
        "modo_busqueda_fechas": "fecha_obj" if fecha_obj else ("fecha_detectada" if fecha_detectada else "sin_fechas"),
        "busquedas_intentadas": set(),
        "nav_search": 0,
        "inicio_ts": ahora_mono,
        "deadline_ts": deadline_mono,
    }
    tmp_estado_dir = tempfile.TemporaryDirectory(prefix="gemma_estado_")

    def presupuesto_restante():
        return float(st.get("deadline_ts") or deadline_mono) - time.monotonic()

    def presupuesto_agotado(margen=0.0):
        return presupuesto_restante() <= float(margen)

    def terminar(err=""):
        if not st["done"]:
            st["done"] = True
            st["err"] = err
            if err:
                log(f"ERROR: {err}")
            app.quit()

    def abortar_por_presupuesto(etapa=""):
        if st["done"]:
            return True
        st["timeout_presupuesto"] = True
        n_insp = int(st.get("tarjetas_inspeccionadas") or 0)
        capas_str = ", ".join(st.get("capas_intentadas") or ["capa_c_portal"])
        motivos = [
            f"#{h.get('tarjeta')}:{h.get('motivo')}"
            for h in (st.get("historial_tarjetas") or [])
            if isinstance(h, dict)
        ]
        resumen_t = f" ({', '.join(motivos)})" if motivos else ""
        etapa_txt = f" en {etapa}" if etapa else ""
        transcurrido = max(0.0, time.monotonic() - float(st.get("inicio_ts") or ahora_mono))
        msg = (
            f"Presupuesto de tiempo ({int(round(presupuesto_seg))}s) agotado{etapa_txt} "
            f"tras {transcurrido:.1f}s sin hallar providencia descargable; "
            f"capas revisadas: [{capas_str}], tarjetas revisadas: {n_insp}{resumen_t}."
        )
        terminar(msg)
        return True

    def on_download(item):
        dest = st["descarga_dest"] or os.path.join(carpeta_dl, "descarga_rama.pdf")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        item.setDownloadDirectory(os.path.dirname(dest))
        item.setDownloadFileName(os.path.basename(dest))
        item.accept()
        def chk(*_):
            if getattr(item, "isFinished", lambda: False)():
                st["descarga_ok"] = True
        if hasattr(item, "isFinishedChanged"):
            item.isFinishedChanged.connect(chk)
        if hasattr(item, "stateChanged"):
            item.stateChanged.connect(chk)

    profile.downloadRequested.connect(on_download)

    def bajar_archivo(url_doc, ruta_dest, al_terminar, solo_pdf=False, preferir_http=False):
        if st["done"]:
            return
        if presupuesto_agotado(margen=2.0):
            abortar_por_presupuesto("descarga")
            return
        if url_doc.startswith("/"):
            url_doc = "https://publicacionesprocesales.ramajudicial.gov.co" + url_doc
        url_adaptada = descarga_providencias_capas.adaptar_url_descarga_cloud(url_doc) or url_doc
        tipo_url = descarga_providencias_capas._clasificar_fuente_url(url_doc)
        usar_http_primero = bool(preferir_http or tipo_url in ("sharepoint", "onedrive", "gdrive"))

        ruta_abs = os.path.abspath(str(ruta_dest))
        dir_dest = os.path.dirname(ruta_abs) or "."
        base_dest = os.path.basename(ruta_abs)
        try:
            ruta_conf = descarga_providencias_capas.confinar_ruta_destino(dir_dest, base_dest)
        except ValueError as exc:
            log(f"Ruta destino rechazada por confinamiento: {exc}", nivel="WARN")
            al_terminar(False)
            return

        log(f"Descargando: {url_adaptada} -> {ruta_conf}")
        os.makedirs(os.path.dirname(ruta_conf) or ".", exist_ok=True)

        if usar_http_primero:
            res_http = descarga_providencias_capas.descargar_url_resiliente(url_adaptada, ruta_conf)
            if isinstance(res_http, dict) and res_http.get("ok"):
                fmt_http = str(res_http.get("formato") or "pdf")
                if not solo_pdf or fmt_http == "pdf":
                    st["formato_descargado"] = fmt_http
                    log(f"Descarga HTTP resiliente OK ({res_http.get('tamano', 0)} bytes, fmt={fmt_http})")
                    al_terminar(True)
                    return
                try:
                    if os.path.exists(ruta_conf):
                        os.remove(ruta_conf)
                except OSError:
                    pass
            log(f"HTTP resiliente no resolvió ({(res_http or {}).get('motivo', 'fallo')}); usando respaldo Chromium...")

        fd_tmp, tmp_dl = tempfile.mkstemp(prefix=".dl_", suffix=".tmp", dir=os.path.dirname(ruta_conf) or ".")
        os.close(fd_tmp)
        try:
            os.remove(tmp_dl)
        except OSError:
            pass
        st["tmps_activos"].add(tmp_dl)
        st["descarga_dest"] = tmp_dl
        st["descarga_ok"] = False

        def _finalizar(ok_dl):
            try:
                if os.path.exists(tmp_dl):
                    os.remove(tmp_dl)
            except OSError:
                pass
            st["tmps_activos"].discard(tmp_dl)
            al_terminar(ok_dl)

        fetch_ms_eff = min(FETCH_TIMEOUT_MS, max(4000, int(max(1.0, presupuesto_restante() - 2.0) * 1000)))
        js_fetch = _construir_js_fetch(url_adaptada, timeout_ms=fetch_ms_eff)

        def tras_fetch(res):
            if st["done"]:
                return
            if isinstance(res, str) and res.startswith("B64:"):
                raw = base64.b64decode(res[4:])
                ok_arch, motivo_arch, fmt_arch = guardar_archivo_atomico(
                    ruta_conf, raw, nombre_sugerido=base_dest, solo_pdf=solo_pdf
                )
                if ok_arch:
                    st["formato_descargado"] = fmt_arch or "pdf"
                    log(f"Descarga fetch OK ({len(raw)} bytes, fmt={st['formato_descargado']})")
                    _finalizar(True)
                    return
                log(f"Descarga fetch rechazada ({len(raw)} bytes): {motivo_arch}", nivel="WARN")
            if presupuesto_agotado(margen=3.0):
                _finalizar(False)
                abortar_por_presupuesto("descarga_directa")
                return
            log(f"Fetch devolvió {str(res)[:60]}; intentando descarga directa...")
            page.load(QUrl(url_adaptada))

            def esperar_dl(intentos=0):
                if st["done"]:
                    return
                if presupuesto_agotado(margen=2.0):
                    _finalizar(False)
                    abortar_por_presupuesto("espera_descarga")
                    return
                existe = os.path.exists(tmp_dl)
                tam = os.path.getsize(tmp_dl) if existe else 0
                if st["descarga_ok"] or tam > 500:
                    ok_prom, motivo_prom, fmt_prom = promover_tmp_archivo_atomico(
                        tmp_dl, ruta_conf, nombre_sugerido=base_dest, solo_pdf=solo_pdf
                    )
                    if ok_prom:
                        st["formato_descargado"] = fmt_prom or "pdf"
                        _finalizar(True)
                        return
                    if st["descarga_ok"] or intentos >= 20:
                        log(f"Descarga directa rechazada ({tam} bytes): {motivo_prom}", nivel="WARN")
                        if not usar_http_primero and not presupuesto_agotado(margen=5.0):
                            res_fb = descarga_providencias_capas.descargar_url_resiliente(url_adaptada, ruta_conf)
                            if isinstance(res_fb, dict) and res_fb.get("ok") and (not solo_pdf or res_fb.get("formato") == "pdf"):
                                st["formato_descargado"] = str(res_fb.get("formato") or "pdf")
                                _finalizar(True)
                                return
                        _finalizar(False)
                        return
                if intentos < 20 and not presupuesto_agotado(margen=3.0):
                    QTimer.singleShot(500, lambda: esperar_dl(intentos + 1))
                else:
                    if not usar_http_primero and not presupuesto_agotado(margen=5.0):
                        res_fb = descarga_providencias_capas.descargar_url_resiliente(url_adaptada, ruta_conf)
                        if isinstance(res_fb, dict) and res_fb.get("ok") and (not solo_pdf or res_fb.get("formato") == "pdf"):
                            st["formato_descargado"] = str(res_fb.get("formato") or "pdf")
                            _finalizar(True)
                            return
                    _finalizar(False)

            QTimer.singleShot(500, esperar_dl)

        page.runJavaScript(js_fetch, tras_fetch)

    pasos_filtros = [
        p_f for p_f in (
            ("DEPARTAMENTO", filtros["depto"], ""),
            ("MUNICIPIO", filtros["muni"], ""),
            ("ENTIDAD", filtros["entidad"], ""),
            ("ESPECIALIDAD", filtros["esp"], ""),
            ("DESPACHO", filtros["cod_despacho"], filtros["despacho_texto"]),
        ) if p_f[1] or p_f[2]
    ]

    def ejecutar_paso_filtro():
        if st["done"]:
            return
        if presupuesto_agotado():
            abortar_por_presupuesto("filtros_portal")
            return
        if st["paso_filtro"] >= len(pasos_filtros):
            modo_b = str(st.get("modo_busqueda_fechas") or "fecha_obj")
            aplicar_fechas_y_buscar(usar_fechas=(modo_b != "sin_fechas"), modo_busqueda=modo_b)
            return
        etiq, val1, val2 = pasos_filtros[st["paso_filtro"]]
        js = f"{JS_SELECT_FILTER}({json.dumps({'etiq': etiq, 'v1': val1, 'v2': val2})})"
        def tras_paso(res):
            if st["done"]:
                return
            if presupuesto_agotado():
                abortar_por_presupuesto("filtros_portal")
                return
            if isinstance(res, str) and res.startswith("OK:"):
                log(f"Filtro {etiq} -> {res}")
                if etiq == "DESPACHO":
                    st["despacho_confirmado"] = True
                st["paso_filtro"] += 1
                st["reintentos_paso"] = 0
                QTimer.singleShot(1000, ejecutar_paso_filtro)
            elif st["reintentos_paso"] < 18:
                st["reintentos_paso"] += 1
                if st["reintentos_paso"] == 9 and st["paso_filtro"] == 0 and not st["recargado"]:
                    st["recargado"] = True
                    log("Recargando /inicio en modo incógnito...")
                    page.reload()
                QTimer.singleShot(1200, ejecutar_paso_filtro)
            else:
                terminar(f"El filtro '{etiq}' ({val1}) no cargó opciones en el portal ({res}).")
        page.runJavaScript(js, tras_paso)

    def aplicar_fechas_y_buscar(usar_fechas=True, modo_busqueda=""):
        if st["done"]:
            return
        if presupuesto_agotado():
            abortar_por_presupuesto("busqueda_portal")
            return
        st["cat_clicks"] = 0
        st["tarjetas_acumuladas"] = []
        modo_eff = modo_busqueda or ("sin_fechas" if not usar_fechas else str(st.get("modo_busqueda_fechas") or "fecha_obj"))
        st["modo_busqueda_fechas"] = modo_eff
        st["busquedas_intentadas"].add(modo_eff)
        f_ini_iso = f_fin_iso = f_ini_es = f_fin_es = ""
        if usar_fechas and modo_eff != "sin_fechas":
            if modo_eff == "fecha_detectada" and fecha_detectada:
                f_ini_iso, f_fin_iso = calcular_rango_busqueda_fechas("", fecha_detectada)
            else:
                f_ini_iso, f_fin_iso = calcular_rango_busqueda_fechas(fecha_obj, fecha_detectada)
            if f_ini_iso and f_fin_iso:
                try:
                    f_ini_es = datetime.strptime(f_ini_iso, "%Y-%m-%d").strftime("%d/%m/%Y")
                    f_fin_es = datetime.strptime(f_fin_iso, "%Y-%m-%d").strftime("%d/%m/%Y")
                except Exception:
                    f_ini_iso = f_fin_iso = ""
        params = {
            "usar_fechas": bool(f_ini_iso and f_fin_iso) and usar_fechas and modo_eff != "sin_fechas",
            "f_ini_iso": f_ini_iso, "f_fin_iso": f_fin_iso,
            "f_ini_es": f_ini_es, "f_fin_es": f_fin_es,
        }
        log(f"Pulsando BUSCAR (modo={modo_eff}, usar_fechas={params['usar_fechas']}, rango={f_ini_es}..{f_fin_es})")
        page.runJavaScript(
            f"{JS_SEARCH}({json.dumps(params)})",
            lambda r: QTimer.singleShot(2000, lambda: revisar_resultados_filtro(0, params["usar_fechas"], 1))
            if r == "CLICKED" else terminar("No encontré el botón BUSCAR.")
        )

    def _clave_tarjeta(cand):
        if not isinstance(cand, dict):
            return ("", "")
        href_k = _normalizar_url_portal(cand.get("href") or "")
        tit_k = _norm(cand.get("titulo") or cand.get("info") or "")[:120]
        return (href_k, tit_k)

    def _intentar_ampliar_busqueda_tarjetas():
        """Amplía la cola con tarjetas de reserva o una ventana de fechas acotada si hay presupuesto."""
        if st["done"]:
            return False
        if int(st.get("tarjetas_inspeccionadas") or 0) >= MAX_TARJETAS_TOTAL_SESION:
            return False
        if presupuesto_agotado(margen=5.0):
            return False

        # 1) Consumir tarjetas adicionales ya encontradas si hubo tarjetas vacías o sin providencia suelta
        reserva = [
            c for c in (st.get("tarjetas_reserva") or [])
            if _clave_tarjeta(c) not in st["tarjetas_visitadas_claves"]
        ]
        st["tarjetas_reserva"] = reserva
        hubo_vacia_o_sin_auto = any(
            h.get("motivo") in ("tabla_vacia", "sin_providencia_suelta", "radicado_ausente")
            for h in (st.get("historial_tarjetas") or [])
            if isinstance(h, dict)
        )
        if reserva and hubo_vacia_o_sin_auto:
            cupo = min(2, MAX_TARJETAS_TOTAL_SESION - int(st.get("tarjetas_inspeccionadas") or 0))
            if cupo > 0:
                lote = reserva[:cupo]
                st["tarjetas_reserva"] = reserva[cupo:]
                st["cola_tarjetas"].extend(lote)
                log(f"Ampliando cola con {len(lote)} tarjeta(s) de reserva tras tarjetas vacías/sin auto.")
                abrir_siguiente_tarjeta()
                return True

        # 2) Ventana de búsqueda de respaldo acotada (nunca abrir ventana adicional si quedan <20s)
        if not st.get("filtro_portal_activo"):
            return False
        if presupuesto_restante() < MARGEN_VENTANA_ADICIONAL_SEGUNDOS:
            log(
                f"Omitiendo ventana adicional: quedan {presupuesto_restante():.1f}s "
                f"(< {MARGEN_VENTANA_ADICIONAL_SEGUNDOS:.0f}s de margen).",
                nivel="INFO",
            )
            return False
        siguiente_modo = ""
        if (
            fecha_detectada
            and fecha_detectada != fecha_obj
            and "fecha_detectada" not in st["busquedas_intentadas"]
        ):
            siguiente_modo = "fecha_detectada"
        elif (fecha_obj or fecha_detectada) and "sin_fechas" not in st["busquedas_intentadas"]:
            siguiente_modo = "sin_fechas"

        if not siguiente_modo:
            return False

        st["modo_busqueda_fechas"] = siguiente_modo
        st["paso_filtro"] = 0
        st["reintentos_paso"] = 0
        st["fase"] = "inicio"
        st["despacho_confirmado"] = False
        log(f"Reintentando búsqueda en portal con ventana '{siguiente_modo}' (quedan {presupuesto_restante():.1f}s)...")
        page.load(QUrl(URL_INICIO))
        return True

    def finalizar_cola_agotada(detalle_ultimo=""):
        if st.get("ultimo_msg_sin_providencia"):
            st["sin_providencia_suelta"] = True
            if not detalle_ultimo:
                detalle_ultimo = st["ultimo_msg_sin_providencia"]
        n_insp = int(st.get("tarjetas_inspeccionadas") or 0)
        capas_str = ", ".join(st.get("capas_intentadas") or ["capa_c_portal"])
        motivos = [str(h.get("motivo") or "") for h in (st.get("historial_tarjetas") or []) if isinstance(h, dict)]
        if n_insp > 0:
            resumen_motivos = ", ".join(motivos) if motivos else "sin_resultado"
            base = (
                f"Se inspeccionaron {n_insp} tarjeta(s) candidata(s) ({resumen_motivos}) "
                f"tras intentar las capas [{capas_str}] sin obtener providencia descargable."
            )
            msg = f"{detalle_ultimo} {base}".strip() if detalle_ultimo else base
        else:
            msg = detalle_ultimo or f"No se obtuvo providencia tras intentar las capas [{capas_str}]."
        terminar(msg)

    def abrir_siguiente_tarjeta():
        if st["done"]:
            return
        if presupuesto_agotado():
            abortar_por_presupuesto("cola_tarjetas")
            return
        if int(st.get("tarjetas_inspeccionadas") or 0) >= MAX_TARJETAS_TOTAL_SESION:
            finalizar_cola_agotada()
            return
        while st["cola_tarjetas"] and _clave_tarjeta(st["cola_tarjetas"][0]) in st["tarjetas_visitadas_claves"]:
            st["cola_tarjetas"].pop(0)
        if not st["cola_tarjetas"]:
            if _intentar_ampliar_busqueda_tarjetas():
                return
            finalizar_cola_agotada()
            return
        cand = st["cola_tarjetas"].pop(0)
        st["tarjetas_visitadas_claves"].add(_clave_tarjeta(cand))
        st["tarjetas_inspeccionadas"] = int(st.get("tarjetas_inspeccionadas") or 0) + 1
        st["docs_tabla"] = []
        st["busqueda_interna_hecha"] = False
        st["busqueda_nombre_hecha"] = False
        st["dt_pagina"] = 1
        st["dt_paginas_recorridas"] = 0
        st["dt_firmas_pagina"] = set()
        st["tarjeta_actual"] = cand
        log(
            f"Abriendo tarjeta #{st['tarjetas_inspeccionadas']}/{MAX_TARJETAS_TOTAL_SESION} "
            f"(restantes={len(st['cola_tarjetas'])}, presupuesto={presupuesto_restante():.1f}s): "
            f"{str(cand.get('titulo') or cand.get('info') or '')[:100]}"
        )
        href_c = str(cand.get("href") or "").strip()
        if href_c:
            st["fase"] = "tarjeta_detalle"
            page.load(QUrl(href_c))
            return
        if st["tarjetas_inspeccionadas"] > 1:
            st["fase"] = "volviendo_resultados"
            st["esperando_back_tarjeta"] = cand
            if hasattr(page, "back"):
                page.back()
            elif st.get("url_resultados"):
                page.load(QUrl(st["url_resultados"]))
            else:
                st["fase"] = "detalle"
                page.runJavaScript(
                    f"{JS_CLICK_CARD_INDEX}({json.dumps({'index': cand.get('index', 0)})})",
                    lambda r: QTimer.singleShot(2000, lambda: recolectar_docs_detalle(0))
                    if r == "CLICKED" else abrir_siguiente_tarjeta(),
                )
            return
        st["fase"] = "detalle"
        page.runJavaScript(
            f"{JS_CLICK_CARD_INDEX}({json.dumps({'index': cand.get('index', 0)})})",
            lambda r: QTimer.singleShot(2000, lambda: recolectar_docs_detalle(0))
            if r == "CLICKED" else abrir_siguiente_tarjeta(),
        )

    def hacer_backtracking(motivo, detalle=""):
        if motivo == "sin_providencia_suelta" and detalle:
            st["ultimo_msg_sin_providencia"] = str(detalle)
        actual = st.get("tarjeta_actual") or {}
        st["historial_tarjetas"].append({
            "tarjeta": int(st.get("tarjetas_inspeccionadas") or 0),
            "titulo": str(actual.get("titulo") or "")[:100],
            "motivo": motivo,
            "detalle": str(detalle or "")[:180],
        })
        if presupuesto_agotado():
            abortar_por_presupuesto("backtracking")
            return True
        if int(st.get("tarjetas_inspeccionadas") or 0) >= MAX_TARJETAS_TOTAL_SESION:
            return False
        if st["cola_tarjetas"]:
            log(f"Backtracking por '{motivo}'; probando siguiente tarjeta (quedan {len(st['cola_tarjetas'])})...")
            abrir_siguiente_tarjeta()
            return True
        if _intentar_ampliar_busqueda_tarjetas():
            return True
        return False

    def revisar_resultados_filtro(intentos=0, con_fechas=True, pagina=1):
        if st["done"]:
            return
        if presupuesto_agotado():
            abortar_por_presupuesto("resultados_portal")
            return
        js = f"{JS_FIND_CARD}({json.dumps({'fecha_obj': fecha_obj, 'pagina': pagina})})"
        def tras_cards(raw):
            if st["done"]:
                return
            if presupuesto_agotado():
                abortar_por_presupuesto("resultados_portal")
                return
            try:
                data = json.loads(raw or "{}")
            except Exception:
                data = {}
            if data.get("clicked_cat"):
                st["cat_clicks"] = int(st.get("cat_clicks", 0)) + 1
                if st["cat_clicks"] <= 2:
                    log("Entrando en categoría 'Notificaciones por Estados'...")
                    QTimer.singleShot(2200, lambda: revisar_resultados_filtro(0, con_fechas, pagina))
                elif con_fechas and (fecha_obj or fecha_detectada):
                    if presupuesto_restante() < MARGEN_VENTANA_ADICIONAL_SEGUNDOS:
                        abortar_por_presupuesto("ventana_adicional")
                        return
                    log("Sin resultados tras entrar en categoría; reintentando BUSCAR sin filtro de fechas...")
                    aplicar_fechas_y_buscar(usar_fechas=False)
                else:
                    terminar(MENSAJE_ESTADOS_NO_LEIDOS)
                return
            if data.get("count", 0) > 0:
                cards = data.get("cards") if isinstance(data.get("cards"), list) else []
                if not cards and data.get("matched"):
                    # Compatibilidad con respuestas legacy de 1 tarjeta ya clickeada
                    st["tarjetas_inspeccionadas"] = 1
                    log(f"Abriendo detalle (pág {pagina}): {str(data.get('info', ''))[:100]}")
                    QTimer.singleShot(2000, recolectar_docs_detalle)
                    return
                st["url_resultados"] = str(data.get("url_actual") or st.get("url_resultados") or "")
                hay_match_fecha = True
                if fecha_obj:
                    f_es = ""
                    try:
                        f_es = datetime.strptime(fecha_obj, "%Y-%m-%d").strftime("%d/%m/%Y")
                    except ValueError:
                        pass
                    hay_match_fecha = any(
                        fecha_obj in str(c.get("info") or "")
                        or fecha_obj in str(c.get("fecha") or "")
                        or (f_es and (f_es in str(c.get("info") or "") or f_es in str(c.get("fecha") or "")))
                        for c in cards
                    )
                _, _, estados_num_proc = _extraer_pistas_tarjetas(proc)
                hay_match_estado = bool(estados_num_proc) and any(
                    bool(
                        {
                            m.group(1)
                            for m in _RE_NUM_ESTADO.finditer(
                                _norm(f"{c.get('titulo') or ''} {c.get('info') or ''}")
                            )
                        }
                        & estados_num_proc
                    )
                    for c in cards
                )
                if (
                    fecha_obj
                    and not hay_match_fecha
                    and not hay_match_estado
                    and data.get("has_next")
                    and pagina < 4
                    and presupuesto_restante() >= MARGEN_VENTANA_ADICIONAL_SEGUNDOS
                ):
                    st["tarjetas_acumuladas"].extend(cards)
                    log(f"Fecha {fecha_obj} no está en pág {pagina}; pasando a pág {pagina + 1}...")
                    page.runJavaScript(
                        JS_CLICK_NEXT_PAGE,
                        lambda _: QTimer.singleShot(1800, lambda: revisar_resultados_filtro(0, con_fechas, pagina + 1)),
                    )
                    return
                todas = list(cards) + list(st.get("tarjetas_acumuladas") or [])
                fecha_ord = fecha_detectada if st.get("modo_busqueda_fechas") == "fecha_detectada" else fecha_obj
                ordenadas = _ordenar_tarjetas_candidatas(
                    todas, proc, fecha_obj=fecha_ord, max_tarjetas=MAX_TARJETAS_TOTAL_SESION
                )
                nuevas = [c for c in ordenadas if _clave_tarjeta(c) not in st["tarjetas_visitadas_claves"]]
                if not nuevas:
                    if st.get("tarjetas_inspeccionadas", 0) > 0:
                        if _intentar_ampliar_busqueda_tarjetas():
                            return
                        finalizar_cola_agotada()
                    else:
                        terminar(f"No encontré publicación del despacho con fecha {fecha_obj}.")
                    return
                cupo_restante = max(0, MAX_TARJETAS_TOTAL_SESION - int(st.get("tarjetas_inspeccionadas") or 0))
                if cupo_restante <= 0:
                    finalizar_cola_agotada()
                    return
                nuevas = nuevas[:cupo_restante]
                st["cola_tarjetas"] = nuevas[:MAX_TARJETAS_CANDIDATAS]
                st["tarjetas_reserva"] = nuevas[MAX_TARJETAS_CANDIDATAS:]
                log(
                    f"Cola de tarjetas candidatas preparada ({len(st['cola_tarjetas'])} activas, "
                    f"{len(st['tarjetas_reserva'])} reserva)."
                )
                abrir_siguiente_tarjeta()
            elif intentos < 6:
                QTimer.singleShot(1200, lambda: revisar_resultados_filtro(intentos + 1, con_fechas, pagina))
            elif con_fechas and (fecha_obj or fecha_detectada):
                if presupuesto_restante() < MARGEN_VENTANA_ADICIONAL_SEGUNDOS:
                    if st.get("tarjetas_inspeccionadas", 0) > 0:
                        finalizar_cola_agotada()
                    else:
                        abortar_por_presupuesto("ventana_adicional")
                    return
                if (
                    st.get("modo_busqueda_fechas") == "fecha_obj"
                    and fecha_detectada
                    and fecha_detectada != fecha_obj
                    and "fecha_detectada" not in st["busquedas_intentadas"]
                ):
                    log("0 tarjetas con fecha_obj; reintentando BUSCAR alrededor de fecha_detectada...")
                    aplicar_fechas_y_buscar(usar_fechas=True, modo_busqueda="fecha_detectada")
                else:
                    log("0 tarjetas con filtro de fecha; reintentando BUSCAR sin filtro de fechas...")
                    aplicar_fechas_y_buscar(usar_fechas=False, modo_busqueda="sin_fechas")
            else:
                if st.get("tarjetas_inspeccionadas", 0) > 0:
                    finalizar_cola_agotada()
                else:
                    terminar(MENSAJE_ESTADOS_NO_LEIDOS)
        page.runJavaScript(js, tras_cards)

    def recolectar_docs_detalle(intentos=0):
        if st["done"]:
            return
        if presupuesto_agotado():
            abortar_por_presupuesto("detalle_tarjeta")
            return
        def tras_docs(raw):
            if st["done"]:
                return
            if presupuesto_agotado():
                abortar_por_presupuesto("detalle_tarjeta")
                return
            docs, estado_dom = _parsear_respuesta_collect_docs(raw, base_url_defecto=URL_INICIO)
            if estado_dom.get("perdida_contexto"):
                st["despacho_confirmado"] = False
                mot_ctx = str(estado_dom.get("motivo_contexto") or "fuera_de_detalle")
                if mot_ctx == "navegacion_search":
                    st["nav_search"] = int(st.get("nav_search") or 0) + 1
                log(f"Pérdida de contexto en detalle ({mot_ctx}); degradando despacho_confirmado=False.", nivel="WARN")
                if hacer_backtracking("perdida_contexto", f"Se perdió el contexto de detalle ({mot_ctx})."):
                    return
                finalizar_cola_agotada(f"Se perdió el contexto de detalle ({mot_ctx}) antes de recolectar documentos.")
                return
            tabla_vacia = descarga_providencias_capas.tabla_portal_vacia(estado_dom)
            cargando_dom = bool(estado_dom.get("cargando"))
            max_reintentos_vacia = (
                MAX_REINTENTOS_TABLA_VACIA
                if (st["busqueda_interna_hecha"] or st["docs_tabla"] or not cargando_dom)
                else 6
            )
            if not docs and tabla_vacia:
                if st["docs_tabla"]:
                    log("Tabla sin más filas tras recolección previa; uso los documentos acumulados.")
                else:
                    log("Tabla de publicación explícitamente vacía (corte inmediato).")
                    if hacer_backtracking("tabla_vacia", "Tabla DataTable cargó vacía (0 registros)."):
                        return
                    finalizar_cola_agotada("Abrí el detalle de la publicación pero la tabla cargó vacía (0 registros).")
                    return
            elif not docs and intentos < max_reintentos_vacia and not presupuesto_agotado(margen=2.0):
                QTimer.singleShot(1200, lambda: recolectar_docs_detalle(intentos + 1))
                return
            if not docs and st["docs_tabla"]:
                log("El filtro o paginación dejó la tabla vacía; uso la lista acumulada de documentos.")
            elif not docs:
                if hacer_backtracking("sin_documentos", "No aparecieron adjuntos en la tarjeta."):
                    return
                finalizar_cola_agotada("Abrí el detalle de la publicación pero no aparecieron PDFs adjuntos.")
                return

            vistos = {(d.get("href", ""), d["nombre"]) for d in st["docs_tabla"]}
            for d in docs:
                clave_d = (d.get("href", ""), d["nombre"])
                if clave_d not in vistos:
                    st["docs_tabla"].append(d)
                    vistos.add(clave_d)

            st["dt_paginas_recorridas"] = max(int(st.get("dt_paginas_recorridas") or 0), int(st.get("dt_pagina") or 1))
            st["dt_paginas_total"] = int(st.get("dt_paginas_total") or 0) + 1

            despacho_confirmado = bool(st.get("despacho_confirmado"))
            modo_largo = descarga_providencias_capas.modo_radicado_es_largo(proc)
            permitir_corto = descarga_providencias_capas.permitir_match_corto(
                proc, despacho_confirmado=despacho_confirmado
            )
            ya_esta_auto = any(
                bool(_coincide_radicado_archivo(d["nombre"], rad, permitir_corto=permitir_corto, proc=proc))
                and not es_documento_estado_general(d["nombre"])
                for d in st["docs_tabla"]
            )

            firma_pag = tuple((d.get("href", ""), d.get("nombre", "")) for d in docs)
            firma_repetida = bool(firma_pag and firma_pag in st["dt_firmas_pagina"])
            if firma_pag:
                st["dt_firmas_pagina"].add(firma_pag)
            dt_has_next = bool(estado_dom.get("dt_has_next"))

            if (
                not ya_esta_auto
                and not st["busqueda_interna_hecha"]
                and dt_has_next
                and not firma_repetida
                and int(st.get("dt_pagina") or 1) < MAX_PAGINAS_DT_DETALLE
                and not presupuesto_agotado(margen=4.0)
            ):
                st["dt_pagina"] = int(st.get("dt_pagina") or 1) + 1
                log(
                    f"Paginando DataTable del detalle -> página {st['dt_pagina']}/{MAX_PAGINAS_DT_DETALLE} "
                    f"(docs acumulados={len(st['docs_tabla'])}, presupuesto={presupuesto_restante():.1f}s)..."
                )

                def tras_next_dt(res_next):
                    if st["done"]:
                        return
                    if presupuesto_agotado():
                        abortar_por_presupuesto("paginacion_dt")
                        return
                    if res_next == "CONTEXT_LOST":
                        st["despacho_confirmado"] = False
                        try:
                            url_now = page.url().toString() if hasattr(page, "url") else ""
                        except Exception:
                            url_now = ""
                        if _url_fuera_de_detalle(url_now):
                            st["nav_search"] = int(st.get("nav_search") or 0) + 1
                        log("Pérdida de contexto al paginar DataTable del detalle.", nivel="WARN")
                        if hacer_backtracking("perdida_contexto", "Se perdió el contexto de detalle al paginar."):
                            return
                        finalizar_cola_agotada("Se perdió el contexto de detalle al paginar DataTable.")
                        return
                    if res_next == "CLICKED":
                        QTimer.singleShot(800, lambda: recolectar_docs_detalle(0))
                        return
                    # Botón Next deshabilitado o no encontrado: continuar con lo recolectado
                    st["dt_pagina"] = MAX_PAGINAS_DT_DETALLE
                    recolectar_docs_detalle(0)

                page.runJavaScript(JS_NEXT_DOCS_PAGE, tras_next_dt)
                return

            solo_estados_sin_paginar = (
                bool(st["docs_tabla"])
                and len(st["docs_tabla"]) < 10
                and not dt_has_next
                and all(es_documento_estado_general(d["nombre"]) for d in st["docs_tabla"])
                and not st["busqueda_interna_hecha"]
            )
            if not solo_estados_sin_paginar and not ya_esta_auto and not presupuesto_agotado(margen=4.0):
                if modo_largo:
                    # En modo Largo no dependemos de filtrar 23 dígitos crudos (falla si hay guiones/espacios).
                    # Solo si el DataTable excedió MAX_PAGINAS_DT_DETALLE usamos el consecutivo para acotar filas,
                    # manteniendo Blindaje 1 (confinado a DataTables) y Blindaje 3 (validar_identidad_procesal_pdf).
                    termino_acote = filtros.get("consecutivo") or filtros.get("consecutivo_sin_ceros")
                    if dt_has_next and not st["busqueda_interna_hecha"] and termino_acote:
                        st["busqueda_interna_hecha"] = True
                        log(f"DataTable >{MAX_PAGINAS_DT_DETALLE} págs en modo Largo; acotando por consecutivo dentro del DataTable confirmado...")
                        page.runJavaScript(
                            f"{JS_FILTER_DOCS}({json.dumps(termino_acote)})",
                            lambda ok: QTimer.singleShot(1800 if ok else 300, lambda: recolectar_docs_detalle(0))
                        )
                        return
                else:
                    termino_filtro = filtros.get("consecutivo_sin_ceros") or filtros.get("consecutivo")
                    if not st["busqueda_interna_hecha"] and termino_filtro:
                        st["busqueda_interna_hecha"] = True
                        log("Filtrando tabla DataTable interna (consecutivo)...")
                        page.runJavaScript(
                            f"{JS_FILTER_DOCS}({json.dumps(termino_filtro)})",
                            lambda ok: QTimer.singleShot(1800 if ok else 300, lambda: recolectar_docs_detalle(0))
                        )
                        return
                    if st["busqueda_interna_hecha"] and not st.get("busqueda_nombre_hecha"):
                        ap_toks = [w for w in _norm(proc.get("nombre", "")).split() if len(w) >= 4]
                        if ap_toks:
                            st["busqueda_nombre_hecha"] = True
                            log("Filtrando tabla DataTable interna por parte...")
                            page.runJavaScript(
                                f"{JS_FILTER_DOCS}({json.dumps(ap_toks[-1])})",
                                lambda ok: QTimer.singleShot(1800 if ok else 300, lambda: recolectar_docs_detalle(0))
                            )
                            return
            log(
                f"Documentos recolectados ({len(st['docs_tabla'])}, págs_dt={st['dt_paginas_recorridas']}): "
                f"{[d['nombre'] for d in st['docs_tabla'][:25]]}"
            )
            estado_doc = next((d for d in st["docs_tabla"] if es_documento_estado_general(d["nombre"])), None)
            if estado_doc:
                tmp_est = os.path.join(tmp_estado_dir.name, "estado_rama.pdf")
                bajar_archivo(
                    estado_doc["href"],
                    tmp_est,
                    lambda ok: procesar_estado_y_elegir_auto(tmp_est if ok else ""),
                    solo_pdf=True,
                )
            else:
                procesar_estado_y_elegir_auto("")
        page.runJavaScript(JS_COLLECT_DOCS, tras_docs)

    def procesar_estado_y_elegir_auto(ruta_est):
        anotacion, fila = "", ""
        estado_pdf_leido = False
        if ruta_est and os.path.exists(ruta_est):
            val_est = descarga_providencias_capas.validar_archivo_descargado(ruta_est, nombre_sugerido="estado_rama.pdf")
            if not (val_est.get("valido") and val_est.get("formato") == "pdf"):
                log(f"Estado temporal descartado: {val_est.get('motivo', 'invalido')}", nivel="WARN")
                try:
                    os.remove(ruta_est)
                except OSError:
                    pass
                ruta_est = ""
        if ruta_est and os.path.exists(ruta_est):
            txt_est = leer_pdf_completo(ruta_est)
            verif_desp = verificar_despacho_estado(txt_est, proc)
            if not verif_desp.get("ok"):
                mot_desp = verif_desp.get("motivo") or f"El estado leído corresponde a '{verif_desp.get('despacho_leido', '')}'."
                if hacer_backtracking("despacho_distinto", mot_desp):
                    return
                terminar(mot_desp)
                return
            estado_pdf_leido = True
            anotacion, fila = extraer_pista_desde_estado(txt_est, rad, proc.get("nombre", ""))
            log(f"Pista en tabla de estado: anotacion='{anotacion}' | fila='{fila[:140]}'")

        nombres_visibles = [d["nombre"] for d in st["docs_tabla"]]
        candidatos_sueltos = [d for d in st["docs_tabla"] if not es_documento_estado_general(d["nombre"])]
        despacho_confirmado = bool(st.get("despacho_confirmado") or estado_pdf_leido)
        permitir_corto = descarga_providencias_capas.permitir_match_corto(
            proc, despacho_confirmado=despacho_confirmado
        )

        # Capa 2: si no apareció auto suelto para el radicado, extraer /URI embebidos del PDF de Estado
        tiene_auto_suelto_rad = any(
            bool(_coincide_radicado_archivo(d["nombre"], rad, permitir_corto=permitir_corto, proc=proc))
            for d in candidatos_sueltos
        )
        if ruta_est and os.path.exists(ruta_est) and not tiene_auto_suelto_rad:
            uris_pdf = descarga_providencias_capas.extraer_uris_pdf_estado(
                ruta_est, rad, proc.get("nombre", ""), permitir_corto=permitir_corto
            )
            min_prio = 30 if str(fila or "").strip() else 60
            urls_ya = {str(d.get("href") or "").strip() for d in candidatos_sueltos}
            agregados_uri = 0
            for idx_u, u_item in enumerate(uris_pdf):
                prio_u = int(u_item.get("prioridad") or 0)
                url_u = str(u_item.get("url") or "").strip()
                if prio_u < min_prio or not url_u or url_u in urls_ya:
                    continue
                nom_u = descarga_providencias_capas._decodificar_nombre_url(url_u) or f"auto_{rad}_{idx_u + 1}.pdf"
                if not os.path.splitext(nom_u.lower())[1]:
                    nom_u += ".pdf"
                candidatos_sueltos.append({
                    "nombre": nom_u,
                    "href": url_u,
                    "tipo_fuente": str(u_item.get("tipo_fuente") or "directo"),
                    "origen_uri_pdf": True,
                    "prioridad_uri": prio_u,
                    "texto_cercano": str(u_item.get("texto_cercano") or ""),
                })
                urls_ya.add(url_u)
                agregados_uri += 1
            if agregados_uri:
                log(f"URIs extraídos desde PDF de Estado para rad={rad}: {agregados_uri} candidato(s).")

        hay_uri_rad_alto = any(
            bool(c.get("origen_uri_pdf")) and int(c.get("prioridad_uri") or 0) >= 60
            for c in candidatos_sueltos
        )
        if not hay_uri_rad_alto and _debe_abortar_radicado_ausente_en_estado(
            estado_pdf_leido,
            fila,
            candidatos_sueltos,
            rad,
            despacho_confirmado=despacho_confirmado,
            proc=proc,
        ):
            mot_ausente = f"El proceso con radicado {rad} no aparece en esta publicación/estado del despacho."
            if hacer_backtracking("radicado_ausente", mot_ausente):
                return
            st["radicado_no_en_estado"] = True
            finalizar_cola_agotada(mot_ausente)
            return

        if not candidatos_sueltos:
            msg_sin = mensaje_sin_providencia_suelta(
                proc,
                filtros=filtros,
                archivos_visibles=nombres_visibles,
                anotacion=anotacion,
            )
            if hacer_backtracking("sin_providencia_suelta", msg_sin):
                return
            st["sin_providencia_suelta"] = True
            finalizar_cola_agotada(msg_sin)
            return

        mejor_doc, mejor_pts = _seleccionar_mejor_auto(
            candidatos_sueltos,
            rad,
            proc,
            anotacion=anotacion,
            palabras_extra=palabras_extra,
            despacho_confirmado=despacho_confirmado,
        )

        if not mejor_doc or mejor_pts < 40:
            msg_sin = mensaje_sin_providencia_suelta(
                proc,
                filtros=filtros,
                archivos_visibles=nombres_visibles,
                anotacion=anotacion,
            )
            st["ultimo_msg_sin_providencia"] = msg_sin
            if hacer_backtracking("sin_providencia_suelta", msg_sin):
                return
            st["sin_providencia_suelta"] = True
            finalizar_cola_agotada(msg_sin)
            return

        ruta_final = _construir_nombre_destino(proc, fecha_obj, mejor_doc["nombre"])
        preferir_http = bool(
            mejor_doc.get("origen_uri_pdf")
            or mejor_doc.get("tipo_fuente") in ("sharepoint", "onedrive", "gdrive")
        )

        def al_bajar_auto(ok):
            if not ok:
                etq_doc = "PDF válido" if str(mejor_doc.get("nombre") or "").lower().endswith(".pdf") else "documento válido"
                mot_dl = f"Encontré '{mejor_doc['nombre']}', pero el portal no entregó un {etq_doc}."
                try:
                    if hacer_backtracking("descarga_fallida", mot_dl):
                        return
                except NameError:
                    pass
                terminar(mot_dl)
                return
            val_final = descarga_providencias_capas.validar_archivo_descargado(
                ruta_final, nombre_sugerido=os.path.basename(ruta_final)
            )
            if not val_final.get("valido"):
                if os.path.exists(ruta_final):
                    try:
                        os.remove(ruta_final)
                    except OSError:
                        pass
                detalle = f" ({val_final.get('motivo')})" if val_final.get("motivo") else ""
                mot_val = f"Encontré '{mejor_doc['nombre']}', pero no superó validación{detalle}."
                if hacer_backtracking("validacion_fallida", mot_val):
                    return
                terminar(mot_val)
                return
            if val_final.get("formato") == "pdf":
                val_id = descarga_providencias_capas.validar_identidad_procesal_pdf(ruta_final, proc, rad)
                if not val_id.get("ok"):
                    if os.path.exists(ruta_final):
                        try:
                            os.remove(ruta_final)
                        except OSError:
                            pass
                    mot_id = f"PDF '{mejor_doc['nombre']}' rechazado por identidad procesal ({val_id.get('motivo')})."
                    log(mot_id, nivel="WARN")
                    if hacer_backtracking("identidad_procesal_invalida", mot_id):
                        return
                    terminar(mot_id)
                    return
            capa_res = "capa_c_uri_estado" if mejor_doc.get("origen_uri_pdf") else "capa_c_portal"
            st["resultado"] = _construir_resultado_exito(
                proc,
                rad,
                fecha_obj,
                ruta_final,
                mejor_doc["nombre"],
                anotacion=anotacion,
                fila=fila,
                modo="incognito",
                capa_resuelta=capa_res,
                capas_intentadas=st.get("capas_intentadas"),
                formato=val_final.get("formato") or st.get("formato_descargado", "pdf"),
                tarjetas_inspeccionadas=st.get("tarjetas_inspeccionadas", 0),
                nav_search=st.get("nav_search", 0),
            )
            st["resultado"]["paginas_dt_recorridas"] = int(st.get("dt_paginas_total") or 0)
            terminar("")

        bajar_archivo(mejor_doc["href"], ruta_final, al_bajar_auto, solo_pdf=False, preferir_http=preferir_http)

    def on_load_inicio(ok):
        if st["done"]:
            return
        if presupuesto_agotado():
            abortar_por_presupuesto("carga_pagina")
            return
        if st["fase"] == "tarjeta_detalle":
            if not ok:
                if hacer_backtracking("carga_tarjeta_fallida", "No se pudo abrir la tarjeta candidata."):
                    return
                finalizar_cola_agotada("No se pudo abrir el detalle de la tarjeta candidata.")
                return
            st["fase"] = "detalle"
            QTimer.singleShot(1000, lambda: recolectar_docs_detalle(0))
            return
        if st["fase"] == "volviendo_resultados":
            cand_pend = st.get("esperando_back_tarjeta")
            st["esperando_back_tarjeta"] = None
            st["fase"] = "detalle"
            if not ok or not cand_pend:
                abrir_siguiente_tarjeta()
                return
            page.runJavaScript(
                f"{JS_CLICK_CARD_INDEX}({json.dumps({'index': cand_pend.get('index', 0)})})",
                lambda r: QTimer.singleShot(2000, lambda: recolectar_docs_detalle(0))
                if r == "CLICKED" else abrir_siguiente_tarjeta(),
            )
            return
        if st["fase"] == "directo_detalle":
            if not ok:
                terminar("No se pudo abrir el enlace verificado de la publicación.")
                return
            st["fase"] = "detalle"
            QTimer.singleShot(1000, recolectar_docs_detalle)
            return
        if st["fase"] != "inicio":
            return
        if not ok:
            st["intentos_inicio"] = int(st.get("intentos_inicio", 0)) + 1
            if st["intentos_inicio"] < 3 and not presupuesto_agotado(margen=8.0):
                st["recargado"] = True
                espera_ms = int(
                    round(
                        resiliencia.calcular_backoff(
                            st["intentos_inicio"], base_delay=1.5, factor_backoff=2.0, max_delay=6.0
                        )
                        * 1000
                    )
                )
                QTimer.singleShot(espera_ms, lambda: page.load(QUrl(URL_INICIO)))
                return
            terminar("No se pudo abrir Publicaciones Procesales en modo incógnito.")
            return
        st["fase"] = "filtrando"
        QTimer.singleShot(1000, ejecutar_paso_filtro)

    def _verificar_timeout_duro():
        if not st["done"] and presupuesto_agotado():
            abortar_por_presupuesto("limite_global")

    page.loadFinished.connect(on_load_inicio)
    ms_timeout_duro = max(50, int(round(max(0.0, presupuesto_restante()) * 1000)) + 100)
    QTimer.singleShot(ms_timeout_duro, _verificar_timeout_duro)
    try:
        if presupuesto_agotado():
            abortar_por_presupuesto("inicio")
        elif es_directo_pdf:
            nombre_url = _nombre_desde_url_portal(enlace_directo_norm, fallback="auto_rama.pdf") or "auto_rama.pdf"
            ruta_final = _construir_nombre_destino(proc, fecha_obj, nombre_url)

            def al_bajar_directo(ok):
                if not ok:
                    terminar(f"No se pudo descargar el enlace verificado '{nombre_url}'.")
                    return
                val_final = descarga_providencias_capas.validar_archivo_descargado(
                    ruta_final, nombre_sugerido=os.path.basename(ruta_final)
                )
                if not val_final.get("valido"):
                    if os.path.exists(ruta_final):
                        try:
                            os.remove(ruta_final)
                        except OSError:
                            pass
                    detalle = f" ({val_final.get('motivo')})" if val_final.get("motivo") else ""
                    terminar(f"El enlace verificado '{nombre_url}' no entregó un documento válido{detalle}.")
                    return
                if val_final.get("formato") == "pdf":
                    val_id = descarga_providencias_capas.validar_identidad_procesal_pdf(ruta_final, proc, rad)
                    if not val_id.get("ok"):
                        if os.path.exists(ruta_final):
                            try:
                                os.remove(ruta_final)
                            except OSError:
                                pass
                        terminar(
                            f"El enlace verificado '{nombre_url}' no corresponde a este proceso ({val_id.get('motivo')})."
                        )
                        return
                st["resultado"] = _construir_resultado_exito(
                    proc,
                    rad,
                    fecha_obj,
                    ruta_final,
                    nombre_url,
                    anotacion="",
                    fila="",
                    modo="incognito",
                    capa_resuelta="capa_a_chromium",
                    capas_intentadas=st.get("capas_intentadas"),
                    formato=val_final.get("formato") or st.get("formato_descargado", "pdf"),
                    tarjetas_inspeccionadas=0,
                    nav_search=st.get("nav_search", 0),
                )
                terminar("")

            QTimer.singleShot(0, lambda: bajar_archivo(enlace_directo_norm, ruta_final, al_bajar_directo, solo_pdf=False))
        elif enlace_directo_norm:
            page.load(QUrl(enlace_directo_norm))
        else:
            page.load(QUrl(URL_INICIO))
        if not st["done"]:
            app.exec()
        if st["resultado"]:
            res_final = st["resultado"]
        elif st.get("timeout_presupuesto"):
            motivo_err = st["err"] or (
                f"Presupuesto de tiempo ({int(round(presupuesto_seg))}s) agotado sin hallar providencia descargable."
            )
            diag = degradacion_servicios.diagnosticar_fallo_externo(motivo_err, servicio="descarga")
            chk = _guardar_checkpoint_seguro(
                f"descargar_rama:{rad}",
                servicio="descarga",
                pendientes=[rad],
                completados=[],
                diagnostico=diag,
                contexto={"radicado": rad, "fecha_objetivo": fecha_obj, "consulta": str(palabras_extra or "")[:200]},
            )
            res_final = {
                "ok": False,
                "timeout_presupuesto": True,
                "presupuesto_segundos": round(presupuesto_seg, 2),
                "tiempo_transcurrido_segundos": round(
                    max(0.0, time.monotonic() - float(st.get("inicio_ts") or ahora_mono)), 2
                ),
                "degradado": True,
                "reanudable": True,
                "operacion_id": f"descargar_rama:{rad}",
                "radicado": rad,
                "tarjetas_inspeccionadas": int(st.get("tarjetas_inspeccionadas") or 0),
                "paginas_dt_recorridas": int(st.get("dt_paginas_total") or 0),
                "nav_search": int(st.get("nav_search") or 0),
                "capas_intentadas": list(st.get("capas_intentadas") or []),
                "ventanas_intentadas": sorted(str(x) for x in (st.get("busquedas_intentadas") or set())),
                "detalle_tarjetas": list(st.get("historial_tarjetas") or []),
                "causa_real": motivo_err,
                "mensaje": motivo_err,
                "mensaje_usuario": motivo_err,
                "diagnostico": diag,
                "checkpoint": chk,
            }
        elif st.get("radicado_no_en_estado"):
            _limpiar_checkpoint_seguro(f"descargar_rama:{rad}")
            motivo_ausente = st["err"] or f"El proceso con radicado {rad} no aparece en esta publicación/estado del despacho."
            res_final = {
                "ok": False,
                "radicado_no_en_estado": True,
                "sin_providencia_suelta": False,
                "degradado": False,
                "reanudable": False,
                "radicado": rad,
                "tarjetas_inspeccionadas": int(st.get("tarjetas_inspeccionadas") or 0),
                "paginas_dt_recorridas": int(st.get("dt_paginas_total") or 0),
                "nav_search": int(st.get("nav_search") or 0),
                "capas_intentadas": list(st.get("capas_intentadas") or []),
                "detalle_tarjetas": list(st.get("historial_tarjetas") or []),
                "causa_real": motivo_ausente,
                "mensaje": motivo_ausente,
                "mensaje_usuario": motivo_ausente,
            }
        elif st.get("sin_providencia_suelta"):
            _limpiar_checkpoint_seguro(f"descargar_rama:{rad}")
            motivo_claro = st["err"] or mensaje_sin_providencia_suelta(proc, filtros=filtros)
            res_final = {
                "ok": False,
                "sin_providencia_suelta": True,
                "degradado": False,
                "reanudable": False,
                "radicado": rad,
                "tarjetas_inspeccionadas": int(st.get("tarjetas_inspeccionadas") or 0),
                "paginas_dt_recorridas": int(st.get("dt_paginas_total") or 0),
                "nav_search": int(st.get("nav_search") or 0),
                "capas_intentadas": list(st.get("capas_intentadas") or []),
                "detalle_tarjetas": list(st.get("historial_tarjetas") or []),
                "causa_real": motivo_claro,
                "mensaje": motivo_claro,
                "mensaje_usuario": motivo_claro,
            }
        else:
            motivo_err = st["err"] or "No se pudo completar la descarga."
            diag = degradacion_servicios.diagnosticar_fallo_externo(motivo_err, servicio="descarga")
            chk = _guardar_checkpoint_seguro(
                f"descargar_rama:{rad}",
                servicio="descarga",
                pendientes=[rad],
                completados=[],
                diagnostico=diag,
                contexto={"radicado": rad, "fecha_objetivo": fecha_obj, "consulta": str(palabras_extra or "")[:200]},
            )
            res_final = {
                "ok": False,
                "degradado": True,
                "reanudable": True,
                "operacion_id": f"descargar_rama:{rad}",
                "radicado": rad,
                "tarjetas_inspeccionadas": int(st.get("tarjetas_inspeccionadas") or 0),
                "paginas_dt_recorridas": int(st.get("dt_paginas_total") or 0),
                "nav_search": int(st.get("nav_search") or 0),
                "capas_intentadas": list(st.get("capas_intentadas") or []),
                "detalle_tarjetas": list(st.get("historial_tarjetas") or []),
                "causa_real": diag["causa_real"],
                "mensaje": f"{motivo_err} ({diag['causa_real']})",
                "mensaje_usuario": diag["mensaje_usuario"],
                "diagnostico": diag,
                "checkpoint": chk,
            }
    finally:
        st["done"] = True
        for ruta_tmp in list(st.get("tmps_activos") or ()):
            try:
                if ruta_tmp and os.path.exists(ruta_tmp):
                    os.remove(ruta_tmp)
            except OSError:
                pass
        try:
            tmp_estado_dir.cleanup()
        except Exception:
            pass
        try:
            page.loadFinished.disconnect(on_load_inicio)
        except Exception:
            pass
        try:
            profile.downloadRequested.disconnect(on_download)
        except Exception:
            pass
        st.clear()
        try:
            if page is not None and shiboken6.isValid(page):
                try:
                    page.triggerAction(QWebEnginePage.WebAction.Stop)
                except Exception:
                    pass
                shiboken6.delete(page)
            app.sendPostedEvents(None, QEventLoop.ProcessEventsFlag.DeferredDeletion)
            app.processEvents()
            if profile is not None and shiboken6.isValid(profile):
                shiboken6.delete(profile)
            app.sendPostedEvents(None, QEventLoop.ProcessEventsFlag.DeferredDeletion)
            app.processEvents()
        except Exception:
            pass
        page = None
        profile = None
    return res_final

def registrar_descarga_probatoria(
    radicado,
    ruta_archivo,
    nombre_doc="",
    fecha_publicacion="",
    descripcion="",
    raiz_casos=None,
):
    """Indexa la providencia descargada en carpeta probatoria y retorna alertas de términos del proceso."""
    if _en_modo_aislado() and raiz_casos is None:
        return {
            "registro_probatorio": None,
            "carpeta_probatoria": None,
            "alertas_terminos": [],
            "semaforo": None,
        }
    registro_prob = None
    try:
        import carpeta_probatoria
        registro_prob = carpeta_probatoria.registrar_documento(
            radicado,
            ruta_archivo,
            nombre=nombre_doc or os.path.basename(str(ruta_archivo)),
            categoria="autos",
            fecha_actuacion=str(fecha_publicacion or ""),
            fuente="descargar_rama",
            descripcion=str(descripcion or ""),
            raiz_casos=raiz_casos,
        )
    except Exception:
        registro_prob = None
    try:
        estado = terminos_rama.estado_alerta_y_carpeta_proceso(
            radicado,
            crear_carpeta=True,
            raiz_casos=raiz_casos,
        )
    except Exception:
        estado = {"alertas_terminos": [], "carpeta_probatoria": None, "semaforo": None}
    return {
        "registro_probatorio": registro_prob,
        "carpeta_probatoria": estado.get("carpeta_probatoria"),
        "alertas_terminos": estado.get("alertas_terminos") or [],
        "semaforo": estado.get("semaforo"),
    }


def _coincide_radicado_23_normalizado(texto, radicado):
    """Retorna True si `texto` contiene el radicado de 23 dígitos tolerando separadores (-, _, ., espacios)."""
    rad_digs = re.sub(r"\D", "", str(radicado or ""))
    if len(rad_digs) != 23 or not texto:
        return False
    for m in _PATRON_RAD_23_FLEX.finditer(str(texto)):
        if re.sub(r"\D", "", m.group(0)) == rad_digs:
            return True
    return False


def _coincide_radicado_archivo(nombre_archivo, radicado, permitir_corto=True, proc=None):
    """Retorna 'completo' | 'corto' | '' si nombre_archivo corresponde al radicado (vía radicado_flexible)."""
    txt = str(nombre_archivo or "").strip()
    rad_str = str(radicado or "").strip()
    if not txt or not rad_str:
        return ""
    if _coincide_radicado_23_normalizado(txt, rad_str):
        return "completo"
    nivel = radicado_flexible.coincide(txt, rad_str)
    if nivel == "completo":
        return "completo"
    if nivel == "corto":
        return "corto" if permitir_corto else ""
    if radicado_flexible.crear_reglas(rad_str) is None:
        if re.search(rf"(?<!\d){re.escape(_norm(rad_str))}(?!\d)", _norm(txt)):
            return "completo"
    return ""


def _seleccionar_mejor_auto(
    candidatos_sueltos,
    radicado,
    proc,
    anotacion="",
    palabras_extra="",
    despacho_confirmado=True,
):
    """Puntúa y selecciona el mejor PDF de providencia suelta para el proceso."""
    pistas = set(_norm(f"{anotacion} {palabras_extra}").split())
    pistas -= {
        "AUTO", "DE", "DEL", "LA", "EL", "LOS", "LAS", "POR", "CON",
        "PARA", "QUE", "DOCUMENTO", "DESCARGA", "RESUMEN",
    }
    apellidos = [w for w in _norm((proc or {}).get("nombre", "")).split() if len(w) >= 4]
    permitir_corto = descarga_providencias_capas.permitir_match_corto(
        proc, despacho_confirmado=despacho_confirmado
    )

    mejor_doc, mejor_pts = None, -999
    for d in (candidatos_sueltos or []):
        if not isinstance(d, dict):
            continue
        nombre_doc = str(d.get("nombre", "") or "")
        u = _norm(nombre_doc)
        pts = 0
        nivel_rad = _coincide_radicado_archivo(nombre_doc, radicado, permitir_corto=permitir_corto, proc=proc)
        if nivel_rad == "completo":
            pts += 150
        elif nivel_rad == "corto":
            pts += 130
        if any(ap in u for ap in apellidos):
            pts += 60
        for p in pistas:
            if len(p) >= 4 and p in u:
                pts += 35
        if "AUTO" in u:
            pts += 15
        if d.get("origen_uri_pdf"):
            prio_u = int(d.get("prioridad_uri") or 0)
            if prio_u >= 100:
                pts += 140
            elif prio_u >= 80:
                pts += 120
            elif prio_u >= 60:
                pts += 90
            elif prio_u >= 30:
                pts += 50
        if pts > mejor_pts:
            mejor_pts, mejor_doc = pts, d
    return mejor_doc, mejor_pts


def _debe_abortar_radicado_ausente_en_estado(
    estado_pdf_leido,
    fila,
    candidatos_sueltos,
    radicado,
    despacho_confirmado=True,
    proc=None,
):
    """Retorna True si el estado PDF fue leído, el radicado no figura en él y no hay adjunto directo por radicado."""
    if not estado_pdf_leido or str(fila or "").strip():
        return False
    permitir_corto = descarga_providencias_capas.permitir_match_corto(
        proc, despacho_confirmado=despacho_confirmado
    )
    hay_adjunto_por_radicado = any(
        bool(_coincide_radicado_archivo(d.get("nombre", ""), radicado, permitir_corto=permitir_corto, proc=proc))
        for d in (candidatos_sueltos or [])
        if isinstance(d, dict)
    )
    return not hay_adjunto_por_radicado


def _publicacion_despacho_verificado(pub):
    """Retorna True solo si la publicación tiene despacho confirmado y trazabilidad mínima."""
    if not isinstance(pub, dict):
        return False
    if pub.get("despacho_confirmado") is not True:
        return False
    return bool(str(pub.get("fase") or "").strip() or str(pub.get("verificado_en") or "").strip())


def _normalizar_url_portal(url):
    u = str(url or "").strip()
    if not u:
        return ""
    if u.startswith("/"):
        return "https://publicacionesprocesales.ramajudicial.gov.co" + u
    if u.startswith("https://") or u.startswith("http://"):
        return u
    return ""


def _nombre_desde_url_portal(url, fallback=""):
    """Extrae el nombre .pdf desde una URL Liferay (/documents/.../<archivo>.pdf/<uuid>)."""
    u = str(url or "").strip()
    fb = str(fallback or "").strip()
    if not u:
        return fb
    try:
        path = urllib.parse.urlsplit(u).path or ""
    except Exception:
        path = u.split("?", 1)[0].split("#", 1)[0]
    segmentos = [
        seg_dec
        for seg in path.split("/")
        for seg_dec in (urllib.parse.unquote(seg).strip(),)
        if seg_dec
    ]
    for seg in reversed(segmentos):
        if seg.lower().endswith(".pdf"):
            return seg
    if fb:
        return fb
    return segmentos[-1] if segmentos else ""


def _es_enlace_pdf_directo(url):
    u = str(url or "").strip()
    if not u:
        return False
    try:
        base_path = (urllib.parse.urlsplit(u).path or "").lower()
    except Exception:
        base_path = u.split("?", 1)[0].split("#", 1)[0].lower()
    tiene_seg_pdf = _nombre_desde_url_portal(u).lower().endswith(".pdf")
    return base_path.endswith(".pdf") or tiene_seg_pdf or "/documents/" in base_path or "get_file" in u.lower()


def _extraer_enlace_verificado(proc, fecha_obj=""):
    """Retorna el enlace verificado más reciente en historial_portal (despacho_confirmado=True) si es utilizable."""
    if not isinstance(proc, dict):
        return ""
    rad = derivar_filtros(proc).get("radicado") or str(proc.get("radicado") or "").strip()
    fecha_req = _validar_fecha_iso(fecha_obj)
    candidatos = []
    for idx, pub in enumerate(proc.get("historial_portal") or []):
        if not _publicacion_despacho_verificado(pub):
            continue
        enlace = _normalizar_url_portal(pub.get("enlace") or pub.get("url") or pub.get("detail_url"))
        if not enlace or enlace.rstrip("/") == URL_INICIO.rstrip("/"):
            continue
        f_pub = _validar_fecha_iso(pub.get("fecha_iso") or pub.get("fecha"))
        if fecha_req and f_pub and f_pub != fecha_req:
            continue
        if _es_enlace_pdf_directo(enlace):
            nombre_url = _nombre_desde_url_portal(enlace, fallback=pub.get("titulo", ""))
            if es_documento_estado_general(nombre_url):
                continue
            permitir_corto_link = descarga_providencias_capas.permitir_match_corto(proc, despacho_confirmado=True)
            if nombre_url and not _coincide_radicado_archivo(nombre_url, rad, permitir_corto=permitir_corto_link, proc=proc):
                continue
        f_ord = f_pub or _validar_fecha_iso(pub.get("fecha_detectada") or pub.get("fecha_deteccion")) or ""
        candidatos.append((f_ord, -idx, enlace))
    if not candidatos:
        return ""
    candidatos.sort(reverse=True)
    return candidatos[0][2]


def ejecutar_solicitud(consulta):
    global _CAPAS_CONTEXTO, _DEADLINE_GLOBAL_CONTEXTO
    proc, err = seleccionar_proceso(consulta)
    if err:
        return {"ok": False, "mensaje": err, "nav_search": 0}
    rad = derivar_filtros(proc).get("radicado") or str(proc.get("radicado") or "").strip()
    fecha_obj = _validar_fecha_iso(extraer_fecha_consulta(consulta))
    if not fecha_obj:
        pubs = [
            p for p in (
                (proc.get("historial_portal") or [])
                + (proc.get("novedades") or [])
                + (proc.get("ultimas_publicaciones_visibles") or [])
            )
            if _publicacion_despacho_verificado(p)
        ]
        fechas = sorted(
            [
                f_v
                for p in pubs
                if isinstance(p, dict)
                for f_v in (_validar_fecha_iso(p.get("fecha_iso") or p.get("fecha")),)
                if f_v
            ],
            reverse=True,
        )
        if fechas:
            fecha_obj = fechas[0]
    fecha_detectada = "" if fecha_obj else extraer_fecha_detectada(proc)
    capas_intentadas = []
    nav_search_total = 0
    carpeta_dl = _carpeta_descargas_activa()
    capas_prev = list(_CAPAS_CONTEXTO)
    deadline_prev = _DEADLINE_GLOBAL_CONTEXTO
    inicio_global = time.monotonic()
    _DEADLINE_GLOBAL_CONTEXTO = inicio_global + PRESUPUESTO_GLOBAL_SEGUNDOS

    try:
        # Capa A: Enlace directo verificado (HTTP resiliente primero si es archivo directo; respaldo Chromium)
        enlace_directo = _extraer_enlace_verificado(proc, fecha_obj=fecha_obj)
        if enlace_directo:
            identidad_invalida_directo = False
            if _es_enlace_archivo_directo(enlace_directo):
                capas_intentadas.append("capa_a_http")
                nombre_url = _nombre_desde_url_portal(enlace_directo, fallback="auto_rama.pdf") or "auto_rama.pdf"
                os.makedirs(carpeta_dl, exist_ok=True)
                ruta_final = _construir_nombre_destino(proc, fecha_obj, nombre_url, carpeta_destino=carpeta_dl)
                res_http = descarga_providencias_capas.descargar_url_resiliente(enlace_directo, ruta_final)
                if isinstance(res_http, dict) and res_http.get("ok"):
                    ruta_ok = str(res_http.get("ruta") or ruta_final)
                    val_http = descarga_providencias_capas.validar_archivo_descargado(
                        ruta_ok, nombre_sugerido=os.path.basename(ruta_ok)
                    )
                    if val_http.get("valido"):
                        val_id_http = (
                            descarga_providencias_capas.validar_identidad_procesal_pdf(ruta_ok, proc, rad)
                            if val_http.get("formato") == "pdf"
                            else {"ok": True}
                        )
                        if val_id_http.get("ok"):
                            return _construir_resultado_exito(
                                proc,
                                rad,
                                fecha_obj,
                                ruta_ok,
                                nombre_url,
                                modo="http_directo",
                                capa_resuelta="capa_a_http",
                                capas_intentadas=capas_intentadas,
                                formato=val_http.get("formato") or res_http.get("formato", "pdf"),
                                nav_search=nav_search_total,
                            )
                        identidad_invalida_directo = True
                        log(f"Capa A HTTP rechazada por identidad procesal ({val_id_http.get('motivo')}).", nivel="WARN")
                    if os.path.exists(ruta_ok):
                        try:
                            os.remove(ruta_ok)
                        except OSError:
                            pass
                if not identidad_invalida_directo:
                    log("Capa A HTTP no entregó descarga; aplicando respaldo Chromium con enlace directo.", nivel="INFO")

            if not identidad_invalida_directo:
                capas_intentadas.append("capa_a_chromium")
                _CAPAS_CONTEXTO = list(capas_intentadas)
                res_directo = navegar_y_descargar_auto(
                    proc,
                    fecha_obj,
                    consulta,
                    fecha_detectada=fecha_detectada,
                    enlace_directo=enlace_directo,
                )
                if isinstance(res_directo, dict):
                    nav_search_total += int(res_directo.get("nav_search") or 0)
                if isinstance(res_directo, dict) and (
                    res_directo.get("ok") or res_directo.get("sin_providencia_suelta")
                ):
                    res_directo.setdefault("capas_intentadas", list(capas_intentadas))
                    res_directo["nav_search"] = nav_search_total
                    return res_directo
                log("Enlace verificado no entregó descarga; pasando a Capa B (CPNU).", nivel="INFO")

        # Capa B: CPNU solo lectura (omite al instante si es proceso privado)
        capas_intentadas.append("capa_b_cpnu")
        res_cpnu = descarga_providencias_capas.intentar_descarga_cpnu(
            rad, carpeta_dl, proc=proc
        )
        if isinstance(res_cpnu, dict) and res_cpnu.get("ok"):
            ruta_cpnu = str(res_cpnu.get("ruta") or "")
            val_cpnu = descarga_providencias_capas.validar_archivo_descargado(
                ruta_cpnu, nombre_sugerido=os.path.basename(ruta_cpnu)
            )
            if val_cpnu.get("valido"):
                val_id_cpnu = (
                    descarga_providencias_capas.validar_identidad_procesal_pdf(ruta_cpnu, proc, rad)
                    if val_cpnu.get("formato") == "pdf"
                    else {"ok": True}
                )
                if val_id_cpnu.get("ok"):
                    return _construir_resultado_exito(
                        proc,
                        rad,
                        fecha_obj,
                        ruta_cpnu,
                        str(res_cpnu.get("documento") or os.path.basename(ruta_cpnu)),
                        modo="cpnu",
                        capa_resuelta="capa_b_cpnu",
                        capas_intentadas=capas_intentadas,
                        formato=val_cpnu.get("formato") or res_cpnu.get("formato", "pdf"),
                        nav_search=nav_search_total,
                    )
                log(f"Capa B CPNU rechazada por identidad procesal ({val_id_cpnu.get('motivo')}).", nivel="WARN")
            if ruta_cpnu and os.path.exists(ruta_cpnu):
                try:
                    os.remove(ruta_cpnu)
                except OSError:
                    pass
        elif isinstance(res_cpnu, dict) and res_cpnu.get("omitido"):
            log("Capa B CPNU omitida al instante: proceso privado.", nivel="INFO")

        # Capa C: Portal Publicaciones Procesales (cola de tarjetas + corte inmediato + backtracking)
        capas_intentadas.append("capa_c_portal")
        if (_DEADLINE_GLOBAL_CONTEXTO - time.monotonic()) <= 2.0:
            motivo_t = (
                f"Presupuesto de tiempo ({int(round(PRESUPUESTO_GLOBAL_SEGUNDOS))}s) agotado antes de abrir portal; "
                f"capas revisadas: [{', '.join(capas_intentadas)}], tarjetas revisadas: 0."
            )
            return {
                "ok": False,
                "timeout_presupuesto": True,
                "presupuesto_segundos": round(PRESUPUESTO_GLOBAL_SEGUNDOS, 2),
                "tiempo_transcurrido_segundos": round(max(0.0, time.monotonic() - inicio_global), 2),
                "degradado": True,
                "reanudable": True,
                "radicado": rad,
                "tarjetas_inspeccionadas": 0,
                "paginas_dt_recorridas": 0,
                "nav_search": nav_search_total,
                "capas_intentadas": list(capas_intentadas),
                "detalle_tarjetas": [],
                "causa_real": motivo_t,
                "mensaje": motivo_t,
                "mensaje_usuario": motivo_t,
            }
        _CAPAS_CONTEXTO = list(capas_intentadas)
        res_portal = navegar_y_descargar_auto(proc, fecha_obj, consulta, fecha_detectada=fecha_detectada)
        if isinstance(res_portal, dict):
            res_portal.setdefault("capas_intentadas", list(capas_intentadas))
            res_portal["nav_search"] = nav_search_total + int(res_portal.get("nav_search") or 0)
        return res_portal
    finally:
        _CAPAS_CONTEXTO = capas_prev
        _DEADLINE_GLOBAL_CONTEXTO = deadline_prev

if __name__ == "__main__":
    q = " ".join(sys.argv[1:]).strip()
    if not q:
        print(json.dumps({"ok": False, "mensaje": "Indica el radicado o nombre del proceso a descargar."}, ensure_ascii=False, indent=2))
        sys.exit(1)
    print(json.dumps(ejecutar_solicitud(q), ensure_ascii=False, indent=2))
