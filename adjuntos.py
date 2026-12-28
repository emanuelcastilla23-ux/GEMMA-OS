import base64
import html
import json
import mimetypes
import os
import re
import shutil
import subprocess_compat as subprocess
import tempfile
import time
import zipfile
from functools import lru_cache

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QFileDialog

# Rutas de los archivos elegidos que aun no se han enviado
pendientes = []
_miniaturas = {}

EXT_TEXTO = {
    ".txt", ".md", ".csv", ".json", ".py", ".js", ".html", ".css", ".xml",
    ".yaml", ".yml", ".log", ".ini", ".toml", ".sh",
}
LIMITE = 30000
MAX_PAGINAS_OCR = 20
FILTRO = (
    "Imágenes, documentos y audios (*.png *.jpg *.jpeg *.webp *.gif *.pdf "
    "*.docx *.txt *.md *.csv *.json *.py *.mp3 *.wav *.ogg *.m4a);;"
    "Todos los archivos (*)"
)

# JavaScript: boton del clip, tarjetas con los archivos y envio solo con adjunto
JS_ADJ = r"""
(function () {
  const css = document.createElement("style");
  css.textContent =
    "#entrada{right:56px!important}" +
    "#adj{position:fixed;right:8px;bottom:8px;width:40px;height:40px;border:0;" +
    "border-radius:50%;background:rgba(255,255,255,.95);cursor:pointer;" +
    "font-size:18px;box-shadow:0 4px 14px rgba(0,0,0,.25)}" +
    "#bandeja{position:fixed;left:8px;right:8px;bottom:56px;display:none;gap:10px;" +
    "overflow-x:auto;padding:8px 6px 4px}" +
    "body.conadj #bandeja{display:flex}" +
    "body.conadj .bubble{bottom:150px!important}" +
    ".tarj{position:relative;flex:0 0 auto;width:78px;height:78px;border-radius:12px;" +
    "border:1px solid rgba(255,255,255,.28);background:#2b2b30 center/cover no-repeat;" +
    "box-shadow:0 4px 14px rgba(0,0,0,.4)}" +
    ".tarj .ins{position:absolute;left:0;right:0;top:0;bottom:0;display:flex;" +
    "align-items:center;justify-content:center;font:600 26px Segoe UI,Arial,sans-serif}" +
    ".tarj .tipo{position:absolute;left:5px;bottom:5px;background:rgba(0,0,0,.7);" +
    "color:#fff;border-radius:6px;padding:1px 6px;font:600 10px Segoe UI,Arial,sans-serif}" +
    ".tarj .x{position:absolute;top:-7px;right:-7px;width:20px;height:20px;border:0;" +
    "border-radius:50%;background:#111;color:#fff;font-size:11px;line-height:20px;" +
    "padding:0;cursor:pointer;box-shadow:0 1px 4px rgba(0,0,0,.5)}";
  document.head.appendChild(css);

  const b = document.createElement("button");
  b.id = "adj";
  b.title = "Adjuntar imagen, audio o documento";
  b.textContent = "📎";
  b.addEventListener("click", function () {
    window._quitar = -1;
    console.log("__ADJUNTAR__");
  });
  document.body.appendChild(b);

  const bandeja = document.createElement("div");
  bandeja.id = "bandeja";
  document.body.appendChild(bandeja);

  const caja = document.getElementById("entrada");

  window.actualizarAdjuntos = function (lista) {
    bandeja.textContent = "";
    lista.forEach(function (a, i) {
      const t = document.createElement("div");
      t.className = "tarj";
      t.title = a.nombre;
      if (a.mini) {
        t.style.backgroundImage = "url(" + a.mini + ")";
      } else {
        const ins = document.createElement("div");
        ins.className = "ins";
        ins.textContent = a.icono;
        t.appendChild(ins);
      }
      const tipo = document.createElement("div");
      tipo.className = "tipo";
      tipo.textContent = a.ext;
      t.appendChild(tipo);
      const x = document.createElement("button");
      x.className = "x";
      x.title = "Quitar";
      x.textContent = "✕";
      x.addEventListener("click", function () {
        window._quitar = i;
        console.log("__ADJUNTAR__");
      });
      t.appendChild(x);
      bandeja.appendChild(t);
    });
    caja.dataset.adj = String(lista.length);
    caja.placeholder = lista.length
      ? "Dime qué hacer con el archivo y pulsa Enter"
      : "Escribeme algo y pulsa Enter";
    document.body.classList.toggle("conadj", lista.length > 0);
  };

  // Ctrl+V: pegar capturas de pantalla o archivos copiados
  document.addEventListener("paste", function (e) {
    const cd = e.clipboardData;
    if (!cd) return;
    let archivo = false;
    for (let i = 0; i < cd.items.length; i++) {
      if (cd.items[i].kind === "file") archivo = true;
    }
    if (archivo || !cd.getData("text/plain")) {
      e.preventDefault();
      console.log("__PEGAR__");
    }
  });

  // Enter con la caja vacia pero con archivos adjuntos: se envian igual
  caja.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !caja.value.trim() && Number(caja.dataset.adj || 0) > 0) {
      setEstado("pensando");
      console.log("__ENVIAR__" + "Mira lo que te adjunto y dime que ves.");
    }
  }, true);
})();
"""

