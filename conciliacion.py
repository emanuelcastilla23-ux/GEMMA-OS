import persistencia_json
import plataforma
import json, os, re, sys, unicodedata
import subprocess_compat as subprocess
from datetime import date, datetime

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt

import documentos

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_PLANTILLA = os.path.join(BASE, "plantilla_usb.docx")
RUTA_PERFIL = os.path.join(BASE, "perfil_abogado.json")
CARPETA_CONCILIACIONES = os.path.expanduser("~/Documentos/Asistente/Conciliaciones")
RUTA_CONSECUTIVO = os.path.join(CARPETA_CONCILIACIONES, "consecutivo_cc.json")

MESES = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"
]

def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()

def _slug(txt):
    s = re.sub(r"[^a-zA-Z0-9._-]+", "_", _norm(txt)).strip("_")
    return s[:60] or "conciliacion_usb"

def _fecha_larga(d=None):
    d = d or date.today()
    return f"{d.day} de {MESES[d.month - 1]} de {d.year}"

def _cargar_perfil():
    defecto = {
        "nombre": "[NOMBRE SIN REGISTRAR]",
        "cedula": "[CÉDULA SIN REGISTRAR]",
        "sede_centro": "Centro de Conciliación del Consultorio Jurídico – Universidad de San Buenaventura (Seccional Cartagena), Sede Centro, Calle de la Chichería No. 38-43 / Campus Ternera, Cartagena de Indias D.T. y C.",
        "correo_centro": "centroconciliacion@usbctg.edu.co",
        "asesor_conciliacion": "DOCENTE ASESOR(A) DE ÁREA / DIRECCIÓN DEL CENTRO DE CONCILIACIÓN",
    }
    try:
        if os.path.exists(RUTA_PERFIL):
            datos, _ = persistencia_json.leer_json_seguro(
                RUTA_PERFIL, dict, tipo_esperado=dict, respaldar_corrupto=False
            )
            for k in ("nombre", "cedula", "asesor_conciliacion", "sede_centro", "correo_centro"):
                if datos.get(k):
                    defecto[k] = datos[k]
            if datos.get("direccion"):
                defecto["sede_centro"] = datos["direccion"]
            if datos.get("correo"):
                defecto["correo_centro"] = datos["correo"]
    except Exception:
        pass
    return defecto


def _reglas_permanentes():
    try:
        import reglas_permanentes
        return reglas_permanentes.como_texto("juridico")
    except Exception:
        return ""

def _obtener_radicado_interno(texto, persistir=True):
    # Si el usuario dictó un radicado interno explícito (ej. CC-2026-014 o radicado interno 014)
    m = re.search(r"\b(?:CC[-\s]?USB[-\s]?\d{4}[-\s]?\d+|CC[-\s]?\d{4}[-\s]?\d+|radicado\s+interno\s*[:#-]?\s*([A-Z0-9-]+))\b", texto, re.I)
    if m:
        val = (m.group(1) or m.group(0)).strip().upper().replace(" ", "-")
        if val.isdigit():
            return f"CC-USB-{date.today().year}-{val.zfill(3)}"
        return val

    anio = str(date.today().year)
    data = {"anio": anio, "ultimo": 0}
    try:
        if os.path.exists(RUTA_CONSECUTIVO):
            cargado, _ = persistencia_json.leer_json_seguro(
                RUTA_CONSECUTIVO, dict, tipo_esperado=dict, respaldar_corrupto=True
            )
            if str(cargado.get("anio")) == anio:
                data["ultimo"] = int(cargado.get("ultimo", 0))
    except Exception:
        pass

    data["ultimo"] += 1
    if persistir:
        try:
            os.makedirs(CARPETA_CONCILIACIONES, exist_ok=True)
            persistencia_json.escribir_json_atomico(RUTA_CONSECUTIVO, data, usar_lock=True)
        except Exception:
            pass

    return f"CC-USB-{anio}-{data['ultimo']:03d}"

