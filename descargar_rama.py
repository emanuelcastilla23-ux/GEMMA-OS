import bitacora_ejecucion
import calendario_judicial
import degradacion_servicios
import plataforma
import radicado_flexible
import resiliencia
import terminos_rama
import base64, json, os, re, sys, tempfile, unicodedata, urllib.parse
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
RUTA_LOG = plataforma.tmp("descargar_rama.log")
URL_INICIO = "https://publicacionesprocesales.ramajudicial.gov.co/web/publicaciones-procesales/inicio"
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

def log(msg, nivel="INFO"):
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
            r"^\s*\d*\s*ESTADOS?[\s._-]*(?:NO\.?\s*|NRO\.?\s*|N\s+)?\d+|(?<![A-Z0-9])ESTADOS?_\d+",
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
    """Extrae el nombre del despacho desde el encabezado del PDF de estado."""
    lineas = [re.sub(r"\s+", " ", ln).strip() for ln in (texto_estado or "").splitlines() if ln.strip()]
    for ln in lineas[:15]:
        norm_ln = _norm(ln)
        if re.search(r"\b(?:JUZGADO|TRIBUNAL|CORTE|CONSEJO|DESPACHO)\b", norm_ln):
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
    return JSON.stringify({ count: 0 });
  }
  let elegido = null, info = '';
  for (const b of botones) {
    let box = b.parentElement;
    for (let i = 0; i < 7 && box; i++) {
      if (/fecha\s+de\s+publicaci[oó]n/i.test(box.innerText || '')) break;
      box = box.parentElement;
    }
    const txt = box ? box.innerText : '';
    if (!p.fecha_obj || txt.includes(p.fecha_obj)) {
      elegido = b;
      info = txt;
      break;
    }
  }
  if (elegido) {
    elegido.click();
    return JSON.stringify({ count: botones.length, matched: true, info });
  }
  const sig = Array.from(document.querySelectorAll('a, button')).find(el => el.offsetParent !== null && /^siguiente$/i.test((el.innerText || '').trim()));
  if (sig && p.pagina < 8) {
    sig.click();
    return JSON.stringify({ count: botones.length, matched: false, next: true });
  }
  return JSON.stringify({ count: botones.length, matched: false, not_found_date: true });
})"""

JS_COLLECT_DOCS = r"""(function() {
  const out = [], seen = new Set();
  const reExt = /\.(pdf|docx?|xlsx?|zip|eml|rtf|txt)(?:[?#]|$)/i;
  document.querySelectorAll('table a[href], a[href*="get_file"], a[href*="/documents/"], a[download]').forEach(a => {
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
    if (!reExt.test(nombre) && !reExt.test(href) && !/get_file|\/documents\//i.test(href)) return;
    const key = href + '|' + nombre;
    if (seen.has(key)) return;
    seen.add(key);
    out.push({ nombre, href });
  });
  return JSON.stringify(out);
})()"""

JS_FILTER_DOCS = r"""(function(q) {
  const inp = Array.from(document.querySelectorAll('input[type="text"], input[type="search"]')).find(i => i.offsetParent !== null);
  if (!inp) return false;
  inp.focus();
  inp.value = q;
  inp.dispatchEvent(new Event('input', { bubbles: true }));
  inp.dispatchEvent(new Event('change', { bubbles: true }));
  const btn = inp.parentElement ? inp.parentElement.querySelector('button') : null;
  if (btn) btn.click();
  return true;
})"""

def navegar_y_descargar_auto(proc, fecha_obj, palabras_extra, fecha_detectada="", enlace_directo=""):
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
            "causa_real": msg_claro,
            "mensaje": msg_claro,
            "mensaje_usuario": msg_claro,
        }

    log("Iniciando sesión de descarga en Publicaciones Procesales", nivel="INFO")
    os.makedirs(CARPETA_DESCARGAS, exist_ok=True)
    fecha_detectada = _validar_fecha_iso(fecha_detectada) or extraer_fecha_detectada(proc)
    log(f"Inicio incógnito | rad={rad} | fecha={fecha_obj} | detectada={fecha_detectada} | filtros={filtros}")

    app = QApplication.instance() or QApplication(sys.argv)
    profile = QWebEngineProfile()
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
    page = QWebEnginePage(profile)
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.PdfViewerEnabled, False)

    enlace_directo_norm = _normalizar_url_portal(enlace_directo)
    es_directo_pdf = bool(enlace_directo_norm and _es_enlace_pdf_directo(enlace_directo_norm))
    st = {
        "profile": profile, "page": page,
        "fase": "directo_pdf" if es_directo_pdf else ("directo_detalle" if enlace_directo_norm else "inicio"),
        "done": False, "err": "",
        "resultado": None, "descarga_dest": "", "descarga_ok": False, "recargado": False,
        "paso_filtro": 0, "reintentos_paso": 0, "docs_tabla": [], "busqueda_interna_hecha": False,
        "cat_clicks": 0, "tmps_activos": set(),
        "despacho_confirmado": bool(enlace_directo_norm),
    }
    tmp_estado_dir = tempfile.TemporaryDirectory(prefix="gemma_estado_")

    def terminar(err=""):
        if not st["done"]:
            st["done"] = True
            st["err"] = err
            if err:
                log(f"ERROR: {err}")
            app.quit()

    def on_download(item):
        dest = st["descarga_dest"] or os.path.join(CARPETA_DESCARGAS, "descarga_rama.pdf")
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

    def bajar_archivo(url_doc, ruta_dest, al_terminar):
        if url_doc.startswith("/"):
            url_doc = "https://publicacionesprocesales.ramajudicial.gov.co" + url_doc
        log(f"Descargando: {url_doc} -> {ruta_dest}")
        ruta_abs = os.path.abspath(ruta_dest)
        dir_dest = os.path.dirname(ruta_abs) or "."
        os.makedirs(dir_dest, exist_ok=True)
        fd_tmp, tmp_dl = tempfile.mkstemp(prefix=".dl_", suffix=".tmp", dir=dir_dest)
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

        js_fetch = _construir_js_fetch(url_doc, timeout_ms=FETCH_TIMEOUT_MS)

        def tras_fetch(res):
            if isinstance(res, str) and res.startswith("B64:"):
                raw = base64.b64decode(res[4:])
                ok_pdf, motivo_pdf = guardar_pdf_atomico(ruta_abs, raw)
                if ok_pdf:
                    log(f"Descarga fetch OK ({len(raw)} bytes)")
                    _finalizar(True)
                    return
                log(f"Descarga fetch rechazada ({len(raw)} bytes): {motivo_pdf}", nivel="WARN")
            log(f"Fetch devolvió {str(res)[:60]}; intentando descarga directa...")
            page.load(QUrl(url_doc))

            def esperar_dl(intentos=0):
                existe = os.path.exists(tmp_dl)
                tam = os.path.getsize(tmp_dl) if existe else 0
                if st["descarga_ok"] or tam > 500:
                    valido_pdf, motivo_pdf = validar_archivo_pdf(tmp_dl)
                    if valido_pdf:
                        ok_prom, motivo_prom = promover_tmp_pdf_atomico(tmp_dl, ruta_abs)
                        if ok_prom:
                            _finalizar(True)
                            return
                        log(f"Error promoviendo descarga directa: {motivo_prom}", nivel="WARN")
                        _finalizar(False)
                        return
                    if st["descarga_ok"] or intentos >= 24:
                        log(f"Descarga directa rechazada ({tam} bytes): {motivo_pdf}", nivel="WARN")
                        _finalizar(False)
                        return
                if intentos < 24:
                    QTimer.singleShot(500, lambda: esperar_dl(intentos + 1))
                else:
                    _finalizar(False)

            QTimer.singleShot(600, esperar_dl)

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
        if st["paso_filtro"] >= len(pasos_filtros):
            aplicar_fechas_y_buscar(usar_fechas=True)
            return
        etiq, val1, val2 = pasos_filtros[st["paso_filtro"]]
        js = f"{JS_SELECT_FILTER}({json.dumps({'etiq': etiq, 'v1': val1, 'v2': val2})})"
        def tras_paso(res):
            if isinstance(res, str) and res.startswith("OK:"):
                log(f"Filtro {etiq} -> {res}")
                if etiq == "DESPACHO":
                    st["despacho_confirmado"] = True
                st["paso_filtro"] += 1
                st["reintentos_paso"] = 0
                QTimer.singleShot(1600, ejecutar_paso_filtro)
            elif st["reintentos_paso"] < 45:
                st["reintentos_paso"] += 1
                if st["reintentos_paso"] == 20 and st["paso_filtro"] == 0 and not st["recargado"]:
                    st["recargado"] = True
                    log("Recargando /inicio en modo incógnito...")
                    page.reload()
                QTimer.singleShot(1500, ejecutar_paso_filtro)
            else:
                terminar(f"El filtro '{etiq}' ({val1}) no cargó opciones en el portal ({res}).")
        page.runJavaScript(js, tras_paso)

    def aplicar_fechas_y_buscar(usar_fechas=True):
        st["cat_clicks"] = 0
        f_ini_iso = f_fin_iso = f_ini_es = f_fin_es = ""
        if usar_fechas:
            f_ini_iso, f_fin_iso = calcular_rango_busqueda_fechas(fecha_obj, fecha_detectada)
            if f_ini_iso and f_fin_iso:
                try:
                    f_ini_es = datetime.strptime(f_ini_iso, "%Y-%m-%d").strftime("%d/%m/%Y")
                    f_fin_es = datetime.strptime(f_fin_iso, "%Y-%m-%d").strftime("%d/%m/%Y")
                except Exception:
                    f_ini_iso = f_fin_iso = ""
        params = {
            "usar_fechas": bool(f_ini_iso and f_fin_iso) and usar_fechas,
            "f_ini_iso": f_ini_iso, "f_fin_iso": f_fin_iso,
            "f_ini_es": f_ini_es, "f_fin_es": f_fin_es,
        }
        log(f"Pulsando BUSCAR (usar_fechas={params['usar_fechas']}, rango={f_ini_es}..{f_fin_es})")
        page.runJavaScript(
            f"{JS_SEARCH}({json.dumps(params)})",
            lambda r: QTimer.singleShot(3000, lambda: revisar_resultados_filtro(0, usar_fechas, 1))
            if r == "CLICKED" else terminar("No encontré el botón BUSCAR.")
        )

    def revisar_resultados_filtro(intentos=0, con_fechas=True, pagina=1):
        if st["done"]:
            return
        js = f"{JS_FIND_CARD}({json.dumps({'fecha_obj': fecha_obj, 'pagina': pagina})})"
        def tras_cards(raw):
            try:
                data = json.loads(raw or "{}")
            except Exception:
                data = {}
            if data.get("clicked_cat"):
                st["cat_clicks"] = int(st.get("cat_clicks", 0)) + 1
                if st["cat_clicks"] <= 2:
                    log("Entrando en categoría 'Notificaciones por Estados'...")
                    QTimer.singleShot(3500, lambda: revisar_resultados_filtro(0, con_fechas, pagina))
                elif con_fechas and (fecha_obj or fecha_detectada):
                    log("Sin resultados tras entrar en categoría; reintentando BUSCAR sin filtro de fechas...")
                    aplicar_fechas_y_buscar(usar_fechas=False)
                else:
                    terminar(MENSAJE_ESTADOS_NO_LEIDOS)
                return
            if data.get("count", 0) > 0:
                if data.get("matched"):
                    log(f"Abriendo detalle (pág {pagina}): {str(data.get('info', ''))[:100]}")
                    QTimer.singleShot(3000, recolectar_docs_detalle)
                elif data.get("next"):
                    log(f"Fecha {fecha_obj} no está en pág {pagina}; pasando a pág {pagina + 1}...")
                    QTimer.singleShot(2500, lambda: revisar_resultados_filtro(0, con_fechas, pagina + 1))
                else:
                    terminar(f"No encontré publicación del despacho con fecha {fecha_obj}.")
            elif intentos < 12:
                QTimer.singleShot(1500, lambda: revisar_resultados_filtro(intentos + 1, con_fechas, pagina))
            elif con_fechas and (fecha_obj or fecha_detectada):
                log("0 tarjetas con filtro de fecha; reintentando BUSCAR sin filtro de fechas...")
                aplicar_fechas_y_buscar(usar_fechas=False)
            else:
                terminar(MENSAJE_ESTADOS_NO_LEIDOS)
        page.runJavaScript(js, tras_cards)

    def recolectar_docs_detalle(intentos=0):
        def tras_docs(raw):
            try:
                raw_docs = json.loads(raw or "[]")
            except Exception:
                raw_docs = []
            docs = []
            for d in raw_docs if isinstance(raw_docs, list) else []:
                if not isinstance(d, dict):
                    continue
                href_d = str(d.get("href") or "").strip()
                nom_d = str(d.get("nombre") or "").strip()
                if href_d and not nom_d.lower().endswith(".pdf"):
                    nom_url = _nombre_desde_url_portal(href_d)
                    if nom_url.lower().endswith(".pdf"):
                        nom_d = nom_url
                if nom_d:
                    docs.append({"nombre": nom_d, "href": href_d})
            if not docs and intentos < (4 if st["busqueda_interna_hecha"] else 30):
                QTimer.singleShot(1500, lambda: recolectar_docs_detalle(intentos + 1))
                return
            if not docs and st["docs_tabla"]:
                log("El filtro dejó la tabla vacía; uso la lista completa de documentos.")
            elif not docs:
                terminar("Abrí el detalle de la publicación pero no aparecieron PDFs adjuntos.")
                return
            despacho_confirmado = bool(st.get("despacho_confirmado"))
            solo_estados_sin_paginar = (
                bool(docs)
                and len(docs) < 10
                and all(es_documento_estado_general(d["nombre"]) for d in docs)
                and not st["busqueda_interna_hecha"]
            )
            ya_esta_auto = any(
                bool(_coincide_radicado_archivo(d["nombre"], rad, permitir_corto=despacho_confirmado))
                and not es_documento_estado_general(d["nombre"])
                for d in docs
            )
            if not solo_estados_sin_paginar:
                termino_cons = filtros.get("consecutivo_sin_ceros") or filtros.get("consecutivo")
                if not ya_esta_auto and not st["busqueda_interna_hecha"] and termino_cons:
                    st["busqueda_interna_hecha"] = True
                    st["docs_tabla"] = docs
                    log(f"Filtrando tabla interna por consecutivo {termino_cons}...")
                    page.runJavaScript(
                        f"{JS_FILTER_DOCS}({json.dumps(termino_cons)})",
                        lambda ok: QTimer.singleShot(2500 if ok else 300, lambda: recolectar_docs_detalle(0))
                    )
                    return
                if not ya_esta_auto and st["busqueda_interna_hecha"] and not st.get("busqueda_nombre_hecha"):
                    ap_toks = [w for w in _norm(proc.get("nombre", "")).split() if len(w) >= 4]
                    if ap_toks:
                        st["busqueda_nombre_hecha"] = True
                        log(f"Filtrando tabla interna por apellido/parte {ap_toks[-1]}...")
                        page.runJavaScript(
                            f"{JS_FILTER_DOCS}({json.dumps(ap_toks[-1])})",
                            lambda ok: QTimer.singleShot(2500 if ok else 300, lambda: recolectar_docs_detalle(0))
                        )
                        return
            vistos = {d["nombre"] for d in st["docs_tabla"]}
            for d in docs:
                if d["nombre"] not in vistos:
                    st["docs_tabla"].append(d)
                    vistos.add(d["nombre"])
            log(f"Documentos recolectados ({len(st['docs_tabla'])}): {[d['nombre'] for d in st['docs_tabla']]}")
            estado_doc = next((d for d in st["docs_tabla"] if es_documento_estado_general(d["nombre"])), None)
            if estado_doc:
                tmp_est = os.path.join(tmp_estado_dir.name, "estado_rama.pdf")
                bajar_archivo(estado_doc["href"], tmp_est, lambda ok: procesar_estado_y_elegir_auto(tmp_est if ok else ""))
            else:
                procesar_estado_y_elegir_auto("")
        page.runJavaScript(JS_COLLECT_DOCS, tras_docs)

    def procesar_estado_y_elegir_auto(ruta_est):
        anotacion, fila = "", ""
        estado_pdf_leido = False
        if ruta_est and os.path.exists(ruta_est):
            valido_est, motivo_est = validar_archivo_pdf(ruta_est)
            if not valido_est:
                log(f"Estado temporal descartado: {motivo_est}", nivel="WARN")
                try:
                    os.remove(ruta_est)
                except OSError:
                    pass
                ruta_est = ""
        if ruta_est and os.path.exists(ruta_est):
            txt_est = leer_pdf_completo(ruta_est)
            verif_desp = verificar_despacho_estado(txt_est, proc)
            if not verif_desp.get("ok"):
                terminar(verif_desp.get("motivo") or f"El estado leído corresponde a '{verif_desp.get('despacho_leido', '')}'.")
                return
            estado_pdf_leido = True
            anotacion, fila = extraer_pista_desde_estado(txt_est, rad, proc.get("nombre", ""))
            log(f"Pista en tabla de estado: anotacion='{anotacion}' | fila='{fila[:140]}'")

        nombres_visibles = [d["nombre"] for d in st["docs_tabla"]]
        candidatos_sueltos = [d for d in st["docs_tabla"] if not es_documento_estado_general(d["nombre"])]
        despacho_confirmado = bool(st.get("despacho_confirmado") or estado_pdf_leido)
        if _debe_abortar_radicado_ausente_en_estado(
            estado_pdf_leido,
            fila,
            candidatos_sueltos,
            rad,
            despacho_confirmado=despacho_confirmado,
        ):
            st["radicado_no_en_estado"] = True
            terminar(
                f"El proceso con radicado {rad} no aparece en esta publicación/estado del despacho."
            )
            return
        if not candidatos_sueltos:
            st["sin_providencia_suelta"] = True
            terminar(
                mensaje_sin_providencia_suelta(
                    proc,
                    filtros=filtros,
                    archivos_visibles=nombres_visibles,
                    anotacion=anotacion,
                )
            )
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
            st["sin_providencia_suelta"] = True
            terminar(
                mensaje_sin_providencia_suelta(
                    proc,
                    filtros=filtros,
                    archivos_visibles=nombres_visibles,
                    anotacion=anotacion,
                )
            )
            return

        fecha_tag = fecha_obj or "sin_fecha"
        nombre_final = f"{_slug(proc['nombre'])}_{fecha_tag}_{_slug(re.sub(r'\.pdf$', '', mejor_doc['nombre'], flags=re.I))}.pdf"
        ruta_final = os.path.join(CARPETA_DESCARGAS, nombre_final)

        def al_bajar_auto(ok):
            if not ok:
                terminar(f"Encontré '{mejor_doc['nombre']}', pero el portal no entregó un PDF válido.")
                return
            valido_pdf, motivo_pdf = validar_archivo_pdf(ruta_final)
            if not valido_pdf:
                if os.path.exists(ruta_final):
                    try:
                        os.remove(ruta_final)
                    except OSError:
                        pass
                detalle = f" ({motivo_pdf})" if motivo_pdf else ""
                terminar(f"Encontré '{mejor_doc['nombre']}', pero el portal no entregó un PDF válido{detalle}.")
                return
            contenido = leer_pdf_completo(ruta_final)
            terms = terminos_rama.registrar_desde_pdf(proc.get("nombre", ""), rad, proc.get("despacho", ""), fecha_obj, contenido, mejor_doc["nombre"])
            info_prob = registrar_descarga_probatoria(
                rad,
                ruta_final,
                nombre_doc=mejor_doc["nombre"],
                fecha_publicacion=fecha_obj,
                descripcion=anotacion or fila[:200],
            )
            st["resultado"] = {
                "terminos_detectados_y_calculados": terms,
                "ok": True, "modo": "incognito", "proceso": proc.get("nombre"), "radicado": rad,
                "despacho": proc.get("despacho"), "fecha_publicacion": fecha_obj,
                "anotacion_en_estado": anotacion or "No especificada", "fila_en_estado": fila,
                "documento_descargado": mejor_doc["nombre"], "archivo_guardado": ruta_final,
                "registro_probatorio": info_prob.get("registro_probatorio"),
                "carpeta_probatoria": info_prob.get("carpeta_probatoria"),
                "alertas_terminos": info_prob.get("alertas_terminos") or [],
                "contenido_completo_pdf": contenido[:9000],
            }
            terminar("")

        bajar_archivo(mejor_doc["href"], ruta_final, al_bajar_auto)

    def on_load_inicio(ok):
        if st["fase"] == "directo_detalle":
            if not ok:
                terminar("No se pudo abrir el enlace verificado de la publicación.")
                return
            st["fase"] = "detalle"
            QTimer.singleShot(1500, recolectar_docs_detalle)
            return
        if st["fase"] != "inicio":
            return
        if not ok:
            st["intentos_inicio"] = int(st.get("intentos_inicio", 0)) + 1
            if st["intentos_inicio"] < 3:
                st["recargado"] = True
                espera_ms = int(
                    round(
                        resiliencia.calcular_backoff(
                            st["intentos_inicio"], base_delay=1.5, factor_backoff=2.0, max_delay=8.0
                        )
                        * 1000
                    )
                )
                QTimer.singleShot(espera_ms, lambda: page.load(QUrl(URL_INICIO)))
                return
            terminar("No se pudo abrir Publicaciones Procesales en modo incógnito.")
            return
        st["fase"] = "filtrando"
        QTimer.singleShot(1500, ejecutar_paso_filtro)

    page.loadFinished.connect(on_load_inicio)
    QTimer.singleShot(300000, lambda: terminar("Tiempo máximo de 5 minutos agotado navegando Publicaciones Procesales."))
    try:
        if es_directo_pdf:
            nombre_url = _nombre_desde_url_portal(enlace_directo_norm, fallback="auto_rama.pdf") or "auto_rama.pdf"
            fecha_tag = fecha_obj or "sin_fecha"
            nombre_final = f"{_slug(proc['nombre'])}_{fecha_tag}_{_slug(re.sub(r'\.pdf$', '', nombre_url, flags=re.I))}.pdf"
            ruta_final = os.path.join(CARPETA_DESCARGAS, nombre_final)

            def al_bajar_directo(ok):
                if not ok:
                    terminar(f"No se pudo descargar el enlace verificado '{nombre_url}'.")
                    return
                valido_pdf, motivo_pdf = validar_archivo_pdf(ruta_final)
                if not valido_pdf:
                    if os.path.exists(ruta_final):
                        try:
                            os.remove(ruta_final)
                        except OSError:
                            pass
                    detalle = f" ({motivo_pdf})" if motivo_pdf else ""
                    terminar(f"El enlace verificado '{nombre_url}' no entregó un PDF válido{detalle}.")
                    return
                contenido = leer_pdf_completo(ruta_final)
                terms = terminos_rama.registrar_desde_pdf(proc.get("nombre", ""), rad, proc.get("despacho", ""), fecha_obj, contenido, nombre_url)
                info_prob = registrar_descarga_probatoria(
                    rad,
                    ruta_final,
                    nombre_doc=nombre_url,
                    fecha_publicacion=fecha_obj,
                    descripcion="",
                )
                st["resultado"] = {
                    "terminos_detectados_y_calculados": terms,
                    "ok": True, "modo": "incognito", "proceso": proc.get("nombre"), "radicado": rad,
                    "despacho": proc.get("despacho"), "fecha_publicacion": fecha_obj,
                    "anotacion_en_estado": "No especificada", "fila_en_estado": "",
                    "documento_descargado": nombre_url, "archivo_guardado": ruta_final,
                    "registro_probatorio": info_prob.get("registro_probatorio"),
                    "carpeta_probatoria": info_prob.get("carpeta_probatoria"),
                    "alertas_terminos": info_prob.get("alertas_terminos") or [],
                    "contenido_completo_pdf": contenido[:9000],
                }
                terminar("")

            QTimer.singleShot(0, lambda: bajar_archivo(enlace_directo_norm, ruta_final, al_bajar_directo))
        elif enlace_directo_norm:
            page.load(QUrl(enlace_directo_norm))
        else:
            page.load(QUrl(URL_INICIO))
        app.exec()
        if st["resultado"]:
            degradacion_servicios.limpiar_checkpoint(f"descargar_rama:{rad}")
            res_final = st["resultado"]
        elif st.get("radicado_no_en_estado"):
            degradacion_servicios.limpiar_checkpoint(f"descargar_rama:{rad}")
            motivo_ausente = st["err"] or f"El proceso con radicado {rad} no aparece en esta publicación/estado del despacho."
            res_final = {
                "ok": False,
                "radicado_no_en_estado": True,
                "sin_providencia_suelta": False,
                "degradado": False,
                "reanudable": False,
                "radicado": rad,
                "causa_real": motivo_ausente,
                "mensaje": motivo_ausente,
                "mensaje_usuario": motivo_ausente,
            }
        elif st.get("sin_providencia_suelta"):
            degradacion_servicios.limpiar_checkpoint(f"descargar_rama:{rad}")
            motivo_claro = st["err"] or mensaje_sin_providencia_suelta(proc, filtros=filtros)
            res_final = {
                "ok": False,
                "sin_providencia_suelta": True,
                "degradado": False,
                "reanudable": False,
                "radicado": rad,
                "causa_real": motivo_claro,
                "mensaje": motivo_claro,
                "mensaje_usuario": motivo_claro,
            }
        else:
            motivo_err = st["err"] or "No se pudo completar la descarga."
            diag = degradacion_servicios.diagnosticar_fallo_externo(motivo_err, servicio="descarga")
            chk = degradacion_servicios.guardar_checkpoint(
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


def _coincide_radicado_archivo(nombre_archivo, radicado, permitir_corto=True):
    """Retorna 'completo' | 'corto' | '' si nombre_archivo corresponde al radicado (vía radicado_flexible)."""
    txt = str(nombre_archivo or "").strip()
    rad_str = str(radicado or "").strip()
    if not txt or not rad_str:
        return ""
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
    permitir_corto = bool(despacho_confirmado)

    mejor_doc, mejor_pts = None, -999
    for d in (candidatos_sueltos or []):
        if not isinstance(d, dict):
            continue
        nombre_doc = str(d.get("nombre", "") or "")
        u = _norm(nombre_doc)
        pts = 0
        nivel_rad = _coincide_radicado_archivo(nombre_doc, radicado, permitir_corto=permitir_corto)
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
        if pts > mejor_pts:
            mejor_pts, mejor_doc = pts, d
    return mejor_doc, mejor_pts


def _debe_abortar_radicado_ausente_en_estado(
    estado_pdf_leido,
    fila,
    candidatos_sueltos,
    radicado,
    despacho_confirmado=True,
):
    """Retorna True si el estado PDF fue leído, el radicado no figura en él y no hay adjunto directo por radicado."""
    if not estado_pdf_leido or str(fila or "").strip():
        return False
    permitir_corto = bool(despacho_confirmado)
    hay_adjunto_por_radicado = any(
        bool(_coincide_radicado_archivo(d.get("nombre", ""), radicado, permitir_corto=permitir_corto))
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
            if nombre_url and not _coincide_radicado_archivo(nombre_url, rad, permitir_corto=True):
                continue
        f_ord = f_pub or _validar_fecha_iso(pub.get("fecha_detectada") or pub.get("fecha_deteccion")) or ""
        candidatos.append((f_ord, -idx, enlace))
    if not candidatos:
        return ""
    candidatos.sort(reverse=True)
    return candidatos[0][2]


def ejecutar_solicitud(consulta):
    proc, err = seleccionar_proceso(consulta)
    if err:
        return {"ok": False, "mensaje": err}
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
    enlace_directo = _extraer_enlace_verificado(proc, fecha_obj=fecha_obj)
    if enlace_directo:
        res_directo = navegar_y_descargar_auto(
            proc,
            fecha_obj,
            consulta,
            fecha_detectada=fecha_detectada,
            enlace_directo=enlace_directo,
        )
        if isinstance(res_directo, dict) and (
            res_directo.get("ok") or res_directo.get("sin_providencia_suelta")
        ):
            return res_directo
        log("Enlace verificado no entregó descarga; aplicando fallback a URL_INICIO.", nivel="INFO")
    return navegar_y_descargar_auto(proc, fecha_obj, consulta, fecha_detectada=fecha_detectada)

if __name__ == "__main__":
    q = " ".join(sys.argv[1:]).strip()
    if not q:
        print(json.dumps({"ok": False, "mensaje": "Indica el radicado o nombre del proceso a descargar."}, ensure_ascii=False, indent=2))
        sys.exit(1)
    print(json.dumps(ejecutar_solicitud(q), ensure_ascii=False, indent=2))
