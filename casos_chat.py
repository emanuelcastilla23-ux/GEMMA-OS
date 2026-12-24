"""Chat: crea eventos y tareas de un caso desde frases naturales.

  "agenda audiencia el 15 de enero a las 9 en el caso de Ana Milena"
  "tarea: presentar memorial, caso Ejemplo Demandante, viernes"

Solo actúa con frases que empiezan por agenda/agendar/programar o tarea.
Si falta la fecha, la hora es ambigua o el caso no es único, pregunta; no adivina.
"""
import re
from datetime import date, datetime, timedelta

import casos

_TR = str.maketrans("áéíóúüñ", "aeiouun")
_MESES = {"enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6, "julio": 7,
          "agosto": 8, "septiembre": 9, "setiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12}
_DIAS = {"lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3, "viernes": 4, "sabado": 5, "domingo": 6}
_NOMBRES_DIA = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")

_RE_EVENTO = re.compile(r"^\s*(agenda|agendar|agendame|programa|programar)\b")
_RE_TAREA = re.compile(r"^\s*(?:(?:crea|agrega|anota|anade|añade)\s+(?:una\s+)?)?tarea\b\s*[:,-]?\s*")
_RE_CASO = re.compile(r"(?:\ben el caso de\b|\bdel caso de\b|\bcaso de\b|\bcaso\b)\s+(.+?)(?=[,;.]|$|\s+(?:el|para|a las|manana|hoy|proximo|este)\b)")
_RE_FECHA_TXT = re.compile(r"\b(?:el\s+)?(\d{1,2})\s+de\s+([a-z]+)(?:\s+de(?:l)?\s+(\d{4}))?")
_RE_FECHA_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_RE_HORA = re.compile(r"\ba las\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\. ?m\.|p\. ?m\.|de la manana|de la tarde|de la noche|de la mediodia)?")


def _norm(t):
    return str(t or "").lower().translate(_TR)


def _casos_registrados():
    try:
        import gestion_radicados as g
        procesos = g.cargar_db().get("procesos", [])
    except Exception:
        return []
    return [(casos._dig(p.get("radicado")), _norm(p.get("nombre") or p.get("cliente") or p.get("partes") or ""),
             str(p.get("nombre") or p.get("cliente") or p.get("partes") or "")) for p in procesos]


def _resolver_caso(n, original_sin_acentos):
    """Devuelve (radicado, None) si hay un único caso; (None, mensaje) si no."""
    m = re.search(r"(?<!\d)(\d{23})(?!\d)", n)
    reg = _casos_registrados()
    if m:
        rad = m.group(1)
        if any(r == rad for r, _n, _o in reg):
            return rad, None
        return None, "No encuentro el radicado %s entre tus procesos." % rad
    mc = _RE_CASO.search(n)
    if not mc:
        return None, "¿De qué caso? Dime el nombre del cliente o el radicado."
    palabras = [w for w in re.findall(r"[a-z0-9]+", mc.group(1)) if len(w) > 1]
    if not palabras:
        return None, "¿De qué caso? Dime el nombre del cliente o el radicado."
    cand = [(r, o) for r, nom, o in reg if all(w in nom for w in palabras)]
    if len(cand) == 1:
        return cand[0][0], None
    if not cand:
        return None, "No encuentro ningún caso que coincida con «%s»." % mc.group(1).strip()
    return None, "Hay varios casos que coinciden: %s. Indica el radicado." % "; ".join(
        "%s (%s)" % (o, r) for r, o in cand[:5])


def _fecha(n, hoy=None):
    """(fecha|None, error|None). Sin año, usa la próxima ocurrencia."""
    hoy = hoy or date.today()
    m = _RE_FECHA_ISO.search(n)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))), None
        except ValueError:
            return None, "La fecha no es válida."
    for m in _RE_FECHA_TXT.finditer(n):
        mes = _MESES.get(m.group(2))
        if not mes:
            continue
        dia, anio = int(m.group(1)), m.group(3)
        try:
            if anio:
                return date(int(anio), mes, dia), None
            f = date(hoy.year, mes, dia)
            return (f if f >= hoy else date(hoy.year + 1, mes, dia)), None
        except ValueError:
            return None, "La fecha no es válida."
    if re.search(r"\bpasado manana\b", n):
        return hoy + timedelta(days=2), None
    if re.search(r"\bmanana\b", n):
        return hoy + timedelta(days=1), None
    if re.search(r"\bhoy\b", n):
        return hoy, None
    for nombre, idx in _DIAS.items():
        if re.search(r"\b%s\b" % nombre, n):
            delta = (idx - hoy.weekday()) % 7
            return hoy + timedelta(days=delta or 7), None
    return None, None


