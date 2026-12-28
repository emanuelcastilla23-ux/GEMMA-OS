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
import subprocess
import sys
import tempfile
import time
import warnings
from functools import lru_cache

import resiliencia
import subprocess_compat

MAX_PAGINAS_OCR_DEFECTO = 15
MAX_PAGINAS_OCR_CICLO = 10
MAX_SEGUNDOS_OCR_CICLO = 60
MIN_CHARS_PAGINA_DEFECTO = 25
_EXCEPCIONES_TIMEOUT = (TimeoutError, subprocess.TimeoutExpired, resiliencia.ErrorServicioTimeout)


def _resultado_vacio(metodo="sin_texto", es_escaneado=False):
    return {
        "texto": "",
        "paginas": 0,
        "paginas_embebido": 0,
        "paginas_ocr": 0,
        "ocr_aplicado": False,
        "es_escaneado": es_escaneado,
        "metodo": metodo,
        "ocr_pendiente": False,
        "ocr_omitido_motivo": "",
    }


def _es_pdf_valido(origen, es_bytes):
    if es_bytes:
        return bool(origen) and origen[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"%PDF-")
    try:
        if not os.path.isfile(origen) or os.path.getsize(origen) <= 0:
            return False
        with open(origen, "rb") as f:
            inicio = f.read(1024)
        return inicio.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"%PDF-")
    except OSError:
        return False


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


def _resolver_tesseract():
    return subprocess_compat.resolver_tesseract(which_fn=shutil.which)


def _entorno_tesseract(bin_tesseract):
    return subprocess_compat.entorno_tesseract(bin_tesseract=bin_tesseract)


def _renderizar_paginas_pymupdf(ruta_pdf, tmp_dir, max_paginas_ocr, dpi):
    mod = _importar_pymupdf()
    if mod is None:
        return None, 0
    doc = mod.open(ruta_pdf)
    try:
        total = len(doc)
        limite = min(total, max_paginas_ocr) if max_paginas_ocr > 0 else total
        renderizadas = 0
        for idx in range(limite):
            img_path = os.path.join(tmp_dir, f"pag-{idx + 1:03d}.png")
            doc[idx].get_pixmap(dpi=dpi).save(img_path)
            renderizadas += 1
        return total, renderizadas
    finally:
        try:
            doc.close()
        except Exception:
            pass


