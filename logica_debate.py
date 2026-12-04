"""Motor de argumentación deductiva formal para el modo Debate.

Normaliza tesis, posturas y dictámenes a esquemas silogísticos o de cálculo
proposicional, y garantiza que la salida visible use texto plano con
conectores Unicode (→, ¬, ∴), sin LaTeX ni Markdown.
"""

import re
import unicodedata

ESQUEMAS = (
    "MODUS PONENS",
    "MODUS TOLLENS",
    "SILOGISMO CATEGÓRICO",
    "SILOGISMO HIPOTÉTICO",
    "SILOGISMO DISYUNTIVO",
    "REDUCTIO AD ABSURDUM",
)

ETIQUETAS = {
    "MODUS PONENS": ("Condicional", "Afirmación del antecedente"),
    "MODUS TOLLENS": ("Condicional", "Negación del consecuente"),
    "SILOGISMO CATEGÓRICO": (
        "Premisa Mayor — regla o universal",
        "Premisa Menor — caso o subsunción",
    ),
    "SILOGISMO HIPOTÉTICO": ("Condicional 1", "Condicional 2"),
    "SILOGISMO DISYUNTIVO": ("Disyunción", "Negación de una alternativa"),
    "REDUCTIO AD ABSURDUM": ("Supuesto", "Derivación de contradicción"),
}

_SINONIMOS = (
    ("MODUS PONENS", ("modus ponens", "ponens", "afirmacion del antecedente")),
    ("MODUS TOLLENS", ("modus tollens", "tollens", "negacion del consecuente")),
    ("SILOGISMO CATEGÓRICO", ("silogismo categorico", "categorico", "premisa mayor")),
    ("SILOGISMO HIPOTÉTICO", ("silogismo hipotetico", "hipotetico")),
    ("SILOGISMO DISYUNTIVO", ("silogismo disyuntivo", "disyuntivo")),
    ("REDUCTIO AD ABSURDUM", ("reductio", "reduccion al absurdo", "absurdo")),
)

_FALACIAS = (
    "afirmación del consecuente",
    "negación del antecedente",
    "término medio no distribuido",
    "petición de principio",
    "generalización apresurada",
    "falso dilema",
    "hombre de paja",
    "ad hominem",
)


def _normalizar(texto):
    t = unicodedata.normalize("NFD", str(texto or "").casefold())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", t).strip()


def limpiar_formato(texto):
    """Deja texto plano apto para la burbuja Qt: sin LaTeX, Markdown ni $."""
    t = str(texto or "")
    t = t.replace("$$", "").replace("$", "")
    reemplazos = {
        r"\rightarrow": "→", r"\to": "→", r"\Rightarrow": "→",
        r"\implies": "→", r"\leftarrow": "←", r"\leftrightarrow": "↔",
        r"\neg": "¬", r"\lnot": "¬", r"\therefore": "∴",
        r"\land": "∧", r"\lor": "∨", r"\forall": "∀", r"\exists": "∃",
        r"\equiv": "≡",
    }
    for viejo, nuevo in reemplazos.items():
        t = t.replace(viejo, nuevo)
    t = re.sub(r"\\[a-zA-Z]+", "", t)
    t = t.replace("->", "→").replace("=>", "→")
    t = re.sub(r"(?<=\s)~(?=\s)", "¬", t)
    t = t.replace("/\\", "∧").replace("\\/", "∨")
    t = t.replace("**", "").replace("__", "").replace("`", "")
    t = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def _limpiar_linea(texto):
    t = re.sub(r"^\s*(?:[-*•>#]+|\d+[.)])\s*", "", str(texto or ""))
    return re.sub(r"\s+", " ", t).strip(" \t\r\n,;")


def _recorte(texto, limite=1200):
    t = _limpiar_linea(texto)
    if len(t) <= limite:
        return t
    corte = t[:limite]
    if " " in corte:
        corte = corte.rsplit(" ", 1)[0]
    return corte + "…"


def normalizar_esquema(nombre):
    n = _normalizar(nombre)
    for esquema, claves in _SINONIMOS:
        if any(clave in n for clave in claves):
            return esquema
    return ""


def detectar_esquema(texto):
    t = _normalizar(texto)
    if "modus tollens" in t or "negacion del consecuente" in t:
        return "MODUS TOLLENS"
    if "modus ponens" in t or "afirmacion del antecedente" in t:
        return "MODUS PONENS"
    if "silogismo disyuntivo" in t or (" o " in t and re.search(r"\bno\b", t)):
        return "SILOGISMO DISYUNTIVO"
    if "reductio" in t or "reduccion al absurdo" in t or "contradiccion" in t:
        return "REDUCTIO AD ABSURDUM"
    if "silogismo hipotetico" in t or (len(re.findall(r"\bsi\b", t)) >= 2 and "entonces" in t):
        return "SILOGISMO HIPOTÉTICO"
    if re.search(r"\b(?:todo|todos|ningun|ninguna|ningún)\b", t) or "silogismo categorico" in t:
        return "SILOGISMO CATEGÓRICO"
    if re.search(r"\bsi\b.+\bentonces\b", t):
        return "MODUS PONENS"
    return "MODUS PONENS"


