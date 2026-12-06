import os
import re

BASE = os.path.dirname(os.path.abspath(__file__))
ARCHIVO = os.path.join(BASE, "prompts", "especialidad.md")

_RE_ARG = re.compile(
    r"debate|argument|falaci|l[oó]gic|razonamient|premisa|\btesis\b|refut|sofism|silogism|paralogism|"
    r"transcrip|escuchamos|escuchaste|escuch[eé]\b|lo que (se )?(dijo|dijeron|hablamos|hablaron)|"
    r"an[aá]lisis (del|de la|de los|de las) (debate|discurso|audio|charla|conversaci|llamada|reuni|entrevista|discusi)",
    re.I,
)
_RE_JUR = re.compile(
    r"\bley(es)?\b|decreto|art[ií]culo|\bart\.|sentencia|\bcorte\b|tutela|derecho|c[oó]digo|jurisprudencia|"
    r"constituci|demanda|contrato|laboral|\bpenal|\bcivil\b|familia|proceso|recurso|norma|jur[ií]dic|legal|"
    r"abogad|\bjuez|fiscal\b|notari|tributari|administrativ|ambiental|cpaca|\bcgp\b|\bcpc\b|despido|herencia|divorcio",
    re.I,
)
_cache = {"mtime": None, "secciones": {}}


_NOMBRES_APP = ("radicados.json", "estado_vigilancia.json", "perfil_abogado.json", "generar_memorial.py")
_RE_ARCHIVO = re.compile(r"(?<![\w/\\.~\-])([A-Za-z0-9_\-]+\.(?:json|py))\b")


def _rutas_reales(texto):
    """Pone la ruta real de la app en las instrucciones (en vez de ~/avatar/...)."""
    texto = texto.replace("~/avatar/", BASE + os.sep)

    def reemplazo(m):
        nombre = m.group(1)
        if nombre in _NOMBRES_APP or os.path.exists(os.path.join(BASE, nombre)):
            return os.path.join(BASE, nombre)
        return m.group(0)

    return _RE_ARCHIVO.sub(reemplazo, texto)


def _cargar():
    try:
        mtime = os.path.getmtime(ARCHIVO)
    except OSError:
        return {}
    if _cache["mtime"] == mtime:
        return _cache["secciones"]
    secciones, nombre, buf = {}, None, []
    with open(ARCHIVO, encoding="utf-8") as f:
        for linea in f:
            m = re.match(r"^\[\[([A-Z_]+)\]\]\s*$", linea.strip())
            if m:
                if nombre:
                    secciones[nombre] = "".join(buf).strip()
                nombre, buf = m.group(1), []
            elif nombre:
                buf.append(linea)
    if nombre:
        secciones[nombre] = "".join(buf).strip()
    secciones = {k: _rutas_reales(v) for k, v in secciones.items()}
    _cache.update(mtime=mtime, secciones=secciones)
    return secciones


def seccion(nombre):
    return _cargar().get(nombre, "")


# Mensaje que pide expresamente la especialidad de argumentación
RE_ESPECIALIDAD_ARG = re.compile(r"especialidad(?:\s+\w+){0,3}?\s+argument", re.I)


def prefijo(texto, hay_transcripcion=False):
    # Texto de especialidad para anteponer a cada mensaje
    try:
        partes = [seccion("BASE")]
        if hay_transcripcion or _RE_ARG.search(texto or "") or RE_ESPECIALIDAD_ARG.search(texto or ""):
            partes.append(seccion("ARGUMENTACION"))
        if _RE_JUR.search(texto or ""):
            partes.append(seccion("JURIDICO"))
        partes = [p for p in partes if p]
        if not partes:
            return ""
        return "[ESPECIALIDAD DEL ASISTENTE]\n" + "\n\n".join(partes) + "\n[FIN DE LA ESPECIALIDAD]\n\n"
    except Exception as e:
        print("[especialidad] error: " + str(e), flush=True)
        return ""