@lru_cache(maxsize=4)
def _idioma_tesseract(bin_tesseract):
    if not bin_tesseract:
        return None
    env_tess = _entorno_tesseract(bin_tesseract)
    try:
        r = resiliencia.ejecutar_proceso_auxiliar(
            [bin_tesseract, "--list-langs"],
            timeout=10,
            servicio="ocr_tesseract",
            operacion="tesseract_list_langs",
            env=env_tess,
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


def _registrar_traza_ocr(motivo, detalle=""):
    """Registra una traza breve y sanitizada en stderr cuando el OCR se omite o falla."""
    texto = f"{motivo}: {detalle}" if detalle else str(motivo)
    texto = re.sub(r"[\r\n\t]+", " ", texto).strip()[:240]
    try:
        import bitacora_ejecucion

        texto = bitacora_ejecucion.sanitizar_texto(texto)
    except Exception:
        pass
    try:
        sys.stderr.write(f"[ocr_pdf_rama] {texto}\n")
        sys.stderr.flush()
    except Exception:
        pass


def _ocr_imagen(ruta_png, bin_tesseract, idioma, timeout=30):
    if not bin_tesseract or not idioma or not os.path.isfile(ruta_png):
        return ""
    env_tess = _entorno_tesseract(bin_tesseract)
    try:
        r = resiliencia.ejecutar_proceso_auxiliar(
            [bin_tesseract, ruta_png, "stdout", "-l", idioma, "--psm", "6"],
            timeout=resiliencia.validar_timeout(timeout, defecto=30.0),
            servicio="ocr_tesseract",
            operacion="tesseract_ocr_pagina",
            env=env_tess,
        )
        if r.returncode == 0:
            return (r.stdout or "").strip()
        raise RuntimeError(f"tesseract devolvió código {r.returncode}")
    except _EXCEPCIONES_TIMEOUT:
        raise
    except FileNotFoundError:
        raise
    except resiliencia.ErrorResiliencia as exc:
        if isinstance(getattr(exc, "causa", None), FileNotFoundError):
            raise exc.causa from exc
        raise


def _extraer_con_pymupdf(
    origen,
    es_bytes,
    max_paginas_ocr,
    dpi,
    min_chars_pagina,
    habilitar_ocr,
    max_segundos_ocr=None,
    saltar_si_excede_paginas=False,
):
    if not _es_pdf_valido(origen, es_bytes):
        return _resultado_vacio(metodo="invalido", es_escaneado=False)
    mod = _importar_pymupdf()
    if mod is None:
        return None
    doc = mod.open(stream=origen, filetype="pdf") if es_bytes else mod.open(origen)
    try:
        if getattr(doc, "needs_pass", False) or getattr(doc, "is_encrypted", False):
            return _resultado_vacio(metodo="cifrado", es_escaneado=False)
        total = len(doc)
        textos_por_pag = {}
        indices_ocr = []
        pags_embebido = 0
        pags_ocr = 0
        ocr_pendiente = False
        ocr_omitido_motivo = ""

        for idx in range(total):
            txt_emb = (doc[idx].get_text("text") or "").strip()
            textos_por_pag[idx] = txt_emb
            if len(txt_emb) >= min_chars_pagina:
                pags_embebido += 1
            else:
                indices_ocr.append(idx)

        if indices_ocr and habilitar_ocr:
            if saltar_si_excede_paginas and total > max_paginas_ocr:
                ocr_pendiente = True
                ocr_omitido_motivo = "tamano"
            else:
                bin_tess = _resolver_tesseract()
                idioma = _idioma_tesseract(bin_tess) if bin_tess else None
                deadline = (
                    time.monotonic() + max(0.0, float(max_segundos_ocr))
                    if max_segundos_ocr is not None
                    else None
                )
                if not bin_tess:
                    ocr_pendiente = True
                    ocr_omitido_motivo = "falta_tesseract"
                    _registrar_traza_ocr(ocr_omitido_motivo, "Binario tesseract no encontrado en PATH.")
                elif not idioma:
                    ocr_pendiente = True
                    ocr_omitido_motivo = "falta_idioma_tesseract"
                    _registrar_traza_ocr(ocr_omitido_motivo, "Sin idiomas disponibles en tesseract.")
                else:
                    errores_ocr = 0
                    with tempfile.TemporaryDirectory(prefix="gemma_ocr_") as tmp_dir:
                        for idx in indices_ocr:
                            if pags_ocr >= max_paginas_ocr:
                                if saltar_si_excede_paginas:
                                    ocr_pendiente = True
                                    ocr_omitido_motivo = "tamano"
                                break
                            if deadline is not None:
                                restante = deadline - time.monotonic()
                                if restante <= 0:
                                    ocr_pendiente = True
                                    ocr_omitido_motivo = "tiempo"
                                    break
                                timeout_pg = min(30.0, restante)
                            else:
                                timeout_pg = 30.0

                            img_path = os.path.join(tmp_dir, f"pag_{idx + 1}.png")
                            try:
                                doc[idx].get_pixmap(dpi=dpi).save(img_path)
                                txt_ocr = _ocr_imagen(img_path, bin_tess, idioma, timeout=timeout_pg)
                            except _EXCEPCIONES_TIMEOUT:
                                ocr_pendiente = True
                                ocr_omitido_motivo = "tiempo"
                                break
                            except FileNotFoundError:
                                ocr_pendiente = True
                                ocr_omitido_motivo = "falta_tesseract"
                                _registrar_traza_ocr(ocr_omitido_motivo, f"página {idx + 1}: binario no encontrado")
                                break
                            except Exception as exc:
                                errores_ocr += 1
                                _registrar_traza_ocr("error_ocr_paginas", f"página {idx + 1}: {type(exc).__name__}")
                                txt_ocr = ""
                            if txt_ocr:
                                pags_ocr += 1
                                textos_por_pag[idx] = txt_ocr
                            if deadline is not None and time.monotonic() >= deadline:
                                ocr_pendiente = True
                                ocr_omitido_motivo = "tiempo"
                                break
                    if errores_ocr > 0 and pags_ocr == 0 and not ocr_omitido_motivo:
                        ocr_pendiente = True
                        ocr_omitido_motivo = "error_ocr_paginas"

        partes = [textos_por_pag[idx] for idx in range(total) if textos_por_pag.get(idx)]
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
        "ocr_pendiente": ocr_pendiente,
        "ocr_omitido_motivo": ocr_omitido_motivo,
    }


