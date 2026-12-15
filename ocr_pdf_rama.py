"""Extracción de texto en PDFs judiciales con respaldo automático de OCR para páginas escaneadas.

Estrategia por página:
1. Lee texto embebido (PyMuPDF / pdftotext / pypdf).
2. Si una página no tiene texto embebido suficiente (< min_chars_pagina), renderiza a PNG
   dentro de un tempfile.TemporaryDirectory aislado y aplica Tesseract OCR (spa+eng / spa / eng).
3. Soporta PDFs digitales, 100% escaneados e híbridos (páginas digitales + páginas escaneadas),
   degradando sin error cuando Tesseract no está instalado.
"""

import io
import os
import re
import shutil
import tempfile
import warnings
from functools import lru_cache

import resiliencia

MAX_PAGINAS_OCR_DEFECTO = 15
MIN_CHARS_PAGINA_DEFECTO = 25


def _importar_pymupdf():
    try:
        import pymupdf
        return pymupdf
    except Exception:
        pass
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import fitz
            return fitz
    except Exception:
        return None


@lru_cache(maxsize=4)
def _idioma_tesseract(bin_tesseract):
    if not bin_tesseract:
        return None
    try:
        r = resiliencia.ejecutar_proceso_auxiliar(
            [bin_tesseract, "--list-langs"],
            timeout=10,
            servicio="ocr_tesseract",
            operacion="tesseract_list_langs",
        )
    except Exception:
        return None
    lineas = [ln.strip() for ln in (r.stdout or "").splitlines()[1:] if ln.strip()]
    idiomas = set(lineas)
    if "spa" in idiomas and "eng" in idiomas:
        return "spa+eng"
    if "spa" in idiomas:
        return "spa"
    if "eng" in idiomas:
        return "eng"
    return next(iter(sorted(idiomas)), None)


def _ocr_imagen(ruta_png, bin_tesseract, idioma, timeout=30):
    if not bin_tesseract or not idioma or not os.path.isfile(ruta_png):
        return ""
    try:
        r = resiliencia.ejecutar_proceso_auxiliar(
            [bin_tesseract, ruta_png, "stdout", "-l", idioma, "--psm", "6"],
            timeout=resiliencia.validar_timeout(timeout, defecto=30.0),
            servicio="ocr_tesseract",
            operacion="tesseract_ocr_pagina",
        )
        if r.returncode == 0:
            return (r.stdout or "").strip()
    except Exception:
        pass
    return ""


def _extraer_con_pymupdf(origen, es_bytes, max_paginas_ocr, dpi, min_chars_pagina, habilitar_ocr):
    mod = _importar_pymupdf()
    if mod is None:
        return None
    doc = mod.open(stream=origen, filetype="pdf") if es_bytes else mod.open(origen)
    try:
        total = len(doc)
        partes = []
        pags_embebido = 0
        pags_ocr = 0
        bin_tess = shutil.which("tesseract") if habilitar_ocr else None
        idioma = _idioma_tesseract(bin_tess) if bin_tess else None

        with tempfile.TemporaryDirectory(prefix="gemma_ocr_") as tmp_dir:
            for idx in range(total):
                pg = doc[idx]
                txt_emb = (pg.get_text("text") or "").strip()
                if len(txt_emb) >= min_chars_pagina:
                    pags_embebido += 1
                    partes.append(txt_emb)
                    continue

                txt_ocr = ""
                if bin_tess and idioma and pags_ocr < max_paginas_ocr:
                    img_path = os.path.join(tmp_dir, f"pag_{idx + 1}.png")
                    try:
                        pg.get_pixmap(dpi=dpi).save(img_path)
                        txt_ocr = _ocr_imagen(img_path, bin_tess, idioma)
                    except Exception:
                        txt_ocr = ""
                    if txt_ocr:
                        pags_ocr += 1
                        partes.append(txt_ocr)
                        continue

                if txt_emb:
                    partes.append(txt_emb)
    finally:
        try:
            doc.close()
        except Exception:
            pass

    texto = re.sub(r"\n{3,}", "\n\n", "\n\n".join(p for p in partes if p)).strip()
    if pags_embebido > 0 and pags_ocr > 0:
        metodo = "hibrido"
    elif pags_ocr > 0:
        metodo = "ocr"
    elif pags_embebido > 0 or texto:
        metodo = "embebido"
    else:
        metodo = "sin_texto"

    return {
        "texto": texto,
        "paginas": total,
        "paginas_embebido": pags_embebido,
        "paginas_ocr": pags_ocr,
        "ocr_aplicado": pags_ocr > 0,
        "es_escaneado": (total > 0 and pags_embebido == 0),
        "metodo": metodo,
    }


