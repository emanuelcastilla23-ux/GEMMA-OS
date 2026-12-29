"""Capas multiplataforma de descarga robusta de providencias judiciales.

Implementa las 4 capas reutilizables desde `descargar_rama.py`:
- Capa 1: Consulta y descarga de solo lectura vía CPNU (`intentar_descarga_cpnu`).
- Capa 2: Detección determinista de tabla vacía, normalización de candidatos DOM
  y extracción de anotaciones `/URI` en PDFs de Estado.
- Capa 3: Adaptación de URLs cloud (SharePoint/OneDrive/Google Drive) y descarga
  HTTP resiliente con escritura atómica compatible con Windows/macOS/Linux.
- Capa 4: Validador multi-formato controlado (PDF `%PDF-` estricto + DOCX/XLSX/ZIP/EML
  controlados) y confinamiento de rutas anti path-traversal.
"""

from __future__ import annotations

import io
import os
import re
import tempfile
import unicodedata
import urllib.error
import urllib.request
import zipfile
from urllib.parse import parse_qsl, unquote, unquote_plus, urlencode, urljoin, urlparse, urlsplit, urlunsplit

import adjuntos_actuaciones
import cpnu_cache
import plataforma
import radicado_flexible

__all__ = [
    "LIBRERIA_PDF_ACTIVA",
    "modo_radicado_es_largo",
    "permitir_match_corto",
    "intentar_descarga_cpnu",
    "tabla_portal_vacia",
    "normalizar_candidatos_dom",
    "extraer_uris_pdf_estado",
    "adaptar_url_descarga_cloud",
    "descargar_url_resiliente",
    "validar_archivo_descargado",
    "validar_identidad_procesal_pdf",
    "confinar_ruta_destino",
]

MAX_BYTES_DESCARGA = 50 * 1024 * 1024
USER_AGENT_DEFECTO = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

_EXT_PERMITIDAS = frozenset({".pdf", ".docx", ".xlsx", ".zip", ".eml"})
_EXT_BLOQUEADAS = frozenset({
    ".exe", ".dll", ".bat", ".cmd", ".com", ".msi", ".scr", ".pif",
    ".ps1", ".vbs", ".js", ".jse", ".sh", ".bash", ".zsh", ".py",
    ".rb", ".pl", ".php", ".jar", ".hta", ".html", ".htm", ".xhtml",
    ".svg", ".xml", ".json",
})
_PATRON_UUID = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.I,
)
_PATRON_URL_ONCLICK = re.compile(
    r"""(?:['"])((?:https?://|/documents/|/[^'"\s<>]+))['"]""",
    re.I,
)
_PATRON_RFC_HEADER = re.compile(
    r"^(?:From|To|Subject|Date|MIME-Version|Message-ID|Content-Type|Return-Path|Delivered-To):\s*\S",
    re.I | re.M,
)
_MARCADORES_TABLA_VACIA = (
    "no data available in table",
    "showing 0 to 0 of 0",
    "ningun dato disponible",
    "mostrando registros del 0 al 0 de un total de 0",
    "mostrando 0 a 0 de 0",
    "no se encontraron registros",
    "no se encontraron resultados",
    "no matching records found",
    "sin registros",
)
_PATRON_CERO_DE_CERO = re.compile(r"\b0\s+de\s+0\b", re.I)
_RUTAS_BASURA = (
    "infografia+publicaciones",
    "utdi_portales_abc",
    "favicon.ico",
    "/c/portal/login",
    "/c/portal/logout",
)
_HOSTS_LOGIN_SIN_DOC = (
    "login.microsoftonline.com",
    "login.live.com",
    "accounts.google.com",
)
_MARCADORES_HTML = (
    "<!doctype html",
    "<html",
    "<head",
    "<body",
    "<script",
    "<title",
    "<meta",
    "<form",
    "<?xml",
)
_PATRON_RAD_23_TEXTO = re.compile(r"(?<!\d)(?:\d[ \t._\-\u00a0]{0,2}){22}\d(?!\d)")
_MEMBRETES_GENERICOS_NORM = (
    "consejo superior de la judicatura",
    "consejo seccional de la judicatura",
    "rama judicial",
    "republica de colombia",
)
_PALABRAS_NO_MUNICIPIO = frozenset({
    "familia", "circuito", "ejecucion", "garantias", "conocimiento", "penas",
    "medidas", "pequenas", "causas", "competencia", "multiple", "oralidad",
    "descongestion", "adolescentes", "restitucion", "tierras", "transito",
    "menores", "trabajo", "seguridad", "social", "municipal", "civil", "penal",
    "laboral", "administrativo", "promiscuo", "instancia", "estado", "justicia",
    "judicatura", "colombia", "nacion", "distrito", "judicial", "sentencias",
    "bienes", "sociedades", "comercio",
})


def modo_radicado_es_largo(proc) -> bool:
    """Retorna True si el expediente está configurado explícitamente en modo 'Largo'."""
    if not isinstance(proc, dict):
        return False
    return str(proc.get("formato") or "").strip().lower() == "largo"


def permitir_match_corto(proc, despacho_confirmado: bool = True) -> bool:
    """Permite match corto solo con despacho confirmado (tabla en detail.jsp sin /search).

    Incluso cuando `formato=='largo'`, muchos despachos nombran adjuntos con formato corto
    (p. ej. `RAD. YYYY-NNNNN. AUTO...pdf`). La prioridad sigue favoreciendo 23 dígitos
    completos y Blindaje 3 (`validar_identidad_procesal_pdf`) valida el PDF descargado.
    """
    return bool(despacho_confirmado)


def _cargar_libreria_pdf():
    """Detecta la librería PDF disponible en el entorno sin romper si falta."""
    for nombre in ("pymupdf", "fitz", "pypdf", "PyPDF2"):
        try:
            mod = __import__(nombre)
            return nombre, mod
        except Exception:
            continue
    return None, None


