import bitacora_ejecucion
import calendario_judicial
import degradacion_servicios
import plataforma
import radicado_flexible
import resiliencia
import terminos_rama
import hashlib
import http.cookiejar
import json
import os
import re
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from html import unescape
from urllib.parse import quote, urlencode, urljoin

try:
    import requests
    from requests.adapters import HTTPAdapter
except ImportError:
    requests = None
    HTTPAdapter = None

if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QEventLoop, QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWidgets import QApplication
import shiboken6
import memoria_agente

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_JSON = os.path.join(BASE, "radicados.json")
_DIR_CACHE_LOCK = os.path.join(os.path.expanduser("~"), ".cache", "gemma")
RUTA_LOCK_REVISION = os.path.join(_DIR_CACHE_LOCK, "revisar_rama.lock")
RUTA_CACHE_ESTADOS_DESPACHO = os.path.join(BASE, "runtime", "cache_estados_despacho.json")
RUTA_CACHE_URL_PORTAL = os.path.join(BASE, "runtime", "cache_url_portal.json")
DIAS_HABILES_ESTADOS_DESPACHO = 3
DIAS_HABILES_VENTANA_ORDINARIA = 6
DIAS_HABILES_UMBRAL_AMPLIACION = 7
DIAS_HABILES_PRIMERA_REVISION = 35
MSG_INICIO_WAF_O_HTML = (
    "Respuesta inesperada en /inicio (sin PublicacionesEfectosProcesalesPortletV2; "
    "posible WAF, bloqueo o cambio HTML)."
)
MAX_HASHES_CACHE_ESTADOS = 500
MAX_URLS_CACHE_PORTAL = 2500
TTL_URL_DETALLE_SIN_VALIDADOR_S = 20 * 60
TTL_PDF_RECIENTE_SIN_VALIDADOR_S = 25 * 60
TTL_PDF_HISTORICO_SIN_VALIDADOR_S = 7 * 86400
TTL_NEGATIVO_404_S = 20 * 60
TTL_NEGATIVO_OCR_GRANDE_S = 30 * 60
URL_BUSQUEDA = os.environ.get("RAMA_URL_TEST") or "https://publicacionesprocesales.ramajudicial.gov.co/web/publicaciones-procesales/search?q="

TIMEOUT_MAX_PORTAL_S = 90
ESPERAS_REINTENTO_S = (2.0, 5.0, 10.0)
MAX_REINTENTOS_PORTAL = len(ESPERAS_REINTENTO_S)
TIMEOUT_FASE_PORTAL_S = 25
MAX_REINTENTOS_FASE_PORTAL = 1
ESPERAS_REINTENTO_FASE_S = (1.5,)
PRESUPUESTO_PROCESO_S = 45
ENV_PRESUPUESTO_PROCESO_S = "GEMMA_RAMA_PRESUPUESTO_PROCESO_S"
MSG_PORTAL_CAIDO = "Portal de la Rama Judicial sin respuesta / timeout externo"
MSG_PRESUPUESTO_AGOTADO = "Presupuesto de tiempo local agotado para el despacho/proceso"
TIMEOUT_BUSQUEDA_VIVA_MS = 25000
MAX_CONSULTAS_SIMULTANEAS = 2
UMBRAL_FALLOS_SIN_CONFIRMAR = 3
ENV_TIMEOUT_BUSQUEDA_MS = "GEMMA_RAMA_TIMEOUT_BUSQUEDA_MS"

_LOCK_REVISION_MEMORIA = threading.Lock()
_LOCK_CACHE_PORTAL = threading.Lock()
_LOCK_CACHE_URL = threading.Lock()
_TLS_PORTAL = threading.local()
_SEMAFORO_CONSULTAS_RAMA = threading.BoundedSemaphore(MAX_CONSULTAS_SIMULTANEAS)


class ErrorPresupuestoAgotado(Exception):
    """Límite local de presupuesto de tiempo alcanzado (desacoplado de fallo externo de red/portal)."""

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
    raw_override = os.environ.get(ENV_RETRY_MS, "").strip()
    if raw_override:
        try:
            val = int(raw_override)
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
    idx = min(max(1, int(intento or 1)), len(ESPERAS_REINTENTO_S)) - 1
    return max(20, int(round(ESPERAS_REINTENTO_S[idx] * 1000)))


def _timeout_busqueda_ms():
    raw = os.environ.get(ENV_TIMEOUT_BUSQUEDA_MS, "").strip()
    if raw:
        try:
            val = int(raw)
            if val > 0:
                return max(50, val)
        except ValueError:
            pass
    return int(TIMEOUT_MAX_PORTAL_S * 1000)


def _ts_bitacora():
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def registrar_consulta_bitacora(
    proceso,
    fase,
    inicio_ts,
    fin_ts,
    segundos,
    resultado,
    *,
    radicado="",
    nivel="INFO",
    ruta_bitacora=None,
):
    """Registra cada consulta a la Rama en la bitácora con inicio, fin, segundos, proceso, fase y resultado."""
    proc_txt = str(proceso or radicado or "proceso").strip()
    fase_txt = str(fase or "").strip()
    res_txt = str(resultado or "").strip()
    dur = round(max(0.0, float(segundos or 0.0)), 3)
    ini_txt = str(inicio_ts or fin_ts or _ts_bitacora())
    fin_txt = str(fin_ts or _ts_bitacora())
    ctx = {
        "inicio": ini_txt,
        "fin": fin_txt,
        "segundos": dur,
        "proceso": proc_txt,
        "fase": fase_txt,
        "resultado": res_txt,
    }
    if radicado:
        ctx["radicado"] = str(radicado).strip()
    msg = (
        f"Consulta Rama | proceso={proc_txt} | fase={fase_txt} | "
        f"inicio={ini_txt} | fin={fin_txt} | segundos={dur:.3f} | resultado={res_txt}"
    )
    try:
        bitacora_ejecucion.registrar(
            nivel,
            "revisar_rama",
            msg,
            evento="consulta_rama",
            contexto=ctx,
            ruta=ruta_bitacora,
        )
    except Exception:
        pass
    return ctx


def _es_doc_estado_general(nombre_doc):
    norm_doc = _norm(nombre_doc)
    if not norm_doc:
        return False
    return bool(
        re.search(
            r"^\s*\d*\s*estados?[\s._-]*(?:no\.?\s*|nro\.?\s*|n\s+)?\d+|(?<![a-z0-9])estados?_\d+",
            norm_doc,
        )
    )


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
MAX_PAGINAS_INICIO = 20
MAX_DETALLES_INICIO = 60
MAX_PAGINAS_DETALLE = 8
PRESUPUESTO_PAGINACION_DETALLE_S = 12.0
UMBRAL_PAGINA_LLENA_DETALLE = 10
MAX_PDFS_FALLBACK_SIN_ESTADO = 5
PRESUPUESTO_FALLBACK_PDF_S = 10.0
MAX_BYTES_FALLBACK_PDF_SUELTO = 8 * 1024 * 1024
MAX_PAGINAS_FALLBACK_PDF_SUELTO = 2
DELTA_BUSQUEDA = 200
PORTLET_INICIO_DEFAULT = "co_com_avanti_efectosProcesales_PublicacionesEfectosProcesalesPortletV2_INSTANCE_BIyXQFHVaYaq"

