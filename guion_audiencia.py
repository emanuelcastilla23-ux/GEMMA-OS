import plataforma
import json, os, re, sys, unicodedata
import subprocess_compat as subprocess
from datetime import date

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt

import documentos

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_JSON = os.path.join(BASE, "radicados.json")
RUTA_PERFIL = os.path.join(BASE, "perfil_abogado.json")
RUTA_PLANTILLA = os.path.join(BASE, "plantilla_usb.docx")
CARPETA_AUDIENCIAS = os.path.expanduser("~/Documentos/Asistente/Audiencias")

def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()

def _slug(txt):
    s = re.sub(r"[^a-zA-Z0-9._-]+", "_", _norm(txt)).strip("_")
    return s[:60] or "audiencia_usb"

def _cargar_perfil():
    defecto = {
        "nombre": "[NOMBRE SIN REGISTRAR]",
        "cedula": "[CÉDULA SIN REGISTRAR]",
        "direccion": "Calle Real de Ternera Diagonal 33 A # 31 L-177 Cartagena - Bolívar",
        "correo": "consultoriojuridico@usbctg.edu.co",
    }
    try:
        if os.path.exists(RUTA_PERFIL):
            datos = json.load(open(RUTA_PERFIL, encoding="utf-8"))
            for k in ("nombre", "cedula", "direccion", "correo"):
                if datos.get(k):
                    defecto[k] = datos[k]
    except Exception:
        pass
    return defecto


def _reglas_permanentes():
    try:
        import reglas_permanentes
        return reglas_permanentes.como_texto("juridico")
    except Exception:
        return ""

def _buscar_proceso(texto):
    if not os.path.exists(RUTA_JSON):
        return None
    try:
        procesos = json.load(open(RUTA_JSON, encoding="utf-8")).get("procesos", [])
    except Exception:
        return None

    t = _norm(texto)
    m_rad = re.search(r"\b(\d{23})\b", re.sub(r"[\s-]+", "", texto))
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
    return mejor if pts_max >= 4 else None

def _extraer_partes_texto(texto):
    dte, ddo = "", ""
    m_dte = re.search(r"demandante\s*[:=-]?\s*([A-ZÁÉÍÓÚÑa-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑa-záéíóúñ]+){1,4})", texto, re.I)
    if m_dte:
        dte = m_dte.group(1).strip(" ,.;:-").upper()
    m_ddo = re.search(r"(?:demandad[oa]|contra)\s*[:=-]?\s*([A-ZÁÉÍÓÚÑa-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑa-záéíóúñ]+){1,4})", texto, re.I)
    if m_ddo:
        ddo = m_ddo.group(1).strip(" ,.;:-").upper()
    if not dte:
        m_para = re.search(
            r"\b(?:para|de|caso\s+de)\s+([A-ZÁÉÍÓÚÑa-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑa-záéíóúñ]+){1,4})(?=\s*(?:contra|sobre|por|en|con|,|$))",
            texto,
            re.I,
        )
        if m_para:
            cand = m_para.group(1).strip(" ,.;:-").upper()
            if not any(w in cand for w in ("AUDIENCIA", "INICIAL", "INSTRUCCION", "INSTRUCCIÓN", "JUZGAMIENTO", "GUION", "GUIÓN", "RUTA", "372", "373", "392")):
                dte = cand
    return dte, ddo

def _detectar_tipo_audiencia(texto):
    t = _norm(texto)
    if "373" in t or "instruccion" in t or "juzgamiento" in t:
        return "art_373", "AUDIENCIA DE INSTRUCCIÓN Y JUZGAMIENTO (ARTÍCULO 373 CGP)"
    if "392" in t or "concentrada" in t or "unica" in t or "verbal sumario" in t or "alimentos" in t:
        return "art_392", "AUDIENCIA CONCENTRADA – PROCESO VERBAL SUMARIO (ARTÍCULO 392 CGP)"
    return "art_372", "AUDIENCIA INICIAL (ARTÍCULO 372 CGP)"

