import plataforma
import terminos_rama
import base64, json, os, re, shutil, sys, unicodedata
import subprocess_compat as subprocess
from datetime import datetime, timedelta

if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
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

DEPTOS = {
    "05": "ANTIOQUIA", "08": "ATLÁNTICO", "11": "BOGOTÁ", "13": "BOLÍVAR",
    "15": "BOYACÁ", "17": "CALDAS", "18": "CAQUETÁ", "19": "CAUCA",
    "20": "CESAR", "23": "CÓRDOBA", "25": "CUNDINAMARCA", "27": "CHOCÓ",
    "41": "HUILA", "44": "LA GUAJIRA", "47": "MAGDALENA", "50": "META",
    "52": "NARIÑO", "54": "NORTE DE SANTANDER", "63": "QUINDÍO",
    "66": "RISARALDA", "68": "SANTANDER", "70": "SUCRE", "73": "TOLIMA",
    "76": "VALLE DEL CAUCA", "81": "ARAUCA", "85": "CASANARE",
    "86": "PUTUMAYO", "88": "SAN ANDRÉS", "91": "AMAZONAS",
    "94": "GUAINÍA", "95": "GUAVIARE", "97": "VAUPÉS", "99": "VICHADA",
}
MUNICIPIOS = {
    "13001": "CARTAGENA", "08001": "BARRANQUILLA", "11001": "BOGOTÁ",
    "05001": "MEDELLÍN", "76001": "CALI", "47001": "SANTA MARTA",
    "70001": "SINCELEJO", "23001": "MONTERÍA", "20001": "VALLEDUPAR",
}
ENTIDADES = {
    "31": "JUZGADO DE CIRCUITO", "40": "JUZGADO MUNICIPAL",
    "33": "JUZGADO ADMINISTRATIVO", "22": "TRIBUNAL SUPERIOR", "23": "TRIBUNAL ADMINISTRATIVO",
}
ESPECIALIDADES = {
    "10": "FAMILIA", "03": "CIVIL", "05": "LABORAL",
    "04": "PENAL", "09": "PROMISCUO", "33": "ADMINISTRATIVO",
}
MESES_LARGO = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9,
    "octubre": 10, "noviembre": 11, "diciembre": 12,
}

