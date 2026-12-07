"""Themis: capa de derecho colombiano. Busca en la base local y arma el contexto para el motor."""
import math
import os
import re
import unicodedata

BASE_DIR = os.path.join(os.path.expanduser("~"), "Documentos", "Asistente", "Themis", "base")
MARCA = "[THEMIS]"
TOP = 4
MAX_CHUNK = 900
_STOP = set("de la el en y a los las del que se por con para un una al lo su es o como mas sus le ya este esta si no sobre entre".split())
_RE_JUR = re.compile(
    r"\bley(es)?\b|decreto|art[ií]culo|\bart\.|sentencia|\bcorte\b|tutela|derecho|c[oó]digo|jurisprudencia|"
    r"constituci|demanda|contrato|laboral|\bpenal|\bcivil\b|familia|recurso|norma|jur[ií]dic|legal|"
    r"abogad|\bjuez|fiscal\b|notari|tributari|administrativ|cpaca|\bcgp\b|\bcpc\b|despido|herencia|divorcio|themis",
    re.I,
)
_cache = {"firma": None, "chunks": [], "df": {}}

REGLAS = (
    MARCA + " Actúa como Themis, asistente de derecho colombiano. Responde con esta estructura: "
    "1) Norma aplicable, 2) Jurisprudencia, 3) Análisis, 4) Conclusión. "
    "Cita únicamente normas y sentencias que aparezcan en los FRAGMENTOS de abajo. "
    "Si algo no está en los fragmentos y no puedes verificarlo, escribe «no verificado» en vez de citarlo. "
    "Nunca inventes artículos, números de sentencia, magistrados ni fechas. "
    "Indica la fuente (archivo) de cada fragmento que uses."
)


def _norm(t):
    s = unicodedata.normalize("NFD", (t or "").lower())
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def _tokens(t):
    return [w for w in re.findall(r"[a-z0-9]+", _norm(t)) if (len(w) > 2 or w.isdigit()) and w not in _STOP]


def _archivos():
    try:
        os.makedirs(BASE_DIR, exist_ok=True)
    except OSError:
        pass
    out = []
    for raiz, _, fs in os.walk(BASE_DIR):
        for f in fs:
            if f.lower().endswith((".md", ".txt")):
                out.append(os.path.join(raiz, f))
    return sorted(out)


def _partir(texto):
    chunks, buf = [], ""
    for p in re.split(r"\n\s*\n", texto):
        p = p.strip()
        if not p:
            continue
        if buf and len(buf) + len(p) > MAX_CHUNK:
            chunks.append(buf)
            buf = ""
        buf = (buf + "\n" + p).strip()
        while len(buf) > MAX_CHUNK * 2:
            chunks.append(buf[:MAX_CHUNK * 2])
            buf = buf[MAX_CHUNK * 2:]
    if buf:
        chunks.append(buf)
    return chunks


def _indexar():
    archivos = _archivos()
    firma = tuple((a, os.path.getmtime(a)) for a in archivos)
    if firma == _cache["firma"]:
        return
    chunks, df = [], {}
    for a in archivos:
        try:
            with open(a, encoding="utf-8", errors="replace") as f:
                texto = f.read()
        except OSError:
            continue
        for c in _partir(texto):
            toks = _tokens(c)
            tf = {}
            for t in toks:
                tf[t] = tf.get(t, 0) + 1
            for t in tf:
                df[t] = df.get(t, 0) + 1
            chunks.append({"fuente": os.path.relpath(a, BASE_DIR), "texto": c, "tf": tf, "n": max(len(toks), 1)})
    _cache.update(firma=firma, chunks=chunks, df=df)


def buscar(consulta, top=TOP):
    _indexar()
    chunks, df = _cache["chunks"], _cache["df"]
    if not chunks:
        return []
    N = len(chunks)
    q = set(_tokens(consulta))
    res = []
    for c in chunks:
        s = 0.0
        for t in q:
            if t in c["tf"]:
                s += (c["tf"][t] / (c["n"] ** 0.5)) * math.log(1 + N / (1 + df.get(t, 0)))
        if s > 0:
            res.append((s, c))
    res.sort(key=lambda x: x[0], reverse=True)
    return [c for _, c in res[:top]]


def contexto(texto, forzar=False):
    """Texto para anteponer al mensaje. Vacío si la consulta no es jurídica."""
    try:
        calc = ""
        try:
            import themis_calculos
            calc = themis_calculos.calcular(texto)
        except Exception:
            calc = ""
        if not forzar and not calc and not _RE_JUR.search(texto or ""):
            return ""
        frags = buscar(texto)
        if frags:
            cuerpo = "\n\n".join("(Fuente: %s)\n%s" % (c["fuente"], c["texto"]) for c in frags)
        else:
            cuerpo = "(Sin fragmentos en la base local para esta consulta. Todo lo que cites debe marcarse «no verificado».)"
        return "\n\n" + REGLAS + "\n[FRAGMENTOS]\n" + cuerpo + "\n[FIN DE FRAGMENTOS]\n" + ("\n" + calc + "\n" if calc else "")
    except Exception:
        return ""
