"""Lectura, detección y extracción de adjuntos vinculados a actuaciones judiciales.

Soporta descubrimiento de enlaces en HTML de Publicaciones Procesales y API CPNU,
detección real de formato por bytes mágicos (PDF, DOCX, XLSX, ZIP, EML, TXT, HTML, RTF),
extracción recursiva acotada de adjuntos dentro de ZIP/EML, detección de términos procesales
y persistencia deduplicada en SQLite (`adjuntos_cpnu`).
"""

import email
import hashlib
import io
import json
import os
import re
import tempfile
import unicodedata
import urllib.request
import zipfile
from datetime import datetime, timezone
from email import policy
from html import unescape
from urllib.parse import unquote, urljoin, urlparse

import cpnu_cache
import plataforma
import resiliencia
import terminos_rama

EXT_ADJUNTOS = (
    ".pdf", ".docx", ".doc", ".rtf", ".txt", ".xlsx", ".xls",
    ".zip", ".eml", ".msg", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".html", ".htm",
)
_TEXTOS_GENERICOS_LINK = {
    "descargar", "ver", "ver documento", "ver archivo", "ver auto",
    "ver providencia", "abrir", "download", "adjunto", "documento",
}
_IGNORAR_URL_SUB = ("infografia+publicaciones", "utdi_portales_abc")
_IGNORAR_TEXTO_NORM = {"ver instructivo", "ver abc", "instructivo"}

MAX_ZIP_ARCHIVOS = 15
MAX_ZIP_BYTES_DESCOMPRIMIDOS = 25 * 1024 * 1024


def _norm(txt):
    t = unicodedata.normalize("NFD", str(txt or "").casefold())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", t).strip()


def _nombre_seguro(nombre, defecto="adjunto"):
    limpio = re.sub(r"[\\/:*?\"<>|\x00-\x1f]+", "_", str(nombre or "").strip())
    limpio = re.sub(r"\s+", " ", limpio).strip(" ._")
    return limpio.encode("utf-8")[:200].decode("utf-8", "ignore").rstrip(" ._") or defecto


def _extraer_attr(attrs, clave):
    m = re.search(rf'\b{re.escape(clave)}\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', attrs or "", re.I)
    if not m:
        return ""
    return unescape(m.group(1) if m.group(1) is not None else (m.group(2) or "")).strip()


def _nombre_desde_url(url):
    path = unquote(urlparse(url or "").path or "")
    for seg in reversed([s for s in path.split("/") if s.strip()]):
        if "." in seg and len(seg) <= 180:
            return seg.strip()
    base = os.path.basename(path.rstrip("/"))
    return base.strip()


def extraer_adjuntos_html(html, base_url=""):
    """Extrae enlaces de adjuntos vinculados a una actuación desde HTML del portal."""
    adjuntos = []
    vistos = set()
    for m in re.finditer(r"<a\b([^>]*)>(.*?)</a>", html or "", re.S | re.I):
        attrs, inner = m.group(1), m.group(2)
        href_raw = _extraer_attr(attrs, "href")
        if not href_raw or href_raw.startswith(("#", "javascript:", "mailto:")):
            continue
        href_abs = urljoin(base_url, href_raw) if base_url else href_raw
        low_h = href_abs.lower()
        if any(ign in low_h for ign in _IGNORAR_URL_SUB):
            continue

        txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", unescape(inner))).strip()
        title = _extraer_attr(attrs, "title")
        aria = _extraer_attr(attrs, "aria-label")
        dl_attr = _extraer_attr(attrs, "download")
        url_name = _nombre_desde_url(href_abs)

        if _norm(txt) in _IGNORAR_TEXTO_NORM:
            continue

        es_doc_url = any(k in low_h for k in ("get_file", "/documents/", "descarga/documento", "download="))
        tiene_ext = any(
            cand.lower().endswith(EXT_ADJUNTOS)
            for cand in (dl_attr, title, txt, url_name, urlparse(href_abs).path)
            if cand
        )
        if not es_doc_url and not tiene_ext:
            continue

        nombre = ""
        for cand in (dl_attr, title, aria, txt, url_name):
            if cand and _norm(cand) not in _TEXTOS_GENERICOS_LINK:
                if cand.lower().endswith(EXT_ADJUNTOS) or not nombre:
                    nombre = cand
                    if cand.lower().endswith(EXT_ADJUNTOS):
                        break
        if not nombre:
            nombre = url_name or txt or "adjunto_actuacion"

        clave = (href_abs, nombre)
        if clave in vistos:
            continue
        vistos.add(clave)
        adjuntos.append({
            "nombre": nombre,
            "url": href_abs,
            "enlace": href_abs,
        })
    return adjuntos


