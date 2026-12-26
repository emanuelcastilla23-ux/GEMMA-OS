"""Dominio Debate: memoria continua y dossier ejecutivo en DOCX.

Este módulo es independiente del protocolo jurídico USB. No genera memoriales,
no exige encabezado institucional y no escribe Markdown: solo produce un .docx
con python-docx cuando el usuario lo pide en modo Debate.
"""

import json
import os
import persistencia_json
import re
import shutil
import subprocess_compat as subprocess
import time
import unicodedata
from datetime import datetime

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

import logica_debate

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_MEMORIA = os.path.join(BASE, "ultimo_debate.json")
CARPETA_DEBATES = os.path.expanduser("~/Documentos/Asistente/Debates")

# Paleta del Dossier Ejecutivo.
HERO = "0F172A"
CIAN = "22D3EE"
DORADO = "D4A24C"
SINTESIS_FONDO = "F8FAFC"
INDIGO = "6366F1"
PETROLEO = "0F766E"
PETROLEO_FONDO = "ECFDF5"
TERRACOTA = "C2410C"
TERRACOTA_FONDO = "FFF7ED"
ALERTA_FONDO = "FEF2F2"
ALERTA = "EF4444"
VEREDICTO_FONDO = "ECFDF5"
VEREDICTO = "10B981"
GRIS_TEXTO = "475569"
GRIS_CLARO = "E2E8F0"
BLANCO = "FFFFFF"

_VACIA = {
    "tema": "",
    "creado": "",
    "actualizado": "",
    "rondas": [],
    "posturas": {},
    "choques": [],
    "dictamen": "",
    "argumento_base": {},
    "auditoria_juez": {},
}

_RE_DOCUMENTO = re.compile(
    r"\b(?:haz(?:me)?|cre[ae]|gener[ae]|prepar[ae]|pasa|p[aá]salo|convi[eé]rtelo|"
    r"exporta(?:lo)?|saca(?:lo)?|arma(?:lo)?)\b[^.!?]{0,60}?"
    r"\b(?:documento|docx|word|pdf|informe|dossier|an[aá]lisis|resumen)\b",
    re.I,
)
_RE_DOCUMENTO_DEBATE = re.compile(
    r"\b(?:documento|informe|dossier|an[aá]lisis|resumen)\b[^.!?]{0,30}?"
    r"\b(?:del?\s+)?(?:debate|debates|rondas)\b",
    re.I,
)
_RE_PASAR_A_WORD = re.compile(
    r"\b(?:d[aá]me(?:lo)?|m[aá]nda(?:me)?(?:lo)?|p[aá]salo|pasarlo|pasar|convi[eé]rtelo|convertir|exporta(?:lo)?)\s+"
    r"(?:a|en)\s+(?:documento|word|docx|pdf)\b",
    re.I,
)
_RE_MEMORIAL = re.compile(
    r"\b(?:memorial|demanda|contestaci[oó]n|recurso|tutela|derecho\s+de\s+petici[oó]n|"
    r"sustituci[oó]n\s+de\s+poder|acta\s+de\s+conciliaci[oó]n)\b",
    re.I,
)


# ---------------------------------------------------------------------------
# Memoria del debate
# ---------------------------------------------------------------------------

def _normalizar(texto):
    t = unicodedata.normalize("NFD", (texto or "").casefold())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", t).strip()


def _palabras(texto):
    return {p for p in re.findall(r"[a-z0-9]{4,}", _normalizar(texto))}


def cargar():
    """Devuelve la memoria del debate; nunca falla por un archivo corrupto."""
    datos, ok = persistencia_json.leer_json_seguro(
        RUTA_MEMORIA,
        lambda: json.loads(json.dumps(_VACIA)),
        tipo_esperado=dict,
        respaldar_corrupto=True,
    )
    if not ok:
        return json.loads(json.dumps(_VACIA))
    memoria = json.loads(json.dumps(_VACIA))
    memoria.update(datos)
    if not isinstance(memoria.get("rondas"), list):
        memoria["rondas"] = []
    if not isinstance(memoria.get("posturas"), dict):
        memoria["posturas"] = {}
    if not isinstance(memoria.get("choques"), list):
        memoria["choques"] = []
    if not isinstance(memoria.get("argumento_base"), dict):
        memoria["argumento_base"] = {}
    if not isinstance(memoria.get("auditoria_juez"), dict):
        memoria["auditoria_juez"] = {}
    return memoria