def _bloques_candidatos(texto):
    t = limpiar_formato(texto)
    indices = [m.start() for m in re.finditer(
        r"\bP1\s*(?:\([^)]*\))?\s*[:\-–]", t, re.I
    )]
    bloques = []
    for i, inicio in enumerate(indices):
        fin = indices[i + 1] if i + 1 < len(indices) else len(t)
        bloque = t[inicio:fin]
        bloque = re.split(
            r"\n\s*(?:FUNDAMENTACI[OÓ]N|AUDITOR[IÍ]A|VALIDEZ\s+FORMAL|SOLIDEZ\s+MATERIAL)\b",
            bloque, maxsplit=1, flags=re.I,
        )[0]
        bloques.append(bloque)
    return bloques


def _parse_bloque(bloque):
    esquema = ""
    m = re.search(
        r"\[\s*(MODUS PONENS|MODUS TOLLENS|SILOGISMO [A-ZÁÉÍÓÚÑ ]+|REDUCTIO AD ABSURDUM)\s*\]",
        bloque, re.I,
    )
    if m:
        esquema = normalizar_esquema(m.group(1))
    m1 = re.search(
        r"P1\s*(?:\([^)]*\))?\s*[:\-–]\s*(.*?)"
        r"(?=\s*P2\s*(?:\([^)]*\))?\s*[:\-–]|\s*(?:∴|Conclusi[oó]n|Resoluci[oó]n)|$)",
        bloque, re.I | re.S,
    )
    m2 = re.search(
        r"P2\s*(?:\([^)]*\))?\s*[:\-–]\s*(.*?)"
        r"(?=\s*(?:∴|Conclusi[oó]n|Resoluci[oó]n)|$)",
        bloque, re.I | re.S,
    )
    mc = re.search(
        r"(?:∴|Conclusi[oó]n|Resoluci[oó]n)\s*[:\-–]?\s*(.*)",
        bloque, re.I | re.S,
    )
    return {
        "esquema": esquema,
        "p1": _limpiar_linea(m1.group(1)) if m1 else "",
        "p2": _limpiar_linea(m2.group(1)) if m2 else "",
        "conclusion": _limpiar_linea(mc.group(1)) if mc else "",
    }


def extraer_campos(texto):
    """Extrae el último bloque formal presente en el texto."""
    bloques = _bloques_candidatos(texto)
    for bloque in reversed(bloques):
        campos = _parse_bloque(bloque)
        if campos["p1"] or campos["p2"] or campos["conclusion"]:
            return campos
    return {"esquema": "", "p1": "", "p2": "", "conclusion": ""}


def tiene_estructura(texto):
    return bool(re.search(
        r"\bP1\s*(?:\([^)]*\))?\s*[:\-–].*\bP2\s*(?:\([^)]*\))?\s*[:\-–].*(?:∴|Conclusi[oó]n|Resoluci[oó]n)",
        limpiar_formato(texto), re.I | re.S,
    ))


def _oraciones(texto):
    t = limpiar_formato(texto)
    t = re.sub(r"\[[^\]]+\]", " ", t)
    t = re.sub(
        r"^\s*(?:P1|P2|∴|Conclusi[oó]n|Resoluci[oó]n)\s*[:\-–]?",
        " ", t, flags=re.M,
    )
    partes = re.split(r"(?<=[.!?;])\s+|\n+", t)
    salida = []
    for parte in partes:
        limpia = _limpiar_linea(parte)
        if len(limpia) > 3:
            salida.append(limpia)
    return salida


def _desde_conector(texto):
    m = re.search(r"\b(porque|puesto que|ya que|dado que|debido a que)\b", texto, re.I)
    if not m:
        return "", ""
    conclusion = texto[:m.start()].strip(" ,.;:")
    premisa = texto[m.end():].strip(" ,.;:")
    if conclusion and premisa:
        return premisa, conclusion
    return "", ""