ICONOS = {
    "PDF": "📕", "DOCX": "📘", "TXT": "📄", "MD": "📄", "CSV": "📊",
    "MP3": "🎵", "WAV": "🎵", "OGG": "🎵", "M4A": "🎵",
}


def _imagen_a_data_url(ruta):
    img = QImage(ruta)
    if img.isNull():
        return ""
    img = img.scaled(160, 160, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return "data:image/png;base64," + base64.b64encode(bytes(ba.data())).decode()


def _importar_pymupdf():
    try:
        import pymupdf
        return pymupdf
    except Exception:
        pass
    try:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import fitz
            return fitz
    except Exception:
        return None


def _resolver_tesseract():
    return subprocess.resolver_tesseract(which_fn=shutil.which)


def _entorno_tesseract(bin_tesseract):
    return subprocess.entorno_tesseract(bin_tesseract=bin_tesseract)


def _pdf_a_data_url(ruta):
    if shutil.which("pdftoppm"):
        try:
            with tempfile.TemporaryDirectory() as d:
                base = os.path.join(d, "mini")
                subprocess.run(
                    ["pdftoppm", "-png", "-scale-to", "160", "-f", "1", "-l", "1",
                     "-singlefile", ruta, base],
                    capture_output=True,
                    timeout=30,
                    **subprocess.kwargs_subproceso_oculto(),
                )
                with open(base + ".png", "rb") as f:
                    return "data:image/png;base64," + base64.b64encode(f.read()).decode()
        except Exception:
            pass
    mod = _importar_pymupdf()
    if mod is not None:
        doc = None
        try:
            doc = mod.open(ruta)
            if len(doc) > 0:
                pagina = doc[0]
                rect = pagina.rect
                lado_max = max(rect.width, rect.height, 1.0)
                escala = 160.0 / lado_max
                pix = pagina.get_pixmap(matrix=mod.Matrix(escala, escala))
                return "data:image/png;base64," + base64.b64encode(pix.tobytes("png")).decode()
        except Exception:
            pass
        finally:
            if doc is not None:
                try:
                    doc.close()
                except Exception:
                    pass
    return ""


def miniatura(ruta):
    if ruta in _miniaturas:
        return _miniaturas[ruta]
    mime = mimetypes.guess_type(ruta)[0] or ""
    ext = os.path.splitext(ruta)[1].lower()
    url = ""
    try:
        if mime.startswith("image/"):
            url = _imagen_a_data_url(ruta)
        elif ext == ".pdf":
            url = _pdf_a_data_url(ruta)
    except Exception:
        url = ""
    _miniaturas[ruta] = url
    return url


def js_placeholder():
    """Redibuja las tarjetas de archivos adjuntos en la ventana."""
    datos = []
    for r in pendientes:
        ext = os.path.splitext(r)[1].lstrip(".").upper() or "ARCHIVO"
        datos.append(
            {
                "nombre": os.path.basename(r),
                "ext": ext,
                "icono": ICONOS.get(ext, "📎"),
                "mini": miniatura(r),
            }
        )
    return (
        "if (window.actualizarAdjuntos) window.actualizarAdjuntos("
        + json.dumps(datos)
        + ");"
    )


def programar_dialogo(padre, avisar):
    def abrir():
        rutas, _ = QFileDialog.getOpenFileNames(
            padre, "Adjuntar archivos", os.path.expanduser("~"), FILTRO
        )
        if rutas:
            pendientes.extend(rutas)
            avisar()

    def decidir(quitar):
        # La pagina deja en _quitar el numero de la tarjeta si se pulso la X
        if isinstance(quitar, (int, float)) and quitar >= 0:
            i = int(quitar)
            if i < len(pendientes):
                del pendientes[i]
            avisar()
        else:
            QTimer.singleShot(0, abrir)

    js = (
        "(function(){var q=(typeof window._quitar==\"number\")?window._quitar:-1;"
        "window._quitar=-1;return q;})()"
    )
    try:
        padre.page().runJavaScript(js, decidir)
    except TypeError:
        padre.page().runJavaScript(js, 0, decidir)


def pegar_portapapeles():
    from PySide6.QtWidgets import QApplication

    cb = QApplication.clipboard()
    md = cb.mimeData()
    if md is None:
        return False
    nuevas = []
    if md.hasUrls():
        for u in md.urls():
            if u.isLocalFile() and os.path.isfile(u.toLocalFile()):
                nuevas.append(u.toLocalFile())
    if not nuevas and md.hasImage():
        img = cb.image()
        if not img.isNull():
            carpeta = os.path.join(tempfile.gettempdir(), "avatar_pegados")
            os.makedirs(carpeta, exist_ok=True)
            ruta = os.path.join(
                carpeta, "captura_" + time.strftime("%Y%m%d_%H%M%S") + ".png"
            )
            if img.save(ruta, "PNG"):
                nuevas.append(ruta)
    if not nuevas:
        return False
    pendientes.extend(nuevas)
    return True


def texto_docx(ruta):
    with zipfile.ZipFile(ruta) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
        nombres_imagenes = [
            nombre for nombre in z.namelist()
            if nombre.startswith("word/media/") and not nombre.endswith("/")
        ]
        imagenes = [
            (nombre, z.read(nombre))
            for nombre in nombres_imagenes[:MAX_PAGINAS_OCR]
        ]
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<[^>]+>", "", xml)
    partes = [html.unescape(xml).strip()]
    if imagenes and _resolver_tesseract():
        with tempfile.TemporaryDirectory(prefix="avatar_docx_ocr_") as temporal:
            for indice, (nombre, contenido) in enumerate(imagenes, 1):
                ruta_imagen = os.path.join(temporal, f"imagen_{indice}")
                with open(ruta_imagen, "wb") as archivo:
                    archivo.write(contenido)
                texto = _ocr_imagen(ruta_imagen)
                if texto:
                    partes.append(
                        f"[OCR aproximado de imagen incrustada ({os.path.basename(nombre)}); "
                        f"idioma { _idioma_ocr() or 'no disponible' }]\n{texto}"
                    )
            if len(nombres_imagenes) > MAX_PAGINAS_OCR:
                partes.append(
                    f"[OCR limitado a las primeras {MAX_PAGINAS_OCR} imágenes "
                    f"incrustadas de {len(nombres_imagenes)}.]"
                )
    return "\n\n".join(parte for parte in partes if parte)


@lru_cache(maxsize=1)
def _idioma_ocr():
    bin_tess = _resolver_tesseract()
    if not bin_tess:
        return None
    try:
        r = subprocess.run(
            [bin_tess, "--list-langs"],
            capture_output=True,
            text=True,
            timeout=10,
            env=_entorno_tesseract(bin_tess),
            **subprocess.kwargs_subproceso_oculto(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    idiomas = set((r.stdout or "").splitlines()[1:])
    if "spa" in idiomas and "eng" in idiomas:
        return "spa+eng"
    if "spa" in idiomas:
        return "spa"
    if "eng" in idiomas:
        return "eng"
    return None


def _ocr_imagen(ruta):
    bin_tess = _resolver_tesseract()
    idioma = _idioma_ocr()
    if not bin_tess or not idioma:
        return ""
    try:
        r = subprocess.run(
            [bin_tess, ruta, "stdout", "-l", idioma, "--psm", "6"],
            capture_output=True,
            text=True,
            timeout=30,
            env=_entorno_tesseract(bin_tess),
            **subprocess.kwargs_subproceso_oculto(),
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return (r.stdout or "").strip() if r.returncode == 0 else ""


def _renderizar_pdf_pymupdf(ruta, directorio, max_paginas=MAX_PAGINAS_OCR, dpi=200):
    mod = _importar_pymupdf()
    if mod is None:
        return [], 0
    doc = mod.open(ruta)
    try:
        total = len(doc)
        limite = min(total, max_paginas) if max_paginas > 0 else total
        imagenes = []
        for idx in range(limite):
            destino = os.path.join(directorio, f"pagina-{idx + 1:03d}.png")
            doc[idx].get_pixmap(dpi=dpi).save(destino)
            imagenes.append(destino)
        return imagenes, total
    finally:
        try:
            doc.close()
        except Exception:
            pass


def _ocr_pdf(ruta):
    bin_tess = _resolver_tesseract()
    if not bin_tess:
        return ""
    tiene_ppm = bool(shutil.which("pdftoppm"))
    if not tiene_ppm and _importar_pymupdf() is None:
        return ""
    total = None
    if tiene_ppm:
        try:
            info = subprocess.run(
                ["pdfinfo", ruta],
                capture_output=True,
                text=True,
                timeout=15,
                **subprocess.kwargs_subproceso_oculto(),
            )
            coincidencia = re.search(r"^Pages:\s*(\d+)\s*$", info.stdout or "", re.M)
            total = int(coincidencia.group(1)) if coincidencia else None
        except (OSError, ValueError, subprocess.SubprocessError):
            total = None

    limite = min(total, MAX_PAGINAS_OCR) if total else MAX_PAGINAS_OCR
    textos = []
    with tempfile.TemporaryDirectory(prefix="avatar_pdf_ocr_") as temporal:
        if tiene_ppm:
            for pagina in range(1, limite + 1):
                prefijo = os.path.join(temporal, "pagina")
                try:
                    render = subprocess.run(
                        [
                            "pdftoppm", "-png", "-scale-to", "2200",
                            "-f", str(pagina), "-l", str(pagina), "-singlefile",
                            ruta, prefijo,
                        ],
                        capture_output=True,
                        timeout=30,
                        **subprocess.kwargs_subproceso_oculto(),
                    )
                    if render.returncode != 0:
                        continue
                    imagen = prefijo + ".png"
                    texto = _ocr_imagen(imagen)
                    if texto:
                        textos.append(f"[Página {pagina}]\n{texto}")
                except (OSError, subprocess.SubprocessError):
                    continue
        else:
            try:
                imagenes, total = _renderizar_pdf_pymupdf(ruta, temporal, max_paginas=MAX_PAGINAS_OCR, dpi=200)
                limite = min(total, MAX_PAGINAS_OCR) if total else MAX_PAGINAS_OCR
            except Exception:
                imagenes = []
            for pagina, imagen in enumerate(imagenes, 1):
                texto = _ocr_imagen(imagen)
                if texto:
                    textos.append(f"[Página {pagina}]\n{texto}")
    if total and total > limite:
        textos.append(
            f"[OCR limitado a las primeras {limite} de {total} páginas. "
            "Adjunta el resto por separado para revisarlo.]"
        )
    if textos:
        idioma = _idioma_ocr() or "no disponible"
        textos.insert(
            0,
            f"[OCR local aproximado; idioma {idioma}. Verifica nombres, fechas y números "
            "en el documento original.]",
        )
    return "\n\n".join(textos)


def pdf_a_imagenes(ruta, directorio, max_paginas=MAX_PAGINAS_OCR):
    if not shutil.which("pdftoppm"):
        if _importar_pymupdf() is None:
            return [], "No está disponible el conversor de PDF a imagen."
        try:
            imagenes, total = _renderizar_pdf_pymupdf(ruta, directorio, max_paginas=max_paginas, dpi=200)
        except Exception:
            return [], "No pude convertir el PDF escaneado a imágenes."
        nota = ""
        if total and total > len(imagenes):
            nota = f"Se adjuntan las primeras {len(imagenes)} de {total} páginas del PDF."
        return imagenes, nota
    try:
        info = subprocess.run(
            ["pdfinfo", ruta],
            capture_output=True,
            text=True,
            timeout=15,
            **subprocess.kwargs_subproceso_oculto(),
        )
        coincidencia = re.search(r"^Pages:\s*(\d+)\s*$", info.stdout or "", re.M)
        total = int(coincidencia.group(1)) if coincidencia else None
    except (OSError, ValueError, subprocess.SubprocessError):
        total = None

    limite = min(total, max_paginas) if total else max_paginas
    prefijo = os.path.join(directorio, "pagina")
    try:
        render = subprocess.run(
            [
                "pdftoppm", "-png", "-scale-to", "2200",
                "-f", "1", "-l", str(limite), ruta, prefijo,
            ],
            capture_output=True,
            timeout=max(30, limite * 3),
            **subprocess.kwargs_subproceso_oculto(),
        )
    except (OSError, subprocess.SubprocessError):
        return [], "No pude convertir el PDF escaneado a imágenes."
    if render.returncode != 0:
        return [], "No pude convertir el PDF escaneado a imágenes."

    imagenes = sorted(
        os.path.join(directorio, nombre)
        for nombre in os.listdir(directorio)
        if nombre.startswith("pagina-") and nombre.endswith(".png")
    )
    nota = ""
    if total and total > limite:
        nota = f"Se adjuntan las primeras {limite} de {total} páginas del PDF."
    return imagenes, nota


def texto_pdf(ruta):
    texto = ""
    if shutil.which("pdftotext"):
        try:
            r = subprocess.run(
                ["pdftotext", "-layout", ruta, "-"],
                capture_output=True,
                text=True,
                timeout=60,
                **subprocess.kwargs_subproceso_oculto(),
            )
            texto = r.stdout if r.returncode == 0 else ""
        except (OSError, subprocess.SubprocessError):
            texto = ""
    if len(texto.strip()) < 40:
        mod = _importar_pymupdf()
        if mod is not None:
            doc = None
            try:
                doc = mod.open(ruta)
                cand = "\n\n".join((p.get_text("text") or "") for p in doc)
                if len(cand.strip()) > len(texto.strip()):
                    texto = cand
            except Exception:
                pass
            finally:
                if doc is not None:
                    try:
                        doc.close()
                    except Exception:
                        pass
    if len(texto.strip()) >= 40:
        return texto
    texto_ocr = _ocr_pdf(ruta)
    return texto_ocr or (texto if texto.strip() else None)


def parte_archivo(ruta, nombre, mime):
    with open(ruta, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    return {
        "type": "file",
        "mime": mime,
        "filename": nombre,
        "url": "data:" + mime + ";base64," + b64,
    }


def construir_partes(texto, rutas):
    partes = [{"type": "text", "text": texto}]
    extra = []
    for ruta in rutas or []:
        nombre = os.path.basename(ruta)
        ext = os.path.splitext(nombre)[1].lower()
        mime = mimetypes.guess_type(ruta)[0] or "application/octet-stream"
        try:
            if mime.startswith("image/"):
                partes.append(parte_archivo(ruta, nombre, mime))
                continue
            if mime.startswith("audio/"):
                extra.append(
                    "[El usuario adjunto el audio " + nombre
                    + ", pero todavia no puedes escucharlo. Dile con amabilidad "
                    "que aun no sabes escuchar audios.]"
                )
                continue
            contenido = None
            if ext in EXT_TEXTO:
                with open(ruta, encoding="utf-8", errors="ignore") as f:
                    contenido = f.read()
            elif ext == ".docx":
                contenido = texto_docx(ruta)
            elif ext == ".pdf":
                contenido = texto_pdf(ruta)
            if contenido and contenido.strip():
                if len(contenido) > LIMITE:
                    contenido = contenido[:LIMITE] + "\n[...recortado...]"
                extra.append("Contenido del archivo " + nombre + ":\n" + contenido)
                if ext == ".pdf" and "[OCR local aproximado" in contenido:
                    partes.append({
                        "type": "file",
                        "mime": "application/pdf",
                        "filename": nombre,
                        "path": ruta,
                    })
            elif ext == ".pdf":
                partes.append(parte_archivo(ruta, nombre, "application/pdf"))
            else:
                extra.append(
                    "[Adjunto " + nombre + ": no se como leer este tipo de archivo.]"
                )
        except Exception as e:
            extra.append("[No pude leer " + nombre + ": " + str(e) + "]")
    if extra:
        partes[0]["text"] = texto + "\n\n" + "\n\n".join(extra)
    return partes


def preparar(texto, rutas):
    """Para opencode run: devuelve (texto final, lista de argumentos -f).

    El texto de los documentos (txt, md, csv, docx, pdf...) se lee aqui y se
    pega dentro del mensaje. Solo las imagenes (y los PDF sin texto, como los
    escaneados) viajan como archivo adjunto con -f.
    """
    args = []
    extra = []
    for ruta in rutas or []:
        nombre = os.path.basename(ruta)
        ext = os.path.splitext(nombre)[1].lower()
        mime = mimetypes.guess_type(ruta)[0] or ""
        try:
            if mime.startswith("image/"):
                args += ["-f", ruta]
                continue
            if mime.startswith("audio/"):
                extra.append(
                    "[El usuario adjunto el audio " + nombre
                    + ", pero todavia no puedes escucharlo. Dile con amabilidad "
                    "que aun no sabes escuchar audios.]"
                )
                continue
            contenido = None
            if ext in EXT_TEXTO:
                with open(ruta, encoding="utf-8", errors="ignore") as f:
                    contenido = f.read()
            elif ext == ".docx":
                contenido = texto_docx(ruta)
            elif ext == ".pdf":
                contenido = texto_pdf(ruta)
            if contenido and contenido.strip():
                if len(contenido) > LIMITE:
                    contenido = contenido[:LIMITE] + "\n[...recortado...]"
                extra.append("Contenido del archivo " + nombre + ":\n" + contenido)
                if ext == ".pdf" and "[OCR local aproximado" in contenido:
                    args += ["-f", ruta]
            elif ext == ".pdf":
                args += ["-f", ruta]  # PDF sin texto (escaneado): que lo vea el modelo
            else:
                extra.append(
                    "[Adjunto " + nombre + ": no se como leer este tipo de archivo.]"
                )
        except Exception as e:
            extra.append("[No pude leer " + nombre + ": " + str(e) + "]")
    if extra:
        texto = texto + "\n\n" + "\n\n".join(extra)
    return texto, args
