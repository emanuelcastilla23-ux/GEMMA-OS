from datetime import datetime
import glob
import html
import json
import os
import re
import shutil
import subprocess_compat as subprocess
import unicodedata
import zipfile

from documentos import validar_protocolo_usb

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_RADICADOS = os.path.join(BASE, "radicados.json")
RUTA_PERFIL = os.path.join(BASE, "perfil_abogado.json")
RUTA_TERMINOS = os.path.join(BASE, "terminos.json")
RUTA_ULTIMA_AUDITORIA = os.path.join(BASE, ".ultima_auditoria.json")
CARPETA_DOCS = os.path.expanduser("~/Documentos/Asistente")
CARPETA_MEMORIALES = os.path.join(CARPETA_DOCS, "Memoriales")
CARPETA_DESCARGAS = os.path.expanduser("~/Descargas")

_PREFIJOS_REPORTE_SISTEMA = (
    "seguimiento_rama",
    "terminos_rama",
    "terminos_procesales",
    "auditoria_admisibilidad",
    "control_terminos",
    "copiloto_",
    "informe_gestion",
    "publicaciones_procesales",
)

_STOPWORDS_BUSQUEDA = {
    "audita", "auditar", "auditoria", "auditame", "admisibilidad", "inadmision",
    "memorial", "demanda", "tutela", "escrito", "documento", "archivo", "docx",
    "word", "pdf", "markdown", "senor", "senora", "impulso", "procesal",
    "subsanacion", "reposicion", "apelacion", "sustitucion", "poder",
    "revisa", "revisar", "verifica", "verificar", "chequea", "chequear",
    "requisitos", "presenta", "presentame", "pasa", "pasame", "abre", "abrir",
    "convierte", "exporta", "dame", "damela", "para", "sobre", "este", "esta",
    "como", "favor", "donde", "segun", "siguiendo", "indicaciones", "criterios",
    "teniendo", "cuenta", "enfocate", "centrate", "observaciones", "hechos",
    "pretensiones", "peticiones", "pruebas", "fundamentos", "ley", "cgp",
}


def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()


def _limpiar_xml_word(raw_xml):
    xml = re.sub(r"</w:p>", "\n", raw_xml)
    xml = re.sub(r"</w:tr>", "\n", xml)
    xml = re.sub(r"</w:tc>", " | ", xml)
    xml = re.sub(r"<[^>]+>", "", xml)
    xml = html.unescape(xml)
    lineas = [re.sub(r"\s+", " ", l).strip() for l in xml.splitlines() if l.strip()]
    return "\n".join(lineas)


def _extraer_texto_docx(ruta):
    partes = []
    with zipfile.ZipFile(ruta) as z:
        nombres = z.namelist()
        objetivos = sorted(n for n in nombres if re.match(r"^word/header\d*\.xml$", n))
        if "word/document.xml" in nombres:
            objetivos.append("word/document.xml")
        objetivos.extend(sorted(n for n in nombres if re.match(r"^word/footer\d*\.xml$", n)))
        for n in objetivos:
            raw = z.read(n).decode("utf-8", "ignore")
            txt = _limpiar_xml_word(raw)
            if txt:
                partes.append(txt)
    return "\n".join(partes)


def _extraer_texto_pdf(ruta):
    if shutil.which("pdftotext"):
        try:
            out = subprocess.check_output(["pdftotext", "-layout", ruta, "-"], stderr=subprocess.DEVNULL, timeout=15, **subprocess.kwargs_subproceso_oculto())
            txt = out.decode("utf-8", "ignore")
            if txt.strip():
                return txt
        except Exception:
            pass
    try:
        import fitz
        with fitz.open(ruta) as doc:
            return "\n".join(page.get_text("text") for page in doc)
    except Exception:
        return ""


def _leer_documento(ruta):
    ext = os.path.splitext(ruta)[1].lower()
    if ext == ".docx":
        return _extraer_texto_docx(ruta)
    if ext == ".pdf":
        return _extraer_texto_pdf(ruta)
    with open(ruta, encoding="utf-8", errors="ignore") as f:
        return f.read()


def _ventana_activa():
    for cmd in (["xdotool", "getactivewindow", "getwindowname"], ["kdotool", "getactivewindow", "getwindowname"]):
        try:
            return subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=2, **subprocess.kwargs_subproceso_oculto()).decode("utf-8", "ignore").strip()
        except Exception:
            continue
    return ""


def _cargar_procesos():
    if not os.path.exists(RUTA_RADICADOS):
        return []
    try:
        return json.load(open(RUTA_RADICADOS, encoding="utf-8")).get("procesos", [])
    except Exception:
        return []


def _es_reporte_sistema(ruta, texto_usuario_norm=""):
    bn = _norm(os.path.basename(ruta))
    if bn.startswith(_PREFIJOS_REPORTE_SISTEMA):
        return True
    if bn.startswith(("acta_conciliacion", "constancia_")) and not any(
        k in texto_usuario_norm for k in ("conciliacion", "acta", "constancia")
    ):
        return True
    return False