def _contar_paginas_cli(origen, es_bytes, ruta_pdf):
    for mod_name in ("pypdf", "PyPDF2"):
        try:
            mod = __import__(mod_name)
            reader = mod.PdfReader(io.BytesIO(origen) if es_bytes else ruta_pdf)
            return len(reader.pages)
        except Exception:
            pass
    if shutil.which("pdfinfo"):
        try:
            r = resiliencia.ejecutar_proceso_auxiliar(
                ["pdfinfo", ruta_pdf],
                timeout=10,
                servicio="ocr_poppler",
                operacion="pdfinfo",
            )
            if r.returncode == 0:
                m = re.search(r"^Pages:\s*(\d+)", r.stdout or "", re.MULTILINE)
                if m:
                    return int(m.group(1))
        except Exception:
            pass
    return 0


def _extraer_con_herramientas_cli(
    origen,
    es_bytes,
    max_paginas_ocr,
    dpi,
    min_chars_pagina,
    habilitar_ocr,
    max_segundos_ocr=None,
    saltar_si_excede_paginas=False,
    permitir_pymupdf_render=True,
):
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
                "ocr_pendiente": False,
                "ocr_omitido_motivo": "",
            }

        total_cli = _contar_paginas_cli(origen, es_bytes, ruta_pdf) if habilitar_ocr else 0
        ocr_pendiente = False
        ocr_omitido_motivo = ""
        if habilitar_ocr and saltar_si_excede_paginas and total_cli > max_paginas_ocr:
            return {
                "texto": texto,
                "paginas": total_cli,
                "paginas_embebido": 0,
                "paginas_ocr": 0,
                "ocr_aplicado": False,
                "es_escaneado": True,
                "metodo": "sin_texto",
                "ocr_pendiente": True,
                "ocr_omitido_motivo": "tamano",
            }

        pags_ocr = 0
        partes_ocr = []
        bin_tess = _resolver_tesseract() if habilitar_ocr else None
        bin_ppm = shutil.which("pdftoppm") if habilitar_ocr else None
        usar_pymupdf_render = bool(
            habilitar_ocr and bin_tess and not bin_ppm and permitir_pymupdf_render and _importar_pymupdf() is not None
        )
        idioma = _idioma_tesseract(bin_tess) if bin_tess else None
        deadline = (
            time.monotonic() + max(0.0, float(max_segundos_ocr))
            if max_segundos_ocr is not None
            else None
        )
        if habilitar_ocr:
            if not bin_tess:
                ocr_pendiente = True
                ocr_omitido_motivo = "falta_tesseract"
                _registrar_traza_ocr(ocr_omitido_motivo, "Binario tesseract no encontrado en PATH.")
            elif not bin_ppm and not usar_pymupdf_render:
                ocr_pendiente = True
                ocr_omitido_motivo = "falta_pdftoppm"
                _registrar_traza_ocr(ocr_omitido_motivo, "Binario pdftoppm no encontrado en PATH.")
            elif not idioma:
                ocr_pendiente = True
                ocr_omitido_motivo = "falta_idioma_tesseract"
                _registrar_traza_ocr(ocr_omitido_motivo, "Sin idiomas disponibles en tesseract.")
            else:
                pref = os.path.join(tmp_dir, "pag")
                errores_ocr = 0
                try:
                    if deadline is not None and deadline - time.monotonic() <= 0:
                        ocr_pendiente = True
                        ocr_omitido_motivo = "tiempo"
                    else:
                        if bin_ppm:
                            t_ppm = min(45.0, deadline - time.monotonic()) if deadline is not None else 45.0
                            resiliencia.ejecutar_proceso_auxiliar(
                                [bin_ppm, "-png", "-r", str(dpi), "-f", "1", "-l", str(max_paginas_ocr), ruta_pdf, pref],
                                timeout=t_ppm,
                                servicio="ocr_poppler",
                                operacion="pdftoppm",
                                text=False,
                            )
                        else:
                            total_fitz, _ = _renderizar_paginas_pymupdf(ruta_pdf, tmp_dir, max_paginas_ocr, dpi)
                            if total_fitz and not total_cli:
                                total_cli = total_fitz
                        for fn in sorted(os.listdir(tmp_dir)):
                            if not (fn.startswith("pag") and fn.endswith(".png")):
                                continue
                            if deadline is not None:
                                restante = deadline - time.monotonic()
                                if restante <= 0:
                                    ocr_pendiente = True
                                    ocr_omitido_motivo = "tiempo"
                                    break
                                timeout_pg = min(30.0, restante)
                            else:
                                timeout_pg = 30.0
                            try:
                                t_pg = _ocr_imagen(os.path.join(tmp_dir, fn), bin_tess, idioma, timeout=timeout_pg)
                            except _EXCEPCIONES_TIMEOUT:
                                ocr_pendiente = True
                                ocr_omitido_motivo = "tiempo"
                                break
                            except FileNotFoundError:
                                ocr_pendiente = True
                                ocr_omitido_motivo = "falta_tesseract"
                                _registrar_traza_ocr(ocr_omitido_motivo, f"{fn}: binario no encontrado")
                                break
                            except Exception as exc:
                                errores_ocr += 1
                                _registrar_traza_ocr("error_ocr_paginas", f"{fn}: {type(exc).__name__}")
                                t_pg = ""
                            if t_pg:
                                pags_ocr += 1
                                partes_ocr.append(t_pg)
                            if deadline is not None and time.monotonic() >= deadline:
                                ocr_pendiente = True
                                ocr_omitido_motivo = "tiempo"
                                break
                except _EXCEPCIONES_TIMEOUT:
                    ocr_pendiente = True
                    ocr_omitido_motivo = "tiempo"
                except FileNotFoundError as exc:
                    ocr_pendiente = True
                    ocr_omitido_motivo = "falta_pdftoppm" if "pdftoppm" in str(exc).lower() else "falta_tesseract"
                    _registrar_traza_ocr(ocr_omitido_motivo, "Binario no encontrado al ejecutar OCR CLI.")
                except resiliencia.ErrorResiliencia as exc:
                    if isinstance(getattr(exc, "causa", None), FileNotFoundError):
                        ocr_pendiente = True
                        ocr_omitido_motivo = "falta_pdftoppm" if exc.operacion == "pdftoppm" else "falta_tesseract"
                        _registrar_traza_ocr(ocr_omitido_motivo, f"{exc.operacion}: binario no encontrado")
                    elif deadline is not None and time.monotonic() >= deadline:
                        ocr_pendiente = True
                        ocr_omitido_motivo = "tiempo"
                    else:
                        errores_ocr += 1
                        ocr_pendiente = True
                        ocr_omitido_motivo = "error_ocr_paginas"
                        _registrar_traza_ocr(ocr_omitido_motivo, f"{exc.operacion}: {type(exc).__name__}")
                except Exception as exc:
                    if deadline is not None and time.monotonic() >= deadline:
                        ocr_pendiente = True
                        ocr_omitido_motivo = "tiempo"
                    else:
                        errores_ocr += 1
                        ocr_pendiente = True
                        ocr_omitido_motivo = "error_ocr_paginas"
                        _registrar_traza_ocr(ocr_omitido_motivo, type(exc).__name__)
                if errores_ocr > 0 and pags_ocr == 0 and not ocr_omitido_motivo:
                    ocr_pendiente = True
                    ocr_omitido_motivo = "error_ocr_paginas"

        texto_final = re.sub(r"\n{3,}", "\n\n", "\n\n".join(partes_ocr) or texto).strip()
        return {
            "texto": texto_final,
            "paginas": total_cli or (max(1, pags_ocr) if texto_final else 0),
            "paginas_embebido": 0,
            "paginas_ocr": pags_ocr,
            "ocr_aplicado": pags_ocr > 0,
            "es_escaneado": True,
            "metodo": "ocr" if pags_ocr > 0 else "sin_texto",
            "ocr_pendiente": ocr_pendiente,
            "ocr_omitido_motivo": ocr_omitido_motivo,
        }