def normalizar_documentos_cpnu(raw_docs, api_base=""):
    """Normaliza la respuesta de /Proceso/DocumentosActuacion/{idRegActuacion}."""
    base = str(api_base or cpnu_cache.API_BASE_DEFECTO).rstrip("/")
    if isinstance(raw_docs, dict):
        lista = raw_docs.get("documentos") or raw_docs.get("data") or []
    elif isinstance(raw_docs, list):
        lista = raw_docs
    else:
        lista = []
    out = []
    for d in lista:
        if not isinstance(d, dict):
            continue
        doc_id = str(d.get("idRegDocumento") or d.get("idDocumento") or d.get("id") or "").strip()
        nombre = str(d.get("nombre") or d.get("nombreArchivo") or d.get("descripcion") or "").strip()
        url = str(d.get("url") or d.get("enlace") or "").strip()
        if not url and doc_id:
            url = f"{base}/Descarga/Documento/{doc_id}"
        if not url:
            continue
        out.append({
            "id_documento": doc_id,
            "nombre": nombre or (f"documento_{doc_id}" if doc_id else _nombre_desde_url(url) or "adjunto_cpnu"),
            "descripcion": str(d.get("descripcion") or "").strip(),
            "url": url,
            "enlace": url,
        })
    return out


def _detectar_formato(raw_bytes, nombre=""):
    ext = os.path.splitext(str(nombre or "").lower())[1]
    if raw_bytes.startswith(b"%PDF-"):
        return "pdf"
    if raw_bytes.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                names = set(zf.namelist())
            if "word/document.xml" in names:
                return "docx"
            if any(n.startswith("xl/worksheets/") for n in names) or "xl/sharedStrings.xml" in names:
                return "xlsx"
            return "zip"
        except zipfile.BadZipFile:
            pass
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if raw_bytes.startswith(b"{\\rtf"):
        return "rtf"
    cab = raw_bytes[:512].decode("latin-1", "ignore")
    if ext == ".eml" or (re.search(r"^(?:From|Subject|MIME-Version):", cab, re.M | re.I) and "\n" in cab):
        return "eml"
    if ext in (".html", ".htm") or re.match(r"^\s*(?:<!DOCTYPE\s+html|<html\b)", cab, re.I):
        return "html"
    if ext in (".txt", ".csv", ".log", ".json", ".xml"):
        return ext.lstrip(".")
    return ext.lstrip(".") or "bin"


def _extraer_pdf_bytes(raw_bytes):
    try:
        import ocr_pdf_rama
        return ocr_pdf_rama.extraer_texto_pdf(raw_bytes)
    except ImportError:
        pass
    texto = ""
    paginas = 0
    for mod_name in ("pymupdf", "fitz"):
        try:
            mod = __import__(mod_name)
            doc = mod.open(stream=raw_bytes, filetype="pdf")
            try:
                paginas = len(doc)
                texto = "\n".join(pg.get_text("text") or "" for pg in doc).strip()
            finally:
                doc.close()
            break
        except Exception:
            pass
    es_esc = len(texto) < 25 and paginas > 0
    return {
        "texto": texto,
        "paginas": paginas,
        "paginas_ocr": 0,
        "ocr_aplicado": False,
        "es_escaneado": es_esc,
        "metodo": "embebido" if texto else "sin_texto",
    }


def _extraer_docx_bytes(raw_bytes):
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        xml = zf.read("word/document.xml").decode("utf-8", "ignore")
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"</w:tr>", "\n", xml)
    xml = re.sub(r"</w:tc>", " | ", xml)
    txt = unescape(re.sub(r"<[^>]+>", "", xml))
    return re.sub(r"\n{3,}", "\n\n", txt).strip()


