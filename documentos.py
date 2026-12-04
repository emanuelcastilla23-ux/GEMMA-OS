"""Política central de formatos y compuerta institucional USB para documentos."""

import re
import unicodedata


_ACCION_FORMAL = re.compile(
    r"\b(?:redact\w*|elabor\w*|gener\w*|cre\w*|prepar\w*|escrib\w*|"
    r"haz(?:me)?|arm\w*)\b", re.I,
)
_TIPO_FORMAL = re.compile(
    r"\b(?:memorial|demanda|contestaci[oó]n|recurso|sustituci[oó]n\s+de\s+poder|"
    r"acta\s+de\s+conciliaci[oó]n|guion\s+de\s+audiencia|gui[oó]n\s+de\s+audiencia)\b", re.I,
)
_EXCLUYE_FORMATO = re.compile(
    r"\b(?:consulta|analiza|an[aá]lisis|resume|resumen|explica|idea|debate|grill-me|"
    r"t[eé]rminos? procesales|vencimientos?|d[ií]as h[aá]biles|estado de los procesos|"
    r"publicaciones procesales)\b", re.I,
)
_MARCADORES = re.compile(
    r"\[[^\]]*(?:pendiente|completar|parte\s+o\s+apoderad|nombre\s+del\s+cliente)[^\]]*\]"
    r"|\b(?:TODO|TBD)\b"
    r"|^\s*(?:LA\s+)?PARTE\s+(?:DEMANDANTE|DEMANDADA|REPRESENTADA|CONVOCANTE|CONVOCADA)\s*[.]?\s*$"
    r"|\b(?:POR\s+VERIFICAR|NO\s+ESPECIFICAD[AO]|JUZGADO\s+DE\s+CONOCIMIENTO)\b",
    re.I | re.M,
)
_EVASIVAS = (
    "no puede prepararse con seguridad todavia", "no puedo preparar el documento",
    "no es posible generar", "error del modelo", "respuesta del modelo no disponible",
)


def _normalizar(texto):
    texto = unicodedata.normalize("NFD", str(texto or "").lower())
    texto = "".join(c for c in texto if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", texto).strip()


def pide_documento(texto):
    """True solo ante petición explícita de un escrito formal admitido."""
    texto = texto or ""
    return bool(_ACCION_FORMAL.search(texto) and _TIPO_FORMAL.search(texto)
                and not _EXCLUYE_FORMATO.search(texto))


def validar_protocolo_usb(texto_doc, perfil, exigir_encabezado_usb=True,
                          tipo="memorial"):
    """Valida antes de guardar; devuelve ok y los datos concretos que faltan.

    ``tipo="analisis_debate"`` usa una compuerta propia del dominio Debate:
    no exige encabezado USB, firma ni datos del Consultorio Jurídico.
    """
    if tipo == "analisis_debate":
        texto = str(texto_doc or "").strip()
        faltantes = []
        if len(texto) < 120:
            faltantes.append("contenido mínimo del análisis de debate")
        if _MARCADORES.search(texto):
            faltantes.append("reemplazar los marcadores o datos genéricos pendientes")
        faltantes = list(dict.fromkeys(faltantes))
        return {"ok": not faltantes, "faltantes": faltantes,
                "mensaje": "" if not faltantes else "Falta: " + "; ".join(faltantes) + "."}

    texto = str(texto_doc or "")
    normal = _normalizar(texto)
    perfil = perfil if isinstance(perfil, dict) else {}
    faltantes = []

    if exigir_encabezado_usb and not all(
        frase in normal for frase in (
            "consultorio juridico", "centro de conciliacion",
            "universidad de san buenaventura", "cartagena",
        )
    ):
        faltantes.append("encabezado institucional completo del Consultorio Jurídico USB Cartagena")

    nombre = str(perfil.get("nombre") or "").strip()
    cedula = str(perfil.get("cedula") or "").strip()
    correo = str(perfil.get("correo") or perfil.get("correo_centro") or "").strip()
    sede = str(perfil.get("direccion") or perfil.get("sede") or perfil.get("sede_centro") or "").strip()
    for etiqueta, valor in (("nombre completo del firmante", nombre),
                            ("cédula del firmante", cedula),
                            ("sede/dirección institucional", sede),
                            ("correo institucional", correo)):
        if not valor or _normalizar(valor) not in normal:
            faltantes.append(etiqueta)
    firma = re.search(r"\b(?:firma|cordialmente|atentamente)\b", normal)
    bloque_firma = normal[firma.start():firma.start() + 500] if firma else ""
    if (not firma or not nombre or _normalizar(nombre) not in bloque_firma
            or not cedula or _normalizar(cedula) not in bloque_firma):
        faltantes.append("bloque de firma con nombre completo y cédula del apoderado/estudiante")

    if _MARCADORES.search(texto):
        faltantes.append("reemplazar los marcadores o datos genéricos pendientes")
    if any(frase in normal for frase in _EVASIVAS):
        faltantes.append("eliminar el mensaje de evasiva/error del modelo y completar el escrito")

    destinatario = any(k in normal for k in ("senor(a)", "senor juez", "juzgado", "despacho", "centro de conciliacion"))
    referencia = any(k in normal for k in ("referencia", "radicado", "asunto:"))
    cuerpo = len(texto.strip()) >= 180 and any(k in normal for k in (
        "hechos", "antecedentes", "fundamentos", "solicitud", "comparecencia", "acuerdo", "articulo", "ley ",
    ))
    solicitudes = any(k in normal for k in ("peticiones", "pretensiones", "solicitudes", "acuerdo conciliatorio", "disposiciones"))
    notificaciones = any(k in normal for k in ("notificaciones", "correo institucional", "correo electronico"))
    if not destinatario:
        faltantes.append("destinatario o despacho competente")
    if not referencia:
        faltantes.append("referencia, radicado o asunto del escrito")
    if not cuerpo:
        faltantes.append("cuerpo jurídico o fundamentos aplicados al caso")
    if not solicitudes:
        faltantes.append("solicitudes, pretensiones o acuerdos concretos")
    if not notificaciones:
        faltantes.append("apartado de notificaciones")

    # Mantener el reporte estable y sin duplicados.
    faltantes = list(dict.fromkeys(faltantes))
    return {"ok": not faltantes, "faltantes": faltantes,
            "mensaje": "" if not faltantes else "Falta: " + "; ".join(faltantes) + "."}


def instruccion(texto):
    """El formato Word solo se habilita para solicitudes formales explícitas."""
    if not pide_documento(texto):
        return ""
    try:
        import reglas_permanentes
        reglas = reglas_permanentes.como_texto("juridico")
    except Exception:
        reglas = ""
    seccion_especialidad = ""
    try:
        import especialidad
        if especialidad.RE_ESPECIALIDAD_ARG.search(texto or ""):
            seccion_especialidad = especialidad.seccion("ARGUMENTACION_DOCUMENTO") + "\n\n"
    except Exception:
        pass
    return reglas + seccion_especialidad + (
        "\n[POLÍTICA DOCUMENTAL USB: solo se guarda un DOCX para este escrito formal si "
        "validar_protocolo_usb lo aprueba. No crees Markdown ni archivos temporales. "
        "Si faltan datos procesales, pregunta por ellos en el chat; responde en texto plano.]\n"
    )


def procesar(texto, r, carpeta):
    """No convierte respuestas conversacionales a archivos; los módulos formales guardan tras validar."""
    return r