def _generar_contenido_ia(tipo_cod, tipo_titulo, demandante, demandado, despacho, radicado, ultima_act, texto_usuario, reglas_contexto="", perfil=None):
    t_norm = _norm(texto_usuario)
    tiene_detalle = len(texto_usuario.split()) >= 10 or any(
        k in t_norm for k in ("porque", "sobre", "alimentos", "custodia", "divorcio", "contrato", "deuda", "canon", "testigo", "prueba", "hecho", "pretension")
    )
    if not tiene_detalle:
        return None

    try:
        sys.path.insert(0, BASE)
        import motor
        perfil = perfil or _cargar_perfil()
        sys_prompt = (
            (reglas_contexto or _reglas_permanentes())
            + "Eres un abogado litigante experto en litigio oral civil y de familia en Colombia (Código General del Proceso - Ley 1564 de 2012) "
            "del Consultorio Jurídico de la Universidad de San Buenaventura Cartagena.\n"
            "REGLAS ESTRICTAS:\n"
            "1. PROHIBIDO usar herramientas o crear archivos en disco.\n"
            "2. Devuelve ÚNICAMENTE un JSON válido con esta estructura exacta:\n"
            "{\n"
            '  "formula_conciliacion": "Propuesta concreta y viable para la etapa conciliatoria",\n'
            '  "fijacion_litigio": ["Punto 1 de debate jurídico/fáctico...", "Punto 2..."],\n'
            '  "preguntas_parte": ["1. Diga cómo es cierto sí o no que...", "2. ..."],\n'
            '  "preguntas_testigos": ["1. Informe al despacho cómo tuvo conocimiento de...", "2. ..."],\n'
            '  "alegatos": {\n'
            '    "tesis": "Idea fuerza principal en 2-3 líneas",\n'
            '    "probatorio": "Cómo los hechos quedaron acreditados con las pruebas",\n'
            '    "normativo": "Artículos del CGP, Código Civil o leyes especiales aplicables",\n'
            '    "peticion": "Solicitud exacta de sentencia favorable al Juez"\n'
            "  }\n"
            "}\n"
            "3. Formula entre 6 y 8 preguntas concretas para contraparte (orientadas a obtener confesión según Art. 191 CGP, sin preguntas capciosas o sugestivas prohibidas) y 4 a 5 para testigos.\n"
            "4. Nunca uses corchetes tipo [completar]."
        )
        usr_prompt = (
            f"Perfil del apoderado según perfil_abogado.json: {json.dumps(perfil, ensure_ascii=False)}\n"
            f"Clase de diligencia: {tipo_titulo}\n"
            f"Despacho: {despacho}\n"
            f"Radicado: {radicado or 'En trámite'}\n"
            f"Parte representada (Demandante): {demandante}\n"
            f"Contraparte (Demandado): {demandado or 'No especificada'}\n"
            f"Última actuación registrada: {ultima_act or 'N/A'}\n"
            f"Contexto y detalles dictados por el estudiante apoderado: {texto_usuario}\n"
            "Devuelve solo el JSON."
        )
        r = motor.ejecutar(usr_prompt, [], sys_prompt)
        out = (getattr(r, "stdout", "") or "").strip()
        m = re.search(r"\{[\s\S]*\}", out)
        if not m:
            return None
        data = json.loads(m.group(0))
        if isinstance(data, dict) and data.get("preguntas_parte") and data.get("alegatos"):
            return data
    except Exception:
        pass
    return None