def _detectar_tipo_documento(texto):
    t = _norm(texto)
    if "no conciliable" in t or "incompetencia" in t:
        return (
            "constancia_no_conciliable",
            "CONSTANCIA DE ASUNTO NO CONCILIABLE (ARTÍCULO 65 NUMERAL 3 LEY 2220 DE 2022)",
        )
    if "inasistencia" in t or "no asistio" in t or "no comparecio" in t:
        return (
            "constancia_inasistencia",
            "CONSTANCIA DE INASISTENCIA EN AUDIENCIA DE CONCILIACIÓN EXTRAJUDICIAL EN DERECHO (ARTÍCULO 65 NUMERAL 2 LEY 2220 DE 2022)",
        )
    if "no acuerdo" in t or "sin acuerdo" in t or "fracasada" in t or "fallida" in t:
        return (
            "constancia_no_acuerdo",
            "CONSTANCIA DE NO ACUERDO EN AUDIENCIA DE CONCILIACIÓN EXTRAJUDICIAL EN DERECHO (ARTÍCULO 65 NUMERAL 1 LEY 2220 DE 2022)",
        )
    if "citacion" in t or "citación" in t or "citar a audiencia" in t or "invitacion a audiencia" in t:
        return (
            "citacion_audiencia",
            "CITACIÓN A AUDIENCIA DE CONCILIACIÓN EXTRAJUDICIAL EN DERECHO (ARTÍCULO 55 Y SS. LEY 2220 DE 2022)",
        )
    return (
        "acta_conciliacion",
        "ACTA DE CONCILIACIÓN EXTRAJUDICIAL EN DERECHO (ARTÍCULOS 64, 66 Y 109 LEY 2220 DE 2022)",
    )

def _detectar_materia(texto):
    t = _norm(texto)
    if any(k in t for k in ("alimento", "cuota alimentaria", "custodia", "visitas", "menor", "hijo", "hija", "familia", "conyugal")):
        return "Derecho de Familia", "Fijación / Regulación de Cuota Alimentaria, Custodia y Régimen de Visitas"
    if any(k in t for k in ("arrendamiento", "canon", "inmueble", "restitucion", "restitución", "arriendo", "local", "apartamento")):
        return "Derecho Civil – Inmobiliario", "Cumplimiento de Contrato de Arrendamiento, Pago de Cánones y Restitución de Inmueble"
    if any(k in t for k in ("deuda", "pagare", "pagaré", "letra", "prestamo", "préstamo", "dinero", "saldo", "obligacion", "obligación")):
        return "Derecho Civil / Comercial", "Reconocimiento, Liquidación y Pago de Obligación Dineraria"
    if any(k in t for k in ("convivencia", "vecino", "ruido", "lindero", "servidumbre", "dano", "daño", "perjuicio")):
        return "Derecho Civil / Convivencia", "Controversia de Convivencia, Vecindad y Reparación Directa entre Partes"
    return "Derecho Privado / General", "Controversia Susceptible de Transacción, Desistimiento y Conciliación (Ley 2220 de 2022)"

def _extraer_datos_partes(texto):
    convocante = ""
    convocado = ""
    cc_convocante = ""
    cc_convocado = ""

    m1 = re.search(
        r"convocante\s*[:=-]?\s*([A-ZÁÉÍÓÚÑa-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑa-záéíóúñ]+){1,4})(?:\s*(?:con\s+)?(?:c\.?c\.?|cedula|cédula)\s*[:#-]?\s*([\d.]{5,15}))?",
        texto,
        re.I,
    )
    if m1:
        convocante = m1.group(1).strip(" ,.;:-").upper()
        cc_convocante = (m1.group(2) or "").strip()

    m2 = re.search(
        r"convocad[oa]\s*[:=-]?\s*([A-ZÁÉÍÓÚÑa-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑa-záéíóúñ]+){1,4})(?:\s*(?:con\s+)?(?:c\.?c\.?|cedula|cédula)\s*[:#-]?\s*([\d.]{5,15}))?",
        texto,
        re.I,
    )
    if m2:
        convocado = m2.group(1).strip(" ,.;:-").upper()
        cc_convocado = (m2.group(2) or "").strip()

    if not convocante or not convocado:
        m_entre = re.search(
            r"\bentre\s+([A-ZÁÉÍÓÚÑa-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑa-záéíóúñ]+){1,4})(?:\s*(?:con\s+)?(?:c\.?c\.?|cedula|cédula)\s*[:#-]?\s*([\d.]{5,15}))?\s+y\s+([A-ZÁÉÍÓÚÑa-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑa-záéíóúñ]+){1,4})(?:\s*(?:con\s+)?(?:c\.?c\.?|cedula|cédula)\s*[:#-]?\s*([\d.]{5,15}))?",
            texto,
            re.I,
        )
        if m_entre:
            if not convocante:
                convocante = m_entre.group(1).strip(" ,.;:-").upper()
                cc_convocante = cc_convocante or (m_entre.group(2) or "").strip()
            if not convocado:
                convocado = m_entre.group(3).strip(" ,.;:-").upper()
                cc_convocado = cc_convocado or (m_entre.group(4) or "").strip()

    if not convocado:
        m_contra = re.search(
            r"\bcontra\s+([A-ZÁÉÍÓÚÑa-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑa-záéíóúñ]+){1,4})(?:\s*(?:con\s+)?(?:c\.?c\.?|cedula|cédula)\s*[:#-]?\s*([\d.]{5,15}))?",
            texto,
            re.I,
        )
        if m_contra:
            convocado = m_contra.group(1).strip(" ,.;:-").upper()
            cc_convocado = cc_convocado or (m_contra.group(2) or "").strip()

    if not convocante:
        m_para = re.search(
            r"\b(?:para|de)\s+([A-ZÁÉÍÓÚÑa-záéíóúñ]+(?:\s+[A-ZÁÉÍÓÚÑa-záéíóúñ]+){1,4})(?=\s*(?:sobre|por|contra|en|con|,|$))",
            texto,
            re.I,
        )
        if m_para:
            cand = m_para.group(1).strip(" ,.;:-").upper()
            if not any(w in cand for w in ("CONCILIACION", "CONCILIACIÓN", "INASISTENCIA", "ACUERDO", "AUDIENCIA", "ALIMENTOS", "CITACION", "CITACIÓN")):
                convocante = cand

    return {
        "convocante": convocante or "PARTE CONVOCANTE",
        "cc_convocante": cc_convocante,
        "convocado": convocado or "PARTE CONVOCADA",
        "cc_convocado": cc_convocado,
    }

