#!/usr/bin/env python3
"""Themis · constructor de la base de leyes y sentencias (derecho colombiano).

Uso:
  python3 themis_base.py leyes                    descarga el catálogo de leyes y códigos (Secretaría del Senado)
  python3 themis_base.py sentencias C-1507-00 T-188-17 SU-049-17   descarga sentencias de la Corte Constitucional
  python3 themis_base.py url <URL> "<nombre>"     descarga cualquier página, PDF o DOCX
  python3 themis_base.py archivo <ruta> "<nombre>"  agrega un archivo local (pdf, docx, html, txt)
  python3 themis_base.py listar                   muestra lo que hay en la base
  python3 themis_base.py probar <consulta>        prueba la búsqueda de Themis
"""
import html as htmllib
import io
import os
import re
import shutil
import subprocess_compat as subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.request
import zipfile
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin

import plataforma

BASE_DIR = plataforma.carpeta_asistente("Themis", "base")
SENADO = "https://www.secretariasenado.gov.co/senado/basedoc/%s.html"
CORTE = "https://www.corteconstitucional.gov.co/relatoria/%d/%s.htm"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Themis/1.0"}

CATALOGO = [
    ("constitucion_politica_1991", "Constitución Política de Colombia de 1991"),
    ("codigo_sustantivo_trabajo", "Código Sustantivo del Trabajo (CST)"),
    ("codigo_procedimiento_laboral", "Código Procesal del Trabajo y de la Seguridad Social (CPTSS), Decreto-Ley 2158 de 1948"),
    ("codigo_civil", "Código Civil (CC)"),
    ("codigo_comercio", "Código de Comercio"),
    ("ley_1564_2012", "Código General del Proceso (CGP), Ley 1564 de 2012"),
    ("ley_1437_2011", "CPACA, Ley 1437 de 2011"),
    ("ley_0599_2000", "Código Penal, Ley 599 de 2000"),
    ("ley_0906_2004", "Código de Procedimiento Penal, Ley 906 de 2004"),
    ("ley_1098_2006", "Código de la Infancia y la Adolescencia, Ley 1098 de 2006"),
    ("ley_2220_2022", "Estatuto de Conciliación, Ley 2220 de 2022"),
    ("ley_2213_2022", "Ley 2213 de 2022 (vigencia permanente TIC en actuaciones judiciales)"),
    ("ley_0789_2002", "Ley 789 de 2002 (reforma laboral)"),
    ("ley_0050_1990", "Ley 50 de 1990 (reforma laboral y cesantías)"),
    ("ley_0100_1993", "Ley 100 de 1993 (seguridad social)"),
    ("ley_0054_1990", "Ley 54 de 1990 (unión marital de hecho)"),
]
RUIDO = {"ir al inicio", "imprimir", "inicio", "notas de vigencia", "concordancias", "jurisprudencia",
         "jurisprudencia vigencia", "legislacion anterior", "documento pdf", "subir", "volver"}
RE_SENT = re.compile(r"\b(SU|C|T)\s*-?\s*(\d{1,4})\s*(?:[-/]|\s+DE\s+)\s*(\d{2,4})\b")


