import re, unicodedata

SEP = r"[\s\-./]"


def _norm(t):
    s = unicodedata.normalize("NFD", (t or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s)


def crear_reglas(rad):
    d = re.sub(r"\D", "", str(rad or ""))
    if len(d) == 23:
        b = [d[:5], d[5:7], d[7:9], d[9:12], d[12:16], d[16:21], d[21:23]]
        anio, cons = b[4], str(int(b[5]))
        completo = re.compile(
            r"(?<!\d)" + (SEP + "*").join([b[0], b[1], b[2], b[3], anio, "0*" + cons, b[6]]) + r"(?!\d)")
    elif len(d) == 9 and d[:4].isdigit() and 1990 <= int(d[:4]) <= 2035:
        anio, cons = d[:4], str(int(d[4:]))
        completo = None
    else:
        m = re.match(r"^\s*(20\d{2}|19\d{2})\D+(\d{1,5})(?:\D+\d{2})?\s*$", str(rad or ""))
        if not m:
            return None
        anio, cons = m.group(1), str(int(m.group(2)))
        completo = None
    corto = re.compile(
        r"(?<!\d)(?:" + anio + r"(?:\s*de\s*|" + SEP + r"+)0*" + cons + r"(?:" + SEP + r"+0\d)?"
        r"|" + anio + cons.zfill(5) + r"(?:" + SEP + r"*0\d)?"
        r"|0*" + cons + r"(?:\s*de\s*|" + SEP + r"+)" + anio + r")(?!\d)")
    return completo, corto


def _apellidos(nombre):
    toks = [w for w in _norm(nombre).split() if len(w) >= 3]
    return toks[-2:] if len(toks) >= 3 else toks


def _cerca(t, a, b, dist=150):
    for m in re.finditer(re.escape(a), t):
        if b in t[max(0, m.start() - dist): m.end() + dist]:
            return True
    return False


def coincide(texto, rad, nombre="", contraparte=""):
    """'completo' | 'corto' | 'partes' (verificar) | None"""
    r = crear_reglas(rad)
    if not r:
        return None
    if r[0] is not None and r[0].search(texto or ""):
        return "completo"
    if r[1].search(texto or ""):
        return "corto"
    t = _norm(texto)
    ap = _apellidos(nombre)
    if ap:
        if contraparte and _norm(contraparte) and _cerca(t, ap[0], _norm(contraparte).split()[0]):
            return "partes"
        if len(ap) >= 2 and _cerca(t, ap[0], ap[1]):
            return "partes"
    return None


def es_escaneado(texto, paginas=1):
    return len((texto or "").strip()) < 50 * max(1, int(paginas or 1))