def _extraer_con_herramientas_cli(origen, es_bytes, max_paginas_ocr, dpi, min_chars_pagina, habilitar_ocr):
    with tempfile.TemporaryDirectory(prefix="gemma_pdf_cli_") as tmp_dir:
        if es_bytes:
            ruta_pdf = os.path.join(tmp_dir, "doc.pdf")
            with open(ruta_pdf, "wb") as f:
                f.write(origen)
        else:
            ruta_pdf = str(origen)

        texto = ""
        if shutil.which("pdftotext"):
            try:
                r = resiliencia.ejecutar_proceso_auxiliar(
                    ["pdftotext", "-layout", ruta_pdf, "-"],
                    timeout=30,
                    servicio="ocr_poppler",
                    operacion="pdftotext",
                )
                if r.returncode == 0:
                    texto = (r.stdout or "").strip()
            except Exception:
                texto = ""

        if len(texto) < min_chars_pagina:
            for mod_name in ("pypdf", "PyPDF2"):
                try:
                    mod = __import__(mod_name)
                    reader = mod.PdfReader(io.BytesIO(origen) if es_bytes else ruta_pdf)
                    cand = "\n".join(pg.extract_text() or "" for pg in reader.pages).strip()
                    if len(cand) > len(texto):
                        texto = cand
                        break
                except Exception:
                    pass

        if len(texto) >= min_chars_pagina:
            return {
                "texto": re.sub(r"\n{3,}", "\n\n", texto).strip(),
                "paginas": 1,
                "paginas_embebido": 1,
                "paginas_ocr": 0,
                "ocr_aplicado": False,
                "es_escaneado": False,
                "metodo": "embebido",
            }

        pags_ocr = 0
        partes_ocr = []
        bin_tess = shutil.which("tesseract") if habilitar_ocr else None
        bin_ppm = shutil.which("pdftoppm") if habilitar_ocr else None
        idioma = _idioma_tesseract(bin_tess) if bin_tess else None
        if bin_tess and bin_ppm and idioma:
            pref = os.path.join(tmp_dir, "pag")
            try:
                resiliencia.ejecutar_proceso_auxiliar(
                    ["pdftoppm", "-png", "-r", str(dpi), "-f", "1", "-l", str(max_paginas_ocr), ruta_pdf, pref],
                    timeout=45,
                    servicio="ocr_poppler",
                    operacion="pdftoppm",
                    text=False,
                )
                for fn in sorted(os.listdir(tmp_dir)):
                    if fn.startswith("pag") and fn.endswith(".png"):
                        t_pg = _ocr_imagen(os.path.join(tmp_dir, fn), bin_tess, idioma)
                        if t_pg:
                            pags_ocr += 1
                            partes_ocr.append(t_pg)
            except Exception:
                pass

        texto_final = re.sub(r"\n{3,}", "\n\n", "\n\n".join(partes_ocr) or texto).strip()
        return {
            "texto": texto_final,
            "paginas": max(1, pags_ocr) if texto_final else 0,
            "paginas_embebido": 0,
            "paginas_ocr": pags_ocr,
            "ocr_aplicado": pags_ocr > 0,
            "es_escaneado": True,
            "metodo": "ocr" if pags_ocr > 0 else "sin_texto",
        }


def extraer_texto_pdf(
    origen_bytes_o_ruta,
    max_paginas_ocr=MAX_PAGINAS_OCR_DEFECTO,
    dpi=200,
    min_chars_pagina=MIN_CHARS_PAGINA_DEFECTO,
    habilitar_ocr=True,
):
    """Extrae texto de un PDF (bytes o ruta) aplicando OCR automáticamente en páginas escaneadas."""
    if not origen_bytes_o_ruta:
        return {
            "texto": "",
            "paginas": 0,
            "paginas_embebido": 0,
            "paginas_ocr": 0,
            "ocr_aplicado": False,
            "es_escaneado": False,
            "metodo": "sin_texto",
        }

    es_bytes = isinstance(origen_bytes_o_ruta, (bytes, bytearray))
    origen = bytes(origen_bytes_o_ruta) if es_bytes else str(origen_bytes_o_ruta)

    res = None
    try:
        res = _extraer_con_pymupdf(
            origen, es_bytes, int(max_paginas_ocr), int(dpi), int(min_chars_pagina), bool(habilitar_ocr)
        )
    except Exception:
        res = None

    if res is not None:
        return res

    return _extraer_con_herramientas_cli(
        origen, es_bytes, int(max_paginas_ocr), int(dpi), int(min_chars_pagina), bool(habilitar_ocr)
    )


def leer_texto_pdf(
    origen_bytes_o_ruta,
    max_paginas_ocr=MAX_PAGINAS_OCR_DEFECTO,
    dpi=200,
    min_chars_pagina=MIN_CHARS_PAGINA_DEFECTO,
    habilitar_ocr=True,
):
    """Devuelve solo el texto extraído (con respaldo OCR si no hay texto embebido)."""
    return extraer_texto_pdf(
        origen_bytes_o_ruta,
        max_paginas_ocr=max_paginas_ocr,
        dpi=dpi,
        min_chars_pagina=min_chars_pagina,
        habilitar_ocr=habilitar_ocr,
    )["texto"]