def _localizar_memorial(texto_usuario, rutas=None):
    """Encuentra el memorial objetivo: adjunto, coincidencia de nombre/radicado, ventana o más reciente."""
    t = _norm(texto_usuario)

    # 0. Si el usuario adjuntó un documento explícito (.docx, .pdf, .md, .txt)
    if rutas:
        for r in rutas:
            if r and os.path.isfile(r) and os.path.splitext(r)[1].lower() in (".docx", ".pdf", ".txt"):
                return r

    candidatos = []
    for patron in ("*.docx", "*.pdf"):
        candidatos.extend(glob.glob(os.path.join(CARPETA_DOCS, "**", patron), recursive=True))

    filtrados = [r for r in candidatos if not _es_reporte_sistema(r, t)]

    # 1. Tokens de procesos en radicados.json + palabras clave del mensaje del usuario
    procesos = _cargar_procesos()
    tokens_busqueda = []
    for p in procesos:
        nom = _norm(p.get("nombre", ""))
        rad = re.sub(r"\D", "", str(p.get("radicado", "")))
        palabras = [w for w in nom.split() if len(w) >= 4]
        if any(w in t for w in palabras) or (rad and rad in re.sub(r"\D", "", t)):
            tokens_busqueda.extend(palabras)
            if rad:
                tokens_busqueda.append(rad)

    palabras_usuario = [
        w for w in re.findall(r"[a-z0-9]{4,}", t)
        if w not in _STOPWORDS_BUSQUEDA
    ]
    for w in palabras_usuario:
        if w not in tokens_busqueda:
            tokens_busqueda.append(w)

    if tokens_busqueda:
        pool = list(filtrados)
        if os.path.isdir(CARPETA_DESCARGAS):
            for patron in ("*.docx", "*.pdf"):
                pool.extend(glob.glob(os.path.join(CARPETA_DESCARGAS, patron)))

        coinciden = []
        for r in pool:
            bn = _norm(os.path.basename(r))
            hits = sum(1 for tok in set(tokens_busqueda) if tok in bn)
            if hits > 0:
                es_mem = 1 if os.path.abspath(r).startswith(os.path.abspath(CARPETA_MEMORIALES)) else 0
                es_doc = 1 if os.path.splitext(r)[1].lower() in (".docx", ".pdf") else 0
                coinciden.append(((hits, es_mem, es_doc, os.path.getmtime(r)), r))
        if coinciden:
            coinciden.sort(key=lambda x: x[0], reverse=True)
            return coinciden[0][1]

    # 2. Revisar si hay un archivo abierto en el título de la ventana activa
    win = _norm(_ventana_activa())
    if win:
        for r in sorted(filtrados, key=lambda x: os.path.getmtime(x), reverse=True):
            base_sin_ext = _norm(os.path.splitext(os.path.basename(r))[0])
            if len(base_sin_ext) >= 5 and base_sin_ext in win:
                return r

    # 3. Priorizar el memorial más reciente en ~/Documentos/Asistente/Memoriales (.docx/.pdf primero)
    if filtrados:
        def _rank_fallback(r):
            es_mem = 1 if os.path.abspath(r).startswith(os.path.abspath(CARPETA_MEMORIALES)) else 0
            es_doc = 1 if os.path.splitext(r)[1].lower() in (".docx", ".pdf") else 0
            return (es_mem, es_doc, os.path.getmtime(r))

        filtrados.sort(key=_rank_fallback, reverse=True)
        return filtrados[0]

    return None


def _extraer_lista_anexos(texto_doc):
    """Extrae los ítems declarados en secciones de Anexos o Pruebas Documentales."""
    lineas = texto_doc.splitlines()
    en_seccion = False
    items = []
    for l in lineas:
        ln = _norm(l)
        if re.match(r"^(anexos|pruebas\s+documentales|documentales|pruebas)\b[:\s]*$", ln) or (
            len(ln) < 45 and ("anexos" in ln or "pruebas documentales" in ln)
        ):
            en_seccion = True
            continue
        if en_seccion:
            if re.match(r"^(notificaciones|cuantia|competencia|fundamentos|juramento|atentamente|cordialmente)\b", ln):
                break
            limpio = re.sub(r"^[\-\*\•\d\.\)\s]+", "", l).strip()
            if 6 <= len(limpio) <= 180:
                items.append(limpio)
            if len(items) >= 15:
                break
    return items


def _verificar_anexos_en_disco(items_anexos):
    """Comprueba si existen archivos en Asistente o Descargas que respalden cada anexo."""
    if not items_anexos:
        return [], []

    archivos = []
    for carpeta in (CARPETA_DOCS, CARPETA_DESCARGAS):
        if os.path.exists(carpeta):
            for root, _, files in os.walk(carpeta):
                for fn in files:
                    ext = os.path.splitext(fn)[1].lower()
                    if ext in (".pdf", ".jpg", ".jpeg", ".png", ".docx"):
                        archivos.append((fn, os.path.join(root, fn), _norm(fn)))

    stopwords = {
        "copia", "simple", "autentica", "certificado", "certificacion", "documento",
        "del", "las", "los", "una", "uno", "para", "con", "por", "sobre", "anexo",
    }
    encontrados, faltantes = [], []

    for item in items_anexos:
        palabras = [w for w in re.findall(r"[a-z]{4,}", _norm(item)) if w not in stopwords]
        match_archivo = None
        for fn, _, fn_norm in archivos:
            if any(p in fn_norm for p in palabras):
                match_archivo = fn
                break
        if match_archivo:
            encontrados.append((item, match_archivo))
        else:
            faltantes.append(item)

    return encontrados, faltantes


_RE_CTX_HISTORICO = re.compile(
    r"\b(derogad[oa]s?|antigu[oa]s?|anterior(?:es)?|antes|reemplazad[oa]s?|sustituid[oa]s?|"
    r"abrogad[oa]s?|antecedente(?:s)?|extint[oa]s?|hoy\s+(?:cgp|cpaca|ley\s+1564|ley\s+1437)|"
    r"bajo\s+el\s+imperio|vigencia\s+anterior|no\s+vigente|sin\s+vigencia)\b"
)
_RE_CTX_ADOPCION_806 = re.compile(
    r"\b(ley\s*2213|adoptad[oa]|permanente|permanencia|incorporad[oa])\b"
)
_RE_CTX_VERIFICACION = re.compile(
    r"\b(por\s+verificar|verificar\s+(?:numero|cita|sentencia|vigencia)|sin\s+verificar|"
    r"no\s+verificad[oa]|pendiente\s+de\s+verificacion|revisar\s+cita|sujeta\s+a\s+verificacion)\b"
)

_RE_SENTENCIA_CONST = re.compile(
    r"\b(SU|C|T)\s*[-–]?\s*(\d{1,4})\s*(?:[-/]|\s+de\s+)\s*(\d{2,4})\b",
    re.I,
)
_RE_SENTENCIA_ALTAS = re.compile(
    r"\b(?:(SC|SL|SP)\s*[-–]?\s*(\d{1,5})\s*[-/]\s*(\d{2,4})|"
    r"CE\s*[-–]?\s*(?:SUJ\s*[-–]?\s*\d+|(?:S\d|SEC(?:CION)?\.?\s*[IVX1-5]+)\s*[-–]?\s*\d+|\d{4,6})(?:\s*[-/]\s*\d{2,4})?)\b",
    re.I,
)


def _norm_id_sentencia(texto):
    """Normaliza un identificador de sentencia para cruce determinista."""
    s = _norm(texto).upper()
    m = _RE_SENTENCIA_CONST.search(s)
    if m:
        tipo, num, anio = m.group(1).upper(), int(m.group(2)), int(m.group(3))
        if anio < 100:
            anio += 1900 if anio >= 90 else 2000
        return f"{tipo}-{num:03d}-{anio % 100:02d}"
    return re.sub(r"[^A-Z0-9]+", "", s)


def _cargar_sentencias_verificadas():
    """Lee identificadores de sentencias presentes en la base local de Themis (sin red)."""
    ids = set()
    try:
        import themis
        carpeta = os.path.join(themis.BASE_DIR, "sentencias")
        if os.path.isdir(carpeta):
            for fn in os.listdir(carpeta):
                base = os.path.splitext(fn)[0]
                if base:
                    ids.add(_norm_id_sentencia(base))
    except Exception:
        pass
    return ids


