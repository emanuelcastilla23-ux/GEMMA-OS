import plataforma
import json, os, re, shutil, sys, unicodedata
import subprocess_compat as subprocess
from datetime import date

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt

import documentos
import persistencia_json

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_JSON = os.path.join(BASE, "radicados.json")
RUTA_PERFIL = os.path.join(BASE, "perfil_abogado.json")
RUTA_PLANTILLA = os.path.join(BASE, "plantilla_usb.docx")
CARPETA_DESCARGAS = os.path.expanduser("~/Documentos/Asistente/Descargas_Rama")
CARPETA_MEMORIALES = os.path.expanduser("~/Documentos/Asistente/Memoriales")

ORDINALES = [
    "PRIMERO", "SEGUNDO", "TERCERO", "CUARTO", "QUINTO", "SEXTO",
    "SÉPTIMO", "OCTAVO", "NOVENO", "DÉCIMO", "UNDÉCIMO", "DUODÉCIMO"
]

def _ordinal(idx):
    return ORDINALES[idx] if idx < len(ORDINALES) else f"NUMERAL {idx + 1}"

def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()

def _slug(txt):
    s = re.sub(r"[^a-zA-Z0-9._-]+", "_", _norm(txt)).strip("_")
    return s[:70] or "escrito_usb"

