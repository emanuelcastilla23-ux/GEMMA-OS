"""Themis: motor jurídico de derecho colombiano (CGP, Ley 2213/2022, expediente y base local)."""
import json
import math
import os
import re
import sys
import unicodedata

import plataforma

BASE_APP = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = plataforma.carpeta_asistente("Themis", "base")
MARCA = "[THEMIS]"
TOP = 4
MAX_CHUNK = 900
_STOP = set(
    "de la el en y a los las del que se por con para un una al lo su es o como mas sus le ya este esta si no sobre entre".split()
)
_RE_JUR = re.compile(
    r"\bley(es)?\b|decreto|art[ií]culo|\bart\.|sentencia|\bcorte\b|tutela|derecho|c[oó]digo|jurisprudencia|"
    r"constituci|demanda|contrato|laboral|\bpenal|\bcivil\b|familia|recurso|norma|jur[ií]dic|legal|"
    r"abogad|\bjuez|fiscal\b|notari|tributari|administrativ|cpaca|\bcgp\b|\bcpc\b|despido|herencia|divorcio|"
    r"themis|\bauto\b|providencia|\bestado\b|traslado|ejecutoria|notificaci|t[eé]rmino|vencimiento|"
    r"apelaci|reposici|s[uú]plica|recurso\s+de\s+queja|nulidad|excepci|embargo|medida\s+cautelar|audiencia|memorial|impulso|subsanaci|"
    r"radicado|expediente|conciliaci|prescripci|caducidad|desistimiento|sucesi[oó]n|alimentos|\bcptss\b|\bsirna\b|poder\s+especial",
    re.I,
)
_CODIGOS_ARCHIVO = (
    (re.compile(r"\bcgp\b|ley\s*1564|c[oó]digo\s+general\s+del\s+proceso|excepciones?\s+previas?|recurso\s+de\s+queja|apelaci[oó]n|reposici[oó]n|s[uú]plica|poder\s+especial|juramento\s+estimatorio", re.I), "ley_1564_2012"),
    (re.compile(r"\bley\s*2213\b|decreto\s*806|mensaje\s+de\s+datos|canal\s+digital|\bsirna\b|env[ií]o\s+simult[aá]neo|poder\s+especial", re.I), "ley_2213_2022"),
    (re.compile(r"\bcpaca\b|ley\s*1437", re.I), "ley_1437_2011"),
    (re.compile(r"\bcptss\b|c[oó]digo\s+procesal\s+del\s+trabajo|procedimiento\s+laboral|decreto[\s-]*ley\s*2158", re.I), "codigo_procedimiento_laboral"),
    (re.compile(r"\bcst\b|c[oó]digo\s+sustantivo\s+del\s+trabajo|laboral|despido|liquidaci", re.I), "codigo_sustantivo_trabajo"),
    (re.compile(r"c[oó]digo\s+civil|\bcc\b", re.I), "codigo_civil"),
    (re.compile(r"c[oó]digo\s+de\s+comercio", re.I), "codigo_comercio"),
    (re.compile(r"c[oó]digo\s+penal|ley\s*599", re.I), "ley_0599_2000"),
    (re.compile(r"procedimiento\s+penal|ley\s*906", re.I), "ley_0906_2004"),
    (re.compile(r"conciliaci|ley\s*2220", re.I), "ley_2220_2022"),
    (re.compile(r"constituci|tutela", re.I), "constitucion_politica_1991"),
)
_PISTAS_ARTICULO = (
    (re.compile(r"excepciones?\s+previas?", re.I), ("100",)),
    (re.compile(r"recurso\s+de\s+queja|\bqueja\b", re.I), ("352", "353", "78")),
    (re.compile(r"\bapelaci[oó]n\b|reparos\s+concretos", re.I), ("322", "320")),
    (re.compile(r"\breposici[oó]n\b", re.I), ("318",)),
    (re.compile(r"\bs[uú]plica\b", re.I), ("331",)),
    (re.compile(r"poder\s+especial", re.I), ("74", "5")),
)
_RE_ART = re.compile(r"\bart(?:[ií]culo|\.)\s*(\d{1,4})\b", re.I)
_cache = {"firma": None, "chunks": [], "df": {}}