def _desde_condicional(texto):
    m = re.search(
        r"\bsi\s+(.+?)\s*(?:,|\bentonces\b)\s*(.+?)(?:[.;]|$)",
        texto, re.I | re.S,
    )
    if not m:
        return "", "", ""
    antecedente = _limpiar_linea(m.group(1))
    consecuente = _limpiar_linea(m.group(2))
    p1 = "Si " + antecedente + ", entonces " + consecuente + "."
    t = _normalizar(texto)
    if re.search(r"\bno\s+se\s+verifica\b|\bno\s+es\s+el\s+caso\b|\bno\s+" + re.escape(_normalizar(consecuente)[:40]), t):
        p2 = "No se verifica " + consecuente + "."
        conclusion = "Por lo tanto, no se verifica " + antecedente + "."
        return "MODUS TOLLENS", p1, p2 + "|" + conclusion
    p2 = "Se verifica " + antecedente + "."
    conclusion = "Por lo tanto, " + consecuente + "."
    return "MODUS PONENS", p1, p2 + "|" + conclusion


def _desde_categorico(texto):
    m = re.search(
        r"\b(todo|todos|ning[uú]n|ninguna)\s+(.+?)\s+(es|son)\s+(.+?)(?:[.;]|$)",
        texto, re.I,
    )
    if not m:
        return "", "", ""
    cuantificador = m.group(1).lower()
    sujeto = _limpiar_linea(m.group(2))
    verbo = m.group(3).lower()
    predicado = _limpiar_linea(m.group(4))
    p1 = cuantificador.capitalize() + " " + sujeto + " " + verbo + " " + predicado + "."
    p2 = "El caso concreto pertenece a " + sujeto + "."
    if cuantificador.startswith("ning"):
        conclusion = "Por lo tanto, el caso concreto no es " + predicado + "."
    else:
        conclusion = "Por lo tanto, el caso concreto es " + predicado + "."
    return "SILOGISMO CATEGÓRICO", p1, p2 + "|" + conclusion


def _desde_disyuntivo(texto):
    m = re.search(r"\b(.+?)\s+o\s+(.+?)(?:[.;]|$)", texto, re.I)
    if not m:
        return "", "", ""
    a = _limpiar_linea(m.group(1))
    b = _limpiar_linea(m.group(2))
    p1 = a + " o " + b + "."
    p2 = "No se verifica " + a + "."
    conclusion = "Por lo tanto, se verifica " + b + "."
    return "SILOGISMO DISYUNTIVO", p1, p2 + "|" + conclusion


def _desde_absurdo(texto):
    t = _normalizar(texto)
    if not any(k in t for k in ("absurdo", "contradiccion", "reductio")):
        return "", "", ""
    p1 = "Supongamos la tesis contraria."
    p2 = "De ese supuesto se deriva una contradicción (Q y ¬Q)."
    conclusion = "Por lo tanto, se rechaza el supuesto contrario."
    return "REDUCTIO AD ABSURDUM", p1, p2 + "|" + conclusion


def _partir(paquete):
    if "|" in paquete:
        p2, conclusion = paquete.split("|", 1)
        return p2, conclusion
    return paquete, ""


def estructurar_argumento(texto, esquema=None, rol=None):
    """Convierte un texto en un bloque deductivo con campos estables."""
    original = limpiar_formato(texto)
    campos = extraer_campos(original)
    regla = normalizar_esquema(esquema) or normalizar_esquema(campos.get("esquema")) or detectar_esquema(original)
    p1 = campos.get("p1", "")
    p2 = campos.get("p2", "")
    conclusion = campos.get("conclusion", "")

    if not (p1 and p2 and conclusion):
        base = original
        premisa, concl = _desde_conector(base)
        if premisa and concl:
            regla = "MODUS PONENS"
            p1 = premisa
            p2 = "Se acepta el caso o la situación descrita."
            conclusion = concl
        else:
            detectado, candidato_p1, paquete = _desde_condicional(base)
            if not candidato_p1:
                detectado, candidato_p1, paquete = _desde_categorico(base)
            if not candidato_p1:
                detectado, candidato_p1, paquete = _desde_disyuntivo(base)
            if not candidato_p1:
                detectado, candidato_p1, paquete = _desde_absurdo(base)
            if candidato_p1:
                regla = detectado or regla
                p1 = p1 or candidato_p1
                p2_c, concl_c = _partir(paquete)
                p2 = p2 or p2_c
                conclusion = conclusion or concl_c

    if not (p1 and p2 and conclusion):
        oraciones = _oraciones(original)
        if not oraciones:
            oraciones = ["Se plantea la tesis en debate."]
        if original.strip().endswith("?"):
            p1 = p1 or ("Se plantea la cuestión: " + _recorte(original, 300))
            p2 = p2 or "Se acepta el marco de discusión y la carga de argumentar."
            conclusion = conclusion or "Por lo tanto, la cuestión debe resolverse con razones."
        elif len(oraciones) >= 2:
            p1 = p1 or oraciones[0]
            p2 = p2 or oraciones[1]
            conclusion = conclusion or (oraciones[-1] if len(oraciones) > 2 else "Por lo tanto, se sostiene la tesis.")
        else:
            p1 = p1 or oraciones[0]
            p2 = p2 or "Se acepta el caso planteado."
            conclusion = conclusion or "Por lo tanto, se sostiene la tesis."

    return {
        "regla_inferencia": regla,
        "premisa_1": _recorte(p1),
        "premisa_2": _recorte(p2),
        "conclusion": _recorte(conclusion),
        "rol": str(rol or ""),
    }