def log(msg):
    try:
        with open(RUTA_LOG, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}\n")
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
    rad = re.sub(r"\D", "", rad_raw)
    desp = _norm(proc.get("despacho", ""))
    if len(rad) == 23:
        cod_despacho = rad[:12]
        anio = rad[12:16]
        consecutivo = rad[16:21]
        depto = DEPTOS.get(rad[:2], "")
        muni = MUNICIPIOS.get(rad[:5], "") or (desp.split(" DE ")[-1].strip() if " DE " in desp else "")
        entidad = ENTIDADES.get(rad[5:7], "JUZGADO MUNICIPAL" if "MUNICIPAL" in desp else ("JUZGADO DE CIRCUITO" if "CIRCUITO" in desp else ""))
        esp = ESPECIALIDADES.get(rad[7:9], "")
    else:
        cod_despacho = ""
        m_c = re.match(r"^(19\d{2}|20\d{2})\D+(\d{1,5})(?:\D+\d{2})?$", rad_raw)
        anio = m_c.group(1) if m_c else ""
        consecutivo = f"{int(m_c.group(2)):05d}" if m_c else ""
        depto = next((v for v in DEPTOS.values() if _norm(v) in desp), "")
        muni = next((v for v in MUNICIPIOS.values() if _norm(v) in desp), "")
        if not muni and " DE " in desp:
            muni = desp.split(" DE ")[-1].strip()
        entidad = "JUZGADO MUNICIPAL" if "MUNICIPAL" in desp else ("JUZGADO DE CIRCUITO" if "CIRCUITO" in desp else "")
        esp = ""
    if not esp:
        for k in ("FAMILIA", "CIVIL", "LABORAL", "PENAL", "PROMISCUO", "ADMINISTRATIVO"):
            if k in desp:
                esp = k
                break
    return {
        "radicado": rad if len(rad) == 23 else rad_raw,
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

def leer_pdf_completo(ruta_pdf):
    texto = ""
    doc_fitz = None
    try:
        import fitz
        doc_fitz = fitz.open(ruta_pdf)
        texto = "\n".join(pg.get_text("text") or "" for pg in doc_fitz)
    except Exception:
        doc_fitz = None
    if len(texto.strip()) < 40 and shutil.which("pdftotext"):
        try:
            texto = subprocess.check_output(["pdftotext", "-layout", ruta_pdf, "-"], timeout=30, text=True, errors="ignore")
        except Exception:
            texto = ""
    if len(texto.strip()) < 40:
        for mod in ("pypdf", "PyPDF2"):
            try:
                m = __import__(mod)
                reader = m.PdfReader(ruta_pdf)
                texto = "\n".join(pg.extract_text() or "" for pg in reader.pages)
                if len(texto.strip()) >= 40:
                    break
            except Exception:
                pass
    if len(texto.strip()) < 40 and shutil.which("tesseract"):
        if doc_fitz is not None:
            try:
                partes = []
                for idx in range(min(8, len(doc_fitz))):
                    img = f"{ruta_pdf}_ocr_{idx}.png"
                    doc_fitz[idx].get_pixmap(dpi=180).save(img)
                    try:
                        partes.append(subprocess.check_output(["tesseract", img, "stdout", "-l", "spa"], timeout=30, text=True, errors="ignore"))
                    finally:
                        if os.path.exists(img):
                            os.remove(img)
                texto = "\n".join(partes)
            except Exception:
                pass
        elif shutil.which("pdftoppm"):
            tmp_pref = ruta_pdf + "_ocr"
            try:
                subprocess.run(["pdftoppm", "-png", "-r", "180", "-f", "1", "-l", "8", ruta_pdf, tmp_pref], timeout=45, check=False)
                partes = []
                for fn in sorted(os.listdir(os.path.dirname(ruta_pdf))):
                    if fn.startswith(os.path.basename(tmp_pref)) and fn.endswith(".png"):
                        img = os.path.join(os.path.dirname(ruta_pdf), fn)
                        partes.append(subprocess.check_output(["tesseract", img, "stdout", "-l", "spa"], timeout=30, text=True, errors="ignore"))
                        os.remove(img)
                texto = "\n".join(partes)
            except Exception:
                pass
    if doc_fitz is not None:
        try:
            doc_fitz.close()
        except Exception:
            pass
    return re.sub(r"\n{3,}", "\n\n", texto or "").strip()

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
    const cat = Array.from(document.querySelectorAll('a, button')).find(el => el.offsetParent !== null && /notificaciones\s+por\s+estados/i.test(el.innerText || ''));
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
  const out = [];
  document.querySelectorAll('table a[href], a[href*="get_file"], a[href*="/documents/"]').forEach(a => {
    const nombre = (a.innerText || '').trim();
    if (!nombre || !/\.pdf/i.test(nombre)) return;
    out.push({ nombre, href: a.href });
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

def navegar_y_descargar_auto(proc, fecha_obj, palabras_extra):
    open(RUTA_LOG, "w", encoding="utf-8").close()
    filtros = derivar_filtros(proc)
    rad = filtros["radicado"]
    os.makedirs(CARPETA_DESCARGAS, exist_ok=True)
    log(f"Inicio incógnito | rad={rad} | fecha={fecha_obj} | filtros={filtros}")

    app = QApplication.instance() or QApplication(sys.argv)
    profile = QWebEngineProfile()
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
    page = QWebEnginePage(profile)
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.PdfViewerEnabled, False)

    st = {
        "profile": profile, "page": page, "fase": "inicio", "done": False, "err": "",
        "resultado": None, "descarga_dest": "", "descarga_ok": False, "recargado": False,
        "paso_filtro": 0, "reintentos_paso": 0, "docs_tabla": [], "busqueda_interna_hecha": False,
        "cat_clicks": 0,
    }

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
        st["descarga_dest"] = ruta_dest
        st["descarga_ok"] = False
        if os.path.exists(ruta_dest):
            try:
                os.remove(ruta_dest)
            except Exception:
                pass
        js_fetch = (
            "(async function(u){try{const r=await fetch(u,{credentials:'include'});if(!r.ok)return 'ERR:'+r.status;"
            "const b=new Uint8Array(await r.arrayBuffer());let s='';for(let i=0;i<b.byteLength;i+=8192)"
            "s+=String.fromCharCode.apply(null,b.subarray(i,i+8192));return 'B64:'+btoa(s);}catch(e){return 'ERR:'+e;}})("
            + json.dumps(url_doc) + ")"
        )
        def tras_fetch(res):
            if isinstance(res, str) and res.startswith("B64:"):
                raw = base64.b64decode(res[4:])
                if len(raw) > 500:
                    with open(ruta_dest, "wb") as f:
                        f.write(raw)
                    log(f"Descarga fetch OK ({len(raw)} bytes)")
                    al_terminar(True)
                    return
            log(f"Fetch devolvió {str(res)[:60]}; intentando descarga directa...")
            page.load(QUrl(url_doc))
            def esperar_dl(intentos=0):
                if st["descarga_ok"] or (os.path.exists(ruta_dest) and os.path.getsize(ruta_dest) > 500):
                    al_terminar(True)
                elif intentos < 24:
                    QTimer.singleShot(500, lambda: esperar_dl(intentos + 1))
                else:
                    al_terminar(False)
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
        if fecha_obj and usar_fechas:
            try:
                dt = datetime.strptime(fecha_obj, "%Y-%m-%d")
                d1, d2 = dt - timedelta(days=1), dt + timedelta(days=2)
                f_ini_iso, f_fin_iso = d1.strftime("%Y-%m-%d"), d2.strftime("%Y-%m-%d")
                f_ini_es, f_fin_es = d1.strftime("%d/%m/%Y"), d2.strftime("%d/%m/%Y")
            except Exception:
                pass
        params = {
            "usar_fechas": bool(fecha_obj) and usar_fechas,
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
                elif con_fechas and fecha_obj:
                    log("Sin resultados tras entrar en categoría; reintentando BUSCAR sin filtro de fechas...")
                    aplicar_fechas_y_buscar(usar_fechas=False)
                else:
                    terminar("El despacho no mostró publicaciones en 'Notificaciones por Estados'.")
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
            elif con_fechas and fecha_obj:
                log("0 tarjetas con filtro de fecha; reintentando BUSCAR sin filtro de fechas...")
                aplicar_fechas_y_buscar(usar_fechas=False)
            else:
                terminar("El despacho no mostró publicaciones en Publicaciones Procesales.")
        page.runJavaScript(js, tras_cards)

    def recolectar_docs_detalle(intentos=0):
        def tras_docs(raw):
            try:
                docs = json.loads(raw or "[]")
            except Exception:
                docs = []
            if not docs and intentos < (4 if st["busqueda_interna_hecha"] else 30):
                QTimer.singleShot(1500, lambda: recolectar_docs_detalle(intentos + 1))
                return
            if not docs and st["docs_tabla"]:
                log("El filtro dejó la tabla vacía; uso la lista completa de documentos.")
            elif not docs:
                terminar("Abrí el detalle de la publicación pero no aparecieron PDFs adjuntos.")
                return
            pat_rad = rf"(?:{re.escape(filtros['anio'])}[\s._-]*0*{re.escape(filtros['consecutivo_sin_ceros'])}\b|\b0*{re.escape(filtros['consecutivo_sin_ceros'])}[\s._-]+{re.escape(filtros['anio'])}\b|{re.escape(rad)})" if filtros["anio"] and filtros["consecutivo_sin_ceros"] else re.escape(rad) if filtros["anio"] and filtros["consecutivo_sin_ceros"] else re.escape(rad)
            ya_esta_auto = any(re.search(pat_rad, _norm(d["nombre"])) and not re.match(r"^\d+\s+ESTADO\b", _norm(d["nombre"])) for d in docs)
            if not ya_esta_auto and not st["busqueda_interna_hecha"] and filtros["consecutivo"]:
                st["busqueda_interna_hecha"] = True
                st["docs_tabla"] = docs
                log(f"Filtrando tabla interna por consecutivo {filtros['consecutivo']}...")
                page.runJavaScript(
                    f"{JS_FILTER_DOCS}({json.dumps(filtros['consecutivo'])})",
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
            estado_doc = next((d for d in st["docs_tabla"] if re.search(r"\bestado\b", d["nombre"], re.I)), None)
            if estado_doc:
                tmp_est = plataforma.tmp("estado_rama_tmp.pdf")
                bajar_archivo(estado_doc["href"], tmp_est, lambda ok: procesar_estado_y_elegir_auto(tmp_est if ok else ""))
            else:
                procesar_estado_y_elegir_auto("")
        page.runJavaScript(JS_COLLECT_DOCS, tras_docs)

    def procesar_estado_y_elegir_auto(ruta_est):
        anotacion, fila = "", ""
        if ruta_est and os.path.exists(ruta_est):
            txt_est = leer_pdf_completo(ruta_est)
            anotacion, fila = extraer_pista_desde_estado(txt_est, rad, proc.get("nombre", ""))
            log(f"Pista en tabla de estado: anotacion='{anotacion}' | fila='{fila[:140]}'")
        pistas = set(_norm(anotacion + " " + palabras_extra).split())
        pistas -= {"AUTO", "DE", "DEL", "LA", "EL", "LOS", "LAS", "POR", "CON", "PARA", "QUE", "DOCUMENTO", "DESCARGA", "RESUMEN"}
        apellidos = [w for w in _norm(proc.get("nombre", "")).split() if len(w) >= 4]
        pat_rad = rf"(?:{re.escape(filtros['anio'])}[\s._-]*0*{re.escape(filtros['consecutivo_sin_ceros'])}\b|\b0*{re.escape(filtros['consecutivo_sin_ceros'])}[\s._-]+{re.escape(filtros['anio'])}\b|{re.escape(rad)})" if filtros["anio"] and filtros["consecutivo_sin_ceros"] else re.escape(rad)

        mejor_doc, mejor_pts = None, -999
        for d in st["docs_tabla"]:
            u = _norm(d["nombre"])
            pts = 0
            es_lista_estado = bool(re.match(r"^\d+\s+ESTADO\b", u))
            if es_lista_estado:
                pts -= 100
            if re.search(pat_rad, u):
                pts += 130
            if any(ap in u for ap in apellidos):
                pts += 60
            for p in pistas:
                if len(p) >= 4 and p in u:
                    pts += 35
            if "AUTO" in u and not es_lista_estado:
                pts += 15
            if pts > mejor_pts:
                mejor_pts, mejor_doc = pts, d

        if not mejor_doc or mejor_pts < 40:
            nombres_disp = ", ".join(d["nombre"] for d in st["docs_tabla"][:15])
            terminar(f"No hallé un Auto individual para {filtros['anio']}-{filtros['consecutivo']}. Archivos visibles: {nombres_disp}")
            return

        fecha_tag = fecha_obj or "sin_fecha"
        nombre_final = f"{_slug(proc['nombre'])}_{fecha_tag}_{_slug(re.sub(r'\.pdf$', '', mejor_doc['nombre'], flags=re.I))}.pdf"
        ruta_final = os.path.join(CARPETA_DESCARGAS, nombre_final)

        def al_bajar_auto(ok):
            if not ok or not (os.path.exists(ruta_final) and os.path.getsize(ruta_final) > 500):
                terminar(f"Encontré '{mejor_doc['nombre']}', pero el portal no entregó el archivo binario.")
                return
            contenido = leer_pdf_completo(ruta_final)
            terms = terminos_rama.registrar_desde_pdf(proc.get("nombre", ""), rad, proc.get("despacho", ""), fecha_obj, contenido, mejor_doc["nombre"])
            st["resultado"] = {
                "terminos_detectados_y_calculados": terms,
                "ok": True, "modo": "incognito", "proceso": proc.get("nombre"), "radicado": rad,
                "despacho": proc.get("despacho"), "fecha_publicacion": fecha_obj,
                "anotacion_en_estado": anotacion or "No especificada", "fila_en_estado": fila,
                "documento_descargado": mejor_doc["nombre"], "archivo_guardado": ruta_final,
                "contenido_completo_pdf": contenido[:9000],
            }
            terminar("")

        bajar_archivo(mejor_doc["href"], ruta_final, al_bajar_auto)

    def on_load_inicio(ok):
        if st["fase"] != "inicio":
            return
        if not ok:
            if not st["recargado"]:
                st["recargado"] = True
                QTimer.singleShot(3000, lambda: page.load(QUrl(URL_INICIO)))
                return
            terminar("No se pudo abrir Publicaciones Procesales en modo incógnito.")
            return
        st["fase"] = "filtrando"
        QTimer.singleShot(1500, ejecutar_paso_filtro)

    page.loadFinished.connect(on_load_inicio)
    QTimer.singleShot(300000, lambda: terminar("Tiempo máximo de 5 minutos agotado navegando Publicaciones Procesales."))
    try:
        page.load(QUrl(URL_INICIO))
        app.exec()
        res_final = st["resultado"] if st["resultado"] else {"ok": False, "mensaje": st["err"] or "No se pudo completar la descarga."}
    finally:
        st["done"] = True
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

def ejecutar_solicitud(consulta):
    proc, err = seleccionar_proceso(consulta)
    if err:
        return {"ok": False, "mensaje": err}
    fecha_obj = extraer_fecha_consulta(consulta)
    if not fecha_obj:
        pubs = (proc.get("historial_portal") or []) + (proc.get("novedades") or [])
        fechas = sorted([p.get("fecha_iso", "") for p in pubs if p.get("fecha_iso")], reverse=True)
        if fechas:
            fecha_obj = fechas[0]
    return navegar_y_descargar_auto(proc, fecha_obj, consulta)

if __name__ == "__main__":
    q = " ".join(sys.argv[1:]).strip()
    if not q:
        print(json.dumps({"ok": False, "mensaje": "Indica el radicado o nombre del proceso a descargar."}, ensure_ascii=False, indent=2))
        sys.exit(1)
    print(json.dumps(ejecutar_solicitud(q), ensure_ascii=False, indent=2))
