import plataforma
import terminos_rama
import json
import os
import re
import sys
import unicodedata
from datetime import datetime
from urllib.parse import quote

if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWidgets import QApplication
import shiboken6
import memoria_agente

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_JSON = os.path.join(BASE, "radicados.json")
URL_BUSQUEDA = os.environ.get("RAMA_URL_TEST") or "https://publicacionesprocesales.ramajudicial.gov.co/web/publicaciones-procesales/search?q="

MESES = {
    "ene": 1, "jan": 1, "feb": 2, "mar": 3, "abr": 4, "apr": 4,
    "may": 5, "jun": 6, "jul": 7, "ago": 8, "aug": 8,
    "sep": 9, "sept": 9, "set": 9, "oct": 10, "nov": 11, "dic": 12, "dec": 12,
}

DEPTOS_POR_COD = {
    "05": "antioquia", "08": "atlantico", "11": "bogota", "13": "bolivar",
    "15": "boyaca", "17": "caldas", "18": "caqueta", "19": "cauca",
    "20": "cesar", "23": "cordoba", "25": "cundinamarca", "27": "choco",
    "41": "huila", "44": "guajira", "47": "magdalena", "50": "meta",
    "52": "narino", "54": "santander", "63": "quindio", "66": "risaralda",
    "68": "santander", "70": "sucre", "73": "tolima", "76": "valle",
}
MUNICIPIOS_POR_COD = {
    "13001": "cartagena", "08001": "barranquilla", "11001": "bogota",
    "05001": "medellin", "76001": "cali", "47001": "santa marta",
    "70001": "sincelejo", "23001": "monteria", "20001": "valledupar",
    "68001": "bucaramanga", "54001": "cucuta", "66001": "pereira",
    "17001": "manizales", "73001": "ibague", "50001": "villavicencio",
    "52001": "pasto", "41001": "neiva", "63001": "armenia", "19001": "popayan",
    "15001": "tunja", "44001": "riohacha", "27001": "quibdo",
    "18001": "florencia", "85001": "yopal",
}
ESPECIALIDADES_POR_COD = {
    "10": "familia", "03": "civil", "05": "laboral",
    "04": "penal", "09": "promiscuo", "33": "administrativo",
}
CIUDADES_COLOMBIA = set(MUNICIPIOS_POR_COD.values())
ESPECIALIDADES_CONOCIDAS = {"familia", "civil", "laboral", "penal", "administrativo", "promiscuo"}
MAX_PAGINAS_FASE = {"largo": 3, "corto": 8, "nombre": 4}