def _redactar_clausulas_ia(tipo, area, materia_desc, partes, texto_usuario, reglas_contexto=""):
    t_norm = _norm(texto_usuario)
    tiene_detalle = len(texto_usuario.split()) >= 11 or any(
        k in t_norm for k in ("$", "pesos", "mensual", "cuota", "fecha", "dia", "día", "porcentaje", "visitas", "canon", "pago", "plazo", "cuenta", "motivo", "razon", "razón")
    )
    if not tiene_detalle:
        return None
    try:
        sys.path.insert(0, BASE)
        import motor
        sys_prompt = (
            (reglas_contexto or _reglas_permanentes())
            + "Eres conciliador en derecho del Centro de Conciliación del Consultorio Jurídico de la Universidad de San Buenaventura – Seccional Cartagena (Ley 2220 de 2022 y Ley 2113 de 2021).\n"
            "REGLAS ESTRICTAS:\n"
            "1. PROHIBIDO usar herramientas o crear archivos en disco.\n"
            "2. Devuelve ÚNICAMENTE un JSON válido con dos listas de cadenas:\n"
            '{"antecedentes": ["PRIMERO: ...", "SEGUNDO: ..."], "disposiciones": ["PRIMERO: ...", "SEGUNDO: ..."]}\n'
            "3. Redacta en español jurídico formal colombiano, incorporando exactamente las cuantías, fechas, formas de pago, hechos o motivos dictados por el usuario.\n"
            "4. La conciliación extrajudicial NO requiere ni lleva radicado judicial. No consultes radicados ni Excel de Rama Judicial.\n"
            "5. La información nueva del usuario prevalece sobre la memoria local: si las partes, fechas o hechos no existen en memoria, asume caso nuevo y redacta con los datos dados. No te bloquees ni cuestiones la fecha/resultado indicado.\n"
            "6. Nunca uses corchetes ni textos meta en el contenido redactado."
        )
        usr_prompt = (
            f"Perfil institucional registrado: {json.dumps(_cargar_perfil(), ensure_ascii=False)}\n"
            f"Tipo de documento institucional: {tipo}\n"
            f"Área: {area} | Asunto: {materia_desc}\n"
            f"Convocante: {partes['convocante']}\n"
            f"Convocado: {partes['convocado']}\n"
            f"Instrucciones dictadas: {texto_usuario}\n"
            "Devuelve únicamente el JSON."
        )
        r = motor.ejecutar(usr_prompt, [], sys_prompt)
        out = (getattr(r, "stdout", "") or "").strip()
        m = re.search(r"\{[\s\S]*\}", out)
        if not m:
            return None
        data = json.loads(m.group(0))
        ant = [str(x).strip() for x in (data.get("antecedentes") or []) if str(x).strip()]
        disp = [str(x).strip() for x in (data.get("disposiciones") or []) if str(x).strip()]
        if ant and disp:
            return ant, disp
    except Exception:
        pass
    return None