def _limpiar_texto_ia(txt):
    t = (txt or "").strip()
    t = re.sub(r"(?im)^.*respuesta\s+al\s+usuario\s*:?\s*", "", t)
    t = re.sub(r"\[[^\]]*completar[^\]]*\]", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()

def limpiar_consulta(texto):
    t = (texto or "").strip()
    t = re.sub(r"(?im)^.*respuesta\s+al\s+usuario\s*:?\s*", "", t)
    t = re.sub(r"(?im)^(usuario|prompt|instruccion|instrucción)\s*:?\s*", "", t)
    t = re.sub(
        r"^(?:por\s+favor\s+)?(?:redacta|elabora|genera|haz|crea|prepara|escribe)(?:me)?\s+(?:un|una)?\s*"
        r"(?:memorial|demanda|solicitud|escrito|acuerdo|recurso|contestacion|contestación)\s*(?:de\s+)?",
        "", t, flags=re.I
    ).strip()
    return t

def cargar_perfil():
    defecto = {
        "nombre": "[NOMBRE SIN REGISTRAR]",
        "cedula": "[CÉDULA SIN REGISTRAR]",
        "direccion": "Consultorio Jurídico y Centro de Conciliación de la Universidad de San Buenaventura de Cartagena (Sede Centro, Calle de la Chichería No. 38-43 / Campus Ternera Diagonal 33 A # 31 L-177, Cartagena – Bolívar)",
        "correo": "consultoriojuridico@usbctg.edu.co",
    }
    if not os.path.exists(RUTA_PERFIL):
        persistencia_json.escribir_json_atomico(
            RUTA_PERFIL,
            defecto,
            usar_lock=True,
            indent=2,
            ensure_ascii=False,
        )
        return defecto
    datos, ok = persistencia_json.leer_json_seguro(
        RUTA_PERFIL,
        dict,
        tipo_esperado=dict,
        respaldar_corrupto=True,
    )
    if ok:
        for k in ("nombre", "cedula", "direccion", "correo"):
            if datos.get(k):
                defecto[k] = datos[k]
    return defecto


def _reglas_juridicas():
    try:
        import reglas_permanentes
        return reglas_permanentes.como_texto("juridico")
    except Exception:
        return ""

def seleccionar_proceso(consulta):
    if not os.path.exists(RUTA_JSON):
        return None
    datos_rad, _ = persistencia_json.leer_json_seguro(
        RUTA_JSON, dict, tipo_esperado=dict, respaldar_corrupto=False
    )
    procesos = datos_rad.get("procesos", [])
    t = _norm(consulta)
    m_rad = re.search(r"(\d{23})", re.sub(r"[\s-]+", "", consulta or ""))
    if m_rad:
        p = next((x for x in procesos if str(x.get("radicado", "")).strip() == m_rad.group(1)), None)
        if p:
            return p
    mejor, pts_max = None, 0
    for p in procesos:
        nom = _norm(p.get("nombre", ""))
        tokens = [w for w in nom.split() if len(w) >= 3]
        pts = sum(2 for w in tokens if w in t) + (5 if nom and nom in t else 0)
        if pts > pts_max:
            pts_max, mejor = pts, p
    return mejor

def extraer_partes_consulta(consulta):
    dte, ddo = "", ""
    m_dte = re.search(r"(?:demandantes?|accionantes?)\s*[:=-]\s*([^\n.;]+)", consulta, re.I)
    if m_dte:
        dte = m_dte.group(1).strip().upper()
    m_ddo = re.search(r"(?:demandad[oa]s?|accionad[oa]s?|contra)\s*[:=-]?\s*([A-ZÁÉÍÓÚÑa-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑa-záéíóúñ]+){0,4}?)(?=\s*(?:por|sobre|en|con|,|;|\.|$))", consulta, re.I)
    if m_ddo:
        ddo = m_ddo.group(1).strip().upper()
    if not dte:
        pat_nombre = r"([A-ZÁÉÍÓÚÑa-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑa-záéíóúñ]+){0,4}?)(?=\s*(?:contra|por|sobre|en|con|,|;|\.|$))"
        bloqueados = ("JUZGADO", "FAMILIA", "CARTAGENA", "IMPULSO", "PROCESAL", "EXPEDIENTE", "MEMORIAL", "DEMANDA", "SUBSANACION", "SUBSANACIÓN", "TUTELA", "ACCION", "ACCIÓN", "REPOSICION", "APELACION")
        for pref in (r"\b(?:para|en\s+favor\s+de|a\s+nombre\s+de)\s+", r"\bde\s+"):
            for m_para in re.finditer(pref + pat_nombre, consulta, re.I):
                cand = m_para.group(1).strip().upper()
                if not any(w in cand for w in bloqueados):
                    dte = cand
                    break
            if dte:
                break
    return dte, ddo

def enriquecer_desde_pdfs(proc):
    info = {
        "demandante": (proc.get("nombre", "") if proc else "").upper(),
        "demandado": "",
        "ultima_actuacion": "",
        "fecha_ultima": "",
    }
    if not proc:
        return info

    pubs = (proc.get("historial_portal") or []) + (proc.get("novedades") or [])
    pubs_ord = sorted(pubs, key=lambda x: x.get("fecha_iso", ""), reverse=True)
    if pubs_ord:
        info["ultima_actuacion"] = pubs_ord[0].get("titulo", "")
        info["fecha_ultima"] = pubs_ord[0].get("fecha_iso", "")

    if not os.path.isdir(CARPETA_DESCARGAS):
        return info

    tiene_pdftotext = bool(shutil.which("pdftotext"))
    prefijo = _slug(proc.get("nombre", "")).split("_")[0]
    for fn in sorted(os.listdir(CARPETA_DESCARGAS), reverse=True):
        if not fn.endswith(".pdf") or (prefijo and prefijo not in fn.lower()):
            continue
        ruta = os.path.join(CARPETA_DESCARGAS, fn)
        txt = ""
        if tiene_pdftotext:
            try:
                txt = subprocess.check_output(["pdftotext", "-layout", ruta, "-"], timeout=15, text=True, errors="ignore", **subprocess.kwargs_subproceso_oculto())
            except Exception:
                txt = ""
        if not txt.strip():
            try:
                import fitz
                with fitz.open(ruta) as doc:
                    txt = "\n".join(page.get_text("text") for page in doc)
            except Exception:
                continue
        if not txt.strip():
            continue
        m_dte = re.search(r"DEMANDANTE\s*:\s*([^\n]+)", txt, re.I)
        if m_dte and len(m_dte.group(1).strip()) > 4:
            nom_dte = re.sub(r"\s*C\.?C\.?.*$", "", m_dte.group(1), flags=re.I)
            info["demandante"] = re.sub(r"\s+", " ", nom_dte).strip().upper()
        m_ddo = re.search(r"DEMANDAD[OA]\s*:\s*([^\n]+)", txt, re.I)
        if m_ddo and len(m_ddo.group(1).strip()) > 3:
            nom_ddo = re.sub(r"\s*C\.?C\.?.*$", "", m_ddo.group(1), flags=re.I)
            info["demandado"] = re.sub(r"\s+", " ", nom_ddo).strip().upper()
        if info["demandado"]:
            break
    return info

def detectar_tipo_escrito(consulta):
    t = _norm(consulta)
    if "tutela" in t:
        return "tutela", "ACCIÓN DE TUTELA (ARTÍCULO 86 CONSTITUCIÓN POLÍTICA / DECRETO 2591 DE 1991)", True
    if "desistimiento" in t:
        return "desistimiento", "MEMORIAL DE DESISTIMIENTO (ARTÍCULO 314 CGP)", False
    if "cesacion" in t or "mutuo acuerdo" in t or "divorcio" in t:
        return "cesacion", "DEMANDA DE CESACIÓN DE EFECTOS CIVILES EN MATRIMONIO RELIGIOSO POR MUTUO ACUERDO", True
    if "contestacion" in t:
        return "contestacion", "MEMORIAL DE CONTESTACIÓN DE DEMANDA", False
    if "demanda" in t:
        return "demanda", "DEMANDA JUDICIAL", True
    if "sustitucion" in t or "sustituir" in t:
        return "sustitucion", "MEMORIAL DE SUSTITUCIÓN DE PODER", False
    if "aportando poder" in t or "aporta poder" in t or "personeria" in t:
        return "poder", "MEMORIAL APORTANDO PODER Y SOLICITUD DE RECONOCIMIENTO DE PERSONERÍA", False
    if "renuncia" in t:
        return "renuncia", "MEMORIAL DE RENUNCIA A PODER", False
    if "expediente" in t or "link" in t or "enlace" in t or "acceso" in t:
        return "expediente", "SOLICITUD DE ACCESO AL EXPEDIENTE DIGITAL", False
    if "requer" in t or "oficio" in t or "apremio" in t or "sancion" in t:
        return "requerimiento", "SOLICITUD DE REQUERIMIENTO Y REITERACIÓN DE OFICIO", False
    if "subsan" in t:
        return "subsanacion", "MEMORIAL DE SUBSANACIÓN DE DEMANDA", False
    if "apelacion" in t:
        return "apelacion", "RECURSO DE APELACIÓN", False
    if "reposicion" in t:
        return "reposicion", "RECURSO DE REPOSICIÓN", False
    if "nulidad" in t:
        return "nulidad", "SOLICITUD DE NULIDAD PROCESAL", False
    if "medida cautelar" in t or "embargo" in t:
        return "cautelar", "SOLICITUD DE MEDIDAS CAUTELARES", False
    if "liquidacion" in t:
        return "liquidacion", "MEMORIAL DE LIQUIDACIÓN", False
    if "impulso" in t or "celeridad" in t or "pronto despacho" in t:
        return "impulso", "SOLICITUD DE IMPULSO PROCESAL", False
    return "general", "MEMORIAL DE SOLICITUD DENTRO DEL PROCESO", False

def extraer_detalles_usuario(consulta_limpia, proc):
    """Detecta si el usuario dictó hechos, causales, fechas o argumentos específicos."""
    residual = consulta_limpia
    residual = re.sub(r"\b\d{23}\b", "", residual)
    if proc and proc.get("nombre"):
        for tok in proc["nombre"].split():
            if len(tok) >= 3:
                residual = re.sub(r"\b" + re.escape(tok) + r"\b", "", residual, flags=re.I)

    # Quitar encabezado corto del tipo de trámite al inicio
    residual = re.sub(
        r"^(?:impulso\s+procesal|subsanaci[oó]n(?:\s+de\s+demanda)?|recurso\s+de\s+reposici[oó]n|"
        r"recurso\s+de\s+apelaci[oó]n|contestaci[oó]n(?:\s+de\s+demanda)?|sustituci[oó]n\s+de\s+poder|"
        r"acceso\s+al\s+expediente(?:\s+digital)?|requerimiento|cesaci[oó]n\s+de\s+efectos\s+civiles|"
        r"divorcio\s+por\s+mutuo\s+acuerdo|demanda(?:\s+de\s+[a-záéíóúñ]+)?)\s*(?:para|de|en\s+el\s+caso\s+de|del\s+proceso\s+de)?\s*",
        "", residual, flags=re.I
    ).strip(" ,.;:-")

    palabras = [w for w in residual.split() if len(w) >= 2]
    disparadores = (
        "porque", "ya que", "toda vez", "indicando", "aclarando", "explicando",
        "hechos", "motivos", "causales", "pretensiones", "argumentos", "donde",
        "se aporte", "se aporta", "se corrige", "se aclara", "nacio", "nació",
        "casaron", "fecha", "direccion", "dirección", "cuantia", "cuantía", "valor"
    )
    t_res = _norm(residual)
    if len(palabras) >= 5 or any(d in t_res for d in disparadores):
        return residual
    return ""

def formatear_detalles_fallback(detalles):
    partes = [p.strip(" .;-") for p in re.split(r"(?:\n+|;\s+|\.\s+(?=[A-ZÁÉÍÓÚÑ0-9]))", detalles) if len(p.strip()) > 6]
    if not partes:
        partes = [detalles.strip()]
    resultado = []
    for idx, p in enumerate(partes):
        p_cap = p[0].upper() + p[1:] if len(p) > 1 else p.upper()
        if not p_cap.endswith("."):
            p_cap += "."
        resultado.append(f"{_ordinal(idx)}: {p_cap}")
    return resultado

def redactar_con_ia(tipo, asunto_base, es_demanda, consulta_limpia, detalles, meta, perfil, despacho, radicado):
    """Usa el motor activo únicamente para redactar el contenido jurídico en JSON (sin tocar archivos)."""
    try:
        sys.path.insert(0, BASE)
        import motor
    except Exception:
        return None

    contexto_sistema = (
        _reglas_juridicas() +
        "Eres un abogado litigante experto en Derecho Procesal Colombiano (CGP Ley 1564 de 2012, Ley 2213 de 2022 y Ley 2113 de 2021) "
        "adscrito al Consultorio Jurídico de la Universidad de San Buenaventura Cartagena.\n"
        "REGLAS ESTRICTAS:\n"
        "1. PROHIBIDO usar herramientas para crear, modificar o guardar archivos en el disco (.docx, .md, .txt, etc.).\n"
        "2. Responde ÚNICAMENTE con un objeto JSON válido, sin explicaciones ni saludos fuera del JSON.\n"
        "3. Redacta en tercera o primera persona formal forense colombiana, transformando los datos del usuario en párrafos jurídicos completos y bien sustentados.\n"
        "4. Nunca uses corchetes tipo [completar...] ni la frase 'Respuesta al usuario'.\n"
        "5. No inventes actuaciones, fechas, mora, silencio ni decisiones pendientes. Si el usuario no confirmó "
        "qué está pendiente, solicita verificar el estado del expediente y formula la petición de modo condicional.\n"
        "Estructura JSON exacta:\n"
        "{\n"
        '  "asunto": "TÍTULO FORMAL DEL ESCRITO EN MAYÚSCULAS",\n'
        '  "intro": "Párrafo inicial de comparecencia e identificación del objeto del memorial (no incluyas Señor Juez ni firma final)",\n'
        '  "peticiones": ["PRIMERO: ...", "SEGUNDO: ..."],\n'
        '  "hechos": ["PRIMERO: ...", "SEGUNDO: ..."],\n'
        '  "fundamentos": ["Norma y artículo: explicación jurídica aplicada al caso..."],\n'
        '  "pruebas": ["Documento o prueba pertinente si aplica"]\n'
        "}"
    )

    ctx_integral = ""
    try:
        import aprendizaje_autonomo
        ctx_integral = aprendizaje_autonomo.contexto_integral(consulta_limpia, modo="memorial", limite_chars=1200)
    except Exception:
        pass

    prompt_usuario = (
        (ctx_integral if ctx_integral else "")
        + f"Tipo de escrito: {asunto_base} ({'Demanda' if es_demanda else 'Memorial'})\n"
        + f"Despacho: {despacho}\n"
        + f"Radicado: {radicado or 'Por reparto'}\n"
        + f"Demandante(s): {meta.get('demandante')}\n"
        + f"Demandado(s): {meta.get('demandado') or 'No especificado'}\n"
        + f"Última actuación en portal: {meta.get('ultima_actuacion') or 'N/A'} ({meta.get('fecha_ultima') or 'N/A'})\n"
        + f"Apoderado: {perfil['nombre']}, C.C. {perfil['cedula']}, estudiante activo del Consultorio Jurídico de la Universidad de San Buenaventura Cartagena (Ley 2113 de 2021).\n"
        + f"Solicitud completa del usuario: {consulta_limpia}\n"
        + f"Hechos, causales o detalles específicos dictados: {detalles}\n"
        + "Devuelve únicamente el JSON."
    )

    try:
        r = motor.ejecutar(prompt_usuario, [], contexto_sistema)
        salida = (getattr(r, "stdout", "") or "").strip()
        m_json = re.search(r"\{[\s\S]*\}", salida)
        if not m_json:
            return None
        data = json.loads(m_json.group(0))
        if not isinstance(data, dict):
            return None

        def _limpiar_lista(items, numerar=False):
            if not isinstance(items, list):
                return []
            limpios = []
            for idx, it in enumerate(items):
                txt = _limpiar_texto_ia(str(it))
                if not txt:
                    continue
                if numerar:
                    txt = re.sub(r"^(?:PRIMERO|SEGUNDO|TERCERO|CUARTO|QUINTO|SEXTO|SÉPTIMO|OCTAVO|NOVENO|DÉCIMO|UNDÉCIMO|DUODÉCIMO|\d+)[\s.:-]+", "", txt, flags=re.I).strip()
                    txt = f"{_ordinal(idx)}: {txt}"
                limpios.append(txt)
            return limpios

        asunto_ia = _limpiar_texto_ia(data.get("asunto", "")).upper() or asunto_base
        intro_ia = _limpiar_texto_ia(data.get("intro", ""))
        peticiones = _limpiar_lista(data.get("peticiones"), numerar=True)
        hechos = _limpiar_lista(data.get("hechos"), numerar=True)
        fundamentos = _limpiar_lista(data.get("fundamentos"), numerar=False)
        pruebas = _limpiar_lista(data.get("pruebas"), numerar=False)

        if not peticiones and not hechos:
            return None

        secciones = []
        tit_pet = "PRETENSIONES" if es_demanda else "PETICIONES"
        if peticiones:
            secciones.append((tit_pet, peticiones))
        if hechos:
            secciones.append(("HECHOS", hechos))
        if fundamentos:
            secciones.append(("III. FUNDAMENTOS DE DERECHO", fundamentos))
        if pruebas:
            secciones.append(("IV. PRUEBAS Y ANEXOS", pruebas))

        return asunto_ia, intro_ia, secciones
    except Exception:
        return None

def construir_estructura(tipo, es_demanda, consulta_limpia, detalles, meta, perfil, despacho, radicado, asunto_base=""):
    # 1. Si el usuario dictó hechos, causales o argumentos concretos, intentar redacción dinámica con IA
    if detalles:
        res_ia = redactar_con_ia(tipo, asunto_base, es_demanda, consulta_limpia, detalles, meta, perfil, despacho, radicado)
        if res_ia:
            asunto_ia, intro_ia, secciones_ia = res_ia
            if intro_ia and secciones_ia:
                return asunto_ia, intro_ia, secciones_ia

    # 2. Plantillas jurídicas base (con inserción automática de detalles si la IA no estuvo disponible)
    dte = meta.get("demandante") or "LA PARTE DEMANDANTE"
    ddo = meta.get("demandado") or ""
    ref_act = ""
    if meta.get("ultima_actuacion") and meta.get("fecha_ultima"):
        ref_act = f" (actuación «{meta['ultima_actuacion']}» publicada el {meta['fecha_ultima']})"

    base_ident = (
        f"{perfil['nombre']}, mayor de edad, domiciliado y residente en la ciudad de Cartagena, "
        f"identificado con la Cédula de Ciudadanía No. {perfil['cedula']}, estudiante activo de último año de la Facultad de Derecho "
        f"y miembro adscrito al Consultorio Jurídico de la Universidad de San Buenaventura (Sede Cartagena), "
        f"actuando bajo el amparo de la Ley 2113 de 2021; en mi calidad de apoderado especial y judicial de {dte}, "
    )

    hechos_dictados = formatear_detalles_fallback(detalles) if detalles else []
    secciones = []

    if tipo == "cesacion":
        intro = (
            base_ident
            + "me dirijo respetuosamente ante su Despacho para instaurar DEMANDA DE CESACIÓN DE EFECTOS CIVILES EN MATRIMONIO RELIGIOSO POR MUTUO ACUERDO, "
            + "con el fin de que se decrete la terminación del vínculo matrimonial civil que une a los cónyuges, de conformidad con la causal 9ª del artículo 154 del Código Civil Colombiano (modificado por la Ley 25 de 1992)."
        )
        hechos_base = hechos_dictados or [
            "PRIMERO: Los poderdantes contrajeron matrimonio religioso debidamente inscrito en el Registro Civil de Matrimonio, surtiendo plenos efectos civiles en el territorio nacional.",
            "SEGUNDO: El último domicilio común conyugal estuvo ubicado en la ciudad de Cartagena de Indias – Bolívar.",
            "TERCERO: De manera libre, consciente, espontánea y exenta de todo vicio del consentimiento, los cónyuges han decidido cesar su vida en común por mutuo acuerdo.",
            "CUARTO: Con el propósito de formalizar la cesación y regular de común acuerdo los efectos personales y patrimoniales, suscribieron el respectivo Acuerdo de Cesación de Efectos Civiles de Matrimonio Religioso por Mutuo Acuerdo.",
        ]
        secciones = [
            ("PRETENSIONES", [
                "PRIMERO: DECRETAR la CESACIÓN DE EFECTOS CIVILES EN MATRIMONIO RELIGIOSO POR MUTUO ACUERDO contraído por los cónyuges, con fundamento en la causal 9ª del artículo 154 del Código Civil.",
                "SEGUNDO: APROBAR en todas sus partes el Acuerdo de Cesación de Efectos Civiles en Matrimonio Religioso por Mutuo Acuerdo debidamente suscrito por los cónyuges, el cual regula íntegramente sus relaciones personales y patrimoniales.",
                "TERCERO: DECLARAR disuelta y en estado de liquidación la sociedad conyugal formada con ocasión del matrimonio, conforme a lo estipulado en el acuerdo adjunto.",
                "CUARTO: ORDENAR la inscripción de la sentencia en el Registro Civil de Matrimonio y en los Registros Civiles de Nacimiento de cada uno de los cónyuges, librando los oficios correspondientes en los términos del artículo 388 del Código General del Proceso.",
                "QUINTO: DICTAR sentencia de plano de conformidad con el inciso final del artículo 388 del Código General del Proceso.",
            ]),
            ("HECHOS", hechos_base),
            ("III. FUNDAMENTOS DE DERECHO", [
                "Artículo 42 de la Constitución Política: Consagra la facultad del legislador civil para regular el divorcio y la cesación de efectos civiles de los matrimonios religiosos.",
                "Artículo 154 Numeral 9 del Código Civil: Causal de divorcio basada en el consentimiento de ambos cónyuges manifestado ante el juez competente.",
                "Código General del Proceso (Ley 1564 de 2012): Artículos 82, 83, 84, 388 numeral 2 (sentencia de plano) y 577 numeral 10 (trámite de jurisdicción voluntaria por mutuo acuerdo).",
                "Ley 2113 de 2021 (Funcionamiento de Consultorios Jurídicos): Artículo 9 numeral 5 y Parágrafo 1, que facultan la representación judicial de estudiantes adscritos al Consultorio Jurídico.",
            ]),
            ("IV. PRUEBAS Y ANEXOS", [
                "Copia auténtica del Registro Civil de Matrimonio y Registros Civiles de Nacimiento de los cónyuges.",
                "Poder Especial debidamente suscrito por los cónyuges y aceptado por el suscrito apoderado.",
                "Acuerdo de Cesación de Efectos Civiles en Matrimonio Religioso por Mutuo Acuerdo suscrito por las partes.",
                "Certificación y Autorización de Representación Judicial expedida por la Dirección del Consultorio Jurídico de la Universidad de San Buenaventura (Sede Cartagena), conforme al artículo 9 de la Ley 2113 de 2021.",
            ]),
        ]
    elif tipo == "subsanacion":
        intro = (
            base_ident
            + f"encontrándome dentro del término legal de cinco (5) días hábiles establecido en el artículo 90 del Código General del Proceso{ref_act}, me dirijo respetuosamente ante su Despacho con el propósito de presentar MEMORIAL DE SUBSANACIÓN DE DEMANDA."
        )
        hechos_sub = hechos_dictados or [
            f"PRIMERO: Mediante auto inadmisorio{ref_act}, el Despacho señaló los requisitos formales objeto de subsanación.",
            "SEGUNDO: Se procede a integrar y precisar los requisitos formales exigidos por los artículos 82 y 84 del Código General del Proceso.",
        ]
        secciones = [
            ("PETICIONES", [
                "PRIMERO: TENER por subsanada en tiempo y forma la demanda de la referencia conforme a lo exigido en el auto inadmisorio.",
                "SEGUNDO: ADMITIR la demanda y ordenar el trámite procesal correspondiente.",
            ]),
            ("HECHOS Y CORRECCIONES", hechos_sub),
            ("III. FUNDAMENTOS DE DERECHO", [
                "Código General del Proceso: Artículos 82, 84 y 90; Ley 2213 de 2022; y Ley 2113 de 2021 artículo 9.",
            ]),
        ]
    elif tipo == "reposicion":
        intro = (
            base_ident
            + f"encontrándome dentro del término de ejecutoria previsto en el artículo 318 del Código General del Proceso{ref_act}, me dirijo respetuosamente ante su Despacho con el propósito de interponer RECURSO DE REPOSICIÓN."
        )
        secciones = [
            ("PETICIONES", [
                "PRIMERO: REPONER la providencia recurrida por las razones jurídicas expuestas en el presente escrito.",
                "SEGUNDO: DISPONER en su lugar lo que en derecho corresponda para garantizar el debido proceso.",
            ]),
            ("MOTIVOS DE INCONFORMIDAD", hechos_dictados or [
                f"PRIMERO: Mediante providencia{ref_act}, el Despacho adoptó decisión que afecta los intereses procesales de la parte representada.",
                "SEGUNDO: Conforme a las normas procesales aplicables y las piezas obrantes en el expediente, resulta procedente revocar la determinación recurrida.",
            ]),
            ("III. FUNDAMENTOS DE DERECHO", [
                "Código General del Proceso: Artículos 318 y 319; Constitución Política artículo 29; y Ley 2113 de 2021 artículo 9.",
            ]),
        ]
    elif tipo == "expediente":
        intro = (
            base_ident
            + "me dirijo respetuosamente ante su Despacho con el propósito de solicitar el enlace actualizado de acceso al EXPEDIENTE DIGITAL completo del proceso de la referencia."
        )
        secciones = [
            ("PETICIONES", [
                "PRIMERO: REMITIR o habilitar el enlace de acceso al expediente electrónico íntegro del proceso de la referencia al correo institucional consultoriojuridico@usbctg.edu.co.",
                "SEGUNDO: AUTORIZAR la visualización de la totalidad de los cuadernos y actuaciones incorporadas al plenario.",
            ]),
            ("HECHOS", hechos_dictados or [
                "PRIMERO: En ejercicio del derecho de defensa, contradicción y publicidad de las actuaciones judiciales, resulta indispensable consultar las piezas procesales digitales del expediente.",
                "SEGUNDO: A la fecha no se cuenta con enlace vigente que permita verificar la totalidad de las providencias y constancias secretariales.",
            ]),
            ("III. FUNDAMENTOS DE DERECHO", [
                "Ley 2213 de 2022: Artículos 2 y 3; Acuerdo PCSJA20-11567 del Consejo Superior de la Judicatura; y artículo 123 del Código General del Proceso.",
            ]),
        ]
    elif tipo == "requerimiento":
        intro = (
            base_ident
            + f"me dirijo respetuosamente ante su Despacho dentro del proceso de la referencia{ref_act}, con el propósito de solicitar se requiera nuevamente y de manera perentoria al destinatario de la orden judicial impartida."
        )
        secciones = [
            ("PETICIONES", [
                "PRIMERO: REQUERIR nuevamente a la entidad o destinatario oficiado para que, dentro del término improrrogable que fije su Despacho, allegue respuesta completa y de fondo a lo ordenado.",
                "SEGUNDO: PREVENIR al requerido sobre la imposición de las sanciones correccionales previstas en el artículo 44 numeral 3 del Código General del Proceso en caso de persistir en el incumplimiento.",
            ]),
            ("HECHOS", hechos_dictados or [
                f"PRIMERO: Dentro del presente asunto{ref_act}, su Despacho impartió orden judicial indispensable para el avance del proceso.",
                "SEGUNDO: Vencido el plazo otorgado, la entidad requerida no ha acreditado cumplimiento cabal de lo dispuesto por el Juzgado.",
            ]),
            ("III. FUNDAMENTOS DE DERECHO", [
                "Código General del Proceso: Artículo 44 numeral 3 y artículo 42 numeral 1; y Ley 2113 de 2021 artículo 9.",
            ]),
        ]
    elif tipo == "sustitucion":
        m_sust = re.search(r"(?:a\s+favor\s+de|a)\s+([A-ZÁÉÍÓÚÑa-záéíóúñ ]{5,60})", consulta_limpia, re.I)
        sustituto = m_sust.group(1).strip().upper() if m_sust else "EL ESTUDIANTE ADSCRITO DESIGNADO"
        intro = (
            base_ident
            + f"me dirijo respetuosamente ante su Despacho con el propósito de manifestar que SUSTITUYO el poder a mí conferido dentro del proceso de la referencia a favor de {sustituto}, miembro activo adscrito al Consultorio Jurídico de la Universidad de San Buenaventura (Sede Cartagena), con las mismas facultades originalmente otorgadas."
        )
        secciones = [
            ("PETICIONES", [
                "PRIMERO: ACEPTAR la presente sustitución de poder presentada dentro del expediente de la referencia.",
                f"SEGUNDO: RECONOCER personería jurídica para actuar a {sustituto} en representación de {dte}, en los mismos términos y con las mismas facultades del mandato inicial.",
            ]),
            ("III. FUNDAMENTOS DE DERECHO", [
                "Código General del Proceso: Artículo 75; y Ley 2113 de 2021 artículo 9.",
            ]),
        ]
    elif tipo == "poder":
        intro = (
            base_ident
            + "me dirijo respetuosamente ante su Despacho con el propósito de aportar poder especial para actuar dentro del presente proceso."
        )
        secciones = [
            ("PETICIONES", [
                f"PRIMERO: INCORPORAR al expediente el poder especial conferido por {dte}.",
                f"SEGUNDO: RECONOCER personería jurídica al suscrito para actuar como apoderado judicial de {dte} en los términos del mandato otorgado.",
            ]),
            ("III. FUNDAMENTOS DE DERECHO", [
                "Código General del Proceso: Artículos 74 y 75; Ley 2213 de 2022 artículo 5; y Ley 2113 de 2021 artículo 9.",
            ]),
        ]
    elif tipo == "impulso":
        intro = (
            base_ident
            + f"me dirijo respetuosamente ante su Despacho dentro del proceso de la referencia{ref_act}, con el propósito de solicitar se imparta IMPULSO PROCESAL al expediente."
        )
        hechos_imp = hechos_dictados or [
            f"PRIMERO: Ante su honorable Despacho cursa el proceso de la referencia promovido por {dte}" + (f" contra {ddo}" if ddo else "") + ".",
            "SEGUNDO: La parte solicita que se verifique el estado actual del expediente y, si a ello hubiere lugar, se adopte la determinación necesaria para la continuación del trámite.",
            "TERCERO: La presente solicitud se formula para procurar la continuidad procesal, sin afirmar una actuación pendiente que no haya sido confirmada.",
        ]
        secciones = [
            ("PETICIONES", [
                "PRIMERO: VERIFICAR el estado actual del expediente y, de advertirse una actuación pendiente, impartir el impulso procesal correspondiente para continuar con el curso normal de la instancia.",
                "SEGUNDO: NOTIFICAR la decisión adoptada a través de los canales digitales registrados en el proceso, de conformidad con la Ley 2213 de 2022.",
            ]),
            ("HECHOS", hechos_imp),
            ("III. FUNDAMENTOS DE DERECHO", [
                "Constitución Política de Colombia: Artículos 29 y 229.",
                "Código General del Proceso (Ley 1564 de 2012): Artículos 8 y 42 numeral 1.",
                "Ley 2113 de 2021: Artículo 9 sobre representación judicial a través de Consultorio Jurídico.",
            ]),
        ]
    elif tipo == "tutela":
        intro = (
            base_ident
            + "me dirijo respetuosamente ante su Despacho para instaurar ACCIÓN DE TUTELA en los términos del artículo 86 de la Constitución Política y el Decreto 2591 de 1991, con el fin de obtener la protección inmediata de los derechos fundamentales vulnerados o amenazados."
        )
        secciones = [
            ("PRETENSIONES", [
                f"PRIMERO: TUTELAR los derechos fundamentales invocados en favor de {dte}.",
                "SEGUNDO: ORDENAR a la entidad o particular accionado ejecutar dentro de las cuarenta y ocho (48) horas siguientes las acciones necesarias para cesar la vulneración.",
            ]),
            ("HECHOS", hechos_dictados or [
                f"PRIMERO: La parte accionante ({dte}) ha sufrido vulneración o amenaza actual e inminente de sus derechos fundamentales por acción u omisión de la accionada.",
                "SEGUNDO: Bajo la gravedad de juramento manifiesto no haber interpuesto otra acción de tutela por los mismos hechos y derechos (Art. 37 Decreto 2591 de 1991).",
            ]),
            ("III. FUNDAMENTOS DE DERECHO", [
                "Constitución Política artículo 86; Decreto 2591 de 1991 artículos 1, 5, 14 y 37; y Ley 2113 de 2021 artículo 9.",
            ]),
        ]
    elif tipo == "desistimiento":
        intro = (
            base_ident
            + f"me dirijo respetuosamente ante su Despacho dentro del proceso de la referencia{ref_act}, con el fin de presentar DESISTIMIENTO expreso conforme al artículo 314 del Código General del Proceso."
        )
        secciones = [
            ("PETICIONES", [
                "PRIMERO: ACEPTAR el desistimiento formulado por la parte actora en los términos de los artículos 314 y 316 del Código General del Proceso.",
                "SEGUNDO: DISPONER la terminación y archivo del expediente sin condena en costas, si a ello hubiere lugar.",
            ]),
            ("HECHOS", hechos_dictados or [
                f"PRIMERO: En el proceso promovido por {dte}, la parte interesada ha decidido desistir de la solicitud o pretensiones formuladas.",
            ]),
            ("III. FUNDAMENTOS DE DERECHO", [
                "Código General del Proceso: Artículos 314, 315 y 316; y Ley 2113 de 2021 artículo 9.",
            ]),
        ]
    else:
        intro = (
            base_ident
            + f"me dirijo respetuosamente ante su Despacho dentro del proceso de la referencia{ref_act}, con el propósito de formular solicitud procesal en representación de mi poderdante."
        )
        secciones = [
            ("PETICIONES", [
                "PRIMERO: ACCEDER favorablemente a la solicitud formulada en representación de la parte demandante.",
                "SEGUNDO: ORDENAR el trámite procesal correspondiente y notificar la decisión por los canales digitales acreditados.",
            ]),
            ("HECHOS", hechos_dictados or [
                f"PRIMERO: Dentro del proceso de la referencia adelantado en favor de {dte}, resulta necesario elevar la presente solicitud procesal.",
            ]),
            ("III. FUNDAMENTOS DE DERECHO", [
                "Constitución Política artículo 29; Código General del Proceso artículos 8, 11 y 42; y Ley 2113 de 2021 artículo 9.",
            ]),
        ]

    return None, intro, secciones

def crear_docx_usb(ruta_salida, despacho, radicado, asunto, meta, perfil, intro, secciones):
    texto_validacion = "\n".join([
        "UNIVERSIDAD DE SAN BUENAVENTURA — SECCIONAL CARTAGENA",
        "CONSULTORIO JURÍDICO Y CENTRO DE CONCILIACIÓN",
        "SEÑOR(A)", despacho, "REFERENCIA: " + asunto,
        ("RADICADO: " + str(radicado)) if radicado else "JUEZ DE REPARTO",
        "DEMANDANTE(S): " + str(meta.get("demandante", "")),
        "DEMANDADO(S): " + str(meta.get("demandado", "")), intro,
        "\n".join(titulo + "\n" + "\n".join(items) for titulo, items in secciones),
        "NOTIFICACIONES",
        f"SEDE: {perfil.get('direccion', '')}",
        f"Correo electrónico institucional: {perfil.get('correo', '')}",
        "FIRMA DEL APODERADO", str(perfil.get("nombre", "")),
        "C.C. " + str(perfil.get("cedula", "")),
        "Estudiante adscrito al Consultorio Jurídico USB Cartagena",
    ])
    validacion = documentos.validar_protocolo_usb(texto_validacion, perfil)
    if not validacion["ok"]:
        raise ValueError("Protocolo USB incompleto: " + "; ".join(validacion["faltantes"]))
    os.makedirs(os.path.dirname(ruta_salida), exist_ok=True)
    usa_plantilla = os.path.exists(RUTA_PLANTILLA)
    doc = Document(RUTA_PLANTILLA) if usa_plantilla else Document()

    if not usa_plantilla:
        for sec in doc.sections:
            sec.top_margin = Cm(3.2)
            sec.bottom_margin = Cm(2.8)
            sec.left_margin = Cm(2.8)
            sec.right_margin = Cm(2.5)

    def agregar_p(texto, negrita=False, align=WD_ALIGN_PARAGRAPH.JUSTIFY, espacio_despues=6, espaciado=1.15):
        p = doc.add_paragraph()
        p.alignment = align
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(espacio_despues)
        p.paragraph_format.line_spacing = espaciado
        run = p.add_run(texto)
        run.bold = negrita
        run.font.name = "Arial"
        run.font.size = Pt(11)
        return p

    def agregar_etiqueta_valor(etiqueta, valor, espacio_despues=2):
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(espacio_despues)
        p.paragraph_format.line_spacing = 1.15
        r1 = p.add_run(etiqueta + " ")
        r1.bold = True
        r1.font.name = "Arial"
        r1.font.size = Pt(11)
        r2 = p.add_run(valor)
        r2.bold = False
        r2.font.name = "Arial"
        r2.font.size = Pt(11)
        return p

    agregar_p("UNIVERSIDAD DE SAN BUENAVENTURA — SECCIONAL CARTAGENA", negrita=True, align=WD_ALIGN_PARAGRAPH.CENTER, espacio_despues=0)
    agregar_p("CONSULTORIO JURÍDICO Y CENTRO DE CONCILIACIÓN", negrita=True, align=WD_ALIGN_PARAGRAPH.CENTER, espacio_despues=0)
    agregar_p("SEÑOR(A)", negrita=True, align=WD_ALIGN_PARAGRAPH.LEFT, espacio_despues=0)
    agregar_p(despacho, negrita=True, align=WD_ALIGN_PARAGRAPH.LEFT, espacio_despues=0)
    agregar_p("E.            S.             D.", negrita=True, align=WD_ALIGN_PARAGRAPH.LEFT, espacio_despues=10)

    agregar_etiqueta_valor("REFERENCIA:", asunto)
    if radicado:
        agregar_etiqueta_valor("RADICADO:", str(radicado))
    agregar_etiqueta_valor("DEMANDANTE(S):", meta["demandante"])
    if meta.get("demandado"):
        agregar_etiqueta_valor("DEMANDADO(S):", meta["demandado"])
    agregar_etiqueta_valor(
        "APODERADO:",
        f"{perfil['nombre']} (Estudiante adscrito al Consultorio Jurídico de la Universidad de San Buenaventura)",
        espacio_despues=12,
    )

    agregar_p(intro, espacio_despues=10)

    for titulo_sec, items in secciones:
        agregar_p(titulo_sec, negrita=True, align=WD_ALIGN_PARAGRAPH.LEFT, espacio_despues=4)
        for it in items:
            agregar_p(it, espacio_despues=6)

    agregar_p("NOTIFICACIONES", negrita=True, align=WD_ALIGN_PARAGRAPH.LEFT, espacio_despues=4)
    agregar_p(
        f"SEDE / Dirección física: {perfil['direccion']} Correo electrónico institucional: {perfil['correo']}",
        align=WD_ALIGN_PARAGRAPH.LEFT, espacio_despues=4
    )
    agregar_p(
        f"Poderdante {meta['demandante']}: En la dirección física y correo electrónico informados en el expediente.",
        align=WD_ALIGN_PARAGRAPH.LEFT, espacio_despues=14
    )

    agregar_p("Cordialmente — FIRMA DEL APODERADO:", align=WD_ALIGN_PARAGRAPH.LEFT, espacio_despues=34)
    agregar_p("_____________________________________", align=WD_ALIGN_PARAGRAPH.LEFT, espacio_despues=0)
    agregar_p(perfil["nombre"], negrita=True, align=WD_ALIGN_PARAGRAPH.LEFT, espacio_despues=0)
    agregar_p(f"C.C {perfil['cedula']}", negrita=True, align=WD_ALIGN_PARAGRAPH.LEFT, espacio_despues=0)
    agregar_p("(Estudiante adscrito al CJCC de la UNIVERSIDAD DE SAN BUENAVENTURA)", align=WD_ALIGN_PARAGRAPH.LEFT, espacio_despues=0)

    doc.save(ruta_salida)
    return usa_plantilla

def ejecutar_solicitud(consulta):
    consulta_limpia = limpiar_consulta(consulta)
    reglas_juridicas = _reglas_juridicas()
    perfil = cargar_perfil()
    proc = seleccionar_proceso(consulta_limpia)
    tipo, asunto, es_demanda = detectar_tipo_escrito(consulta_limpia)
    detalles = extraer_detalles_usuario(consulta_limpia, proc)

    if tipo == "sustitucion" and not re.search(
        r"\b(?:a\s+favor\s+de|sustituy(?:o|e)\s+(?:el\s+)?poder\s+a)\s+[A-ZÁÉÍÓÚÑa-záéíóúñ ]{5,60}",
        consulta_limpia, re.I,
    ):
        return {
            "ok": False,
            "mensaje": "Indícame el nombre completo de la persona a cuyo favor se sustituirá el poder.",
        }

    if proc:
        meta = enriquecer_desde_pdfs(proc)
        despacho = (proc.get("despacho") or "").upper()
        radicado = proc.get("radicado", "")
        slug_base = _slug(proc.get("nombre", tipo))
        faltantes = []
        if not proc.get("nombre"):
            faltantes.append("nombre de la parte registrada")
        if not radicado:
            faltantes.append("radicado")
        if not despacho:
            faltantes.append("despacho judicial")
        if faltantes:
            return {
                "ok": False,
                "mensaje": "En el expediente identificado faltan " + ", ".join(faltantes)
                + ". Indícame únicamente esos datos antes de generar el documento.",
            }
    else:
        if not es_demanda:
            return {
                "ok": False,
                "mensaje": "Indica el nombre del cliente registrado en radicados.json o el radicado de 23 dígitos para precargar el juzgado.",
            }
        dte, ddo = extraer_partes_consulta(consulta_limpia)
        if not dte or not ddo:
            faltan = []
            if not dte:
                faltan.append("nombre de la parte demandante o accionante")
            if not ddo:
                faltan.append("nombre de la parte demandada o accionada")
            return {
                "ok": False,
                "mensaje": "Antes de generar la demanda necesito " + " y ".join(faltan)
                + ". Indica también los hechos principales que sustenten la solicitud.",
            }
        meta = {
            "demandante": dte or ("PARTE ACCIONANTE" if tipo == "tutela" else "PARTE DEMANDANTE"),
            "demandado": ddo,
            "ultima_actuacion": "",
            "fecha_ultima": "",
        }
        despacho = (
            "JUEZ CONSTITUCIONAL DE TUTELA DE CARTAGENA – BOLÍVAR (REPARTO)"
            if tipo == "tutela"
            else "JUEZ DE FAMILIA DEL CIRCUITO DE CARTAGENA – BOLÍVAR (REPARTO)"
        )
        radicado = ""
        slug_base = _slug(dte or tipo)

    asunto_din, intro, secciones = construir_estructura(
        tipo, es_demanda, consulta_limpia, detalles, meta, perfil, despacho, radicado, asunto_base=asunto
    )
    if asunto_din:
        asunto = asunto_din

    nombre_doc = f"{slug_base}_{tipo}_{date.today().isoformat()}.docx"
    ruta_docx = os.path.join(CARPETA_MEMORIALES, nombre_doc)
    try:
        con_membrete = crear_docx_usb(ruta_docx, despacho, radicado, asunto, meta, perfil, intro, secciones)
    except ValueError as exc:
        return {
            "ok": False,
            "mensaje": "No generé el DOCX porque la validación del protocolo USB encontró datos pendientes.\n"
            + str(exc).replace("Protocolo USB incompleto: ", "Falta: "),
        }
    except PermissionError:
        from datetime import datetime as _dt
        nombre_doc = f"{slug_base}_{tipo}_{date.today().isoformat()}_{_dt.now().strftime('%H%M%S')}.docx"
        ruta_docx = os.path.join(CARPETA_MEMORIALES, nombre_doc)
        try:
            con_membrete = crear_docx_usb(ruta_docx, despacho, radicado, asunto, meta, perfil, intro, secciones)
        except ValueError as exc:
            return {"ok": False, "mensaje": "No generé el DOCX; falta completar el protocolo USB.\n" + str(exc)}

    try:
        import bitacora_consultorio
        bitacora_consultorio.registrar_evento(
            modulo="Litigio / Memoriales",
            accion=asunto,
            detalle=f"Despacho: {despacho}",
            cliente=meta.get("demandante", ""),
            radicado=radicado,
            archivo=ruta_docx,
        )
    except Exception:
        pass

    return {
        "ok": True,
        "plantilla_universitaria_aplicada": con_membrete,
        "redaccion_personalizada": bool(detalles),
        "asunto": asunto,
        "despacho": despacho,
        "radicado": radicado,
        "firmante": f"{perfil['nombre']} - C.C {perfil['cedula']}",
        "archivo_docx": ruta_docx,
    }

def es_solicitud_memorial_o_impulso(texto):
    t = _norm(texto)
    inicio = t.lstrip("¿¡ ")
    if any(k in t for k in ("conciliacion", "conciliación")) and not any(
        k in t for k in ("memorial", "impulso procesal", "demanda judicial", "recurso")
    ):
        return False
    if not t or any(k in t for k in (
        "audita", "auditar", "auditoria", "revisa el memorial", "revisar memorial",
        "revisa la demanda", "revisa la tutela", "chequea el memorial",
        "verifica requisitos", "publicaciones procesales", "computo de terminos",
        "control de terminos", "como van los procesos", "no hagas memorial",
        "no quiero memorial", "no redactes", "no generes", "sin redactar",
    )):
        return False
    if re.match(
        r"^(?:que es|que significa|que debo|que necesito|como\b|explicame|"
        r"explica|cuentame|dime como|cual\b|cuales\b|por que|cuando\b|"
        r"donde\b|para que)\b",
        inicio,
    ):
        return False
    accion = re.search(
        r"\b(?:redact\w*|elabor\w*|gener\w*|haz\w*|hacer|cre\w*|prepar\w*|"
        r"escrib\w*|formul\w*)\b",
        t,
    )
    objeto = any(k in t for k in (
        "memorial", "impulso", "demanda", "tutela", "desistimiento", "solicitud",
        "escrito", "oficio", "requerimiento", "sustitucion", "poder", "subsanacion",
        "reposicion", "apelacion", "contestacion", "nulidad", "acuerdo",
        "expediente digital", "medida cautelar", "liquidacion", "cesacion",
    ))
    return bool(accion and objeto)


def interceptar_chat(texto):
    if not es_solicitud_memorial_o_impulso(texto):
        return None
    res = ejecutar_solicitud(texto)
    if not res.get("ok"):
        return res.get("mensaje", "Indica el nombre del cliente o el radicado de 23 dígitos para generar el memorial.")
    ruta = res["archivo_docx"]
    if not os.path.isfile(ruta) or os.path.getsize(ruta) == 0:
        return "No abrí ningún archivo porque no se confirmó un DOCX válido en disco."
    try:
        plataforma.abrir(ruta)
    except Exception:
        pass
    modo = "con redacción personalizada de hechos y argumentos" if res.get("redaccion_personalizada") else "con plantilla jurídica estándar"
    datos = [
        f"Listo. Generé el documento oficial ({modo}) con el membrete del Consultorio Jurídico de la Universidad de San Buenaventura Cartagena:",
        f"- Archivo: {ruta}",
        f"- Asunto: {res['asunto']}",
        f"- Despacho: {res['despacho']}",
    ]
    if res.get("radicado"):
        datos.append(f"- Radicado: {res['radicado']}")
    datos.append(f"- Firmante: {res['firmante']}")
    return "\n".join(datos)

if __name__ == "__main__":
    q = " ".join(sys.argv[1:]).strip() or "impulso procesal para ejemplo demandante"
    print(json.dumps(ejecutar_solicitud(q), ensure_ascii=False, indent=2))