def _hora(n):
    """('HH:MM'|'', error|None)."""
    m = _RE_HORA.search(n)
    if not m:
        return "", None
    h, mi, suf = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "")
    if h > 23 or mi > 59:
        return "", "La hora no es válida."
    if suf.startswith("p") or "tarde" in suf or "noche" in suf:
        h = h + 12 if h < 12 else h
    elif suf.startswith("a") or "manana" in suf:
        h = 0 if h == 12 else h
    elif h < 7:
        return "", "¿A las %d de la mañana o de la tarde?" % h
    return "%02d:%02d" % (h, mi), None


def _titulo(original, n, inicio):
    """Texto entre el verbo y la fecha/caso, limpio."""
    t = original[inicio:]
    nn = n[inicio:]
    corte = len(nn)
    for rx in (_RE_CASO, _RE_FECHA_TXT, _RE_FECHA_ISO, _RE_HORA, re.compile(r"\b(?:(?:el|para)\s+(?:el\s+)?(?:\d|lunes|martes|miercoles|jueves|viernes|sabado|domingo)|pasado manana|manana|hoy)")):
        m = rx.search(nn)
        if m:
            corte = min(corte, m.start())
    return re.sub(r"\s+", " ", t[:corte]).strip(" ,;:.-")


def _fmt(f, h=""):
    return "%s %d/%02d/%d%s" % (_NOMBRES_DIA[f.weekday()], f.day, f.month, f.year, (" " + h) if h else "")


def interceptar_chat(texto):
    original = str(texto or "")
    n = _norm(original)
    es_ev = bool(_RE_EVENTO.match(n))
    mt = _RE_TAREA.match(n)
    if not es_ev and not mt:
        return None
    try:
        rad, falta = _resolver_caso(n, original)
        if es_ev:
            f, err = _fecha(n)
            if err or not f:
                return err or "¿Para qué fecha? Ejemplo: «el 15 de enero a las 9»."
            h, err = _hora(n)
            if err:
                return err
            titulo = _titulo(original, n, _RE_EVENTO.match(n).end())
            if not titulo:
                return "¿Qué agendo? Ejemplo: «agenda audiencia el 15 de enero a las 9 en el caso de Ana»."
            if falta:
                return falta
            tipo = "audiencia" if "audiencia" in _norm(titulo) else "evento"
            casos.evento_add(rad, titulo, f.isoformat() + ((" " + h) if h else ""), tipo=tipo)
            return "Agendado: %s, %s (caso %s). Revísalo en la pestaña Agenda." % (titulo, _fmt(f, h), rad)
        titulo = _titulo(original, n, mt.end())
        if not titulo:
            return "¿Cuál es la tarea? Ejemplo: «tarea: presentar memorial, caso Ejemplo Demandante, viernes»."
        if falta:
            return falta
        f, err = _fecha(n)
        if err:
            return err
        casos.tarea_add(rad, titulo, f.isoformat() if f else "")
        return "Tarea creada: %s%s (caso %s)." % (titulo, (", para el " + _fmt(f)) if f else "", rad)
    except Exception as e:
        return "No pude guardar el registro: %s" % str(e)[:300]


if __name__ == "__main__":
    import sys
    print(interceptar_chat(" ".join(sys.argv[1:])) or "(no aplica)")
