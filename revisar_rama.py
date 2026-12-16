import degradacion_servicios
import plataforma
import radicado_flexible
import resiliencia
import terminos_rama
import http.cookiejar
import json
import os
import re
import sys
import unicodedata
import urllib.request
from datetime import datetime
from html import unescape
from urllib.parse import quote, urlencode, urljoin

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

DEPTOS_POR_COD = dict(radicado_flexible.DEPTOS_COLOMBIA)
MUNICIPIOS_POR_COD = dict(radicado_flexible.MUNICIPIOS_COLOMBIA)
ENTIDADES_POR_COD = dict(radicado_flexible.ENTIDADES_JUDICIALES)
ESPECIALIDADES_POR_COD = dict(radicado_flexible.ESPECIALIDADES_JUDICIALES)
CIUDADES_COLOMBIA = set(MUNICIPIOS_POR_COD.values())
ESPECIALIDADES_CONOCIDAS = set(radicado_flexible.CATEGORIAS_DESPACHO)
CORPORACIONES_CONOCIDAS = set(radicado_flexible.CORPORACIONES_JUDICIALES)
MAX_PAGINAS_FASE = {"largo": 3, "nombre": 4}
# Límite de seguridad de la búsqueda corta (no es un tope funcional): se pagina hasta agotar
# los resultados que anuncia el portal; solo se corta aquí para evitar bucles infinitos.
MAX_PAGINAS_SEGURIDAD_CORTO = 60
ENV_MAX_PAGINAS_CORTO = "GEMMA_RAMA_MAX_PAGINAS_CORTO"
ENV_RETRY_MS = "GEMMA_RAMA_RETRY_MS"


def _espera_reintento_ms(intento=1):
    try:
        val = int(os.environ.get(ENV_RETRY_MS, "") or 1500)
    except ValueError:
        val = 1500
    base_s = max(0.02, val / 1000.0)
    espera_s = resiliencia.calcular_backoff(
        max(1, int(intento or 1)),
        base_delay=base_s,
        factor_backoff=2.0,
        max_delay=max(base_s, 15.0),
        jitter=0.0,
    )
    return max(20, int(round(espera_s * 1000)))


def reiniciar_estado_consulta_query(st):
    """Reinicia contadores, URLs visitadas y buffer de items de la consulta actual antes de cada intento."""
    st["pagina"] = 1
    st["chequeos"] = 0
    st["url_pagina_actual"] = ""
    st["urls_fase"] = set()
    st["urls_contadas_query"] = set()
    st["raw_leidos_query"] = 0
    st["fechas_stream_query"] = []
    st["todas_pags_con_fecha"] = True
    st["corte_fecha_query"] = False
    st["total_query"] = None
    st["tam_pagina_query"] = 0
    st["items_query_actual"] = []


def limite_paginas_fase(fase):
    """Límite de páginas por fase. Para 'corto' es el límite de seguridad configurable."""
    if fase == "corto":
        try:
            val = int(os.environ.get(ENV_MAX_PAGINAS_CORTO, "") or MAX_PAGINAS_SEGURIDAD_CORTO)
        except ValueError:
            val = MAX_PAGINAS_SEGURIDAD_CORTO
        return max(1, val)
    return MAX_PAGINAS_FASE.get(fase, 3)