def formatear_bloque(estructura, etiqueta_conclusion="Conclusión"):
    regla = estructura.get("regla_inferencia") or "MODUS PONENS"
    l1, l2 = ETIQUETAS.get(regla, ("Premisa 1", "Premisa 2"))
    return (
        "[" + regla + "]\n"
        "P1: (" + l1 + ") " + str(estructura.get("premisa_1") or "") + "\n"
        "P2: (" + l2 + ") " + str(estructura.get("premisa_2") or "") + "\n"
        "∴ " + etiqueta_conclusion + ": " + str(estructura.get("conclusion") or "")
    )


def _campo_auditoria(texto, nombres):
    for nombre in nombres:
        m = re.search(
            rf"{nombre}\s*[:\-–]\s*(.+?)"
            r"(?=\n\s*(?:Validez|Solidez|RESOLUCI[OÓ]N|FUNDAMENTACI[OÓ]N|AUDITOR[IÍ]A)|$)",
            texto, re.I | re.S,
        )
        if m:
            return _recorte(m.group(1).strip(), 800)
    return ""


def detectar_falacias(texto):
    t = _normalizar(texto)
    return [f for f in _FALACIAS if _normalizar(f) in t]


def estructurar_dictamen(texto, base=None):
    """Devuelve la auditoría del juez y su resolución deductiva."""
    limpio = limpiar_formato(texto)
    validez = _campo_auditoria(limpio, ("Validez\\s+Formal", "Validez"))
    solidez = _campo_auditoria(limpio, ("Solidez\\s+Material", "Solidez"))
    resolucion = estructurar_argumento(limpio, rol="juez")

    if not validez:
        validez = "La conclusión se sigue de las premisas según el esquema declarado."
    if not solidez:
        solidez = "Las premisas requieren prueba fáctica o normativa; el juez no la detalló."
    if not resolucion.get("premisa_1") or not resolucion.get("premisa_2"):
        base = base or {}
        resolucion = {
            "regla_inferencia": base.get("regla_inferencia") or "MODUS PONENS",
            "premisa_1": "Validez formal: " + validez,
            "premisa_2": "Solidez material: " + solidez,
            "conclusion": "Se acoge la postura que supera ambas pruebas.",
            "rol": "juez",
        }

    return {
        "validez_formal": validez,
        "solidez_material": solidez,
        "resolucion": resolucion,
        "falacias": detectar_falacias(limpio),
    }


def formatear_dictamen(auditoria):
    resolucion = auditoria.get("resolucion") or {}
    bloque = formatear_bloque(resolucion, etiqueta_conclusion="Resolución")
    return (
        "AUDITORÍA DEL JUEZ LÓGICO-DIALÉCTICO\n\n"
        "Validez formal: " + str(auditoria.get("validez_formal") or "") + "\n"
        "Solidez material: " + str(auditoria.get("solidez_material") or "") + "\n\n"
        "RESOLUCIÓN DEDUCTIVA\n" + bloque
    )


def extraer_refutacion(texto):
    """Recupera la refutación material o impugnación formal si el motor la indicó."""
    t = limpiar_formato(texto)
    m = re.search(
        r"(REFUTACI[OÓ]N\s+MATERIAL|IMPUGNACI[OÓ]N\s+FORMAL)\s*[:\-–]\s*(.+?)"
        r"(?=\n\s*(?:\[|P1|P2|∴|Conclusi[oó]n)|$)",
        t, re.I | re.S,
    )
    if m:
        return (m.group(1).upper() + ": " + _recorte(m.group(2), 600)).strip()
    return ""


def formatear_debate(base, posiciones, auditoria):
    """Salida completa para el HUD: base, posturas y dictamen formal."""
    partes = [
        "ARGUMENTO BASE NORMALIZADO",
        formatear_bloque(base),
        "",
        "POSTURAS",
    ]
    for i, postura in enumerate(posiciones, 1):
        partes.append(str(i) + ". " + str(postura.get("motor") or "Motor")
                      + " · " + str(postura.get("rol") or "POSTURA"))
        partes.append(str(postura.get("texto") or ""))
        if postura.get("refutacion"):
            partes.append(str(postura["refutacion"]))
        partes.append("")
    partes.append(formatear_dictamen(auditoria))
    return "\n".join(partes).strip()