def extraer_texto_pdf(
    origen_bytes_o_ruta,
    max_paginas_ocr=MAX_PAGINAS_OCR_DEFECTO,
    dpi=200,
    min_chars_pagina=MIN_CHARS_PAGINA_DEFECTO,
    habilitar_ocr=True,
    max_segundos_ocr=None,
    saltar_si_excede_paginas=False,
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
            "ocr_pendiente": False,
            "ocr_omitido_motivo": "",
        }

    es_bytes = isinstance(origen_bytes_o_ruta, (bytes, bytearray))
    origen = bytes(origen_bytes_o_ruta) if es_bytes else str(origen_bytes_o_ruta)

    if not _es_pdf_valido(origen, es_bytes):
        return _resultado_vacio(metodo="invalido", es_escaneado=False)

    res = None
    try:
        res = _extraer_con_pymupdf(
            origen,
            es_bytes,
            int(max_paginas_ocr),
            int(dpi),
            int(min_chars_pagina),
            bool(habilitar_ocr),
            max_segundos_ocr=max_segundos_ocr,
            saltar_si_excede_paginas=bool(saltar_si_excede_paginas),
        )
    except Exception:
        res = None

    if res is not None:
        return res

    return _extraer_con_herramientas_cli(
        origen,
        es_bytes,
        int(max_paginas_ocr),
        int(dpi),
        int(min_chars_pagina),
        bool(habilitar_ocr),
        max_segundos_ocr=max_segundos_ocr,
        saltar_si_excede_paginas=bool(saltar_si_excede_paginas),
        permitir_pymupdf_render=False,
    )


def leer_texto_pdf(
    origen_bytes_o_ruta,
    max_paginas_ocr=MAX_PAGINAS_OCR_DEFECTO,
    dpi=200,
    min_chars_pagina=MIN_CHARS_PAGINA_DEFECTO,
    habilitar_ocr=True,
    max_segundos_ocr=None,
    saltar_si_excede_paginas=False,
):
    """Devuelve solo el texto extraído (con respaldo OCR si no hay texto embebido)."""
    return extraer_texto_pdf(
        origen_bytes_o_ruta,
        max_paginas_ocr=max_paginas_ocr,
        dpi=dpi,
        min_chars_pagina=min_chars_pagina,
        habilitar_ocr=habilitar_ocr,
        max_segundos_ocr=max_segundos_ocr,
        saltar_si_excede_paginas=saltar_si_excede_paginas,
    )["texto"]