JS_INSPECCIONAR = r"""((radicado, tokens, modo, paginaActual) => {
  const body = (document.body && document.body.innerText) ? document.body.innerText : '';
  const tituloPag = document.title || '';
  const radStr = String(radicado || '').trim();
  const radicadoBuscado = radStr.replace(/\D/g, '');
  const esSpoa21 = radicadoBuscado.length === 21 && (radicadoBuscado.slice(5, 7) === '60' || radicadoBuscado.slice(5, 7) === '61');
  const mAc = radStr.match(/^(SC|STC|SL|STL|SP|STP|AP|AC|AL|AHP|APL)\s*[- ]?(\d{2,6})\s*[-/]\s*((?:19|20)\d{2})$/i);
  const altaCorteRe = mAc
    ? new RegExp('(?:^|[^A-Za-z0-9])' + mAc[1].toUpperCase() + '\\s*[- ]?0*' + String(parseInt(mAc[2], 10)) + '\\s*[-/]\\s*' + mAc[3] + '(?![A-Za-z0-9])', 'i')
    : null;
  let anio = '', cons = '';
  if (radicadoBuscado.length === 23 || esSpoa21) {
    anio = radicadoBuscado.slice(12, 16);
    cons = String(parseInt(radicadoBuscado.slice(16, 21), 10));
  } else if (!altaCorteRe) {
    const mc = radStr.match(/(19\d{2}|20\d{2})\D+(\d{1,5})/);
    const mcInv = !mc ? radStr.match(/^\s*(\d{1,6})\s*[-./]\s*(19\d{2}|20\d{2})(?:\D|$)/) : null;
    if (mc) { anio = mc[1]; cons = String(parseInt(mc[2], 10)); }
    else if (mcInv) { anio = mcInv[2]; cons = String(parseInt(mcInv[1], 10)); }
  }
  const sep0 = '[\\s\\-./]*', sepN = '[\\s\\-./]+';
  const cortoRe = (anio && cons)
    ? new RegExp('(?:^|\\D)(?:' + anio + '(?:\\s*de\\s*|' + sep0 + ')0*' + cons + '(?:' + sepN + '0\\d)?|0*' + cons + '(?:\\s*de\\s*|' + sepN + ')' + anio + ')(?=\\D|$)', 'i')
    : null;

  const coincideRad = (txt) => {
    if (!radicadoBuscado && !cortoRe && !altaCorteRe) return true;
    const soloDig = txt.replace(/\D/g, '');
    if (radicadoBuscado.length === 23 && soloDig.includes(radicadoBuscado)) return true;
    if (esSpoa21 && soloDig.includes(radicadoBuscado)) return true;
    if (altaCorteRe && altaCorteRe.test(txt)) return true;
    if (modo === 'largo' || modo === 'completo') return false;
    return cortoRe ? cortoRe.test(txt) : false;
  };
  const escRe = (s) => String(s || '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const tieneToken = (normTxt, tok) => {
    if (!tok) return false;
    return new RegExp('(?:^|[^a-z0-9])' + escRe(tok) + '(?:$|[^a-z0-9])', 'i').test(normTxt);
  };

  const reFecha = /(?:el\s+d[ií]a\s+\d{1,2}[\s\-./]+[a-zA-Z]{3,4}\.?[\s\-./]+\d{4}|\b\d{1,2}[/-]\d{1,2}[/-]20\d{2}\b|\b20\d{2}-\d{2}-\d{2}\b)/i;
  const out = [], seen = new Set(), rawSeen = new Set(), fechasPagina = [];
  const tk = Array.isArray(tokens) ? tokens : [];

  const SELECTORES_RESULTADO = [
    '.list-group-item',
    '.asset-entry',
    '.search-results-list li',
    '.search-result-item',
    '[class*="search-results"] .list-group-item',
    '[class*="search-results"] li',
    '[class*="search_results_portlet"] .sheet .autofit-row',
    '[class*="search_results_portlet"] article',
    '[class*="search_results_portlet"] .card',
    'li'
  ].join(', ');
  const SELECTORES_VACIO = '.taglib-empty-result-message, .c-empty-state-animation, .c-empty-state';
  const SELECTORES_EXCLUIR = 'nav, .pagination, .lfr-pagination, .portlet-header, .taglib-empty-result-message, .c-empty-state-animation, .c-empty-state';

  document.querySelectorAll(SELECTORES_RESULTADO).forEach(el => {
    if (el.closest(SELECTORES_EXCLUIR)) return;
    if (el.querySelector && el.querySelector(SELECTORES_VACIO)) return;
    const txt = (el.innerText || '').trim();
    if (!txt) return;
    const mf = txt.match(reFecha);
    const esContenedorResultado = el.matches('.list-group-item, .asset-entry, .search-results-list li, .search-result-item, [class*="search_results_portlet"] article, [class*="search_results_portlet"] .card, [class*="search_results_portlet"] .sheet .autofit-row');
    if (txt.length > 1400 || (!mf && !esContenedorResultado)) return;
    const a = el.querySelector('a[href]');
    const titulo = a ? a.innerText.trim() : txt.split('\n')[0].trim();
    if (!titulo && !a) return;
    const key = titulo + '|' + txt.slice(0, 80);
    if (!rawSeen.has(key)) {
      rawSeen.add(key);
      fechasPagina.push(mf ? mf[0] : '');
    }
    const nn = txt.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '');
    const hits = tk.filter(t => tieneToken(nn, t)).length;
    const tieneRad = coincideRad(txt);
    if (modo === 'nombre') {
      if (!tieneRad && hits < Math.min(2, Math.max(1, tk.length))) return;
    } else if (!tieneRad) {
      return;
    }
    const soloDigItem = txt.replace(/\D/g, '');
    const largo = (radicadoBuscado.length === 23 && soloDigItem.includes(radicadoBuscado))
      || (esSpoa21 && soloDigItem.includes(radicadoBuscado))
      || (!!altaCorteRe && altaCorteRe.test(txt));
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

  const esError = /\b(500|502|503|504)\b(?!\s+result)|bad\s+gateway|service\s+unavailable|gateway\s+time-?out|error\s+del\s+servidor|no\s+se\s+puede\s+acceder/i.test(tituloPag + ' ' + body.slice(0, 1500));
  const tieneUI = /publicaciones\s+procesales/i.test(body) && (!!document.querySelector('input[type="text"], input[type="search"], [class*="search_results_portlet"], ' + SELECTORES_VACIO) || /b[uú]squeda|resultados?/i.test(body));
  const matchResultados = body.match(/\b(\d+)\s+results?\s+for\b|\b(\d+)\s+resultados?\b|\bde\s+(\d+)\s+resultados?\b|\bof\s+(\d+)\s+results?\b|\bmostrando\s+(\d+)\s+resultados?\b|\b(\d+)\s+publicaci[oó]n(?:es)?\b/i);
  const resultadosTotal = matchResultados ? Number(matchResultados[1] || matchResultados[2] || matchResultados[3] || matchResultados[4] || matchResultados[5] || matchResultados[6]) : null;
  const tieneNodoVacio = !!document.querySelector(SELECTORES_VACIO);
  const regexVacio = /no\s+se\s+(?:encontraron|ha\s+encontrado|han\s+encontrado)\s+(?:resultados?|ning[uú]n\s+resultado)|no\s+results\s+(?:were\s+)?found|\b0\s+results?\b/i;
  const ceroResultados = (out.length === 0 && rawSeen.size === 0) && (resultadosTotal === 0 || tieneNodoVacio || regexVacio.test(body));

  // Evitar falso positivo cuando el mensaje de estado vacío repite el radicado buscado
  let textoSinVacio = body;
  if (tieneNodoVacio) {
    document.querySelectorAll(SELECTORES_VACIO).forEach(v => {
      const vt = (v.innerText || '').trim();
      if (vt) textoSinVacio = textoSinVacio.split(vt).join(' ');
    });
  }
  const bodyDig = textoSinVacio.replace(/\D/g, '');
  const rawRadHit = !ceroResultados && (
    (radicadoBuscado.length === 23 && bodyDig.includes(radicadoBuscado))
    || (esSpoa21 && bodyDig.includes(radicadoBuscado))
    || (!!altaCorteRe && altaCorteRe.test(textoSinVacio))
  );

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


_MESES_NOMBRES = {
    1: ("enero", "january"),
    2: ("febrero", "february"),
    3: ("marzo", "march"),
    4: ("abril", "april"),
    5: ("mayo", "may"),
    6: ("junio", "june"),
    7: ("julio", "july"),
    8: ("agosto", "august"),
    9: ("septiembre", "setiembre", "september"),
    10: ("octubre", "october"),
    11: ("noviembre", "november"),
    12: ("diciembre", "december"),
}


def _validar_fecha_iso(fecha_iso):
    s = str(fecha_iso or "").strip()[:10]
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return ""
    try:
        date.fromisoformat(s)
        return s
    except ValueError:
        return ""


def _mes_desde_prefijo(mes_raw):
    m = re.sub(r"[^a-z]", "", _norm(mes_raw))
    if len(m) < 3:
        return None
    for num, nombres in _MESES_NOMBRES.items():
        for nombre in nombres:
            if nombre.startswith(m):
                return num
    return None


def _construir_fecha_iso(anio, mes, dia):
    try:
        return date(int(anio), int(mes), int(dia)).isoformat()
    except (TypeError, ValueError):
        return ""


def dias_habiles_retraso(fecha_publicacion_iso, fecha_deteccion_iso):
    """Cuenta días hábiles judiciales transcurridos entre fecha_publicacion y fecha_deteccion."""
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


def parsear_fecha_es(texto):
    t = texto or ""
    m = re.search(r"el\s+d[ií]a\s+(\d{1,2})[\s\-./]+(?:de\s+)?([a-zA-Z]{3,12})\.?[\s\-./]+(?:de\s+|del\s+)?(\d{4})", t, re.I)
    if m:
        mes = _mes_desde_prefijo(m.group(2))
        if mes:
            return _construir_fecha_iso(m.group(3), mes, m.group(1))
    m_de = re.search(r"\b(\d{1,2})\s+de\s+([a-zA-Z]{3,12})\.?\s+(?:de|del)\s+(20\d{2})\b", t, re.I)
    if m_de:
        mes = _mes_desde_prefijo(m_de.group(2))
        if mes:
            return _construir_fecha_iso(m_de.group(3), mes, m_de.group(1))
    for m_mes_dd in re.finditer(
        r"(?<![a-zA-Z0-9])([a-zA-Z]{3,12})\.?[\s\-._/]+(\d{1,2})(?:[\s\-._/]*(?:,|de|del)[\s\-._/]+|[\s\-._/]+)(20\d{2})(?![a-zA-Z0-9])",
        t,
        re.I,
    ):
        mes = _mes_desde_prefijo(m_mes_dd.group(1))
        if mes:
            fecha_iso = _construir_fecha_iso(m_mes_dd.group(3), mes, m_mes_dd.group(2))
            if fecha_iso:
                return fecha_iso
    for m_dd_mes in re.finditer(
        r"(?<![a-zA-Z0-9])(\d{1,2})[\s\-._/]+([a-zA-Z]{3,12})\.?(?:[\s\-._/]+(?:de|del)[\s\-._/]+|[\s\-._/]+)(20\d{2})(?![a-zA-Z0-9])",
        t,
        re.I,
    ):
        mes = _mes_desde_prefijo(m_dd_mes.group(2))
        if mes:
            fecha_iso = _construir_fecha_iso(m_dd_mes.group(3), mes, m_dd_mes.group(1))
            if fecha_iso:
                return fecha_iso
    m_iso = re.search(r"(?<!\d)(20\d{2})-(\d{2})-(\d{2})(?!\d)", t)
    if m_iso:
        return _validar_fecha_iso(f"{m_iso.group(1)}-{m_iso.group(2)}-{m_iso.group(3)}")
    m_num = re.search(r"(?<!\d)(\d{1,2})[/-](\d{1,2})[/-](20\d{2})(?!\d)", t)
    if m_num:
        return _construir_fecha_iso(m_num.group(3), m_num.group(2), m_num.group(1))
    m_anio = re.search(r"\b(20\d{2})\b", t)
    if m_anio:
        for m_md in re.finditer(r"\b([a-zA-Z]{3,12})\.?\s*-\s*(\d{1,2})\b", t, re.I):
            mes = _mes_desde_prefijo(m_md.group(1))
            if mes:
                fecha_iso = _construir_fecha_iso(m_anio.group(1), mes, m_md.group(2))
                if fecha_iso:
                    return fecha_iso
    return ""


def _extraer_fecha_linea_estado(texto, patron):
    for m in re.finditer(patron, texto or "", re.I):
        mes = _mes_desde_prefijo(m.group(2))
        if mes:
            fecha = _construir_fecha_iso(m.group(3), mes, m.group(1))
            if fecha:
                return fecha
    return ""


def _extraer_numero_estado(texto, nombre_doc=""):
    patron = re.compile(
        r"\bESTADOS?(?:\s+(?:N(?:RO|O)?\.?|N[°º]))?[\s\-.:]*(\d{1,5}(?:\s*-\s*(?:19|20)\d{2}(?!\d))?)(?!\d)",
        re.I,
    )
    for fuente in (texto or "", nombre_doc or ""):
        m = patron.search(fuente)
        if not m:
            continue
        candidato = re.sub(r"\s*-\s*", "-", m.group(1).strip())
        if re.fullmatch(r"(?:19|20)\d{2}", candidato):
            continue
        return candidato
    return ""


def _extraer_fecha_auto_fila(texto_pdf, rad):
    corto = rad_corto(rad)
    if not texto_pdf or not corto or "-" not in corto:
        return ""
    anio, cons5 = corto.split("-", 1)
    cons_int = str(int(cons5))
    pat_fila = re.compile(
        rf"(?<!\d)(?:0*{re.escape(cons_int)}[\s\-._/]+{re.escape(anio)}|{re.escape(anio)}[\s\-._/]+0*{re.escape(cons_int)})(?!\d)"
    )
    lineas = [re.sub(r"\s+", " ", ln).strip() for ln in texto_pdf.splitlines() if ln.strip()]
    for i, ln in enumerate(lineas):
        if not pat_fila.search(ln):
            continue
        segmentos = [ln]
        if i + 1 < len(lineas) and not re.search(r"(?<!\d)\d{3,5}[-/](?:19|20)\d{2}(?!\d)", lineas[i + 1]):
            segmentos.append(ln + " " + lineas[i + 1])
        for seg in segmentos:
            m_mes = re.search(
                r"\b([A-Za-zÁÉÍÓÚÑáéíóúñ]{3,12})\.?\s+(\d{1,2})\s*(?:/|-|\bDE\b)\s*(\d{4})\b",
                seg,
                re.I,
            )
            if m_mes:
                mes = _mes_desde_prefijo(m_mes.group(1))
                if mes:
                    fecha = _construir_fecha_iso(m_mes.group(3), mes, m_mes.group(2))
                    if fecha:
                        return fecha
            m_de = re.search(
                r"\b(\d{1,2})\s+DE\s+([A-Za-zÁÉÍÓÚÑáéíóúñ]{3,12})\s+(?:DE|DEL)\s+(\d{4})\b",
                seg,
                re.I,
            )
            if m_de:
                mes = _mes_desde_prefijo(m_de.group(2))
                if mes:
                    fecha = _construir_fecha_iso(m_de.group(3), mes, m_de.group(1))
                    if fecha:
                        return fecha
            seg_sin_rad = pat_fila.sub(" ", seg)
            fecha_num = parsear_fecha_es(seg_sin_rad)
            if fecha_num:
                return fecha_num
    return ""


def extraer_metadatos_estado_pdf(texto_pdf, rad="", nombre_doc=""):
    """Extrae fecha de publicación (SE FIJA / DESFIJADO), numero_estado y fecha_auto sin mezclarlas."""
    txt = texto_pdf or ""
    fecha_pub = _extraer_fecha_linea_estado(
        txt,
        r"\bSE\s+FIJA\b[\s\S]{0,140}?\bHOY\b[^\n\d]{0,30}?(\d{1,2})\s+DE\s+([A-Za-zÁÉÍÓÚÑáéíóúñ]{3,15})\s+(?:DE|DEL)\s+(\d{4})\b",
    )
    if not fecha_pub:
        fecha_pub = _extraer_fecha_linea_estado(
            txt,
            r"\bDESFIJADO\b[\s\S]{0,140}?\bHOY\b[^\n\d]{0,30}?(\d{1,2})\s+DE\s+([A-Za-zÁÉÍÓÚÑáéíóúñ]{3,15})\s+(?:DE|DEL)\s+(\d{4})\b",
        )
    numero_estado = _extraer_numero_estado(txt, nombre_doc=nombre_doc)
    fecha_auto = _extraer_fecha_auto_fila(txt, rad) if rad else ""
    return {
        "fecha_iso": fecha_pub,
        "fecha_publicacion_conocida": bool(fecha_pub),
        "numero_estado": numero_estado,
        "fecha_auto": fecha_auto,
    }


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


def _token_en_texto(token, texto_norm):
    if not token:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(token)}(?![a-z0-9])", texto_norm or "") is not None


def tokens_nombre(nombre):
    t = _norm(nombre)
    stop = {
        "contra", "demandado", "demandante", "proceso", "ejecutivo", "verbal",
        "sociedad", "ltda", "los", "las", "para", "sin", "nombre", "expediente",
        "vigilancia", "sucesion", "alimentos", "divorcio", "custodia", "ordinario",
        "del", "por", "con", "una", "uno", "san", "que", "mas", "sus", "son",
        "fue", "ser", "hay", "ver", "dos", "nos", "les", "era", "esa", "ese",
        "eso", "sas", "cia", "esp", "nit", "rut",
    }
    out = []
    for w in re.findall(r"[a-z]{3,}", t):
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


_ORDINAL_DESPACHO = {
    "unico": 1, "unica": 1,
    "primer": 1, "primero": 1, "primera": 1,
    "segundo": 2, "segunda": 2,
    "tercer": 3, "tercero": 3, "tercera": 3,
    "cuarto": 4, "cuarta": 4,
    "quinto": 5, "quinta": 5,
    "sexto": 6, "sexta": 6,
    "septimo": 7, "septima": 7,
    "octavo": 8, "octava": 8,
    "noveno": 9, "novena": 9,
    "decimo": 10, "decima": 10,
    "once": 11, "undecimo": 11, "undecima": 11, "decimoprimer": 11, "decimoprimero": 11, "decimoprimera": 11,
    "doce": 12, "duodecimo": 12, "duodecima": 12, "decimosegundo": 12, "decimosegunda": 12,
    "trece": 13, "decimotercer": 13, "decimotercero": 13, "decimotercera": 13,
    "catorce": 14, "decimocuarto": 14, "decimocuarta": 14,
    "quince": 15, "decimoquinto": 15, "decimoquinta": 15,
    "decimosexto": 16, "decimosexta": 16,
    "decimoseptimo": 17, "decimoseptima": 17,
    "decimooctavo": 18, "decimooctava": 18,
    "decimonoveno": 19, "decimonovena": 19,
    "vigesimo": 20, "vigesima": 20,
}


def extraer_numero_despacho(texto):
    """Extrae el número del despacho desde dígitos o ordinales en español (ej. SEPTIMO -> 7)."""
    txt = _norm(texto)
    if not txt:
        return None
    m_num = re.search(r"(?:juzgado|sala|seccion|subseccion|despacho)\s+0*(\d{1,3})\b", txt)
    m_num = m_num or re.search(r"(?:juzgado|sala|seccion|subseccion|despacho)\b[^0-9]{0,40}\b0*(\d{1,3})\b", txt)
    if m_num:
        return int(m_num.group(1))
    m_comp = re.search(
        r"(?:juzgado|sala|seccion|subseccion|despacho)\s+(decim[oa]|vigesim[oa])\s+([a-z]+)\b",
        txt,
    )
    if m_comp:
        base = 10 if m_comp.group(1).startswith("decim") else 20
        unidad = _ORDINAL_DESPACHO.get(m_comp.group(2))
        if unidad and 1 <= unidad <= 9:
            return base + unidad
    m_ord = re.search(r"(?:juzgado|sala|seccion|subseccion|despacho)\s+([a-z]+)\b", txt)
    if m_ord and m_ord.group(1) in _ORDINAL_DESPACHO:
        return _ORDINAL_DESPACHO[m_ord.group(1)]
    return None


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
    num_juzgado = extraer_numero_despacho(desp)
    if num_juzgado is None and len(rad_d) == 23 and rad_d[9:12].isdigit() and int(rad_d[9:12]) > 0:
        num_juzgado = int(rad_d[9:12])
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
    num_txt = extraer_numero_despacho(txt_norm)
    return num_txt == numero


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
    if perfil.get("num_juzgado") is not None:
        num_txt = extraer_numero_despacho(txt_norm)
        if num_txt is not None and num_txt != perfil["num_juzgado"]:
            return True
    jerarquias = perfil.get("jerarquias") or set()
    if "municipal" in jerarquias and "circuito" in txt_norm and "municipal" not in txt_norm:
        return True
    if "circuito" in jerarquias and "municipal" in txt_norm and "circuito" not in txt_norm:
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
            num_txt = extraer_numero_despacho(txt_norm)
            if num_txt is not None and num_txt != perfil["num_juzgado"]:
                return False
        return True
    if ciudad_ok and esp_ok:
        if perfil["num_juzgado"] is not None:
            num_txt = extraer_numero_despacho(txt_norm)
            if num_txt is not None and num_txt != perfil["num_juzgado"]:
                return False
        return True
    return False


def elegir_por_corto(items, ntok=None, formato="auto", proc=None, devolver_posibles=False):
    """Filtra coincidencias por radicado corto exigiendo confirmación de despacho."""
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
        hits = sum(1 for t in toks if _token_en_texto(t, txt_norm)) if toks else int(it.get("hits", 0))
        desp_ok = _coincide_despacho(txt_norm, txt_dig, perfil)
        if desp_ok:
            confirmados.append(it)
        elif hits >= 2:
            posibles.append(it)
    if devolver_posibles:
        return confirmados, posibles
    return confirmados


def _etiquetar_item_fase(item, fase, proc, despacho_confirmado=None):
    """Adjunta fase, despacho_confirmado y radicado_completo al item hallado."""
    out = dict(item)
    rad_dig = re.sub(r"\D", "", str((proc or {}).get("radicado") or ""))
    txt_norm = _norm((out.get("titulo") or "") + " " + (out.get("texto") or ""))
    txt_dig = re.sub(r"\D", "", txt_norm)
    rad_comp = bool(out.get("largo") or (len(rad_dig) == 23 and rad_dig in txt_dig))
    if despacho_confirmado is None:
        perfil = perfil_despacho(proc)
        desp_ok = bool(
            rad_comp
            or (
                not _tiene_conflicto_despacho(txt_norm, txt_dig, perfil)
                and _coincide_despacho(txt_norm, txt_dig, perfil)
            )
        )
    else:
        desp_ok = bool(despacho_confirmado)
    out.setdefault("fase", fase)
    out.setdefault("radicado_completo", rad_comp)
    out.setdefault("despacho_confirmado", desp_ok)
    return out


def _metadatos_verificacion_publicacion(item, proc, res, verificado_en):
    """Construye los metadatos de trazabilidad exigidos para publicaciones visibles."""
    rad_dig = re.sub(r"\D", "", str((proc or {}).get("radicado") or ""))
    txt_norm = _norm((item.get("titulo") or "") + " " + (item.get("texto") or ""))
    txt_dig = re.sub(r"\D", "", txt_norm)
    rad_comp = (
        bool(item["radicado_completo"])
        if "radicado_completo" in item
        else bool(item.get("largo") or (len(rad_dig) == 23 and rad_dig in txt_dig))
    )
    fases_ok = [str(f).strip() for f in ((res or {}).get("fases_verificadas") or []) if str(f).strip()]
    fase = str(item.get("fase") or "").strip()
    if not fase:
        if rad_comp:
            fase = "largo"
        elif "corto" in fases_ok:
            fase = "corto"
        elif fases_ok:
            fase = fases_ok[0]
    if "despacho_confirmado" in item:
        desp_conf = bool(item["despacho_confirmado"])
    else:
        perfil = perfil_despacho(proc)
        desp_conf = bool(
            rad_comp
            or (
                not _tiene_conflicto_despacho(txt_norm, txt_dig, perfil)
                and _coincide_despacho(txt_norm, txt_dig, perfil)
            )
        )
    return {
        "fase": fase,
        "despacho_confirmado": desp_conf,
        "radicado_completo": rad_comp,
        "verificado_en": str(item.get("verificado_en") or verificado_en or "").strip(),
    }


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
        hits_legacy = sum(1 for t in tokens_partes(proc or {}) if _token_en_texto(t, txt_norm)) if proc else int(it.get("hits", 0))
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
    es_atipico_corte = info is not None and info.get("tipo") in ("constitucional", "alta_corte")
    tiene_corto = bool(corto and not es_atipico_corte)
    es_largo = len(rad_dig) in (21, 23) or es_atipico_corte
    if fmt == "largo":
        if es_largo:
            return ["largo", "corto"] if tiene_corto else ["largo"]
        return ["corto"] if corto else []
    if fmt == "corto":
        return ["corto"] if corto else (["nombre"] if len(toks) >= 2 else [])
    fases = []
    if es_largo:
        fases.append("largo")
    if tiene_corto:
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
    """Destruye QWebEnginePage(s) estrictamente antes que QWebEngineProfile para evitar fugas y avisos de QtWebEngine."""
    paginas = list(page) if isinstance(page, (list, tuple, set)) else [page]
    for pg in paginas:
        try:
            if pg is not None and shiboken6.isValid(pg):
                try:
                    pg.triggerAction(QWebEnginePage.WebAction.Stop)
                except Exception:
                    pass
                shiboken6.delete(pg)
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


def _normalizar_enlace_item(url):
    s = str(url or "").strip()
    if not s:
        return ""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    p = urlsplit(s)
    scheme = p.scheme.lower()
    netloc = p.netloc.lower()
    path = re.sub(r"/{2,}", "/", p.path).rstrip("/")
    query = urlencode(sorted(parse_qsl(p.query, keep_blank_values=False)))
    es_doc = path.lower().endswith(".pdf") or "/documents/" in path.lower()
    fragment = "" if es_doc else p.fragment
    if not es_doc and not query and not fragment and path.lower() in ("", "/search", "/inicio"):
        return ""
    return urlunsplit((scheme, netloc, path, query, fragment))


def _fusionar_items(actuales, nuevos):
    vistos_clave = {_clave_item(i) for i in actuales}
    vistos_enlace = {
        e for i in actuales
        if (e := _normalizar_enlace_item(i.get("enlace") or i.get("url")))
    }
    out = list(actuales)
    for i in nuevos or []:
        k = _clave_item(i)
        e = _normalizar_enlace_item(i.get("enlace") or i.get("url"))
        if k in vistos_clave or (e and e in vistos_enlace):
            continue
        vistos_clave.add(k)
        if e:
            vistos_enlace.add(e)
        out.append(i)
    return out


def _es_primera_revision(proc):
    """True si el proceso aún no tiene verificación previa, fecha confirmada o historial_portal verificado."""
    p = proc or {}
    if _validar_fecha_iso(p.get("ultima_fecha_confirmada") or ""):
        return False
    if str(p.get("ultima_verificacion") or "").strip():
        return False
    hist = p.get("historial_portal") or []
    return not any(isinstance(it, dict) and (it.get("fecha_iso") or it.get("titulo")) for it in hist)


def _ultima_fecha_confirmada_proceso(proc):
    """Devuelve la fecha ISO más reciente confirmada para un proceso (o '' si no existe)."""
    p = proc or {}
    cands = []
    f_conf = _validar_fecha_iso(p.get("ultima_fecha_confirmada") or "")
    if f_conf:
        cands.append(f_conf)
    u_av = p.get("ultimo_avance_confirmado")
    if isinstance(u_av, dict):
        f_av = _validar_fecha_iso(u_av.get("fecha_iso") or u_av.get("fecha_publicacion") or "")
        if f_av:
            cands.append(f_av)
    for it in p.get("historial_portal") or []:
        if isinstance(it, dict):
            f_it = _validar_fecha_iso(it.get("fecha_iso") or it.get("fecha_publicacion") or "")
            if f_it:
                cands.append(f_it)
    f_ver = _validar_fecha_iso(str(p.get("ultima_verificacion") or "")[:10])
    if f_ver and not cands:
        cands.append(f_ver)
    return max(cands) if cands else ""


def calcular_ventana_revision(
    proc,
    hoy_iso="",
    dias_ordinarios=DIAS_HABILES_VENTANA_ORDINARIA,
    consulta_profunda=False,
    dias_ampliados=DIAS_HABILES_PRIMERA_REVISION,
):
    """Ventana móvil inteligente (2C).

    - Revisión ordinaria: ventana móvil fija de 5 a 7 días hábiles (sin forzar vacancia ~48d en cada corrida).
    - Amplía automáticamente la ventana histórica SOLO si:
      (a) el radicado es nuevo / sin ultima_fecha_confirmada ni verificación previa,
      (b) pasaron más de 7 días hábiles desde la última revisión confirmada del despacho/proceso, o
      (c) se solicita explícitamente consulta_profunda=True.
    Devuelve (desde_iso, hasta_iso, ampliada, motivo).
    """
    p = proc or {}
    hoy_eff = (
        _validar_fecha_iso(hoy_iso)
        or _validar_fecha_iso(p.get("_fecha_fin_test"))
        or calendario_judicial.hoy_bogota().isoformat()
    )
    dias_ord = max(5, min(7, int(dias_ordinarios or DIAS_HABILES_VENTANA_ORDINARIA)))
    n_amp = max(30, min(45, int(dias_ampliados or DIAS_HABILES_PRIMERA_REVISION)))

    if consulta_profunda:
        desde_iso, hasta_iso = ventana_ultimos_dias_habiles(
            hoy_eff, dias_habiles=n_amp, incluir_vacancia=True
        )
        return desde_iso, hasta_iso, True, "consulta_profunda"

    ultima_rev_iso = _validar_fecha_iso(str(p.get("ultima_verificacion") or "")[:10])
    ultima_conf_iso = _validar_fecha_iso(p.get("ultima_fecha_confirmada") or "") or _ultima_fecha_confirmada_proceso(p)
    ref_revision = ultima_rev_iso or ultima_conf_iso

    if not ref_revision and _es_primera_revision(p):
        desde_iso, hasta_iso = ventana_ultimos_dias_habiles(
            hoy_eff, dias_habiles=n_amp, incluir_vacancia=True
        )
        return desde_iso, hasta_iso, True, "radicado_nuevo"

    if ref_revision:
        dias_sin_rev = dias_habiles_retraso(ref_revision, hoy_eff)
        if dias_sin_rev > DIAS_HABILES_UMBRAL_AMPLIACION:
            desde_iso, hasta_iso = ventana_ultimos_dias_habiles(
                hoy_eff, dias_habiles=n_amp, incluir_vacancia=True
            )
            return desde_iso, hasta_iso, True, "atraso_mayor_7_dias_habiles"

    desde_iso, hasta_iso = ventana_ultimos_dias_habiles(
        hoy_eff, dias_habiles=dias_ord, incluir_vacancia=False
    )
    return desde_iso, hasta_iso, False, "ventana_ordinaria"


def _resolver_desde_efectivo(
    proc,
    desde="",
    hoy_iso="",
    dias_primera=DIAS_HABILES_PRIMERA_REVISION,
    dias_posterior=DIAS_HABILES_VENTANA_ORDINARIA,
    consulta_profunda=False,
):
    """Calcula la fecha 'desde' efectiva aplicando la ventana móvil inteligente (2C)."""
    desde_win, hoy_eff, ampliada, _ = calcular_ventana_revision(
        proc,
        hoy_iso=hoy_iso,
        dias_ordinarios=dias_posterior,
        consulta_profunda=consulta_profunda,
        dias_ampliados=dias_primera,
    )
    desde_norm = _validar_fecha_iso(desde) or _validar_fecha_iso((proc or {}).get("desde"))
    if ampliada:
        if not desde_norm or desde_norm >= hoy_eff or desde_norm > desde_win:
            return desde_win
        return desde_norm
    if not desde_norm or desde_norm > desde_win:
        return desde_win
    return desde_norm


def _desde_proceso(proc, fecha_inicio_global="", hoy_iso="", consulta_profunda=False):
    cand = ""
    for c in ((proc or {}).get("desde"), fecha_inicio_global):
        s = str(c or "").strip()[:10]
        if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
            cand = s
            break
    return _resolver_desde_efectivo(
        proc,
        desde=cand,
        hoy_iso=hoy_iso,
        consulta_profunda=consulta_profunda,
    )


def _clave_orden_fecha_desc(fecha_iso):
    f = _validar_fecha_iso(fecha_iso or "")
    if not f:
        return 0
    try:
        return -int(f.replace("-", ""))
    except ValueError:
        return 0


def _prioridad_documento_1c(nombre_doc, fecha_iso=""):
    """Prioridad 1C: ESTADO*.pdf y TRASLADO*.pdf comparten prioridad alta (0) ordenados por fecha descendente.
    Otros documentos secundarios (1/2) van al final solo si resta presupuesto."""
    nom = str(nombre_doc or "").strip()
    norm = _norm(nom)
    es_pdf = nom.lower().endswith(".pdf")
    f_eff = _validar_fecha_iso(fecha_iso or "") or parsear_fecha_es(nom)
    if es_pdf and re.search(r"(?:^|[^a-z0-9])(estados?|traslados?)(?:[^a-z0-9]|$)", norm):
        prio = 0
    elif es_pdf and re.search(r"fijaci|edicto|lista|planilla|auto|sentencia|providencia", norm):
        prio = 1
    elif es_pdf:
        prio = 1
    else:
        prio = 2
    return (prio, _clave_orden_fecha_desc(f_eff), norm)


def _ordenar_tarjetas_por_fecha_desc(tarjetas):
    return sorted(
        list(tarjetas or []),
        key=lambda tj: _clave_orden_fecha_desc(
            (tj or {}).get("fecha") or parsear_fecha_es((tj or {}).get("titulo") or "")
        ),
    )


def _ordenar_docs_1c(docs, fecha_tarjeta=""):
    """Ordena tuplas (href_abs, nombre_doc) según prioridad 1C."""
    return sorted(
        list(docs or []),
        key=lambda par: _prioridad_documento_1c(
            par[1] if isinstance(par, (list, tuple)) and len(par) > 1 else "",
            fecha_iso=parsear_fecha_es(par[1] if isinstance(par, (list, tuple)) and len(par) > 1 else "") or fecha_tarjeta,
        ),
    )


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


class _RespuestaRequestsAdapter:
    """Adaptador mínimo para usar requests.Response donde se espera interfaz de urllib."""

    def __init__(self, resp):
        self._resp = resp
        self.status = resp.status_code
        self.code = resp.status_code
        self.headers = resp.headers
        self.url = resp.url

    def geturl(self):
        return self._resp.url

    def read(self, amt=-1):
        if amt is None or amt < 0:
            return self._resp.content
        return self._resp.raw.read(amt)

    def close(self):
        try:
            self._resp.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


class _SesionPortalAdapter:
    """Sesión HTTP persistente con keep-alive segura por hilo (compatible con requests y urllib)."""

    def __init__(self):
        if requests is not None:
            sess = requests.Session()
            if HTTPAdapter is not None:
                adapter = HTTPAdapter(pool_connections=10, pool_maxsize=10)
                sess.mount("https://", adapter)
                sess.mount("http://", adapter)
            sess.headers.update({
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
                "Connection": "keep-alive",
            })
            self.session = sess
        else:
            self.session = None
            cj = http.cookiejar.CookieJar()
            op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
            op.addheaders = [
                ("User-Agent", "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"),
                ("Connection", "keep-alive"),
            ]
            self._urllib_opener = op

    def open(self, req, timeout=TIMEOUT_FASE_PORTAL_S):
        if self.session is None:
            return self._urllib_opener.open(req, timeout=timeout)
        url = req.full_url if hasattr(req, "full_url") else str(req)
        method = req.get_method() if hasattr(req, "get_method") else "GET"
        hdrs = dict(req.header_items()) if hasattr(req, "header_items") else None
        resp = self.session.request(method, url, headers=hdrs, timeout=timeout, allow_redirects=True)
        if resp.status_code >= 400:
            code = resp.status_code
            reason = resp.reason or f"HTTP {code}"
            headers = resp.headers
            resp.close()
            raise urllib.error.HTTPError(url, code, reason, headers, None)
        return _RespuestaRequestsAdapter(resp)


def _crear_opener_portal():
    """Devuelve la sesión HTTP persistente con keep-alive del hilo actual."""
    inst = getattr(_TLS_PORTAL, "opener", None)
    if inst is None:
        inst = _SesionPortalAdapter()
        _TLS_PORTAL.opener = inst
    return inst


def _es_error_http_404(exc):
    if exc is None:
        return False
    info = resiliencia.clasificar_error_externo(exc)
    if info.get("codigo_http") == 404:
        return True
    if isinstance(exc, urllib.error.HTTPError) and getattr(exc, "code", None) == 404:
        return True
    if requests is not None and isinstance(exc, requests.HTTPError):
        resp = getattr(exc, "response", None)
        if resp is not None and getattr(resp, "status_code", None) == 404:
            return True
    msg = str(exc).lower()
    return "http 404" in msg or "404 not found" in msg or "error 404" in msg


def _extraer_validadores_http(headers):
    if not headers:
        return {"etag": "", "last_modified": "", "content_length": ""}
    norm = {str(k).lower(): str(v).strip() for k, v in dict(headers).items() if v is not None}
    return {
        "etag": norm.get("etag", ""),
        "last_modified": norm.get("last-modified", ""),
        "content_length": norm.get("content-length", ""),
    }


def _http_head_headers(opener, url, timeout=10.0, deadline_pared=None):
    """Realiza un HEAD liviano sobre la sesión persistente para revalidar ETag/Last-Modified/Content-Length."""
    t_eff = _timeout_restante_portal(timeout, deadline_pared)
    if t_eff <= 0:
        raise ErrorPresupuestoAgotado(MSG_PRESUPUESTO_AGOTADO)
    _SEMAFORO_CONSULTAS_RAMA.acquire()
    try:
        sess = getattr(opener, "session", None) if isinstance(opener, _SesionPortalAdapter) else (
            opener if (requests is not None and isinstance(opener, requests.Session)) else None
        )
        if sess is not None:
            resp = sess.head(str(url), timeout=t_eff, allow_redirects=True)
            try:
                vals = _extraer_validadores_http(resp.headers)
                vals["status"] = int(resp.status_code)
                return vals
            finally:
                resp.close()
        req = urllib.request.Request(str(url), method="HEAD")
        abrir = opener.open if (opener is not None and hasattr(opener, "open")) else urllib.request.urlopen
        try:
            with abrir(req, timeout=t_eff) as resp:
                vals = _extraer_validadores_http(getattr(resp, "headers", None))
                vals["status"] = int(getattr(resp, "status", None) or getattr(resp, "code", 200))
                return vals
        except urllib.error.HTTPError as he:
            vals = _extraer_validadores_http(getattr(he, "headers", None))
            vals["status"] = int(getattr(he, "code", 0) or 0)
            return vals
    finally:
        _SEMAFORO_CONSULTAS_RAMA.release()


MAX_BYTES_DESCARGA_PORTAL = resiliencia.MAX_BYTES_DESCARGA_DEFECTO


def _descargar_con_sesion_persistente(
    sess,
    url,
    *,
    timeout,
    max_bytes=MAX_BYTES_DESCARGA_PORTAL,
    bloquear_downgrade_https=True,
):
    esquema_ini = urllib.parse.urlsplit(str(url)).scheme.lower()
    if bloquear_downgrade_https and esquema_ini != "https":
        raise resiliencia.ErrorResiliencia(
            f"[rama_portal] Descarga insegura bloqueada: se rechazó '{esquema_ini or 'sin-esquema'}://'",
            servicio="rama_portal",
            operacion="portal_publicaciones_get",
            transitorio=False,
        )
    resp = sess.get(str(url), timeout=timeout, stream=True, allow_redirects=True)
    try:
        if bloquear_downgrade_https or esquema_ini == "https":
            esquema_fin = urllib.parse.urlsplit(str(resp.url or "")).scheme.lower()
            if esquema_fin and esquema_fin != "https":
                raise resiliencia.ErrorResiliencia(
                    f"[rama_portal] Redirección insegura bloqueada: https:// -> {esquema_fin}://",
                    servicio="rama_portal",
                    operacion="portal_publicaciones_get",
                    transitorio=False,
                )
        if resp.status_code >= 400:
            raise urllib.error.HTTPError(
                str(url), int(resp.status_code), resp.reason or f"HTTP {resp.status_code}", resp.headers, None
            )
        chunks = []
        total = 0
        limite = int(max_bytes) if max_bytes else 0
        for chunk in resp.iter_content(chunk_size=65536):
            if not chunk:
                continue
            total += len(chunk)
            if limite and total > limite:
                raise resiliencia.ErrorResiliencia(
                    f"[rama_portal] Respuesta excedió límite de {limite} bytes",
                    servicio="rama_portal",
                    operacion="portal_publicaciones_get",
                    transitorio=False,
                )
            chunks.append(chunk)
        return b"".join(chunks), dict(resp.headers)
    finally:
        resp.close()


def _presupuesto_proceso_s(valor=None):
    if valor is not None:
        try:
            v = float(valor)
            if v > 0:
                return v
        except (TypeError, ValueError):
            pass
    raw = os.environ.get(ENV_PRESUPUESTO_PROCESO_S, "").strip()
    if raw:
        try:
            v = float(raw)
            if v > 0:
                return v
        except ValueError:
            pass
    return float(PRESUPUESTO_PROCESO_S)


def _timeout_restante_portal(timeout_base_s, deadline_pared=None, minimo_s=0.1):
    t_base = resiliencia.validar_timeout(timeout_base_s, defecto=float(TIMEOUT_FASE_PORTAL_S))
    if deadline_pared is None:
        return t_base
    restante = float(deadline_pared) - time.time()
    if restante <= 0:
        return 0.0
    return max(min(float(minimo_s), t_base), min(t_base, restante))


def _es_fallo_red_o_timeout(exc):
    if exc is None or isinstance(exc, ErrorPresupuestoAgotado):
        return False
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return True
    if requests is not None and isinstance(exc, (requests.Timeout, requests.ConnectionError)):
        return True
    info = resiliencia.clasificar_error_externo(exc)
    if info.get("es_timeout"):
        return True
    motivo = str(info.get("motivo") or exc).lower()
    if any(k in motivo for k in (
        "timeout", "timed out", "tiempo", "connection", "conexión", "conexion",
        "urlopen error", "name or service", "temporary failure", "network",
        "unreachable", "refused", "reset by peer", "dns", "nodename", "servname",
    )):
        return True
    if info.get("codigo_http") in (429, 502, 503, 504):
        return True
    return False


def _http_get_con_headers(
    opener,
    url,
    timeout=TIMEOUT_MAX_PORTAL_S,
    reintentos=MAX_REINTENTOS_PORTAL,
    esperas_reintento=ESPERAS_REINTENTO_S,
    sleep_fn=time.sleep,
    deadline_pared=None,
    max_bytes=MAX_BYTES_DESCARGA_PORTAL,
    bloquear_downgrade_https=True,
):
    """Descarga bytes y cabeceras HTTP usando la sesión persistente keep-alive (desacopla presupuesto local de portal caído)."""
    t_eff = resiliencia.validar_timeout(timeout, defecto=float(TIMEOUT_MAX_PORTAL_S))
    n_reintentos = max(0, int(MAX_REINTENTOS_PORTAL if reintentos is None else reintentos))
    if esperas_reintento is None:
        esperas = ESPERAS_REINTENTO_S
    else:
        esperas = tuple(max(0.0, float(x)) for x in esperas_reintento) or ESPERAS_REINTENTO_S
    raw_override_ms = os.environ.get(ENV_RETRY_MS, "").strip()
    if raw_override_ms and esperas_reintento is ESPERAS_REINTENTO_S and sleep_fn is time.sleep:
        try:
            base_override = max(0.02, int(raw_override_ms) / 1000.0)
            esperas = tuple(round(base_override * (2 ** i), 4) for i in range(len(ESPERAS_REINTENTO_S)))
        except ValueError:
            pass

    sess_persistente = (
        opener.session
        if isinstance(opener, _SesionPortalAdapter) and opener.session is not None
        else (opener if (requests is not None and isinstance(opener, requests.Session)) else None)
    )
    max_intentos = n_reintentos + 1
    ultimo_exc = None
    intento = 0
    t0 = time.monotonic()
    for intento in range(1, max_intentos + 1):
        if deadline_pared is not None:
            restante_s = float(deadline_pared) - time.time()
            if restante_s <= 0:
                raise ErrorPresupuestoAgotado(MSG_PRESUPUESTO_AGOTADO)
            t_intento = min(t_eff, restante_s)
        else:
            t_intento = t_eff
        _SEMAFORO_CONSULTAS_RAMA.acquire()
        try:
            if sess_persistente is not None:
                return _descargar_con_sesion_persistente(
                    sess_persistente,
                    url,
                    timeout=t_intento,
                    max_bytes=max_bytes,
                    bloquear_downgrade_https=bloquear_downgrade_https,
                )
            import inspect

            fn_http = resiliencia.http_get_bytes
            kwargs_http = {
                "opener": opener,
                "timeout": t_intento,
                "servicio": "rama_portal",
                "operacion": "portal_publicaciones_get",
                "max_intentos": 1,
            }
            try:
                params_http = inspect.signature(fn_http).parameters
                tiene_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params_http.values())
                if tiene_var_kw or "max_bytes" in params_http:
                    kwargs_http["max_bytes"] = max_bytes
                if tiene_var_kw or "bloquear_downgrade_https" in params_http:
                    kwargs_http["bloquear_downgrade_https"] = bloquear_downgrade_https
            except (TypeError, ValueError):
                kwargs_http["max_bytes"] = max_bytes
                kwargs_http["bloquear_downgrade_https"] = bloquear_downgrade_https
            return fn_http(url, **kwargs_http), {}
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit, ErrorPresupuestoAgotado)):
                raise
            ultimo_exc = exc
            es_trans = resiliencia.es_error_transitorio(exc) or _es_fallo_red_o_timeout(exc)
            if not es_trans or intento >= max_intentos:
                break
            espera_base = esperas[min(intento - 1, len(esperas) - 1)] if esperas else 0.25
            tope_espera = max(esperas) if esperas else max(espera_base, 1.0)
            ra = resiliencia._extraer_retry_after(getattr(exc, "causa", None) or exc)
            if deadline_pared is not None and ra is not None and ra > 0:
                max_delay_eff = max(tope_espera, ra)
            else:
                max_delay_eff = tope_espera
            espera_s = resiliencia.calcular_backoff(
                intento,
                base_delay=espera_base,
                factor_backoff=1.0,
                max_delay=max_delay_eff,
                jitter=0.0,
                retry_after=ra,
            )
        finally:
            _SEMAFORO_CONSULTAS_RAMA.release()
        if deadline_pared is not None:
            restante_s = float(deadline_pared) - time.time()
            margen_intento = max(0.05, min(0.5, restante_s * 0.2)) if restante_s > 0 else 0.0
            if restante_s <= espera_s + margen_intento:
                break
        if espera_s > 0:
            sleep_fn(espera_s)

    info_err = resiliencia.clasificar_error_externo(ultimo_exc) if ultimo_exc is not None else {}
    if isinstance(ultimo_exc, resiliencia.ErrorResiliencia):
        ultimo_exc.intentos = max(ultimo_exc.intentos, intento)
        ultimo_exc.duracion_s = round(time.monotonic() - t0, 4)
        raise ultimo_exc
    cls_err = resiliencia.ErrorServicioTimeout if info_err.get("es_timeout") else resiliencia.ErrorResiliencia
    raise cls_err(
        f"[rama_portal] portal_publicaciones_get falló tras {intento} intento(s): {info_err.get('motivo') or ultimo_exc}",
        servicio="rama_portal",
        operacion="portal_publicaciones_get",
        intentos=intento,
        transitorio=bool(info_err.get("transitorio")),
        es_timeout=bool(info_err.get("es_timeout")),
        codigo_http=info_err.get("codigo_http"),
        causa=ultimo_exc,
        duracion_s=time.monotonic() - t0,
    ) from ultimo_exc


def _http_get_bytes(
    opener,
    url,
    timeout=TIMEOUT_MAX_PORTAL_S,
    reintentos=MAX_REINTENTOS_PORTAL,
    esperas_reintento=ESPERAS_REINTENTO_S,
    sleep_fn=time.sleep,
    deadline_pared=None,
    max_bytes=MAX_BYTES_DESCARGA_PORTAL,
    bloquear_downgrade_https=True,
):
    raw, _ = _http_get_con_headers(
        opener,
        url,
        timeout=timeout,
        reintentos=reintentos,
        esperas_reintento=esperas_reintento,
        sleep_fn=sleep_fn,
        deadline_pared=deadline_pared,
        max_bytes=max_bytes,
        bloquear_downgrade_https=bloquear_downgrade_https,
    )
    return raw


_HTTP_GET_BYTES_DEFAULT = _http_get_bytes


def _obtener_bytes_y_headers(
    opener,
    url,
    timeout=TIMEOUT_FASE_PORTAL_S,
    reintentos=MAX_REINTENTOS_FASE_PORTAL,
    esperas_reintento=ESPERAS_REINTENTO_FASE_S,
    deadline_pared=None,
    max_bytes=MAX_BYTES_DESCARGA_PORTAL,
    bloquear_downgrade_https=True,
):
    """Obtiene (bytes, headers) respetando monkeypatches sobre _http_get_bytes en pruebas."""
    if _http_get_bytes is _HTTP_GET_BYTES_DEFAULT:
        return _http_get_con_headers(
            opener,
            url,
            timeout=timeout,
            reintentos=reintentos,
            esperas_reintento=esperas_reintento,
            deadline_pared=deadline_pared,
            max_bytes=max_bytes,
            bloquear_downgrade_https=bloquear_downgrade_https,
        )
    raw = _http_get_bytes(
        opener,
        url,
        timeout=timeout,
        reintentos=reintentos,
        esperas_reintento=esperas_reintento,
        deadline_pared=deadline_pared,
    )
    return raw, {}


def _es_pdf_valido_bytes(raw_bytes):
    return bool(raw_bytes) and bytes(raw_bytes)[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"%PDF-")


def _cargar_cache_url_portal(ruta=None, ruta_legacy=None):
    """Carga cache_url_portal.json de forma thread-safe con compatibilidad retroactiva de cache_estados_despacho.json."""
    destino = ruta or RUTA_CACHE_URL_PORTAL
    import persistencia_json
    with _LOCK_CACHE_URL:
        data, ok = persistencia_json.leer_json_seguro(
            destino,
            dict,
            tipo_esperado=dict,
            respaldar_corrupto=True,
            usar_lock=True,
        )
        urls = dict(data.get("urls")) if (ok and isinstance(data, dict) and isinstance(data.get("urls"), dict)) else {}
        hashes = dict(data.get("hashes")) if (ok and isinstance(data, dict) and isinstance(data.get("hashes"), dict)) else {}
        # Compatibilidad retroactiva: incorporar hashes existentes de cache_estados_despacho.json sin pisar los nuevos
        legacy_path = ruta_legacy if ruta_legacy is not None else RUTA_CACHE_ESTADOS_DESPACHO
        if legacy_path and os.path.abspath(legacy_path) != os.path.abspath(destino) and os.path.isfile(legacy_path):
            leg_data, leg_ok = persistencia_json.leer_json_seguro(
                legacy_path,
                dict,
                tipo_esperado=dict,
                respaldar_corrupto=False,
                usar_lock=True,
            )
            leg_ent = leg_data.get("entradas") if (leg_ok and isinstance(leg_data, dict)) else None
            if isinstance(leg_ent, dict):
                for h_k, h_v in leg_ent.items():
                    if h_k not in hashes and isinstance(h_v, dict):
                        hashes[h_k] = h_v
        return {"urls": urls, "hashes": hashes}


def _actualizar_cache_url_portal(cambios_urls=None, cambios_hashes=None, ruta=None):
    """Lectura-merge-escritura atómica thread-safe en cache_url_portal.json (elimina lost-update entre hilos)."""
    if not cambios_urls and not cambios_hashes:
        return True
    destino = ruta or RUTA_CACHE_URL_PORTAL
    if not destino:
        return False
    import persistencia_json

    def _mutar(actual):
        base = actual if isinstance(actual, dict) else {}
        urls = dict(base.get("urls")) if isinstance(base.get("urls"), dict) else {}
        hashes = dict(base.get("hashes")) if isinstance(base.get("hashes"), dict) else {}
        for k, v in (cambios_urls or {}).items():
            if k and isinstance(v, dict):
                urls[str(k)] = dict(v)
        for k, v in (cambios_hashes or {}).items():
            if k and isinstance(v, dict):
                hashes[str(k)] = dict(v)
        if len(urls) > MAX_URLS_CACHE_PORTAL:
            orden_u = sorted(urls.items(), key=lambda par: float((par[1] or {}).get("ts") or 0.0))
            urls = dict(orden_u[-MAX_URLS_CACHE_PORTAL:])
        if len(hashes) > MAX_HASHES_CACHE_ESTADOS:
            hashes = dict(list(hashes.items())[-MAX_HASHES_CACHE_ESTADOS:])
        return {"version": 2, "urls": urls, "hashes": hashes}

    with _LOCK_CACHE_URL:
        return persistencia_json.actualizar_json_atomico(
            destino,
            _mutar,
            dict,
            tipo_esperado=dict,
            respaldar_corrupto=True,
            indent=None,
            ensure_ascii=False,
        )


def _ttl_url_sin_validador(tipo="pdf", fecha_publicacion="", hoy_iso=""):
    if tipo == "detalle":
        return TTL_URL_DETALLE_SIN_VALIDADOR_S
    f_pub = _validar_fecha_iso(fecha_publicacion or "")
    if f_pub:
        f_hoy = _validar_fecha_iso(hoy_iso or "") or calendario_judicial.hoy_bogota().isoformat()
        try:
            edad_dias = (date.fromisoformat(f_hoy) - date.fromisoformat(f_pub)).days
            if edad_dias > 7:
                return TTL_PDF_HISTORICO_SIN_VALIDADOR_S
        except ValueError:
            pass
    return TTL_PDF_RECIENTE_SIN_VALIDADOR_S


def _verificar_cache_url(
    url,
    entrada,
    *,
    opener=None,
    tipo="pdf",
    fecha_publicacion="",
    hoy_iso="",
    ahora=None,
    deadline_pared=None,
):
    """Evalúa una entrada de cache_url_portal.json:
    - Caché negativa (404 / ocr_omitido) con TTL corto -> ('skip_negativo', entrada)
    - Validadores HTTP (ETag / Last-Modified / Content-Length) -> revalidación HEAD
    - Sin validadores HTTP -> TTL corto (15-30 min) para detalle/recientes <=7d y TTL largo para históricos >7d
    Devuelve (accion, entrada_o_None) donde accion in ('hit', 'miss', 'skip_negativo', 'negativo_404').
    """
    if not isinstance(entrada, dict):
        return "miss", None
    now = float(time.time() if ahora is None else ahora)
    ts = float(entrada.get("ts") or 0.0)
    edad = max(0.0, now - ts)
    estado_ent = str(entrada.get("status") or "ok").strip().lower()

    if estado_ent == "404":
        return ("skip_negativo", entrada) if edad < TTL_NEGATIVO_404_S else ("miss", None)
    if estado_ent == "ocr_omitido":
        return ("skip_negativo", entrada) if edad < TTL_NEGATIVO_OCR_GRANDE_S else ("miss", None)

    etag = str(entrada.get("etag") or "").strip()
    lm = str(entrada.get("last_modified") or "").strip()
    cl = str(entrada.get("content_length") or "").strip()
    tiene_validadores = bool(etag or lm or cl)

    if tiene_validadores and opener is not None:
        try:
            head_info = _http_head_headers(opener, url, timeout=10.0, deadline_pared=deadline_pared)
            st_head = int(head_info.get("status") or 0)
            if st_head == 404:
                return "negativo_404", None
            if 200 <= st_head < 400:
                h_etag = head_info.get("etag") or ""
                h_lm = head_info.get("last_modified") or ""
                h_cl = head_info.get("content_length") or ""
                if etag and h_etag:
                    return ("hit", entrada) if h_etag == etag else ("miss", None)
                if lm and h_lm:
                    if cl and h_cl:
                        return ("hit", entrada) if (h_lm == lm and h_cl == cl) else ("miss", None)
                    return ("hit", entrada) if h_lm == lm else ("miss", None)
                if cl and h_cl:
                    return ("hit", entrada) if h_cl == cl else ("miss", None)
        except ErrorPresupuestoAgotado:
            raise
        except Exception:
            # Si HEAD no está soportado o falla puntualmente, caer a TTL conservador
            pass

    f_ref = fecha_publicacion or entrada.get("fecha_publicacion") or ""
    ttl = _ttl_url_sin_validador(tipo=tipo, fecha_publicacion=f_ref, hoy_iso=hoy_iso)
    if edad < ttl:
        return "hit", entrada
    return "miss", None


def _registrar_ocr_pendiente_bitacora(
    nombre_doc,
    motivo,
    paginas,
    max_paginas,
    max_segundos,
    *,
    enlace="",
    radicado="",
    ruta_bitacora=None,
):
    """Registra en la bitácora cuando se omite el OCR de un PDF por tamaño o tiempo agotado."""
    ctx = {
        "documento": str(nombre_doc or "").strip(),
        "motivo": str(motivo or "tamano").strip(),
        "paginas": int(paginas or 0),
        "max_paginas": int(max_paginas or 0),
        "max_segundos": int(max_segundos or 0),
    }
    if enlace:
        ctx["enlace"] = str(enlace).strip()
    if radicado:
        ctx["radicado"] = str(radicado).strip()
    msg = (
        f"OCR pendiente (omitido en ciclo) | doc={ctx['documento']} | motivo={ctx['motivo']} | "
        f"paginas={ctx['paginas']} | tope_paginas={ctx['max_paginas']} | tope_segundos={ctx['max_segundos']}"
    )
    try:
        bitacora_ejecucion.registrar(
            "WARN",
            "revisar_rama",
            msg,
            evento="ocr_pendiente",
            contexto=ctx,
            ruta=ruta_bitacora,
        )
    except Exception:
        pass
    return ctx


def _extraer_texto_pdf_bytes(raw_bytes):
    if not raw_bytes:
        return ""
    import ocr_pdf_rama
    return ocr_pdf_rama.leer_texto_pdf(
        raw_bytes,
        max_paginas_ocr=ocr_pdf_rama.MAX_PAGINAS_OCR_CICLO,
        max_segundos_ocr=ocr_pdf_rama.MAX_SEGUNDOS_OCR_CICLO,
        saltar_si_excede_paginas=True,
    )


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
        fecha_pub = _validar_fecha_iso(m_f.group(1)) if m_f else parsear_fecha_es(bloque_txt)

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


def _es_url_detalle_confinada(url_candidata, det_url_base):
    """Valida que la paginación de adjuntos permanezca confinada al detail.jsp de la publicación y nunca escape a /search."""
    u = str(url_candidata or "").strip()
    if not u or u.startswith(("#", "javascript:", "mailto:")):
        return False
    if re.search(r"/search(?:[/?#]|$)|SearchBarPortlet|SearchResultsPortlet", u, re.I):
        return False
    p_cand = urllib.parse.urlparse(u)
    p_base = urllib.parse.urlparse(str(det_url_base or "").strip())
    if p_cand.scheme not in ("http", "https"):
        return False
    if p_base.netloc and p_cand.netloc.lower() != p_base.netloc.lower():
        return False
    mismo_path = (p_cand.path or "/") == (p_base.path or "/")
    es_recurso_det = bool(re.search(r"detail\.jsp|p_p_lifecycle=2", u, re.I))
    if not mismo_path and not es_recurso_det:
        return False
    qs_base = urllib.parse.parse_qs(p_base.query)
    qs_cand = urllib.parse.parse_qs(p_cand.query)
    art_base = ""
    for k, vals in qs_base.items():
        if k.lower().endswith("articleid") and vals:
            art_base = str(vals[0]).strip()
            break
    if art_base:
        encontrado_art = False
        for k, vals in qs_cand.items():
            if k.lower().endswith("articleid") and vals:
                if str(vals[0]).strip() != art_base:
                    return False
                encontrado_art = True
        if not encontrado_art:
            return False
    return True


def _extraer_siguiente_url_detalle(html_pag, url_actual, det_url_base, pagina_actual, portlet_ns=""):
    """Extrae el enlace HTTP de la siguiente página de adjuntos dentro de detail.jsp (si existe paginación servidor)."""
    if not html_pag:
        return ""
    sig_pag = int(pagina_actual or 1) + 1
    sig_str = str(sig_pag)
    url_act_sin_frag = str(url_actual or "").split("#", 1)[0]
    ns_esc = re.escape(str(portlet_ns or ""))
    pat_param_sig = re.compile(
        rf"(?:[?&])(?:{ns_esc})?(?:cur|curDocs|curAdjuntos|page|pagina)={sig_pag}(?:&|$)",
        re.I,
    ) if ns_esc else re.compile(
        rf"(?:[?&])(?:cur|curDocs|curAdjuntos|page|pagina)={sig_pag}(?:&|$)",
        re.I,
    )
    pat_param_pag = re.compile(r"(?:[?&])[^=]*(?:cur|curDocs|curAdjuntos|page|pagina)=\d+", re.I)

    cand_next = ""
    cand_num = ""
    for m in re.finditer(r"<a\b([^>]*)>(.*?)</a>", html_pag, re.S | re.I):
        attrs, inner = m.group(1), m.group(2)
        m_href = re.search(r'\bhref\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', attrs, re.I)
        if not m_href:
            continue
        href_raw = unescape(m_href.group(1) if m_href.group(1) is not None else (m_href.group(2) or "")).strip()
        if not href_raw or href_raw.startswith(("#", "javascript:", "mailto:")):
            continue
        if re.search(r'\baria-disabled\s*=\s*["\']true["\']|\bclass\s*=\s*["\'][^"\']*\bdisabled\b', attrs, re.I):
            continue
        url_abs = urljoin(url_actual or det_url_base, href_raw).split("#", 1)[0]
        if not url_abs or url_abs == url_act_sin_frag:
            continue
        if not _es_url_detalle_confinada(url_abs, det_url_base):
            continue
        txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", unescape(inner))).strip()
        txt_norm = _norm(txt)
        es_next_attr = bool(
            re.search(r'\brel\s*=\s*["\']next["\']|\bclass\s*=\s*["\'][^"\']*\bnext\b', attrs, re.I)
            or txt_norm in ("siguiente", "next", ">", "»")
        )
        if es_next_attr and not cand_next:
            cand_next = url_abs
            continue
        if not cand_num and (pat_param_sig.search(url_abs) or (txt_norm == sig_str and pat_param_pag.search(url_abs))):
            cand_num = url_abs
    return cand_next or cand_num


def _paginar_adjuntos_detalle(
    opener,
    det_url,
    html_p1,
    docs_p1,
    *,
    portlet_ns="",
    max_paginas=MAX_PAGINAS_DETALLE,
    presupuesto_s=PRESUPUESTO_PAGINACION_DETALLE_S,
    deadline_pared=None,
    debe_detener=None,
    al_recolectar_pagina=None,
    reloj=time.monotonic,
):
    """Pagina páginas adicionales (2..max_paginas) de adjuntos dentro de detail.jsp con tope, dedup y presupuesto."""
    docs_acum = []
    vistos_docs = set()
    for item in docs_p1 or []:
        par = (str(item[0]), str(item[1]))
        if par not in vistos_docs:
            vistos_docs.add(par)
            docs_acum.append(par)

    res = {
        "docs": docs_acum,
        "paginas_leidas": 1,
        "truncado_tiempo": False,
        "truncado_limite": False,
        "cortado_repetida": False,
        "completa": True,
    }
    if len(docs_acum) < UMBRAL_PAGINA_LLENA_DETALLE:
        return res
    if callable(debe_detener) and debe_detener(docs_acum):
        res["completa"] = False
        return res

    max_pags_eff = max(1, int(max_paginas or MAX_PAGINAS_DETALLE))
    if max_pags_eff <= 1:
        return res

    ahora = reloj()
    limite_pub = ahora + max(0.0, float(presupuesto_s if presupuesto_s is not None else PRESUPUESTO_PAGINACION_DETALLE_S))
    limite_eff = min(limite_pub, deadline_pared) if deadline_pared is not None else limite_pub

    import adjuntos_actuaciones

    url_actual = str(det_url or "").split("#", 1)[0]
    html_actual = html_p1 or ""
    urls_visitadas = {url_actual}
    firmas_paginas = {tuple(docs_acum)}

    for pagina in range(2, max_pags_eff + 1):
        next_url = _extraer_siguiente_url_detalle(
            html_actual,
            url_actual,
            det_url,
            pagina - 1,
            portlet_ns=portlet_ns,
        )
        if not next_url or next_url in urls_visitadas:
            res["completa"] = True
            return res

        restante = limite_eff - reloj()
        if restante <= 0:
            res["truncado_tiempo"] = True
            res["completa"] = False
            return res

        try:
            raw_pag, _ = _obtener_bytes_y_headers(
                opener,
                next_url,
                timeout=min(TIMEOUT_FASE_PORTAL_S, max(0.05, restante)),
                reintentos=1,
                esperas_reintento=(),
                deadline_pared=limite_eff,
            )
            html_pag = raw_pag.decode("utf-8", "ignore")
        except ErrorPresupuestoAgotado:
            res["truncado_tiempo"] = True
            res["completa"] = False
            return res
        except Exception as exc:
            if _es_fallo_red_o_timeout(exc):
                res["truncado_tiempo"] = True
            res["completa"] = False
            return res

        urls_visitadas.add(next_url)
        res["paginas_leidas"] = pagina
        adj_pag = adjuntos_actuaciones.extraer_adjuntos_html(html_pag, next_url)
        docs_pag = [(a["enlace"], a["nombre"]) for a in adj_pag]
        firma_pag = tuple(docs_pag)
        nuevos = [par for par in docs_pag if par not in vistos_docs]

        if not docs_pag or firma_pag in firmas_paginas or not nuevos:
            res["cortado_repetida"] = bool(docs_pag)
            res["completa"] = True
            return res

        firmas_paginas.add(firma_pag)
        for par in nuevos:
            vistos_docs.add(par)
            docs_acum.append(par)

        if callable(al_recolectar_pagina):
            al_recolectar_pagina(nuevos, pagina)
        if callable(debe_detener) and debe_detener(nuevos):
            res["completa"] = False
            return res

        html_actual = html_pag
        url_actual = next_url

    if _extraer_siguiente_url_detalle(html_actual, url_actual, det_url, max_pags_eff, portlet_ns=portlet_ns):
        res["truncado_limite"] = True
        res["completa"] = False
    return res


_RE_RAD_23_NOMBRE = re.compile(
    r"(?<!\d)(\d{5}[\s\-._/]?\d{2}[\s\-._/]?\d{2}[\s\-._/]?\d{3}[\s\-._/]?(?:19|20)\d{2}[\s\-._/]?\d{5}[\s\-._/]?\d{2})(?!\d)"
)
_RE_RAD_21_SPOA_NOMBRE = re.compile(
    r"(?<!\d)(\d{5}[\s\-._/]?(?:60|61)[\s\-._/]?\d{5}[\s\-._/]?(?:19|20)\d{2}[\s\-._/]?\d{5})(?!\d)"
)
_RE_RAD_CORTO_NOMBRE = re.compile(
    r"(?<!\d)((?:19|20)\d{2})[\s\-._/](\d{3,6})(?!\d)"
)
_RE_RAD_9D_NOMBRE = re.compile(
    r"(?<!\d)((?:19|20)\d{2})(\d{5})(?!\d)"
)
_RE_RAD_INVERTIDO_NOMBRE = re.compile(
    r"(?<!\d)(\d{3,6})[\s\-._/]((?:19|20)\d{2})(?!\d)"
)


def _es_pdf_estado_publicacion(nombre_doc):
    """Indica si el adjunto es un PDF de estado general (ESTADO*.pdf)."""
    nombre = str(nombre_doc or "").strip()
    if not nombre.lower().endswith(".pdf"):
        return False
    if _es_doc_estado_general(nombre):
        return True
    norm_doc = _norm(nombre)
    return bool(re.search(r"(?<![a-z0-9])estados?(?![a-z0-9])|estados?[_\-\s]*\d+", norm_doc))


def _es_url_adjunto_confinada(url_adjunto, det_url_base):
    """Valida que un enlace de adjunto pertenezca al mismo host y nunca escape a /search ni a otra publicación."""
    u = str(url_adjunto or "").strip()
    if not u or u.startswith(("#", "javascript:", "mailto:")):
        return False
    if re.search(r"/search(?:[/?#]|$)|SearchBarPortlet|SearchResultsPortlet", u, re.I):
        return False
    p_cand = urllib.parse.urlparse(u)
    p_base = urllib.parse.urlparse(str(det_url_base or "").strip())
    if p_cand.scheme not in ("http", "https"):
        return False
    if p_base.netloc and p_cand.netloc.lower() != p_base.netloc.lower():
        return False
    if re.search(r"detail\.jsp", u, re.I) and not _es_url_detalle_confinada(u, det_url_base):
        return False
    return True


def _nombre_tiene_radicado_ajeno(nombre_doc, procesos_pendientes):
    """Devuelve True si nombre_doc ya identifica un radicado distinto a todos los procesos pendientes."""
    txt = str(nombre_doc or "").strip()
    if not txt:
        return False
    raices_21_pend = set()
    spoa_21_pend = set()
    cortos_pend = set()
    for proc in procesos_pendientes or []:
        rad = str((proc or {}).get("radicado") or "").strip()
        if not rad:
            continue
        if radicado_flexible.coincide(txt, rad, "") in ("completo", "corto"):
            return False
        info = radicado_flexible.analizar_radicado(rad)
        if not info:
            continue
        tipo = info.get("tipo")
        if tipo == "cunr_23":
            raices_21_pend.add(info["raiz_21"])
            cortos_pend.add((info["anio"], int(info["consecutivo"])))
        elif tipo == "spoa_21":
            spoa_21_pend.add(info["digitos"])
            cortos_pend.add((info["anio"], int(info["consecutivo"])))
        elif info.get("anio") and info.get("consecutivo") and str(info["consecutivo"]).isdigit():
            cortos_pend.add((str(info["anio"]), int(info["consecutivo"])))

    for m in _RE_RAD_23_NOMBRE.finditer(txt):
        dig = re.sub(r"\D", "", m.group(1))
        if len(dig) == 23 and dig[:21] not in raices_21_pend:
            return True
    for m in _RE_RAD_21_SPOA_NOMBRE.finditer(txt):
        dig = re.sub(r"\D", "", m.group(1))
        if len(dig) == 21 and dig not in spoa_21_pend:
            return True
    for m in _RE_RAD_CORTO_NOMBRE.finditer(txt):
        if (m.group(1), int(m.group(2))) not in cortos_pend:
            return True
    for m in _RE_RAD_9D_NOMBRE.finditer(txt):
        if (m.group(1), int(m.group(2))) not in cortos_pend:
            return True
    for m in _RE_RAD_INVERTIDO_NOMBRE.finditer(txt):
        if (m.group(2), int(m.group(1))) not in cortos_pend:
            return True
    return False


def _extraer_texto_nativo_pdf_rapido(raw_bytes, max_paginas=MAX_PAGINAS_FALLBACK_PDF_SUELTO, lector_pdf=None):
    """Extrae solo texto nativo de las primeras 1-2 páginas de un PDF, sin OCR pesado."""
    if not _es_pdf_valido_bytes(raw_bytes):
        return ""
    if callable(lector_pdf):
        try:
            return str(lector_pdf(raw_bytes) or "")
        except Exception:
            return ""
    import ocr_pdf_rama
    limite = max(1, int(max_paginas or MAX_PAGINAS_FALLBACK_PDF_SUELTO))
    mod = ocr_pdf_rama._importar_pymupdf()
    if mod is not None:
        doc = None
        try:
            doc = mod.open(stream=bytes(raw_bytes), filetype="pdf")
            if getattr(doc, "needs_pass", False) or getattr(doc, "is_encrypted", False):
                return ""
            partes = []
            for idx in range(min(len(doc), limite)):
                txt_p = (doc[idx].get_text("text") or "").strip()
                if txt_p:
                    partes.append(txt_p)
            return "\n\n".join(partes).strip()
        except Exception:
            return ""
        finally:
            if doc is not None:
                try:
                    doc.close()
                except Exception:
                    pass
    try:
        return str(
            ocr_pdf_rama.leer_texto_pdf(
                bytes(raw_bytes),
                max_paginas_ocr=0,
                habilitar_ocr=False,
            )
            or ""
        )
    except Exception:
        return ""


def _inspeccionar_pdfs_sueltos_sin_estado(
    opener,
    docs,
    procesos_pendientes,
    *,
    det_url,
    tj,
    es_despacho_exacto=True,
    tiene_suelta_tarjeta=True,
    hoy_eff="",
    cache_portal=None,
    lector_pdf=None,
    urls_descargadas=None,
    max_pdfs=MAX_PDFS_FALLBACK_SIN_ESTADO,
    presupuesto_s=PRESUPUESTO_FALLBACK_PDF_S,
    max_bytes=MAX_BYTES_FALLBACK_PDF_SUELTO,
    max_paginas=MAX_PAGINAS_FALLBACK_PDF_SUELTO,
    deadline_pared=None,
    reloj=time.monotonic,
):
    """Fallback acotado para PDFs sueltos sin radicado en el nombre cuando la publicación no tiene ESTADO*.pdf."""
    res = {
        "por_radicado": {},
        "posibles_por_radicado": {},
        "pdfs_inspeccionados": 0,
        "descargas_http": 0,
        "saltados_ajeno": 0,
        "saltados_tamano": 0,
        "saltados_confinamiento": 0,
        "cortado_limite": False,
        "cortado_tiempo": False,
        "cortado_temprano": False,
    }
    if not docs or not procesos_pendientes:
        return res
    if any(_es_pdf_estado_publicacion(n_doc) for _, n_doc in docs):
        return res

    pendientes = {
        str(p.get("radicado") or "").strip(): p
        for p in procesos_pendientes
        if isinstance(p, dict) and str(p.get("radicado") or "").strip()
    }
    if not pendientes:
        return res

    max_pdfs_eff = max(0, int(max_pdfs if max_pdfs is not None else MAX_PDFS_FALLBACK_SIN_ESTADO))
    if max_pdfs_eff <= 0:
        return res

    max_bytes_eff = max(0, int(max_bytes if max_bytes is not None else MAX_BYTES_FALLBACK_PDF_SUELTO))
    ahora = reloj()
    limite_pub = ahora + max(0.0, float(presupuesto_s if presupuesto_s is not None else PRESUPUESTO_FALLBACK_PDF_S))
    vistos_urls = urls_descargadas if isinstance(urls_descargadas, set) else set()
    urls_locales = set()

    for href_abs, nombre_doc in docs:
        if not pendientes:
            res["cortado_temprano"] = True
            break
        nombre_s = str(nombre_doc or "").strip()
        if not nombre_s.lower().endswith(".pdf"):
            continue
        if _es_pdf_estado_publicacion(nombre_s):
            continue
        if not _es_url_adjunto_confinada(href_abs, det_url):
            res["saltados_confinamiento"] += 1
            continue

        url_norm = _normalizar_enlace_item(href_abs) or str(href_abs or "").strip()
        if not url_norm or url_norm in urls_locales or url_norm in vistos_urls:
            continue

        if _nombre_tiene_radicado_ajeno(nombre_s, list(pendientes.values())):
            res["saltados_ajeno"] += 1
            continue

        if res["pdfs_inspeccionados"] >= max_pdfs_eff:
            res["cortado_limite"] = True
            break

        restante_pub = limite_pub - reloj()
        restante_pared = (float(deadline_pared) - time.time()) if deadline_pared is not None else restante_pub
        restante = min(restante_pub, restante_pared)
        if restante <= 0:
            res["cortado_tiempo"] = True
            break

        urls_locales.add(url_norm)
        vistos_urls.add(url_norm)

        raw_pdf = None
        if isinstance(cache_portal, dict):
            with _LOCK_CACHE_PORTAL:
                raw_pdf = (cache_portal.get("pdfs_bytes") or {}).get(href_abs)
        if raw_pdf is None:
            try:
                raw_pdf, _ = _obtener_bytes_y_headers(
                    opener,
                    href_abs,
                    timeout=min(TIMEOUT_FASE_PORTAL_S, max(0.05, restante)),
                    reintentos=0,
                    esperas_reintento=(),
                    deadline_pared=deadline_pared,
                    max_bytes=max_bytes_eff or MAX_BYTES_FALLBACK_PDF_SUELTO,
                )
                res["descargas_http"] += 1
            except ErrorPresupuestoAgotado:
                res["cortado_tiempo"] = True
                break
            except Exception as exc:
                if "max_bytes" in str(exc).lower() or "tamaño" in str(exc).lower() or "tamano" in str(exc).lower():
                    res["saltados_tamano"] += 1
                continue
            if raw_pdf and _es_pdf_valido_bytes(raw_pdf) and isinstance(cache_portal, dict):
                if not max_bytes_eff or len(raw_pdf) <= max_bytes_eff:
                    with _LOCK_CACHE_PORTAL:
                        cache_portal.setdefault("pdfs_bytes", {})[href_abs] = raw_pdf

        if not raw_pdf:
            continue
        if max_bytes_eff and len(raw_pdf) > max_bytes_eff:
            res["saltados_tamano"] += 1
            continue
        if not _es_pdf_valido_bytes(raw_pdf):
            continue

        res["pdfs_inspeccionados"] += 1
        txt_pdf = _extraer_texto_nativo_pdf_rapido(
            raw_pdf,
            max_paginas=max_paginas,
            lector_pdf=lector_pdf,
        )
        if not txt_pdf.strip():
            continue

        for rad_g, p_g in list(pendientes.items()):
            conf_d, pos_d = _coincide_doc_con_proceso(
                p_g,
                nombre_doc=nombre_s,
                href_abs=href_abs,
                tj=tj,
                txt_pdf=txt_pdf,
                es_despacho_exacto=es_despacho_exacto,
                tiene_suelta_tarjeta=tiene_suelta_tarjeta,
                hoy_eff=hoy_eff,
            )
            if conf_d:
                res["por_radicado"][rad_g] = _fusionar_items(res["por_radicado"].get(rad_g, []), [conf_d])
                pendientes.pop(rad_g, None)
            elif pos_d:
                res["posibles_por_radicado"][rad_g] = _fusionar_items(res["posibles_por_radicado"].get(rad_g, []), [pos_d])

        if not pendientes:
            res["cortado_temprano"] = True
            break

    return res


def resolver_filtros_inicio(proc, url_inicio, cache_portal, opener, deadline_pared=None):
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

    with _LOCK_CACHE_PORTAL:
        if cache_portal.get("inicio_no_soportado"):
            return {"soportado": False}
        if cache_portal.get("portal_caido"):
            return {"soportado": True, "portal_caido": True, "error": cache_portal["portal_caido"]}
        html_cat = cache_portal.get("inicio_html")
    if html_cat is None:
        t_cat = _timeout_restante_portal(TIMEOUT_FASE_PORTAL_S, deadline_pared)
        if t_cat <= 0:
            return {
                "soportado": True,
                "presupuesto_agotado": True,
                "portal_caido": False,
                "error": MSG_PRESUPUESTO_AGOTADO,
            }
        try:
            html_cat = _http_get_bytes(
                opener,
                url_inicio,
                timeout=t_cat,
                reintentos=MAX_REINTENTOS_FASE_PORTAL,
                esperas_reintento=ESPERAS_REINTENTO_FASE_S,
                deadline_pared=deadline_pared,
            ).decode("utf-8", "ignore")
        except ErrorPresupuestoAgotado:
            return {
                "soportado": True,
                "presupuesto_agotado": True,
                "portal_caido": False,
                "error": MSG_PRESUPUESTO_AGOTADO,
            }
        except Exception as exc:
            es_caido = _es_fallo_red_o_timeout(exc)
            err_msg = f"{MSG_PORTAL_CAIDO} ({exc})" if es_caido else f"Error cargando catálogo de despachos: {exc}"
            if es_caido:
                with _LOCK_CACHE_PORTAL:
                    cache_portal["portal_caido"] = err_msg
                    cache_portal["inicio_error_global"] = err_msg
            return {"soportado": True, "portal_caido": es_caido, "presupuesto_agotado": False, "error": err_msg}
        with _LOCK_CACHE_PORTAL:
            if cache_portal.get("inicio_html") is None:
                cache_portal["inicio_html"] = html_cat
            else:
                html_cat = cache_portal["inicio_html"]

    if "PublicacionesEfectosProcesalesPortletV2" not in html_cat:
        with _LOCK_CACHE_PORTAL:
            cache_portal["inicio_no_soportado"] = True
        return {"soportado": False}

    with _LOCK_CACHE_PORTAL:
        if cache_portal.get("catalogo_despachos") is None:
            cat = []
            for m in re.finditer(r"<option[^>]*value=[\"']\s*(\d{12})\s*[\"'][^>]*>([^<]+)</option>", html_cat, re.I):
                cat.append((m.group(1).strip(), _norm(unescape(m.group(2)))))
            cache_portal["catalogo_despachos"] = cat
        catalogo_despachos = list(cache_portal["catalogo_despachos"])

    desp_txt = _norm((proc or {}).get("despacho") or (proc or {}).get("juzgado") or "")
    quiere_muni = "municipal" in desp_txt
    quiere_circ = "circuito" in desp_txt
    quiere_admin = "administrativ" in desp_txt
    candidatos = []
    for cod12, lbl in catalogo_despachos:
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


def consultar_corto_portal_acotado(
    proc,
    desde,
    url_inicio,
    cache_portal,
    deadline_pared=None,
    ruta_cache_url=None,
    ruta_cache=None,
    consulta_profunda=False,
):
    """Wrapper de compatibilidad que delega al motor único por despacho (con caché URL, prioridad 1C y ventana 2C)."""
    if not url_inicio:
        return {"soportado": False}
    rad = str((proc or {}).get("radicado") or "").strip()
    nombre_proc = str((proc or {}).get("nombre") or "").strip()
    proc_lbl = nombre_proc or rad or "proceso"
    inicio_ts = _ts_bitacora()
    t0_mono = time.monotonic()
    tope_local = time.time() + _presupuesto_proceso_s()
    deadline_eff = min(float(deadline_pared), tope_local) if deadline_pared is not None else tope_local

    proc_eff = dict(proc or {})
    proc_eff["activo"] = True
    if desde:
        proc_eff["desde"] = desde

    rev = revisar_estados_por_despacho(
        [proc_eff],
        url_inicio=url_inicio,
        cache_portal=cache_portal,
        ruta_cache=ruta_cache,
        ruta_cache_url=ruta_cache_url,
        deadline_pared=deadline_eff,
        consulta_profunda=consulta_profunda,
        desde_override=desde or "",
    )
    if not rev.get("soportado"):
        if rev.get("portal_caido") or rev.get("presupuesto_agotado") or rev.get("waf_o_html_invalido"):
            err_msg = rev.get("error") or (MSG_PRESUPUESTO_AGOTADO if rev.get("presupuesto_agotado") else MSG_PORTAL_CAIDO)
            registrar_consulta_bitacora(
                proc_lbl,
                "corto",
                inicio_ts,
                _ts_bitacora(),
                time.monotonic() - t0_mono,
                "presupuesto_agotado" if rev.get("presupuesto_agotado") else ("timeout" if rev.get("portal_caido") else f"error: {err_msg[:140]}"),
                radicado=rad,
                nivel="WARN" if rev.get("presupuesto_agotado") else "ERROR",
            )
            return {
                "soportado": not bool(rev.get("waf_o_html_invalido")),
                "ok": False,
                "portal_caido": bool(rev.get("portal_caido")),
                "presupuesto_agotado": bool(rev.get("presupuesto_agotado")),
                "waf_o_html_invalido": bool(rev.get("waf_o_html_invalido")),
                "causa_parcial": rev.get("causa_parcial") or "",
                "error": err_msg,
            }
        return {"soportado": False}

    confirmados = list((rev.get("por_radicado") or {}).get(rad) or [])
    posibles = list((rev.get("posibles_por_radicado") or {}).get(rad) or [])
    motivos = list((rev.get("errores_por_radicado") or {}).get(rad) or [])
    ocr_pend = list((rev.get("pdfs_ocr_pendientes_por_radicado") or {}).get(rad) or [])
    truncado = bool(rev.get("truncado") or motivos)
    met = rev.get("metricas_despacho") or {}
    res_bit = (
        "truncada"
        if truncado
        else ("ok_con_resultados" if confirmados else ("posible_coincidencia" if posibles else "ok_sin_resultados"))
    )
    registrar_consulta_bitacora(
        proc_lbl,
        "corto",
        inicio_ts,
        _ts_bitacora(),
        time.monotonic() - t0_mono,
        res_bit,
        radicado=rad,
        nivel="WARN" if truncado else "INFO",
    )
    return {
        "soportado": True,
        "ok": True,
        "confirmados": confirmados,
        "posibles": posibles,
        "publicaciones_despacho_total": int(met.get("publicaciones_despacho_total") or 0),
        "publicaciones_revisadas": int(met.get("publicaciones_revisadas") or 0),
        "docs_revisados": int(met.get("docs_revisados") or 0),
        "pdfs_estado_leidos": int(met.get("pdfs_estado_leidos") or 0),
        "pdfs_ocr_aplicados": int(met.get("pdfs_ocr_aplicados") or 0),
        "pdfs_ocr_pendientes": ocr_pend,
        "pdfs_escaneados_sin_texto": int(met.get("pdfs_escaneados_sin_texto") or 0),
        "errores_lectura_pdf": int(met.get("errores_lectura_pdf") or 0),
        "paginas": int(met.get("paginas") or 0),
        "corte_fecha_seguro": bool(met.get("corte_fecha_seguro")),
        "truncado": truncado,
        "motivo_truncado": "; ".join(motivos),
        "presupuesto_agotado": bool(rev.get("presupuesto_agotado")),
        "portal_caido": bool(rev.get("portal_caido")),
        "causa_parcial": (rev.get("causa_parcial_por_radicado") or {}).get(rad) or rev.get("causa_parcial") or "",
    }

_STOP_TOKENS_DESPACHO = {
    "juzgado", "tribunal", "sala", "seccion", "subseccion", "corte", "consejo",
    "despacho", "secretaria", "distrito", "judicial", "circuito", "municipal",
    "pequenas", "causas", "competencia", "multiple", "oralidad", "sistema",
    "escritural", "transitorio", "permanente", "adjunto", "del", "los", "las",
    "para", "con", "por", "ante", "estado", "republica", "colombia", "rama",
    "poder", "publico",
} | set(_ORDINAL_DESPACHO.keys()) | ESPECIALIDADES_CONOCIDAS


def ventana_ultimos_dias_habiles(hoy_iso="", dias_habiles=DIAS_HABILES_ESTADOS_DESPACHO, incluir_vacancia=True):
    """Devuelve (desde_iso, hasta_iso) para cubrir los últimos N días hábiles judiciales reales."""
    base_iso = _validar_fecha_iso(hoy_iso) or calendario_judicial.hoy_bogota().isoformat()
    n = max(1, int(dias_habiles or DIAS_HABILES_ESTADOS_DESPACHO))
    desde_dt = calendario_judicial.sumar_dias_habiles(base_iso, -n, incluir_vacancia=incluir_vacancia)
    return desde_dt.isoformat(), base_iso


def _es_linea_corte_encabezado(ln):
    norm_ln = _norm(ln)
    if not norm_ln:
        return True
    if re.search(r"\b(?:estado|se\s+fija|desfijado|constancia\s+secretarial)\b", norm_ln):
        return True
    if re.search(r"\b(?:radicado|rad|demandante|demandado|proceso|fecha\s+auto|actuacion)\b", norm_ln):
        return True
    if re.search(r"(?<!\d)(?:\d{3,6}\s*[-/]\s*(?:19|20)\d{2}|(?:19|20)\d{2}\s*[-/]\s*\d{3,6})(?!\d)", norm_ln):
        return True
    return False


def extraer_encabezado_despacho_estado(texto_pdf):
    """Extrae el despacho del encabezado del PDF usando el lector existente y subtítulos inmediatos."""
    import descargar_rama

    base = descargar_rama.extraer_encabezado_despacho(texto_pdf)
    if not base:
        return ""
    lineas = [re.sub(r"\s+", " ", ln).strip() for ln in (texto_pdf or "").splitlines() if ln.strip()]
    idx_match = -1
    for i, ln in enumerate(lineas[:15]):
        if re.search(r"\b(?:juzgado|tribunal|corte|consejo|despacho)\b", _norm(ln)):
            idx_match = i
            break
    if idx_match < 0:
        return base
    partes = [base]
    norm_acum = _norm(base)
    for extra_ln in lineas[idx_match + 1: idx_match + 3]:
        if _es_linea_corte_encabezado(extra_ln):
            break
        norm_extra = _norm(extra_ln)
        if re.search(r"\b(?:juzgado|tribunal|corte|consejo)\b", norm_extra):
            break
        if norm_extra and norm_extra not in norm_acum:
            partes.append(extra_ln.strip(" -–—:"))
            norm_acum += " " + norm_extra
    return " ".join(p for p in partes if p).strip()


def _tokens_distintivos_despacho(desp_norm):
    out = set()
    for tok in re.findall(r"[a-z]{3,}", desp_norm or ""):
        if tok not in _STOP_TOKENS_DESPACHO:
            out.add(tok)
    return out


def _coincide_despacho_encabezado_estado(encabezado_txt, proc):
    """Verifica coincidencia exacta entre el despacho del encabezado del estado y el proceso."""
    enc_norm = _norm(encabezado_txt)
    if not enc_norm:
        return False
    enc_dig = re.sub(r"\D", "", enc_norm)
    perfil = perfil_despacho(proc)
    if _tiene_conflicto_despacho(enc_norm, enc_dig, perfil):
        return False
    cod12 = perfil.get("cod12") or ""
    if cod12 and cod12 in enc_dig:
        return True

    desp_proc_norm = _norm((proc or {}).get("despacho") or (proc or {}).get("juzgado") or "")
    num_proc = perfil.get("num_juzgado")
    num_enc = extraer_numero_despacho(enc_norm)
    if num_proc is not None:
        if num_enc != num_proc:
            return False
    elif num_enc is not None:
        return False

    esps = perfil.get("especialidades") or set()
    if esps and not any(re.search(rf"\b{re.escape(e)}\b", enc_norm) for e in esps):
        return False

    jerarquias = set(perfil.get("jerarquias") or set())
    if not jerarquias and len(cod12) == 12:
        if cod12[5:7] in ("40", "41"):
            jerarquias.add("municipal")
        elif cod12[5:7] == "31":
            jerarquias.add("circuito")

    if "municipal" in jerarquias:
        if "circuito" in enc_norm or not ("municipal" in enc_norm or "pequenas causas" in enc_norm):
            return False
    if "circuito" in jerarquias:
        if "municipal" in enc_norm or "pequenas causas" in enc_norm:
            return False
        if (esps & {"civil", "penal", "promiscuo"}) and ("circuito" in desp_proc_norm or not desp_proc_norm):
            if "circuito" not in enc_norm:
                return False

    corps_colegiadas = {
        c for c in (perfil.get("corporaciones") or set())
        if not c.startswith("juzgado") and not c.startswith("fiscalia")
    }
    ciudades = perfil.get("ciudades") or set()
    deptos = perfil.get("deptos") or set()
    if corps_colegiadas:
        if not any(re.search(rf"\b{re.escape(c)}\b", enc_norm) for c in corps_colegiadas):
            return False
        if ciudades and any(re.search(rf"\b{re.escape(c)}\b", desp_proc_norm) for c in ciudades):
            if not any(re.search(rf"\b{re.escape(c)}\b", enc_norm) for c in ciudades):
                return False
        return True
    if not re.search(r"\b(?:juzgado|despacho)\b", enc_norm):
        return False
    if ciudades:
        return any(re.search(rf"\b{re.escape(c)}\b", enc_norm) for c in ciudades)
    if deptos:
        return any(re.search(rf"\b{re.escape(d)}\b", enc_norm) for d in deptos)
    distintivos = _tokens_distintivos_despacho(desp_proc_norm)
    return bool(distintivos) and all(re.search(rf"\b{re.escape(t)}\b", enc_norm) for t in distintivos)


def _extraer_radicados_linea_estado(linea):
    """Extrae radicados cortos normalizados (AAAA-NNNNN) de una fila de tabla de estado."""
    limpia = re.sub(
        r"\b(?:ESTADO|AUTO|ACTA|ACUERDO|DECRETO|RESOLUCION)\s*(?:N[°ºo.]*\s*)?\d{1,6}\s*[-/]\s*(?:19|20)\d{2}\b",
        " ",
        linea or "",
        flags=re.I,
    )
    hallados = []
    vistos = set()

    for m23 in re.finditer(r"(?<!\d)(?:\d[\s\-._]?){22}\d(?!\d)", limpia):
        d23 = re.sub(r"\D", "", m23.group(0))
        if len(d23) == 23 and d23[12:16].isdigit() and 1990 <= int(d23[12:16]) <= 2035:
            corto = f"{d23[12:16]}-{d23[16:21]}"
            if corto not in vistos:
                vistos.add(corto)
                hallados.append({"corto": corto, "rad_raw": m23.group(0).strip(), "rad23": d23})

    for m21 in re.finditer(r"(?<!\d)(?:\d[\s\-._]?){20}\d(?!\d)", limpia):
        d21 = re.sub(r"\D", "", m21.group(0))
        if len(d21) == 21 and d21[5:7] in ("60", "61") and d21[12:16].isdigit() and 1990 <= int(d21[12:16]) <= 2035:
            corto = f"{d21[12:16]}-{d21[16:21]}"
            if corto not in vistos:
                vistos.add(corto)
                hallados.append({"corto": corto, "rad_raw": m21.group(0).strip(), "rad23": ""})

    if hallados:
        return hallados

    # Formato típico de estado judicial: NNNN-AAAA o NNNNN-AAAA
    for m_inv in re.finditer(
        r"(?<!\d)(?<![/-])(\d{3,6})\s*(?:[-/_]|\s+DE\s+)\s*(199\d|20[0-3]\d)(?:\s*[-/]\s*\d{2})?(?!\d)",
        limpia,
        re.I,
    ):
        cons_str, anio = m_inv.group(1), m_inv.group(2)
        cons_n = int(cons_str)
        ancho = 6 if (len(cons_str) == 6 and cons_n >= 100000) else 5
        corto = f"{anio}-{cons_n:0{ancho}d}"
        if corto not in vistos:
            vistos.add(corto)
            hallados.append({"corto": corto, "rad_raw": m_inv.group(0).strip(), "rad23": ""})

    # Formato AAAA-NNNNN / AAAA-NNNN (excluyendo fechas ISO AAAA-MM-DD)
    for m_dir in re.finditer(
        r"(?<!\d)(199\d|20[0-3]\d)\s*[-/_]\s*(\d{3,6})(?:\s*[-/]\s*(\d{2}))?(?![-/\d])",
        limpia,
    ):
        anio, cons_str = m_dir.group(1), m_dir.group(2)
        cons_n = int(cons_str)
        ancho = 6 if (len(cons_str) == 6 and cons_n >= 100000) else 5
        corto = f"{anio}-{cons_n:0{ancho}d}"
        if corto not in vistos:
            vistos.add(corto)
            hallados.append({"corto": corto, "rad_raw": m_dir.group(0).strip(), "rad23": ""})

    # Consecutivo corto sin ceros a la izquierda en primera columna (ej. "15-2026 | VERBAL...")
    if not hallados:
        m_col = re.match(r"^\s*(?:\d{1,3}\s*[|\t]\s*)?0*(\d{1,2})\s*[-/]\s*(199\d|20[0-3]\d)(?![-/\d])\b", limpia)
        if m_col and int(m_col.group(1)) > 0:
            corto = f"{m_col.group(2)}-{int(m_col.group(1)):05d}"
            hallados.append({"corto": corto, "rad_raw": f"{m_col.group(1)}-{m_col.group(2)}", "rad23": ""})

    return hallados


def extraer_filas_estado_pdf(texto_pdf):
    """Extrae las filas de un estado PDF indexadas por radicado corto normalizado."""
    if not texto_pdf:
        return []
    cuerpo = re.split(r"\b(?:SE\s+FIJA|DESFIJADO)\b[\s\S]{0,160}?\bHOY\b", texto_pdf, maxsplit=1, flags=re.I)[0]
    lineas = [re.sub(r"\s+", " ", ln).strip() for ln in cuerpo.splitlines() if ln.strip()]

    bloques = []
    actual = None
    en_encabezado = True
    for ln in lineas:
        norm_ln = _norm(ln)
        if re.match(r"^(?:se\s+fija|desfijado|constancia\s+secretarial)\b", norm_ln):
            break
        rads_ln = _extraer_radicados_linea_estado(ln)
        if en_encabezado and not rads_ln:
            continue
        if rads_ln:
            en_encabezado = False
            if actual is not None:
                bloques.append(actual)
            actual = {"rads": rads_ln, "lineas": [ln]}
        elif actual is not None and len(actual["lineas"]) < 6:
            actual["lineas"].append(ln)
    if actual is not None:
        bloques.append(actual)

    filas = []
    vistas = set()
    for blq in bloques:
        texto_fila = " ".join(blq["lineas"])
        for info_r in blq["rads"]:
            corto = info_r["corto"]
            fecha_auto = _extraer_fecha_auto_fila(texto_fila, corto)
            clave = (corto, info_r["rad23"], fecha_auto)
            if clave in vistas:
                continue
            vistas.add(clave)
            filas.append({
                "corto": corto,
                "rad_raw": info_r["rad_raw"],
                "rad23": info_r["rad23"],
                "fecha_auto": fecha_auto,
            })
    return filas


def parsear_texto_estado_despacho(texto_pdf, nombre_doc=""):
    """Extrae despacho del encabezado, fecha del pie ('SE FIJA... HOY'), número de estado y filas."""
    txt = texto_pdf or ""
    encabezado = extraer_encabezado_despacho_estado(txt)
    meta = extraer_metadatos_estado_pdf(txt, rad="", nombre_doc=nombre_doc)
    filas = extraer_filas_estado_pdf(txt)
    return {
        "encabezado_despacho": encabezado,
        "fecha_publicacion": meta["fecha_iso"],
        "fecha_publicacion_conocida": bool(meta["fecha_iso"]),
        "numero_estado": meta["numero_estado"],
        "filas": filas,
    }


def _cargar_cache_estados_hash(ruta=None):
    destino = ruta or RUTA_CACHE_ESTADOS_DESPACHO
    if not destino:
        return {}
    import persistencia_json
    data, ok = persistencia_json.leer_json_seguro(
        destino,
        dict,
        tipo_esperado=dict,
        respaldar_corrupto=True,
        usar_lock=True,
    )
    if not ok:
        try:
            import bitacora_ejecucion
            bitacora_ejecucion.registrar(
                "WARN",
                "revisar_rama",
                f"Cache de estados inválido o corrupto: {destino}",
                evento="cache_estados_corrupto",
            )
        except Exception:
            pass
        return {}
    entradas = data.get("entradas") if isinstance(data, dict) else None
    return dict(entradas) if isinstance(entradas, dict) else {}


def _guardar_cache_estados_hash(entradas, ruta=None):
    destino = ruta or RUTA_CACHE_ESTADOS_DESPACHO
    if not destino:
        return
    import persistencia_json
    recortadas = dict(list((entradas or {}).items())[-MAX_HASHES_CACHE_ESTADOS:])
    persistencia_json.escribir_json_atomico(
        destino,
        {"entradas": recortadas},
        usar_lock=True,
        indent=None,
        ensure_ascii=False,
        prefix=".cache_estados_",
    )


def _actualizar_cache_estados_hash(digest, parsed, ruta=None):
    destino = ruta or RUTA_CACHE_ESTADOS_DESPACHO
    if not destino:
        return False
    import persistencia_json

    def _mutar(data):
        entradas = data.get("entradas") if isinstance(data, dict) else None
        mapa = dict(entradas) if isinstance(entradas, dict) else {}
        mapa[digest] = parsed
        recortadas = dict(list(mapa.items())[-MAX_HASHES_CACHE_ESTADOS:])
        return {"entradas": recortadas}

    return persistencia_json.actualizar_json_atomico(
        destino,
        _mutar,
        dict,
        tipo_esperado=dict,
        respaldar_corrupto=True,
        indent=None,
        ensure_ascii=False,
    )


def guardar_estado_pdf_cacheado(
    origen_pdf,
    texto_pdf,
    nombre_doc="",
    ruta_cache=None,
    url="",
    fecha_publicacion="",
):
    """Persiste en el caché de estados por SHA-256 el resultado ya extraído (ocr_pendiente=False)."""
    if not origen_pdf:
        return None
    es_bytes = isinstance(origen_pdf, (bytes, bytearray))
    payload_hash = bytes(origen_pdf) if es_bytes else str(origen_pdf).encode("utf-8")
    digest = hashlib.sha256(payload_hash).hexdigest()
    txt = str(texto_pdf or "")
    parsed = parsear_texto_estado_despacho(txt, nombre_doc=nombre_doc)
    parsed["sha256"] = digest
    parsed["ocr_pendiente"] = False
    parsed["texto"] = txt
    url_req = str(url or "").strip()
    if url_req:
        parsed["url_estado"] = url_req
    fecha_req = _validar_fecha_iso(fecha_publicacion) if fecha_publicacion else ""
    if fecha_req and not parsed.get("fecha_publicacion"):
        parsed["fecha_publicacion"] = fecha_req
        parsed["fecha_publicacion_conocida"] = True
    with _LOCK_CACHE_PORTAL:
        _actualizar_cache_estados_hash(digest, parsed, ruta=ruta_cache)
    return parsed


def leer_estado_pdf_cacheado(
    origen_pdf,
    nombre_doc="",
    ruta_cache=None,
    lector_pdf=None,
    url="",
    fecha_publicacion="",
):
    """Cachea estados por hash SHA-256 para no releer el PDF en ciclos posteriores."""
    if not origen_pdf:
        return {
            "sha256": "",
            "encabezado_despacho": "",
            "fecha_publicacion": "",
            "fecha_publicacion_conocida": False,
            "numero_estado": _extraer_numero_estado("", nombre_doc=nombre_doc),
            "filas": [],
        }, False

    es_bytes = isinstance(origen_pdf, (bytes, bytearray))
    payload_hash = bytes(origen_pdf) if es_bytes else str(origen_pdf).encode("utf-8")
    digest = hashlib.sha256(payload_hash).hexdigest()
    fecha_req = _validar_fecha_iso(fecha_publicacion) if fecha_publicacion else ""
    url_req = str(url or "").strip()

    with _LOCK_CACHE_PORTAL:
        entradas = _cargar_cache_estados_hash(ruta=ruta_cache)
        existente = entradas.get(digest)
    cache_valido = (
        isinstance(existente, dict)
        and "filas" in existente
        and not existente.get("ocr_pendiente")
        and not existente.get("error_lectura")
        and not existente.get("truncado")
        and (not existente.get("sha256") or existente.get("sha256") == digest)
        and (not fecha_req or not existente.get("fecha_publicacion") or existente.get("fecha_publicacion") == fecha_req)
        and (not url_req or not existente.get("url_estado") or existente.get("url_estado") == url_req)
    )
    if cache_valido:
        copia = dict(existente)
        if not copia.get("numero_estado") and nombre_doc:
            copia["numero_estado"] = _extraer_numero_estado("", nombre_doc=nombre_doc)
        return copia, True

    ocr_pendiente_doc = False
    ocr_omitido_motivo = ""
    error_lectura_doc = False
    error_detalle = ""
    truncado_doc = False
    texto_pdf = ""
    if es_bytes:
        raw_bytes_check = bytes(origen_pdf)
        if not raw_bytes_check or not raw_bytes_check[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"%PDF-"):
            error_lectura_doc = True
            error_detalle = "pdf_invalido"
            texto_pdf = ""
        else:
            try:
                if lector_pdf is not None:
                    res_lectura = lector_pdf(raw_bytes_check)
                    if isinstance(res_lectura, dict):
                        texto_pdf = res_lectura.get("texto", "")
                        ocr_pendiente_doc = bool(res_lectura.get("ocr_pendiente"))
                        ocr_omitido_motivo = str(res_lectura.get("ocr_omitido_motivo") or "")
                        truncado_doc = bool(res_lectura.get("truncado"))
                        if res_lectura.get("metodo") in ("invalido", "cifrado"):
                            error_lectura_doc = True
                            error_detalle = str(res_lectura.get("metodo"))
                            texto_pdf = ""
                        elif res_lectura.get("error") or res_lectura.get("error_lectura"):
                            error_lectura_doc = True
                            error_detalle = str(res_lectura.get("error") or res_lectura.get("error_lectura"))
                    else:
                        texto_pdf = str(res_lectura or "")
                else:
                    import ocr_pdf_rama
                    info_pdf = ocr_pdf_rama.extraer_texto_pdf(
                        raw_bytes_check,
                        max_paginas_ocr=ocr_pdf_rama.MAX_PAGINAS_OCR_CICLO,
                        max_segundos_ocr=ocr_pdf_rama.MAX_SEGUNDOS_OCR_CICLO,
                        saltar_si_excede_paginas=True,
                    )
                    texto_pdf = info_pdf.get("texto") or ""
                    truncado_doc = bool(info_pdf.get("truncado"))
                    if info_pdf.get("metodo") in ("invalido", "cifrado"):
                        error_lectura_doc = True
                        error_detalle = str(info_pdf.get("metodo"))
                        texto_pdf = ""
                    elif info_pdf.get("error"):
                        error_lectura_doc = True
                        error_detalle = str(info_pdf.get("error"))
                    if info_pdf.get("ocr_pendiente"):
                        ocr_pendiente_doc = True
                        ocr_omitido_motivo = str(info_pdf.get("ocr_omitido_motivo") or "tamano")
                        _registrar_ocr_pendiente_bitacora(
                            nombre_doc,
                            ocr_omitido_motivo,
                            int(info_pdf.get("paginas") or 0),
                            ocr_pdf_rama.MAX_PAGINAS_OCR_CICLO,
                            ocr_pdf_rama.MAX_SEGUNDOS_OCR_CICLO,
                        )
            except Exception as exc:
                error_lectura_doc = True
                error_detalle = f"{type(exc).__name__}: {exc}"
                texto_pdf = ""
                try:
                    import bitacora_ejecucion
                    bitacora_ejecucion.registrar(
                        "ERROR",
                        "revisar_rama",
                        error_detalle,
                        evento="error_lectura_estado_cache",
                        contexto={"sha256": digest},
                    )
                except Exception:
                    pass
    else:
        texto_pdf = str(origen_pdf)

    parsed = parsear_texto_estado_despacho(texto_pdf, nombre_doc=nombre_doc)
    parsed["sha256"] = digest
    if url_req:
        parsed["url_estado"] = url_req
    if fecha_req and not parsed.get("fecha_publicacion"):
        parsed["fecha_publicacion"] = fecha_req
        parsed["fecha_publicacion_conocida"] = True
    if ocr_pendiente_doc:
        parsed["ocr_pendiente"] = True
        parsed["ocr_omitido_motivo"] = ocr_omitido_motivo or "tamano"
    elif error_lectura_doc:
        parsed["error_lectura"] = True
        parsed["error_detalle"] = error_detalle
    elif truncado_doc:
        parsed["truncado"] = True
    elif len((texto_pdf or "").strip()) >= 20:
        parsed["ocr_pendiente"] = False
        parsed["texto"] = str(texto_pdf or "")
        with _LOCK_CACHE_PORTAL:
            try:
                _actualizar_cache_estados_hash(digest, parsed, ruta=ruta_cache)
            except OSError:
                pass
    return parsed, False


def asignar_estado_a_procesos(
    estado_parsed,
    procesos,
    hoy_iso="",
    desde_iso="",
    nombre_doc="",
    enlace="",
    fecha_tarjeta="",
    tiene_providencia_suelta=None,
):
    """Asigna cada fila del estado al proceso activo cuyo radicado corto y despacho coincidan exactamente."""
    if not isinstance(estado_parsed, dict):
        return {}
    encabezado = estado_parsed.get("encabezado_despacho") or ""
    filas = estado_parsed.get("filas") or []
    if not encabezado or not filas:
        return {}

    fecha_pie = _validar_fecha_iso(estado_parsed.get("fecha_publicacion") or "")
    fecha_pub = fecha_pie or _validar_fecha_iso(fecha_tarjeta)
    if desde_iso and fecha_pub and fecha_pub < desde_iso:
        return {}

    fecha_det = _validar_fecha_iso(hoy_iso) or datetime.now().strftime("%Y-%m-%d")
    numero_estado = estado_parsed.get("numero_estado") or _extraer_numero_estado("", nombre_doc=nombre_doc)

    por_corto = {}
    for p in procesos or []:
        if not isinstance(p, dict) or p.get("activo", True) is False:
            continue
        rad = str(p.get("radicado") or "").strip()
        if not rad:
            continue
        corto_p = rad_corto(rad)
        if corto_p:
            por_corto.setdefault(corto_p, []).append(p)

    if not por_corto:
        return {}

    asignados = {}
    for fila in filas:
        candidatos = por_corto.get(fila.get("corto") or "") or []
        for proc in candidatos:
            rad_proc = str(proc.get("radicado") or "").strip()
            rad_dig = re.sub(r"\D", "", rad_proc)
            if fila.get("rad23") and len(rad_dig) == 23 and fila["rad23"][:21] != rad_dig[:21]:
                continue
            if not _coincide_despacho_encabezado_estado(encabezado, proc):
                continue

            titulo_item = nombre_doc or (
                f"ESTADO {numero_estado}" if numero_estado else f"ESTADO {fila.get('rad_raw') or fila['corto']}"
            )
            partes_txt = [titulo_item, encabezado]
            if fila.get("rad_raw"):
                partes_txt.append(f"Rad. {fila['rad_raw']}")
            if fecha_pub:
                partes_txt.append(f"el día {fecha_pub}")
            cand = {
                "titulo": titulo_item,
                "enlace": enlace or "",
                "posible": False,
                "largo": bool(fila.get("rad23")),
                "tiene_rad": True,
                "hits": 0,
                "fecha_iso": fecha_pub,
                "fecha_publicacion": fecha_pub,
                "fecha_detectada": fecha_det,
                "fecha_deteccion": fecha_det,
                "fecha_pie_estado": bool(fecha_pie),
                "fecha_publicacion_conocida": bool(fecha_pub),
                "adjuntos": [{"nombre": titulo_item, "enlace": enlace}] if enlace else [],
                "texto": " · ".join(p_t for p_t in partes_txt if p_t),
                "fase": "despacho",
                "origen": "estado_despacho",
                "despacho_confirmado": True,
                "radicado_completo": bool(fila.get("rad23")),
            }
            if numero_estado:
                cand["numero_estado"] = numero_estado
            if fila.get("fecha_auto"):
                cand["fecha_auto"] = fila["fecha_auto"]
            if tiene_providencia_suelta is not None:
                cand["tiene_providencia_suelta"] = bool(tiene_providencia_suelta)
            asignados[rad_proc] = _fusionar_items(asignados.get(rad_proc, []), [cand])
    return asignados


def _firma_perfil_despacho(proc):
    p = perfil_despacho(proc)
    desp_norm = _norm((proc or {}).get("despacho") or (proc or {}).get("juzgado") or "")
    return (
        p.get("cod12") or "",
        tuple(sorted(p.get("ciudades") or ())),
        tuple(sorted(p.get("deptos") or ())),
        tuple(sorted(
            c for c in (p.get("corporaciones") or set())
            if not c.startswith("juzgado") and not c.startswith("fiscalia")
        )),
        tuple(sorted(p.get("especialidades") or ())),
        tuple(sorted(p.get("jerarquias") or ())),
        p.get("num_juzgado"),
        tuple(sorted(_tokens_distintivos_despacho(desp_norm))) if not (p.get("ciudades") or p.get("deptos")) else (),
    )


def _agrupar_procesos_por_despacho(procesos_activos, url_inicio, cache_portal, opener):
    """Agrupa procesos activos por despacho distinto para hacer una sola consulta por despacho."""
    grupos_cod12 = {}
    perfiles_cod12 = {}
    sin_cod12 = []

    for proc in procesos_activos:
        rad_dig = re.sub(r"\D", "", str(proc.get("radicado") or ""))
        if len(rad_dig) == 23:
            cod12 = rad_dig[:12]
            grupos_cod12.setdefault(cod12, []).append(proc)
            perfiles_cod12.setdefault(cod12, perfil_despacho(proc))
        else:
            sin_cod12.append(proc)

    pendientes_por_firma = {}
    for proc in sin_cod12:
        p_corto = perfil_despacho(proc)
        cod_match = ""
        for cod12, p_c12 in perfiles_cod12.items():
            if (
                p_corto.get("num_juzgado") is not None
                and p_corto.get("num_juzgado") == p_c12.get("num_juzgado")
                and (p_corto.get("especialidades") or set()) == (p_c12.get("especialidades") or set())
                and (p_corto.get("ciudades") or set())
                and (p_corto.get("ciudades") or set()) == (p_c12.get("ciudades") or set())
                and not ((p_corto.get("jerarquias") or set()) ^ (p_c12.get("jerarquias") or set()))
            ):
                cod_match = cod12
                break
        if cod_match:
            grupos_cod12[cod_match].append(proc)
        else:
            firma = _firma_perfil_despacho(proc)
            pendientes_por_firma.setdefault(firma, []).append(proc)

    grupos_consulta = {}
    for cod12, lista_p in grupos_cod12.items():
        clave_q = (("cods", (cod12,)), "", "", "")
        grupos_consulta[clave_q] = {
            "filtros": {
                "soportado": True,
                "cods_despacho": [cod12],
                "id_depto": cod12[:2],
                "id_muni": cod12[:5],
                "id_entidad": cod12[5:7],
                "id_esp": cod12[7:9],
                "es_despacho_exacto": True,
            },
            "procesos": list(lista_p),
        }

    for _, lista_p in pendientes_por_firma.items():
        filtros = resolver_filtros_inicio(lista_p[0], url_inicio, cache_portal, opener)
        if not filtros.get("soportado") or filtros.get("error"):
            continue
        cods = tuple(c for c in (filtros.get("cods_despacho") or []) if c)
        clave_q = (
            ("cods", cods) if cods else ("ubic", ()),
            filtros.get("id_depto") or "",
            filtros.get("id_muni") or "",
            filtros.get("id_esp") or "",
        )
        if clave_q in grupos_consulta:
            grupos_consulta[clave_q]["procesos"].extend(lista_p)
        else:
            grupos_consulta[clave_q] = {"filtros": filtros, "procesos": list(lista_p)}

    return list(grupos_consulta.values())


MAX_PRESUPUESTO_PARED_REVISION_S = 900.0


def _leer_deadline_pared_env():
    crudo = os.environ.get("RAMA_DEADLINE_PARED")
    if not crudo:
        return None
    try:
        val = float(crudo)
        if val > 0:
            return val
    except (TypeError, ValueError):
        pass
    return None


def _coincide_doc_con_proceso(
    proc,
    *,
    nombre_doc,
    href_abs,
    tj,
    txt_pdf="",
    meta_pdf=None,
    es_despacho_exacto=True,
    tiene_suelta_tarjeta=None,
    hoy_eff="",
):
    """Evalúa coincidencia directa por nombre de archivo o texto PDF para un proceso dentro de un despacho."""
    rad = str((proc or {}).get("radicado") or "").strip()
    nombre_proc = str((proc or {}).get("nombre") or "").strip()
    if not rad:
        return None, None
    toks = tokens_partes(proc)
    nivel_fn = radicado_flexible.coincide(nombre_doc, rad, nombre_proc)
    if not nivel_fn and es_despacho_exacto and _coincide_corto_despacho_exacto(nombre_doc, rad):
        nivel_fn = "corto"
    nivel_pdf = ""
    txt_pdf_limpio = (txt_pdf or "").strip()
    if len(txt_pdf_limpio) >= 8:
        cand_pdf = radicado_flexible.coincide(txt_pdf_limpio, rad, nombre_proc)
        if not cand_pdf and es_despacho_exacto and _coincide_corto_despacho_exacto(txt_pdf_limpio, rad):
            cand_pdf = "corto"
        if cand_pdf in ("completo", "corto") or (cand_pdf == "partes" and len(txt_pdf_limpio) >= 25):
            nivel_pdf = cand_pdf

    fases_proc = set(planificar_fases(proc))
    nivel_efectivo = ""
    if nivel_pdf in ("completo", "corto") or nivel_fn in ("completo", "corto"):
        nivel_efectivo = "completo" if (nivel_pdf == "completo" or nivel_fn == "completo") else "corto"
    elif (nivel_pdf == "partes" or nivel_fn == "partes") and ("nombre" in fases_proc):
        nivel_efectivo = "partes"
    if not nivel_efectivo:
        return None, None

    meta = meta_pdf if isinstance(meta_pdf, dict) else {}
    fecha_tarjeta = _validar_fecha_iso((tj or {}).get("fecha") or "")
    fecha_pie = _validar_fecha_iso(meta.get("fecha_iso") or "")
    fecha_eff = fecha_pie or fecha_tarjeta or parsear_fecha_es(nombre_doc)
    fecha_eff = _validar_fecha_iso(fecha_eff)
    fecha_conocida = bool(fecha_eff)
    fecha_det = _validar_fecha_iso(hoy_eff) or datetime.now().strftime("%Y-%m-%d")
    extracto = _extraer_ventana_coincidencia(txt_pdf, rad, nombre_proc) if nivel_pdf else ""
    tit_tj = (tj or {}).get("titulo") or ""
    desp_tj = (tj or {}).get("despacho") or ""
    texto_item = (
        f"{nombre_doc} · {tit_tj} · el día {fecha_eff or fecha_tarjeta} · {extracto}"
        if extracto
        else f"{nombre_doc} · {tit_tj} · {desp_tj} · el día {fecha_eff or fecha_tarjeta}"
    )
    hits_fuente = _norm(extracto) if extracto else _norm(nombre_doc)
    cand = {
        "titulo": nombre_doc,
        "enlace": href_abs,
        "posible": (nivel_efectivo == "partes"),
        "largo": (nivel_efectivo == "completo"),
        "tiene_rad": (nivel_efectivo in ("completo", "corto")),
        "hits": sum(1 for t in toks if t in hits_fuente),
        "fecha_iso": fecha_eff,
        "fecha_publicacion": fecha_eff,
        "fecha_detectada": fecha_det,
        "fecha_deteccion": fecha_det,
        "fecha_pie_estado": bool(fecha_pie),
        "fecha_publicacion_conocida": fecha_conocida,
        "adjuntos": [{"nombre": nombre_doc, "enlace": href_abs}] if href_abs else [],
        "texto": texto_item,
        "fase": "despacho",
        "origen": "estado_despacho",
        "radicado_completo": (nivel_efectivo == "completo"),
    }
    if meta.get("numero_estado"):
        cand["numero_estado"] = meta["numero_estado"]
    if meta.get("fecha_auto"):
        cand["fecha_auto"] = meta["fecha_auto"]
    if tiene_suelta_tarjeta is not None:
        cand["tiene_providencia_suelta"] = bool(tiene_suelta_tarjeta)

    if nivel_efectivo in ("completo", "corto"):
        if es_despacho_exacto:
            cand["despacho_confirmado"] = True
            return cand, None
        conf_c, pos_c = elegir_por_corto(
            [cand], len(toks), proc.get("formato", "auto"), proc=proc, devolver_posibles=True
        )
        if conf_c:
            cand["despacho_confirmado"] = True
            return cand, None
        if pos_c:
            return None, dict(cand, posible=True, despacho_confirmado=False)
        return None, None
    return None, cand


def revisar_estados_por_despacho(
    procesos,
    hoy="",
    url_inicio="",
    cache_portal=None,
    dias_habiles=None,
    ruta_cache=None,
    lector_pdf=None,
    deadline_pared=None,
    ruta_cache_url=None,
    consulta_profunda=False,
    desde_override="",
    breaker=None,
):
    """Motor de pase único por despacho con HTTP persistente, ventana móvil 2C, prioridad 1C y caché URL unificada."""
    procesos_activos = [
        p for p in (procesos or [])
        if isinstance(p, dict)
        and str(p.get("radicado") or "").strip()
        and p.get("activo", True) is not False
    ]
    vacio = {
        "soportado": False,
        "consultas_despacho": 0,
        "pdfs_leidos": 0,
        "cache_hits": 0,
        "por_radicado": {},
        "posibles_por_radicado": {},
        "errores_por_radicado": {},
        "causa_parcial_por_radicado": {},
        "pdfs_ocr_pendientes_por_radicado": {},
        "presupuesto_agotado": False,
        "portal_caido": False,
        "causa_parcial": "",
        "metricas_despacho": {},
    }
    if not procesos_activos:
        return vacio

    url_ini = url_inicio or _derivar_url_inicio(os.environ.get("RAMA_URL_TEST") or URL_BUSQUEDA)
    if not url_ini:
        return vacio

    if cache_portal is None:
        cache_portal = {"inicio_html": None, "catalogo_despachos": None, "pdfs": {}}

    with _LOCK_CACHE_PORTAL:
        if cache_portal.get("inicio_no_soportado") or cache_portal.get("portal_caido"):
            es_waf = bool(cache_portal.get("inicio_no_soportado"))
            es_caido = bool(cache_portal.get("portal_caido"))
            motivo_prev = (
                cache_portal.get("portal_caido")
                or cache_portal.get("inicio_error_global")
                or MSG_INICIO_WAF_O_HTML
            )
            causa_prev = "waf_o_html_invalido" if es_waf else "portal_caido"
            errores_prev = {
                str(p.get("radicado") or "").strip(): [str(motivo_prev)]
                for p in procesos_activos
                if str(p.get("radicado") or "").strip()
            }
            causas_prev = {rad_k: causa_prev for rad_k in errores_prev}
            out_prev = dict(vacio)
            out_prev.update({
                "ok": False,
                "waf_o_html_invalido": es_waf,
                "portal_caido": es_caido,
                "error": str(motivo_prev),
                "truncado": True,
                "parcial": True,
                "causa_parcial": causa_prev,
                "motivos_trunc": [str(motivo_prev)],
                "errores_por_radicado": errores_prev,
                "causa_parcial_por_radicado": causas_prev,
            })
            return out_prev

    hoy_test = next(
        (_validar_fecha_iso(p.get("_fecha_fin_test")) for p in procesos_activos if _validar_fecha_iso(p.get("_fecha_fin_test"))),
        "",
    )
    hoy_eff = _validar_fecha_iso(hoy) or hoy_test or calendario_judicial.hoy_bogota().isoformat()
    dias_ord_eff = (
        max(5, min(7, int(dias_habiles)))
        if dias_habiles is not None
        else DIAS_HABILES_VENTANA_ORDINARIA
    )

    opener = _crear_opener_portal()
    breaker_eff = breaker if breaker is not None else resiliencia.BREAKER_FUENTES
    deadline_eff = float(deadline_pared) if deadline_pared is not None else _leer_deadline_pared_env()
    grupos = _agrupar_procesos_por_despacho(procesos_activos, url_ini, cache_portal, opener)
    if not grupos:
        return vacio

    cache_url_disk = _cargar_cache_url_portal(ruta=ruta_cache_url, ruta_legacy=ruta_cache)
    urls_cache = cache_url_disk.get("urls") or {}
    hashes_cache = cache_url_disk.get("hashes") or {}
    cambios_urls_pendientes = {}
    cambios_hashes_pendientes = {}

    por_radicado = {}
    posibles_por_radicado = {}
    errores_por_radicado = {}
    causa_parcial_por_radicado = {}
    pdfs_ocr_pendientes_por_radicado = {}
    truncado = False
    motivos_trunc = []
    presupuesto_agotado_global = False
    portal_caido_global = False
    causa_parcial_global = ""
    consultas_despacho = 0
    pdfs_leidos = 0
    cache_hits = 0
    soportado_alguno = False

    total_tarjetas_reportadas = 0
    total_tarjetas_revisadas = 0
    docs_revisados = 0
    pdfs_ocr_aplicados = 0
    pdfs_escaneados_sin_texto = 0
    errores_lectura_pdf = 0
    paginas_totales_leidas = 0
    corte_fecha_seguro_global = False
    desde_min_global = ""
    hasta_global = hoy_eff

    def _plazo_vencido():
        return deadline_eff is not None and time.time() >= deadline_eff

    def _marcar_grupo_parcial(grupo_ref, motivo, causa="error_descarga"):
        nonlocal truncado, presupuesto_agotado_global, portal_caido_global, causa_parcial_global
        truncado = True
        if causa == "presupuesto_agotado":
            presupuesto_agotado_global = True
        elif causa == "portal_caido":
            portal_caido_global = True
        if not causa_parcial_global or causa in ("portal_caido", "presupuesto_agotado", "waf_o_html_invalido"):
            causa_parcial_global = causa
        if motivo and motivo not in motivos_trunc:
            motivos_trunc.append(motivo)
        for p_g in (grupo_ref or {}).get("procesos") or []:
            rad_g = str(p_g.get("radicado") or "").strip()
            if rad_g:
                lista_e = errores_por_radicado.setdefault(rad_g, [])
                if motivo and motivo not in lista_e:
                    lista_e.append(motivo)
                if not causa_parcial_por_radicado.get(rad_g) or causa in ("portal_caido", "presupuesto_agotado"):
                    causa_parcial_por_radicado[rad_g] = causa

    try:
        for idx_grupo, grupo in enumerate(grupos):
            if _plazo_vencido():
                for g_rest in grupos[idx_grupo:]:
                    _marcar_grupo_parcial(g_rest, MSG_PRESUPUESTO_AGOTADO, causa="presupuesto_agotado")
                break
            if breaker_eff.esta_abierto("rama_portal"):
                rest_b = breaker_eff.segundos_restantes("rama_portal")
                msg_b = f"{MSG_PORTAL_CAIDO} (disyuntor abierto; {rest_b:.0f}s restantes)"
                for g_rest in grupos[idx_grupo:]:
                    _marcar_grupo_parcial(g_rest, msg_b, causa="portal_caido")
                break
            filtros = grupo["filtros"]
            procesos_grupo = grupo["procesos"]
            es_despacho_exacto = bool(filtros.get("es_despacho_exacto"))

            # Ventana móvil inteligente (2C) calculada por despacho (la más amplia requerida por sus procesos)
            desdes_grupo = []
            for p_g in procesos_grupo:
                if desde_override:
                    d_g = _resolver_desde_efectivo(
                        p_g,
                        desde=desde_override,
                        hoy_iso=hoy_eff,
                        dias_posterior=dias_ord_eff,
                        consulta_profunda=consulta_profunda,
                    )
                else:
                    d_g, _, _, _ = calcular_ventana_revision(
                        p_g,
                        hoy_iso=hoy_eff,
                        dias_ordinarios=dias_ord_eff,
                        consulta_profunda=consulta_profunda,
                    )
                if d_g:
                    desdes_grupo.append(d_g)
            desde_iso = min(desdes_grupo) if desdes_grupo else ventana_ultimos_dias_habiles(
                hoy_eff, dias_habiles=dias_ord_eff, incluir_vacancia=False
            )[0]
            hasta_iso = max(hoy_eff, desde_iso)
            if not desde_min_global or desde_iso < desde_min_global:
                desde_min_global = desde_iso

            tarjetas_grupo = []
            vistas_det = set()
            urls_fallback_descargadas = set()
            consultas_despacho += 1

            for cod_desp in filtros.get("cods_despacho") or [""]:
                if _plazo_vencido():
                    _marcar_grupo_parcial(grupo, MSG_PRESUPUESTO_AGOTADO, causa="presupuesto_agotado")
                    break
                portlet_id = PORTLET_INICIO_DEFAULT
                fechas_stream = []
                orden_desc_ok = True
                for cur in range(1, MAX_PAGINAS_INICIO + 1):
                    if _plazo_vencido():
                        _marcar_grupo_parcial(grupo, MSG_PRESUPUESTO_AGOTADO, causa="presupuesto_agotado")
                        break
                    ns = f"_{portlet_id}_"
                    params = {
                        "p_p_id": portlet_id,
                        "p_p_lifecycle": "0",
                        "p_p_state": "normal",
                        "p_p_mode": "view",
                        f"{ns}action": "busqueda",
                        f"{ns}fechaInicio": desde_iso,
                        f"{ns}fechaFin": hasta_iso,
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
                    if cur > 1:
                        params[f"{ns}cur"] = str(cur)

                    url_pag = url_ini + ("&" if "?" in url_ini else "?") + urlencode(params)
                    t_pag = _timeout_restante_portal(TIMEOUT_FASE_PORTAL_S, deadline_eff)
                    if t_pag <= 0:
                        _marcar_grupo_parcial(grupo, MSG_PRESUPUESTO_AGOTADO, causa="presupuesto_agotado")
                        break
                    try:
                        raw_pag, _ = _obtener_bytes_y_headers(
                            opener,
                            url_pag,
                            timeout=t_pag,
                            reintentos=MAX_REINTENTOS_FASE_PORTAL,
                            esperas_reintento=ESPERAS_REINTENTO_FASE_S,
                            deadline_pared=deadline_eff,
                        )
                        breaker_eff.registrar_exito("rama_portal")
                        html_pag = raw_pag.decode("utf-8", "ignore")
                    except ErrorPresupuestoAgotado:
                        _marcar_grupo_parcial(grupo, MSG_PRESUPUESTO_AGOTADO, causa="presupuesto_agotado")
                        break
                    except Exception as exc:
                        es_caido = _es_fallo_red_o_timeout(exc)
                        causa_err = "portal_caido" if es_caido else "error_descarga"
                        msg_err = (
                            f"{MSG_PORTAL_CAIDO} ({exc})"
                            if es_caido
                            else f"no se pudo descargar página {cur} del despacho: {exc}"
                        )
                        _marcar_grupo_parcial(grupo, msg_err, causa=causa_err)
                        if es_caido:
                            abierto_ahora = breaker_eff.registrar_fallo("rama_portal")
                            if abierto_ahora:
                                with _LOCK_CACHE_PORTAL:
                                    cache_portal["portal_caido"] = msg_err
                                    cache_portal["inicio_error_global"] = msg_err
                        break

                    if cur == 1:
                        if "PublicacionesEfectosProcesalesPortletV2" not in html_pag:
                            with _LOCK_CACHE_PORTAL:
                                cache_portal["inicio_no_soportado"] = True
                                cache_portal["inicio_error_global"] = MSG_INICIO_WAF_O_HTML
                            for g_rest in grupos[idx_grupo:]:
                                _marcar_grupo_parcial(g_rest, MSG_INICIO_WAF_O_HTML, causa="waf_o_html_invalido")
                            return {
                                "soportado": False,
                                "ok": False,
                                "waf_o_html_invalido": True,
                                "portal_caido": False,
                                "presupuesto_agotado": False,
                                "causa_parcial": "waf_o_html_invalido",
                                "error": MSG_INICIO_WAF_O_HTML,
                                "truncado": True,
                                "parcial": True,
                                "motivos_trunc": motivos_trunc,
                                "errores_por_radicado": errores_por_radicado,
                                "causa_parcial_por_radicado": causa_parcial_por_radicado,
                                "pdfs_ocr_pendientes_por_radicado": pdfs_ocr_pendientes_por_radicado,
                                "consultas_despacho": consultas_despacho,
                                "pdfs_leidos": pdfs_leidos,
                                "cache_hits": cache_hits,
                                "por_radicado": por_radicado,
                                "posibles_por_radicado": posibles_por_radicado,
                                "metricas_despacho": {},
                            }
                        soportado_alguno = True
                        portlet_id = _detectar_portlet_inicio(html_pag)
                        ns = f"_{portlet_id}_"

                    paginas_totales_leidas += 1
                    tarjetas_pag = _parsear_tarjetas_inicio(html_pag, url_pag)
                    fechas_pag = [t["fecha"] for t in tarjetas_pag if t.get("fecha")]
                    if tarjetas_pag and len(fechas_pag) != len(tarjetas_pag):
                        orden_desc_ok = False
                    for f_iso in fechas_pag:
                        if fechas_stream and f_iso > fechas_stream[-1]:
                            orden_desc_ok = False
                        fechas_stream.append(f_iso)

                    for tj in tarjetas_pag:
                        if tj["fecha"] and tj["fecha"] < desde_iso:
                            continue
                        if tj["detail_url"] not in vistas_det:
                            vistas_det.add(tj["detail_url"])
                            tarjetas_grupo.append(tj)
                            total_tarjetas_reportadas += 1

                    if orden_desc_ok and fechas_pag and min(fechas_pag) < desde_iso:
                        corte_fecha_seguro_global = True
                        break
                    hay_siguiente = (
                        f"{ns}cur={cur + 1}" in html_pag
                        or bool(re.search(rf"[?&]{re.escape(ns)}cur={cur + 1}(?:[&\"']|$)", html_pag))
                    )
                    if not hay_siguiente or not tarjetas_pag:
                        corte_fecha_seguro_global = True
                        break
                    if cur >= MAX_PAGINAS_INICIO:
                        _marcar_grupo_parcial(
                            grupo,
                            f"límite de {MAX_PAGINAS_INICIO} páginas en /inicio alcanzado sin agotar resultados",
                            causa="limite_paginas",
                        )

            # Ordenar tarjetas de más reciente hacia atrás (Prioridad 1C)
            tarjetas_grupo = _ordenar_tarjetas_por_fecha_desc(tarjetas_grupo)
            if len(tarjetas_grupo) > MAX_DETALLES_INICIO:
                _marcar_grupo_parcial(
                    grupo,
                    f"{MAX_DETALLES_INICIO} de {len(tarjetas_grupo)} publicaciones del despacho inspeccionadas",
                    causa="limite_detalles",
                )

            for tj in tarjetas_grupo[:MAX_DETALLES_INICIO]:
                if _plazo_vencido():
                    _marcar_grupo_parcial(grupo, MSG_PRESUPUESTO_AGOTADO, causa="presupuesto_agotado")
                    break
                total_tarjetas_revisadas += 1
                det_url = tj["detail_url"]
                docs = None
                html_det = None

                # Consultar caché URL unificada para detail_url
                ent_det = cambios_urls_pendientes.get(det_url) or urls_cache.get(det_url)
                if ent_det is not None:
                    try:
                        accion_det, ent_det_ok = _verificar_cache_url(
                            det_url,
                            ent_det,
                            opener=opener,
                            tipo="detalle",
                            fecha_publicacion=tj.get("fecha") or "",
                            hoy_iso=hoy_eff,
                            deadline_pared=deadline_eff,
                        )
                    except ErrorPresupuestoAgotado:
                        _marcar_grupo_parcial(grupo, MSG_PRESUPUESTO_AGOTADO, causa="presupuesto_agotado")
                        break
                    if accion_det == "skip_negativo":
                        cache_hits += 1
                        continue
                    if accion_det == "negativo_404":
                        cambios_urls_pendientes[det_url] = {
                            "status": "404",
                            "tipo": "detalle",
                            "ts": time.time(),
                        }
                        continue
                    if (
                        accion_det == "hit"
                        and isinstance(ent_det_ok, dict)
                        and isinstance(ent_det_ok.get("docs"), list)
                        and ent_det_ok.get("paginacion_completa") is not False
                    ):
                        docs = [(str(d[0]), str(d[1])) for d in ent_det_ok["docs"] if isinstance(d, (list, tuple)) and len(d) >= 2]
                        cache_hits += 1

                if docs is None:
                    with _LOCK_CACHE_PORTAL:
                        html_det = (cache_portal.get("detalles_html") or {}).get(det_url)
                    hdrs_det = {}
                    if html_det is None:
                        t_det = _timeout_restante_portal(TIMEOUT_FASE_PORTAL_S, deadline_eff)
                        if t_det <= 0:
                            _marcar_grupo_parcial(grupo, MSG_PRESUPUESTO_AGOTADO, causa="presupuesto_agotado")
                            break
                        try:
                            raw_det, hdrs_det = _obtener_bytes_y_headers(
                                opener,
                                det_url,
                                timeout=t_det,
                                reintentos=MAX_REINTENTOS_FASE_PORTAL,
                                esperas_reintento=ESPERAS_REINTENTO_FASE_S,
                                deadline_pared=deadline_eff,
                            )
                            html_det = raw_det.decode("utf-8", "ignore")
                        except ErrorPresupuestoAgotado:
                            _marcar_grupo_parcial(grupo, MSG_PRESUPUESTO_AGOTADO, causa="presupuesto_agotado")
                            break
                        except Exception as exc:
                            if _es_error_http_404(exc):
                                cambios_urls_pendientes[det_url] = {
                                    "status": "404",
                                    "tipo": "detalle",
                                    "ts": time.time(),
                                }
                                continue
                            es_caido = _es_fallo_red_o_timeout(exc)
                            _marcar_grupo_parcial(
                                grupo,
                                f"{MSG_PORTAL_CAIDO} ({exc})" if es_caido else f"no se pudo abrir detalle de estado en despacho: {exc}",
                                causa="portal_caido" if es_caido else "error_descarga",
                            )
                            if es_caido:
                                with _LOCK_CACHE_PORTAL:
                                    cache_portal["portal_caido"] = f"{MSG_PORTAL_CAIDO} ({exc})"
                                break
                            continue
                        with _LOCK_CACHE_PORTAL:
                            cache_portal.setdefault("detalles_html", {})[det_url] = html_det

                    import adjuntos_actuaciones
                    adjuntos_tarjeta = adjuntos_actuaciones.extraer_adjuntos_html(html_det, det_url)
                    docs = [(a["enlace"], a["nombre"]) for a in adjuntos_tarjeta]
                    vals_det = _extraer_validadores_http(hdrs_det)
                    cambios_urls_pendientes[det_url] = {
                        "status": "ok",
                        "tipo": "detalle",
                        "ts": time.time(),
                        "fecha_publicacion": tj.get("fecha") or "",
                        "docs": [[u, n] for u, n in docs],
                        "paginacion_completa": len(docs) < UMBRAL_PAGINA_LLENA_DETALLE,
                        **vals_det,
                    }

                if not docs:
                    tiene_suelta_tarjeta = None
                elif len(docs) < UMBRAL_PAGINA_LLENA_DETALLE and all(_es_doc_estado_general(n_doc) for _, n_doc in docs):
                    tiene_suelta_tarjeta = False
                elif any(not _es_doc_estado_general(n_doc) for _, n_doc in docs):
                    tiene_suelta_tarjeta = True
                else:
                    tiene_suelta_tarjeta = None

                rads_grupo = {
                    str(p_g.get("radicado") or "").strip()
                    for p_g in procesos_grupo
                    if str(p_g.get("radicado") or "").strip()
                }
                rads_matcheados_tarjeta = set()

                def _procesar_lote_docs(lote_docs):
                    nonlocal docs_revisados, cache_hits, pdfs_leidos, errores_lectura_pdf, pdfs_escaneados_sin_texto
                    docs_ord = _ordenar_docs_1c(lote_docs, fecha_tarjeta=tj.get("fecha") or "")
                    for href_abs, nombre_doc in docs_ord:
                        if _plazo_vencido():
                            _marcar_grupo_parcial(grupo, MSG_PRESUPUESTO_AGOTADO, causa="presupuesto_agotado")
                            break
                        docs_revisados += 1
                        es_estado_pdf = bool(
                            re.search(r"estado|traslado|fijaci|edicto|lista|planilla", _norm(nombre_doc))
                            and nombre_doc.lower().endswith(".pdf")
                        )
                        fecha_doc_ref = _validar_fecha_iso(tj.get("fecha") or "") or parsear_fecha_es(nombre_doc)

                        if not es_estado_pdf:
                            for p_g in procesos_grupo:
                                rad_g = str(p_g.get("radicado") or "").strip()
                                conf_d, pos_d = _coincide_doc_con_proceso(
                                    p_g,
                                    nombre_doc=nombre_doc,
                                    href_abs=href_abs,
                                    tj=tj,
                                    es_despacho_exacto=es_despacho_exacto,
                                    tiene_suelta_tarjeta=tiene_suelta_tarjeta,
                                    hoy_eff=hoy_eff,
                                )
                                if conf_d:
                                    por_radicado[rad_g] = _fusionar_items(por_radicado.get(rad_g, []), [conf_d])
                                    rads_matcheados_tarjeta.add(rad_g)
                                elif pos_d:
                                    posibles_por_radicado[rad_g] = _fusionar_items(posibles_por_radicado.get(rad_g, []), [pos_d])
                            continue

                        # Evaluar caché URL unificada para PDF
                        estado_parsed = None
                        fue_cache_url = False
                        ent_pdf = cambios_urls_pendientes.get(href_abs) or urls_cache.get(href_abs)
                        if ent_pdf is not None:
                            try:
                                accion_pdf, ent_pdf_ok = _verificar_cache_url(
                                    href_abs,
                                    ent_pdf,
                                    opener=opener,
                                    tipo="pdf",
                                    fecha_publicacion=fecha_doc_ref,
                                    hoy_iso=hoy_eff,
                                    deadline_pared=deadline_eff,
                                )
                            except ErrorPresupuestoAgotado:
                                _marcar_grupo_parcial(grupo, MSG_PRESUPUESTO_AGOTADO, causa="presupuesto_agotado")
                                break
                            if accion_pdf == "skip_negativo":
                                cache_hits += 1
                                if str((ent_pdf_ok or {}).get("status") or "") == "ocr_omitido":
                                    reg_p = {
                                        "paginas": int((ent_pdf_ok or {}).get("paginas") or 0),
                                        "motivo": str((ent_pdf_ok or {}).get("motivo") or "tamano"),
                                    }
                                    for p_g in procesos_grupo:
                                        rad_g = str(p_g.get("radicado") or "").strip()
                                        if rad_g:
                                            pdfs_ocr_pendientes_por_radicado.setdefault(rad_g, []).append(dict(reg_p, radicado=rad_g))
                                    _marcar_grupo_parcial(grupo, "PDF omitido por OCR pendiente (caché negativa)", causa="ocr_pendiente")
                                continue
                            if accion_pdf == "negativo_404":
                                cambios_urls_pendientes[href_abs] = {
                                    "status": "404",
                                    "tipo": "pdf",
                                    "ts": time.time(),
                                }
                                continue
                            if accion_pdf == "hit" and isinstance(ent_pdf_ok, dict):
                                sha_hit = str(ent_pdf_ok.get("sha256") or "").strip()
                                parsed_hit = cambios_hashes_pendientes.get(sha_hit) or hashes_cache.get(sha_hit) if sha_hit else None
                                if isinstance(parsed_hit, dict) and not parsed_hit.get("ocr_pendiente") and not parsed_hit.get("error_lectura"):
                                    estado_parsed = dict(parsed_hit)
                                    fue_cache_url = True
                                    cache_hits += 1

                        if estado_parsed is None:
                            with _LOCK_CACHE_PORTAL:
                                raw_pdf = (cache_portal.get("pdfs_bytes") or {}).get(href_abs)
                            hdrs_pdf = {}
                            if raw_pdf is None:
                                t_pdf = _timeout_restante_portal(TIMEOUT_FASE_PORTAL_S, deadline_eff)
                                if t_pdf <= 0:
                                    _marcar_grupo_parcial(grupo, MSG_PRESUPUESTO_AGOTADO, causa="presupuesto_agotado")
                                    break
                                try:
                                    raw_pdf, hdrs_pdf = _obtener_bytes_y_headers(
                                        opener,
                                        href_abs,
                                        timeout=t_pdf,
                                        reintentos=MAX_REINTENTOS_FASE_PORTAL,
                                        esperas_reintento=ESPERAS_REINTENTO_FASE_S,
                                        deadline_pared=deadline_eff,
                                    )
                                except ErrorPresupuestoAgotado:
                                    _marcar_grupo_parcial(grupo, MSG_PRESUPUESTO_AGOTADO, causa="presupuesto_agotado")
                                    break
                                except Exception as exc:
                                    if _es_error_http_404(exc):
                                        cambios_urls_pendientes[href_abs] = {
                                            "status": "404",
                                            "tipo": "pdf",
                                            "ts": time.time(),
                                        }
                                        errores_lectura_pdf += 1
                                        continue
                                    es_caido = _es_fallo_red_o_timeout(exc)
                                    _marcar_grupo_parcial(
                                        grupo,
                                        f"{MSG_PORTAL_CAIDO} ({exc})" if es_caido else f"no se pudo descargar PDF de estado ({nombre_doc}): {exc}",
                                        causa="portal_caido" if es_caido else "error_descarga",
                                    )
                                    errores_lectura_pdf += 1
                                    if es_caido:
                                        with _LOCK_CACHE_PORTAL:
                                            cache_portal["portal_caido"] = f"{MSG_PORTAL_CAIDO} ({exc})"
                                        break
                                    continue
                                if _es_pdf_valido_bytes(raw_pdf):
                                    with _LOCK_CACHE_PORTAL:
                                        cache_portal.setdefault("pdfs_bytes", {})[href_abs] = raw_pdf

                            if not _es_pdf_valido_bytes(raw_pdf):
                                errores_lectura_pdf += 1
                                _marcar_grupo_parcial(grupo, f"PDF inválido o sin firma %PDF- ({nombre_doc})", causa="error_descarga")
                                continue

                            estado_parsed, fue_cache_sha = leer_estado_pdf_cacheado(
                                raw_pdf,
                                nombre_doc=nombre_doc,
                                ruta_cache=ruta_cache,
                                lector_pdf=lector_pdf,
                                url=href_abs,
                                fecha_publicacion=fecha_doc_ref,
                            )
                            if fue_cache_sha:
                                cache_hits += 1
                            else:
                                pdfs_leidos += 1

                            digest_pdf = str(estado_parsed.get("sha256") or hashlib.sha256(bytes(raw_pdf)).hexdigest())
                            if estado_parsed.get("ocr_pendiente"):
                                motivo_ocr = str(estado_parsed.get("ocr_omitido_motivo") or "tamano")
                                pags_doc = int(estado_parsed.get("paginas") or 0)
                                ruta_pend = _guardar_pdf_ocr_pendiente(raw_pdf)
                                cambios_urls_pendientes[href_abs] = {
                                    "status": "ocr_omitido",
                                    "tipo": "pdf",
                                    "ts": time.time(),
                                    "motivo": motivo_ocr,
                                    "paginas": pags_doc,
                                    "sha256": digest_pdf,
                                }
                                reg_pend = {"paginas": pags_doc, "motivo": motivo_ocr}
                                if ruta_pend:
                                    reg_pend["ruta"] = ruta_pend
                                for p_g in procesos_grupo:
                                    rad_g = str(p_g.get("radicado") or "").strip()
                                    if rad_g:
                                        pdfs_ocr_pendientes_por_radicado.setdefault(rad_g, []).append(dict(reg_pend, radicado=rad_g))
                                _marcar_grupo_parcial(grupo, f"PDF con OCR pendiente ({nombre_doc})", causa="ocr_pendiente")
                                continue
                            if estado_parsed.get("error_lectura"):
                                errores_lectura_pdf += 1
                                _marcar_grupo_parcial(grupo, f"Error de lectura en PDF ({nombre_doc})", causa="error_descarga")
                                continue

                            vals_pdf = _extraer_validadores_http(hdrs_pdf)
                            cambios_urls_pendientes[href_abs] = {
                                "status": "ok",
                                "tipo": "pdf",
                                "ts": time.time(),
                                "sha256": digest_pdf,
                                "fecha_publicacion": estado_parsed.get("fecha_publicacion") or fecha_doc_ref,
                                **vals_pdf,
                            }
                            if len((estado_parsed.get("texto") or "").strip()) >= 20:
                                cambios_hashes_pendientes[digest_pdf] = dict(estado_parsed)

                        txt_pdf = str(estado_parsed.get("texto") or "")
                        if len(txt_pdf.strip()) < 25 and not estado_parsed.get("filas"):
                            pdfs_escaneados_sin_texto += 1

                        # 1) Asignación estructurada por filas de estado + encabezado exacto
                        asignados_pdf = asignar_estado_a_procesos(
                            estado_parsed,
                            procesos_grupo,
                            hoy_iso=hoy_eff,
                            desde_iso=desde_iso,
                            nombre_doc=nombre_doc,
                            enlace=href_abs,
                            fecha_tarjeta=tj.get("fecha") or "",
                            tiene_providencia_suelta=tiene_suelta_tarjeta,
                        )
                        for rad_asig, items_asig in asignados_pdf.items():
                            por_radicado[rad_asig] = _fusionar_items(por_radicado.get(rad_asig, []), items_asig)
                            rads_matcheados_tarjeta.add(rad_asig)

                        # 2) Coincidencia directa por nombre de archivo o texto PDF (providencias/traslados/estados sin tabla)
                        for p_g in procesos_grupo:
                            rad_g = str(p_g.get("radicado") or "").strip()
                            if rad_g in asignados_pdf:
                                continue
                            meta_p = extraer_metadatos_estado_pdf(txt_pdf, rad=rad_g, nombre_doc=nombre_doc) if txt_pdf else {
                                "fecha_iso": estado_parsed.get("fecha_publicacion") or "",
                                "numero_estado": estado_parsed.get("numero_estado") or "",
                                "fecha_auto": "",
                            }
                            conf_d, pos_d = _coincide_doc_con_proceso(
                                p_g,
                                nombre_doc=nombre_doc,
                                href_abs=href_abs,
                                tj=tj,
                                txt_pdf=txt_pdf,
                                meta_pdf=meta_p,
                                es_despacho_exacto=es_despacho_exacto,
                                tiene_suelta_tarjeta=tiene_suelta_tarjeta,
                                hoy_eff=hoy_eff,
                            )
                            if conf_d:
                                por_radicado[rad_g] = _fusionar_items(por_radicado.get(rad_g, []), [conf_d])
                                rads_matcheados_tarjeta.add(rad_g)
                            elif pos_d:
                                posibles_por_radicado[rad_g] = _fusionar_items(posibles_por_radicado.get(rad_g, []), [pos_d])

                # Prioridad 1C: procesar página 1 primero (0 sobrecosto si <10 docs o ya hubo match en página 1)
                _procesar_lote_docs(docs)

                # Paginación acotada de detail.jsp solo si página 1 llegó llena (>=10) y faltan procesos por matchear
                if (
                    html_det is not None
                    and len(docs) >= UMBRAL_PAGINA_LLENA_DETALLE
                    and not _plazo_vencido()
                    and not (rads_grupo and rads_grupo.issubset(rads_matcheados_tarjeta))
                ):
                    def _on_pagina_extra(nuevos_docs, _num_pag):
                        nonlocal tiene_suelta_tarjeta
                        if any(not _es_doc_estado_general(n_doc) for _, n_doc in nuevos_docs):
                            tiene_suelta_tarjeta = True
                        _procesar_lote_docs(nuevos_docs)

                    res_pag_det = _paginar_adjuntos_detalle(
                        opener,
                        det_url,
                        html_det,
                        docs,
                        portlet_ns=ns,
                        max_paginas=MAX_PAGINAS_DETALLE,
                        presupuesto_s=PRESUPUESTO_PAGINACION_DETALLE_S,
                        deadline_pared=deadline_eff,
                        debe_detener=lambda _n: bool(
                            (rads_grupo and rads_grupo.issubset(rads_matcheados_tarjeta))
                            or _plazo_vencido()
                        ),
                        al_recolectar_pagina=_on_pagina_extra,
                    )
                    docs = res_pag_det["docs"]
                    if det_url in cambios_urls_pendientes:
                        cambios_urls_pendientes[det_url]["docs"] = [[u, n] for u, n in docs]
                        cambios_urls_pendientes[det_url]["paginacion_completa"] = bool(
                            res_pag_det.get("completa") and not res_pag_det.get("truncado_tiempo")
                        )

                # Fallback quirúrgico (Punto ciego 2): autos sueltos sin radicado en nombre cuando no hay ESTADO*.pdf
                hay_estado_pdf = any(_es_pdf_estado_publicacion(n_doc) for _, n_doc in docs)
                procesos_pendientes_tarjeta = [
                    p_g for p_g in procesos_grupo
                    if str(p_g.get("radicado") or "").strip() not in rads_matcheados_tarjeta
                ]
                if not hay_estado_pdf and procesos_pendientes_tarjeta and not _plazo_vencido():
                    res_fb = _inspeccionar_pdfs_sueltos_sin_estado(
                        opener,
                        docs,
                        procesos_pendientes_tarjeta,
                        det_url=det_url,
                        tj=tj,
                        es_despacho_exacto=es_despacho_exacto,
                        tiene_suelta_tarjeta=True if tiene_suelta_tarjeta is None else tiene_suelta_tarjeta,
                        hoy_eff=hoy_eff,
                        cache_portal=cache_portal,
                        lector_pdf=lector_pdf,
                        urls_descargadas=urls_fallback_descargadas,
                        max_pdfs=MAX_PDFS_FALLBACK_SIN_ESTADO,
                        presupuesto_s=PRESUPUESTO_FALLBACK_PDF_S,
                        max_bytes=MAX_BYTES_FALLBACK_PDF_SUELTO,
                        max_paginas=MAX_PAGINAS_FALLBACK_PDF_SUELTO,
                        deadline_pared=deadline_eff,
                    )
                    pdfs_leidos += int(res_fb.get("pdfs_inspeccionados") or 0)
                    for rad_fb, items_fb in (res_fb.get("por_radicado") or {}).items():
                        por_radicado[rad_fb] = _fusionar_items(por_radicado.get(rad_fb, []), items_fb)
                        rads_matcheados_tarjeta.add(rad_fb)
                    for rad_fb, items_fb in (res_fb.get("posibles_por_radicado") or {}).items():
                        posibles_por_radicado[rad_fb] = _fusionar_items(posibles_por_radicado.get(rad_fb, []), items_fb)
    finally:
        # Persistir SIEMPRE el avance de URLs y hashes procesados, incluso si hubo truncado
        try:
            _actualizar_cache_url_portal(
                cambios_urls=cambios_urls_pendientes,
                cambios_hashes=cambios_hashes_pendientes,
                ruta=ruta_cache_url,
            )
        except Exception:
            pass

    return {
        "soportado": soportado_alguno,
        "truncado": truncado,
        "parcial": truncado,
        "presupuesto_agotado": presupuesto_agotado_global,
        "portal_caido": portal_caido_global,
        "causa_parcial": causa_parcial_global,
        "motivos_trunc": motivos_trunc,
        "errores_por_radicado": errores_por_radicado,
        "causa_parcial_por_radicado": causa_parcial_por_radicado,
        "pdfs_ocr_pendientes_por_radicado": pdfs_ocr_pendientes_por_radicado,
        "desde": desde_min_global or hoy_eff,
        "hasta": hasta_global,
        "consultas_despacho": consultas_despacho,
        "pdfs_leidos": pdfs_leidos,
        "cache_hits": cache_hits,
        "por_radicado": por_radicado,
        "posibles_por_radicado": posibles_por_radicado,
        "metricas_despacho": {
            "publicaciones_despacho_total": total_tarjetas_reportadas,
            "publicaciones_revisadas": total_tarjetas_revisadas,
            "docs_revisados": docs_revisados,
            "pdfs_estado_leidos": pdfs_leidos + cache_hits,
            "pdfs_ocr_aplicados": pdfs_ocr_aplicados,
            "pdfs_escaneados_sin_texto": pdfs_escaneados_sin_texto,
            "errores_lectura_pdf": errores_lectura_pdf,
            "paginas": paginas_totales_leidas,
            "corte_fecha_seguro": corte_fecha_seguro_global,
        },
    }

def fusionar_resultados_despacho(resultados, por_radicado, errores_por_radicado=None):
    """Suma los hallazgos de revisión por despacho a los resultados por proceso sin duplicar PDFs."""
    if not isinstance(resultados, dict):
        return resultados
    if not por_radicado and not errores_por_radicado:
        return resultados
    for rad, items_desp in (por_radicado or {}).items():
        if not items_desp:
            continue
        actual = resultados.setdefault(rad, {
            "estado": "ok_con_resultados",
            "detalle": "Estado del despacho verificado.",
            "items": [],
            "posibles": [],
            "fases_verificadas": ["despacho"],
            "fases_truncadas": [],
            "metricas_fases": {},
        })
        lista_actual = list(actual.get("items") or [])
        for it_d in items_desp:
            enlace_d = _normalizar_enlace_item(it_d.get("enlace"))
            coincidente = next(
                (
                    it for it in lista_actual
                    if (enlace_d and _normalizar_enlace_item(it.get("enlace")) == enlace_d)
                    or (
                        (it.get("titulo") or "") == (it_d.get("titulo") or "")
                        and (it.get("fecha_iso") or "") == (it_d.get("fecha_iso") or "")
                    )
                ),
                None,
            )
            if coincidente is not None:
                if it_d.get("fecha_pie_estado") and it_d.get("fecha_iso"):
                    coincidente["fecha_iso"] = it_d["fecha_iso"]
                    coincidente["fecha_publicacion"] = it_d["fecha_iso"]
                    coincidente["fecha_publicacion_conocida"] = True
                if it_d.get("fecha_deteccion"):
                    coincidente.setdefault("fecha_detectada", it_d["fecha_deteccion"])
                    coincidente.setdefault("fecha_deteccion", it_d["fecha_deteccion"])
                coincidente["origen"] = "estado_despacho"
                coincidente["despacho_confirmado"] = True
                if it_d.get("numero_estado") and not coincidente.get("numero_estado"):
                    coincidente["numero_estado"] = it_d["numero_estado"]
                if it_d.get("fecha_auto") and not coincidente.get("fecha_auto"):
                    coincidente["fecha_auto"] = it_d["fecha_auto"]
            else:
                lista_actual.append(dict(it_d))
        lista_actual.sort(key=lambda x: x.get("fecha_iso") or "", reverse=True)
        actual["items"] = lista_actual
        if actual.get("estado") in ("ok_sin_resultados", "posible_coincidencia"):
            actual["estado"] = "ok_con_resultados"
            fases_ok = list(actual.get("fases_verificadas") or [])
            if "despacho" not in fases_ok:
                fases_ok.append("despacho")
            actual["fases_verificadas"] = fases_ok
            actual["detalle"] = (
                f"Portal verificado en fases {', '.join(fases_ok)} ({len(lista_actual)} publicaciones halladas)."
            )
        elif actual.get("estado") == "error_portal":
            actual["estado"] = "revision_parcial"
            fases_ok = list(actual.get("fases_verificadas") or [])
            if "despacho" not in fases_ok:
                fases_ok.append("despacho")
            actual["fases_verificadas"] = fases_ok
    for rad, motivos in (errores_por_radicado or {}).items():
        if not motivos:
            continue
        actual = resultados.setdefault(rad, {
            "estado": "revision_parcial",
            "detalle": "",
            "items": [],
            "posibles": [],
            "fases_verificadas": [],
            "fases_truncadas": [],
            "metricas_fases": {},
        })
        if actual.get("estado") != "error_portal":
            actual["estado"] = "revision_parcial"
        fases_t = list(actual.get("fases_truncadas") or [])
        motivo_txt = "; ".join(str(m) for m in motivos[:3] if m)
        fases_t.append({"fase": "despacho", "motivo": motivo_txt})
        actual["fases_truncadas"] = fases_t
        det_prev = str(actual.get("detalle") or "").strip()
        aviso_desp = f"Revisión parcial en pase por despacho: {motivo_txt}."
        actual["detalle"] = f"{det_prev} {aviso_desp}".strip() if det_prev else aviso_desp
    return resultados


def _clave_dedup_historial(item):
    if not isinstance(item, dict):
        return ("", "", "")
    enlace = _normalizar_enlace_item(item.get("enlace") or "")
    if enlace:
        return ("url", enlace, "")
    return (
        "tit",
        _validar_fecha_iso(item.get("fecha_iso") or item.get("fecha_publicacion") or ""),
        _norm(item.get("titulo") or ""),
    )


def _fusionar_historial_portal(previo, nuevos, max_items=100):
    """Merge acumulativo deduplicado de historial_portal: nunca borra publicaciones previas confirmadas."""
    mapa = {}
    orden = []
    for it in (previo or []):
        if not isinstance(it, dict):
            continue
        k = _clave_dedup_historial(it)
        if k not in mapa:
            mapa[k] = dict(it)
            orden.append(k)
    for it in (nuevos or []):
        if not isinstance(it, dict):
            continue
        k = _clave_dedup_historial(it)
        if k in mapa:
            act = dict(mapa[k])
            fecha_det_prev = str(act.get("fecha_detectada") or act.get("fecha_deteccion") or "")[:10]
            act.update(it)
            if fecha_det_prev:
                act["fecha_detectada"] = fecha_det_prev
                act["fecha_deteccion"] = fecha_det_prev
            mapa[k] = act
        else:
            mapa[k] = dict(it)
            orden.append(k)
    lista = [mapa[k] for k in orden]
    lista.sort(
        key=lambda x: (
            _validar_fecha_iso(x.get("fecha_iso") or x.get("fecha_publicacion") or "") or "",
            str(x.get("fecha_detectada") or x.get("fecha_deteccion") or "")[:10],
            str(x.get("titulo") or ""),
        ),
        reverse=True,
    )
    return lista[:max(1, int(max_items or 100))]


def _resumen_ultimo_avance(item):
    if not isinstance(item, dict):
        return None
    return {
        "fecha_iso": _validar_fecha_iso(item.get("fecha_iso") or item.get("fecha_publicacion") or ""),
        "titulo": str(item.get("titulo") or "").strip(),
        "enlace": str(item.get("enlace") or "").strip(),
        "numero_estado": str(item.get("numero_estado") or "").strip(),
        "origen": str(item.get("origen") or item.get("fase") or "portal").strip(),
        "fecha_detectada": str(item.get("fecha_detectada") or item.get("fecha_deteccion") or "")[:10],
    }


def _clasificar_avances_proceso(proc, hallados_norm):
    """Separa avances reales nuevos vs hallazgos históricos anteriores a la última actuación ya conocida."""
    prev_hist = [h for h in ((proc or {}).get("historial_portal") or []) if isinstance(h, dict)]
    prev_novs = [n for n in ((proc or {}).get("novedades") or []) if isinstance(n, dict)]
    claves_prev = {_clave_dedup_historial(x) for x in prev_hist + prev_novs}
    claves_tit_prev = {
        (_validar_fecha_iso(x.get("fecha_iso") or x.get("fecha_publicacion") or ""), _norm(x.get("titulo") or ""))
        for x in prev_hist + prev_novs
    }
    ultima_fecha_prev = _ultima_fecha_confirmada_proceso(proc)

    avances_nuevos = []
    hallazgos_historicos = []
    for it in hallados_norm or []:
        if not isinstance(it, dict):
            continue
        k = _clave_dedup_historial(it)
        f_it = _validar_fecha_iso(it.get("fecha_iso") or it.get("fecha_publicacion") or "")
        k_tit = (f_it, _norm(it.get("titulo") or ""))
        ya_conocido = (k in claves_prev) or (k_tit in claves_tit_prev)
        es_anterior = bool(ultima_fecha_prev and f_it and f_it < ultima_fecha_prev)
        if ya_conocido or es_anterior:
            hallazgos_historicos.append(dict(it, es_historico=True, nuevo=False))
        else:
            avances_nuevos.append(dict(it, es_historico=False, nuevo=True))
    return avances_nuevos, hallazgos_historicos


class _PuenteCortoAsync(QObject):
    terminado = Signal(int, int, str, object)


def consultar_todos(
    procesos,
    fecha_inicio_global="",
    max_simultaneas=MAX_CONSULTAS_SIMULTANEAS,
    incluir_revision_despacho=True,
    presupuesto_proceso_s=None,
    usar_webengine=False,
    consulta_profunda=False,
    ruta_cache_url=None,
    ruta_cache_estados=None,
):
    """Motor de pase único por despacho (sin QtWebEngine en revisiones ordinarias).

    - Agrupa procesos por despacho único para ejecutar UN SOLO barrido HTTP por juzgado.
    - QtWebEngine queda reservado exclusivamente para invocación explícita/manual (usar_webengine=True).
    """
    if not procesos:
        return {}
    if usar_webengine:
        return _consultar_todos_webengine(
            procesos,
            fecha_inicio_global=fecha_inicio_global,
            max_simultaneas=max_simultaneas,
            incluir_revision_despacho=incluir_revision_despacho,
            presupuesto_proceso_s=presupuesto_proceso_s,
            consulta_profunda=consulta_profunda,
            ruta_cache_url=ruta_cache_url,
            ruta_cache_estados=ruta_cache_estados,
        )

    url_base = os.environ.get("RAMA_URL_TEST") or URL_BUSQUEDA
    url_inicio = _derivar_url_inicio(url_base)
    cache_portal = {"inicio_html": None, "catalogo_despachos": None, "pdfs": {}}
    deadline_env = _leer_deadline_pared_env()
    if presupuesto_proceso_s is not None:
        tope_rel = max(5.0, float(presupuesto_proceso_s) * max(1, len(procesos)))
        deadline_eff = min(deadline_env, time.time() + tope_rel) if deadline_env is not None else (time.time() + tope_rel)
    else:
        deadline_eff = deadline_env

    rev = revisar_estados_por_despacho(
        procesos,
        url_inicio=url_inicio,
        cache_portal=cache_portal,
        ruta_cache=ruta_cache_estados,
        ruta_cache_url=ruta_cache_url,
        deadline_pared=deadline_eff,
        consulta_profunda=consulta_profunda,
        desde_override=fecha_inicio_global or "",
    )
    por_rad = rev.get("por_radicado") or {}
    pos_por_rad = rev.get("posibles_por_radicado") or {}
    err_por_rad = rev.get("errores_por_radicado") or {}
    causa_por_rad = rev.get("causa_parcial_por_radicado") or {}
    ocr_por_rad = rev.get("pdfs_ocr_pendientes_por_radicado") or {}
    met_desp = dict(rev.get("metricas_despacho") or {})
    met_desp["consultas_despacho"] = int(rev.get("consultas_despacho") or 0)
    met_desp["cache_hits"] = int(rev.get("cache_hits") or 0)

    resultados = {}
    for proc in procesos:
        rad = str((proc or {}).get("radicado") or "").strip()
        if not rad:
            continue
        confirmados = list(por_rad.get(rad) or [])
        vistos_conf = {_clave_item(i) for i in confirmados}
        posibles = [i for i in (pos_por_rad.get(rad) or []) if _clave_item(i) not in vistos_conf]
        for it in confirmados + posibles:
            if not it.get("fecha_iso"):
                it["fecha_iso"] = parsear_fecha_es(it.get("texto", ""))
            it["fecha_iso"] = _validar_fecha_iso(it.get("fecha_iso") or "")
            if "fecha_publicacion_conocida" not in it:
                it["fecha_publicacion_conocida"] = bool(it["fecha_iso"])
        confirmados.sort(key=lambda x: x.get("fecha_iso") or "", reverse=True)
        posibles.sort(key=lambda x: x.get("fecha_iso") or "", reverse=True)

        motivos_rad = list(err_por_rad.get(rad) or [])
        causa_rad = str(causa_por_rad.get(rad) or (rev.get("causa_parcial") if motivos_rad else "") or "").strip()
        presup_agotado = (causa_rad == "presupuesto_agotado")
        portal_caido = (causa_rad == "portal_caido") or (bool(rev.get("portal_caido")) and not presup_agotado)
        fases_trunc = []
        if motivos_rad:
            fases_trunc.append({"fase": "despacho", "motivo": "; ".join(motivos_rad[:3])})

        if portal_caido and not confirmados and not posibles:
            estado = "error_portal"
            detalle = motivos_rad[-1] if motivos_rad else MSG_PORTAL_CAIDO
            fases_ok = []
        elif motivos_rad or rev.get("waf_o_html_invalido"):
            estado = "revision_parcial"
            motivo_txt = "; ".join(motivos_rad[:3]) if motivos_rad else (rev.get("error") or MSG_INICIO_WAF_O_HTML)
            extra = f" Se encontraron {len(confirmados)} publicación(es) en lo revisado." if confirmados else ""
            detalle = f"Revisión parcial ({causa_rad or 'incompleta'}): {motivo_txt}.{extra}"
            fases_ok = ["despacho"] if rev.get("soportado") else []
        elif confirmados:
            estado = "ok_con_resultados"
            detalle = f"Portal verificado en pase único por despacho ({len(confirmados)} publicaciones halladas)."
            fases_ok = ["despacho"]
        elif posibles:
            estado = "posible_coincidencia"
            detalle = f"Se hallaron {len(posibles)} posibles coincidencias por nombre (verificar radicado)."
            fases_ok = ["despacho"]
        elif rev.get("soportado"):
            estado = "ok_sin_resultados"
            detalle = "Portal verificado en pase único por despacho; sin publicaciones del proceso."
            fases_ok = ["despacho"]
        else:
            estado = "error_portal"
            detalle = rev.get("error") or "Despacho no soportado o sin respuesta confirmada del portal."
            causa_rad = causa_rad or "despacho_no_soportado"
            fases_ok = []

        avances_nuevos, hallazgos_hist = _clasificar_avances_proceso(proc, confirmados)
        hist_acum = _fusionar_historial_portal((proc or {}).get("historial_portal") or [], confirmados)
        ultimo_av = _resumen_ultimo_avance(hist_acum[0]) if hist_acum else None

        resultados[rad] = {
            "estado": estado,
            "detalle": detalle,
            "items": confirmados,
            "posibles": posibles,
            "fases_verificadas": fases_ok,
            "fases_error": [{"fase": "despacho", "motivo": m} for m in motivos_rad] if estado == "error_portal" else [],
            "fases_truncadas": fases_trunc,
            "pdfs_ocr_pendientes": _sanitizar_pdfs_ocr_pendientes(ocr_por_rad.get(rad)),
            "metricas_fases": {"despacho": met_desp},
            "ultimo_avance_confirmado": ultimo_av,
            "avances_nuevos": avances_nuevos,
            "hallazgos_historicos": hallazgos_hist,
            "causa_parcial": causa_rad if estado in ("revision_parcial", "error_portal") else "",
            "presupuesto_agotado": presup_agotado,
            "portal_caido": portal_caido,
        }
    return resultados


def _consultar_todos_webengine(
    procesos,
    fecha_inicio_global="",
    max_simultaneas=MAX_CONSULTAS_SIMULTANEAS,
    incluir_revision_despacho=True,
    presupuesto_proceso_s=None,
    consulta_profunda=False,
    ruta_cache_url=None,
    ruta_cache_estados=None,
):
    if not procesos:
        return {}
    url_base = os.environ.get("RAMA_URL_TEST") or URL_BUSQUEDA
    url_inicio = _derivar_url_inicio(url_base)
    cache_portal = {"inicio_html": None, "catalogo_despachos": None, "pdfs": {}}
    presupuesto_proc_eff = _presupuesto_proceso_s(presupuesto_proceso_s)
    cupo = max(1, min(int(max_simultaneas or MAX_CONSULTAS_SIMULTANEAS), MAX_CONSULTAS_SIMULTANEAS, len(procesos)))
    timeout_carga_ms = (
        _timeout_busqueda_ms()
        if os.environ.get(ENV_TIMEOUT_BUSQUEDA_MS, "").strip()
        else TIMEOUT_BUSQUEDA_VIVA_MS
    )
    timeout_carga_s = max(1, int(round(timeout_carga_ms / 1000.0)))

    app = QApplication.instance() or QApplication(sys.argv)
    profile = QWebEngineProfile()
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
    puente_async = _PuenteCortoAsync()
    executor = ThreadPoolExecutor(max_workers=cupo, thread_name_prefix="rama_corto")

    estado_global = {"cola_idx": 0, "listo": False, "res": {}}
    slots = []
    paginas_creadas = []

    def _nuevo_estado_slot(slot_id, page_slot):
        return {
            "slot_id": slot_id,
            "page": page_slot,
            "activo": False,
            "proc": None,
            "slot_semaforo": False,
            "async_tok": 0,
            "intento": 0,
            "chequeos": 0,
            "token": 0,
            "fases_plan": [],
            "fase_pos": 0,
            "pagina": 1,
            "items_fase": [],
            "items_query_actual": [],
            "urls_fase": set(),
            "confirmados": [],
            "posibles": [],
            "fases_verificadas": [],
            "fases_error": [],
            "fases_truncadas": [],
            "metricas_fases": {},
            "query_actual": "",
            "es_rescate": False,
            "queries_pendientes": [],
            "rescate_encolado": False,
            "raw_leidos_query": 0,
            "fechas_stream_query": [],
            "todas_pags_con_fecha": True,
            "corte_fecha_query": False,
            "total_query": None,
            "tam_pagina_query": 0,
            "primaria_truncada_info": None,
            "url_pagina_actual": "",
            "urls_contadas_query": set(),
            "errores_rescate_fase": [],
            "consulta_inicio_mono": 0.0,
            "consulta_inicio_ts": "",
            "consulta_registrada": False,
            "deadline_proceso": None,
            "portal_caido": False,
        }

    def liberar_semaforo_slot(st):
        if st.get("slot_semaforo"):
            st["slot_semaforo"] = False
            _SEMAFORO_CONSULTAS_RAMA.release()

    def fase_actual(st):
        if st["fase_pos"] < len(st["fases_plan"]):
            return st["fases_plan"][st["fase_pos"]]
        return ""

    def etiqueta_fase_actual(st):
        f = fase_actual(st)
        return f"{f}:rescate" if (f and st.get("es_rescate")) else f

    def registrar_fin_consulta_slot(st, resultado_txt, nivel="INFO"):
        if st.get("consulta_registrada") or not st.get("proc"):
            return
        st["consulta_registrada"] = True
        proc_actual = st["proc"]
        rad = str(proc_actual.get("radicado") or "").strip()
        proc_lbl = str(proc_actual.get("nombre") or rad or "proceso").strip()
        dur = time.monotonic() - float(st.get("consulta_inicio_mono") or time.monotonic())
        registrar_consulta_bitacora(
            proc_lbl,
            etiqueta_fase_actual(st) or fase_actual(st) or "busqueda",
            st.get("consulta_inicio_ts") or _ts_bitacora(),
            _ts_bitacora(),
            dur,
            resultado_txt,
            radicado=rad,
            nivel=nivel,
        )

    def verificar_fin_global():
        if estado_global["listo"]:
            return
        if estado_global["cola_idx"] >= len(procesos) and all(not s["activo"] for s in slots):
            estado_global["listo"] = True
            app.quit()

    def terminar():
        if estado_global["listo"]:
            return
        estado_global["listo"] = True
        for s in slots:
            liberar_semaforo_slot(s)
            if s["activo"] and s["proc"] is not None:
                if not s.get("consulta_registrada") and s.get("consulta_inicio_ts"):
                    registrar_fin_consulta_slot(s, "timeout_global", nivel="ERROR")
                if (
                    fase_actual(s) == "nombre"
                    and _puede_degradar_error_nombre(
                        s["proc"], s["fases_plan"], s["fases_verificadas"], s["fases_error"]
                    )
                ):
                    cerrar_proceso(s, avanzar_cola=False)
                else:
                    confirmados_s = list(s.get("confirmados") or [])
                    if confirmados_s:
                        s["fases_error"].append((
                            "timeout_global",
                            "Tiempo máximo global agotado esperando respuesta del portal.",
                        ))
                        cerrar_proceso(s, avanzar_cola=False)
                    else:
                        rad_s = str(s["proc"]["radicado"]).strip()
                        estado_global["res"].setdefault(rad_s, {
                            "estado": "error_portal",
                            "detalle": "Tiempo máximo global agotado esperando respuesta del portal.",
                            "items": [],
                            "posibles": [],
                            "fases_verificadas": [],
                            "fases_truncadas": [],
                            "metricas_fases": {},
                        })
                s["activo"] = False
        for p in procesos[estado_global["cola_idx"]:]:
            rad = str(p["radicado"]).strip()
            estado_global["res"].setdefault(rad, {
                "estado": "error_portal",
                "detalle": "Tiempo máximo global agotado esperando respuesta del portal.",
                "items": [],
                "posibles": [],
                "fases_verificadas": [],
                "fases_truncadas": [],
                "metricas_fases": {},
            })
        app.quit()

    def cerrar_proceso(st, avanzar_cola=True):
        liberar_semaforo_slot(st)
        st["async_tok"] = int(st.get("async_tok", 0) or 0) + 1
        proc_actual = st["proc"]
        if proc_actual is None:
            st["activo"] = False
            if avanzar_cola:
                verificar_fin_global()
            return
        rad = str(proc_actual["radicado"]).strip()
        confirmados = list(st["confirmados"])
        vistos_conf = {_clave_item(i) for i in confirmados}
        posibles = [i for i in st["posibles"] if _clave_item(i) not in vistos_conf]
        for it in confirmados + posibles:
            if not it.get("fecha_iso"):
                it["fecha_iso"] = parsear_fecha_es(it.get("texto", ""))
            it["fecha_iso"] = _validar_fecha_iso(it.get("fecha_iso") or "")
            if "fecha_publicacion_conocida" not in it:
                it["fecha_publicacion_conocida"] = bool(it["fecha_iso"])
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
            partes_trunc = []
            for t in fases_trunc:
                motivo_t = str(t.get("motivo") or "").strip()
                leidos_t = t.get("leidos")
                total_t = t.get("total")
                pags_t = t.get("paginas") or 0
                if total_t is not None and leidos_t is not None and int(leidos_t) >= int(total_t) and motivo_t:
                    partes_trunc.append(
                        f"se revisaron {leidos_t} de {total_t} publicaciones, con pendiente: {motivo_t}"
                    )
                elif total_t is not None:
                    extra_mot = f" ({motivo_t})" if motivo_t else ""
                    partes_trunc.append(
                        f"el despacho tuvo muchas publicaciones recientes y se alcanzaron a revisar "
                        f"{leidos_t} de {total_t} en {pags_t} pág(s){extra_mot}"
                    )
                else:
                    partes_trunc.append(
                        f"no se alcanzó a completar la revisión ({motivo_t or 'respuesta incompleta del portal'})"
                    )
            extra_conf = f" Se encontraron {len(confirmados)} publicación(es) en lo revisado." if confirmados else ""
            detalle = (
                f"Revisión parcial: {'; '.join(partes_trunc)}."
                f"{extra_conf} Conviene verificar manualmente si esperas una actuación reciente."
            )
        elif confirmados:
            estado = "ok_con_resultados"
            detalle = f"Portal verificado en fases {', '.join(fases_ok)} ({len(confirmados)} publicaciones halladas)."
        elif posibles:
            estado = "posible_coincidencia"
            detalle = f"Se hallaron {len(posibles)} posibles coincidencias por nombre (verificar radicado)."
        elif fases_ok and not st.get("waf_o_html_invalido"):
            estado = "ok_sin_resultados"
            detalle = f"Portal verificado en fases {', '.join(fases_ok)}; sin publicaciones del proceso."
        elif st.get("waf_o_html_invalido"):
            estado = "revision_parcial"
            motivo_waf = next(
                (m for _, m in fases_err if m),
                MSG_INICIO_WAF_O_HTML,
            )
            detalle = (
                f"Revisión parcial por bloqueo o respuesta inesperada del portal externo: {motivo_waf} "
                "(no se puede confirmar ausencia de publicaciones)."
            )
        else:
            estado = "error_portal"
            motivo = fases_err[-1][1] if fases_err else "Sin respuesta confirmada del portal."
            if st.get("portal_caido") or MSG_PORTAL_CAIDO.lower() in str(motivo).lower():
                detalle = f"{MSG_PORTAL_CAIDO} ({motivo})" if MSG_PORTAL_CAIDO.lower() not in str(motivo).lower() else str(motivo)
            else:
                diag_err = degradacion_servicios.diagnosticar_fallo_externo(motivo, servicio="rama_portal")
                detalle = f"{diag_err['causa_real']} ({motivo})"

        estado_global["res"][rad] = {
            "estado": estado,
            "detalle": detalle,
            "items": confirmados,
            "posibles": posibles,
            "fases_verificadas": fases_ok,
            "fases_error": [{"fase": f, "motivo": m} for f, m in fases_err],
            "fases_truncadas": fases_trunc,
            "pdfs_ocr_pendientes": _sanitizar_pdfs_ocr_pendientes(st.get("pdfs_ocr_pendientes")),
            "metricas_fases": dict(st["metricas_fases"]),
        }
        st["proc"] = None
        st["activo"] = False
        if avanzar_cola:
            iniciar_radicado(st)

    def avanzar_fase(st):
        liberar_semaforo_slot(st)
        st["fase_pos"] += 1
        if st["fase_pos"] < len(st["fases_plan"]):
            iniciar_fase(st)
        else:
            cerrar_proceso(st)

    def cargar_url(st, url):
        liberar_semaforo_slot(st)
        st["chequeos"] = 0
        st["url_pagina_actual"] = url
        st["token"] += 1
        tok = st["token"]

        def _marcar_portal_caido():
            st["portal_caido"] = True
            with _LOCK_CACHE_PORTAL:
                if not cache_portal.get("portal_caido"):
                    cache_portal["portal_caido"] = MSG_PORTAL_CAIDO

        def _intentar_adquirir_y_cargar():
            if estado_global["listo"] or st.get("token") != tok or not st.get("activo"):
                return
            dl_proc = st.get("deadline_proceso")
            if dl_proc is not None and time.time() >= dl_proc:
                _marcar_portal_caido()
                manejar_fallo_intento(st, MSG_PORTAL_CAIDO)
                return
            if not _SEMAFORO_CONSULTAS_RAMA.acquire(blocking=False):
                QTimer.singleShot(50, _intentar_adquirir_y_cargar)
                return
            st["slot_semaforo"] = True
            timeout_eff_ms = timeout_carga_ms
            if dl_proc is not None:
                restante_ms = int(max(0.0, dl_proc - time.time()) * 1000)
                if restante_ms <= 0:
                    liberar_semaforo_slot(st)
                    _marcar_portal_caido()
                    manejar_fallo_intento(st, MSG_PORTAL_CAIDO)
                    return
                timeout_eff_ms = min(timeout_eff_ms, restante_ms)
            st["page"].load(QUrl(url))
            QTimer.singleShot(
                timeout_eff_ms,
                lambda: manejar_fallo_intento(st, f"Tiempo de carga excedido ({max(1, int(round(timeout_eff_ms / 1000.0)))}s)")
                if st.get("token") == tok and not estado_global["listo"] and st.get("activo")
                else None,
            )

        _intentar_adquirir_y_cargar()

    def lanzar_intento(st):
        if estado_global["listo"] or not st.get("activo") or st.get("proc") is None:
            verificar_fin_global()
            return
        reiniciar_estado_consulta_query(st)
        st["intento"] += 1
        fase = fase_actual(st)
        q = st["query_actual"]
        url = _url_busqueda(url_base, q, delta=DELTA_BUSQUEDA)
        st["urls_fase"].add(url)
        etq = f"{fase}:rescate" if st["es_rescate"] else fase
        print(f"[rama] fase={etq} intento={st['intento']} pag={st['pagina']} -> {q}", file=sys.stderr)
        cargar_url(st, url)

    def iniciar_consulta_search(st, q, es_rescate=False):
        st["intento"] = 0
        st["query_actual"] = q
        st["es_rescate"] = es_rescate
        st["consulta_inicio_mono"] = time.monotonic()
        st["consulta_inicio_ts"] = _ts_bitacora()
        st["consulta_registrada"] = False
        lanzar_intento(st)

    def _lanzar_busqueda_fase_search(st):
        if estado_global["listo"] or not st.get("activo") or st.get("proc") is None:
            return
        proc_actual = st["proc"]
        rad = str(proc_actual["radicado"]).strip()
        fase = fase_actual(st)
        if fase == "largo":
            q = re.sub(r"\D", "", rad)
        elif fase == "corto":
            q = '"' + rad_corto(rad) + '"'
        else:
            q = frase_apellidos(proc_actual)
        iniciar_consulta_search(st, q, es_rescate=False)

    def _al_terminar_corto_async(slot_id, tok_async, rad_esperado, res_acotado):
        if estado_global["listo"] or slot_id < 0 or slot_id >= len(slots):
            return
        st = slots[slot_id]
        if not st.get("activo") or st.get("proc") is None:
            return
        rad_actual = str(st["proc"].get("radicado") or "").strip()
        if (
            st.get("async_tok") != tok_async
            or str(rad_esperado or "").strip() != rad_actual
            or fase_actual(st) != "corto"
        ):
            return
        if isinstance(res_acotado, dict) and res_acotado.get("soportado") and res_acotado.get("ok"):
            if "corto" not in st["fases_verificadas"]:
                st["fases_verificadas"].append("corto")
            st["confirmados"] = _fusionar_items(st["confirmados"], res_acotado.get("confirmados") or [])
            st["posibles"] = _fusionar_items(st["posibles"], res_acotado.get("posibles") or [])
            st.setdefault("pdfs_ocr_pendientes", []).extend(
                _sanitizar_pdfs_ocr_pendientes(res_acotado.get("pdfs_ocr_pendientes"))
            )
            metrica = {
                "modo": "portal_inicio_acotado",
                "desde": res_acotado.get("_desde_proc", ""),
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
            avanzar_fase(st)
            return
        if (
            isinstance(res_acotado, dict)
            and res_acotado.get("soportado")
            and not res_acotado.get("ok")
            and (res_acotado.get("portal_caido") or any(f == "largo" for f, _ in st["fases_error"]))
        ):
            if res_acotado.get("portal_caido"):
                st["portal_caido"] = True
                with _LOCK_CACHE_PORTAL:
                    if not cache_portal.get("portal_caido"):
                        cache_portal["portal_caido"] = MSG_PORTAL_CAIDO
                st["fases_error"].append(("corto", res_acotado.get("error") or MSG_PORTAL_CAIDO))
                cerrar_proceso(st)
                return
            st["fases_error"].append(("corto", res_acotado.get("error") or "Fallo consultando /inicio."))
            avanzar_fase(st)
            return
        if isinstance(res_acotado, dict) and res_acotado.get("waf_o_html_invalido"):
            st["waf_o_html_invalido"] = True
            st["fases_error"].append(("corto", res_acotado.get("error") or MSG_INICIO_WAF_O_HTML))
            _lanzar_busqueda_fase_search(st)
            return
        _lanzar_busqueda_fase_search(st)

    puente_async.terminado.connect(_al_terminar_corto_async)

    def iniciar_fase(st):
        if estado_global["listo"] or not st.get("activo") or st.get("proc") is None:
            verificar_fin_global()
            return
        if st.get("portal_caido") or (st.get("deadline_proceso") is not None and time.time() >= st["deadline_proceso"]):
            st["portal_caido"] = True
            with _LOCK_CACHE_PORTAL:
                if not cache_portal.get("portal_caido"):
                    cache_portal["portal_caido"] = MSG_PORTAL_CAIDO
            if not st["fases_error"]:
                st["fases_error"].append((fase_actual(st) or "portal", MSG_PORTAL_CAIDO))
            cerrar_proceso(st)
            return
        proc_actual = st["proc"]
        fase = fase_actual(st)
        desde_proc = _desde_proceso(proc_actual, fecha_inicio_global)
        st["items_fase"] = []
        st["items_query_actual"] = []
        st["queries_pendientes"] = []
        st["rescate_encolado"] = False
        st["primaria_truncada_info"] = None
        st["errores_rescate_fase"] = []

        if fase == "corto":
            st["async_tok"] += 1
            tok_async = st["async_tok"]
            sid = st["slot_id"]
            rad_esperado = str(proc_actual.get("radicado") or "").strip()
            dl_proc = st.get("deadline_proceso")

            def _tarea_corto():
                try:
                    r = consultar_corto_portal_acotado(
                        proc_actual, desde_proc, url_inicio, cache_portal, deadline_pared=dl_proc
                    )
                    if isinstance(r, dict):
                        r["_desde_proc"] = desde_proc
                except Exception as exc:
                    r = {
                        "soportado": True,
                        "ok": False,
                        "portal_caido": _es_fallo_red_o_timeout(exc),
                        "error": str(exc),
                    }
                puente_async.terminado.emit(sid, tok_async, rad_esperado, r)

            executor.submit(_tarea_corto)
            return

        _lanzar_busqueda_fase_search(st)

    def iniciar_radicado(st):
        liberar_semaforo_slot(st)
        st["async_tok"] = int(st.get("async_tok", 0) or 0) + 1
        if estado_global["listo"] or estado_global["cola_idx"] >= len(procesos):
            st["activo"] = False
            st["proc"] = None
            verificar_fin_global()
            return
        proc_actual = procesos[estado_global["cola_idx"]]
        estado_global["cola_idx"] += 1
        st["activo"] = True
        st["proc"] = proc_actual
        st["fases_plan"] = planificar_fases(proc_actual)
        st["fase_pos"] = 0
        st["confirmados"] = []
        st["posibles"] = []
        st["fases_verificadas"] = []
        st["fases_error"] = []
        st["fases_truncadas"] = []
        st["pdfs_ocr_pendientes"] = []
        st["metricas_fases"] = {}
        st["consulta_inicio_ts"] = ""
        st["consulta_registrada"] = False
        st["portal_caido"] = False
        st["deadline_proceso"] = min(time.time() + presupuesto_proc_eff, deadline_pared)
        if not st["fases_plan"]:
            cerrar_proceso(st)
            return
        iniciar_fase(st)

    def manejar_fallo_intento(st, motivo):
        liberar_semaforo_slot(st)
        if estado_global["listo"] or not st.get("activo") or st.get("proc") is None:
            return
        dl_proc = st.get("deadline_proceso")
        presupuesto_agotado = dl_proc is not None and time.time() >= dl_proc
        if st.get("portal_caido") or presupuesto_agotado:
            st["portal_caido"] = True
            with _LOCK_CACHE_PORTAL:
                if not cache_portal.get("portal_caido"):
                    cache_portal["portal_caido"] = MSG_PORTAL_CAIDO
            registrar_fin_consulta_slot(st, "timeout", nivel="ERROR")
            st["items_query_actual"] = []
            st["queries_pendientes"] = []
            st["fases_error"].append((fase_actual(st) or "portal", MSG_PORTAL_CAIDO))
            cerrar_proceso(st)
            return
        total_intentos_max = MAX_REINTENTOS_FASE_PORTAL + 1
        espera_ms = _espera_reintento_ms(st["intento"]) if st["intento"] < total_intentos_max else 0
        cabe_reintento = dl_proc is None or (time.time() + (espera_ms / 1000.0) + 0.5) < dl_proc
        if st["intento"] < total_intentos_max and cabe_reintento:
            st["token"] += 1
            tok = st["token"]
            QTimer.singleShot(
                espera_ms,
                lambda: lanzar_intento(st)
                if st.get("token") == tok and not estado_global["listo"] and st.get("activo")
                else None,
            )
        else:
            fase = fase_actual(st)
            proc_actual = st["proc"]
            es_to = "tiempo" in str(motivo).lower() or "timeout" in str(motivo).lower()
            res_err_lbl = "timeout" if es_to else f"error: {str(motivo)[:120]}"
            if fase == "nombre" and _puede_degradar_error_nombre(
                proc_actual, st["fases_plan"], st["fases_verificadas"], st["fases_error"]
            ):
                registrar_fin_consulta_slot(st, f"degradada ({res_err_lbl})", nivel="WARN")
                if st["es_rescate"] and st["queries_pendientes"]:
                    st["items_query_actual"] = []
                    st.setdefault("errores_rescate_fase", []).append(
                        f"{st['query_actual']}: {motivo} tras {total_intentos_max} intentos."
                    )
                    sig_q = st["queries_pendientes"].pop(0)
                    iniciar_consulta_search(st, sig_q, es_rescate=True)
                    return
                parciales = _fusionar_items(st.get("items_fase", []), st.get("items_query_actual", []))
                con_rad, posibles = filtrar_por_nombre(parciales, proc_actual)
                st["confirmados"] = _fusionar_items(
                    st["confirmados"],
                    [_etiquetar_item_fase(it, "nombre", proc_actual) for it in con_rad],
                )
                st["posibles"] = _fusionar_items(st["posibles"], posibles)
                metrica_nombre = dict(st["metricas_fases"].get("nombre") or {})
                metrica_nombre["degradada"] = True
                metrica_nombre["motivo"] = f"{motivo} tras {total_intentos_max} intentos; fases de radicado verificadas."
                st["metricas_fases"]["nombre"] = metrica_nombre
                st["items_query_actual"] = []
                avanzar_fase(st)
                return
            registrar_fin_consulta_slot(st, res_err_lbl, nivel="ERROR")
            st["items_query_actual"] = []
            if st["es_rescate"]:
                st.setdefault("errores_rescate_fase", []).append(
                    f"{st['query_actual']}: {motivo} tras {total_intentos_max} intentos."
                )
                if st["queries_pendientes"]:
                    sig_q = st["queries_pendientes"].pop(0)
                    iniciar_consulta_search(st, sig_q, es_rescate=True)
                    return
                finalizar_fase_actual(st)
                return
            st["fases_error"].append((fase_actual(st), f"{motivo} tras {total_intentos_max} intentos."))
            avanzar_fase(st)

    def programar_chequeo(st, tok, espera_ms):
        if estado_global["listo"] or not st.get("activo") or st.get("proc") is None:
            return
        proc_actual = st["proc"]
        rad = str(proc_actual["radicado"]).strip()
        fase = fase_actual(st)
        toks = tokens_partes(proc_actual) if fase in ("corto", "nombre") else []
        modo = "completo" if fase == "largo" else fase
        script = f"({JS_INSPECCIONAR})({json.dumps(rad)}, {json.dumps(toks)}, {json.dumps(modo)}, {int(st['pagina'])})"
        QTimer.singleShot(
            espera_ms,
            lambda: st["page"].runJavaScript(script, lambda raw: al_inspeccionar(st, tok, raw))
            if st.get("token") == tok and not estado_global["listo"] and st.get("activo") and shiboken6.isValid(st["page"])
            else None,
        )

    def finalizar_fase_actual(st):
        proc_actual = st["proc"]
        fase = fase_actual(st)
        items_totales = st["items_fase"]
        if fase not in st["fases_verificadas"]:
            st["fases_verificadas"].append(fase)
        if st["primaria_truncada_info"]:
            st["fases_truncadas"].append(st["primaria_truncada_info"])
        if fase == "largo":
            st["confirmados"] = _fusionar_items(
                st["confirmados"],
                [_etiquetar_item_fase(it, "largo", proc_actual) for it in items_totales],
            )
        elif fase == "corto":
            fmt = str(proc_actual.get("formato", "auto")).lower()
            elegidos, pos_corto = elegir_por_corto(
                items_totales, len(tokens_partes(proc_actual)), fmt, proc=proc_actual, devolver_posibles=True
            )
            metrica_corto = st["metricas_fases"].get("corto") or {}
            print(
                f"[rama] corto (search): {len(items_totales)} candidatos "
                f"({metrica_corto.get('revisados', st['raw_leidos_query'])}/{metrica_corto.get('portal_total', st['total_query'])} leídos) "
                f"en {metrica_corto.get('paginas', st['pagina'])} pág(s), {len(elegidos)} confirmados"
                f"{' [PARCIAL]' if st['primaria_truncada_info'] else ''}",
                file=sys.stderr,
            )
            st["confirmados"] = _fusionar_items(
                st["confirmados"],
                [_etiquetar_item_fase(it, "corto", proc_actual, despacho_confirmado=True) for it in elegidos],
            )
            if pos_corto:
                st["posibles"] = _fusionar_items(
                    st["posibles"],
                    [
                        _etiquetar_item_fase(dict(it, posible=True), "corto", proc_actual, despacho_confirmado=False)
                        for it in pos_corto
                    ],
                )
        else:
            con_rad, solo_nom = filtrar_por_nombre(items_totales, proc_actual)
            st["confirmados"] = _fusionar_items(
                st["confirmados"],
                [_etiquetar_item_fase(it, "nombre", proc_actual) for it in con_rad],
            )
            st["posibles"] = _fusionar_items(st["posibles"], solo_nom)
        avanzar_fase(st)

    def cerrar_consulta_actual(st, next_url, total, cero):
        liberar_semaforo_slot(st)
        proc_actual = st["proc"]
        fase = fase_actual(st)
        tenia_items_q = bool(st.get("items_query_actual"))
        if st.get("items_query_actual"):
            st["items_fase"] = _fusionar_items(st["items_fase"], st["items_query_actual"])
            st["items_query_actual"] = []
        quedan_paginas = bool(next_url and next_url not in st["urls_fase"] and not cero)
        if fase == "corto" and isinstance(total, int) and st["raw_leidos_query"] >= total:
            quedan_paginas = False
        faltan_resultados = isinstance(total, int) and total > st["raw_leidos_query"] and not cero
        query_truncada = (quedan_paginas or faltan_resultados) and not st["corte_fecha_query"]

        res_consulta = (
            "truncada"
            if query_truncada
            else ("ok_con_resultados" if (tenia_items_q or st["items_fase"]) else "ok_sin_resultados")
        )
        registrar_fin_consulta_slot(st, res_consulta, nivel="WARN" if query_truncada else "INFO")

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
            iniciar_consulta_search(st, sig_q, es_rescate=True)
            return
        finalizar_fase_actual(st)

    def al_inspeccionar(st, tok, raw):
        if estado_global["listo"] or st.get("token") != tok or not st.get("activo") or st.get("proc") is None:
            return
        try:
            info = json.loads(raw or "{}")
        except Exception:
            info = {}

        if info.get("es_error"):
            manejar_fallo_intento(st, "El portal devolvió un error HTTP o de servidor")
            return

        proc_actual = st["proc"]
        desde_proc = _desde_proceso(proc_actual, fecha_inicio_global)
        fase = fase_actual(st)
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
            liberar_semaforo_slot(st)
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
                cerrar_consulta_actual(st, next_url, total, cero)
                return

            if puede_paginar and not cero:
                st["urls_fase"].add(next_url)
                st["pagina"] += 1
                print(f"[rama] fase={fase} paginando -> pág {st['pagina']}", file=sys.stderr)
                cargar_url(st, next_url)
                return
            cerrar_consulta_actual(st, next_url, total, cero)
            return

        st["chequeos"] += 1
        if st["chequeos"] < 6:
            programar_chequeo(st, tok, 1200)
        else:
            liberar_semaforo_slot(st)
            if cero and tiene_ui and not es_error:
                cerrar_consulta_actual(st, next_url, total, cero)
                return
            if cero and (not tiene_ui or es_error):
                manejar_fallo_intento(st, "Respuesta vacía o bloqueo del portal (/search sin UI válida)")
                return
            if fase == "largo" and info.get("raw_rad_hit"):
                manejar_fallo_intento(st, "El radicado apareció en la página pero el formato HTML de resultados cambió")
                return
            if tiene_ui and isinstance(total, int) and total > 0:
                if puede_paginar:
                    st["urls_fase"].add(next_url)
                    st["pagina"] += 1
                    cargar_url(st, next_url)
                    return
                cerrar_consulta_actual(st, next_url, total, cero)
                return
            if isinstance(total, int) and total > 0:
                manejar_fallo_intento(st, f"El portal informó {total} resultados, pero no se pudieron leer elementos DOM")
            else:
                manejar_fallo_intento(st, "El buscador del portal no terminó de renderizar")

    def crear_handler_carga(st):
        def _al_cargar(ok):
            if estado_global["listo"] or not st.get("activo") or st.get("proc") is None:
                return
            tok = st["token"]
            if not ok:
                manejar_fallo_intento(st, "Fallo de red o conexión rechazada por el servidor")
                return
            programar_chequeo(st, tok, 350)
        return _al_cargar

    handlers_carga = []
    for sid in range(cupo):
        pg = QWebEnginePage(profile)
        paginas_creadas.append(pg)
        st_slot = _nuevo_estado_slot(sid, pg)
        slots.append(st_slot)
        h_carga = crear_handler_carga(st_slot)
        handlers_carga.append((pg, h_carga))
        pg.loadFinished.connect(h_carga)

    deadline_env = _leer_deadline_pared_env()
    tope_rel_s = max(600.0, 240.0 * max(1, len(procesos)))
    if deadline_env is not None:
        deadline_pared = deadline_env
        tope_ms = max(1, int(max(0.0, deadline_pared - time.time()) * 1000))
    else:
        deadline_pared = time.time() + tope_rel_s
        tope_ms = int(tope_rel_s * 1000)

    watchdog_pared = QTimer()
    watchdog_pared.setInterval(5000)

    def _check_pared():
        if time.time() >= deadline_pared:
            terminar()

    watchdog_pared.timeout.connect(_check_pared)
    watchdog_pared.start()
    QTimer.singleShot(tope_ms, terminar)
    try:
        if time.time() >= deadline_pared:
            terminar()
        else:
            for st_slot in slots:
                iniciar_radicado(st_slot)
            if not estado_global["listo"]:
                app.exec()
        res = dict(estado_global["res"])
    finally:
        estado_global["listo"] = True
        try:
            watchdog_pared.stop()
        except Exception:
            pass
        for st_slot in slots:
            liberar_semaforo_slot(st_slot)
        try:
            executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        for pg, h_carga in handlers_carga:
            try:
                pg.loadFinished.disconnect(h_carga)
            except Exception:
                pass
        slots.clear()
        _destruir_webengine(paginas_creadas, profile, app)
        paginas_creadas.clear()
        profile = None
    if incluir_revision_despacho and time.time() < deadline_pared and not cache_portal.get("portal_caido"):
        rev_desp = revisar_estados_por_despacho(
            procesos,
            url_inicio=url_inicio,
            cache_portal=cache_portal,
            deadline_pared=deadline_pared,
        )
        fusionar_resultados_despacho(
            res,
            rev_desp.get("por_radicado") or {},
            errores_por_radicado=rev_desp.get("errores_por_radicado") or {},
        )
    return res


_OCR_PENDIENTES_TTL_DIAS = 14
_OCR_PENDIENTES_MAX_BYTES = 50 * 1024 * 1024


def _podar_ocr_pendientes(
    carpeta,
    proteger="",
    ttl_dias=None,
    max_bytes=None,
):
    """Elimina PDFs de ocr_pendientes con > ttl_dias y luego los más antiguos si supera max_bytes."""
    try:
        if ttl_dias is None:
            ttl_dias = _OCR_PENDIENTES_TTL_DIAS
        if max_bytes is None:
            max_bytes = _OCR_PENDIENTES_MAX_BYTES
        protegido = os.path.abspath(proteger) if proteger else ""
        ahora = time.time()
        ttl_seg = max(0, ttl_dias) * 86400
        archivos = []
        for nombre in os.listdir(carpeta):
            if not nombre.lower().endswith(".pdf"):
                continue
            ruta = os.path.join(carpeta, nombre)
            if not os.path.isfile(ruta):
                continue
            try:
                st = os.stat(ruta)
            except OSError:
                continue
            archivos.append((st.st_mtime, st.st_size, os.path.abspath(ruta)))

        restantes = []
        total = 0
        for mtime, tam, ruta_abs in archivos:
            if ruta_abs != protegido and ttl_seg > 0 and (ahora - mtime) > ttl_seg:
                try:
                    os.remove(ruta_abs)
                    continue
                except OSError:
                    pass
            restantes.append((mtime, tam, ruta_abs))
            total += tam

        if max_bytes > 0 and total > max_bytes:
            restantes.sort(key=lambda it: (it[0], it[2]))
            for mtime, tam, ruta_abs in restantes:
                if total <= max_bytes:
                    break
                if ruta_abs == protegido:
                    continue
                try:
                    os.remove(ruta_abs)
                    total -= tam
                except OSError:
                    pass
    except OSError:
        pass


def _guardar_pdf_ocr_pendiente(raw_pdf):
    """Guarda un PDF pendiente de OCR en runtime/ocr_pendientes/<sha256>.pdf (solo hash, sin nombres de partes)."""
    if not raw_pdf:
        return ""
    tmp = ""
    try:
        datos = bytes(raw_pdf)
        if not datos:
            return ""
        digest = hashlib.sha256(datos).hexdigest()
        carpeta = os.path.join(BASE, "runtime", "ocr_pendientes")
        os.makedirs(carpeta, exist_ok=True)
        destino = os.path.join(carpeta, f"{digest}.pdf")
        if not os.path.isfile(destino):
            tmp = f"{destino}.tmp.{os.getpid()}"
            with open(tmp, "wb") as f_out:
                f_out.write(datos)
            plataforma.reemplazar_atomico(tmp, destino)
            tmp = ""
        _podar_ocr_pendientes(carpeta, proteger=destino)
        return destino
    except Exception:
        return ""
    finally:
        if tmp:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass


def _sanitizar_pdfs_ocr_pendientes(items):
    """Conserva solo metadatos operativos mínimos de PDFs con OCR pendiente (sin titulo, enlace ni nombres de partes)."""
    salida = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        reg = {
            "paginas": int(it.get("paginas") or 0),
            "motivo": str(it.get("motivo") or "tamano").strip(),
        }
        if it.get("radicado"):
            reg["radicado"] = str(it.get("radicado")).strip()
        if it.get("ruta"):
            reg["ruta"] = str(it.get("ruta")).strip()
        salida.append(reg)
    return salida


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
            estado_prev = str(p.get("estado_consulta") or "").strip()
            rev_prev = str(p.get("ultima_revision") or "").strip()
            verif_prev = str(p.get("ultima_verificacion") or "").strip()
            if not verif_prev and estado_prev in ("ok_con_resultados", "ok_sin_resultados", "posible_coincidencia") and rev_prev:
                verif_prev = rev_prev
                p["ultima_verificacion"] = verif_prev

            hallados = res["items"]

            if estado == "error_portal":
                fallos = int(p.get("fallos_consecutivos", 0) or 0) + 1
                desde_no_verif = str(p.get("sin_verificar_desde") or verif_prev or hora).strip()
                p["fallos_consecutivos"] = fallos
                p["sin_verificar_desde"] = desde_no_verif
                p["ultimo_intento_fallido"] = hora
                p["detalle_estado"] = res["detalle"]
                p["fases_verificadas"] = res.get("fases_verificadas") or []
                p.pop("fases_truncadas", None)
                p["degradado"] = True
                p["causa_degradacion"] = res.get("detalle") or "Sin respuesta confirmada del portal."
                if fallos >= UMBRAL_FALLOS_SIN_CONFIRMAR:
                    p["sin_confirmar"] = True
                    p["estado_consulta"] = "error_portal"
                    p["ultima_revision"] = hora
                    errores_portal.append(f"{p.get('nombre', rad)} (no se verifica desde {desde_no_verif})")
                else:
                    p["sin_confirmar"] = False
                    p["estado_consulta"] = "reintento_pendiente"
                continue

            p["ultima_revision"] = hora
            p["estado_consulta"] = estado
            p["detalle_estado"] = res["detalle"]
            p["fases_verificadas"] = res.get("fases_verificadas") or []
            p["causa_parcial"] = str(res.get("causa_parcial") or "").strip()
            p["presupuesto_agotado"] = bool(res.get("presupuesto_agotado"))
            fases_trunc = res.get("fases_truncadas") or []
            if fases_trunc:
                p["fases_truncadas"] = fases_trunc
            else:
                p.pop("fases_truncadas", None)
            ocr_pend = _sanitizar_pdfs_ocr_pendientes(res.get("pdfs_ocr_pendientes"))
            if ocr_pend:
                p["pdfs_ocr_pendientes"] = ocr_pend
            else:
                p.pop("pdfs_ocr_pendientes", None)
            p["fallos_consecutivos"] = 0
            p["sin_confirmar"] = False
            if estado != "revision_parcial":
                p["ultima_verificacion"] = hora
                p.pop("sin_verificar_desde", None)
            p.pop("ultimo_intento_fallido", None)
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

            prev_det_hist = {
                ((h.get("fecha_iso") or ""), (h.get("titulo") or "")): str(h.get("fecha_detectada") or "")[:10]
                for h in (p.get("historial_portal") or [])
                if isinstance(h, dict) and h.get("fecha_detectada")
            }
            hallados_norm = []
            rad_dest_dig = re.sub(r"\D", "", str(rad or ""))
            cod12_dest = rad_dest_dig[:12] if len(rad_dest_dig) >= 12 else ""
            perfil_dest = perfil_despacho(p)
            for item in hallados[:8]:
                item_copy = dict(item)
                rad_item_dig = re.sub(r"\D", "", str(item_copy.get("radicado") or ""))
                if rad_dest_dig and rad_item_dig:
                    if len(rad_dest_dig) >= 23 and len(rad_item_dig) >= 23 and rad_item_dig[:23] != rad_dest_dig[:23]:
                        continue
                    if cod12_dest and len(rad_item_dig) >= 12 and rad_item_dig[:12] != cod12_dest:
                        continue
                if item_copy.get("despacho"):
                    dn_item = _norm(item_copy["despacho"])
                    dd_item = re.sub(r"\D", "", dn_item)
                    if cod12_dest:
                        conflicto_cod_item = False
                        for mc in re.findall(r"(?<!\d)(?:\d[\s\-]?){12,23}(?!\d)", dn_item):
                            dc = re.sub(r"\D", "", mc)
                            if len(dc) >= 12 and dc[:12] != cod12_dest:
                                conflicto_cod_item = True
                                break
                        if conflicto_cod_item:
                            continue
                    if _tiene_conflicto_despacho(dn_item, dd_item, perfil_dest):
                        continue
                fecha_val = _validar_fecha_iso(item_copy.get("fecha_iso") or "")
                fecha_conocida = bool(fecha_val)
                titulo_item = item_copy.get("titulo") or ""
                fecha_det = str(
                    item_copy.get("fecha_detectada")
                    or prev_det_hist.get((fecha_val, titulo_item))
                    or hoy
                )[:10]
                item_copy["fecha_iso"] = fecha_val
                item_copy["fecha_publicacion_conocida"] = fecha_conocida
                item_copy["fecha_detectada"] = fecha_det
                item_copy["fecha_publicacion"] = fecha_val
                item_copy["fecha_deteccion"] = fecha_det
                retraso = dias_habiles_retraso(fecha_val, fecha_det) if fecha_val else 0
                item_copy["retraso_dias"] = retraso
                if not fecha_val:
                    item_copy["rotulo_fecha"] = f"fecha de publicación desconocida · detectada {fecha_det}"
                elif retraso > 1:
                    item_copy["rotulo_fecha"] = f"Detectada con {retraso} días de retraso"
                item_copy.update(_metadatos_verificacion_publicacion(item_copy, p, res, hora or hoy))
                hallados_norm.append(item_copy)

            # Merge acumulativo deduplicado de historial_portal (nunca borrar publicaciones previas confirmadas)
            avances_nuevos, hallazgos_historicos = _clasificar_avances_proceso(p, hallados_norm)
            hist_acumulado = _fusionar_historial_portal(p.get("historial_portal") or [], hallados_norm)
            p["historial_portal"] = hist_acumulado
            if hist_acumulado:
                ultimo_av = _resumen_ultimo_avance(hist_acumulado[0])
                p["ultimo_avance_confirmado"] = ultimo_av
                if ultimo_av and ultimo_av.get("fecha_iso"):
                    p["ultima_fecha_confirmada"] = ultimo_av["fecha_iso"]
            p["avances_nuevos"] = avances_nuevos
            p["hallazgos_historicos"] = hallazgos_historicos
            if hallados_norm:
                visibles = [
                    v for v in (p.get("ultimas_publicaciones_visibles") or [])
                    if isinstance(v, dict) and v.get("despacho_confirmado") is True
                ]
                claves_visibles = {(v.get("fecha"), v.get("archivo")) for v in visibles if isinstance(v, dict)}
                items_por_clave = {
                    (item.get("fecha_iso") or "", item.get("titulo") or ""): item
                    for item in hallados_norm[:5]
                }
                for visible in visibles:
                    if isinstance(visible, dict):
                        clave_v = (visible.get("fecha") or "", visible.get("archivo") or "")
                        if clave_v in items_por_clave:
                            item_match = items_por_clave[clave_v]
                            meta_verif = _metadatos_verificacion_publicacion(item_match, p, res, hora or hoy)
                            visible["vigente"] = True
                            visible["fecha_consulta"] = hoy
                            visible.setdefault("fecha_detectada", item_match["fecha_detectada"])
                            visible["fecha_publicacion_conocida"] = item_match["fecha_publicacion_conocida"]
                            visible.update(meta_verif)
                            if item_match.get("numero_estado") and not visible.get("numero_estado"):
                                visible["numero_estado"] = item_match["numero_estado"]
                            if item_match.get("fecha_auto") and not visible.get("fecha_auto"):
                                visible["fecha_auto"] = item_match["fecha_auto"]
                nuevos_visibles = []
                for item in hallados_norm[:5]:
                    fecha_item = item.get("fecha_iso") or ""
                    titulo_item = item.get("titulo") or ""
                    if (fecha_item, titulo_item) not in claves_visibles:
                        meta_verif = _metadatos_verificacion_publicacion(item, p, res, hora or hoy)
                        nuevo_vis = {
                            "fecha": fecha_item,
                            "descripcion": (item.get("texto") or titulo_item)[:160],
                            "archivo": titulo_item,
                            "vigente": True,
                            "fecha_consulta": hoy,
                            "fecha_detectada": item["fecha_detectada"],
                            "fecha_publicacion_conocida": item["fecha_publicacion_conocida"],
                            **meta_verif,
                        }
                        if item.get("numero_estado"):
                            nuevo_vis["numero_estado"] = item["numero_estado"]
                        if item.get("fecha_auto"):
                            nuevo_vis["fecha_auto"] = item["fecha_auto"]
                        if "tiene_providencia_suelta" in item:
                            nuevo_vis["tiene_providencia_suelta"] = bool(item["tiene_providencia_suelta"])
                        nuevos_visibles.append(nuevo_vis)
                if nuevos_visibles:
                    p["ultimas_publicaciones_visibles"] = (nuevos_visibles + visibles)[:6]
                else:
                    p["ultimas_publicaciones_visibles"] = visibles[:6]
            elif estado == "ok_sin_resultados":
                visibles_verificados = []
                for visible in p.get("ultimas_publicaciones_visibles") or []:
                    if isinstance(visible, dict) and visible.get("despacho_confirmado") is True:
                        visible["vigente"] = False
                        visible["fecha_consulta"] = hoy
                        visibles_verificados.append(visible)
                p["ultimas_publicaciones_visibles"] = visibles_verificados
            else:
                p["ultimas_publicaciones_visibles"] = [
                    v for v in (p.get("ultimas_publicaciones_visibles") or [])
                    if isinstance(v, dict) and v.get("despacho_confirmado") is True
                ]

            # Solo avances reales nuevos (nunca hallazgos históricos anteriores a la última actuación conocida)
            recientes = []
            for item in avances_nuevos:
                fecha_ref = item.get("fecha_iso") or item.get("fecha_detectada") or ""
                es_estado_desp_activo = (
                    item.get("origen") == "estado_despacho"
                    and p.get("activo", True) is not False
                )
                if es_estado_desp_activo or (fecha_ref and fecha_ref >= desde):
                    recientes.append(item)
            novedades_verificadas = [
                n for n in (p.get("novedades") or [])
                if isinstance(n, dict) and n.get("despacho_confirmado") is True
            ]
            p["novedades"] = novedades_verificadas
            ya_registradas = {(n.get("titulo"), n.get("fecha_iso") or "") for n in novedades_verificadas}
            for item in recientes:
                clave_nov = (item["titulo"], item.get("fecha_iso") or "")
                if clave_nov not in ya_registradas:
                    ya_registradas.add(clave_nov)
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
    if not _LOCK_REVISION_MEMORIA.acquire(blocking=False):
        return
    candado_rev = None
    try:
        os.makedirs(os.path.dirname(RUTA_LOCK_REVISION) or ".", exist_ok=True)
        candado_rev = open(RUTA_LOCK_REVISION, "a+", encoding="utf-8")
        try:
            plataforma.bloquear(candado_rev, no_bloquear=True)
        except (BlockingIOError, OSError):
            candado_rev.close()
            candado_rev = None
            return
        _ejecutar_main_bloqueado(argv)
    finally:
        if candado_rev is not None:
            try:
                plataforma.desbloquear(candado_rev)
            except Exception:
                pass
            candado_rev.close()
        _LOCK_REVISION_MEMORIA.release()


def _ejecutar_main_bloqueado(argv=None):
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
            or p.get("estado_consulta") in ("error_portal", "reintento_pendiente", "revision_parcial")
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
        if (resultados.get(rad) or {}).get("estado") in ("error_portal", "revision_parcial", "reintento_pendiente")
        or bool((resultados.get(rad) or {}).get("pdfs_ocr_pendientes"))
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

    try:
        import vigilancia_rama as _vr
        novedades_res = []
        for rad_c, res_c in (resultados or {}).items():
            for it_c in (res_c.get("nuevos") or res_c.get("items") or []):
                if isinstance(it_c, dict) and (it_c.get("nuevo") or res_c.get("nuevos")):
                    novedades_res.append({
                        "fecha_iso": it_c.get("fecha_iso") or it_c.get("fecha") or "",
                        "titulo": it_c.get("titulo") or it_c.get("actuacion") or "Publicación procesal",
                        "proceso": str(rad_c),
                    })
        parciales_res = []
        for p_txt in parciales:
            p_str = str(p_txt or "").strip()
            m_par = re.match(r"^(.+?)\s*\((.+)\)\s*$", p_str)
            if m_par:
                nom_p = m_par.group(1).strip()
                det_p = m_par.group(2).strip()
            else:
                nom_p = p_str
                det_p = ""
            det_low = det_p.lower()
            if "tesseract" in det_low or "sin motor ocr" in det_low or "motor ocr" in det_low:
                mot_p = "PDF escaneado sin OCR disponible (falta Tesseract en este equipo)"
            elif "ocr" in det_low or "escanead" in det_low:
                mot_p = det_p if "ocr" in det_low else "PDF(s) pendiente(s) de OCR"
            else:
                mot_p = _vr.limpiar_jerga_detalle_rama(det_p)
            parciales_res.append({"proceso": nom_p, "motivo": mot_p})
        errores_res = [{"proceso": e_txt, "motivo": "No se pudo confirmar la consulta en el portal"} for e_txt in errores_portal]
        for rad_c in radicados_consultados:
            res_c = resultados.get(rad_c) or {}
            if res_c.get("estado") == "error_portal" and not any(str(rad_c) in str(x) for x in errores_portal):
                errores_res.append({"proceso": str(rad_c), "motivo": "Reintento pendiente tras fallo temporal o timeout"})
            elif res_c.get("pdfs_ocr_pendientes") and res_c.get("estado") != "revision_parcial":
                parciales_res.append({"proceso": str(rad_c), "motivo": "PDF(s) omitido(s) por OCR pendiente"})
        resumen = _vr.formatear_resumen_revision(
            hora=hora,
            completos=verificados,
            parciales=parciales_res,
            errores=errores_res,
            novedades=novedades_res,
            sin_cambios=max(0, verificados - len(novedades_res)) if not errores_res and not parciales_res else max(0, verificados - nuevos_totales),
        )
    except Exception:
        if len(errores_portal) == len(procesos):
            resumen = f"Revisión Rama Judicial · {hora} — 0 completos, {len(errores_portal)} sin confirmar"
        elif errores_portal or parciales:
            resumen = f"Revisión Rama Judicial · {hora} — {verificados} completos, {len(parciales)} parcial(es), {len(errores_portal)} sin confirmar"
        else:
            resumen = f"Revisión Rama Judicial · {hora} — {verificados} completos, {nuevos_totales} novedad(es)"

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
