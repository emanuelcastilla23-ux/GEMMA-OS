"""Reconocimiento flexible de radicados colombianos (estándar y complejos/atípicos) y catálogo judicial completo."""

import re
import unicodedata

SEP = r"[\s\-./_]"

# 33 departamentos y Distrito Capital (codificación DANE / CUNR)
DEPTOS_COLOMBIA = {
    "05": "antioquia", "08": "atlantico", "11": "bogota", "13": "bolivar",
    "15": "boyaca", "17": "caldas", "18": "caqueta", "19": "cauca",
    "20": "cesar", "23": "cordoba", "25": "cundinamarca", "27": "choco",
    "41": "huila", "44": "la guajira", "47": "magdalena", "50": "meta",
    "52": "narino", "54": "norte de santander", "63": "quindio", "66": "risaralda",
    "68": "santander", "70": "sucre", "73": "tolima", "76": "valle del cauca",
    "81": "arauca", "85": "casanare", "86": "putumayo", "88": "san andres",
    "91": "amazonas", "94": "guainia", "95": "guaviare", "97": "vaupes",
    "99": "vichada",
}

MUNICIPIOS_COLOMBIA = {
    "05001": "medellin", "05045": "apartado", "05088": "bello", "05266": "envigado",
    "05360": "itagui", "05615": "rionegro",
    "08001": "barranquilla", "08758": "soledad",
    "11001": "bogota",
    "13001": "cartagena", "13244": "carmen de bolivar", "13430": "magangue", "13836": "turbaco",
    "15001": "tunja", "15238": "duitama", "15759": "sogamoso",
    "17001": "manizales", "17380": "la dorada",
    "18001": "florencia",
    "19001": "popayan",
    "20001": "valledupar", "20011": "aguachica",
    "23001": "monteria", "23417": "lorica", "23660": "sahagun",
    "25269": "facatativa", "25290": "fusagasuga", "25307": "girardot", "25754": "soacha", "25899": "zipaquira",
    "27001": "quibdo",
    "41001": "neiva",
    "44001": "riohacha", "44430": "maicao",
    "47001": "santa marta", "47189": "cienaga",
    "50001": "villavicencio",
    "52001": "pasto", "52356": "ipiales", "52835": "tumaco",
    "54001": "cucuta", "54498": "ocana", "54518": "pamplona",
    "63001": "armenia",
    "66001": "pereira", "66170": "dosquebradas",
    "68001": "bucaramanga", "68081": "barrancabermeja", "68276": "floridablanca", "68307": "giron", "68547": "piedecuesta",
    "70001": "sincelejo", "70215": "corozal",
    "73001": "ibague", "73268": "espinal",
    "76001": "cali", "76109": "buenaventura", "76111": "buga", "76147": "cartago", "76520": "palmira", "76834": "tulua",
    "81001": "arauca",
    "85001": "yopal",
    "86001": "mocoa",
    "88001": "san andres",
    "91001": "leticia",
    "94001": "inirida",
    "95001": "san jose del guaviare",
    "97001": "mitu",
    "99001": "puerto carreno",
}

ENTIDADES_JUDICIALES = {
    "01": "corte constitucional",
    "02": "corte suprema de justicia",
    "03": "consejo de estado",
    "07": "juzgado penal especializado",
    "11": "comision nacional de disciplina judicial",
    "20": "juzgado de restitucion de tierras",
    "22": "tribunal superior",
    "23": "tribunal administrativo",
    "25": "comision seccional de disciplina judicial",
    "31": "juzgado de circuito",
    "33": "juzgado administrativo",
    "34": "juzgado de ejecucion de penas",
    "37": "juzgado de ejecucion civil",
    "40": "juzgado municipal",
    "41": "juzgado de pequenas causas",
    "42": "juzgado de adolescentes",
    "60": "fiscalia spoa",
    "61": "fiscalia spoa",
    "89": "juzgado promiscuo",
}

ESPECIALIDADES_JUDICIALES = {
    "00": "general",
    "01": "constitucional",
    "02": "disciplinaria",
    "03": "civil",
    "04": "penal",
    "05": "laboral",
    "06": "comercial",
    "07": "penal especializado",
    "08": "penal",
    "09": "promiscuo",
    "10": "familia",
    "11": "adolescentes",
    "15": "ejecucion civil",
    "18": "ejecucion de penas",
    "20": "restitucion de tierras",
    "21": "agrario",
    "31": "administrativo",
    "33": "administrativo",
    "35": "administrativo",
    "40": "pequenas causas",
    "41": "pequenas causas",
    "71": "justicia y paz",
    "89": "promiscuo",
}