def _norm(t):
    s = unicodedata.normalize("NFD", (t or "").lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn").strip()


def _slug(t):
    s = re.sub(r"[^a-z0-9]+", "_", _norm(t)).strip("_")
    return s[:60] or "documento"


def _descargar(url):
    url = (url or "").strip()
    if not url:
        raise ValueError("URL vacía: no se puede descargar")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
            return r.read(), r.headers.get_content_charset(), r.headers.get("Content-Type", "")
    except Exception as e:
        detalle = "%s: %s" % (type(e).__name__, e)
        msg = "no se pudo descargar de forma segura %s sin degradar a HTTP (%s)" % (url, detalle)
        print("[themis_base] %s" % msg, file=sys.stderr)
        raise RuntimeError(msg) from e


def _decodificar(datos, charset):
    for enc in (charset, "utf-8", "cp1252"):
        if not enc:
            continue
        try:
            return datos.decode(enc)
        except Exception:
            continue
    return datos.decode("latin-1", "replace")


class _Texto(HTMLParser):
    BLOQUES = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol",
               "pre", "blockquote", "center", "hr", "dd", "dt"}

    def __init__(self):
        HTMLParser.__init__(self, convert_charrefs=True)
        self.partes, self.omitir = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.omitir += 1
        elif tag in self.BLOQUES:
            self.partes.append("\n\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.omitir = max(0, self.omitir - 1)
        elif tag in self.BLOQUES:
            self.partes.append("\n\n")

    def handle_data(self, d):
        if not self.omitir:
            self.partes.append(re.sub(r"\s+", " ", d))


def _a_parrafos(texto):
    out, previo = [], None
    for bloque in re.split(r"\n\s*\n", texto.replace("\r", "")):
        b = re.sub(r"\s+", " ", bloque).strip()
        if len(b) < 2 or _norm(b) in RUIDO or b == previo:
            continue
        out.append(b)
        previo = b
    return out


def _html_a_parrafos(texto):
    p = _Texto()
    try:
        p.feed(texto)
    except Exception:
        pass
    return _a_parrafos("".join(p.partes))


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


def _pdf_a_texto(datos):
    if shutil.which("pdftotext"):
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(datos)
            ruta = f.name
        try:
            r = subprocess.run(["pdftotext", "-layout", ruta, "-"], capture_output=True, timeout=300, **subprocess.kwargs_subproceso_oculto())
            if r.returncode == 0:
                return r.stdout.decode("utf-8", "replace")
        except Exception:
            pass
        finally:
            try:
                os.unlink(ruta)
            except OSError:
                pass
    mod = _importar_pymupdf()
    if mod is not None:
        doc = mod.open(stream=datos, filetype="pdf")
        try:
            return "\n\n".join((p.get_text("text") or "") for p in doc)
        finally:
            try:
                doc.close()
            except Exception:
                pass
    raise RuntimeError("falta pdftotext o PyMuPDF (fitz) para extraer texto de PDF")


def _docx_a_texto(datos):
    with zipfile.ZipFile(io.BytesIO(datos)) as z:
        xml = z.read("word/document.xml").decode("utf-8", "replace")
    xml = re.sub(r"</w:p>", "\n\n", xml)
    return htmllib.unescape(re.sub(r"<[^>]+>", "", xml))


def _bytes_a_parrafos(datos, charset="", ctype="", nombre=""):
    n = (nombre or "").lower()
    if datos[:4] == b"%PDF" or n.endswith(".pdf") or "pdf" in (ctype or "").lower():
        return _a_parrafos(_pdf_a_texto(datos))
    if datos[:2] == b"PK" or n.endswith(".docx"):
        return _a_parrafos(_docx_a_texto(datos))
    texto = _decodificar(datos, charset)
    if re.search(r"<\s*(html|body|p|div|table)\b", texto[:5000], re.I):
        return _html_a_parrafos(texto)
    return _a_parrafos(texto)


def _guardar(carpeta, archivo, titulo, fuente, parrafos, prefijo):
    if sum(len(p) for p in parrafos) < 500:
        raise RuntimeError("contenido casi vacío (¿URL incorrecta o página bloqueada?)")
    os.makedirs(os.path.join(BASE_DIR, carpeta), exist_ok=True)
    ruta = os.path.join(BASE_DIR, carpeta, archivo + ".md")
    cuerpo = ["# " + titulo, "Fuente: " + fuente, "Descargado: " + date.today().isoformat()]
    cuerpo += ["[%s] %s" % (prefijo, p) for p in parrafos]
    with open(ruta, "w", encoding="utf-8") as f:
        f.write("\n\n".join(cuerpo) + "\n")
    return ruta, len(parrafos)


def cargar_ley(slug, nombre):
    url = SENADO % slug
    datos, cs, _ = _descargar(url)
    principal = _decodificar(datos, cs)
    paginas = [principal]
    patron = r"href=[\"']([^\"'#]*?%s_pr\d+\.html)" % re.escape(slug)
    vistos, cola = set(), re.findall(patron, principal, re.I)
    while cola and len(vistos) < 150:
        en = cola.pop(0)
        u2 = urljoin(url, en)
        clave = u2.rsplit("/", 1)[-1].lower()
        if clave in vistos:
            continue
        vistos.add(clave)
        time.sleep(0.7)
        d2, c2, _ = _descargar(u2)
        h2 = _decodificar(d2, c2)
        paginas.append(h2)
        cola += re.findall(patron, h2, re.I)
    print("    %d páginas" % len(paginas), flush=True)
    parrafos = []
    for h in paginas:
        parrafos += _html_a_parrafos(h)
    return _guardar("leyes", slug, nombre, url, parrafos, nombre)


def cargar_sentencia(txt):
    m = RE_SENT.search(txt.upper())
    if not m:
        raise ValueError("formato no reconocido: %s (usa C-1507-00, T-188-17 o SU-049-17)" % txt)
    tipo, n, y = m.group(1), int(m.group(2)), int(m.group(3))
    if y < 100:
        y += 1900 if y >= 90 else 2000
    yy = "%02d" % (y % 100)
    ident = "SU%03d-%s" % (n, yy) if tipo == "SU" else "%s-%03d-%s" % (tipo, n, yy)
    url = CORTE % (y, ident)
    datos, cs, ct = _descargar(url)
    parrafos = _bytes_a_parrafos(datos, cs, ct, url)
    return _guardar("sentencias", ident, "Sentencia %s de %d, Corte Constitucional" % (ident, y), url,
                    parrafos, "Sentencia " + ident)


def cargar_url(url, nombre):
    datos, cs, ct = _descargar(url)
    parrafos = _bytes_a_parrafos(datos, cs, ct, url)
    carpeta = "sentencias" if "sentencia" in _norm(nombre) else "otros"
    return _guardar(carpeta, _slug(nombre), nombre, url, parrafos, nombre)


def cargar_archivo(ruta, nombre):
    with open(os.path.expanduser(ruta), "rb") as f:
        datos = f.read()
    parrafos = _bytes_a_parrafos(datos, "", "", ruta)
    carpeta = "sentencias" if "sentencia" in _norm(nombre) else "otros"
    return _guardar(carpeta, _slug(nombre), nombre, os.path.abspath(os.path.expanduser(ruta)), parrafos, nombre)


def _intentar(etiqueta, fn):
    try:
        ruta, n = fn()
        print("  OK   %s -> %s (%d párrafos)" % (etiqueta, os.path.relpath(ruta, BASE_DIR), n), flush=True)
        return True
    except Exception as e:
        print("  FALLÓ %s: %s" % (etiqueta, e), flush=True)
        return False


def main(argv):
    if not argv or argv[0] in ("-h", "--help", "ayuda"):
        print(__doc__)
        return
    cmd, args = argv[0], argv[1:]
    os.makedirs(BASE_DIR, exist_ok=True)
    ok = fallos = 0
    if cmd == "leyes":
        sel = [c for c in CATALOGO if not args or c[0] in args]
        print("Descargando %d leyes y códigos (puede tardar varios minutos)..." % len(sel), flush=True)
        for slug, nombre in sel:
            r = _intentar(nombre, lambda s=slug, n=nombre: cargar_ley(s, n))
            ok, fallos = ok + r, fallos + (not r)
            time.sleep(1)
    elif cmd == "sentencias":
        if not args:
            print("Indica al menos una sentencia, por ejemplo: C-1507-00")
            return
        for s in args:
            r = _intentar(s, lambda x=s: cargar_sentencia(x))
            ok, fallos = ok + r, fallos + (not r)
            time.sleep(1)
    elif cmd == "url" and len(args) >= 2:
        r = _intentar(args[1], lambda: cargar_url(args[0], " ".join(args[1:])))
        ok, fallos = int(r), int(not r)
    elif cmd == "archivo" and len(args) >= 2:
        r = _intentar(args[1], lambda: cargar_archivo(args[0], " ".join(args[1:])))
        ok, fallos = int(r), int(not r)
    elif cmd == "listar":
        total = 0
        for raiz, _, fs in sorted(os.walk(BASE_DIR)):
            for f in sorted(fs):
                p = os.path.join(raiz, f)
                kb = os.path.getsize(p) / 1024.0
                total += 1
                print("  %-60s %8.0f KB" % (os.path.relpath(p, BASE_DIR), kb))
        print("Archivos en la base: %d (%s)" % (total, BASE_DIR))
        return
    elif cmd == "probar" and args:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import themis
        res = themis.buscar(" ".join(args))
        if not res:
            print("Sin resultados.")
        for c in res:
            print("--- %s\n%s\n" % (c["fuente"], c["texto"][:300]))
        return
    else:
        print(__doc__)
        return
    print("Listo: %d cargados, %d con error." % (ok, fallos))


if __name__ == "__main__":
    main(sys.argv[1:])