def _extraer_xlsx_bytes(raw_bytes):
    partes = []
    with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
        shared = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sxml = zf.read("xl/sharedStrings.xml").decode("utf-8", "ignore")
            for m in re.finditer(r"<si\b[^>]*>(.*?)</si>", sxml, re.S):
                shared.append(unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip())
        hojas = sorted(n for n in zf.namelist() if n.startswith("xl/worksheets/") and n.endswith(".xml"))
        for hoja in hojas[:6]:
            hxml = zf.read(hoja).decode("utf-8", "ignore")
            for row_m in re.finditer(r"<row\b[^>]*>(.*?)</row>", hxml, re.S):
                celdas = []
                for c_m in re.finditer(r"<c\b([^>]*)>(.*?)</c>", row_m.group(1), re.S):
                    attrs, inner = c_m.group(1), c_m.group(2)
                    if 't="s"' in attrs:
                        vm = re.search(r"<v>(\d+)</v>", inner)
                        if vm and int(vm.group(1)) < len(shared):
                            celdas.append(shared[int(vm.group(1))])
                    else:
                        val = unescape(re.sub(r"<[^>]+>", "", inner)).strip()
                        if val:
                            celdas.append(val)
                if celdas:
                    partes.append(" | ".join(celdas))
    return "\n".join(partes).strip()