CATEGORIAS_DESPACHO = (
    "familia",
    "civil",
    "laboral",
    "penal especializado",
    "extincion de dominio",
    "ejecucion de penas",
    "ejecucion civil",
    "penal",
    "administrativo",
    "contencioso administrativo",
    "pequenas causas",
    "restitucion de tierras",
    "agrario",
    "adolescentes",
    "infancia y adolescencia",
    "constitucional",
    "disciplinaria",
    "justicia y paz",
    "comercial",
    "promiscuo",
)

CORPORACIONES_JUDICIALES = (
    "corte constitucional",
    "corte suprema de justicia",
    "consejo de estado",
    "comision nacional de disciplina judicial",
    "comision seccional de disciplina judicial",
    "consejo superior de la judicatura",
    "tribunal superior",
    "tribunal administrativo",
    "tribunal contencioso administrativo",
    "juzgado de pequenas causas",
    "juzgado de ejecucion de penas",
    "juzgado de ejecucion",
    "juzgado de restitucion de tierras",
    "juzgado penal especializado",
    "juzgado administrativo",
    "juzgado promiscuo",
    "juzgado municipal",
    "juzgado de circuito",
    "juzgado del circuito",
)

CATEGORIAS_PUBLICACION_PORTAL = (
    "notificaciones por estados",
    "estados electronicos",
    "estados",
    "traslados especiales y ordinarios",
    "traslados",
    "fijacion en lista",
    "edictos emplazatorios",
    "edictos",
    "avisos",
    "comunicaciones",
    "sentencias",
    "autos",
    "acuerdos",
)

_RE_CUNR_CON_EXTRAS = re.compile(
    r"^\s*([\d][\d\s.\-_/]{19,36}[\d])"
    r"(?:\s*(?:\(\s*([A-Za-z0-9.\-]{2,12})\s*\)|(?:[-/\s]+(?:c\d+|cuad(?:erno)?\s*\d+|bis|[a-z]))))*\s*$",
    re.I,
)
_RE_CONST_TD = re.compile(r"^\s*(T|D|CJC|LAT|PE)\s*[-./ ]?\s*(\d{1,3}(?:\.\d{3})+|\d{3,9})\s*$", re.I)
_RE_CONST_PROV = re.compile(r"^\s*(SU|C|A)\s*[-./ ]?\s*(\d{1,4})\s*[-/]\s*((?:19|20)?\d{2})\s*$", re.I)
_RE_ALTA_CORTE = re.compile(r"^\s*(SC|STC|SL|STL|SP|STP|AP|AC|AL|AHP|APL)\s*[- ]?(\d{2,6})\s*[-/]\s*((?:19|20)\d{2})\s*$", re.I)
_RE_CORTO_ANIO_CONS = re.compile(
    r"^\s*((?:19|20)\d{2})\s*[-./]\s*(\d{1,6})(?:\s*[-./]\s*(\d{2}|bis|c\d+))?\s*$",
    re.I,
)
_RE_CORTO_INVERTIDO = re.compile(
    r"^\s*(\d{1,6})\s*[-./]\s*((?:19|20)\d{2})(?:\s*[-./]\s*(\d{2}|bis|c\d+))?\s*$",
    re.I,
)