def _guardar(memoria):
    persistencia_json.escribir_json_atomico(RUTA_MEMORIA, memoria, usar_lock=True)


def olvidar():
    """Limpia la memoria del debate conservando una copia de seguridad."""
    try:
        if os.path.exists(RUTA_MEMORIA):
            respaldo = RUTA_MEMORIA + ".bak_olvido_" + time.strftime("%Y%m%d_%H%M%S")
            shutil.copy(RUTA_MEMORIA, respaldo)
        _guardar(json.loads(json.dumps(_VACIA)))
        return True
    except OSError:
        return False


def _es_nuevo_tema(texto, memoria):
    if not memoria.get("tema") or not memoria.get("rondas"):
        return True
    if re.search(r"\b(?:nuevo|otro|distinto)\s+(?:debate|tema|an[aá]lisis)\b", _normalizar(texto)):
        return True
    actuales = _palabras(memoria.get("tema", ""))
    nuevas = _palabras(texto)
    if not actuales or not nuevas:
        return False
    interseccion = len(actuales & nuevas)
    union = len(actuales | nuevas)
    return union > 0 and (interseccion / union) < 0.12


def _extraer_choques(dictamen, posiciones):
    """Extrae desacuerdos explícitos; si no hay, describe el contraste de énfasis."""
    texto = dictamen or ""
    oraciones = [s.strip() for s in re.split(r"(?<=[.!?])\s+", texto) if s.strip()]
    marcas = ("sin embargo", "no obstante", "en cambio", "por el contrario",
              "a diferencia", "discrepa", "desacuerdo", "objec", "crítica", "critica",
              "debilidad", "riesgo", "límite", "limite")
    choques = []
    for oracion in oraciones:
        if any(m in _normalizar(oracion) for m in marcas):
            recorte = oracion[:320]
            if recorte not in choques:
                choques.append(recorte)
        if len(choques) >= 6:
            break
    for postura in posiciones:
        refutacion = str(postura.get("refutacion") or "").strip()
        if refutacion and refutacion[:320] not in choques:
            choques.append(refutacion[:320])
    if not choques and len(posiciones) >= 2:
        p1, p2 = posiciones[0], posiciones[1]
        choques.append(
            "Contraste de énfasis: " + p1["motor"] + " abre con «" + _recorte(p1["texto"], 150)
            + "», mientras que " + p2["motor"] + " responde desde «"
            + _recorte(p2["texto"], 150) + "»."
        )
    return choques


def _normalizar_posiciones(posiciones):
    """Acepta posturas estructuradas (dict) o el formato antiguo (motor, texto)."""
    resultado = []
    for item in posiciones or []:
        if isinstance(item, dict):
            motor = str(item.get("motor") or item.get("nombre") or "Motor")
            texto = str(item.get("texto") or "")
            rol = str(item.get("rol") or "")
            esquema = item.get("esquema")
            refutacion = str(item.get("refutacion") or "")
            bruto = str(item.get("bruto") or "")
        else:
            try:
                motor, texto = item
            except (TypeError, ValueError):
                continue
            motor, texto = str(motor), str(texto)
            rol, esquema, refutacion, bruto = "", None, "", ""
        if not texto.strip():
            continue
        if not (isinstance(esquema, dict) and esquema.get("premisa_1")):
            esquema = logica_debate.estructurar_argumento(texto, rol=rol)
        resultado.append({
            "motor": motor,
            "rol": rol,
            "texto": texto[:5000],
            "esquema": esquema,
            "refutacion": refutacion[:1200],
            "bruto": bruto[:5000],
        })
    return resultado