def construir_guion(texto):
    reglas_contexto = _reglas_permanentes()
    perfil = _cargar_perfil()
    proc = _buscar_proceso(texto)
    tipo_cod, tipo_titulo = _detectar_tipo_audiencia(texto)
    dte_txt, ddo_txt = _extraer_partes_texto(texto)

    if not proc:
        return {"ok": False, "mensaje": "Dime el nombre del cliente o el radicado para cargar el despacho y los datos del expediente antes de generar el guion."}
    faltantes = []
    if not proc.get("radicado"):
        faltantes.append("el radicado")
    if not proc.get("despacho"):
        faltantes.append("el despacho")
    if not ddo_txt:
        faltantes.append("el nombre de la contraparte")
    if faltantes:
        return {"ok": False, "mensaje": "En el expediente no consta " + " ni ".join(faltantes) + ". Indícame ese dato antes de generar el guion."}
    if proc:
        demandante = (proc.get("nombre") or dte_txt or "PARTE REPRESENTADA").upper()
        demandado = ddo_txt or "PARTE DEMANDADA (VER EXPEDIENTE)"
        despacho = (proc.get("despacho") or "JUZGADO DE CONOCIMIENTO").upper()
        radicado = str(proc.get("radicado") or "")
        pubs = (proc.get("historial_portal") or []) + (proc.get("novedades") or [])
        pubs_ord = sorted([x for x in pubs if isinstance(x, dict)], key=lambda x: x.get("fecha_iso", ""), reverse=True)
        ultima_act = f"{pubs_ord[0].get('titulo', '')} ({pubs_ord[0].get('fecha_iso', '')})" if pubs_ord else ""
        slug_base = _slug(demandante)
    else:
        demandante = dte_txt or "PARTE REPRESENTADA"
        demandado = ddo_txt or "PARTE DEMANDADA"
        despacho = "JUZGADO DE CONOCIMIENTO (CARTAGENA – BOLÍVAR)"
        radicado = ""
        ultima_act = ""
        slug_base = _slug(demandante)

    ia_data = _generar_contenido_ia(
        tipo_cod, tipo_titulo, demandante, demandado, despacho, radicado,
        ultima_act, texto, reglas_contexto=reglas_contexto, perfil=perfil,
    )

    formula_conc = (ia_data or {}).get("formula_conciliacion") or (
        f"Proponer arreglo directo entre {demandante} y {demandado} sobre las pretensiones principales de la demanda, estableciendo plazos ciertos, cuantías líquidas y cláusula de mérito ejecutivo para evitar la prolongación del litigio."
    )
    fijacion = (ia_data or {}).get("fijacion_litigio") or [
        "1. Verificar los hechos de la demanda aceptados expresamente o por conducta concluyente en la contestación (Art. 97 CGP) para excluirlos de debate probatorio.",
        f"2. Establecer la existencia, exigibilidad y alcance de la obligación o derecho reclamado por {demandante} frente a {demandado}.",
        "3. Determinar la prosperidad o improcedencia de las excepciones de mérito formuladas por la parte demandada.",
    ]
    preguntas_parte = (ia_data or {}).get("preguntas_parte") or [
        f"1. Diga cómo es cierto, sí o no, que entre usted y {demandante} existió la relación jurídica o vínculo fáctico descrito en los hechos de la demanda.",
        "2. Diga cómo es cierto, sí o no, que usted tuvo conocimiento directo de los requerimientos o solicitudes previas realizadas antes de iniciar este proceso.",
        "3. Precise al Despacho qué pagos, entregas o cumplimientos parciales realizó usted frente a la obligación reclamada y con qué soporte documental cuenta.",
        "4. Explique al Despacho cuál fue el motivo concreto por el cual se abstuvo de cumplir oportunamente la prestación exigida en la demanda.",
        "5. Diga cómo es cierto, sí o no, que los documentos aportados con la demanda fueron suscritos, recibidos o conocidos por usted.",
        "6. Manifieste al Despacho cuál es su capacidad económica actual y qué fuentes de ingreso percibe regularmente.",
    ]
    preguntas_testigos = (ia_data or {}).get("preguntas_testigos") or [
        f"1. Informe al Despacho desde hace cuánto tiempo conoce a {demandante} y a {demandado}, y en razón de qué circunstancias.",
        "2. Relate de manera espontánea y cronológica qué hechos le constan personalmente respecto del conflicto objeto de este proceso.",
        "3. Precise las circunstancias de tiempo, modo y lugar en que presenció los hechos que acaba de narrar (razón de la ciencia de su dicho – Art. 221 CGP).",
        "4. Indique si presenció conversaciones, acuerdos o incumplimientos directos entre las partes y quiénes más estuvieron presentes.",
    ]
    alegatos = (ia_data or {}).get("alegatos") or {
        "tesis": f"En el presente proceso ha quedado plenamente demostrado que le asiste el derecho sustancial a {demandante}, desvirtuándose los argumentos defensivos de {demandado}.",
        "probatorio": "Las pruebas documentales incorporadas al expediente, sumadas a las manifestaciones rendidas en el interrogatorio de parte y los testimonios practicados en audiencia, acreditan de forma concordante cada uno de los supuestos fácticos de la demanda.",
        "normativo": "Conforme a los artículos 164 y 167 del Código General del Proceso (carga y valoración racional de la prueba) y las normas sustanciales aplicables al caso concreto, se encuentran reunidos todos los presupuestos axiológicos de la acción.",
        "peticion": f"Solicito respetuosamente a su Señoría: (i) declarar no probadas las excepciones propuestas por la parte demandada, (ii) acceder íntegramente a las pretensiones de la demanda en favor de {demandante}, y (iii) condenar en costas a la contraparte.",
    }

    texto_validacion = "\n".join([
        "UNIVERSIDAD DE SAN BUENAVENTURA — SECCIONAL CARTAGENA",
        "CONSULTORIO JURÍDICO Y CENTRO DE CONCILIACIÓN",
        "HOJA DE RUTA Y GUION DE LITIGIO EN AUDIENCIA", tipo_titulo,
        f"DESPACHO JUDICIAL: {despacho}", f"RADICADO: {radicado}",
        f"PARTE REPRESENTADA: {demandante}", f"CONTRAPARTE: {demandado}",
        "FUNDAMENTOS JURÍDICOS Y ANÁLISIS PROBATORIO",
        "\n".join(str(x) for x in fijacion),
        "SOLICITUDES Y PETICIÓN CONCRETA AL DESPACHO",
        str(alegatos.get("peticion", "")), "NOTIFICACIONES",
        f"SEDE: {perfil.get('direccion', '')}",
        f"Correo electrónico institucional: {perfil.get('correo', '')}",
        "FIRMA DEL APODERADO", perfil["nombre"], f"C.C. {perfil['cedula']}",
    ])
    validacion = documentos.validar_protocolo_usb(texto_validacion, perfil)
    if not validacion["ok"]:
        return {
            "ok": False,
            "mensaje": "No generé el DOCX porque faltan datos para cumplir el protocolo USB.\n"
            + "Falta: " + "; ".join(validacion["faltantes"]) + ".",
        }

    os.makedirs(CARPETA_AUDIENCIAS, exist_ok=True)

    nombre_archivo = f"guion_{tipo_cod}_{slug_base}_{date.today().isoformat()}.docx"
    ruta_docx = os.path.join(CARPETA_AUDIENCIAS, nombre_archivo)

    usa_tpl = os.path.exists(RUTA_PLANTILLA)
    doc = Document(RUTA_PLANTILLA) if usa_tpl else Document()
    if not usa_tpl:
        for s in doc.sections:
            s.top_margin = Cm(2.8)
            s.bottom_margin = Cm(2.5)
            s.left_margin = Cm(2.5)
            s.right_margin = Cm(2.5)

    def add_p(txt, bold=False, align=WD_ALIGN_PARAGRAPH.LEFT, after=5, size=10.5):
        p = doc.add_paragraph()
        p.alignment = align
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(after)
        p.paragraph_format.line_spacing = 1.15
        r = p.add_run(txt)
        r.bold = bold
        r.font.name = "Arial"
        r.font.size = Pt(size)
        return p

    add_p("UNIVERSIDAD DE SAN BUENAVENTURA — SECCIONAL CARTAGENA", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=1, size=11)
    add_p("CONSULTORIO JURÍDICO Y CENTRO DE CONCILIACIÓN", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=1, size=11)
    add_p("HOJA DE RUTA Y GUION DE LITIGIO EN AUDIENCIA", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=2, size=12)
    add_p(f"{tipo_titulo} — CONSULTORIO JURÍDICO USB CARTAGENA", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=8, size=10)

    # Tabla de Identificación de la Diligencia
    t_info = doc.add_table(rows=7, cols=2)
    t_info.style = "Table Grid"
    datos_tabla = [
        ("DESPACHO JUDICIAL:", despacho),
        ("RADICADO:", radicado or "Por verificar en acta de instalación"),
        ("PARTE REPRESENTADA:", demandante),
        ("CONTRAPARTE:", demandado),
        ("APODERADO USB (LEY 2113/2021):", f"{perfil['nombre']} – C.C. {perfil['cedula']}"),
        ("SEDE INSTITUCIONAL:", perfil.get("direccion", "")),
        ("CORREO INSTITUCIONAL:", perfil.get("correo", "")),
    ]
    for idx, (k, v) in enumerate(datos_tabla):
        c0, c1 = t_info.rows[idx].cells[0], t_info.rows[idx].cells[1]
        c0.width, c1.width = Cm(5.5), Cm(11.0)
        c0.text, c1.text = "", ""
        r0 = c0.paragraphs[0].add_run(k)
        r0.bold = True
        r0.font.name, r0.font.size = "Arial", Pt(9.5)
        r1 = c1.paragraphs[0].add_run(v)
        r1.font.name, r1.font.size = "Arial", Pt(9.5)

    add_p("", after=6)

    # Sección 1: Hoja de Ruta Cronológica en Sala
    add_p("1. HOJA DE RUTA PROCESAL EN SALA (CHECKLIST DE INTERVENCIÓN)", bold=True, after=4, size=11)
    t_ruta = doc.add_table(rows=1, cols=3)
    t_ruta.style = "Table Grid"
    for idx, h in enumerate(["Etapa Procesal", "Fundamento CGP", "Objetivo / Acción del Apoderado"]):
        cell = t_ruta.rows[0].cells[idx]
        cell.text = ""
        r = cell.paragraphs[0].add_run(h)
        r.bold = True
        r.font.name, r.font.size = "Arial", Pt(9.5)

    etapas = [
        ("1. Instalación y Presentación", "Art. 372 num. 1", f"Identificarse con cédula ({perfil['cedula']}), carné/certificación del Consultorio Jurídico USB Cartagena (Ley 2113 de 2021) y verificar asistencia de poderdante."),
        ("2. Saneamiento del Proceso", "Art. 132 y 372 num. 5", "Manifestar que no se advierten causales de nulidad ni vicios procesales que impidan sentencia de fondo (o advertir si falta algún oficio/prueba pendiente)."),
        ("3. Etapa de Conciliación", "Art. 372 num. 6", f"Fórmula sugerida: {formula_conc}"),
        ("4. Interrogatorio de Parte", "Art. 372 num. 7 y 191", "Formular preguntas asertivas y concretas sobre hechos personales del demandado para provocar confesión judicial."),
        ("5. Fijación del Litigio y Decreto de Pruebas", "Art. 372 num. 7 y 10", "Delimitar hechos aceptados vs. controvertidos; verificar que se decreten todas nuestras pruebas documentales y testimoniales."),
        ("6. Práctica de Pruebas y Testigos", "Art. 373 num. 2-3 y 221", "Interrogar testigos propios sobre ciencia de su dicho y contrainterrogar testigos de la contraparte controlando contradicciones."),
        ("7. Alegatos de Conclusión y Fallo", "Art. 373 num. 4-5", "Intervención estructurada de hasta 20 minutos. Si el fallo es adverso, interponer recurso de apelación en estrados (Art. 322 CGP) si procede por cuantía."),
    ]
    for et, art, obj in etapas:
        row = t_ruta.add_row().cells
        row[0].width, row[1].width, row[2].width = Cm(4.2), Cm(3.3), Cm(9.0)
        for i, val in enumerate([et, art, obj]):
            row[i].text = ""
            r = row[i].paragraphs[0].add_run(val)
            r.bold = (i == 0)
            r.font.name, r.font.size = "Arial", Pt(9)

    add_p("", after=6)

    # Sección 2: Fijación del Litigio
    add_p("2. PUNTOS CLAVE PARA LA FIJACIÓN DEL LITIGIO", bold=True, after=4, size=11)
    for item in fijacion:
        add_p(item, after=4)

    # Sección 3: Banco de Preguntas
    add_p("3. BANCO DE PREGUNTAS – INTERROGATORIO DE PARTE (CONTRAPARTE)", bold=True, after=4, size=11)
    add_p("Nota táctica: Formular preguntas cerradas o asertivas («Diga cómo es cierto, sí o no...») para provocar confesión (Art. 191 CGP). Máximo 20 preguntas.", bold=False, after=4, size=9.5)
    for q in preguntas_parte:
        add_p(q, after=4)

    add_p("4. GUÍA DE INTERROGATORIO PARA TESTIGOS", bold=True, after=4, size=11)
    for q in preguntas_testigos:
        add_p(q, after=4)

    # Sección 4: Guion de Alegatos de Conclusión
    add_p("5. GUION DE ALEGATOS DE CONCLUSIÓN (MÁX. 20 MINUTOS — ART. 373 NUM. 4 CGP)", bold=True, after=4, size=11)
    add_p(f"A. TESIS CENTRAL: {alegatos.get('tesis', '')}", after=4)
    add_p(f"B. ANÁLISIS PROBATORIO: {alegatos.get('probatorio', '')}", after=4)
    add_p(f"C. FUNDAMENTO NORMATIVO: {alegatos.get('normativo', '')}", after=4)
    add_p(f"D. PETICIÓN CONCRETA AL DESPACHO: {alegatos.get('peticion', '')}", after=8)

    add_p("NOTIFICACIONES", bold=True, after=3, size=10.5)
    add_p(f"Sede institucional: {perfil.get('direccion', '')} | Correo institucional: {perfil.get('correo', '')}", after=5)
    add_p("FIRMA DEL APODERADO", bold=True, after=2)
    add_p(f"{perfil['nombre']} — C.C. {perfil['cedula']} — Estudiante adscrito al Consultorio Jurídico USB Cartagena", after=2)

    doc.save(ruta_docx)

    try:
        import bitacora_consultorio
        bitacora_consultorio.registrar_evento(
            modulo="Litigio / Audiencias",
            accion=f"Guion y hoja de ruta ({tipo_titulo.split('(')[0].strip()})",
            detalle=f"Despacho: {despacho} | Contraparte: {demandado}",
            cliente=demandante,
            radicado=radicado,
            archivo=ruta_docx,
        )
    except Exception:
        pass

    return {
        "ok": True,
        "tipo": tipo_titulo,
        "demandante": demandante,
        "demandado": demandado,
        "despacho": despacho,
        "radicado": radicado,
        "archivo_docx": ruta_docx,
    }