def _limpiar_rtf(texto):
    t = re.sub(r"\\[a-z]+\d*\s?", " ", texto or "")
    t = re.sub(r"[{}]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def extraer_contenido_adjunto(datos_o_ruta, nombre="", max_chars=30000, _profundidad=0):
    """Lee y extrae texto, formato, SHA-256, términos procesales y sub-adjuntos de un documento."""
    if isinstance(datos_o_ruta, (bytes, bytearray)):
        raw = bytes(datos_o_ruta)
        nom = str(nombre or "adjunto")
    else:
        ruta = str(datos_o_ruta)
        with open(ruta, "rb") as f:
            raw = f.read()
        nom = str(nombre or os.path.basename(ruta))

    sha = hashlib.sha256(raw).hexdigest()
    formato = _detectar_formato(raw, nom)
    texto = ""
    paginas = 0
    ocr_aplicado = False
    es_escaneado = False
    metodo = "directo"
    internos = []

    try:
        if formato == "pdf":
            info_pdf = _extraer_pdf_bytes(raw)
            texto = info_pdf.get("texto") or ""
            paginas = int(info_pdf.get("paginas") or 0)
            ocr_aplicado = bool(info_pdf.get("ocr_aplicado"))
            es_escaneado = bool(info_pdf.get("es_escaneado"))
            metodo = info_pdf.get("metodo") or "embebido"
        elif formato == "docx":
            texto = _extraer_docx_bytes(raw)
        elif formato == "xlsx":
            texto = _extraer_xlsx_bytes(raw)
        elif formato == "zip" and _profundidad < 2:
            bloques = []
            bytes_leidos = 0
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                miembros = [zi for zi in zf.infolist() if not zi.is_dir()]
                for zi in miembros[:MAX_ZIP_ARCHIVOS]:
                    if bytes_leidos + zi.file_size > MAX_ZIP_BYTES_DESCOMPRIMIDOS:
                        continue
                    sub_raw = zf.read(zi.filename)
                    bytes_leidos += len(sub_raw)
                    sub_res = extraer_contenido_adjunto(
                        sub_raw,
                        nombre=os.path.basename(zi.filename),
                        max_chars=max_chars,
                        _profundidad=_profundidad + 1,
                    )
                    internos.append({
                        "nombre": zi.filename,
                        "formato": sub_res["formato"],
                        "tamano_bytes": sub_res["tamano_bytes"],
                        "ocr_aplicado": sub_res["ocr_aplicado"],
                    })
                    if sub_res["ocr_aplicado"]:
                        ocr_aplicado = True
                    if sub_res["texto"]:
                        bloques.append(f"[{zi.filename}]\n{sub_res['texto']}")
            texto = "\n\n".join(bloques)
        elif formato == "eml" and _profundidad < 2:
            msg = email.message_from_bytes(raw, policy=policy.default)
            cabeceras = []
            for k in ("Subject", "From", "Date"):
                v = msg.get(k)
                if v:
                    cabeceras.append(f"{k}: {v}")
            bloques = ["\n".join(cabeceras)] if cabeceras else []
            for part in msg.walk():
                if part.is_multipart():
                    continue
                disp = (part.get_content_disposition() or "").lower()
                fname = part.get_filename() or ""
                ctype = (part.get_content_type() or "").lower()
                payload = part.get_payload(decode=True) or b""
                if disp == "attachment" or fname:
                    sub_res = extraer_contenido_adjunto(
                        payload,
                        nombre=fname or "adjunto_correo",
                        max_chars=max_chars,
                        _profundidad=_profundidad + 1,
                    )
                    internos.append({
                        "nombre": fname or "adjunto_correo",
                        "formato": sub_res["formato"],
                        "tamano_bytes": sub_res["tamano_bytes"],
                        "ocr_aplicado": sub_res["ocr_aplicado"],
                    })
                    if sub_res["ocr_aplicado"]:
                        ocr_aplicado = True
                    if sub_res["texto"]:
                        bloques.append(f"[Adjunto correo: {fname or 'sin_nombre'}]\n{sub_res['texto']}")
                elif ctype == "text/plain":
                    bloques.append(payload.decode(part.get_content_charset() or "utf-8", "replace").strip())
                elif ctype == "text/html":
                    h = payload.decode(part.get_content_charset() or "utf-8", "replace")
                    bloques.append(re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", h))).strip())
            texto = "\n\n".join(b for b in bloques if b)
        elif formato == "html":
            txt_raw = raw.decode("utf-8", "replace")
            texto = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", txt_raw))).strip()
        elif formato == "rtf":
            texto = _limpiar_rtf(raw.decode("latin-1", "ignore"))
        elif formato in ("txt", "csv", "log", "json", "xml"):
            try:
                texto = raw.decode("utf-8")
            except UnicodeDecodeError:
                texto = raw.decode("latin-1", "replace")
            texto = texto.strip()
    except Exception as exc:
        return {
            "ok": False,
            "error": str(exc),
            "nombre": nom,
            "formato": formato,
            "tamano_bytes": len(raw),
            "sha256": sha,
            "paginas": paginas,
            "texto": "",
            "es_escaneado": es_escaneado,
            "ocr_aplicado": ocr_aplicado,
            "metodo_extraccion": metodo,
            "archivos_internos": internos,
            "terminos_detectados": [],
        }

    texto = re.sub(r"\n{3,}", "\n\n", texto or "").strip()
    if max_chars and len(texto) > max_chars:
        texto = texto[:max_chars]

    terminos = terminos_rama.extraer_terminos_de_texto(texto) if texto else []
    return {
        "ok": True,
        "nombre": nom,
        "formato": formato,
        "tamano_bytes": len(raw),
        "sha256": sha,
        "paginas": paginas,
        "texto": texto,
        "es_escaneado": es_escaneado,
        "ocr_aplicado": ocr_aplicado,
        "metodo_extraccion": metodo,
        "archivos_internos": internos,
        "terminos_detectados": terminos,
    }


MAX_BYTES_ADJUNTO = resiliencia.MAX_BYTES_DESCARGA_DEFECTO


def _http_get_bytes(url, timeout=35, max_bytes=MAX_BYTES_ADJUNTO, bloquear_downgrade_https=True):
    return resiliencia.http_get_bytes(
        url,
        timeout=resiliencia.validar_timeout(timeout, defecto=resiliencia.TIMEOUT_DEFECTO_DESCARGA),
        servicio="descarga",
        operacion="descargar_adjunto_actuacion",
        max_bytes=max_bytes,
        bloquear_downgrade_https=bloquear_downgrade_https,
    )


def _guardar_binario_atomico(carpeta, nombre, raw_bytes, formato):
    os.makedirs(carpeta, exist_ok=True)
    base_nom = _nombre_seguro(nombre, defecto="adjunto")
    if "." not in base_nom and formato and formato != "bin":
        base_nom = f"{base_nom}.{formato}"
    destino = os.path.join(os.path.abspath(carpeta), base_nom)
    if os.path.exists(destino):
        with open(destino, "rb") as f_ex:
            if hashlib.sha256(f_ex.read()).hexdigest() == hashlib.sha256(raw_bytes).hexdigest():
                return destino
        stem, ext = os.path.splitext(base_nom)
        h8 = hashlib.sha256(raw_bytes).hexdigest()[:8]
        destino = os.path.join(os.path.abspath(carpeta), f"{stem}_{h8}{ext}")
    fd, tmp = tempfile.mkstemp(prefix=".adj_", suffix=".tmp", dir=os.path.abspath(carpeta))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw_bytes)
            f.flush()
            os.fsync(f.fileno())
        plataforma.reemplazar_atomico(tmp, destino)
    except Exception:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise
    return destino


def procesar_adjuntos_actuacion(
    radicado,
    clave_actuacion,
    adjuntos_desc,
    fetcher_bytes=None,
    guardar_dir=None,
    ruta_db=None,
    indexar_carpeta_probatoria=False,
    raiz_casos=None,
    fecha_actuacion="",
):
    """Descarga, extrae texto, cachea en SQLite y opcionalmente indexa en carpeta probatoria."""
    rad = re.sub(r"\D", "", str(radicado or "")) or str(radicado or "").strip()
    clave_act = str(clave_actuacion or "").strip()
    pedir_bytes = fetcher_bytes or _http_get_bytes
    debe_indexar = bool(indexar_carpeta_probatoria or raiz_casos is not None)
    resultados = []

    existentes = {
        a["clave_adjunto"]: a
        for a in cpnu_cache.obtener_adjuntos_actuacion_cache(rad, clave_act, ruta_db=ruta_db)
    }

    for desc in adjuntos_desc or []:
        url = str(desc.get("url") or desc.get("enlace") or "").strip()
        nombre = str(desc.get("nombre") or _nombre_desde_url(url) or "adjunto").strip()
        clave_adj = str(desc.get("id_documento") or "") or hashlib.sha256(f"{url}|{nombre}".encode("utf-8")).hexdigest()[:24]

        if clave_adj in existentes:
            prev = existentes[clave_adj]
            resultados.append({
                "ok": True,
                "desde_cache": True,
                "clave_adjunto": clave_adj,
                "nombre": prev.get("nombre") or nombre,
                "url": prev.get("url") or url,
                "formato": prev.get("formato") or "",
                "sha256": prev.get("sha256") or "",
                "tamano_bytes": int(prev.get("tamano_bytes") or 0),
                "texto": prev.get("texto_extraido") or "",
                "ruta_local": prev.get("ruta_local") or "",
                "ocr_aplicado": bool(prev.get("ocr_aplicado")),
            })
            continue

        if not url:
            continue
        try:
            if pedir_bytes is _http_get_bytes:
                raw = pedir_bytes(url)
            else:
                raw = resiliencia.ejecutar_con_reintentos(
                    lambda u=url: pedir_bytes(u),
                    servicio="descarga",
                    operacion="descargar_adjunto_actuacion",
                    timeout=resiliencia.TIMEOUT_DEFECTO_DESCARGA,
                )
        except Exception as exc:
            resultados.append({"ok": False, "nombre": nombre, "url": url, "error": str(exc)})
            continue

        info = extraer_contenido_adjunto(raw, nombre=nombre)
        ruta_local = ""
        reg_prob = None
        if debe_indexar and raw:
            try:
                import carpeta_probatoria
                reg_prob = carpeta_probatoria.registrar_documento(
                    rad,
                    raw,
                    nombre=info.get("nombre") or nombre,
                    actuacion_id=clave_act,
                    fecha_actuacion=str(fecha_actuacion or desc.get("fecha_actuacion") or ""),
                    fuente="adjunto_actuacion",
                    descripcion=f"Adjunto de actuación {clave_act}".strip(),
                    metadata={"url": url, "clave_adjunto": clave_adj, "formato": info.get("formato", "")},
                    raiz_casos=raiz_casos,
                )
                ruta_local = reg_prob.get("ruta") or ""
            except Exception:
                reg_prob = None
        if guardar_dir and raw and not ruta_local:
            ruta_local = _guardar_binario_atomico(guardar_dir, nombre, raw, info.get("formato", ""))

        ahora_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with cpnu_cache._LOCK:
            conn = cpnu_cache._conectar(ruta_db)
            try:
                with conn:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO adjuntos_cpnu (
                            radicado, clave_actuacion, clave_adjunto, nombre, url, formato,
                            sha256, tamano_bytes, texto_extraido, ruta_local, ocr_aplicado,
                            extraido_en, metadata_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            rad,
                            clave_act,
                            clave_adj,
                            info["nombre"],
                            url,
                            info["formato"],
                            info["sha256"],
                            info["tamano_bytes"],
                            info["texto"],
                            ruta_local,
                            1 if info["ocr_aplicado"] else 0,
                            ahora_iso,
                            json.dumps(
                                {
                                    "paginas": info.get("paginas", 0),
                                    "archivos_internos": info.get("archivos_internos", []),
                                    "terminos_detectados": info.get("terminos_detectados", []),
                                },
                                ensure_ascii=False,
                            ),
                        ),
                    )
            finally:
                conn.close()

        info["desde_cache"] = False
        info["clave_adjunto"] = clave_adj
        info["url"] = url
        info["ruta_local"] = ruta_local
        if reg_prob is not None:
            info["registro_probatorio"] = reg_prob
            info["carpeta_probatoria"] = reg_prob.get("carpeta_probatoria", "")
        resultados.append(info)

    return resultados