def registrar_debate(texto, posiciones, dictamen, fallos=None,
                     argumento_base=None, auditoria_juez=None):
    """Añade una ronda a la memoria continua del debate."""
    posiciones = _normalizar_posiciones(posiciones)
    dictamen = str(dictamen or "").strip()
    if not posiciones or not dictamen:
        return cargar()
    base = argumento_base if isinstance(argumento_base, dict) else {}
    if not base.get("premisa_1"):
        base = logica_debate.estructurar_argumento(texto, rol="base")
    auditoria = auditoria_juez if isinstance(auditoria_juez, dict) else {}
    if not auditoria.get("resolucion"):
        auditoria = logica_debate.estructurar_dictamen(dictamen, base=base)

    memoria = cargar()
    if _es_nuevo_tema(texto, memoria):
        memoria = json.loads(json.dumps(_VACIA))
        memoria["creado"] = datetime.now().isoformat(timespec="seconds")
        memoria["tema"] = str(texto or "").strip()[:600]
    memoria["actualizado"] = datetime.now().isoformat(timespec="seconds")
    memoria["rondas"].append({
        "numero": len(memoria["rondas"]) + 1,
        "solicitud": str(texto or "").strip()[:1200],
        "posturas": [json.loads(json.dumps(p)) for p in posiciones],
        "argumento_base": json.loads(json.dumps(base)),
        "auditoria_juez": json.loads(json.dumps(auditoria)),
        "dictamen": dictamen[:12000],
        "fallos": list(fallos or []),
        "fecha": datetime.now().isoformat(timespec="seconds"),
    })
    memoria["posturas"] = {
        p["motor"]: {
            "rol": p["rol"],
            "texto": p["texto"],
            "esquema": p["esquema"],
            "refutacion": p["refutacion"],
        }
        for p in posiciones
    }
    memoria["argumento_base"] = json.loads(json.dumps(base))
    memoria["auditoria_juez"] = json.loads(json.dumps(auditoria))
    memoria["dictamen"] = dictamen[:12000]
    acumulados = list(memoria.get("choques") or [])
    for choque in _extraer_choques(dictamen, posiciones):
        if choque not in acumulados:
            acumulados.append(choque)
    memoria["choques"] = acumulados[-8:]
    _guardar(memoria)
    return memoria


# ---------------------------------------------------------------------------
# Detección de la orden breve
# ---------------------------------------------------------------------------

def es_solicitud_documento(texto):
    """True para órdenes de convertir el debate en documento, incluso con aclaraciones."""
    original = (texto or "").strip()
    if not original:
        return False
    if _RE_MEMORIAL.search(original):
        return False
    orden_clara = bool(
        _RE_DOCUMENTO.search(original)
        or _RE_DOCUMENTO_DEBATE.search(original)
        or _RE_PASAR_A_WORD.search(original)
    )
    if not orden_clara:
        return False
    # Acepta mensajes largos si contienen una orden clara de generar informe/documento/PDF.
    return True


def _memoria_desde_historial(excluir=""):
    ruta_hist = os.path.join(BASE, "historial_chat.json")
    if not os.path.exists(ruta_hist):
        return None
    data, ok = persistencia_json.leer_json_seguro(
        ruta_hist,
        list,
        tipo_esperado=list,
        respaldar_corrupto=True,
    )
    if not ok or not isinstance(data, list):
        return None
    for i in range(len(data) - 1, -1, -1):
        if isinstance(data[i], dict) and data[i].get("role") == "separator":
            data = data[i + 1:]
            break
    turns, u_pend = [], None
    ign = ("No pude ", "Los motores ", "Análisis de debate", "Todavía no hay")
    for m in data[-30:]:
        if not isinstance(m, dict):
            continue
        role, txt = m.get("role"), str(m.get("text") or "").strip()
        if not txt or txt == (excluir or "").strip() or txt.startswith(ign):
            continue
        if role == "user":
            u_pend = txt
        elif role == "assistant" and u_pend:
            turns.append((u_pend, txt, str(m.get("source") or "Asistente")))
            u_pend = None
    if not turns:
        return None
    mem = json.loads(json.dumps(_VACIA))
    ahora = datetime.now().isoformat(timespec="seconds")
    mem["tema"], mem["creado"], mem["actualizado"] = turns[0][0][:600], ahora, ahora
    choques = []
    for idx, (u_txt, a_txt, src) in enumerate(turns, 1):
        b_arg = logica_debate.estructurar_argumento(u_txt, rol="base")
        est = logica_debate.estructurar_argumento(a_txt, rol="ANÁLISIS")
        pos = [{"motor": src, "rol": "ANÁLISIS", "texto": a_txt[:5000], "esquema": est, "refutacion": logica_debate.extraer_refutacion(a_txt), "bruto": a_txt[:5000]}]
        mem["rondas"].append({"numero": idx, "solicitud": u_txt[:1200], "posturas": pos, "argumento_base": b_arg, "auditoria_juez": logica_debate.estructurar_dictamen(a_txt, base=b_arg), "dictamen": a_txt[:12000], "fallos": [], "fecha": ahora})
        for c in _extraer_choques(a_txt, pos):
            if c not in choques:
                choques.append(c)
    mem["posturas"] = {
        "Planteamiento": {"rol": "TESIS", "texto": turns[0][0][:5000], "esquema": logica_debate.estructurar_argumento(turns[0][0], rol="TESIS"), "refutacion": ""},
        "Análisis (" + turns[-1][2] + ")": {"rol": "ANTÍTESIS", "texto": turns[-1][1][:5000], "esquema": logica_debate.estructurar_argumento(turns[-1][1], rol="ANTÍTESIS"), "refutacion": logica_debate.extraer_refutacion(turns[-1][1])},
    }
    mem["dictamen"], mem["choques"] = turns[-1][1][:12000], choques[-8:]
    return mem