JS_INSPECCIONAR = r"""((radicado, tokens, modo, paginaActual) => {
  const body = (document.body && document.body.innerText) ? document.body.innerText : '';
  const tituloPag = document.title || '';
  const radStr = String(radicado || '').trim();
  const radicadoBuscado = radStr.replace(/\D/g, '');
  let anio = '', cons = '';
  if (radicadoBuscado.length === 23) {
    anio = radicadoBuscado.slice(12, 16);
    cons = String(parseInt(radicadoBuscado.slice(16, 21), 10));
  } else {
    const mc = radStr.match(/(19\d{2}|20\d{2})\D+(\d{1,5})/);
    if (mc) { anio = mc[1]; cons = String(parseInt(mc[2], 10)); }
  }
  const sep0 = '[\\s\\-./]*', sepN = '[\\s\\-./]+';
  const cortoRe = (anio && cons)
    ? new RegExp('(?:^|\\D)(?:' + anio + '(?:\\s*de\\s*|' + sep0 + ')0*' + cons + '(?:' + sepN + '0\\d)?|0*' + cons + '(?:\\s*de\\s*|' + sepN + ')' + anio + ')(?=\\D|$)', 'i')
    : null;

  const coincideRad = (txt) => {
    if (!radicadoBuscado && !cortoRe) return true;
    const soloDig = txt.replace(/\D/g, '');
    if (radicadoBuscado.length === 23 && soloDig.includes(radicadoBuscado)) return true;
    if (modo === 'largo' || modo === 'completo') return false;
    return cortoRe ? cortoRe.test(txt) : false;
  };

  const reFecha = /(?:el\s+d[ií]a\s+\d{1,2}[\s\-./]+[a-zA-Z]{3,4}\.?[\s\-./]+\d{4}|\b\d{1,2}[/-]\d{1,2}[/-]20\d{2}\b|\b20\d{2}-\d{2}-\d{2}\b)/i;
  const out = [], seen = new Set();
  const tk = Array.isArray(tokens) ? tokens : [];

  document.querySelectorAll('.list-group-item, .asset-entry, .search-results-list li, li').forEach(el => {
    const txt = (el.innerText || '').trim();
    if (!reFecha.test(txt) || txt.length > 1400) return;
    const nn = txt.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');
    const hits = tk.filter(t => nn.includes(t)).length;
    const tieneRad = coincideRad(txt);
    if (modo === 'nombre') {
      if (!tieneRad && hits < Math.min(2, Math.max(1, tk.length))) return;
    } else if (!tieneRad) {
      return;
    }
    const largo = radicadoBuscado.length === 23 && txt.replace(/\D/g, '').includes(radicadoBuscado);
    const a = el.querySelector('a[href]');
    const titulo = a ? a.innerText.trim() : txt.split('\n')[0].trim();
    const key = titulo + '|' + txt.slice(0, 80);
    if (seen.has(key)) return;
    seen.add(key);
    out.push({
      titulo,
      enlace: a ? a.href : '',
      posible: (modo === 'nombre' && !tieneRad),
      largo,
      tiene_rad: tieneRad,
      hits,
      texto: txt.replace(/\s+/g, ' ').trim()
    });
  });

  // Detectar enlace a la página siguiente en paginador Liferay / Bootstrap
  const hrefActual = window.location.href;
  const pagSiguienteStr = String((Number(paginaActual) || 1) + 1);
  let nextUrl = '';
  const esLinkValido = (a) => {
    if (!a || !a.href) return false;
    const href = String(a.href).trim();
    if (!/^https?:\/\//i.test(href) || href === hrefActual) return false;
    const li = a.closest('li');
    if (li && (li.classList.contains('disabled') || li.getAttribute('aria-disabled') === 'true')) return false;
    if (a.classList.contains('disabled') || a.getAttribute('aria-disabled') === 'true') return false;
    return true;
  };
  const candPag = Array.from(document.querySelectorAll(
    '.pagination a[href], .lfr-pagination a[href], .lfr-pagination-buttons a[href], a.page-link[href], a[rel="next"][href], a[aria-label], a[title]'
  ));
  for (const a of candPag) {
    if (!esLinkValido(a)) continue;
    const txt = (a.innerText || '').trim();
    const aria = ((a.getAttribute('aria-label') || '') + ' ' + (a.getAttribute('title') || '')).trim();
    const rel = (a.getAttribute('rel') || '').toLowerCase();
    if (rel === 'next' || /^(siguiente|next|›|»|>)$/i.test(txt) || /\b(siguiente|next)\b/i.test(aria)) {
      nextUrl = a.href;
      break;
    }
  }
  if (!nextUrl) {
    for (const a of candPag) {
      if (!esLinkValido(a)) continue;
      const txt = (a.innerText || '').trim();
      if (txt === pagSiguienteStr && (a.closest('.pagination, .lfr-pagination, nav') || /[?&](?:cur|page|start)=/i.test(a.href))) {
        nextUrl = a.href;
        break;
      }
    }
  }

  const bodyDig = body.replace(/\D/g, '');
  const rawRadHit = (radicadoBuscado.length === 23 && bodyDig.includes(radicadoBuscado));
  const esError = /\b(500|502|503|504)\b|bad\s+gateway|service\s+unavailable|gateway\s+time-?out|error\s+del\s+servidor|no\s+se\s+puede\s+acceder/i.test(tituloPag + ' ' + body.slice(0, 1500));
  const tieneUI = /publicaciones\s+procesales/i.test(body) && (!!document.querySelector('input[type="text"], input[type="search"]') || /b[uú]squeda|resultados?/i.test(body));
  const matchResultados = body.match(/\b(\d+)\s+results?\s+for\b|\b(\d+)\s+resultados?\b|\bde\s+(\d+)\s+resultados?\b|\bof\s+(\d+)\s+results?\b/i);
  const resultadosTotal = matchResultados ? Number(matchResultados[1] || matchResultados[2] || matchResultados[3] || matchResultados[4]) : null;
  const ceroResultados = resultadosTotal === 0 || /no\s+se\s+encontraron\s+resultados|no\s+results\s+were\s+found/i.test(body);

  return JSON.stringify({
    items: out,
    raw_rad_hit: rawRadHit,
    es_error: esError,
    tiene_ui: tieneUI,
    cero_resultados: ceroResultados,
    resultados_total: resultadosTotal,
    next_url: nextUrl,
    largo_body: body.trim().length
  });
})"""