def generar_documento_conciliacion(texto):
    reglas_contexto = _reglas_permanentes()
    perfil = _cargar_perfil()
    tipo, titulo = _detectar_tipo_documento(texto)
    area, materia_desc = _detectar_materia(texto)
    partes = _extraer_datos_partes(texto)
    faltantes = []
    for clave, nombre in (
        ("convocante", "nombre completo de la parte convocante"),
        ("convocado", "nombre completo de la parte convocada"),
    ):
        if not partes.get(clave) or partes[clave].startswith("PARTE "):
            faltantes.append(nombre)
            partes[clave] = f"[{nombre.capitalize()}]" if False else (
                "[Nombre de la parte convocante]" if clave == "convocante" else "[Nombre de la parte convocada]"
            )
    rad_interno = _obtener_radicado_interno(texto, persistir=False)
    fecha_hoy = _fecha_larga()
    hora_actual = datetime.now().strftime("%I:%M %p")

    convocante = partes["convocante"]
    convocado = partes["convocado"]
    id_cte = f" (C.C. {partes['cc_convocante']})" if partes["cc_convocante"] else ""
    id_cdo = f" (C.C. {partes['cc_convocado']})" if partes["cc_convocado"] else ""

    ia_res = _redactar_clausulas_ia(
        tipo, area, materia_desc, partes, texto, reglas_contexto=reglas_contexto
    )

    if ia_res:
        antecedentes, disposiciones = ia_res
    else:
        antecedentes = [
            f"PRIMERO – SOLICITUD Y RADICACIÓN: La parte convocante, {convocante}{id_cte}, radicó solicitud de conciliación extrajudicial en derecho ante el Centro de Conciliación del Consultorio Jurídico de la Universidad de San Buenaventura (Seccional Cartagena), bajo el radicado interno {rad_interno}, convocando a {convocado}{id_cdo} respecto del asunto: {materia_desc}.",
            "SEGUNDO – ADMISIÓN Y CITACIÓN: Previo examen de competencia y naturaleza conciliable de la controversia conforme a los artículos 2, 6, 7 y 55 de la Ley 2220 de 2022 y al artículo 9 de la Ley 2113 de 2021, el Centro de Conciliación admitió la solicitud, designó como estudiante conciliador al suscrito auxiliar y libró oportunamente las citaciones a las partes por los medios físicos y electrónicos suministrados.",
        ]

        if tipo == "constancia_inasistencia":
            disposiciones = [
                f"PRIMERO – COMPARECENCIA EN AUDIENCIA: Llegados el día ({fecha_hoy}) y la hora señalados para la celebración de la audiencia de conciliación extrajudicial en derecho en el Centro de Conciliación de la Universidad de San Buenaventura (Seccional Cartagena), compareció únicamente la parte convocante {convocante}{id_cte}, registrándose la inasistencia de la parte convocada {convocado}{id_cdo}, pese a haber sido debidamente citada.",
                "SEGUNDO – VENCIMIENTO DEL TÉRMINO LEGAL DE EXCUSA: Habiendo transcurrido íntegramente el término perentorio de tres (3) días hábiles siguientes a la fecha programada para la audiencia sin que la parte inasistente presentara prueba siquiera sumaria de una justa causa de su no comparecencia, se expide la presente CONSTANCIA DE INASISTENCIA en estricto cumplimiento del numeral 2 del artículo 65 de la Ley 2220 de 2022.",
                "TERCERO – AGOTAMIENTO DE PROCEDIBILIDAD Y CONSECUENCIAS PROCESALES: De conformidad con los artículos 59 y 67 de la Ley 2220 de 2022, la presente constancia acredita el agotamiento del requisito de procedibilidad para acudir ante la jurisdicción competente, y la conducta de la parte inasistente podrá ser valorada como indicio grave en contra de sus pretensiones o excepciones de mérito en el eventual proceso judicial.",
            ]
        elif tipo == "constancia_no_acuerdo":
            disposiciones = [
                f"PRIMERO – INSTALACIÓN Y COMPARECENCIA: En la ciudad de Cartagena de Indias D.T. y C., a los {fecha_hoy}, siendo las {hora_actual}, comparecieron ante el Centro de Conciliación de la Universidad de San Buenaventura (Seccional Cartagena) las partes {convocante}{id_cte} (convocante) y {convocado}{id_cdo} (convocada).",
                "SEGUNDO – IMPOSIBILIDAD DE ACUERDO: Verificada la identidad, capacidad y legitimación de los asistentes, el estudiante conciliador ilustró a las partes sobre el objeto, alcance y límites de la conciliación extrajudicial en derecho. Expuestas las posiciones y propuestas fórmulas de arreglo sin que fuera posible alcanzar consenso total ni parcial, se declaró concluida la etapa conciliatoria.",
                "TERCERO – AGOTAMIENTO DE PROCEDIBILIDAD Y DEVOLUCIÓN DE ANEXOS: Con fundamento en el numeral 1 del artículo 65 y el artículo 67 de la Ley 2220 de 2022, se expide la presente CONSTANCIA DE NO ACUERDO, quedando agotado el requisito de procedibilidad exigido por la ley y haciéndose entrega de los documentos aportados a quien los presentó.",
            ]
        elif tipo == "constancia_no_conciliable":
            disposiciones = [
                "PRIMERO – ANÁLISIS DE PROCEDENCIA: Revisados los hechos, pretensiones y soportes aportados dentro del expediente interno " + rad_interno + ", se establece que la materia sometida a consideración versa sobre derechos ciertos e indiscutibles, materias de orden público o asuntos excluidos expresamente de transacción y conciliación por el ordenamiento jurídico colombiano.",
                "SEGUNDO – EXPEDICIÓN DE CONSTANCIA: En cumplimiento del numeral 3 del artículo 65 de la Ley 2220 de 2022, el Centro de Conciliación del Consultorio Jurídico de la Universidad de San Buenaventura (Seccional Cartagena) expide la presente CONSTANCIA DE ASUNTO NO CONCILIABLE, dejando en libertad a la parte solicitante para acudir directamente ante la autoridad judicial o administrativa competente.",
            ]
        elif tipo == "citacion_audiencia":
            disposiciones = [
                f"PRIMERO – CONVOCATORIA FORMAL: En atención a la solicitud radicada bajo el consecutivo {rad_interno} por {convocante}{id_cte}, el Centro de Conciliación del Consultorio Jurídico de la Universidad de San Buenaventura (Seccional Cartagena) CITA a usted, {convocado}{id_cdo}, a la AUDIENCIA DE CONCILIACIÓN EXTRAJUDICIAL EN DERECHO sobre: {materia_desc}.",
                "SEGUNDO – PROTOCOLO DE ASISTENCIA Y DOCUMENTACIÓN: La diligencia se llevará a cabo en las instalaciones del Consultorio Jurídico y Centro de Conciliación de la Universidad de San Buenaventura (Sede Centro, Calle de la Chichería No. 38-43, Cartagena) o a través del enlace institucional asignado. Las partes deberán comparecer personalmente portando su documento de identidad original y los soportes documentales pertinentes.",
                "TERCERO – ADVERTENCIA LEGAL (ARTÍCULO 59 LEY 2220 DE 2022): Se previene a las partes que la inasistencia injustificada a la audiencia de conciliación extrajudicial en derecho podrá ser considerada como indicio grave en contra de sus pretensiones o excepciones de mérito en un eventual proceso judicial posterior, salvo justificación acreditada dentro de los tres (3) días hábiles siguientes.",
            ]
        else:
            if "Familia" in area:
                disposiciones = [
                    f"PRIMERO – CUOTA ALIMENTARIA: {convocado}{id_cdo} se obliga a suministrar en favor de su(s) hijo(s) menor(es) de edad una cuota alimentaria mensual pagadera dentro de los primeros cinco (5) días calendario de cada mes, suma que se reajustará automáticamente cada primero (1°) de enero en el mismo porcentaje del Índice de Precios al Consumidor (IPC) certificado por el DANE.",
                    "SEGUNDO – GASTOS EXTRAORDINARIOS DE EDUCACIÓN Y SALUD: Los gastos extraordinarios de educación (matrícula, pensiones, uniformes y útiles escolares) y de salud no cubiertos por el Sistema General de Seguridad Social en Salud serán asumidos en partes iguales (50% y 50%) por ambos progenitores, previa exhibición de la factura o comprobante respectivo.",
                    "TERCERO – CUSTODIA, CUIDADOS PERSONALES Y RÉGIMEN DE VISITAS: La custodia y cuidados personales permanecerán en cabeza de la parte convocante, garantizando al progenitor no custodio un régimen de visitas amplio, concertado y respetuoso del interés superior del menor (artículo 44 de la Constitución Política).",
                ]
            elif "Inmobiliario" in area:
                disposiciones = [
                    f"PRIMERO – RESTITUCIÓN MATERIAL DEL INMUEBLE: {convocado}{id_cdo} se obliga a efectuar la entrega real, material y desocupada del inmueble objeto del contrato a favor de {convocante}{id_cte}, a paz y salvo por concepto de servicios públicos domiciliarios.",
                    "SEGUNDO – PAGO DE OBLIGACIONES ECONÓMICAS: Las partes acuerdan la liquidación y pago de los cánones y saldos convenidos en la fecha y canal de pago verificable definidos en la presente audiencia.",
                ]
            else:
                disposiciones = [
                    f"PRIMERO – RECONOCIMIENTO Y FORMA DE PAGO: {convocado}{id_cdo} reconoce adeudar y se obliga a pagar en favor de {convocante}{id_cte} la obligación dineraria líquida acordada, en las fechas, cuotas y medio de pago pactados de común acuerdo.",
                    "SEGUNDO – CLÁUSULA ACELERATORIA: El incumplimiento total o parcial de cualquiera de los plazos estipulados facultará a la parte acreedora para declarar extinguido el plazo y exigir de inmediato el saldo insoluto por la vía ejecutiva.",
                ]

    nombre_archivo = f"{tipo}_{rad_interno}_{_slug(convocante)}.docx"
    ruta_docx = os.path.join(CARPETA_CONCILIACIONES, nombre_archivo)

    texto_validacion = "\n".join([
        "UNIVERSIDAD DE SAN BUENAVENTURA — SECCIONAL CARTAGENA",
        "CONSULTORIO JURÍDICO Y CENTRO DE CONCILIACIÓN", titulo,
        "CENTRO DE CONCILIACIÓN", f"RADICADO INTERNO: {rad_interno}",
        "DESPACHO: Centro de Conciliación USB Cartagena",
        f"PARTES: {convocante} y {convocado}",
        "ANTECEDENTES Y ACTUACIÓN DEL CENTRO DE CONCILIACIÓN",
        "\n".join(antecedentes), "ACUERDO CONCILIATORIO / DISPOSICIONES",
        "\n".join(disposiciones),
        f"NOTIFICACIONES — correo institucional: {perfil['correo_centro']}",
        f"SEDE: {perfil['sede_centro']}", "FIRMA DEL ESTUDIANTE CONCILIADOR",
        perfil["nombre"], f"C.C. {perfil['cedula']}",
    ])
    validacion = documentos.validar_protocolo_usb(texto_validacion, perfil)
    if not validacion["ok"]:
        return {
            "ok": False,
            "mensaje": "No generé el DOCX porque faltan datos para cumplir el protocolo USB.\n"
            + "Falta: " + "; ".join(validacion["faltantes"]) + ".",
        }
    os.makedirs(CARPETA_CONCILIACIONES, exist_ok=True)

    usa_tpl = os.path.exists(RUTA_PLANTILLA)
    doc = Document(RUTA_PLANTILLA) if usa_tpl else Document()
    if not usa_tpl:
        for s in doc.sections:
            s.top_margin = Cm(3.2)
            s.bottom_margin = Cm(2.8)
            s.left_margin = Cm(2.8)
            s.right_margin = Cm(2.5)

    def add_p(txt, bold=False, align=WD_ALIGN_PARAGRAPH.JUSTIFY, after=6, size=11):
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

    # Encabezado Protocolario Centro de Conciliación USB Cartagena
    add_p("UNIVERSIDAD DE SAN BUENAVENTURA – SECCIONAL CARTAGENA", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=1, size=11)
    add_p("CONSULTORIO JURÍDICO Y CENTRO DE CONCILIACIÓN", bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=1, size=11)
    add_p("Autorizado por el Ministerio de Justicia y del Derecho • Ley 2113 de 2021 y Ley 2220 de 2022", bold=False, align=WD_ALIGN_PARAGRAPH.CENTER, after=8, size=9.5)
    add_p(titulo, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=10, size=11)

    # Tabla de Control Institucional del Centro de Conciliación
    tabla = doc.add_table(rows=6, cols=2)
    tabla.style = "Table Grid"
    filas_ctrl = [
        ("RADICADO INTERNO CENTRO DE CONCILIACIÓN:", f"{rad_interno}   |   ÁREA: {area}"),
        ("FECHA Y HORA DE ACTUACIÓN:", f"Cartagena de Indias D.T. y C., {fecha_hoy} ({hora_actual})"),
        ("SEDE / MODALIDAD:", f"{perfil['sede_centro']}"),
        ("PARTE CONVOCANTE:", f"{convocante}{id_cte}"),
        ("PARTE CONVOCADA:", f"{convocado}{id_cdo}"),
        ("ESTUDIANTE CONCILIADOR DESIGNADO:", f"{perfil['nombre']} – C.C. {perfil['cedula']} (Adscrito al CJCC USB Cartagena)"),
    ]
    for idx, (k, v) in enumerate(filas_ctrl):
        c0 = tabla.rows[idx].cells[0]
        c1 = tabla.rows[idx].cells[1]
        c0.width = Cm(5.8)
        c1.width = Cm(10.4)
        c0.text = ""
        c1.text = ""
        r0 = c0.paragraphs[0].add_run(k)
        r0.bold = True
        r0.font.name = "Arial"
        r0.font.size = Pt(9.5)
        r1 = c1.paragraphs[0].add_run(v)
        r1.bold = (idx == 0)
        r1.font.name = "Arial"
        r1.font.size = Pt(9.5)

    add_p("", after=6)

    # Cuerpo del documento según protocolo
    add_p("I. ANTECEDENTES Y ACTUACIÓN DEL CENTRO DE CONCILIACIÓN", bold=True, align=WD_ALIGN_PARAGRAPH.LEFT, after=4)
    for h in antecedentes:
        add_p(h, after=6)

    tit_sec2 = {
        "acta_conciliacion": "II. ACUERDO CONCILIATORIO",
        "citacion_audiencia": "II. SOLICITUDES Y CITACIÓN CON PREVENCIONES LEGALES",
    }.get(tipo, "II. DISPOSICIONES Y CONSTANCIA LEGAL")

    add_p(tit_sec2, bold=True, align=WD_ALIGN_PARAGRAPH.LEFT, after=4)
    for c in disposiciones:
        add_p(c, after=6)

    if tipo == "acta_conciliacion":
        add_p("III. CONTROL DE LEGALIDAD, COSA JUZGADA Y MÉRITO EJECUTIVO", bold=True, align=WD_ALIGN_PARAGRAPH.LEFT, after=4)
        add_p(
            "El suscrito estudiante conciliador adscrito al Centro de Conciliación de la Universidad de San Buenaventura (Seccional Cartagena), en ejercicio del control de legalidad previsto en la Ley 2220 de 2022, deja constancia de que el presente acuerdo recae sobre derechos disponibles y transigibles, cumple los requisitos de existencia y validez, hace tránsito a COSA JUZGADA y el acta que lo contiene presta MÉRITO EJECUTIVO respecto de las obligaciones claras, expresas y exigibles aquí consignadas (artículos 64 y 66 de la Ley 2220 de 2022).",
            after=8,
        )
        add_p(
            "IV. LECTURA, APROBACIÓN Y SUSCRIPCIÓN: No siendo otro el objeto de la presente audiencia, se da por terminada y en constancia de aceptación libre y voluntaria se lee, aprueba y firma por quienes en ella intervinieron, expidiéndose copia auténtica con destino a cada una de las partes y archivo del Centro de Conciliación.",
            after=14,
        )
    elif tipo == "citacion_audiencia":
        add_p(
            f"Cordialmente se remite la presente citación institucional desde el Centro de Conciliación de la Universidad de San Buenaventura (Seccional Cartagena) — correo electrónico: {perfil['correo_centro']}.",
            after=14,
        )
    else:
        add_p(
            f"III. EXPEDICIÓN Y ARCHIVO: La presente constancia se expide en original en la ciudad de Cartagena de Indias D.T. y C., a los {fecha_hoy}, con destino a la parte interesada para los fines legales pertinentes, dejando copia en el archivo del Centro de Conciliación de la Universidad de San Buenaventura (Seccional Cartagena).",
            after=14,
        )

    # Notificaciones y canales institucionales antes del bloque de firmas.
    add_p("NOTIFICACIONES", bold=True, align=WD_ALIGN_PARAGRAPH.LEFT, after=4)
    add_p(f"Sede institucional: {perfil['sede_centro']} | Correo institucional: {perfil['correo_centro']}", after=8)

    # Bloque de Firmas Protocolario USB Cartagena
    if tipo == "acta_conciliacion" or tipo == "constancia_no_acuerdo":
        add_p("_____________________________________                    _____________________________________", align=WD_ALIGN_PARAGRAPH.LEFT, after=0, size=10)
        add_p(f"{convocante}                                           {convocado}", bold=True, align=WD_ALIGN_PARAGRAPH.LEFT, after=0, size=9.5)
        add_p("Parte Convocante                                           Parte Convocada", align=WD_ALIGN_PARAGRAPH.LEFT, after=22, size=9.5)
    elif tipo == "constancia_inasistencia":
        add_p("_____________________________________", align=WD_ALIGN_PARAGRAPH.LEFT, after=0, size=10)
        add_p(f"{convocante}", bold=True, align=WD_ALIGN_PARAGRAPH.LEFT, after=0, size=9.5)
        add_p("Parte Convocante Compareciente", align=WD_ALIGN_PARAGRAPH.LEFT, after=22, size=9.5)

    add_p("FIRMA DEL ESTUDIANTE CONCILIADOR", bold=True, align=WD_ALIGN_PARAGRAPH.LEFT, after=2, size=9)
    add_p("_____________________________________                    _____________________________________", align=WD_ALIGN_PARAGRAPH.LEFT, after=0, size=10)
    add_p(f"{perfil['nombre']}                          VISTO BUENO / REVISIÓN ACADÉMICA", bold=True, align=WD_ALIGN_PARAGRAPH.LEFT, after=0, size=9.5)
    add_p(f"C.C. {perfil['cedula']} – Estudiante Conciliador          {perfil['asesor_conciliacion']}", align=WD_ALIGN_PARAGRAPH.LEFT, after=0, size=9)
    add_p("Centro de Conciliación USB Cartagena                  Centro de Conciliación USB Cartagena", align=WD_ALIGN_PARAGRAPH.LEFT, after=0, size=9)

    doc.save(ruta_docx)

    # El consecutivo se confirma solo después de superar la compuerta y guardar el DOCX.
    _obtener_radicado_interno(texto, persistir=True)

    try:
        import bitacora_consultorio
        bitacora_consultorio.registrar_evento(
            modulo="Centro de Conciliación USB",
            accion=titulo.split("(")[0].strip(),
            detalle=f"Rad. Interno: {rad_interno} | {materia_desc} ({convocante} vs. {convocado})",
            cliente=convocante,
            radicado=rad_interno,
            archivo=ruta_docx,
        )
    except Exception:
        pass

    return {
        "ok": True,
        "radicado_interno": rad_interno,
        "tipo": tipo,
        "titulo": titulo,
        "convocante": convocante,
        "convocado": convocado,
        "archivo_docx": ruta_docx,
        "faltantes": faltantes,
    }