def _indicaciones_usuario(texto_actual=""):
    """Recopila todas las indicaciones/aclaraciones del usuario en la sesión activa."""
    data, _ = persistencia_json.leer_json_seguro(
        os.path.join(BASE, "historial_chat.json"),
        list,
        tipo_esperado=list,
        respaldar_corrupto=True,
    )
    if not isinstance(data, list):
        data = []
    for i in range(len(data) - 1, -1, -1):
        if isinstance(data[i], dict) and data[i].get("role") == "separator":
            data = data[i + 1:]
            break
    lineas = []
    for m in data:
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        t = str(m.get("text") or "").strip()
        if not t:
            continue
        lineas.append(t)
    if texto_actual and texto_actual.strip() and texto_actual.strip() not in lineas:
        lineas.append(texto_actual.strip())
    return "\n".join(lineas)


def interceptar_chat(texto, modo=None, abrir=True, rutas=None):
    """Genera el dossier ejecutivo centrado únicamente en el debate."""
    if not es_solicitud_documento(texto):
        return None
    import analizador_debate_doc
    indicaciones = _indicaciones_usuario(texto)
    memoria = analizador_debate_doc.construir_memoria_debate(excluir=texto, vacia=_VACIA, rutas=rutas, indicaciones=indicaciones)
    if not memoria or not memoria.get("rondas"):
        memoria = cargar()
    if not memoria.get("rondas"):
        return "No encontré intervenciones de debate para resumir. Adjunta o pega la transcripción y vuelve a pedir el informe."
    _guardar(memoria)
    ruta = generar_desde_memoria(memoria)
    if abrir:
        _abrir(ruta)
    nota = " (abierto en ONLYOFFICE; expórtalo a PDF desde Archivo → Guardar como PDF)" if "pdf" in _normalizar(texto) else ""
    return "Análisis de debate generado en " + ruta + nota


def _abrir(ruta):
    if os.environ.get("DEBATE_DOC_NO_ABRIR"):
        return
    try:
        subprocess.Popen(
            ["xdg-open", ruta],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Utilidades de texto
# ---------------------------------------------------------------------------

def _slug(texto):
    s = re.sub(r"[^a-zA-Z0-9._-]+", "_", _normalizar(texto)).strip("_")
    return s[:70] or "debate"


def _recorte(texto, limite):
    limpio = re.sub(r"\s+", " ", str(texto or "")).strip()
    if len(limpio) <= limite:
        return limpio
    corte = limpio[:limite]
    if " " in corte:
        corte = corte.rsplit(" ", 1)[0]
    return corte + "…"


def _parrafos(texto, limite=8):
    bloques = [b.strip(" \t-•*") for b in re.split(r"\n\s*\n|\n", str(texto or "")) if b.strip()]
    return [_recorte(b, 900) for b in bloques[:limite]]


def _texto_postura(valor):
    if isinstance(valor, dict):
        return str(valor.get("texto") or "")
    return str(valor or "")


def _esquema_postura(valor, rol=""):
    if isinstance(valor, dict):
        esquema = valor.get("esquema")
        if isinstance(esquema, dict) and esquema.get("premisa_1"):
            return esquema
        return logica_debate.estructurar_argumento(
            valor.get("texto", ""), rol=valor.get("rol") or rol
        )
    return logica_debate.estructurar_argumento(str(valor or ""), rol=rol)


def _fecha_corta(iso):
    try:
        return datetime.fromisoformat(iso).strftime("%d/%m/%Y")
    except (ValueError, TypeError):
        return ""


# ---------------------------------------------------------------------------
# Construcción del DOCX
# ---------------------------------------------------------------------------

def _insertar(padre, elemento, sucesores):
    """Inserta respetando el orden del esquema OOXML."""
    padre.insert_element_before(elemento, *sucesores)


def _sombra(celda, color):
    tcPr = celda._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), color)
    _insertar(tcPr, shd, (
        "w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText", "w:vAlign",
        "w:hideMark", "w:headers", "w:cellIns", "w:cellDel", "w:cellMerge",
        "w:tcPrChange",
    ))