def paginas_totales(total, tam_pagina):
    """Páginas que anuncia el portal: ceil(total / tamaño de página). None si no se puede saber."""
    if not isinstance(total, int) or total < 0 or not tam_pagina or tam_pagina <= 0:
        return None
    return max(1, -(-total // int(tam_pagina)))
MAX_PAGINAS_INICIO = 12
MAX_DETALLES_INICIO = 45
DELTA_BUSQUEDA = 200
PORTLET_INICIO_DEFAULT = "co_com_avanti_efectosProcesales_PublicacionesEfectosProcesalesPortletV2_INSTANCE_BIyXQFHVaYaq"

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
  const out = [], seen = new Set(), rawSeen = new Set(), fechasPagina = [];
  const tk = Array.isArray(tokens) ? tokens : [];

  document.querySelectorAll('.list-group-item, .asset-entry, .search-results-list li, li').forEach(el => {
    const txt = (el.innerText || '').trim();
    const mf = txt.match(reFecha);
    if (!mf || txt.length > 1400) return;
    const a = el.querySelector('a[href]');
    const titulo = a ? a.innerText.trim() : txt.split('\n')[0].trim();
    const key = titulo + '|' + txt.slice(0, 80);
    if (!rawSeen.has(key)) {
      rawSeen.add(key);
      fechasPagina.push(mf[0]);
    }
    const nn = txt.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');
    const hits = tk.filter(t => nn.includes(t)).length;
    const tieneRad = coincideRad(txt);
    if (modo === 'nombre') {
      if (!tieneRad && hits < Math.min(2, Math.max(1, tk.length))) return;
    } else if (!tieneRad) {
      return;
    }
    const largo = radicadoBuscado.length === 23 && txt.replace(/\D/g, '').includes(radicadoBuscado);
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
  const esError = /\b(500|502|503|504)\b(?!\s+result)|bad\s+gateway|service\s+unavailable|gateway\s+time-?out|error\s+del\s+servidor|no\s+se\s+puede\s+acceder/i.test(tituloPag + ' ' + body.slice(0, 1500));
  const tieneUI = /publicaciones\s+procesales/i.test(body) && (!!document.querySelector('input[type="text"], input[type="search"]') || /b[uú]squeda|resultados?/i.test(body));
  const matchResultados = body.match(/\b(\d+)\s+results?\s+for\b|\b(\d+)\s+resultados?\b|\bde\s+(\d+)\s+resultados?\b|\bof\s+(\d+)\s+results?\b/i);
  const resultadosTotal = matchResultados ? Number(matchResultados[1] || matchResultados[2] || matchResultados[3] || matchResultados[4]) : null;
  const ceroResultados = resultadosTotal === 0 || /no\s+se\s+encontraron\s+resultados|no\s+results\s+were\s+found/i.test(body);

  return JSON.stringify({
    items: out,
    raw_items_count: rawSeen.size,
    fechas_pagina: fechasPagina,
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
    info = radicado_flexible.analizar_radicado(rad)
    if info and info.get("corto"):
        return info["corto"]
    s = str(rad or "").strip()
    d = re.sub(r"\D", "", s)
    if len(d) == 23:
        return d[12:16] + "-" + d[16:21]
    m = re.match(r"^(19\d{2}|20\d{2})\D+(\d{1,6})(?:\D+\d{2})?$", s)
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


def tokens_parte_principal(proc):
    """Tokens exactos de la parte principal registrada para el proceso."""
    proc = proc or {}
    for campo in ("parte_principal", "demandante", "nombre", "partes"):
        valor = proc.get(campo)
        if valor:
            texto = re.split(r"\b(?:contra|vs\.?|versus)\b", str(valor), maxsplit=1, flags=re.I)[0]
            tokens = tokens_nombre(texto)
            if tokens:
                return tokens
    return []


def perfil_despacho(proc):
    """Extrae código de 12 dígitos, ciudad/depto, entidad/corporación, especialidad y número de despacho."""
    proc = proc or {}
    desp = _norm(proc.get("despacho") or proc.get("juzgado") or "")
    info_rad = radicado_flexible.analizar_radicado(proc.get("radicado") or "")
    rad_d = info_rad.get("digitos", "") if info_rad else re.sub(r"\D", "", str(proc.get("radicado") or ""))
    cod12 = rad_d[:12] if len(rad_d) == 23 else ""
    ciudades = set()
    deptos = set()
    especialidades = set()
    corporaciones = set()
    if len(rad_d) in (21, 23):
        if rad_d[:5] in MUNICIPIOS_POR_COD:
            ciudades.add(MUNICIPIOS_POR_COD[rad_d[:5]])
        if rad_d[:2] in DEPTOS_POR_COD:
            deptos.add(DEPTOS_POR_COD[rad_d[:2]])
        if rad_d[5:7] in ENTIDADES_POR_COD:
            corporaciones.add(ENTIDADES_POR_COD[rad_d[5:7]])
        if len(rad_d) == 23 and rad_d[7:9] in ESPECIALIDADES_POR_COD:
            esp_cod = ESPECIALIDADES_POR_COD[rad_d[7:9]]
            if esp_cod != "general":
                especialidades.add(esp_cod)
    if info_rad and info_rad.get("tipo") == "constitucional":
        corporaciones.add("corte constitucional")
        especialidades.add("constitucional")
    elif info_rad and info_rad.get("tipo") == "spoa_21":
        especialidades.add("penal")
    for c in CIUDADES_COLOMBIA:
        if re.search(rf"\b{re.escape(c)}\b", desp):
            ciudades.add(c)
    for d in DEPTOS_POR_COD.values():
        if re.search(rf"\b{re.escape(d)}\b", desp):
            deptos.add(d)
    for corp in CORPORACIONES_CONOCIDAS:
        if corp in desp:
            corporaciones.add(corp)
    for e in ESPECIALIDADES_CONOCIDAS:
        if e in desp:
            especialidades.add(e)
    m_num = re.search(r"(?:juzgado|sala|seccion|subseccion|despacho)\s+0*(\d{1,3})\b", desp)
    num_juzgado = int(m_num.group(1)) if m_num else None
    if num_juzgado is None:
        ordinales = {"primer": 1, "primero": 1, "primera": 1, "segundo": 2, "segunda": 2,
                     "tercer": 3, "tercero": 3, "tercera": 3, "cuarto": 4, "cuarta": 4,
                     "quinto": 5, "quinta": 5, "sexto": 6, "sexta": 6, "septimo": 7,
                     "septima": 7, "octavo": 8, "octava": 8, "noveno": 9, "novena": 9,
                     "decimo": 10, "decima": 10}
        m_ord = re.search(r"(?:juzgado|sala|seccion|subseccion|despacho)\s+(primer\w*|segund\w*|tercer\w*|cuart\w*|quint\w*|sext\w*|septim\w*|octav\w*|noven\w*|decim\w*)", desp)
        if m_ord:
            num_juzgado = ordinales.get(m_ord.group(1))
    jerarquias = {j for j in ("municipal", "circuito") if re.search(rf"\b{j}\b", desp)}
    return {
        "cod12": cod12,
        "ciudades": ciudades,
        "deptos": deptos,
        "especialidades": especialidades,
        "corporaciones": corporaciones,
        "num_juzgado": num_juzgado,
        "jerarquias": jerarquias,
        "registrado": bool(desp),
    }


def _coincide_despacho_exacto(txt_norm, txt_dig, perfil):
    """Exige identidad del despacho cuando una coincidencia solo depende del nombre."""
    if perfil.get("cod12") and perfil["cod12"] in txt_dig:
        return True
    if not perfil.get("registrado"):
        return False
    ciudades = perfil.get("ciudades") or set()
    corporaciones = perfil.get("corporaciones") or set()
    if ciudades and not any(re.search(rf"\b{re.escape(c)}\b", txt_norm) for c in ciudades):
        return False
    if corporaciones and not any(re.search(rf"\b{re.escape(c)}\b", txt_norm) for c in corporaciones):
        return False
    if not ciudades and not corporaciones:
        return False
    especialidades = perfil.get("especialidades") or set()
    if especialidades and not any(re.search(rf"\b{re.escape(e)}\b", txt_norm) for e in especialidades):
        return False
    jerarquias = perfil.get("jerarquias") or set()
    if jerarquias and not all(re.search(rf"\b{re.escape(j)}\b", txt_norm) for j in jerarquias):
        return False
    numero = perfil.get("num_juzgado")
    if numero is None:
        return False
    m_num = re.search(r"(?:juzgado|sala|seccion|subseccion|despacho)\s+0*(\d{1,3})\b", txt_norm)
    if m_num:
        return int(m_num.group(1)) == numero
    ordinales = {1: "primer(?:o|a)?", 2: "segund(?:o|a)?", 3: "tercer(?:o|a)?", 4: "cuart(?:o|a)?",
                 5: "quint(?:o|a)?", 6: "sext(?:o|a)?", 7: "septim(?:o|a)?", 8: "octav(?:o|a)?",
                 9: "noven(?:o|a)?", 10: "decim(?:o|a)?"}
    palabra = ordinales.get(numero)
    return bool(palabra and re.search(rf"(?:juzgado|sala|seccion|subseccion|despacho)\s+{palabra}\b", txt_norm))


def _tiene_conflicto_despacho(txt_norm, txt_dig, perfil):
    """Barrera anti-falsos-positivos: descarta estados de otros juzgados/ciudades/especialidades/corporaciones."""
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
                if re.search(rf"\b(?:juzgado|tribunal|sala|seccion|corte|consejo)\b[^.\n]{{0,55}}\b{re.escape(oe)}\b", txt_norm):
                    return True
    return False


def _coincide_despacho(txt_norm, txt_dig, perfil):
    if perfil["cod12"] and perfil["cod12"] in txt_dig:
        return True
    corp_ok = any(c in txt_norm for c in perfil.get("corporaciones") or ())
    ciudad_ok = any(c in txt_norm for c in perfil["ciudades"]) or any(d in txt_norm for d in perfil["deptos"])
    esp_ok = any(e in txt_norm for e in perfil["especialidades"])
    if corp_ok and (esp_ok or not perfil["especialidades"]):
        if perfil["num_juzgado"] is not None:
            m_num = re.search(r"(?:juzgado|sala|seccion|subseccion|despacho)\s+0*(\d{1,3})\b", txt_norm)
            if m_num and int(m_num.group(1)) != perfil["num_juzgado"]:
                return False
        return True
    if ciudad_ok and esp_ok:
        if perfil["num_juzgado"] is not None:
            m_num = re.search(r"(?:juzgado|sala|seccion|subseccion|despacho)\s+0*(\d{1,3})\b", txt_norm)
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
    """Mantiene confirmaciones con radicado y filtra homónimos de la fase por nombre."""
    toks = tokens_parte_principal(proc or {})
    perfil = perfil_despacho(proc)
    despacho_registrado = perfil.get("registrado", False)
    confirmados, posibles = [], []
    for it in items or []:
        txt_norm = _norm((it.get("titulo") or "") + " " + (it.get("texto") or ""))
        txt_dig = re.sub(r"\D", "", txt_norm)
        if it.get("largo"):
            confirmados.append(it)
            continue
        if _tiene_conflicto_despacho(txt_norm, txt_dig, perfil):
            continue
        hits_legacy = sum(1 for t in tokens_partes(proc or {}) if t in txt_norm) if proc else int(it.get("hits", 0))
        desp_ok = _coincide_despacho(txt_norm, txt_dig, perfil)
        if it.get("tiene_rad"):
            if hits_legacy >= 1 or desp_ok:
                confirmados.append(it)
            continue
        tokens_resultado = set(re.findall(r"[a-z0-9]+", txt_norm))
        hits = sum(1 for t in toks if t in tokens_resultado)
        if despacho_registrado:
            if _coincide_despacho_exacto(txt_norm, txt_dig, perfil) and hits >= 2:
                posibles.append(it)
        else:
            minimo = 2 if len(toks) == 2 else 3
            if len(toks) >= 2 and hits >= minimo:
                posibles.append(it)
    return confirmados, posibles


def _puede_degradar_error_nombre(proc, fases_plan, fases_verificadas, fases_error):
    """Solo degrada nombre en auto si todas las fases de radicado terminaron bien."""
    if str((proc or {}).get("formato", "auto")).strip().lower() != "auto":
        return False
    radicado_fases = [f for f in (fases_plan or []) if f in ("largo", "corto")]
    if not radicado_fases or not all(f in (fases_verificadas or []) for f in radicado_fases):
        return False
    errores = {f for f, _ in (fases_error or [])}
    return not any(f in errores for f in radicado_fases)


def planificar_fases(proc):
    """Determina los niveles de búsqueda activos para radicados estándar y complejos/atípicos."""
    rad = str(proc.get("radicado") or "").strip()
    info = radicado_flexible.analizar_radicado(rad)
    rad_dig = info.get("digitos", "") if info else re.sub(r"\D", "", rad)
    fmt = str(proc.get("formato", "auto")).lower().strip()
    corto = rad_corto(rad)
    toks = tokens_partes(proc)
    es_largo = len(rad_dig) in (21, 23) or (info is not None and info.get("tipo") in ("constitucional", "alta_corte"))
    if fmt == "largo":
        return ["largo"] if es_largo else (["corto"] if corto else [])
    if fmt == "corto":
        return ["corto"] if corto else (["nombre"] if len(toks) >= 2 else [])
    fases = []
    if es_largo:
        fases.append("largo")
    if corto and (not info or info.get("tipo") not in ("constitucional", "alta_corte")):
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


def _desde_proceso(proc, fecha_inicio_global=""):
    for cand in ((proc or {}).get("desde"), fecha_inicio_global):
        s = str(cand or "").strip()[:10]
        if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
            return s
    return ""


def _url_busqueda(url_base, consulta, delta=DELTA_BUSQUEDA):
    url = url_base + quote(consulta)
    if delta and "delta=" not in url:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}delta={int(delta)}"
    return url


def _derivar_url_inicio(url_base):
    override = os.environ.get("RAMA_URL_INICIO_TEST")
    if override:
        return override.strip()
    if "/search" in (url_base or ""):
        return url_base.split("/search", 1)[0] + "/inicio"
    return ""


def frase_apellidos(proc):
    """Construye una frase entre comillas con los apellidos principales para evitar consultas OR masivas en Liferay."""
    nombre_raw = str((proc or {}).get("nombre") or "")
    parte_ppal = re.split(r"\b(?:contra|vs\.?|versus)\b", nombre_raw, maxsplit=1, flags=re.I)[0]
    toks_ppal = tokens_nombre(parte_ppal)
    if len(toks_ppal) >= 3:
        return '"' + " ".join(t.title() for t in toks_ppal[-2:]) + '"'
    if len(toks_ppal) == 2:
        return '"' + " ".join(t.title() for t in toks_ppal) + '"'
    toks = tokens_partes(proc or {})
    if len(toks) >= 2:
        return '"' + " ".join(t.title() for t in toks[:2]) + '"'
    return " ".join(t.title() for t in toks[:4])


def consultas_rescate_search(proc, fase):
    """Genera consultas acotadas adicionales si la consulta primaria en /search quedó truncada."""
    out = []
    rad = str((proc or {}).get("radicado") or "").strip()
    corto = rad_corto(rad)
    perfil = perfil_despacho(proc or {})
    toks = tokens_partes(proc or {})
    ciudad = next(iter(sorted(perfil["ciudades"])), "")

    if fase == "corto" and corto and "-" in corto:
        anio, cons5 = corto.split("-", 1)
        cons_int = str(int(cons5))
        cons4 = f"{int(cons5):04d}"
        out.append(f'"{cons4}-{anio}"')
        if cons_int != cons4:
            out.append(f'"{cons_int}-{anio}"')
        if perfil["cod12"]:
            out.append(f'"{corto}" {perfil["cod12"]}')
        elif ciudad:
            out.append(f'"{corto}" {ciudad}')
        elif toks:
            out.append(f'"{corto}" {toks[-1]}')
    elif fase == "nombre":
        nombre_raw = str((proc or {}).get("nombre") or "")
        parte_ppal = re.split(r"\b(?:contra|vs\.?|versus)\b", nombre_raw, maxsplit=1, flags=re.I)[0]
        toks_ppal = tokens_nombre(parte_ppal)
        if len(toks_ppal) >= 3:
            out.append('"' + " ".join(t.title() for t in toks_ppal[:4]) + '"')
        if ciudad and len(toks_ppal) >= 2:
            out.append(f'"{" ".join(t.title() for t in toks_ppal[-2:])}" {ciudad}')

    unicas = []
    for q in out:
        if q and q not in unicas:
            unicas.append(q)
    return unicas


def _crear_opener_portal():
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    opener.addheaders = [("User-Agent", "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36")]
    return opener


def _http_get_bytes(opener, url, timeout=30, reintentos=2):
    t_eff = resiliencia.validar_timeout(timeout, defecto=resiliencia.TIMEOUT_DEFECTO_PORTAL)
    max_int = max(1, int(reintentos or 0) + 1)
    return resiliencia.http_get_bytes(
        url,
        opener=opener,
        timeout=t_eff,
        servicio="rama_portal",
        operacion="portal_publicaciones_get",
        max_intentos=max_int,
    )


def _extraer_texto_pdf_bytes(raw_bytes):
    if not raw_bytes:
        return ""
    import ocr_pdf_rama
    return ocr_pdf_rama.leer_texto_pdf(raw_bytes)


def _extraer_ventana_coincidencia(texto, rad, nombre=""):
    lineas = [re.sub(r"\s+", " ", ln).strip() for ln in (texto or "").splitlines() if ln.strip()]
    for i, ln in enumerate(lineas):
        if radicado_flexible.coincide(ln, rad, nombre):
            return " ".join(lineas[max(0, i - 1):min(len(lineas), i + 2)])[:260]
    return re.sub(r"\s+", " ", texto or "").strip()[:220]


def _coincide_corto_despacho_exacto(texto, rad):
    """Además de radicado_flexible, admite variantes locales CCCC-AA (ej. 0570-26) solo dentro del despacho exacto."""
    corto = rad_corto(rad)
    if not corto or "-" not in corto:
        return False
    anio, cons5 = corto.split("-", 1)
    cons_int = str(int(cons5))
    anio2 = anio[-2:]
    pat = re.compile(rf"(?<!\d)0*{re.escape(cons_int)}[\s\-._/]+{re.escape(anio2)}(?!\d)")
    return bool(pat.search(texto or ""))


def _parsear_tarjetas_inicio(html, base_url):
    tarjetas = []
    vistos = set()
    matches = list(re.finditer(r"<a\b([^>]*href=[\"']([^\"']*detail\.jsp[^\"']*)[\"'][^>]*)>(.*?)</a>", html, re.S | re.I))
    prev_end = 0
    for m in matches:
        attrs, href_raw, inner = m.group(1), m.group(2), m.group(3)
        detail_url = urljoin(base_url, unescape(href_raw))
        if detail_url in vistos:
            prev_end = m.end()
            continue
        vistos.add(detail_url)
        bloque = html[max(prev_end, m.start() - 1400):m.end()]
        prev_end = m.end()
        bloque_txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", unescape(bloque))).strip()

        m_f = re.search(r"Fecha\s+de\s+Publicaci[oó]n:\s*(\d{4}-\d{2}-\d{2})", bloque_txt, re.I)
        fecha_pub = m_f.group(1) if m_f else parsear_fecha_es(bloque_txt)

        m_desp = re.search(r"Despacho:\s*(.+?)(?:\s+Fecha\s+de\s+Publicaci[oó]n:|$)", bloque_txt, re.I)
        despacho_card = m_desp.group(1).strip() if m_desp else ""

        m_tit = re.search(r"title=[\"']([^\"']+)[\"']", attrs, re.I)
        titulo_raw = unescape(m_tit.group(1)).strip() if m_tit else re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", unescape(inner))).strip()
        titulo_card = re.sub(r"^Ver\s+", "", titulo_raw, flags=re.I).strip() or "Publicación procesal"

        tarjetas.append({
            "fecha": fecha_pub,
            "detail_url": detail_url,
            "titulo": titulo_card,
            "despacho": despacho_card,
        })
    return tarjetas


def _detectar_portlet_inicio(html):
    m = re.search(r"(co_com_avanti_efectosProcesales_PublicacionesEfectosProcesalesPortletV2_INSTANCE_[A-Za-z0-9]+)", html or "")
    return m.group(1) if m else PORTLET_INICIO_DEFAULT


def resolver_filtros_inicio(proc, url_inicio, cache_portal, opener):
    """Determina filtros nativos (idDespacho o ubicación/especialidad) para /web/publicaciones-procesales/inicio."""
    rad_dig = re.sub(r"\D", "", str((proc or {}).get("radicado") or ""))
    perfil = perfil_despacho(proc or {})
    if len(rad_dig) == 23:
        return {
            "soportado": True,
            "cods_despacho": [rad_dig[:12]],
            "id_depto": rad_dig[:2],
            "id_muni": rad_dig[:5],
            "id_entidad": rad_dig[5:7],
            "id_esp": rad_dig[7:9],
            "es_despacho_exacto": True,
        }

    if not perfil["ciudades"] and not perfil["deptos"] and not perfil["especialidades"]:
        return {"soportado": False}

    if cache_portal.get("inicio_html") is None:
        try:
            html_cat = _http_get_bytes(opener, url_inicio, timeout=30, reintentos=2).decode("utf-8", "ignore")
        except Exception as exc:
            return {"soportado": True, "error": f"Error cargando catálogo de despachos: {exc}"}
        cache_portal["inicio_html"] = html_cat
    else:
        html_cat = cache_portal["inicio_html"]

    if "PublicacionesEfectosProcesalesPortletV2" not in html_cat:
        return {"soportado": False}

    if cache_portal.get("catalogo_despachos") is None:
        cat = []
        for m in re.finditer(r"<option[^>]*value=[\"']\s*(\d{12})\s*[\"'][^>]*>([^<]+)</option>", html_cat, re.I):
            cat.append((m.group(1).strip(), _norm(unescape(m.group(2)))))
        cache_portal["catalogo_despachos"] = cat

    desp_txt = _norm((proc or {}).get("despacho") or (proc or {}).get("juzgado") or "")
    quiere_muni = "municipal" in desp_txt
    quiere_circ = "circuito" in desp_txt
    quiere_admin = "administrativ" in desp_txt
    candidatos = []
    for cod12, lbl in cache_portal["catalogo_despachos"]:
        if perfil["ciudades"] and not any(c in lbl for c in perfil["ciudades"]):
            continue
        if not perfil["ciudades"] and perfil["deptos"] and not any(d in lbl for d in perfil["deptos"]):
            continue
        if perfil["especialidades"] and not any(e in lbl for e in perfil["especialidades"]):
            continue
        if perfil["num_juzgado"] is not None:
            if not re.search(rf"\bjuzgado\s+0*{perfil['num_juzgado']}\b", lbl):
                continue
        if quiere_muni and "municipal" not in lbl:
            continue
        if quiere_circ and "circuito" not in lbl:
            continue
        if quiere_admin and "administrativ" not in lbl:
            continue
        candidatos.append(cod12)

    if 1 <= len(candidatos) <= 3:
        return {
            "soportado": True,
            "cods_despacho": candidatos,
            "es_despacho_exacto": (len(candidatos) == 1),
        }

    # Fallback nativo por departamento/municipio/especialidad si no se resolvió un juzgado único
    id_depto = next((k for k, v in DEPTOS_POR_COD.items() if v in perfil["deptos"]), "")
    id_muni = next((k for k, v in MUNICIPIOS_POR_COD.items() if v in perfil["ciudades"]), "")
    if id_muni and not id_depto:
        id_depto = id_muni[:2]
    id_esp = next((k for k, v in ESPECIALIDADES_POR_COD.items() if v in perfil["especialidades"]), "")
    if id_depto or id_muni or id_esp:
        return {
            "soportado": True,
            "cods_despacho": [""],
            "id_depto": id_depto,
            "id_muni": id_muni,
            "id_esp": id_esp,
            "es_despacho_exacto": False,
        }
    return {"soportado": False}


def consultar_corto_portal_acotado(proc, desde, url_inicio, cache_portal):
    """Consulta el buscador judicial nativo (/inicio) filtrado por despacho/ubicación y fecha desde, con corte seguro."""
    if not url_inicio:
        return {"soportado": False}

    opener = cache_portal.setdefault("opener", _crear_opener_portal())
    filtros = resolver_filtros_inicio(proc, url_inicio, cache_portal, opener)
    if not filtros.get("soportado"):
        return {"soportado": False}
    if filtros.get("error"):
        return {"soportado": True, "ok": False, "error": filtros["error"]}

    rad = str(proc.get("radicado") or "").strip()
    nombre_proc = str(proc.get("nombre") or "").strip()
    perfil = perfil_despacho(proc)
    toks = tokens_partes(proc)
    hoy_iso = str(proc.get("_fecha_fin_test") or datetime.now().strftime("%Y-%m-%d")).strip()[:10]
    fecha_fin = max(hoy_iso, desde) if desde else ""
    es_despacho_exacto = bool(filtros.get("es_despacho_exacto"))

    tarjetas_filtradas = []
    vistas_det = set()
    paginas_leidas = 0
    corte_fecha_seguro = False
    truncado = False
    motivos_trunc = []
    total_tarjetas_reportadas = 0

    for cod_desp in filtros.get("cods_despacho") or [""]:
        portlet_id = PORTLET_INICIO_DEFAULT
        fechas_stream = []
        orden_desc_ok = True
        for cur in range(1, MAX_PAGINAS_INICIO + 1):
            ns = f"_{portlet_id}_"
            params = {
                "p_p_id": portlet_id,
                "p_p_lifecycle": "0",
                "p_p_state": "normal",
                "p_p_mode": "view",
                f"{ns}action": "busqueda",
            }
            if cod_desp:
                params[f"{ns}idDespacho"] = cod_desp
            else:
                if filtros.get("id_depto"):
                    params[f"{ns}idDepto"] = filtros["id_depto"]
                if filtros.get("id_muni"):
                    params[f"{ns}idMuni"] = filtros["id_muni"]
                if filtros.get("id_esp"):
                    params[f"{ns}idEspecialidad"] = filtros["id_esp"]
            if desde:
                params[f"{ns}fechaInicio"] = desde
                params[f"{ns}fechaFin"] = fecha_fin
            if cur > 1:
                params[f"{ns}cur"] = str(cur)

            url_pag = url_inicio + ("&" if "?" in url_inicio else "?") + urlencode(params)
            try:
                html_pag = _http_get_bytes(opener, url_pag, timeout=35, reintentos=2).decode("utf-8", "ignore")
            except Exception as exc:
                return {"soportado": True, "ok": False, "error": f"Error consultando /inicio (pág {cur}): {exc}"}

            if cur == 1:
                if "PublicacionesEfectosProcesalesPortletV2" not in html_pag:
                    return {"soportado": False}
                portlet_id = _detectar_portlet_inicio(html_pag)
                ns = f"_{portlet_id}_"

            paginas_leidas += 1
            tarjetas_pag = _parsear_tarjetas_inicio(html_pag, url_pag)
            fechas_pag = [t["fecha"] for t in tarjetas_pag if t.get("fecha")]
            if tarjetas_pag and len(fechas_pag) != len(tarjetas_pag):
                orden_desc_ok = False
            for f_iso in fechas_pag:
                if fechas_stream and f_iso > fechas_stream[-1]:
                    orden_desc_ok = False
                fechas_stream.append(f_iso)

            for tj in tarjetas_pag:
                if desde and tj["fecha"] and tj["fecha"] < desde:
                    continue
                if not es_despacho_exacto and tj["despacho"]:
                    dn = _norm(tj["despacho"])
                    if _tiene_conflicto_despacho(dn, re.sub(r"\D", "", dn), perfil):
                        continue
                if tj["detail_url"] not in vistas_det:
                    vistas_det.add(tj["detail_url"])
                    tarjetas_filtradas.append(tj)
                    total_tarjetas_reportadas += 1

            # Corte seguro por fecha: las tarjetas vienen ordenadas de más reciente a más antigua
            if desde and orden_desc_ok and fechas_pag and min(fechas_pag) < desde:
                corte_fecha_seguro = True
                break

            hay_siguiente = (
                f"{ns}cur={cur + 1}" in html_pag
                or bool(re.search(rf"[?&]{re.escape(ns)}cur={cur + 1}(?:[&\"']|$)", html_pag))
            )
            if not hay_siguiente or not tarjetas_pag:
                if desde:
                    corte_fecha_seguro = True
                break

            if cur >= MAX_PAGINAS_INICIO:
                truncado = True
                motivos_trunc.append(f"límite de {MAX_PAGINAS_INICIO} páginas en /inicio alcanzado sin agotar resultados")

    tarjetas_a_revisar = tarjetas_filtradas
    if len(tarjetas_filtradas) > MAX_DETALLES_INICIO:
        tarjetas_a_revisar = tarjetas_filtradas[:MAX_DETALLES_INICIO]
        truncado = True
        motivos_trunc.append(f"{MAX_DETALLES_INICIO} de {len(tarjetas_filtradas)} publicaciones del despacho inspeccionadas")

    confirmados = []
    posibles = []
    docs_revisados = 0
    pdfs_estado_leidos = 0
    pdfs_ocr_aplicados = 0
    pdfs_escaneados_sin_texto = 0
    cache_pdfs = cache_portal.setdefault("pdfs", {})

    for tj in tarjetas_a_revisar:
        try:
            html_det = _http_get_bytes(opener, tj["detail_url"], timeout=35, reintentos=2).decode("utf-8", "ignore")
        except Exception as exc:
            truncado = True
            motivos_trunc.append(f"no se pudo abrir detalle {tj['titulo']}: {exc}")
            continue

        import adjuntos_actuaciones
        adjuntos_tarjeta = adjuntos_actuaciones.extraer_adjuntos_html(html_det, tj["detail_url"])
        docs = [(a["enlace"], a["nombre"]) for a in adjuntos_tarjeta]

        hallado_en_tarjeta = False
        for href_abs, nombre_doc in docs:
            docs_revisados += 1
            nivel_fn = radicado_flexible.coincide(nombre_doc, rad, nombre_proc)
            if not nivel_fn and es_despacho_exacto and _coincide_corto_despacho_exacto(nombre_doc, rad):
                nivel_fn = "corto"

            if nivel_fn in ("completo", "corto"):
                cand = {
                    "titulo": nombre_doc,
                    "enlace": href_abs,
                    "posible": False,
                    "largo": (nivel_fn == "completo"),
                    "tiene_rad": True,
                    "hits": sum(1 for t in toks if t in _norm(nombre_doc)),
                    "fecha_iso": tj["fecha"],
                    "adjuntos": [{"nombre": nombre_doc, "enlace": href_abs}],
                    "texto": f"{nombre_doc} · {tj['titulo']} · {tj['despacho']} · el día {tj['fecha']}",
                }
                if es_despacho_exacto or elegir_por_corto([cand], len(toks), proc.get("formato", "auto"), proc=proc):
                    confirmados = _fusionar_items(confirmados, [cand])
                    hallado_en_tarjeta = True
            elif nivel_fn == "partes":
                posibles = _fusionar_items(posibles, [{
                    "titulo": nombre_doc,
                    "enlace": href_abs,
                    "posible": True,
                    "largo": False,
                    "tiene_rad": False,
                    "hits": sum(1 for t in toks if t in _norm(nombre_doc)),
                    "fecha_iso": tj["fecha"],
                    "texto": f"{nombre_doc} · {tj['titulo']} · {tj['despacho']} · el día {tj['fecha']}",
                }])

            if re.search(r"estado|traslado|fijaci|edicto|lista|planilla", _norm(nombre_doc)) and nombre_doc.lower().endswith(".pdf"):
                if href_abs in cache_pdfs:
                    txt_pdf = cache_pdfs[href_abs]
                else:
                    try:
                        import ocr_pdf_rama
                        raw_pdf = _http_get_bytes(opener, href_abs, timeout=35, reintentos=2)
                        info_pdf = ocr_pdf_rama.extraer_texto_pdf(raw_pdf)
                        txt_pdf = info_pdf.get("texto") or ""
                        if info_pdf.get("ocr_aplicado"):
                            pdfs_ocr_aplicados += 1
                    except Exception:
                        txt_pdf = ""
                    cache_pdfs[href_abs] = txt_pdf
                pdfs_estado_leidos += 1
                if len((txt_pdf or "").strip()) < 25:
                    pdfs_escaneados_sin_texto += 1
                    continue
                nivel_pdf = radicado_flexible.coincide(txt_pdf, rad, nombre_proc)
                if not nivel_pdf and es_despacho_exacto and _coincide_corto_despacho_exacto(txt_pdf, rad):
                    nivel_pdf = "corto"
                if nivel_pdf in ("completo", "corto"):
                    extracto = _extraer_ventana_coincidencia(txt_pdf, rad, nombre_proc)
                    cand = {
                        "titulo": nombre_doc,
                        "enlace": href_abs,
                        "posible": False,
                        "largo": (nivel_pdf == "completo"),
                        "tiene_rad": True,
                        "hits": sum(1 for t in toks if t in _norm(extracto)),
                        "fecha_iso": tj["fecha"],
                        "texto": f"{nombre_doc} · {tj['titulo']} · el día {tj['fecha']} · {extracto}",
                    }
                    if es_despacho_exacto or elegir_por_corto([cand], len(toks), proc.get("formato", "auto"), proc=proc):
                        confirmados = _fusionar_items(confirmados, [cand])
                        hallado_en_tarjeta = True
                elif nivel_pdf == "partes":
                    extracto = _extraer_ventana_coincidencia(txt_pdf, rad, nombre_proc)
                    posibles = _fusionar_items(posibles, [{
                        "titulo": nombre_doc,
                        "enlace": href_abs,
                        "posible": True,
                        "largo": False,
                        "tiene_rad": False,
                        "hits": sum(1 for t in toks if t in _norm(extracto)),
                        "fecha_iso": tj["fecha"],
                        "texto": f"{nombre_doc} · {tj['titulo']} · el día {tj['fecha']} · {extracto}",
                    }])

        if pdfs_escaneados_sin_texto and not hallado_en_tarjeta:
            pass

    if pdfs_escaneados_sin_texto > 0 and not confirmados:
        truncado = True
        motivos_trunc.append(f"{pdfs_escaneados_sin_texto} PDF(s) de estado escaneados sin texto seleccionable")

    return {
        "soportado": True,
        "ok": True,
        "confirmados": confirmados,
        "posibles": posibles,
        "publicaciones_despacho_total": total_tarjetas_reportadas,
        "publicaciones_revisadas": len(tarjetas_a_revisar),
        "docs_revisados": docs_revisados,
        "pdfs_estado_leidos": pdfs_estado_leidos,
        "pdfs_ocr_aplicados": pdfs_ocr_aplicados,
        "pdfs_escaneados_sin_texto": pdfs_escaneados_sin_texto,
        "paginas": paginas_leidas,
        "corte_fecha_seguro": corte_fecha_seguro,
        "truncado": truncado,
        "motivo_truncado": "; ".join(motivos_trunc),
    }


def consultar_todos(procesos, fecha_inicio_global=""):
    url_base = os.environ.get("RAMA_URL_TEST") or URL_BUSQUEDA
    url_inicio = _derivar_url_inicio(url_base)
    cache_portal = {"inicio_html": None, "catalogo_despachos": None, "pdfs": {}}
    app = QApplication.instance() or QApplication(sys.argv)
    profile = QWebEngineProfile()
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
    page = QWebEnginePage(profile)
    st = {
        "idx": 0, "intento": 0, "chequeos": 0, "token": 0, "res": {}, "listo": False,
        "fases_plan": [], "fase_pos": 0, "pagina": 1, "items_fase": [], "items_query_actual": [], "urls_fase": set(),
        "confirmados": [], "posibles": [], "fases_verificadas": [], "fases_error": [],
        "fases_truncadas": [], "metricas_fases": {},
        "query_actual": "", "es_rescate": False, "queries_pendientes": [], "rescate_encolado": False,
        "raw_leidos_query": 0, "fechas_stream_query": [], "todas_pags_con_fecha": True,
        "corte_fecha_query": False, "total_query": None, "tam_pagina_query": 0, "primaria_truncada_info": None,
        "url_pagina_actual": "", "urls_contadas_query": set(), "errores_rescate_fase": [],
    }

    def terminar():
        if not st["listo"]:
            st["listo"] = True
            if (
                st["idx"] < len(procesos)
                and fase_actual() == "nombre"
                and _puede_degradar_error_nombre(
                    procesos[st["idx"]], st["fases_plan"], st["fases_verificadas"], st["fases_error"]
                )
            ):
                cerrar_proceso()
            for p in procesos[st["idx"]:]:
                rad = str(p["radicado"]).strip()
                st["res"].setdefault(rad, {
                    "estado": "error_portal",
                    "detalle": "Tiempo máximo global agotado esperando respuesta del portal.",
                    "items": [],
                    "posibles": [],
                    "fases_verificadas": [],
                    "fases_truncadas": [],
                    "metricas_fases": {},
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
            if not it.get("fecha_iso"):
                it["fecha_iso"] = parsear_fecha_es(it.get("texto", ""))
        confirmados.sort(key=lambda x: x.get("fecha_iso") or "", reverse=True)
        posibles.sort(key=lambda x: x.get("fecha_iso") or "", reverse=True)
        fases_ok = list(st["fases_verificadas"])
        fases_err = list(st["fases_error"])
        fases_trunc = list(st["fases_truncadas"])
        metrica_nombre = st["metricas_fases"].get("nombre")
        nombre_fallo = any(fase == "nombre" for fase, _ in fases_err)
        if (
            "nombre" in st["fases_plan"]
            and _puede_degradar_error_nombre(
                proc_actual, st["fases_plan"], fases_ok, fases_err
            )
            and (nombre_fallo or "nombre" not in fases_ok)
        ):
            fases_err = [(f, m) for f, m in fases_err if f != "nombre"]
            metrica_nombre = dict(metrica_nombre or {})
            metrica_nombre["degradada"] = True
            metrica_nombre.setdefault(
                "motivo", "La fase nombre no terminó; se conserva la verificación por radicado."
            )
            st["metricas_fases"]["nombre"] = metrica_nombre

        # Si alguna fase falló pero otras sí produjeron verificación/resultados, jamás marcar como completo
        if fases_err and (fases_ok or confirmados or posibles):
            fases_en_trunc = {t.get("fase") for t in fases_trunc}
            for fase_e, mot_e in fases_err:
                if fase_e not in fases_en_trunc:
                    fases_trunc.append({
                        "fase": fase_e,
                        "leidos": 0,
                        "candidatos": 0,
                        "total": None,
                        "paginas": 0,
                        "motivo": mot_e,
                    })

        if fases_trunc:
            estado = "revision_parcial"
            resumen_trunc = "; ".join(
                (
                    f"fase {t['fase']} truncada ({t['leidos']}/{t['total']} revisados en {t['paginas']} pág(s))"
                    if t.get("total") is not None
                    else f"fase {t['fase']} incompleta ({t.get('motivo') or 'sin corte seguro por fecha'})"
                )
                for t in fases_trunc
            )
            extra_conf = f" Se hallaron {len(confirmados)} publicación(es) en el subconjunto leído." if confirmados else ""
            detalle = (
                f"Revisión parcial/incompleta: {resumen_trunc} sin corte seguro por fecha."
                f"{extra_conf} Requiere verificación manual o ajuste de filtro."
            )
        elif confirmados:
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
            diag_err = degradacion_servicios.diagnosticar_fallo_externo(motivo, servicio="rama_portal")
            detalle = f"{diag_err['causa_real']} ({motivo})"

        st["res"][rad] = {
            "estado": estado,
            "detalle": detalle,
            "items": confirmados,
            "posibles": posibles,
            "fases_verificadas": fases_ok,
            "fases_error": [{"fase": f, "motivo": m} for f, m in fases_err],
            "fases_truncadas": fases_trunc,
            "metricas_fases": dict(st["metricas_fases"]),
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
        st["url_pagina_actual"] = url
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
        reiniciar_estado_consulta_query(st)
        st["intento"] += 1
        fase = fase_actual()
        q = st["query_actual"]
        url = _url_busqueda(url_base, q, delta=DELTA_BUSQUEDA)
        st["urls_fase"].add(url)
        etq = f"{fase}:rescate" if st["es_rescate"] else fase
        print(f"[rama] fase={etq} intento={st['intento']} pag={st['pagina']} -> {q}", file=sys.stderr)
        cargar_url(url)

    def iniciar_consulta_search(q, es_rescate=False):
        st["intento"] = 0
        st["query_actual"] = q
        st["es_rescate"] = es_rescate
        lanzar_intento()

    def iniciar_fase():
        if st["listo"] or st["idx"] >= len(procesos):
            terminar()
            return
        proc_actual = procesos[st["idx"]]
        rad = str(proc_actual["radicado"]).strip()
        fase = fase_actual()
        desde_proc = _desde_proceso(proc_actual, fecha_inicio_global)
        st["items_fase"] = []
        st["items_query_actual"] = []
        st["queries_pendientes"] = []
        st["rescate_encolado"] = False
        st["primaria_truncada_info"] = None
        st["errores_rescate_fase"] = []

        if fase == "corto":
            res_acotado = consultar_corto_portal_acotado(proc_actual, desde_proc, url_inicio, cache_portal)
            if res_acotado.get("soportado") and res_acotado.get("ok"):
                if "corto" not in st["fases_verificadas"]:
                    st["fases_verificadas"].append("corto")
                st["confirmados"] = _fusionar_items(st["confirmados"], res_acotado.get("confirmados") or [])
                st["posibles"] = _fusionar_items(st["posibles"], res_acotado.get("posibles") or [])
                metrica = {
                    "modo": "portal_inicio_acotado",
                    "desde": desde_proc,
                    "portal_total": res_acotado["publicaciones_despacho_total"],
                    "revisados": res_acotado["publicaciones_revisadas"],
                    "docs_revisados": res_acotado["docs_revisados"],
                    "pdfs_estado_leidos": res_acotado["pdfs_estado_leidos"],
                    "paginas": res_acotado["paginas"],
                    "confirmados": len(res_acotado.get("confirmados") or []),
                    "corte_fecha_seguro": bool(res_acotado.get("corte_fecha_seguro")),
                    "truncada": bool(res_acotado.get("truncado")),
                }
                st["metricas_fases"]["corto"] = metrica
                if res_acotado.get("truncado"):
                    st["fases_truncadas"].append({
                        "fase": "corto",
                        "leidos": res_acotado["publicaciones_revisadas"],
                        "candidatos": res_acotado["docs_revisados"],
                        "total": res_acotado["publicaciones_despacho_total"],
                        "paginas": res_acotado["paginas"],
                        "motivo": res_acotado.get("motivo_truncado") or "cobertura parcial en /inicio",
                    })
                print(
                    f"[rama] corto (acotado despacho/fecha): {metrica['revisados']}/{metrica['portal_total']} "
                    f"publicaciones en {metrica['paginas']} pág(s), {metrica['docs_revisados']} docs, "
                    f"{metrica['pdfs_estado_leidos']} PDFs estado, {metrica['confirmados']} confirmados"
                    f"{' [PARCIAL]' if metrica['truncada'] else ' [COMPLETO]'}",
                    file=sys.stderr,
                )
                avanzar_fase()
                return

        if fase == "largo":
            q = re.sub(r"\D", "", rad)
        elif fase == "corto":
            q = '"' + rad_corto(rad) + '"'
        else:
            q = frase_apellidos(proc_actual)
        iniciar_consulta_search(q, es_rescate=False)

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
        st["fases_truncadas"] = []
        st["metricas_fases"] = {}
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
            QTimer.singleShot(
                _espera_reintento_ms(st["intento"]),
                lambda: lanzar_intento() if st.get("token") == tok and not st.get("listo") else None,
            )
        else:
            fase = fase_actual()
            proc_actual = procesos[st["idx"]]
            if fase == "nombre" and _puede_degradar_error_nombre(
                proc_actual, st["fases_plan"], st["fases_verificadas"], st["fases_error"]
            ):
                if st["es_rescate"] and st["queries_pendientes"]:
                    st["items_query_actual"] = []
                    st.setdefault("errores_rescate_fase", []).append(
                        f"{st['query_actual']}: {motivo} tras 3 intentos."
                    )
                    sig_q = st["queries_pendientes"].pop(0)
                    iniciar_consulta_search(sig_q, es_rescate=True)
                    return
                parciales = _fusionar_items(st.get("items_fase", []), st.get("items_query_actual", []))
                con_rad, posibles = filtrar_por_nombre(parciales, proc_actual)
                st["confirmados"] = _fusionar_items(st["confirmados"], con_rad)
                st["posibles"] = _fusionar_items(st["posibles"], posibles)
                metrica_nombre = dict(st["metricas_fases"].get("nombre") or {})
                metrica_nombre["degradada"] = True
                metrica_nombre["motivo"] = f"{motivo} tras 3 intentos; fases de radicado verificadas."
                st["metricas_fases"]["nombre"] = metrica_nombre
                st["items_query_actual"] = []
                avanzar_fase()
                return
            st["items_query_actual"] = []
            if st["es_rescate"]:
                st.setdefault("errores_rescate_fase", []).append(f"{st['query_actual']}: {motivo} tras 3 intentos.")
                if st["queries_pendientes"]:
                    sig_q = st["queries_pendientes"].pop(0)
                    iniciar_consulta_search(sig_q, es_rescate=True)
                    return
                finalizar_fase_actual()
                return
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
        if st["primaria_truncada_info"]:
            st["fases_truncadas"].append(st["primaria_truncada_info"])
        if fase == "largo":
            st["confirmados"] = _fusionar_items(st["confirmados"], items_totales)
        elif fase == "corto":
            fmt = str(proc_actual.get("formato", "auto")).lower()
            elegidos = elegir_por_corto(items_totales, len(tokens_partes(proc_actual)), fmt, proc=proc_actual)
            metrica_corto = st["metricas_fases"].get("corto") or {}
            print(
                f"[rama] corto (search): {len(items_totales)} candidatos "
                f"({metrica_corto.get('revisados', st['raw_leidos_query'])}/{metrica_corto.get('portal_total', st['total_query'])} leídos) "
                f"en {metrica_corto.get('paginas', st['pagina'])} pág(s), {len(elegidos)} confirmados"
                f"{' [PARCIAL]' if st['primaria_truncada_info'] else ''}",
                file=sys.stderr,
            )
            st["confirmados"] = _fusionar_items(st["confirmados"], elegidos)
        else:
            con_rad, solo_nom = filtrar_por_nombre(items_totales, proc_actual)
            st["confirmados"] = _fusionar_items(st["confirmados"], con_rad)
            st["posibles"] = _fusionar_items(st["posibles"], solo_nom)
        avanzar_fase()

    def cerrar_consulta_actual(next_url, total, cero):
        proc_actual = procesos[st["idx"]]
        fase = fase_actual()
        if st.get("items_query_actual"):
            st["items_fase"] = _fusionar_items(st["items_fase"], st["items_query_actual"])
            st["items_query_actual"] = []
        quedan_paginas = bool(next_url and next_url not in st["urls_fase"] and not cero)
        if fase == "corto" and isinstance(total, int) and st["raw_leidos_query"] >= total:
            quedan_paginas = False
        faltan_resultados = isinstance(total, int) and total > st["raw_leidos_query"] and not cero
        query_truncada = (quedan_paginas or faltan_resultados) and not st["corte_fecha_query"]

        if not st["es_rescate"]:
            st["metricas_fases"][fase] = {
                "modo": "portal_search",
                "consulta": st["query_actual"],
                "portal_total": total,
                "revisados": st["raw_leidos_query"],
                "candidatos": len(st["items_fase"]),
                "paginas": st["pagina"],
                "paginas_portal": paginas_totales(total, st.get("tam_pagina_query", 0)),
                "limite_paginas": limite_paginas_fase(fase),
                "corte_fecha_seguro": bool(st["corte_fecha_query"]),
                "truncada": bool(query_truncada),
            }
            if query_truncada:
                st["primaria_truncada_info"] = {
                    "fase": fase,
                    "consulta": st["query_actual"],
                    "leidos": st["raw_leidos_query"],
                    "candidatos": len(st["items_fase"]),
                    "total": total,
                    "paginas": st["pagina"],
                    "motivo": (
                        f"alcanzó el límite de seguridad de {limite_paginas_fase(fase)} páginas sin agotar los resultados"
                        if st["pagina"] >= limite_paginas_fase(fase)
                        else "excedió límite de páginas sin corte seguro por fecha"
                    ),
                }
                if not st["rescate_encolado"] and fase in ("corto", "nombre"):
                    st["rescate_encolado"] = True
                    st["queries_pendientes"] = [
                        q for q in consultas_rescate_search(proc_actual, fase)
                        if q != st["query_actual"]
                    ]

        if st["queries_pendientes"]:
            sig_q = st["queries_pendientes"].pop(0)
            iniciar_consulta_search(sig_q, es_rescate=True)
            return
        finalizar_fase_actual()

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

        proc_actual = procesos[st["idx"]]
        desde_proc = _desde_proceso(proc_actual, fecha_inicio_global)
        fase = fase_actual()
        items = info.get("items") or []
        raw_items_count = int(info.get("raw_items_count") or 0)
        fechas_raw_pag = info.get("fechas_pagina") or []
        next_url = str(info.get("next_url") or "").strip()
        total = info.get("resultados_total")
        st["total_query"] = total
        tiene_ui = bool(info.get("tiene_ui"))
        cero = bool(info.get("cero_resultados"))

        if items:
            st["items_query_actual"] = _fusionar_items(st["items_query_actual"], items)

        if raw_items_count > st.get("tam_pagina_query", 0):
            st["tam_pagina_query"] = raw_items_count
        max_pags = limite_paginas_fase(fase)
        _clave_actual = st["url_pagina_actual"] or f"p:{st['pagina']}"
        leidos_previstos = st["raw_leidos_query"] + (raw_items_count if _clave_actual not in st["urls_contadas_query"] else 0)
        agotado = fase == "corto" and isinstance(total, int) and total >= 0 and leidos_previstos >= total
        puede_paginar = bool(next_url and next_url not in st["urls_fase"] and st["pagina"] < max_pags and not agotado)

        pagina_lista = bool(items or raw_items_count > 0 or (tiene_ui and (cero or total == 0)) or (tiene_ui and puede_paginar))
        if pagina_lista:
            clave_pag = st["url_pagina_actual"] or f"p:{st['pagina']}"
            if clave_pag not in st["urls_contadas_query"]:
                st["urls_contadas_query"].add(clave_pag)
                st["raw_leidos_query"] += raw_items_count
                fechas_pag_iso = [parsear_fecha_es(f) for f in fechas_raw_pag]
                if raw_items_count > 0 and (len(fechas_pag_iso) != raw_items_count or not all(fechas_pag_iso)):
                    st["todas_pags_con_fecha"] = False
                for f_iso in fechas_pag_iso:
                    if f_iso:
                        st["fechas_stream_query"].append(f_iso)

                # Verificar orden descendente real antes de permitir corte seguro por fecha
                stream = st["fechas_stream_query"]
                orden_desc = (
                    st["todas_pags_con_fecha"]
                    and bool(fechas_pag_iso)
                    and all(fechas_pag_iso)
                    and all(stream[i] <= stream[i - 1] for i in range(1, len(stream)))
                    and (len(stream) >= 2 or (desde_proc and all(f < desde_proc for f in fechas_pag_iso)))
                )
                if desde_proc and orden_desc and min(fechas_pag_iso) < desde_proc:
                    st["corte_fecha_query"] = True

            if st["corte_fecha_query"]:
                cerrar_consulta_actual(next_url, total, cero)
                return

            if puede_paginar and not cero:
                st["urls_fase"].add(next_url)
                st["pagina"] += 1
                print(f"[rama] fase={fase} paginando -> pág {st['pagina']}", file=sys.stderr)
                cargar_url(next_url)
                return
            cerrar_consulta_actual(next_url, total, cero)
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
                cerrar_consulta_actual(next_url, total, cero)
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
        if not st["listo"]:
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


def aplicar_resultados_a_radicados(resultados, hoy, hora, ruta=None, radicados_consultados=None):
    """Relee radicados.json bajo bloqueo, aplica resultados de Rama sin pisar altas concurrentes y guarda atómicamente."""
    import gestion_radicados

    objetivo = ruta or RUTA_JSON
    consultados = set(radicados_consultados) if radicados_consultados is not None else set((resultados or {}).keys())
    nuevos_totales = 0
    errores_portal = []
    parciales = []
    posibles = []
    verificados = 0

    with gestion_radicados.bloqueo_radicados(objetivo) as ruta_segura:
        if not os.path.exists(ruta_segura):
            return nuevos_totales, errores_portal, parciales, posibles, verificados
        with open(ruta_segura, encoding="utf-8") as f_db:
            datos = json.load(f_db)

        for p in datos.get("procesos", []):
            rad = str(p.get("radicado", "")).strip()
            if not rad or rad not in consultados:
                continue
            desde = p.get("desde") or datos.get("fecha_inicio_global") or hoy
            res = (resultados or {}).get(
                rad,
                {"estado": "error_portal", "detalle": "Sin respuesta.", "items": [], "fases_verificadas": [], "fases_truncadas": []},
            )
            estado = res["estado"]
            p["ultima_revision"] = hora
            p["estado_consulta"] = estado
            p["detalle_estado"] = res["detalle"]
            p["fases_verificadas"] = res.get("fases_verificadas") or []
            fases_trunc = res.get("fases_truncadas") or []
            if fases_trunc:
                p["fases_truncadas"] = fases_trunc
            else:
                p.pop("fases_truncadas", None)
            hallados = res["items"]

            if estado == "error_portal":
                errores_portal.append(p.get("nombre", rad))
                p["degradado"] = True
                p["causa_degradacion"] = res.get("detalle") or "Sin respuesta confirmada del portal."
                continue
            p.pop("degradado", None)
            p.pop("causa_degradacion", None)

            if estado == "posible_coincidencia":
                posibles.append(p.get("nombre", rad))
                p["posibles_coincidencias"] = hallados[:5] if hallados else (res.get("posibles") or [])[:5]
                continue
            p.pop("posibles_coincidencias", None)
            if res.get("posibles"):
                posibles.append(p.get("nombre", rad))
                p["posibles_coincidencias"] = res["posibles"][:5]

            if estado == "revision_parcial":
                parciales.append(f"{p.get('nombre', rad)} ({res['detalle']})")
            else:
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

        gestion_radicados.guardar_db(datos, ruta=ruta_segura, _ya_bloqueado=True)

    return nuevos_totales, errores_portal, parciales, posibles, verificados


def _parsear_filtro_radicados_cli(argv):
    solo_pendientes = "--solo-pendientes" in argv or "--reanudar" in argv
    radicados_explicitos = set()
    for i, arg in enumerate(argv):
        if arg == "--radicados" and i + 1 < len(argv):
            for trozo in str(argv[i + 1]).split(","):
                t = trozo.strip()
                if t:
                    radicados_explicitos.add(t)
        elif arg.startswith("--radicados="):
            for trozo in arg.split("=", 1)[1].split(","):
                t = trozo.strip()
                if t:
                    radicados_explicitos.add(t)
    return solo_pendientes, radicados_explicitos


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    solo_pendientes, radicados_explicitos = _parsear_filtro_radicados_cli(args)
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
    if radicados_explicitos:
        procesos = [p for p in procesos if str(p.get("radicado", "")).strip() in radicados_explicitos]
    elif solo_pendientes:
        chk = degradacion_servicios.obtener_checkpoint("vigilancia_rama:revision")
        pend_chk = set((chk or {}).get("pendientes") or [])
        procesos = [
            p for p in procesos
            if str(p.get("radicado", "")).strip() in pend_chk
            or p.get("estado_consulta") in ("error_portal", "revision_parcial")
        ]
    if not procesos:
        return

    resultados = consultar_todos(procesos, fecha_inicio_global=datos.get("fecha_inicio_global") or "")
    radicados_consultados = [str(p["radicado"]).strip() for p in procesos]
    nuevos_totales, errores_portal, parciales, posibles, verificados = aplicar_resultados_a_radicados(
        resultados, hoy, hora, ruta=RUTA_JSON, radicados_consultados=radicados_consultados
    )

    rad_fallidos = [
        rad for rad in radicados_consultados
        if (resultados.get(rad) or {}).get("estado") in ("error_portal", "revision_parcial")
    ]
    rad_ok = [rad for rad in radicados_consultados if rad not in set(rad_fallidos)]
    if rad_fallidos:
        primer_det = (resultados.get(rad_fallidos[0]) or {}).get("detalle") or "Fallo consultando portal de Rama Judicial"
        diag = degradacion_servicios.diagnosticar_fallo_externo(primer_det, servicio="rama_portal")
        degradacion_servicios.guardar_checkpoint(
            "vigilancia_rama:revision",
            servicio="rama_portal",
            pendientes=rad_fallidos,
            completados=rad_ok,
            resultados_parciales={r: (resultados.get(r) or {}).get("estado") for r in rad_ok},
            diagnostico=diag,
            contexto={"hora": hora, "total_consultados": len(radicados_consultados)},
        )
    else:
        degradacion_servicios.limpiar_checkpoint("vigilancia_rama:revision")

    if len(errores_portal) == len(procesos):
        resumen = f"Alerta Rama Judicial ({hora}): No se pudo confirmar la consulta del portal para ninguno de los {len(procesos)} procesos."
    elif errores_portal or parciales:
        partes_aviso = []
        if errores_portal:
            partes_aviso.append(f"sin confirmación en {len(errores_portal)} proceso(s): {', '.join(errores_portal)}")
        if parciales:
            partes_aviso.append(
                f"⚠️ REVISIÓN PARCIAL / INCOMPLETA (verificar manualmente o ajustar filtro) en {len(parciales)} proceso(s): {'; '.join(parciales)}"
            )
        resumen = f"Revisión parcial Rama Judicial ({hora}): {verificados} verificados completos ({nuevos_totales} novedades); {' | '.join(partes_aviso)}."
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