LIBRERIA_PDF_ACTIVA, _MOD_PDF = _cargar_libreria_pdf()


def _norm_texto(texto: str) -> str:
    s = unicodedata.normalize("NFD", str(texto or "").casefold())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()


def _parece_html(raw: bytes) -> bool:
    if not raw:
        return False
    muestra = raw[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").decode("latin-1", "ignore").lower()
    return any(muestra.startswith(m) for m in _MARCADORES_HTML) or (
        "<html" in muestra and ("<body" in muestra or "<head" in muestra)
    )


def _es_ejecutable_binario(raw: bytes) -> bool:
    if len(raw) < 2:
        return False
    return (
        raw.startswith(b"MZ")
        or raw.startswith(b"\x7fELF")
        or raw.startswith(b"#!")
        or raw.startswith((b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe"))
    )


def _sanitizar_nombre_archivo(nombre: str, defecto: str = "providencia.pdf") -> str:
    limpio = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", "_", str(nombre or "").strip())
    limpio = re.sub(r"\s+", " ", limpio).strip(" ._")
    if not limpio or limpio in (".", ".."):
        return defecto
    return limpio.encode("utf-8")[:180].decode("utf-8", "ignore").rstrip(" ._") or defecto


# ---------------------------------------------------------------------------
# Capa 4: Confinamiento de rutas y validador multi-formato controlado
# ---------------------------------------------------------------------------


def confinar_ruta_destino(carpeta_destino, nombre_archivo) -> str:
    """Resuelve y confina `nombre_archivo` dentro de `carpeta_destino` (anti path-traversal)."""
    carpeta_str = str(carpeta_destino or "").strip()
    nombre_str = str(nombre_archivo or "").strip()
    if not carpeta_str:
        raise ValueError("carpeta_destino vacía.")
    if not nombre_str or "\x00" in nombre_str or nombre_str in (".", ".."):
        raise ValueError("nombre_archivo inválido.")
    if os.path.isabs(nombre_str) or re.match(r"^[a-zA-Z]:[\\/]", nombre_str):
        raise ValueError("Ruta absoluta no permitida en nombre_archivo.")

    # Normaliza separadores Windows en sistemas POSIX para detectar `..\` explícitos.
    partes_crudo = re.split(r"[\\/]+", nombre_str)
    if any(p == ".." for p in partes_crudo):
        raise ValueError("Path traversal detectado en nombre_archivo.")

    base_real = os.path.realpath(os.path.abspath(carpeta_str))
    cand_real = os.path.realpath(os.path.join(base_real, *partes_crudo))

    base_norm = os.path.normcase(base_real)
    cand_norm = os.path.normcase(cand_real)
    try:
        comun = os.path.commonpath([base_norm, cand_norm])
    except ValueError as exc:
        raise ValueError("Ruta destino fuera de carpeta_destino.") from exc

    if comun != base_norm or cand_norm == base_norm:
        raise ValueError("Ruta destino escapa de carpeta_destino.")
    return cand_real


def _validar_zip_office(raw: bytes, ext: str, ct: str) -> tuple[bool, str, str]:
    if not raw.startswith(b"PK\x03\x04") or len(raw) < 30:
        return False, "", "zip_firma_invalida"
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            nombres = set(zf.namelist())
            if not nombres:
                return False, "", "zip_vacio"
    except (zipfile.BadZipFile, OSError, ValueError):
        return False, "", "zip_corrupto"

    if ext == ".docx" or "wordprocessingml" in ct:
        return True, "docx", "ok"
    if ext == ".xlsx" or "spreadsheetml" in ct:
        return True, "xlsx", "ok"
    if "word/document.xml" in nombres:
        return True, "docx", "ok"
    if any(n.startswith("xl/worksheets/") for n in nombres) or "xl/sharedStrings.xml" in nombres:
        return True, "xlsx", "ok"
    return True, "zip", "ok"


def _validar_eml(raw: bytes) -> tuple[bool, str]:
    if len(raw) < 20:
        return False, "eml_muy_corto"
    if b"\x00" in raw[:2048]:
        return False, "eml_binario_invalido"
    if _parece_html(raw):
        return False, "html_rechazado"

    bloque_cab = raw[:4096].decode("latin-1", "ignore")
    cabecera = re.split(r"\r?\n\r?\n", bloque_cab, maxsplit=1)[0]
    coincidencias = {
        m.group(0).split(":", 1)[0].strip().lower()
        for m in _PATRON_RFC_HEADER.finditer(cabecera)
    }
    tiene_base = bool(coincidencias & {"from", "subject", "mime-version"})
    if len(coincidencias) >= 2 and tiene_base:
        return True, "ok"
    return False, "eml_cabeceras_invalidas"


def validar_archivo_descargado(ruta_o_bytes, nombre_sugerido: str = "", content_type: str = "") -> dict:
    """Valida firma real y formato permitido (PDF estricto `%PDF-` + DOCX/XLSX/ZIP/EML)."""
    nombre_eval = str(nombre_sugerido or "").strip()
    if isinstance(ruta_o_bytes, (bytes, bytearray)):
        raw = bytes(ruta_o_bytes)
    else:
        ruta = str(ruta_o_bytes or "")
        if not ruta or not os.path.isfile(ruta):
            return {"ok": False, "valido": False, "formato": "", "motivo": "archivo_no_encontrado", "tamano": 0}
        if not nombre_eval:
            nombre_eval = os.path.basename(ruta)
        try:
            with open(ruta, "rb") as fh:
                raw = fh.read()
        except OSError:
            return {"ok": False, "valido": False, "formato": "", "motivo": "error_lectura", "tamano": 0}

    tam = len(raw)
    if tam == 0:
        return {"ok": False, "valido": False, "formato": "", "motivo": "archivo_vacio", "tamano": 0}

    ext = os.path.splitext(nombre_eval.lower())[1]
    ct = str(content_type or "").split(";", 1)[0].strip().lower()

    if ext in _EXT_BLOQUEADAS:
        return {"ok": False, "valido": False, "formato": ext.lstrip("."), "motivo": "extension_no_permitida", "tamano": tam}
    if _es_ejecutable_binario(raw):
        return {"ok": False, "valido": False, "formato": "ejecutable", "motivo": "ejecutable_rechazado", "tamano": tam}

    es_esperado_pdf = (ext == ".pdf") or (ct == "application/pdf")
    if es_esperado_pdf:
        if raw.startswith(b"%PDF-") and tam >= 8:
            return {"ok": True, "valido": True, "formato": "pdf", "motivo": "ok", "tamano": tam}
        fmt = "html" if _parece_html(raw) else "invalido"
        return {"ok": False, "valido": False, "formato": fmt, "motivo": "pdf_firma_invalida", "tamano": tam}

    if raw.startswith(b"%PDF-") and (not ext or ext == ".pdf") and tam >= 8:
        return {"ok": True, "valido": True, "formato": "pdf", "motivo": "ok", "tamano": tam}

    if _parece_html(raw) or ct in ("text/html", "application/xhtml+xml"):
        return {"ok": False, "valido": False, "formato": "html", "motivo": "html_rechazado", "tamano": tam}

    if ext in (".docx", ".xlsx", ".zip") or (
        not ext and (raw.startswith(b"PK\x03\x04") or ct in (
            "application/zip",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ))
    ):
        ok_zip, fmt_zip, mot_zip = _validar_zip_office(raw, ext, ct)
        return {"ok": ok_zip, "valido": ok_zip, "formato": fmt_zip, "motivo": mot_zip, "tamano": tam}

    if ext == ".eml" or (not ext and ct == "message/rfc822"):
        ok_eml, mot_eml = _validar_eml(raw)
        return {
            "ok": ok_eml,
            "valido": ok_eml,
            "formato": "eml" if ok_eml else "",
            "motivo": mot_eml,
            "tamano": tam,
        }

    return {"ok": False, "valido": False, "formato": ext.lstrip("."), "motivo": "formato_no_permitido", "tamano": tam}


def _es_linea_membrete_generico(linea_norm: str) -> bool:
    if not linea_norm:
        return True
    if "consejo superior de la judicatura" in linea_norm or "consejo seccional de la judicatura" in linea_norm:
        return not bool(re.search(r"\b(?:juzgado|tribunal|corte|despacho)\b", linea_norm))
    if any(m in linea_norm for m in ("rama judicial", "republica de colombia")):
        return not bool(re.search(r"\b(?:juzgado|tribunal|corte|consejo de estado|despacho)\b", linea_norm))
    return False


def _extraer_texto_primeras_paginas_pdf(ruta_o_bytes, max_paginas: int = 2) -> tuple[str, bool]:
    """Extrae texto de las páginas 1..max_paginas con PyMuPDF/pypdf. Retorna (texto, degradado)."""
    if _MOD_PDF is None:
        return "", True
    try:
        if LIBRERIA_PDF_ACTIVA in ("pymupdf", "fitz"):
            if isinstance(ruta_o_bytes, (bytes, bytearray)):
                doc = _MOD_PDF.open(stream=bytes(ruta_o_bytes), filetype="pdf")
            else:
                ruta = str(ruta_o_bytes or "").strip()
                if not ruta or not os.path.isfile(ruta):
                    return "", True
                doc = _MOD_PDF.open(ruta)
            try:
                partes = []
                limite = min(max_paginas, len(doc))
                for idx in range(limite):
                    partes.append(doc[idx].get_text("text") or "")
                return "\n".join(partes), False
            finally:
                doc.close()
        else:
            if isinstance(ruta_o_bytes, (bytes, bytearray)):
                reader = _MOD_PDF.PdfReader(io.BytesIO(bytes(ruta_o_bytes)))
            else:
                ruta = str(ruta_o_bytes or "").strip()
                if not ruta or not os.path.isfile(ruta):
                    return "", True
                reader = _MOD_PDF.PdfReader(ruta)
            partes = []
            for page in list(reader.pages)[:max_paginas]:
                partes.append(page.extract_text() or "")
            return "\n".join(partes), False
    except Exception:
        return "", True


def _extraer_municipio_final_despacho(desp_norm: str) -> str:
    txt = str(desp_norm or "").strip()
    txt = re.sub(
        r"\s*(?:de\s+indias|d\.?\s*t\.?\s*y\s*c\.?|d\.?\s*c\.?|distrito\s+(?:especial|capital|turistico)(?:\s+y\s+cultural)?)\s*$",
        "",
        txt,
    ).strip(" -–—,.")
    m = re.search(r"\bde\s+([a-z]{4,}(?:\s+[a-z]{3,})?)\s*$", txt)
    if not m:
        return ""
    cand = m.group(1).strip()
    toks = cand.split()
    if not toks or all(t in _PALABRAS_NO_MUNICIPIO for t in toks):
        return ""
    if toks[0] in _PALABRAS_NO_MUNICIPIO:
        return ""
    return cand


def validar_identidad_procesal_pdf(ruta_o_bytes, proc, radicado) -> dict:
    """Capa 4: verifica en páginas 1-2 que el PDF pertenezca al radicado y despacho del proceso."""
    texto, degradado = _extraer_texto_primeras_paginas_pdf(ruta_o_bytes, max_paginas=2)
    if degradado:
        return {
            "ok": True,
            "degradado": True,
            "motivo": "sin_texto_pdf_o_libreria",
            "radicados_encontrados": [],
            "despacho_detectado": "",
        }
    if not str(texto or "").strip():
        return {
            "ok": True,
            "degradado": True,
            "motivo": "pdf_sin_texto_extraible",
            "radicados_encontrados": [],
            "despacho_detectado": "",
        }

    rad_obj = re.sub(r"\D", "", str(radicado or (proc or {}).get("radicado") or ""))
    radicados_encontrados: list[str] = []
    vistos_rad = set()
    for m in _PATRON_RAD_23_TEXTO.finditer(texto):
        digs = re.sub(r"\D", "", m.group(0))
        if len(digs) == 23 and digs not in vistos_rad:
            vistos_rad.add(digs)
            radicados_encontrados.append(digs)

    if len(rad_obj) == 23 and radicados_encontrados:
        ajenos = [r for r in radicados_encontrados if r != rad_obj]
        if ajenos:
            return {
                "ok": False,
                "degradado": False,
                "motivo": "radicado_23_distinto_en_pdf",
                "radicados_encontrados": radicados_encontrados,
                "despacho_detectado": "",
            }

    lineas = [re.sub(r"\s+", " ", ln).strip() for ln in texto.splitlines() if ln.strip()]
    lineas_utiles = []
    despacho_detectado = ""
    for ln in lineas[:25]:
        ln_norm = _norm_texto(ln)
        if _es_linea_membrete_generico(ln_norm):
            continue
        lineas_utiles.append(ln)
        if not despacho_detectado and re.search(
            r"\b(?:juzgado|tribunal|corte|consejo\s+de\s+estado|despacho)\b",
            ln_norm,
        ):
            limpio = re.sub(r"^(?:secretaria\s+(?:del?\s+)?)", "", ln.strip(), flags=re.I)
            limpio = re.sub(r"\s*[-–—]?\s*estado\b.*$", "", limpio, flags=re.I).strip(" -–—:")
            despacho_detectado = limpio or ln.strip()

    if isinstance(proc, dict) and (proc.get("despacho") or proc.get("juzgado") or len(rad_obj) == 23):
        try:
            import revisar_rama

            proc_eval = dict(proc)
            if rad_obj and not proc_eval.get("radicado"):
                proc_eval["radicado"] = rad_obj
            perfil = revisar_rama.perfil_despacho(proc_eval)
            texto_encabezado = despacho_detectado or " ".join(lineas_utiles[:12])
            norm_enc = revisar_rama._norm(texto_encabezado)
            dig_enc = re.sub(r"\D", "", norm_enc)

            if norm_enc:
                if perfil.get("num_juzgado") is not None:
                    num_pdf = revisar_rama.extraer_numero_despacho(norm_enc)
                    if num_pdf is not None and num_pdf != perfil["num_juzgado"]:
                        return {
                            "ok": False,
                            "degradado": False,
                            "motivo": "despacho_numero_contradictorio",
                            "radicados_encontrados": radicados_encontrados,
                            "despacho_detectado": despacho_detectado,
                        }
                if revisar_rama._tiene_conflicto_despacho(norm_enc, dig_enc, perfil):
                    return {
                        "ok": False,
                        "degradado": False,
                        "motivo": "despacho_o_municipio_contradictorio",
                        "radicados_encontrados": radicados_encontrados,
                        "despacho_detectado": despacho_detectado,
                    }
                if despacho_detectado and proc_eval.get("despacho"):
                    desp_pdf_norm = _norm_texto(despacho_detectado)
                    muni_pdf = _extraer_municipio_final_despacho(desp_pdf_norm)
                    muni_proc = _extraer_municipio_final_despacho(_norm_texto(proc_eval.get("despacho") or ""))
                    muni_proc_presente = bool(
                        muni_proc and re.search(rf"\b{re.escape(muni_proc)}\b", desp_pdf_norm)
                    )
                    if (
                        muni_pdf
                        and muni_proc
                        and not muni_proc_presente
                        and muni_pdf != muni_proc
                        and muni_pdf not in muni_proc
                        and muni_proc not in muni_pdf
                    ):
                        return {
                            "ok": False,
                            "degradado": False,
                            "motivo": "municipio_contradictorio",
                            "radicados_encontrados": radicados_encontrados,
                            "despacho_detectado": despacho_detectado,
                        }
        except Exception:
            pass

    return {
        "ok": True,
        "degradado": False,
        "motivo": "ok",
        "radicados_encontrados": radicados_encontrados,
        "despacho_detectado": despacho_detectado,
    }


# ---------------------------------------------------------------------------
# Capa 2: Detección de tabla vacía, normalización DOM y extracción /URI PDF
# ---------------------------------------------------------------------------


def tabla_portal_vacia(estado_dom) -> bool:
    """Retorna True si la tabla DataTable del portal ya cargó definitivamente vacía."""
    if not isinstance(estado_dom, dict):
        return False

    try:
        loaders = int(estado_dom.get("loaders") or 0)
    except (TypeError, ValueError):
        loaders = 0
    if loaders > 0 or bool(estado_dom.get("cargando")):
        return False

    filas_raw = estado_dom.get("filas_visibles")
    filas = None
    if filas_raw is not None:
        try:
            filas = int(filas_raw)
        except (TypeError, ValueError):
            filas = None
    if filas is not None and filas > 0:
        return False

    partes_txt = [
        estado_dom.get("texto") or "",
        estado_dom.get("texto_tabla") or "",
        estado_dom.get("info_paginacion") or "",
        estado_dom.get("mensaje_tabla") or "",
    ]
    txt_norm = _norm_texto(" ".join(str(p) for p in partes_txt if p))
    if txt_norm:
        if any(m in txt_norm for m in _MARCADORES_TABLA_VACIA):
            return True
        if _PATRON_CERO_DE_CERO.search(txt_norm):
            return True

    if bool(estado_dom.get("datatable_inicializado")) and filas == 0:
        return True

    return False


def _clasificar_fuente_url(url: str, tag: str = "", desde_src: bool = False) -> str:
    parsed = urlparse(url or "")
    host = (parsed.netloc or "").lower()
    path = (parsed.path or "").lower()
    query = (parsed.query or "").lower()

    if "sharepoint.com" in host or any(seg in path for seg in ("/:b:/", "/:w:/", "/:f:/", "/:u:/", "download.aspx")):
        return "sharepoint"
    if "onedrive.live.com" in host or host == "1drv.ms" or host.endswith(".1drv.ms") or "onedrive.com" in host:
        return "onedrive"
    if "drive.google.com" in host or "docs.google.com" in host:
        return "gdrive"
    if "/documents/" in path or "get_file" in path or "p_p_id=" in query:
        return "liferay"
    if tag == "iframe" or desde_src:
        return "iframe"
    return "directo"


def _decodificar_nombre_url(url: str, fallback: str = "") -> str:
    parsed = urlparse(url or "")
    path = unquote_plus(parsed.path or "")
    segmentos = [s.strip() for s in path.split("/") if s.strip()]
    for seg in reversed(segmentos):
        if _PATRON_UUID.match(seg):
            continue
        ext = os.path.splitext(seg.lower())[1]
        if ext in _EXT_PERMITIDAS:
            return seg

    for clave, valor in parse_qsl(parsed.query or "", keep_blank_values=False):
        if clave.lower() in ("file", "filename", "name", "documento", "archivo"):
            dec = unquote_plus(valor).strip()
            if os.path.splitext(dec.lower())[1] in _EXT_PERMITIDAS:
                return dec

    if fallback:
        fb = unquote_plus(str(fallback)).strip()
        if os.path.splitext(fb.lower())[1] in _EXT_PERMITIDAS:
            return fb

    for seg in reversed(segmentos):
        if not _PATRON_UUID.match(seg):
            return seg
    return str(fallback or "").strip()


def _es_url_basura(url_abs: str) -> bool:
    if not url_abs:
        return True
    low = url_abs.strip().lower()
    if low.startswith(("#", "javascript:", "mailto:", "tel:", "data:", "about:")):
        return True
    parsed = urlparse(url_abs)
    if parsed.scheme and parsed.scheme.lower() not in ("http", "https"):
        return True
    if any(r in low for r in _RUTAS_BASURA):
        return True

    host = (parsed.netloc or "").lower()
    path = (parsed.path or "").lower()
    query = (parsed.query or "").lower()
    if any(h in host for h in _HOSTS_LOGIN_SIN_DOC):
        return True
    if re.search(r"/(?:login|signin|sign-in|iniciar-sesion)(?:/|$)", path) and not any(
        k in query for k in ("download=", "file=", "documento", "id=")
    ):
        return True
    if os.path.splitext(path)[1] in (".css", ".js", ".ico", ".woff", ".woff2", ".ttf"):
        return True
    if path in ("", "/") and not query:
        return True
    return False


def _extraer_url_de_item_dom(item) -> tuple[str, str, bool]:
    if isinstance(item, str):
        return item.strip(), "", False
    if not isinstance(item, dict):
        return "", "", False

    tag = str(item.get("tag") or "").strip().lower()
    for campo in ("url", "href", "data-href", "data_href"):
        val = str(item.get(campo) or "").strip()
        if val and not val.lower().startswith(("#", "javascript:")):
            return val, tag, False

    src = str(item.get("src") or "").strip()
    if src and not src.lower().startswith(("#", "javascript:", "about:", "data:")):
        return src, tag or "iframe", True

    onclick = str(item.get("onclick") or "").strip()
    if onclick:
        m = _PATRON_URL_ONCLICK.search(onclick)
        if m:
            return m.group(1).strip(), tag or "button", False

    return "", tag, False


def normalizar_candidatos_dom(items, base_url: str = "") -> list[dict]:
    """Normaliza y clasifica enlaces DOM (Liferay, SharePoint, OneDrive, Drive, iframe, directo)."""
    resultados = []
    vistos = set()
    for item in items or []:
        raw_url, tag, desde_src = _extraer_url_de_item_dom(item)
        if not raw_url:
            continue
        url_abs = urljoin(base_url, raw_url) if base_url else raw_url
        if _es_url_basura(url_abs):
            continue

        clave = url_abs.strip()
        if clave in vistos:
            continue
        vistos.add(clave)

        texto_item = ""
        nombre_fb = ""
        if isinstance(item, dict):
            texto_item = str(item.get("texto") or item.get("text") or "").strip()
            nombre_fb = str(
                item.get("download")
                or item.get("title")
                or item.get("aria-label")
                or item.get("aria_label")
                or texto_item
            ).strip()

        nombre = _decodificar_nombre_url(url_abs, fallback=nombre_fb)
        ext = os.path.splitext(nombre.lower())[1]
        if ext not in _EXT_PERMITIDAS:
            ext = ""
        tipo_fuente = _clasificar_fuente_url(url_abs, tag=tag, desde_src=desde_src)

        resultados.append({
            "url": url_abs,
            "nombre": nombre,
            "extension": ext,
            "tipo_fuente": tipo_fuente,
            "texto": texto_item,
        })
    return resultados


def _calcular_prioridad_uri(
    texto_cercano: str,
    texto_pagina: str,
    uri: str,
    radicado: str,
    nombre_parte: str,
    permitir_corto: bool = True,
) -> int:
    uri_dec = unquote_plus(uri or "")
    rad_digs = re.sub(r"\D", "", str(radicado or ""))
    for fuente in (texto_cercano, uri_dec):
        if len(rad_digs) == 23 and fuente:
            for m in _PATRON_RAD_23_TEXTO.finditer(fuente):
                if re.sub(r"\D", "", m.group(0)) == rad_digs:
                    return 100
        nivel = radicado_flexible.coincide(fuente, radicado, nombre_parte)
        if nivel == "completo":
            return 100
        if nivel == "corto" and permitir_corto:
            return 80
        if nivel == "partes" and permitir_corto:
            return 60

    if permitir_corto and nombre_parte:
        toks = [t for t in _norm_texto(nombre_parte).split() if len(t) >= 3]
        txt_norm = _norm_texto(texto_cercano)
        if toks and all(t in txt_norm for t in toks[:2]):
            return 60

    if texto_pagina:
        nivel_pag = radicado_flexible.coincide(texto_pagina, radicado, nombre_parte)
        if nivel_pag == "completo" or (permitir_corto and nivel_pag):
            return 30
    return 10


def _extraer_uris_pymupdf(
    mod_pdf,
    ruta_pdf: str,
    radicado: str,
    nombre_parte: str,
    permitir_corto: bool = True,
) -> list[dict]:
    hallazgos = []
    doc = mod_pdf.open(ruta_pdf)
    try:
        for num_pag, page in enumerate(doc, start=1):
            texto_pagina = page.get_text("text") or ""
            ancho_pag = float(page.rect.width)
            alto_pag = float(page.rect.height)
            for link in page.get_links() or []:
                uri = str(link.get("uri") or "").strip()
                if not uri or _es_url_basura(uri):
                    continue
                texto_cercano = ""
                rect = link.get("from")
                if rect is not None:
                    for margen in (14.0, 32.0):
                        y0 = max(0.0, float(rect.y0) - margen)
                        y1 = min(alto_pag, float(rect.y1) + margen)
                        clip = mod_pdf.Rect(0.0, y0, ancho_pag, y1)
                        texto_cercano = re.sub(r"\s+", " ", page.get_text("text", clip=clip) or "").strip()
                        if texto_cercano:
                            break
                prioridad = _calcular_prioridad_uri(
                    texto_cercano,
                    texto_pagina,
                    uri,
                    radicado,
                    nombre_parte,
                    permitir_corto=permitir_corto,
                )
                hallazgos.append({
                    "url": uri,
                    "texto_cercano": texto_cercano,
                    "pagina": num_pag,
                    "prioridad": prioridad,
                    "tipo_fuente": _clasificar_fuente_url(uri),
                })
    finally:
        doc.close()
    return hallazgos


def _extraer_uris_pypdf(
    mod_pdf,
    ruta_pdf: str,
    radicado: str,
    nombre_parte: str,
    permitir_corto: bool = True,
) -> list[dict]:
    hallazgos = []
    reader = mod_pdf.PdfReader(ruta_pdf)
    for num_pag, page in enumerate(reader.pages, start=1):
        texto_pagina = re.sub(r"\s+", " ", page.extract_text() or "").strip()
        annots = page.get("/Annots") or []
        for annot_ref in annots:
            try:
                annot = annot_ref.get_object()
                accion = annot.get("/A")
                if not accion:
                    continue
                uri = str(accion.get("/URI") or "").strip()
                if not uri or _es_url_basura(uri):
                    continue
                prioridad = _calcular_prioridad_uri(
                    texto_pagina,
                    texto_pagina,
                    uri,
                    radicado,
                    nombre_parte,
                    permitir_corto=permitir_corto,
                )
                hallazgos.append({
                    "url": uri,
                    "texto_cercano": texto_pagina[:300],
                    "pagina": num_pag,
                    "prioridad": prioridad,
                    "tipo_fuente": _clasificar_fuente_url(uri),
                })
            except Exception:
                continue
    return hallazgos


def extraer_uris_pdf_estado(
    ruta_pdf,
    radicado: str,
    nombre_parte: str = "",
    permitir_corto: bool = True,
) -> list[dict]:
    """Extrae anotaciones `/URI` de un PDF de Estado priorizando proximidad al radicado/parte."""
    ruta = str(ruta_pdf or "").strip()
    if not ruta or not os.path.isfile(ruta) or _MOD_PDF is None:
        return []

    try:
        if LIBRERIA_PDF_ACTIVA in ("pymupdf", "fitz"):
            crudos = _extraer_uris_pymupdf(
                _MOD_PDF, ruta, radicado, nombre_parte, permitir_corto=permitir_corto
            )
        else:
            crudos = _extraer_uris_pypdf(
                _MOD_PDF, ruta, radicado, nombre_parte, permitir_corto=permitir_corto
            )
    except Exception:
        return []

    mejores: dict[str, dict] = {}
    for item in crudos:
        clave = item["url"].strip()
        prev = mejores.get(clave)
        if prev is None or item["prioridad"] > prev["prioridad"]:
            mejores[clave] = item

    ordenados = sorted(mejores.values(), key=lambda x: (-x["prioridad"], x["pagina"], x["url"]))
    return ordenados


# ---------------------------------------------------------------------------
# Capa 3: Adaptación de URLs cloud y descarga HTTP resiliente
# ---------------------------------------------------------------------------


def adaptar_url_descarga_cloud(url: str) -> str:
    """Transforma enlaces de visores SharePoint, OneDrive y Google Drive en descarga directa."""
    u = str(url or "").strip()
    if not u:
        return ""
    partes = urlsplit(u)
    host = (partes.netloc or "").lower()
    path = partes.path or ""

    if "drive.google.com" in host:
        m = re.search(r"/file/d/([A-Za-z0-9_-]+)", path)
        file_id = m.group(1) if m else ""
        if not file_id:
            q = dict(parse_qsl(partes.query, keep_blank_values=True))
            file_id = str(q.get("id") or "").strip()
        if file_id:
            return f"https://drive.google.com/uc?export=download&id={file_id}"
        return u

    if "sharepoint.com" in host or "onedrive.live.com" in host or host == "1drv.ms" or host.endswith(".1drv.ms"):
        params = [(k, v) for k, v in parse_qsl(partes.query, keep_blank_values=True) if k.lower() != "download"]
        params.append(("download", "1"))
        nueva_query = urlencode(params)
        nuevo_path = path
        if "onedrive.live.com" in host and nuevo_path.rstrip("/").lower().endswith("/embed"):
            nuevo_path = re.sub(r"/embed/?$", "/download", nuevo_path, flags=re.I)
        return urlunsplit((partes.scheme, partes.netloc, nuevo_path, nueva_query, ""))

    return u


def _nombre_desde_content_disposition(cd: str) -> str:
    if not cd:
        return ""
    m_star = re.search(r"filename\*\s*=\s*(?:UTF-8''|utf-8'')([^;]+)", cd)
    if m_star:
        return unquote(m_star.group(1).strip().strip('"'))
    m = re.search(r'filename\s*=\s*"([^"]+)"|filename\s*=\s*([^;\s]+)', cd, re.I)
    if m:
        return unquote((m.group(1) or m.group(2) or "").strip())
    return ""


def _http_get_resiliente(url: str, headers: dict, cookies, timeout: float):
    """Ejecuta GET con `requests` si está disponible o fallback a `urllib.request`."""
    try:
        import requests

        resp = requests.get(
            url,
            headers=headers,
            cookies=cookies,
            timeout=timeout,
            allow_redirects=True,
        )
        raw = resp.content[: MAX_BYTES_DESCARGA + 1]
        return {
            "status_code": int(resp.status_code),
            "url_final": str(resp.url or url),
            "content_type": str(resp.headers.get("Content-Type") or ""),
            "content_disposition": str(resp.headers.get("Content-Disposition") or ""),
            "raw": raw,
        }
    except ImportError:
        hdrs = dict(headers)
        if isinstance(cookies, dict) and cookies and "Cookie" not in hdrs:
            hdrs["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
        req = urllib.request.Request(url, headers=hdrs)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(MAX_BYTES_DESCARGA + 1)
            return {
                "status_code": int(getattr(resp, "status", 200)),
                "url_final": str(resp.geturl() or url),
                "content_type": str(resp.headers.get("Content-Type") or ""),
                "content_disposition": str(resp.headers.get("Content-Disposition") or ""),
                "raw": raw,
            }


def _escribir_bytes_atomico(ruta_destino: str, raw: bytes) -> None:
    objetivo = os.path.abspath(str(ruta_destino))
    carpeta = os.path.dirname(objetivo) or "."
    os.makedirs(carpeta, exist_ok=True)
    prefijo = f".{os.path.basename(objetivo)}."
    tmp_path = ""
    try:
        fd, tmp_path = tempfile.mkstemp(prefix=prefijo, suffix=".tmp", dir=carpeta)
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        plataforma.reemplazar_atomico(tmp_path, objetivo)
        tmp_path = ""
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def descargar_url_resiliente(url: str, ruta_destino, headers=None, cookies=None, timeout: float = 30) -> dict:
    """Descarga con adaptación cloud, reintento controlado (máx 2), validación Capa 4 y guardado atómico."""
    url_adaptada = adaptar_url_descarga_cloud(url)
    if not url_adaptada:
        return {"ok": False, "motivo": "url_vacia"}

    destino = os.path.abspath(str(ruta_destino or "").strip())
    if not destino:
        return {"ok": False, "motivo": "ruta_destino_invalida"}

    hdrs = {"User-Agent": USER_AGENT_DEFECTO}
    if isinstance(headers, dict):
        hdrs.update({str(k): str(v) for k, v in headers.items() if v is not None})

    timeout_val = max(1.0, float(timeout or 30))
    ultimo_error = "descarga_fallida"

    for intento in range(1, 3):
        try:
            resp = _http_get_resiliente(url_adaptada, hdrs, cookies, timeout_val)
        except Exception as exc:
            ultimo_error = f"error_red:{type(exc).__name__}"
            continue

        status = int(resp.get("status_code") or 0)
        url_final = str(resp.get("url_final") or url_adaptada)
        ct = str(resp.get("content_type") or "")
        cd = str(resp.get("content_disposition") or "")
        raw = bytes(resp.get("raw") or b"")

        if status >= 500:
            ultimo_error = f"http_{status}"
            continue
        if status < 200 or status >= 300:
            return {"ok": False, "motivo": f"http_{status}", "status_code": status, "url_final": url_final}
        if len(raw) > MAX_BYTES_DESCARGA:
            return {"ok": False, "motivo": "archivo_excede_limite", "status_code": status, "url_final": url_final}

        ct_base = ct.split(";", 1)[0].strip().lower()
        if ct_base in ("text/html", "application/xhtml+xml") or _parece_html(raw):
            return {
                "ok": False,
                "motivo": "html_login_o_visor",
                "status_code": status,
                "url_final": url_final,
            }

        nombre_sug = _nombre_desde_content_disposition(cd) or os.path.basename(destino)
        val = validar_archivo_descargado(raw, nombre_sugerido=nombre_sug, content_type=ct)
        if not val["valido"]:
            return {
                "ok": False,
                "motivo": val["motivo"],
                "formato": val["formato"],
                "status_code": status,
                "url_final": url_final,
            }

        try:
            _escribir_bytes_atomico(destino, raw)
        except OSError as exc:
            return {"ok": False, "motivo": f"error_escritura:{type(exc).__name__}", "url_final": url_final}

        return {
            "ok": True,
            "ruta": destino,
            "formato": val["formato"],
            "tamano": len(raw),
            "url_final": url_final,
            "status_code": status,
            "intentos": intento,
        }

    return {"ok": False, "motivo": ultimo_error}


# ---------------------------------------------------------------------------
# Capa 1: Descarga de solo lectura vía CPNU
# ---------------------------------------------------------------------------


def _es_proc_privado(proc) -> bool:
    if not isinstance(proc, dict):
        return False
    if bool(proc.get("proceso_privado_cpnu")):
        return True
    return cpnu_cache._es_proceso_privado_cpnu(proc)


def _candidatos_cpnu_solo_lectura(rad: str, proc, timeout: float) -> tuple[list[dict], bool]:
    """Localiza documentos CPNU recientes sin mutar archivos JSON ni caché SQLite."""
    api_base = cpnu_cache._api_base()
    candidatos: list[dict] = []

    # 1) Adjuntos ya registrados en caché SQLite (solo lectura).
    try:
        adjs_cache = cpnu_cache.obtener_adjuntos_actuacion_cache(rad) or []
        for adj in reversed(adjs_cache):
            url = str(adj.get("url") or "").strip()
            if url:
                candidatos.append({
                    "nombre": str(adj.get("nombre") or "adjunto_cpnu.pdf"),
                    "url": url,
                })
    except Exception:
        pass

    if candidatos:
        return candidatos, False

    # 2) Actuaciones con documentos ya presentes en caché SQLite (solo lectura).
    id_reg_candidatos: list[str] = []
    try:
        acts_cache = cpnu_cache.obtener_actuaciones_cache(rad, solo_con_documentos=True) or []
        for act in acts_cache[:3]:
            id_reg = str(act.get("id_reg_actuacion") or "").strip()
            if id_reg:
                id_reg_candidatos.append(id_reg)
    except Exception:
        pass

    # 3) Si no había actuaciones en caché, consulta API pública CPNU en solo lectura.
    if not id_reg_candidatos:
        id_proceso = None
        if isinstance(proc, dict) and proc.get("id_proceso"):
            id_proceso = proc.get("id_proceso")
        if not id_proceso:
            try:
                est = cpnu_cache.obtener_estado_proceso_cache(rad)
                if isinstance(est, dict) and est.get("id_proceso"):
                    id_proceso = est.get("id_proceso")
            except Exception:
                pass

        if not id_proceso:
            url_proc = f"{api_base}/Procesos/Consulta/NumeroRadicacion?numero={rad}&SoloActivos=false&pagina=1"
            resp_proc = cpnu_cache._http_get_json(url_proc, timeout=timeout)
            procesos = resp_proc.get("procesos") if isinstance(resp_proc, dict) else []
            if isinstance(procesos, list) and procesos:
                primero = procesos[0]
                if cpnu_cache._es_proceso_privado_cpnu(primero):
                    return [], True
                id_proceso = primero.get("idProceso")

        if id_proceso:
            url_acts = f"{api_base}/Proceso/Actuaciones/{id_proceso}?pagina=1"
            resp_acts = cpnu_cache._http_get_json(url_acts, timeout=timeout)
            lista_acts = resp_acts.get("actuaciones") if isinstance(resp_acts, dict) else []
            for act in lista_acts or []:
                if not isinstance(act, dict):
                    continue
                if act.get("conDocumentos") and act.get("idRegActuacion"):
                    id_reg_candidatos.append(str(act["idRegActuacion"]).strip())
                    if len(id_reg_candidatos) >= 3:
                        break

    for id_reg in id_reg_candidatos:
        url_docs = f"{api_base}/Proceso/DocumentosActuacion/{id_reg}"
        raw_docs = cpnu_cache._http_get_json(url_docs, timeout=timeout)
        docs_norm = adjuntos_actuaciones.normalizar_documentos_cpnu(raw_docs, api_base=api_base)
        for doc in docs_norm:
            if doc.get("url"):
                candidatos.append(doc)
        if candidatos:
            break

    return candidatos, False


def intentar_descarga_cpnu(radicado, carpeta_destino, proc=None, timeout: float = 25) -> dict:
    """Capa 1: descarga providencia reciente vía CPNU sin mutar JSON ni caché."""
    if _es_proc_privado(proc):
        return {"ok": False, "omitido": True, "motivo": "proceso_privado_cpnu"}

    rad = re.sub(r"\D", "", str(radicado or ""))
    if not rad:
        return {"ok": False, "motivo": "radicado_invalido"}

    try:
        candidatos, es_privado = _candidatos_cpnu_solo_lectura(rad, proc, float(timeout or 25))
        if es_privado:
            return {"ok": False, "omitido": True, "motivo": "proceso_privado_cpnu"}
        if not candidatos:
            return {"ok": False, "motivo": "sin_documentos_cpnu"}

        os.makedirs(os.path.abspath(str(carpeta_destino)), exist_ok=True)
        ultimo_motivo = "descarga_cpnu_fallida"

        for doc in candidatos:
            url_doc = str(doc.get("url") or "").strip()
            if not url_doc:
                continue
            nombre_crudo = str(doc.get("nombre") or "providencia_cpnu.pdf").strip()
            nombre_seg = _sanitizar_nombre_archivo(nombre_crudo, defecto="providencia_cpnu.pdf")
            if not os.path.splitext(nombre_seg)[1]:
                nombre_seg += ".pdf"

            ruta_destino = confinar_ruta_destino(carpeta_destino, nombre_seg)
            res = descargar_url_resiliente(url_doc, ruta_destino, timeout=timeout)
            if res.get("ok"):
                return {
                    "ok": True,
                    "capa": "cpnu",
                    "ruta": res["ruta"],
                    "formato": res["formato"],
                    "tamano": res["tamano"],
                    "url": url_doc,
                    "documento": nombre_seg,
                }
            ultimo_motivo = str(res.get("motivo") or ultimo_motivo)

        return {"ok": False, "motivo": ultimo_motivo}
    except Exception as exc:
        return {"ok": False, "motivo": f"error_cpnu:{type(exc).__name__}"}