def _margenes(celda, arriba=120, abajo=120, izquierda=160, derecha=160):
    tcPr = celda._tc.get_or_add_tcPr()
    tcMar = OxmlElement("w:tcMar")
    for nombre, valor in (("top", arriba), ("start", izquierda),
                          ("bottom", abajo), ("end", derecha)):
        el = OxmlElement("w:" + nombre)
        el.set(qn("w:w"), str(valor))
        el.set(qn("w:type"), "dxa")
        tcMar.append(el)
    _insertar(tcPr, tcMar, (
        "w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark",
        "w:headers", "w:cellIns", "w:cellDel", "w:cellMerge", "w:tcPrChange",
    ))


def _borde_celda(celda, color, sz=18, lados=("left",)):
    tcPr = celda._tc.get_or_add_tcPr()
    bordes = OxmlElement("w:tcBorders")
    for lado in lados:
        el = OxmlElement("w:" + lado)
        el.set(qn("w:val"), "single")
        el.set(qn("w:sz"), str(sz))
        el.set(qn("w:space"), "0")
        el.set(qn("w:color"), color)
        bordes.append(el)
    _insertar(tcPr, bordes, (
        "w:shd", "w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText",
        "w:vAlign", "w:hideMark", "w:headers", "w:cellIns", "w:cellDel",
        "w:cellMerge", "w:tcPrChange",
    ))


def _sin_bordes(tabla):
    tblPr = tabla._tbl.tblPr
    bordes = OxmlElement("w:tblBorders")
    for lado in ("top", "left", "bottom", "right", "insideH", "insideV"):
        el = OxmlElement("w:" + lado)
        el.set(qn("w:val"), "nil")
        bordes.append(el)
    _insertar(tblPr, bordes, (
        "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook",
        "w:tblCaption", "w:tblDescription", "w:tblPrChange",
    ))


def _ancho_columna(tabla, indice, cm):
    for fila in tabla.rows:
        fila.cells[indice].width = Cm(cm)


def _no_partir(fila):
    trPr = fila._tr.get_or_add_trPr()
    _insertar(trPr, OxmlElement("w:cantSplit"), (
        "w:trHeight", "w:tblHeader", "w:tblCellSpacing", "w:jc", "w:hidden",
        "w:ins", "w:del", "w:trPrChange",
    ))


def _texto(celda, texto, size=10.5, bold=False, color=GRIS_TEXTO,
           align=None, space_after=2, font="Calibri", italic=False):
    p = celda.paragraphs[0] if not celda.paragraphs[0].text else celda.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(space_after)
    if align is not None:
        p.alignment = align
    run = p.add_run(str(texto))
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.italic = italic
    run.font.name = font
    run.font.color.rgb = RGBColor.from_string(color)
    return p


def _titulo_seccion(doc, texto, color=HERO):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(14)
    p.paragraph_format.space_after = Pt(6)
    run = p.add_run(texto.upper())
    run.font.size = Pt(9)
    run.font.bold = True
    run.font.name = "Calibri"
    run.font.color.rgb = RGBColor.from_string(color)
    borde = OxmlElement("w:pBdr")
    inferior = OxmlElement("w:bottom")
    inferior.set(qn("w:val"), "single")
    inferior.set(qn("w:sz"), "6")
    inferior.set(qn("w:space"), "4")
    inferior.set(qn("w:color"), color)
    borde.append(inferior)
    _insertar(p._p.get_or_add_pPr(), borde, (
        "w:shd", "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap",
        "w:overflowPunct", "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN",
        "w:bidi", "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind",
        "w:contextualSpacing", "w:mirrorIndents", "w:suppressOverlap", "w:jc",
        "w:textDirection", "w:textAlignment", "w:textboxTightWrap",
        "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr",
        "w:pPrChange",
    ))
    return p