def interceptar_chat(texto):
    t = _norm(texto)
    inicio = t.lstrip("¿¡ ")
    if re.match(
        r"^(?:que es|que significa|que ocurre|que debo|como\b|explicame|"
        r"explica|cuentame|dime como|cual\b|cuales\b|por que|cuando\b|"
        r"donde\b|para que)\b",
        inicio,
    ):
        return None

    disparadores = (
        "guion de audiencia", "hoja de ruta", "preguntas para audiencia",
    )
    verbos = ("prepara", "preparar", "genera", "generar", "haz", "hacer", "crea", "crear", "redacta", "redactar", "arma", "armar", "elabora", "elaborar")
    objetos = ("audiencia", "guion", "guión", "alegatos", "interrogatorio")
    tiene_accion = any(re.search(rf"\b{re.escape(v)}\w*\b", t) for v in verbos)

    if not (
        tiene_accion and (any(d in t for d in disparadores)
        or any(o in t for o in objetos))
    ):
        return None

    res = construir_guion(texto)
    if not res.get("ok", True):
        return res.get("mensaje", "Faltan datos del expediente para generar el guion.")
    ruta = res["archivo_docx"]
    if not os.path.isfile(ruta) or os.path.getsize(ruta) == 0:
        return "No abrí ningún archivo porque no se confirmó un DOCX válido en disco."
    try:
        plataforma.abrir(ruta)
    except Exception:
        pass

    datos = [
        f"Listo. Generé la Hoja de Ruta y Guion de Audiencia con el membrete del Consultorio Jurídico USB Cartagena y lo anoté en tu bitácora:",
        f"- Diligencia: {res['tipo']}",
        f"- Parte representada: {res['demandante']}",
        f"- Contraparte: {res['demandado']}",
        f"- Despacho: {res['despacho']}",
    ]
    if res.get("radicado"):
        datos.append(f"- Radicado: {res['radicado']}")
    datos.append(f"- Archivo: {ruta}")
    return "\n".join(datos)

if __name__ == "__main__":
    q = " ".join(sys.argv[1:]).strip() or "guion de audiencia inicial para ejemplo demandante"
    print(json.dumps(construir_guion(q), ensure_ascii=False, indent=2))