def interceptar_chat(texto):
    t = _norm(texto)
    inicio = t.lstrip("¿¡ ")
    verbos_solicitud = ("redacta", "redactar", "elabora", "elaborar", "genera", "generar", "haz", "crea", "prepara", "escribe")
    objetos_litigio = ("memorial", "impulso procesal", "pronto despacho", "demanda", "recurso", "subsanacion", "apelacion", "reposicion")
    if any(v in t for v in verbos_solicitud) and any(o in t for o in objetos_litigio):
        return None
    if re.match(
        r"^(?:que es|que significa|que debo|que necesito|como\b|explicame|"
        r"explica|cuentame|dime como|cual\b|cuales\b|por que|cuando\b|"
        r"donde\b|para que)\b",
        inicio,
    ):
        return None

    # No secuestrar memoriales, impulsos procesales, demandas ni recursos salvo mención expresa de conciliación
    claves_conc = ("conciliacion", "conciliación", "inasistencia", "no acuerdo", "no conciliable", "citacion a audiencia", "citación a audiencia", "acta de conciliacion", "acta de conciliación")
    claves_litigio = ("memorial", "impulso", "subsanacion", "subsanación", "reposicion", "reposición", "apelacion", "apelación", "sustitucion", "sustitución", "demanda", "radicado", "juzgado")
    if any(k in t for k in claves_litigio) and not any(c in t for c in claves_conc):
        return None

    disparadores = (
        "acta de conciliacion", "acta de conciliación",
        "constancia de inasistencia", "constancia de no acuerdo",
        "constancia sin acuerdo", "constancia de asunto no conciliable",
        "constancia no conciliable", "citacion a audiencia", "citación a audiencia",
        "conciliacion extrajudicial", "conciliación extrajudicial",
        "audiencia de conciliacion", "audiencia de conciliación",
    )
    verbos = ("redacta", "elabora", "genera", "haz", "crea", "prepara", "escribe")
    objetos = ("conciliacion", "conciliación", "inasistencia", "no acuerdo", "no conciliable", "citacion", "citación", "acta")

    tiene_verbo = any(re.search(rf"\b{re.escape(v)}\w*\b", t) for v in verbos)
    tiene_obj = any(re.search(rf"\b{re.escape(o)}\b", t) for o in objetos)
    if not tiene_verbo or not (any(d in t for d in disparadores) or tiene_obj):
        return None

    res = generar_documento_conciliacion(texto)
    if not res.get("ok", True):
        return res.get("mensaje", "Faltan datos de las partes para generar el documento.")
    ruta = res["archivo_docx"]
    if not os.path.isfile(ruta) or os.path.getsize(ruta) == 0:
        return "No abrí ningún archivo porque no se confirmó un DOCX válido en disco."
    try:
        plataforma.abrir(ruta)
    except Exception:
        pass

    msg = (
        f"Listo. Generé el documento con el protocolo del Centro de Conciliación USB Cartagena (Ley 2220 de 2022) y lo anoté en tu bitácora:\n"
        f"- Radicado Interno CC: {res['radicado_interno']}\n"
        f"- Documento: {res['titulo']}\n"
        f"- Convocante: {res['convocante']}\n"
        f"- Convocado(a): {res['convocado']}\n"
        f"- Archivo: {ruta}"
    )
    falt = res.get("faltantes") or []
    if falt:
        msg += "\n" + "¿Me indicas " + " y ".join(falt) + "?"
    return msg

if __name__ == "__main__":
    q = " ".join(sys.argv[1:]).strip() or "constancia de inasistencia entre Maria Perez y Carlos Gomez sobre alimentos"
    print(json.dumps(generar_documento_conciliacion(q), ensure_ascii=False, indent=2))