def _norm(texto):
    t = unicodedata.normalize("NFD", str(texto or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", t).strip()


def parsear_fecha_es(texto):
    t = texto or ""
    m = re.search(r"el\s+d[ií]a\s+(\d{1,2})[\s\-./]+([a-zA-Z]{3,4})\.?[\s\-./]+(\d{4})", t, re.I)
    if m:
        dia, mes_txt, anio = int(m.group(1)), m.group(2).lower()[:4], int(m.group(3))
        mes = MESES.get(mes_txt) or MESES.get(mes_txt[:3])
        return f"{anio:04d}-{mes:02d}-{dia:02d}" if mes else ""
    m_iso = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", t)
    if m_iso:
        return f"{m_iso.group(1)}-{m_iso.group(2)}-{m_iso.group(3)}"
    m_num = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](20\d{2})\b", t)
    if m_num:
        d, mo, y = int(m_num.group(1)), int(m_num.group(2)), int(m_num.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    return ""


def rad_corto(rad):
    s = str(rad or "").strip()
    d = re.sub(r"\D", "", s)
    if len(d) == 23:
        return d[12:16] + "-" + d[16:21]
    m = re.match(r"^(19\d{2}|20\d{2})\D+(\d{1,5})(?:\D+\d{2})?$", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):05d}"
    return ""


def tokens_nombre(nombre):
    t = _norm(nombre)
    stop = {
        "contra", "demandado", "demandante", "proceso", "ejecutivo", "verbal",
        "sociedad", "ltda", "los", "las", "para", "sin", "nombre", "expediente",
        "vigilancia", "sucesion", "alimentos", "divorcio", "custodia", "ordinario",
    }
    out = []
    for w in re.findall(r"[a-z]{4,}", t):
        if w not in stop and w not in out:
            out.append(w)
    return out[:6]


def tokens_partes(proc):
    """Combina tokens normalizados de nombre, alias, partes, demandante y demandado."""
    if not isinstance(proc, dict):
        return tokens_nombre(proc)
    campos = " ".join(
        str(proc.get(k) or "")
        for k in ("nombre", "alias", "partes", "demandante", "demandado")
    )
    return tokens_nombre(campos)


def perfil_despacho(proc):
    """Extrae código de 12 dígitos, ciudad/depto, especialidad y número de juzgado."""
    proc = proc or {}
    desp = _norm(proc.get("despacho") or proc.get("juzgado") or "")
    rad_d = re.sub(r"\D", "", str(proc.get("radicado") or ""))
    cod12 = rad_d[:12] if len(rad_d) == 23 else ""
    ciudades = set()
    deptos = set()
    especialidades = set()
    if len(rad_d) == 23:
        if rad_d[:5] in MUNICIPIOS_POR_COD:
            ciudades.add(MUNICIPIOS_POR_COD[rad_d[:5]])
        if rad_d[:2] in DEPTOS_POR_COD:
            deptos.add(DEPTOS_POR_COD[rad_d[:2]])
        if rad_d[7:9] in ESPECIALIDADES_POR_COD:
            especialidades.add(ESPECIALIDADES_POR_COD[rad_d[7:9]])
    for c in CIUDADES_COLOMBIA:
        if c in desp:
            ciudades.add(c)
    for d in DEPTOS_POR_COD.values():
        if d in desp:
            deptos.add(d)
    for e in ESPECIALIDADES_CONOCIDAS:
        if e in desp:
            especialidades.add(e)
    m_num = re.search(r"juzgado\s+0*(\d{1,3})\b", desp)
    num_juzgado = int(m_num.group(1)) if m_num else None
    return {
        "cod12": cod12,
        "ciudades": ciudades,
        "deptos": deptos,
        "especialidades": especialidades,
        "num_juzgado": num_juzgado,
    }


def _tiene_conflicto_despacho(txt_norm, txt_dig, perfil):
    """Barrera anti-falsos-positivos: descarta estados de otros juzgados/ciudades/especialidades."""
    cod12 = perfil["cod12"]
    if cod12:
        for m23 in re.findall(r"(?<!\d)(?:\d[\s\-]?){23}(?!\d)", txt_norm):
            d23 = re.sub(r"\D", "", m23)
            if len(d23) == 23 and d23[:12] != cod12:
                return True
    ciudades_propias = perfil["ciudades"]
    if ciudades_propias:
        menciona_propia = any(c in txt_norm for c in ciudades_propias) or any(d in txt_norm for d in perfil["deptos"])
        if not menciona_propia:
            otras = CIUDADES_COLOMBIA - ciudades_propias
            if any(re.search(rf"\b{re.escape(oc)}\b", txt_norm) for oc in otras):
                return True
    esp_propias = perfil["especialidades"]
    if esp_propias:
        menciona_esp_propia = any(e in txt_norm for e in esp_propias)
        if not menciona_esp_propia:
            otras_esp = (ESPECIALIDADES_CONOCIDAS - esp_propias) - {"promiscuo"}
            for oe in otras_esp:
                if re.search(rf"\bjuzgado\b[^.\n]{{0,45}}\b{re.escape(oe)}\b", txt_norm):
                    return True
    return False


def _coincide_despacho(txt_norm, txt_dig, perfil):
    if perfil["cod12"] and perfil["cod12"] in txt_dig:
        return True
    ciudad_ok = any(c in txt_norm for c in perfil["ciudades"]) or any(d in txt_norm for d in perfil["deptos"])
    esp_ok = any(e in txt_norm for e in perfil["especialidades"])
    if ciudad_ok and esp_ok:
        if perfil["num_juzgado"] is not None:
            m_num = re.search(r"juzgado\s+0*(\d{1,3})\b", txt_norm)
            if m_num and int(m_num.group(1)) != perfil["num_juzgado"]:
                return False
        return True
    return False


def elegir_por_corto(items, ntok=None, formato="auto", proc=None):
    """Filtra coincidencias por radicado corto cruzando partes y despacho para evitar falsos positivos nacionales."""
    toks = tokens_partes(proc or {})
    ntok_eff = len(toks) if toks else int(ntok or 0)
    perfil = perfil_despacho(proc)
    confirmados = []
    for it in items or []:
        txt_norm = _norm((it.get("titulo") or "") + " " + (it.get("texto") or ""))
        txt_dig = re.sub(r"\D", "", txt_norm)
        if it.get("largo"):
            confirmados.append(it)
            continue
        if _tiene_conflicto_despacho(txt_norm, txt_dig, perfil):
            continue
        hits = sum(1 for t in toks if t in txt_norm) if toks else int(it.get("hits", 0))
        desp_ok = _coincide_despacho(txt_norm, txt_dig, perfil)
        if ntok_eff >= 2:
            if hits >= 2 or (hits >= 1 and desp_ok):
                confirmados.append(it)
            elif hits == 0 and desp_ok:
                confirmados.append(it)
        elif ntok_eff == 1:
            if hits >= 1 and (desp_ok or formato == "corto"):
                confirmados.append(it)
            elif hits == 0 and desp_ok:
                confirmados.append(it)
        else:
            if desp_ok:
                confirmados.append(it)
    return confirmados


def filtrar_por_nombre(items, proc):
    """Separa coincidencias por nombre en confirmadas (con radicado o despacho exacto) y posibles."""
    toks = tokens_partes(proc or {})
    perfil = perfil_despacho(proc)
    confirmados, posibles = [], []
    for it in items or []:
        txt_norm = _norm((it.get("titulo") or "") + " " + (it.get("texto") or ""))
        txt_dig = re.sub(r"\D", "", txt_norm)
        if it.get("largo"):
            confirmados.append(it)
            continue
        if _tiene_conflicto_despacho(txt_norm, txt_dig, perfil):
            continue
        hits = sum(1 for t in toks if t in txt_norm) if toks else int(it.get("hits", 0))
        desp_ok = _coincide_despacho(txt_norm, txt_dig, perfil)
        if it.get("tiene_rad") and (hits >= 1 or desp_ok):
            confirmados.append(it)
        elif hits >= 2 and desp_ok:
            confirmados.append(it)
        elif hits >= min(2, max(1, len(toks))):
            posibles.append(it)
    return confirmados, posibles


def planificar_fases(proc):
    """Determina los niveles de búsqueda activos para un proceso: largo (23d), corto y nombre."""
    rad = str(proc.get("radicado") or "").strip()
    rad_dig = re.sub(r"\D", "", rad)
    fmt = str(proc.get("formato", "auto")).lower().strip()
    corto = rad_corto(rad)
    toks = tokens_partes(proc)
    if fmt == "largo":
        return ["largo"] if len(rad_dig) == 23 else (["corto"] if corto else [])
    if fmt == "corto":
        return ["corto"] if corto else (["nombre"] if len(toks) >= 2 else [])
    fases = []
    if len(rad_dig) == 23:
        fases.append("largo")
    if corto:
        fases.append("corto")
    if len(toks) >= 2:
        fases.append("nombre")
    return fases or ["largo"]


def notificar_avatar(mensaje):
    sock = QLocalSocket()
    sock.connectToServer(plataforma.SOCKET_IPC)
    if sock.waitForConnected(400):
        sock.write(("decir:" + mensaje).encode("utf-8"))
        sock.flush()
        sock.waitForBytesWritten(400)


def _destruir_webengine(page, profile, app):
    """Destruye QWebEnginePage estrictamente antes que QWebEngineProfile para evitar fugas y avisos de QtWebEngine."""
    try:
        if page is not None and shiboken6.isValid(page):
            try:
                page.triggerAction(QWebEnginePage.WebAction.Stop)
            except Exception:
                pass
            shiboken6.delete(page)
    except Exception:
        pass
    try:
        if app is not None:
            app.sendPostedEvents(None, QEventLoop.ProcessEventsFlag.DeferredDeletion)
            app.processEvents()
    except Exception:
        pass
    try:
        if profile is not None and shiboken6.isValid(profile):
            shiboken6.delete(profile)
    except Exception:
        pass
    try:
        if app is not None:
            app.sendPostedEvents(None, QEventLoop.ProcessEventsFlag.DeferredDeletion)
            app.processEvents()
    except Exception:
        pass


def _clave_item(item):
    return (item.get("titulo") or "", (item.get("texto") or "")[:90])


def _fusionar_items(actuales, nuevos):
    vistos = {_clave_item(i) for i in actuales}
    out = list(actuales)
    for i in nuevos or []:
        k = _clave_item(i)
        if k not in vistos:
            vistos.add(k)
            out.append(i)
    return out


def consultar_todos(procesos):
    url_base = os.environ.get("RAMA_URL_TEST") or URL_BUSQUEDA
    app = QApplication.instance() or QApplication(sys.argv)
    profile = QWebEngineProfile()
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
    page = QWebEnginePage(profile)
    st = {
        "idx": 0, "intento": 0, "chequeos": 0, "token": 0, "res": {}, "listo": False,
        "fases_plan": [], "fase_pos": 0, "pagina": 1, "items_fase": [], "urls_fase": set(),
        "confirmados": [], "posibles": [], "fases_verificadas": [], "fases_error": [],
    }

    def terminar():
        if not st["listo"]:
            st["listo"] = True
            for p in procesos[st["idx"]:]:
                rad = str(p["radicado"]).strip()
                st["res"].setdefault(rad, {
                    "estado": "error_portal",
                    "detalle": "Tiempo máximo global agotado esperando respuesta del portal.",
                    "items": [],
                    "posibles": [],
                    "fases_verificadas": [],
                })
            app.quit()

    def fase_actual():
        if st["fase_pos"] < len(st["fases_plan"]):
            return st["fases_plan"][st["fase_pos"]]
        return ""

    def cerrar_proceso():
        proc_actual = procesos[st["idx"]]
        rad = str(proc_actual["radicado"]).strip()
        confirmados = list(st["confirmados"])
        vistos_conf = {_clave_item(i) for i in confirmados}
        posibles = [i for i in st["posibles"] if _clave_item(i) not in vistos_conf]
        for it in confirmados + posibles:
            it["fecha_iso"] = parsear_fecha_es(it.get("texto", ""))
        confirmados.sort(key=lambda x: x.get("fecha_iso") or "", reverse=True)
        posibles.sort(key=lambda x: x.get("fecha_iso") or "", reverse=True)
        fases_ok = list(st["fases_verificadas"])
        fases_err = list(st["fases_error"])

        if confirmados:
            estado = "ok_con_resultados"
            detalle = f"Portal verificado en fases {', '.join(fases_ok)} ({len(confirmados)} publicaciones halladas)."
        elif posibles:
            estado = "posible_coincidencia"
            detalle = f"Se hallaron {len(posibles)} posibles coincidencias por nombre (verificar radicado)."
        elif fases_ok:
            estado = "ok_sin_resultados"
            detalle = f"Portal verificado en fases {', '.join(fases_ok)}; sin publicaciones del proceso."
        else:
            estado = "error_portal"
            motivo = fases_err[-1][1] if fases_err else "Sin respuesta confirmada del portal."
            detalle = f"{motivo}"

        st["res"][rad] = {
            "estado": estado,
            "detalle": detalle,
            "items": confirmados,
            "posibles": posibles,
            "fases_verificadas": fases_ok,
        }
        st["idx"] += 1
        iniciar_radicado()

    def avanzar_fase():
        st["fase_pos"] += 1
        if st["fase_pos"] < len(st["fases_plan"]):
            iniciar_fase()
        else:
            cerrar_proceso()

    def cargar_url(url):
        st["chequeos"] = 0
        st["token"] += 1
        tok = st["token"]
        page.load(QUrl(url))
        QTimer.singleShot(
            45000,
            lambda: manejar_fallo_intento("Tiempo de carga excedido (45s)")
            if st.get("token") == tok and not st.get("listo") else None,
        )

    def lanzar_intento():
        if st["listo"] or st["idx"] >= len(procesos):
            terminar()
            return
        st["intento"] += 1
        proc_actual = procesos[st["idx"]]
        rad = str(proc_actual["radicado"]).strip()
        fase = fase_actual()
        if fase == "largo":
            q = re.sub(r"\D", "", rad)
        elif fase == "corto":
            q = '"' + rad_corto(rad) + '"'
        else:
            q = " ".join(tokens_partes(proc_actual)[:4])
        url = url_base + quote(q)
        st["urls_fase"].add(url)
        print(f"[rama] fase={fase} pag={st['pagina']} -> {q}", file=sys.stderr)
        cargar_url(url)

    def iniciar_fase():
        st["intento"] = 0
        st["pagina"] = 1
        st["items_fase"] = []
        st["urls_fase"] = set()
        lanzar_intento()

    def iniciar_radicado():
        if st["idx"] >= len(procesos):
            terminar()
            return
        proc_actual = procesos[st["idx"]]
        st["fases_plan"] = planificar_fases(proc_actual)
        st["fase_pos"] = 0
        st["confirmados"] = []
        st["posibles"] = []
        st["fases_verificadas"] = []
        st["fases_error"] = []
        if not st["fases_plan"]:
            cerrar_proceso()
            return
        iniciar_fase()

    def manejar_fallo_intento(motivo):
        if st.get("listo") or st["idx"] >= len(procesos):
            return
        if st["intento"] < 3:
            st["token"] += 1
            tok = st["token"]
            QTimer.singleShot(1500, lambda: lanzar_intento() if st.get("token") == tok and not st.get("listo") else None)
        else:
            st["fases_error"].append((fase_actual(), f"{motivo} tras 3 intentos."))
            avanzar_fase()

    def programar_chequeo(tok, espera_ms):
        if st.get("listo") or st["idx"] >= len(procesos):
            return
        proc_actual = procesos[st["idx"]]
        rad = str(proc_actual["radicado"]).strip()
        fase = fase_actual()
        toks = tokens_partes(proc_actual) if fase in ("corto", "nombre") else []
        modo = "completo" if fase == "largo" else fase
        script = f"({JS_INSPECCIONAR})({json.dumps(rad)}, {json.dumps(toks)}, {json.dumps(modo)}, {int(st['pagina'])})"
        QTimer.singleShot(
            espera_ms,
            lambda: page.runJavaScript(script, lambda raw: al_inspeccionar(tok, raw))
            if st.get("token") == tok and not st.get("listo") and shiboken6.isValid(page)
            else None,
        )

    def finalizar_fase_actual():
        proc_actual = procesos[st["idx"]]
        fase = fase_actual()
        items_totales = st["items_fase"]
        if fase not in st["fases_verificadas"]:
            st["fases_verificadas"].append(fase)
        if fase == "largo":
            st["confirmados"] = _fusionar_items(st["confirmados"], items_totales)
        elif fase == "corto":
            fmt = str(proc_actual.get("formato", "auto")).lower()
            elegidos = elegir_por_corto(items_totales, len(tokens_partes(proc_actual)), fmt, proc=proc_actual)
            print(f"[rama] corto: {len(items_totales)} candidatos en {st['pagina']} pág(s), {len(elegidos)} confirmados", file=sys.stderr)
            st["confirmados"] = _fusionar_items(st["confirmados"], elegidos)
        else:
            con_rad, solo_nom = filtrar_por_nombre(items_totales, proc_actual)
            st["confirmados"] = _fusionar_items(st["confirmados"], con_rad)
            st["posibles"] = _fusionar_items(st["posibles"], solo_nom)
        avanzar_fase()

    def al_inspeccionar(tok, raw):
        if st.get("listo") or st.get("token") != tok or st["idx"] >= len(procesos):
            return
        try:
            info = json.loads(raw or "{}")
        except Exception:
            info = {}

        if info.get("es_error"):
            manejar_fallo_intento("El portal devolvió un error HTTP o de servidor")
            return

        fase = fase_actual()
        items = info.get("items") or []
        next_url = str(info.get("next_url") or "").strip()
        total = info.get("resultados_total")
        tiene_ui = bool(info.get("tiene_ui"))
        cero = bool(info.get("cero_resultados"))

        if items:
            st["items_fase"] = _fusionar_items(st["items_fase"], items)

        max_pags = MAX_PAGINAS_FASE.get(fase, 3)
        puede_paginar = bool(next_url and next_url not in st["urls_fase"] and st["pagina"] < max_pags)

        # Página lista si ya hay items, si el portal confirmó 0 resultados, o si ya mostró UI con resultados y enlace siguiente
        if items or (tiene_ui and (cero or total == 0)) or (tiene_ui and puede_paginar):
            if puede_paginar and not cero:
                st["urls_fase"].add(next_url)
                st["pagina"] += 1
                print(f"[rama] fase={fase} paginando -> pág {st['pagina']}", file=sys.stderr)
                cargar_url(next_url)
                return
            finalizar_fase_actual()
            return

        st["chequeos"] += 1
        if st["chequeos"] < 6:
            programar_chequeo(tok, 1200)
        else:
            if fase == "largo" and info.get("raw_rad_hit"):
                manejar_fallo_intento("El radicado apareció en la página pero el formato HTML de resultados cambió")
                return
            if tiene_ui and isinstance(total, int) and total > 0:
                if puede_paginar:
                    st["urls_fase"].add(next_url)
                    st["pagina"] += 1
                    cargar_url(next_url)
                    return
                finalizar_fase_actual()
                return
            if isinstance(total, int) and total > 0:
                manejar_fallo_intento(f"El portal informó {total} resultados, pero no se pudieron leer elementos DOM")
            else:
                manejar_fallo_intento("El buscador del portal no terminó de renderizar")

    def al_cargar(ok):
        if st.get("listo") or st["idx"] >= len(procesos):
            return
        tok = st["token"]
        if not ok:
            manejar_fallo_intento("Fallo de red o conexión rechazada por el servidor")
            return
        programar_chequeo(tok, 1000)

    page.loadFinished.connect(al_cargar)
    QTimer.singleShot(max(300000, 120000 * max(1, len(procesos))), terminar)
    try:
        iniciar_radicado()
        app.exec()
        res = dict(st["res"])
    finally:
        st["listo"] = True
        try:
            page.loadFinished.disconnect(al_cargar)
        except Exception:
            pass
        st.clear()
        _destruir_webengine(page, profile, app)
        page = None
        profile = None
    return res


def main():
    hoy = datetime.now().strftime("%Y-%m-%d")
    hora = datetime.now().strftime("%Y-%m-%d %H:%M")
    if not os.path.exists(RUTA_JSON):
        return
    with open(RUTA_JSON, encoding="utf-8") as f_db:
        datos = json.load(f_db)
    procesos = [
        p for p in datos.get("procesos", [])
        if str(p.get("radicado", "")).strip() and p.get("activo", True) is not False
    ]
    if not procesos:
        return

    resultados = consultar_todos(procesos)
    nuevos_totales = 0
    errores_portal = []
    posibles = []
    verificados = 0

    for p in procesos:
        rad = str(p["radicado"]).strip()
        desde = p.get("desde") or datos.get("fecha_inicio_global") or hoy
        res = resultados.get(rad, {"estado": "error_portal", "detalle": "Sin respuesta.", "items": [], "fases_verificadas": []})
        estado = res["estado"]
        p["ultima_revision"] = hora
        p["estado_consulta"] = estado
        p["detalle_estado"] = res["detalle"]
        p["fases_verificadas"] = res.get("fases_verificadas") or []
        hallados = res["items"]

        if estado == "error_portal":
            errores_portal.append(p.get("nombre", rad))
            continue

        if estado == "posible_coincidencia":
            posibles.append(p.get("nombre", rad))
            p["posibles_coincidencias"] = hallados[:5] if hallados else (res.get("posibles") or [])[:5]
            continue
        p.pop("posibles_coincidencias", None)
        if res.get("posibles"):
            posibles.append(p.get("nombre", rad))
            p["posibles_coincidencias"] = res["posibles"][:5]

        verificados += 1
        p["historial_portal"] = hallados[:8]
        if hallados:
            visibles = p.get("ultimas_publicaciones_visibles") or []
            claves_visibles = {(v.get("fecha"), v.get("archivo")) for v in visibles if isinstance(v, dict)}
            nuevos_visibles = []
            for item in hallados[:5]:
                fecha_item = item.get("fecha_iso") or ""
                titulo_item = item.get("titulo") or ""
                if (fecha_item, titulo_item) not in claves_visibles:
                    nuevos_visibles.append({
                        "fecha": fecha_item,
                        "descripcion": (item.get("texto") or titulo_item)[:160],
                        "archivo": titulo_item,
                    })
            if nuevos_visibles:
                p["ultimas_publicaciones_visibles"] = (nuevos_visibles + visibles)[:6]

        recientes = [item for item in hallados if item.get("fecha_iso") and item["fecha_iso"] >= desde]
        ya_registradas = {(n.get("titulo"), n.get("fecha_iso")) for n in p.get("novedades", [])}
        for item in recientes:
            if (item["titulo"], item["fecha_iso"]) not in ya_registradas:
                p.setdefault("novedades", []).append(item)
                nuevos_totales += 1

    tmp_json = RUTA_JSON + ".tmp"
    with open(tmp_json, "w", encoding="utf-8") as archivo:
        json.dump(datos, archivo, ensure_ascii=False, indent=2)
    os.replace(tmp_json, RUTA_JSON)

    if len(errores_portal) == len(procesos):
        resumen = f"Alerta Rama Judicial ({hora}): No se pudo confirmar la consulta del portal para ninguno de los {len(procesos)} procesos."
    elif errores_portal:
        resumen = f"Revisión parcial Rama Judicial ({hora}): {verificados} verificados ({nuevos_totales} novedades), pero no se pudo confirmar la consulta de {len(errores_portal)} proceso(s): {', '.join(errores_portal)}."
    else:
        resumen = f"Revisión Rama Judicial ({hora}): {verificados} procesos verificados correctamente sin fallos del portal, {nuevos_totales} publicaciones nuevas desde la fecha de inicio."

    if posibles:
        resumen += f" ATENCIÓN: posible coincidencia por nombre (verificar radicado) en: {', '.join(dict.fromkeys(posibles))}."

    try:
        memoria_agente.guardar_memoria(resumen, ["rama_judicial", "publicaciones_procesales"])
    except Exception:
        pass
    proximos, _ = terminos_rama.evaluar_alertas(umbral_dias=2)
    if proximos:
        det = "; ".join(f"{x['proceso']} ({x['dias_habiles']}d -> vence {x['fecha_vencimiento']}, faltan {x['dias_restantes']} día(s) hábil(es))" for x in proximos)
        resumen += f" | ⚠️ ALERTA DE TÉRMINOS (<=2 días hábiles): {det}"
    if not os.environ.get("AVATAR_SIN_AVISO"):
        notificar_avatar(resumen)


if __name__ == "__main__":
    main()