def _detectar_tipo_escrito(t_norm, tipo_escrito=None):
    if tipo_escrito:
        tp = _norm(tipo_escrito)
        if "poder" in tp:
            return "poder"
        if "queja" in tp:
            return "queja"
        if "apel" in tp:
            return "apelacion"
        if "suplic" in tp:
            return "suplica"
        if "repos" in tp:
            return "reposicion"
        if "excep" in tp or "contest" in tp:
            return "excepciones"
        if "demand" in tp:
            return "demanda"
        if "recurs" in tp:
            return "recurso"
        return tp

    if re.search(r"\b(poder especial|confiero poder|otorgo poder|conferir poder|apoderado especial)\b", t_norm):
        if not re.search(r"\b(demanda\s+(?:ejecutiva|verbal|declarativa|laboral)|recurso de (?:queja|apelacion|reposicion|suplica))\b", t_norm):
            return "poder"
    if re.search(r"\brecurso de queja\b", t_norm):
        return "queja"
    if re.search(r"\b(recurso de apelacion|reparos concretos)\b", t_norm):
        return "apelacion"
    if re.search(r"\brecurso de suplica\b", t_norm):
        return "suplica"
    if re.search(r"\brecurso de reposicion\b", t_norm):
        return "reposicion"
    if re.search(r"\b(excepciones previas|excepciones de merito|contestacion de la demanda|propongo excepciones)\b", t_norm):
        return "excepciones"
    if re.search(r"\b(demanda\s+(?:ejecutiva|verbal|declarativa|laboral|de alimentos|judicial|ordinaria|nulidad)|presento demanda|formulo demanda|pretensiones)\b", t_norm):
        return "demanda"
    return "general"


def _en_ventana(t_norm, start, end, regex, izq=90, der=70):
    ventana = t_norm[max(0, start - izq):min(len(t_norm), end + der)]
    return bool(regex.search(ventana))