def _norm(t):
    s = unicodedata.normalize("NFD", (t or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s)


def _expandir_anio2(anio_str):
    s = str(anio_str or "").strip()
    if len(s) == 4:
        return s
    if len(s) == 2 and s.isdigit():
        n = int(s)
        return f"19{s}" if n >= 90 else f"20{s}"
    return s


def analizar_radicado(rad):
    """Analiza radicados estándar (23d, 9d, corto) y complejos/atípicos (SPOA 21d, Altas Cortes, invertidos, 6d)."""
    raw = str(rad or "").strip()
    if not raw:
        return None

    # 1. 23 dígitos CUNR (con o sin separadores, número interno entre paréntesis o sufijo cuaderno/bis)
    m_ext = _RE_CUNR_CON_EXTRAS.match(raw)
    if m_ext:
        bloque_num = m_ext.group(1)
        dig = re.sub(r"\D", "", bloque_num)
        if len(dig) == 23:
            anio = dig[12:16]
            if anio.isdigit() and 1990 <= int(anio) <= 2035:
                interno = ""
                m_int = re.search(r"\(\s*([A-Za-z0-9.\-]{2,12})\s*\)", raw)
                if m_int:
                    interno = m_int.group(1).strip().upper()
                return {
                    "tipo": "cunr_23",
                    "normalizado": dig,
                    "digitos": dig,
                    "raiz_21": dig[:21],
                    "instancia": dig[21:23],
                    "anio": anio,
                    "consecutivo": dig[16:21],
                    "interno": interno,
                    "corto": f"{anio}-{dig[16:21]}",
                }
        # 2. 21 dígitos SPOA NUNC (Fiscalía / Penal Ley 906: DDMMM + 60|61 + 5d + AAAA + 5d)
        if len(dig) == 21 and dig[5:7] in ("60", "61") and dig[12:16].isdigit() and 1990 <= int(dig[12:16]) <= 2035:
            anio = dig[12:16]
            cons = dig[16:21]
            return {
                "tipo": "spoa_21",
                "normalizado": dig,
                "digitos": dig,
                "anio": anio,
                "consecutivo": cons,
                "corto": f"{anio}-{cons}",
            }

    # 3. Corte Constitucional: T-9.876.543, D-15432, CJC-0045, LAT-490, PE-055
    m_td = _RE_CONST_TD.match(raw)
    if m_td:
        pref = m_td.group(1).upper()
        num = re.sub(r"\D", "", m_td.group(2))
        norm = f"{pref}-{num}"
        return {
            "tipo": "constitucional",
            "normalizado": norm,
            "prefijo": pref,
            "numero": num,
            "anio": "",
            "consecutivo": num,
            "corto": norm,
        }

    # 4. Corte Constitucional providencias: SU-120/25, C-045/2026, A-120/26
    m_cp = _RE_CONST_PROV.match(raw)
    if m_cp:
        pref = m_cp.group(1).upper()
        num = str(int(m_cp.group(2)))
        anio = _expandir_anio2(m_cp.group(3))
        norm = f"{pref}-{num}-{anio}"
        return {
            "tipo": "constitucional",
            "normalizado": norm,
            "prefijo": pref,
            "numero": num,
            "anio": anio,
            "consecutivo": num,
            "corto": norm,
        }

    # 5. Corte Suprema / Altas Cortes: STC12345-2025, SC1234-2024, SL2040-2024
    m_ac = _RE_ALTA_CORTE.match(raw)
    if m_ac:
        pref = m_ac.group(1).upper()
        num = str(int(m_ac.group(2)))
        anio = m_ac.group(3)
        norm = f"{pref}{num}-{anio}"
        return {
            "tipo": "alta_corte",
            "normalizado": norm,
            "prefijo": pref,
            "numero": num,
            "anio": anio,
            "consecutivo": num,
            "corto": norm,
        }

    # 6. 9 dígitos seguidos AAAANNNNN (ej. 202412345)
    if re.fullmatch(r"(?:19|20)\d{7}", raw):
        anio, cons = raw[:4], raw[4:]
        return {
            "tipo": "corto",
            "normalizado": f"{anio}-{cons}",
            "anio": anio,
            "consecutivo": cons,
            "corto": f"{anio}-{cons}",
        }

    # 7. Corto AAAA-NNNNN o AAAA-NNNNNN (hasta 6 dígitos) con sufijo opcional (-00, -01, -BIS, -C1)
    m_c = _RE_CORTO_ANIO_CONS.match(raw)
    if m_c:
        anio = m_c.group(1)
        cons_raw = m_c.group(2)
        cons_norm = f"{int(cons_raw):06d}" if len(cons_raw) == 6 else f"{int(cons_raw):05d}"
        suf = (m_c.group(3) or "").upper()
        base_norm = f"{anio}-{cons_norm}"
        norm = f"{base_norm}-{suf}" if suf and suf != "00" else base_norm
        return {
            "tipo": "corto",
            "normalizado": norm,
            "anio": anio,
            "consecutivo": cons_norm,
            "sufijo": suf,
            "corto": base_norm,
        }

    # 8. Corto invertido NNNNN-AAAA (ej. 00411-2023 -> 2023-00411)
    m_inv = _RE_CORTO_INVERTIDO.match(raw)
    if m_inv:
        cons_raw = m_inv.group(1)
        anio = m_inv.group(2)
        cons_norm = f"{int(cons_raw):06d}" if len(cons_raw) == 6 else f"{int(cons_raw):05d}"
        suf = (m_inv.group(3) or "").upper()
        base_norm = f"{anio}-{cons_norm}"
        norm = f"{base_norm}-{suf}" if suf and suf != "00" else base_norm
        return {
            "tipo": "corto",
            "normalizado": norm,
            "anio": anio,
            "consecutivo": cons_norm,
            "sufijo": suf,
            "corto": base_norm,
        }

    return None


def normalizar_radicado_flexible(valor):
    """Normaliza radicados válidos (23d, 9d, cortos, SPOA 21d, Altas Cortes, invertidos) o devuelve '' si es inválido."""
    info = analizar_radicado(valor)
    return info["normalizado"] if info else ""


def crear_reglas(rad):
    """Construye tupla de patrones (completo_o_atipico, corto) para buscar el radicado en textos judiciales."""
    info = analizar_radicado(rad)
    if not info:
        return None

    tipo = info["tipo"]
    if tipo == "cunr_23":
        d = info["digitos"]
        b = [d[:5], d[5:7], d[7:9], d[9:12], d[12:16], d[16:21], d[21:23]]
        anio, cons = b[4], str(int(b[5]))
        # Acepta tanto la instancia exacta (b[6]) como otra instancia/recurso del mismo expediente raíz de 21 dígitos
        pat_cunr = r"(?<!\d)" + (SEP + "*").join([b[0], b[1], b[2], b[3], anio, "0*" + cons, r"\d{2}"]) + r"(?!\d)"
        completo = re.compile(pat_cunr)
        corto = re.compile(
            r"(?<!\d)(?:" + anio + r"(?:\s*de\s*|" + SEP + r"+)0*" + cons + r"(?:" + SEP + r"+\d{2})?"
            r"|" + anio + cons.zfill(5) + r"(?:" + SEP + r"*\d{2})?"
            r"|0*" + cons + r"(?:\s*de\s*|" + SEP + r"+)" + anio + r")(?!\d)"
        )
        return completo, corto

    if tipo == "spoa_21":
        d = info["digitos"]
        b = [d[:5], d[5:7], d[7:12], d[12:16], d[16:21]]
        anio, cons = b[3], str(int(b[4]))
        completo = re.compile(r"(?<!\d)" + (SEP + "*").join([b[0], b[1], b[2], anio, "0*" + cons]) + r"(?!\d)")
        corto = re.compile(
            r"(?<!\d)(?:" + anio + r"(?:\s*de\s*|" + SEP + r"+)0*" + cons
            + r"|0*" + cons + r"(?:\s*de\s*|" + SEP + r"+)" + anio + r")(?!\d)"
        )
        return completo, corto

    if tipo == "constitucional":
        pref = re.escape(info["prefijo"])
        num = info["numero"]
        num_puntos = r"\.?".join(list(num))
        if info.get("anio"):
            anio4 = info["anio"]
            anio2 = anio4[-2:]
            pat = rf"(?<![A-Za-z0-9]){pref}\s*[-./ ]?\s*0*{int(num)}\s*[-/]\s*(?:{anio4}|{anio2})(?!\d)"
        else:
            pat = rf"(?<![A-Za-z0-9]){pref}\s*[-./ ]?\s*0*{num_puntos}(?!\d)"
        rx = re.compile(pat, re.I)
        return rx, rx

    if tipo == "alta_corte":
        pref = re.escape(info["prefijo"])
        num = str(int(info["numero"]))
        anio = info["anio"]
        rx = re.compile(rf"(?<![A-Za-z0-9]){pref}\s*[- ]?0*{num}\s*[-/]\s*{anio}(?!\d)", re.I)
        return rx, rx

    # tipo == "corto"
    anio = info["anio"]
    cons = str(int(info["consecutivo"]))
    ancho = len(info["consecutivo"])
    corto = re.compile(
        r"(?<!\d)(?:" + anio + r"(?:\s*de\s*|" + SEP + r"+)0*" + cons + r"(?:" + SEP + r"+(?:\d{2}|bis|c\d+))?"
        r"|" + anio + cons.zfill(ancho) + r"(?:" + SEP + r"*\d{2})?"
        r"|0*" + cons + r"(?:\s*de\s*|" + SEP + r"+)" + anio + r")(?!\d)",
        re.I,
    )
    return None, corto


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
    if r[1] is not None and r[1].search(texto or ""):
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