REGLAS = (
    MARCA + " Actúa como Themis, especialista en derecho colombiano (CGP Ley 1564/2012, Ley 2213/2022, CPACA, CC, CST y jurisprudencia colombiana). "
    "Responde de forma directa, técnica y adaptada a la tarea sin plantillas rígidas ni rodeos:\n"
    "- Análisis de autos/providencias: indica decisión exacta del despacho, notificación y ejecutoria (CGP arts. 295, 301, 302; Ley 2213/2022 arts. 8-9), recursos procedentes y término hábil.\n"
    "- Cómputo de términos procesales: cuenta estrictamente días hábiles judiciales de Colombia (excluye sábados, domingos, festivos y vacancia judicial si aplica) y respeta los cálculos deterministas adjuntos.\n"
    "- Estrategia y memoriales: lee fielmente el expediente/adjuntos sin inventar hechos, folios, radicados, números de sentencia ni magistrados.\n"
    "- Fuentes: prioriza [FUENTES LOCALES THEMIS] cuando aparezcan; puedes aplicar normas vigentes del ordenamiento colombiano y, si no tienes certeza absoluta del número/año exacto de una sentencia o artículo que no esté en los fragmentos, expón la regla jurídica indicando verificar el número exacto antes de radicar."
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


_RE_SECRETO = re.compile(
    r"(?i)(?:bearer\s+[A-Za-z0-9._\-]+|"
    r"(?:api[_-]?key|token|secret|password|clave)\s*[:=]\s*['\"]?[^\s'\",;]+|"
    r"\b(?:sk|ghp|gho|github_pat|AIza)[A-Za-z0-9_\-]{10,})"
)


def _log_error(origen, exc):
    msg = _RE_SECRETO.sub("[REDACTADO]", str(exc or "")).replace("\n", " ").strip()[:200]
    print(f"[themis] error en {origen} ({type(exc).__name__}): {msg}", file=sys.stderr)


def _indexar():
    archivos = _archivos()
    firma_lista = []
    for a in archivos:
        try:
            st = os.stat(a)
        except OSError as exc:
            _log_error(f"_indexar(stat:{os.path.basename(a)})", exc)
            continue
        firma_lista.append((a, st.st_mtime_ns, st.st_size))
    firma = tuple(firma_lista)
    if firma == _cache["firma"]:
        return
    chunks, df = [], {}
    for a, _, _ in firma_lista:
        try:
            with open(a, encoding="utf-8", errors="replace") as f:
                texto = f.read()
        except OSError:
            continue
        fuente = os.path.relpath(a, BASE_DIR)
        for c in _partir(texto):
            toks = _tokens(c)
            tf = {}
            for t in toks:
                tf[t] = tf.get(t, 0) + 1
            for t in tf:
                df[t] = df.get(t, 0) + 1
            chunks.append({
                "fuente": fuente,
                "fuente_norm": _norm(fuente),
                "texto": c,
                "texto_norm": _norm(c),
                "tf": tf,
                "n": max(len(toks), 1),
            })
    _cache.update(firma=firma, chunks=chunks, df=df)


def buscar(consulta, top=TOP):
    _indexar()
    chunks, df = _cache["chunks"], _cache["df"]
    if not chunks:
        return []
    N = len(chunks)
    q = set(_tokens(consulta))
    arts = set(_RE_ART.findall(consulta or ""))
    arts_pista = set()
    for rx_p, nums in _PISTAS_ARTICULO:
        if rx_p.search(consulta or ""):
            arts_pista.update(nums)
    codigos_preferidos = {slug for rx, slug in _CODIGOS_ARCHIVO if rx.search(consulta or "")}
    res = []
    for c in chunks:
        s = 0.0
        for t in q:
            if t in c["tf"]:
                s += (c["tf"][t] / (c["n"] ** 0.5)) * math.log(1 + N / (1 + df.get(t, 0)))
        if s <= 0 and not arts and not arts_pista:
            continue
        if codigos_preferidos and any(slug in c["fuente_norm"] for slug in codigos_preferidos):
            s = s * 1.45 + 0.4
        if arts:
            for num in arts:
                if re.search(rf"\bart(?:iculo|\.)\s*{re.escape(num)}\b", c["texto_norm"]):
                    s += 6.0
        if arts_pista and (not codigos_preferidos or any(slug in c["fuente_norm"] for slug in codigos_preferidos)):
            for num in arts_pista:
                if re.search(rf"\bart(?:iculo|\.)\s*{re.escape(num)}\b", c["texto_norm"]):
                    s += 3.0
        if s > 0:
            res.append((s, c))
    res.sort(key=lambda x: x[0], reverse=True)
    return [{"fuente": c["fuente"], "texto": c["texto"]} for _, c in res[:top]]


def contexto_expediente(texto, base_app=None):
    """Devuelve ficha compacta del expediente vinculado si la consulta refiere un proceso registrado."""
    base = base_app or BASE_APP
    ruta_rad = os.path.join(base, "radicados.json")
    if not os.path.exists(ruta_rad):
        return ""
    try:
        with open(ruta_rad, encoding="utf-8") as f:
            procesos = json.load(f).get("procesos", [])
    except Exception as exc:
        _log_error("contexto_expediente(radicados.json)", exc)
        return ""
    if not procesos:
        return ""

    t_norm = _norm(texto)
    digs = re.sub(r"\D", "", texto or "")
    elegido = None
    for p in procesos:
        rad = str(p.get("radicado") or "").strip()
        rad_d = re.sub(r"\D", "", rad)
        if len(rad_d) == 23 and rad_d in digs:
            elegido = p
            break
        if len(rad_d) == 23:
            corto = f"{rad_d[12:16]}-{rad_d[16:21]}"
            if corto in (texto or "") or f"{rad_d[12:16]}-{int(rad_d[16:21])}" in (texto or ""):
                elegido = p
                break
        nom_toks = [w for w in _tokens(f"{p.get('nombre', '')} {p.get('alias', '')}") if len(w) >= 4]
        if len(nom_toks) >= 2 and sum(1 for w in nom_toks if w in t_norm) >= 2:
            elegido = p
            break
    if not elegido:
        return ""

    rad = str(elegido.get("radicado") or "").strip()
    rad_d = re.sub(r"\D", "", rad)
    lineas = [
        "[EXPEDIENTE VINCULADO]",
        f"- Proceso: {elegido.get('nombre', 'SIN NOMBRE')} | Radicado: {rad} | Despacho: {elegido.get('despacho', 'Sin despacho')}",
        f"- Estado portal: {elegido.get('estado_consulta', 'sin verificar')} (última revisión: {elegido.get('ultima_revision') or 'n/a'})",
    ]
    try:
        import casos
        meta = casos.get_meta(rad_d)
        if any(meta.get(k) for k in ("etapa", "proximo_hito", "notas")):
            lineas.append(f"- Ficha: etapa={meta.get('etapa') or 'n/a'} | hito={meta.get('proximo_hito') or 'n/a'} | notas={str(meta.get('notas') or '')[:160]}")
    except Exception:
        pass
    pubs = (elegido.get("novedades") or []) + (elegido.get("historial_portal") or [])
    vistos = set()
    ult = []
    for it in pubs:
        if not isinstance(it, dict):
            continue
        clave = (it.get("fecha_iso") or "", it.get("titulo") or "")
        if clave in vistos:
            continue
        vistos.add(clave)
        ult.append(f"{clave[0] or 's/f'}: {clave[1][:90]}")
        if len(ult) >= 3:
            break
    if ult:
        lineas.append("- Últimas publicaciones: " + " ; ".join(ult))
    try:
        import terminos_rama
        terms = terminos_rama.cargar_terminos()
        items_t = terms.get("terminos", []) if isinstance(terms, dict) else (terms if isinstance(terms, list) else [])
        rel_t = [
            x for x in items_t
            if isinstance(x, dict)
            and x.get("estado", "activo") == "activo"
            and rad_d and rad_d in re.sub(r"\D", "", str(x.get("radicado", "")))
        ]
        for tm in rel_t[:3]:
            conc = tm.get("concepto") or tm.get("actuacion") or "plazo"
            f_venc = tm.get("fecha_vencimiento") or "?"
            try:
                sem = terminos_rama.calcular_semaforo_urgencia(
                    fecha_vencimiento_iso=f_venc,
                    incluir_vacancia=tm.get("incluir_vacancia", True),
                )
                etq_sem = f"[{sem['etiqueta_corta']}] {sem['etiqueta']}"
            except Exception as exc:
                print(
                    f"[themis] Error calculando semáforo de término: {exc.__class__.__name__}: {exc}",
                    file=sys.stderr,
                )
                etq_sem = f"vence {f_venc}"
            lineas.append(f"- Término: {str(conc)[:80]} ({tm.get('dias_habiles', '?')}d) — {etq_sem} ({f_venc})")
    except Exception as exc:
        print(
            f"[themis] Error leyendo términos vinculados: {exc.__class__.__name__}: {exc}",
            file=sys.stderr,
        )
    try:
        import carpeta_probatoria
        carp = carpeta_probatoria.resumen_carpeta_probatoria(rad, crear=False)
        if carp and carp.get("ruta"):
            cats = carp.get("por_categoria") or {}
            lineas.append(
                f"- Carpeta probatoria: {carp['ruta']} ({carp.get('total_documentos', 0)} doc(s): "
                f"autos={cats.get('autos', 0)}, adjuntos={cats.get('adjuntos', 0)}, pruebas={cats.get('pruebas', 0)})"
            )
    except Exception:
        pass
    lineas.append("[FIN EXPEDIENTE VINCULADO]")
    return "\n".join(lineas)[:1150]


def contexto(texto, forzar=False):
    """Contexto jurídico limpio para Themis. Vacío si la consulta no es jurídica ni forzada."""
    try:
        calc = ""
        try:
            import themis_calculos
            calc = themis_calculos.calcular(texto)
        except Exception:
            calc = ""
        exp = contexto_expediente(texto)
        if not forzar and not calc and not exp and not _RE_JUR.search(texto or ""):
            return ""
        frags = buscar(texto)
        partes = ["\n\n" + REGLAS]
        if exp:
            partes.append(exp)
        if frags:
            cuerpo = "\n\n".join("(Fuente: %s)\n%s" % (c["fuente"], c["texto"]) for c in frags)
            partes.append("[FUENTES LOCALES THEMIS]\n" + cuerpo + "\n[FIN FUENTES LOCALES]")
        if calc:
            partes.append(calc)
        return "\n".join(partes) + "\n"
    except Exception as exc:
        _log_error("contexto", exc)
        return ""


def auditar_salida(texto, tipo_escrito=None, sentencias_verificadas=None):
    """Adjunta alertas breves de rigor jurídico solo cuando se detectan riesgos."""
    try:
        import auditor_memorial
        return auditor_memorial.adjuntar_alertas_rigor(
            texto,
            tipo_escrito=tipo_escrito,
            sentencias_verificadas=sentencias_verificadas,
        )
    except Exception as exc:
        _log_error("auditar_salida", exc)
        return texto