def auditar_rigor_juridico(texto, tipo_escrito=None, sentencias_verificadas=None):
    """Validador determinista de rigor normativo y checklist procesal colombiano."""
    texto = texto or ""
    t = _norm(texto)
    tipo = _detectar_tipo_escrito(t, tipo_escrito)

    verificadas = (
        {_norm_id_sentencia(s) for s in sentencias_verificadas if s}
        if sentencias_verificadas is not None
        else _cargar_sentencias_verificadas()
    )

    normas_derogadas = []
    sentencias_no_verificadas = []
    checklist_faltantes = []
    checklist_cumplidos = []

    # a) Normas derogadas citadas como vigentes
    for m in re.finditer(r"\b(?:codigo de procedimiento civil|c\.?\s*p\.?\s*c\.?|decreto\s*(?:ley\s*)?1400\s+de\s+1970)\b", t):
        if not _en_ventana(t, m.start(), m.end(), _RE_CTX_HISTORICO):
            msg = "Norma derogada: se cita el CPC / Decreto 1400 de 1970 como vigente; hoy rige el CGP (Ley 1564 de 2012)."
            if msg not in normas_derogadas:
                normas_derogadas.append(msg)
            break

    for m in re.finditer(r"\b(?:codigo contencioso administrativo|c\.?\s*c\.?\s*a\.?|decreto\s*(?:ley\s*)?0?1\s+de\s+1984)\b", t):
        if not _en_ventana(t, m.start(), m.end(), _RE_CTX_HISTORICO):
            msg = "Norma derogada: se cita el CCA / Decreto 01 de 1984 como vigente; hoy rige el CPACA (Ley 1437 de 2011)."
            if msg not in normas_derogadas:
                normas_derogadas.append(msg)
            break

    for m in re.finditer(r"\bdecreto\s*(?:legislativo\s*)?806\s+de\s+2020\b", t):
        if not (
            _en_ventana(t, m.start(), m.end(), _RE_CTX_HISTORICO)
            or _en_ventana(t, m.start(), m.end(), _RE_CTX_ADOPCION_806, izq=120, der=120)
        ):
            msg = "Vigencia desactualizada: se cita el Decreto 806 de 2020 sin referir su adopción permanente en la Ley 2213 de 2022."
            if msg not in normas_derogadas:
                normas_derogadas.append(msg)
            break

    # b) Citas jurisprudenciales no verificadas
    citas_vistas = set()
    for rx in (_RE_SENTENCIA_CONST, _RE_SENTENCIA_ALTAS):
        for m in rx.finditer(texto):
            raw = m.group(0).strip()
            clave = _norm_id_sentencia(raw)
            if not clave or clave in citas_vistas:
                continue
            citas_vistas.add(clave)
            if clave in verificadas:
                checklist_cumplidos.append(f"Cita jurisprudencial verificada en base local: {raw}.")
                continue
            if _en_ventana(t, m.start(), m.end(), _RE_CTX_VERIFICACION, izq=70, der=90):
                continue
            sentencias_no_verificadas.append(
                f"Cita jurisprudencial no verificada: '{raw}' no figura en la base local verificada; confirmar número, año y vigencia antes de radicar."
            )

    # c) Checklist por tipo de escrito procesal colombiano
    if tipo == "demanda":
        tiene_hechos = bool(re.search(r"\b(hechos|supuestos facticos)\b", t))
        tiene_pret = bool(re.search(r"\b(pretensiones|peticiones|solicito)\b", t))
        tiene_pruebas = bool(re.search(r"\b(pruebas|documentales|testimoniales)\b", t))
        tiene_fund = bool(re.search(r"\b(fundamentos de derecho|razones de derecho|art\.?\s*82|articulo 82|art\.?\s*162|articulo 162)\b", t))
        if tiene_hechos and tiene_pret and tiene_pruebas and tiene_fund:
            checklist_cumplidos.append("Checklist demanda: estructura básica (art. 82 CGP / art. 162 CPACA) presente.")
        else:
            faltan = []
            if not tiene_hechos:
                faltan.append("hechos")
            if not tiene_pret:
                faltan.append("pretensiones")
            if not tiene_pruebas:
                faltan.append("pruebas")
            if not tiene_fund:
                faltan.append("fundamentos de derecho")
            checklist_faltantes.append(
                f"Checklist demanda (art. 82 CGP / art. 162 CPACA): falta {', '.join(faltan)}."
            )

        if re.search(r"\b(competencia|cuantia|minima cuantia|menor cuantia|mayor cuantia)\b", t):
            checklist_cumplidos.append("Checklist demanda: competencia/cuantía determinada.")
        else:
            checklist_faltantes.append("Checklist demanda: falta determinar competencia y/o cuantía (art. 82 num. 9 CGP).")

        reclama_perjuicios = bool(re.search(r"\b(indemnizacion|perjuicios|dano emergente|lucro cesante|frutos|mejoras|compensacion)\b", t))
        if re.search(r"\b(juramento estimatorio|art\.?\s*206|articulo 206)\b", t):
            checklist_cumplidos.append("Checklist demanda: juramento estimatorio (art. 206 CGP) incluido.")
        elif reclama_perjuicios:
            checklist_faltantes.append("Checklist demanda: se reclaman perjuicios/indemnización sin juramento estimatorio discriminado (art. 206 CGP).")

        pide_cautelar = bool(re.search(r"\b(medida cautelar|embargo|secuestro|inscripcion de la demanda)\b", t))
        if pide_cautelar or re.search(r"\b(envio simultaneo|simultaneamente|art\.?\s*6\b.*2213|constancia de envio)\b", t):
            checklist_cumplidos.append("Checklist demanda: canal digital / envío simultáneo atendido (art. 6 Ley 2213/2022).")
        else:
            checklist_faltantes.append("Checklist demanda: falta acreditar canal digital y envío simultáneo al demandado (art. 6 Ley 2213/2022) o justificar medidas cautelares.")

    elif tipo == "excepciones":
        tiene_previas = bool(re.search(r"\bexcepcion(?:es)?\s+previa(?:s)?\b", t))
        tiene_merito = bool(re.search(r"\bexcepcion(?:es)?\s+de\s+(?:merito|fondo)\b", t))
        es_contestacion = bool(re.search(r"\bcontestacion\b", t))
        escrito_separado = bool(re.search(r"\b(escrito separado|cuaderno separado|memorial separado|por separado)\b", t))

        if es_contestacion:
            if re.search(r"\b(hechos|pretensiones|me opongo|admito|niego|no me consta)\b", t):
                checklist_cumplidos.append("Checklist contestación: pronunciamiento sobre hechos y/o pretensiones presente.")
            else:
                checklist_faltantes.append("Checklist contestación: falta pronunciamiento expreso sobre hechos y pretensiones.")

        if tiene_previas and tiene_merito and not escrito_separado:
            checklist_faltantes.append(
                "Checklist excepciones (art. 100 CGP): se mezclan excepciones previas y de mérito en un mismo escrito; deben tramitarse en escrito separado."
            )
        elif tiene_previas and escrito_separado:
            checklist_cumplidos.append("Checklist excepciones: trámite en escrito separado observado (art. 100 CGP).")

        if tiene_previas and not re.search(r"\b(art\.?\s*100|articulo 100)\b", t):
            checklist_faltantes.append("Checklist excepciones previas: conviene citar la causal taxativa del art. 100 CGP.")

    elif tipo == "reposicion":
        if re.search(r"\b(art\.?\s*318|articulo 318)\b", t) and re.search(r"\b(oportunidad|en termino|dentro del termino|sustentacion|reponer|revocar|razones)\b", t):
            checklist_cumplidos.append("Checklist reposición: técnica y oportunidad (art. 318 CGP) presentes.")
        else:
            checklist_faltantes.append("Checklist reposición: verificar cita, oportunidad y sustentación conforme al art. 318 CGP.")

    elif tipo == "apelacion":
        tiene_322 = bool(re.search(r"\b(art\.?\s*322|articulo 322)\b", t))
        tiene_reparos = bool(re.search(r"\b(reparo(?:s)?\s+concreto(?:s)?|sustentacion|inconformidad|cargo(?:s)?)\b", t))
        if tiene_322 and tiene_reparos:
            checklist_cumplidos.append("Checklist apelación: reparos concretos y técnica (art. 322 CGP) presentes.")
        else:
            checklist_faltantes.append("Checklist apelación: incluir reparos concretos y oportunidad conforme al art. 322 CGP.")

    elif tipo == "queja":
        tiene_norma_q = bool(re.search(r"\b(art(?:s|iculos?)?\.?\s*352\s*(?:y|a|-|–|,)\s*353|articulo\s*352|articulo\s*353|art\.?\s*78\s*(?:del\s*)?cpaca|articulo\s*78)\b", t))
        tiene_sust_q = bool(re.search(r"\b(reposicion|deneg[oa]|neg[oa]|improcedencia|reproduccion|copia|providencia|oportunidad|termino|subsidio)\b", t))
        if tiene_norma_q and tiene_sust_q:
            checklist_cumplidos.append("Checklist recurso de queja: sustento y trámite (arts. 352–353 CGP / art. 78 CPACA) presentes.")
        else:
            checklist_faltantes.append("Checklist recurso de queja: citar y acreditar trámite de arts. 352–353 CGP (o art. 78 CPACA) y la denegación del recurso previo.")

    elif tipo == "suplica":
        if re.search(r"\b(art\.?\s*331|articulo 331)\b", t) and re.search(r"\b(oportunidad|termino|sustentacion|sala|razones|inconformidad)\b", t):
            checklist_cumplidos.append("Checklist recurso de súplica: técnica y oportunidad (art. 331 CGP) presentes.")
        else:
            checklist_faltantes.append("Checklist recurso de súplica: verificar procedencia, oportunidad y sustentación conforme al art. 331 CGP.")

    elif tipo == "poder":
        tiene_asunto = bool(re.search(r"\b(asunto|proceso|para que|inicie|represente|demanda|radicado|juzgado|art\.?\s*74|articulo 74)\b", t))
        tiene_facultades = bool(re.search(r"\b(facultad(?:es)?|recibir|conciliar|transigir|desistir|sustituir|renunciar|recurrir|art\.?\s*77)\b", t))
        es_mensaje_datos = bool(re.search(r"\b(ley\s*2213|mensaje de datos|art\.?\s*5\b|sin presentacion personal|no requiere presentacion personal)\b", t))
        tiene_correo = bool(re.search(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", texto))
        tiene_sirna = bool(re.search(r"\b(sirna|registro nacional de abogados)\b", t))

        if tiene_asunto:
            checklist_cumplidos.append("Checklist poder especial: determinación del asunto (art. 74 CGP) presente.")
        else:
            checklist_faltantes.append("Checklist poder especial (art. 74 CGP): falta determinar claramente el asunto/proceso.")

        if tiene_facultades:
            checklist_cumplidos.append("Checklist poder especial: facultades expresas indicadas.")
        else:
            checklist_faltantes.append("Checklist poder especial (art. 74 CGP): falta indicar las facultades expresas conferidas.")

        if es_mensaje_datos:
            if tiene_correo and tiene_sirna:
                checklist_cumplidos.append("Checklist poder especial: correo electrónico inscrito en SIRNA (art. 5 Ley 2213/2022) presente.")
            else:
                checklist_faltantes.append(
                    "Checklist poder especial (art. 5 Ley 2213/2022): falta indicar el correo electrónico del apoderado inscrito en el SIRNA."
                )

    alertas = normas_derogadas + sentencias_no_verificadas + checklist_faltantes
    resumen = ""
    if alertas:
        resumen = "Alertas de rigor jurídico:\n" + "\n".join(f"- {a}" for a in alertas)

    return {
        "ok": len(alertas) == 0,
        "tipo_escrito": tipo,
        "normas_derogadas": normas_derogadas,
        "sentencias_no_verificadas": sentencias_no_verificadas,
        "checklist_faltantes": checklist_faltantes,
        "checklist_cumplidos": checklist_cumplidos,
        "alertas": alertas,
        "resumen": resumen,
    }


def adjuntar_alertas_rigor(respuesta, tipo_escrito=None, sentencias_verificadas=None):
    """Adjunta de forma no destructiva alertas breves solo si existen hallazgos de rigor."""
    if not respuesta:
        return respuesta
    rigor = auditar_rigor_juridico(respuesta, tipo_escrito=tipo_escrito, sentencias_verificadas=sentencias_verificadas)
    if not rigor["alertas"]:
        return respuesta
    return f"{respuesta.rstrip()}\n\n{rigor['resumen']}"


def auditar_documento(ruta_doc, guardar=True):
    texto = _leer_documento(ruta_doc)
    t = _norm(texto)
    nombre_archivo = os.path.basename(ruta_doc)
    reglas_juridicas = ""
    perfil = {}
    try:
        import reglas_permanentes
        reglas_juridicas = reglas_permanentes.como_texto("juridico")
    except Exception:
        pass
    try:
        with open(RUTA_PERFIL, encoding="utf-8") as archivo:
            perfil = json.load(archivo)
    except (OSError, ValueError, TypeError):
        perfil = {}

    if len(t) < 80:
        return {
            "ok": False,
            "mensaje": f"El archivo '{nombre_archivo}' está vacío o es un PDF escaneado como imagen sin texto OCR.",
        }

    es_tutela = bool(re.search(r"\b(accion de tutela|decreto 2591|articulo 86|derecho fundamental)\b", t))
    es_memorial_tramite = bool(
        re.search(
            r"\b(subsanacion|recurso de reposicion|recurso de apelacion|apelacion|impulso procesal|"
            r"solicitud de impulso|contestacion|alegatos|sustitucion|renuncia|expediente digital|"
            r"requerimiento|apremio|aportando poder|desistimiento|liquidacion|nulidad procesal)\b",
            t,
        )
    ) and not bool(re.search(r"\b(demanda\s+(ejecutiva|verbal|de\s+alimentos|declarativa|laboral|judicial))\b", t))

    es_impulso = bool(re.search(r"\b(impulso procesal|solicitud de impulso|pronto despacho|celeridad)\b", t))
    es_sustitucion_o_poder = bool(re.search(r"\b(sustitucion de poder|sustituye el poder|aportando poder|reconocimiento de personeria)\b", t))
    es_subsanacion = bool(re.search(r"\b(subsanacion|subsanar|auto inadmisorio)\b", t))
    es_recurso = bool(re.search(r"\b(recurso de reposicion|recurso de apelacion|apelacion)\b", t))

    tipo_legible = (
        "Acción de Tutela"
        if es_tutela
        else ("Memorial de Trámite" if es_memorial_tramite else "Demanda / Escrito Inicial")
    )

    criticos = []
    advertencias = []
    cumplidos = []

    # 1. Designación del Juez
    if re.search(r"\b(senor|senora|juez|juzgado|tribunal|magistrado)\b", t[:900]):
        cumplidos.append("Designación de autoridad judicial competente.")
    else:
        criticos.append("Falta encabezado con designación clara del Juez o Despacho competente (Art. 82 num. 1 CGP).")

    # 2. Acreditación Consultorio Jurídico USB e identificación de quien suscribe
    tiene_cedulas = bool(re.search(r"\b(c\.?\s*c\.?|cedula|nit|t\.?\s*i\.?)\s*(no\.?|numero|n°)?\s*[\d\.]{6,}", t))
    if re.search(r"\b(consultorio juridico|san buenaventura|usb|ley 2113)\b", t):
        cumplidos.append("Acreditación de estudiante adscrito al Consultorio Jurídico USB.")
    else:
        advertencias.append("No se menciona expresamente la calidad de estudiante del Consultorio Jurídico USB / autorización vigente.")

    nombre_perfil = str(perfil.get("nombre") or "").strip()
    cedula_perfil = re.sub(r"\D", "", str(perfil.get("cedula") or ""))
    if nombre_perfil and _norm(nombre_perfil) not in t:
        advertencias.append("El nombre del firmante no coincide literalmente con el registrado en perfil_abogado.json.")
    if cedula_perfil and cedula_perfil not in re.sub(r"\D", "", texto):
        advertencias.append("La cédula del firmante no coincide con el dato registrado en perfil_abogado.json.")
    if reglas_juridicas and re.search(r"\[[^\]]*(?:pendiente|completar|nombre|tipo de proceso|radicado)[^\]]*\]", texto, re.I):
        advertencias.append("El documento conserva marcadores entre corchetes que deben reemplazarse antes de radicar.")

    # 3. Validación de radicado de 23 dígitos (sin fusionar saltos de línea con palabras)
    texto_rad = re.sub(r"(?<=\d)[\s\-\.]+(?=\d)", "", texto)
    m_rad = re.search(r"(?<!\d)(\d{23})(?!\d)", texto_rad)
    info_radicado = ""
    if m_rad:
        rad_doc = m_rad.group(1)
        procs = _cargar_procesos()
        match_p = next((p for p in procs if re.sub(r"\D", "", str(p.get("radicado", ""))) == rad_doc), None)
        if match_p:
            cumplidos.append(f"Radicado de 23 dígitos verificado en base del Consultorio: {rad_doc} ({match_p.get('nombre')}).")
            info_radicado = f"{match_p.get('nombre')} ({rad_doc})"
        else:
            advertencias.append(f"El radicado {rad_doc} tiene 23 dígitos válidos, pero no figura aún en tu radicados.json.")
    elif es_memorial_tramite:
        criticos.append("Es un memorial de trámite/subsanación pero no incluye el código único de radicación de 23 dígitos.")

    # 4. Controles diferenciados por tipo de documento
    if es_memorial_tramite:
        if not tiene_cedulas:
            advertencias.append("Verifica que conste la cédula de ciudadanía del memorialista/apoderado.")
        else:
            cumplidos.append("Identificación del apoderado/memorialista verificada.")

        if re.search(r"\b(peticiones|solicito|pretensiones|solicitud)\b", t):
            cumplidos.append("Petición / solicitud concreta identificada.")
        else:
            criticos.append("No se detecta sección o formulación explícita de PETICIONES / SOLICITUD.")

        if re.search(r"\b(hechos|supuestos facticos|antecedentes|fundamentos|motivos|razones)\b", t):
            cumplidos.append("Antecedentes / hechos o fundamentos del memorial presentes.")
        elif es_subsanacion or es_recurso:
            criticos.append("En subsanaciones o recursos deben exponerse con claridad los hechos o motivos de sustentación.")
        else:
            advertencias.append("Conviene verificar que el memorial explique brevemente el estado actual o motivo de la solicitud.")

        if es_sustitucion_o_poder and not re.search(r"\b(poder|sustituye|sustituto|tarjeta profesional|t\.?\s*p\.?)\b", t):
            advertencias.append("Verifica incluir los datos del abogado sustituto y anexar el poder correspondiente.")
        if es_subsanacion and not re.search(r"\b(inadmision|inadmitio|auto|subsana|causal)\b", t):
            advertencias.append("En subsanación conviene referenciar expresamente la fecha del auto inadmisorio y cada causal subsanada.")
        if es_recurso and not re.search(r"\b(revocar|reponer|conceder|inconformidad|yerro|error)\b", t):
            advertencias.append("Verifica que el recurso sustente claramente las razones de inconformidad y la decisión que se solicita.")

        correos = re.findall(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", texto)
        if re.search(r"\bnotificaciones\b", t) and correos:
            cumplidos.append(f"Canal digital de notificaciones del memorialista presente ({', '.join(sorted(set(correos))[:2])}).")
        elif not es_impulso:
            advertencias.append("Conviene incluir apartado de notificaciones con correo electrónico actualizado.")
    else:
        # Demanda o Tutela
        tiene_domicilio = bool(re.search(r"\b(domiciliad[oa]|vecin[oa]\s+de|residente\s+en|se desconoce.*domicilio)\b", t))
        if tiene_cedulas and tiene_domicilio:
            cumplidos.append("Identificación (cédula/NIT) y domicilio de las partes (Art. 82 num. 2 CGP).")
        elif es_tutela and re.search(r"\b(accionante|accionado|tutelante|entidad accionada)\b", t):
            cumplidos.append("Partes accionante y accionada identificadas en la acción de tutela.")
        else:
            criticos.append("Verifica que conste número de identificación (C.C./NIT) y domicilio/vecindad de demandante y demandado (Art. 82 num. 2).")

        if re.search(r"\b(pretensiones|peticiones|solicito|tutelar)\b", t):
            cumplidos.append("Capítulo de pretensiones / peticiones identificado (Art. 82 num. 4 CGP).")
        else:
            criticos.append("No se detecta sección explícita de PRETENSIONES o PETICIONES (Art. 82 num. 4 CGP).")

        if re.search(r"\b(hechos|supuestos facticos)\b", t):
            cumplidos.append("Capítulo de hechos estructurado (Art. 82 num. 5 CGP).")
        else:
            criticos.append("Falta sección de HECHOS debidamente determinados y numerados (Art. 82 num. 5 CGP).")

        if re.search(r"\b(pruebas|documentales|testimoniales)\b", t):
            cumplidos.append("Solicitud/relación de medios de prueba (Art. 82 num. 6 CGP).")
        else:
            advertencias.append("No se observa capítulo expreso de PRUEBAS (Art. 82 num. 6 CGP).")

        if re.search(r"\b(fundamentos de derecho|razones de derecho|normas aplicables|articulo|ley\s+\d+|decreto\s+\d+)\b", t):
            cumplidos.append("Fundamentos de derecho y citas normativas presentes (Art. 82 num. 8 CGP).")
        else:
            criticos.append("Faltan los FUNDAMENTOS DE DERECHO que sustentan la solicitud (Art. 82 num. 8 CGP).")

        if es_tutela:
            if re.search(r"\b(juramento|no he presentado|ninguna otra accion de tutela|art\.?\s*37|articulo 37)\b", t):
                cumplidos.append("Juramento de no haber presentado otra tutela por los mismos hechos (Art. 37 Decreto 2591/91).")
            else:
                criticos.append("TUTELA: Falta la manifestación bajo juramento de no haber interpuesto otra acción de tutela por los mismos hechos (Art. 37 Decreto 2591/91).")
        else:
            pide_dinero = bool(re.search(r"\b(indemnizacion|perjuicios|dano emergente|lucro cesante|frutos|mejoras|compensacion)\b", t))
            tiene_juramento = bool(re.search(r"\b(juramento estimatorio|art\.?\s*206|articulo 206)\b", t))
            if tiene_juramento:
                cumplidos.append("Juramento estimatorio discriminado incluido (Art. 206 CGP).")
            elif pide_dinero:
                criticos.append("RIESGO DE INADMISIÓN (Art. 90 num. 6 CGP): Reclamas indemnización/perjuicios/frutos pero falta el JURAMENTO ESTIMATORIO razonado (Art. 206 CGP).")

            if re.search(r"\b(cuantia|competencia|minima cuantia|menor cuantia|mayor cuantia)\b", t):
                cumplidos.append("Determinación de cuantía y competencia (Art. 82 num. 9 CGP).")
            else:
                advertencias.append("Verifica si el proceso requiere indicar expresamente la CUANTÍA para fijar competencia (Art. 82 num. 9 CGP).")

        correos = re.findall(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+", texto)
        if re.search(r"\bnotificaciones\b", t) and correos:
            cumplidos.append(f"Capítulo de notificaciones con {len(set(correos))} canal(es) digital(es) ({', '.join(sorted(set(correos))[:3])}).")
        else:
            criticos.append("Falta sección de NOTIFICACIONES con dirección física y correo electrónico de las partes (Art. 82 num. 10 CGP / Ley 2213/2022).")

        if not es_tutela:
            if re.search(r"\b(ley 2213|articulo 8|art\.?\s*8|forma como se obtuvo|obtuvo el correo|canal digital.*evidencia|desconoce.*correo)\b", t):
                cumplidos.append("Cumple afirmación de origen del canal digital del demandado (Art. 8 Ley 2213/2022).")
            else:
                criticos.append("CAUSAL FRECUENTE DE INADMISIÓN: Falta afirmar bajo juramento cómo obtuviste el correo electrónico del demandado y allegar evidencia (Art. 8 inc. 2 Ley 2213/2022).")

            pide_cautelar = bool(re.search(r"\b(medida cautelar|embargo|secuestro|inscripcion de la demanda)\b", t))
            if pide_cautelar:
                cumplidos.append("Exento de envío simultáneo previo por solicitud de medidas cautelares (Art. 6 Ley 2213/2022).")
            elif re.search(r"\b(envio simultaneo|simultaneamente.*correo|art\.?\s*6.*2213|constancia de envio)\b", t):
                cumplidos.append("Constancia/mención de envío simultáneo al demandado (Art. 6 Ley 2213/2022).")
            else:
                criticos.append("CAUSAL FRECUENTE DE INADMISIÓN: Si no pides medidas cautelares, debes acreditar el ENVÍO SIMULTÁNEO de la demanda y anexos al correo del demandado (Art. 6 inc. 5 Ley 2213/2022).")

    # Validador determinista de rigor normativo y checklist procesal colombiano
    rigor = auditar_rigor_juridico(texto)
    for alerta in rigor["alertas"]:
        if alerta not in advertencias:
            advertencias.append(alerta)

    # Cruce físico de anexos en disco
    items_anexos = _extraer_lista_anexos(texto)
    anexos_ok, anexos_faltan = _verificar_anexos_en_disco(items_anexos)

    estado_global = (
        "APTO PARA RADICAR (sin causales formales críticas)"
        if not criticos
        else f"RIESGO DE INADMISIÓN ({len(criticos)} hallazgo(s) crítico(s))"
    )

    md = [
        f"# Auditoría Previa de Admisibilidad — {nombre_archivo}",
        f"- **Fecha de revisión:** {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        f"- **Tipo de escrito detectado:** {tipo_legible}",
        f"- **Veredicto:** **{estado_global}**",
    ]
    if info_radicado:
        md.append(f"- **Expediente vinculado:** {info_radicado}")
    md.append("\n## 1. Hallazgos Críticos (Riesgo de Inadmisión)")
    md.extend([f"- ❌ {c}" for c in criticos] or ["- Ninguno."])
    md.append("\n## 2. Advertencias Preventivas")
    md.extend([f"- ⚠️ {a}" for a in advertencias] or ["- Ninguna."])
    md.append("\n## 3. Requisitos Verificados")
    md.extend([f"- ✅ {ok}" for ok in cumplidos] or ["- Sin verificaciones."])
    md.append("\n## 4. Cruce Físico de Anexos en Disco")
    if not items_anexos:
        md.append("- No se detectó una lista enumerada bajo 'Anexos' para cruzar archivos.")
    else:
        for it, fn in anexos_ok:
            md.append(f"- ✅ **{it}** → respaldado por `{fn}`")
        for it in anexos_faltan:
            md.append(f"- ⚠️ **{it}** → no se encontró archivo coincidente en `Asistente` o `Descargas`")

    contenido_md = "\n".join(md) + "\n"
    # `guardar` se conserva por compatibilidad; auditorías y análisis salen solo en el HUD.
    ruta_reporte_md = ""
    ruta_reporte_docx = ""

    resumen = [f"Auditoría de admisibilidad sobre **{nombre_archivo}** ({tipo_legible}): **{estado_global}**."]
    if criticos:
        resumen.append("Hallazgos críticos antes de radicar:")
        for c in criticos[:4]:
            resumen.append(f"- {c}")
    if advertencias:
        resumen.append("Preventivos:")
        for a in advertencias[:2]:
            resumen.append(f"- {a}")
    if anexos_faltan:
        resumen.append(f"Anexos sin respaldo hallado en disco ({len(anexos_faltan)}): " + "; ".join(anexos_faltan[:3]) + ".")
    elif anexos_ok:
        resumen.append(f"Anexos verificados en disco: {len(anexos_ok)} de {len(items_anexos)} listados.")
    resumen.append("Resultado disponible únicamente en el chat; no se creó archivo.")

    return {
        "ok": True,
        "mensaje": "\n".join(resumen),
        "ruta_reporte": ruta_reporte_docx or ruta_reporte_md,
        "ruta_md": ruta_reporte_md,
        "ruta_docx": ruta_reporte_docx,
        "criticos": criticos,
        "advertencias": advertencias,
        "cumplidos": cumplidos,
        "estado_global": estado_global,
        "tipo_doc": tipo_legible,
        "nombre_archivo": nombre_archivo,
        "contenido_md": contenido_md,
        "rigor_juridico": rigor,
    }


def _es_mensaje_auditoria(texto):
    t = _norm(texto)
    return any(k in t for k in (
        "audita", "auditar", "auditoria", "auditame", "admisibilidad", "inadmision",
        "art 82", "articulo 82", "ley 2213", "juramento estimatorio",
        "revisa el memorial", "revisa la demanda", "revisa la tutela",
        "revisar memorial", "revisar demanda", "chequea el memorial",
        "verifica requisitos", "verificar requisitos",
    ))


def _menciona_otro_objetivo(texto, ultima_info):
    """Comprueba si el mensaje nombra un cliente o archivo distinto al de la última auditoría."""
    if not ultima_info:
        return True
    t = _norm(texto)
    ult_nom = _norm(ultima_info.get("nombre_doc", ""))
    for p in _cargar_procesos():
        nom = _norm(p.get("nombre", ""))
        rad = re.sub(r"\D", "", str(p.get("radicado", "")))
        palabras = [w for w in nom.split() if len(w) >= 4]
        if (palabras and any(w in t for w in palabras)) or (rad and rad in re.sub(r"\D", "", t)):
            if ult_nom and not any(w in ult_nom for w in palabras) and rad not in ult_nom:
                return True
    return False


def _es_solicitud_exportar_auditoria_docx(texto):
    """Detecta peticiones para pasar/presentar/abrir en .docx la última auditoría generada."""
    t = _norm(texto)
    if not any(k in t for k in ("auditoria", "reporte de admisibilidad", "informe de admisibilidad")):
        return False
    pide_formato = any(k in t for k in ("docx", "word", "documento", "onlyoffice"))
    verbo_entrega = any(k in t for k in (
        "presenta", "presentame", "pasa", "pasame", "convierte", "convierteme",
        "exporta", "genera el docx", "en docx", "en documento docx", "en word",
        "abre", "dame", "damela", "mandame",
    ))
    if not (pide_formato and verbo_entrega):
        return False
    # Si además da indicaciones nuevas de re-auditoría o análisis nuevo, no interceptar como simple conversión
    if any(k in t for k in (
        "siguiendo", "indicaciones", "instrucciones", "teniendo en cuenta",
        "enfocate", "verifica si", "comprueba si", "corrige", "mejora", "analiza",
        "reescribe", "compara", "revisa si", "nuevo", "nueva auditoria",
    )):
        return False
    return True


def _tiene_indicaciones_personalizadas(texto, rutas=None):
    """Detecta si el usuario dio instrucciones, criterios, preguntas o archivos propios para la auditoría."""
    t = _norm(texto)

    # Si adjuntó imágenes, audios o más de 1 archivo, conviene análisis completo del motor
    if rutas:
        adj_validos = [r for r in rutas if r and os.path.isfile(r)]
        no_doc = [r for r in adj_validos if os.path.splitext(r)[1].lower() not in (".docx", ".pdf", ".md", ".txt")]
        if no_doc or len(adj_validos) > 1:
            return True

    if "?" in texto or "¿" in texto:
        return True

    indicadores = (
        "siguiendo", "indicacion", "indicaciones", "instruccion", "instrucciones",
        "criterio", "criterios", "teniendo en cuenta", "ten en cuenta",
        "considerando", "con base en", "segun ", "enfocate", "centrate",
        "prioriza", "especialmente", "en particular", "punto por punto",
        "detallad", "exhaustiv", "profund", "integral",
        "verifica si", "comprueba si", "revisa si", "dime si", "evalua si",
        "analiza", "compara", "coteja", "explica", "por que", "como corrijo",
        "que le falta", "que cambiarias", "corrige", "corrije", "mejora",
        "reescribe", "propuestas", "recomendaciones", "sugerencias",
        "redaccion", "ortografia", "estilo", "coherencia", "argumentos",
        "jurisprudencia", "auto inadmisorio", "pantalla", "captura", "mira ",
        "no estoy de acuerdo", "solo en el chat", "sin documento",
    )
    if any(ind in t for ind in indicadores):
        return True

    if ":" in texto or ";" in texto or "\n" in texto:
        return True

    # Frase compuesta con petición adicional ("audita X y dime/corrige/agrega...")
    if re.search(r"\by\s+(?:dime|explica|corrige|mejora|verifica|revisa|compara|agrega|redacta|resume|evalua|senala)\b", t):
        return True

    # Quitando menciones de formato ("en docx/word"), si sigue siendo muy largo, trae indicaciones propias
    t_sin_fmt = re.sub(r"\b(?:en\s+)?(?:documento\s+)?(?:docx|word|\.docx)\b", "", t).strip()
    if len(t_sin_fmt) > 115:
        return True

    return False


def contexto_auditoria(texto, rutas=None):
    """Prepara contexto real del documento y del pre-chequeo para que el motor siga todas las indicaciones."""
    if not _es_mensaje_auditoria(texto):
        return ""

    partes = ["[CONTEXTO DE AUDITORÍA DE DOCUMENTOS JURÍDICOS]"]
    try:
        import reglas_permanentes
        regla_txt = reglas_permanentes.como_texto("juridico")
        if regla_txt:
            partes.append(regla_txt)
    except Exception:
        pass
    try:
        with open(RUTA_PERFIL, encoding="utf-8") as archivo:
            perfil = json.load(archivo)
        partes.append("[Perfil real del apoderado registrado]\n" + "\n".join(
            f"- {k}: {perfil[k]}" for k in ("nombre", "cedula", "calidad", "correo", "direccion")
            if perfil.get(k)
        ))
    except (OSError, ValueError, TypeError):
        pass
    ruta = _localizar_memorial(texto, rutas=rutas)
    if ruta and os.path.isfile(ruta):
        texto_doc = _leer_documento(ruta)
        pre = auditar_documento(ruta, guardar=False)
        partes.append(f"Documento objetivo localizado: {ruta}")
        if pre.get("ok"):
            partes.append(
                "Pre-chequeo técnico automático (referencia):\n"
                + f"- Tipo detectado: {pre.get('tipo_doc')}\n"
                + f"- Veredicto técnico preliminar: {pre.get('estado_global')}\n"
                + "- Hallazgos críticos técnicos: " + ("; ".join(pre.get("criticos", [])) or "Ninguno") + "\n"
                + "- Advertencias técnicas: " + ("; ".join(pre.get("advertencias", [])) or "Ninguna")
            )
        if texto_doc:
            partes.append(
                f"[CONTENIDO EXTRAÍDO DEL DOCUMENTO ({os.path.basename(ruta)}):\n"
                + texto_doc[:18000]
                + "\n]"
            )
    else:
        partes.append("No se localizó un memorial específico en disco; revisa los adjuntos o la última auditoría.")

    partes.append(
        "INSTRUCCIONES OBLIGATORIAS PARA ESTA AUDITORÍA:\n"
        "1. Sigue TODAS las indicaciones, criterios, preguntas y enfoque específico dados por el usuario en su mensaje.\n"
        "2. Basa cada observación estrictamente en el contenido real extraído del documento (no inventes datos ni supongas omisiones si sí constan en el texto).\n"
        "3. Usa el pre-chequeo técnico solo como apoyo cuando aplique al tipo real de escrito.\n"
        "4. Presenta el resultado como texto plano del HUD; no guardes reportes ni abras aplicaciones."
    )
    partes.append("[FIN CONTEXTO DE AUDITORÍA]\n")
    return "\n".join(partes) + "\n"


def interceptar_chat(texto, rutas=None):
    t = _norm(texto)
    if len(t.split()) < 2:
        return None

    if any(neg in t for neg in (
        "no te estoy pidiendo", "no quiero auditoria", "no quiero la auditoria",
        "no audites", "sin auditoria", "porque me estas dando auditoria",
        "por que me estas dando auditoria", "no te la estoy pidiendo",
    )):
        return None

    # No capturar solicitudes explícitas de redacción de memoriales/impulsos
    if any(v in t for v in ("haz", "hazme", "redacta", "redactame", "elabora", "genera", "crea")) and any(
        o in t for o in ("impulso", "memorial", "demanda", "tutela", "subsanacion", "reposicion")
    ) and not any(a in t for a in ("audita", "auditar", "auditoria", "auditame", "admisibilidad")):
        return None

    if not _es_mensaje_auditoria(texto):
        return None

    # Los informes de auditoría son análisis conversacionales, nunca archivos Word.
    if _es_solicitud_exportar_auditoria_docx(texto):
        try:
            perfil = json.load(open(RUTA_PERFIL, encoding="utf-8"))
        except Exception:
            perfil = {}
        validacion = validar_protocolo_usb("INFORME DE AUDITORÍA", perfil)
        detalle = " El informe tampoco supera la compuerta USB de escritos formales." if not validacion["ok"] else ""
        return "Las auditorías y análisis se entregan como texto en el HUD; no generan ni abren DOCX." + detalle

    # 2. Si el usuario dio indicaciones personalizadas, preguntas o adjuntos complejos, delegar al motor LLM con contexto completo
    if _tiene_indicaciones_personalizadas(texto, rutas=rutas):
        return None

    # Auditoría rápida en memoria, con respuesta de texto en el HUD.
    ruta = _localizar_memorial(texto, rutas=rutas)
    if not ruta:
        return (
            "No encontré un memorial Word o PDF para auditar. Adjunta el archivo o indica el nombre del proceso."
        )

    res = auditar_documento(ruta, guardar=False)
    return res["mensaje"]