def _bloque(doc, color_fondo, color_borde, titulo, titulo_color):
    tabla = doc.add_table(rows=1, cols=1)
    _sin_bordes(tabla)
    celda = tabla.cell(0, 0)
    _sombra(celda, color_fondo)
    _borde_celda(celda, color_borde, sz=24)
    _margenes(celda, 200, 200, 240, 240)
    _texto(celda, titulo.upper(), size=8.5, bold=True, color=titulo_color, space_after=6)
    return celda


def _solidez(texto):
    t = _normalizar(texto)
    puntos = 45
    puntos += min(25, len(texto) // 80)
    for marca in ("premisa", "conclusi", "evidencia", "porque", "por tanto",
                  "en consecuencia", "sin embargo", "no obstante", "en cambio",
                  "por el contrario", "a diferencia", "critica", "objec", "pero "):
        if marca in t:
            puntos += 5
    return max(45, min(95, puntos))


def _sintesis_ejecutiva(memoria):
    """Resumen breve para la tarjeta de síntesis, sin repetir todo el veredicto."""
    tema = memoria.get("tema") or "Debate"
    rondas = len(memoria.get("rondas") or [])
    intervenciones = sum(len(r.get("posturas") or []) for r in memoria.get("rondas") or [])
    choques = len(memoria.get("choques") or [])
    apertura = _parrafos(memoria.get("dictamen", ""), 1)
    conclusion = _recorte(apertura[0], 240) if apertura else "Sin dictamen registrado."
    return (
        "Se registraron " + str(intervenciones) + " intervenciones en " + str(rondas)
        + " ronda(s) sobre «" + _recorte(tema, 90) + "». Se identificaron "
        + str(choques) + " punto(s) de tensión. La conclusión que abre el veredicto es: "
        + conclusion
    )


def _barras_solidez(doc, posturas):
    tabla = doc.add_table(rows=1, cols=3)
    _sin_bordes(tabla)
    encabezados = ("MOTOR", "SOLIDEZ ARGUMENTAL", "NIVEL")
    for i, titulo in enumerate(encabezados):
        celda = tabla.rows[0].cells[i]
        _sombra(celda, HERO)
        _margenes(celda, 100, 100, 140, 140)
        _texto(celda, titulo, size=8, bold=True, color=BLANCO)
    _ancho_columna(tabla, 0, 4.6)
    _ancho_columna(tabla, 1, 8.2)
    _ancho_columna(tabla, 2, 3.0)
    for nombre, valor_postura in posturas:
        fila = tabla.add_row()
        _no_partir(fila)
        contenido = _texto_postura(valor_postura)
        valor = _solidez(contenido)
        llenas = int(round(valor / 10))
        c0, c1, c2 = fila.cells
        for c in (c0, c1, c2):
            _margenes(c, 90, 90, 140, 140)
        _texto(c0, nombre, size=9.5, bold=True, color=HERO)
        p = c1.paragraphs[0]
        p.paragraph_format.space_after = Pt(0)
        r1 = p.add_run("█" * llenas)
        r1.font.size = Pt(10)
        r1.font.name = "Consolas"
        r1.font.color.rgb = RGBColor.from_string(VEREDICTO)
        r2 = p.add_run("░" * (10 - llenas))
        r2.font.size = Pt(10)
        r2.font.name = "Consolas"
        r2.font.color.rgb = RGBColor.from_string(GRIS_CLARO)
        _texto(c2, str(valor) + " %", size=9.5, bold=True, color=PETROLEO,
               align=WD_ALIGN_PARAGRAPH.RIGHT)
    doc.add_paragraph().paragraph_format.space_after = Pt(0)


def _contraargumentos(memoria):
    posturas = list((memoria.get("posturas") or {}).items())
    encontrados = []
    marcas = ("pero", "sin embargo", "no obstante", "riesgo", "problema",
              "límite", "limite", "crítica", "critica", "objec", "debilidad")
    for _, valor in posturas:
        contenido = _texto_postura(valor)
        for oracion in re.split(r"(?<=[.!?])\s+", contenido):
            if any(m in _normalizar(oracion) for m in marcas):
                recorte = _recorte(oracion, 220)
                if recorte and recorte not in encontrados:
                    encontrados.append(recorte)
            if len(encontrados) >= 3:
                break
        if len(encontrados) >= 3:
            break
    reserva = [
        "¿Qué evidencia verificable sostiene la conclusión central y qué la refutaría?",
        "¿Qué costo o efecto no previsto podría invertir la recomendación en el caso concreto?",
        "¿Cuál es el supuesto más frágil del dictamen y qué dato lo confirmaría o descartaría?",
    ]
    for pregunta in reserva:
        if len(encontrados) >= 3:
            break
        encontrados.append(pregunta)
    return encontrados[:3]


def generar_desde_memoria(memoria=None, ruta_salida=None, abrir=False):
    """Genera el dossier ejecutivo estructurado con partes, silogismos y Toulmin."""
    memoria = memoria or cargar()
    if not memoria.get("rondas"):
        raise ValueError("No hay rondas de debate para documentar.")
    os.makedirs(CARPETA_DEBATES, exist_ok=True)
    tema = memoria.get("tema") or "Análisis del Debate"
    if ruta_salida is None:
        ruta_salida = os.path.join(CARPETA_DEBATES, "Analisis_Debate_" + _slug(tema) + "_" + datetime.now().strftime("%Y%m%d_%H%M") + ".docx")

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.top_margin = sec.bottom_margin = Cm(1.6)
    sec.left_margin = sec.right_margin = Cm(1.8)
    doc.styles["Normal"].font.name, doc.styles["Normal"].font.size = "Calibri", Pt(10.5)

    hero = doc.add_table(rows=1, cols=1)
    _sin_bordes(hero)
    c_hero = hero.cell(0, 0)
    _sombra(c_hero, HERO)
    _margenes(c_hero, 280, 260, 260, 260)
    _texto(c_hero, "DOSSIER EJECUTIVO DE DEBATE · ANÁLISIS LÓGICO Y TOULMIN", size=8.5, bold=True, color=CIAN, space_after=6)
    _texto(c_hero, _recorte(tema, 140), size=20, bold=True, color=BLANCO, space_after=6)
    _texto(c_hero, "Identificación de partes, síntesis ejecutiva, silogismos formales, modelo de Toulmin y veredicto.", size=10, color="CBD5E1", space_after=0)

    partes = memoria.get("partes") or []
    posturas = list((memoria.get("posturas") or {}).items())
    while len(posturas) < 2:
        posturas.append(("Postura " + str(len(posturas) + 1), "Sin intervención registrada."))

    _titulo_seccion(doc, "1. Resumen ejecutivo", INDIGO)
    b_res = _bloque(doc, SINTESIS_FONDO, INDIGO, "Síntesis del debate", INDIGO)
    resumen_txt = memoria.get("resumen") or _sintesis_ejecutiva(memoria)
    for par in _parrafos(resumen_txt, 4):
        _texto(b_res, par, size=10, color=HERO, space_after=5)

    _titulo_seccion(doc, "2. Identificación de partes y posturas", HERO)
    tablero = doc.add_table(rows=2, cols=2)
    _sin_bordes(tablero)
    for i, (titulo, color, fondo) in enumerate((("PARTE A · TESIS", PETROLEO, PETROLEO_FONDO), ("PARTE B · ANTÍTESIS", TERRACOTA, TERRACOTA_FONDO))):
        nom = partes[i].get("nombre") if i < len(partes) else posturas[i][0]
        c_top = tablero.cell(0, i)
        _sombra(c_top, color)
        _margenes(c_top, 120, 120, 160, 160)
        _texto(c_top, f"{titulo} · {str(nom).upper()}", size=8.5, bold=True, color=BLANCO, space_after=0)
        c_body = tablero.cell(1, i)
        _sombra(c_body, fondo)
        _margenes(c_body, 150, 150, 160, 160)
        cuerpo = _texto_postura(posturas[i][1])
        for bq in _parrafos(cuerpo, 6):
            _texto(c_body, bq, size=9.5, color=HERO, space_after=4)
    _ancho_columna(tablero, 0, 8.7)
    _ancho_columna(tablero, 1, 8.7)

    if len(partes) >= 2:
        _titulo_seccion(doc, "3. Silogismos formales por parte", PETROLEO)
        t_sil = doc.add_table(rows=1, cols=3)
        _sin_bordes(t_sil)
        for idx, h in enumerate(("ELEMENTO LÓGICO", partes[0].get("nombre", "Parte A").upper(), partes[1].get("nombre", "Parte B").upper())):
            c = t_sil.rows[0].cells[idx]
            _sombra(c, HERO)
            _margenes(c, 90, 90, 120, 120)
            _texto(c, h, size=8, bold=True, color=BLANCO, space_after=0)
        for campo, etq in (("premisa_mayor", "Premisa Mayor"), ("premisa_menor", "Premisa Menor"), ("conclusion", "Conclusión (∴)")):
            fila = t_sil.add_row()
            _no_partir(fila)
            for idx, val in enumerate((etq, (partes[0].get("silogismo") or {}).get(campo, "—"), (partes[1].get("silogismo") or {}).get(campo, "—"))):
                c = fila.cells[idx]
                _sombra(c, SINTESIS_FONDO if idx == 0 else (PETROLEO_FONDO if idx == 1 else TERRACOTA_FONDO))
                _margenes(c, 90, 90, 120, 120)
                _texto(c, str(val), size=9, bold=(idx == 0), color=HERO, space_after=0)
        _ancho_columna(t_sil, 0, 3.6)
        _ancho_columna(t_sil, 1, 6.9)
        _ancho_columna(t_sil, 2, 6.9)

        _titulo_seccion(doc, "4. Cuadro comparativo de Toulmin", INDIGO)
        t_tou = doc.add_table(rows=1, cols=3)
        _sin_bordes(t_tou)
        for idx, h in enumerate(("COMPONENTE TOULMIN", partes[0].get("nombre", "Parte A").upper(), partes[1].get("nombre", "Parte B").upper())):
            c = t_tou.rows[0].cells[idx]
            _sombra(c, INDIGO)
            _margenes(c, 90, 90, 120, 120)
            _texto(c, h, size=8, bold=True, color=BLANCO, space_after=0)
        campos_t = (("afirmacion", "Afirmación (Claim)"), ("datos", "Datos / Evidencia"), ("garantia", "Garantía (Warrant)"), ("respaldo", "Respaldo (Backing)"), ("calificador", "Calificador Modal"), ("reserva", "Reserva / Excepción"))
        for campo, etq in campos_t:
            fila = t_tou.add_row()
            _no_partir(fila)
            for idx, val in enumerate((etq, (partes[0].get("toulmin") or {}).get(campo, "—"), (partes[1].get("toulmin") or {}).get(campo, "—"))):
                c = fila.cells[idx]
                _sombra(c, SINTESIS_FONDO if idx == 0 else BLANCO)
                _margenes(c, 80, 80, 120, 120)
                _texto(c, str(val), size=8.8, bold=(idx == 0), color=HERO, space_after=0)
        _ancho_columna(t_tou, 0, 3.8)
        _ancho_columna(t_tou, 1, 6.8)
        _ancho_columna(t_tou, 2, 6.8)

    _titulo_seccion(doc, "5. Choques argumentativos y puntos de tensión", ALERTA)
    b_ch = _bloque(doc, ALERTA_FONDO, ALERTA, "Contradicciones y puntos críticos", ALERTA)
    for ch in (memoria.get("choques") or ["No se detectaron choques explícitos."]):
        _texto(b_ch, "•  " + str(ch), size=9.5, color="7F1D1D", space_after=4)

    _titulo_seccion(doc, "6. Solidez argumental y veredicto", VEREDICTO)
    _barras_solidez(doc, posturas)
    b_ver = _bloque(doc, VEREDICTO_FONDO, VEREDICTO, "Dictamen razonado", "047857")
    for par in _parrafos(memoria.get("dictamen", ""), 5):
        _texto(b_ver, par, size=9.8, color=HERO, space_after=5)
    contras = memoria.get("contraargumentos") or _contraargumentos(memoria)
    _texto(b_ver, "Preguntas críticas y contraargumentos de control", size=9, bold=True, color="047857", space_after=4)
    for idx, ca in enumerate(contras[:3], 1):
        _texto(b_ver, f"{idx}.  {ca}", size=9.2, color=HERO, space_after=3)

    pie = doc.add_paragraph()
    pie.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pie.paragraph_format.space_before = Pt(12)
    r = pie.add_run("GEMMA OS · Dossier Ejecutivo de Debate")
    r.font.size, r.font.color.rgb = Pt(7.5), RGBColor.from_string("94A3B8")

    doc.save(ruta_salida)
    if abrir:
        _abrir(ruta_salida)
    return ruta_salida
