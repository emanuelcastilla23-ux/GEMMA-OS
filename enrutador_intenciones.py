"""Clasificación determinista de intenciones para el pipeline de GEMMA OS.

Este módulo no importa los interceptores ni realiza E/S. La interfaz de chat y las
pruebas proporcionan las funciones de despacho, así que clasificar una frase es seguro.
"""

import re
import unicodedata


def _normalizar(texto):
    t = unicodedata.normalize("NFD", (texto or "").casefold())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", t).strip()


_RE_GRILL = re.compile(r"^\s*(?:/grill-me\b|grill\s*:|interr[oó]game\s*:)", re.I)
_RE_REGLA_NUEVA = re.compile(
    r"\b(?:regla\s+permanente|guarda\s+esta\s+regla|nueva\s+regla|"
    r"recuerda\s+como\s+regla)\s*[:：]",
    re.I,
)
_RE_REGLA_GESTION = re.compile(
    r"\b(?:mis\s+reglas|ver\s+reglas|listar\s+reglas|qué\s+reglas\s+tienes|"
    r"que\s+reglas\s+tienes|(?:eliminar|borrar|desactivar)\s+regla\s+\d+)\b",
    re.I,
)
_RE_GESTION_RADICADOS = re.compile(
    r"\b(?:(?:registra|registrar|agrega|agregar|anade|añade|guarda|guardar|elimina|eliminar|"
    r"borra|borrar|quita|quitar|pausa|pausar|reactiva|reactivar|vigila|vigilar|lista|listar|muestra)\b"
    r".*\b(?:radicados?|expedientes?|procesos?\s+registrados?)\b|"
    r"(?:vigila|vigilar|pausa|pausar|reactiva|reactivar)\s+(?:el\s+)?(?:proceso|expediente|radicado)\b|"
    r"cambia(?:r)?\s+el\s+alias\s+del\s+(?:radicado|proceso|expediente)\b|"
    r"muestra\s+mis\s+radicados\b)",
    re.I,
)
_RE_ACCION = re.compile(
    r"\b(?:redact\w*|elabor\w*|gener\w*|cre\w*|prepar\w*|haz\w*|"
    r"escrib\w*|present\w*|formul\w*|solicit\w*|necesit\w*|quier\w*|radic\w*)\b",
    re.I,
)
_RE_EXPLICACION = re.compile(
    r"^\s*(?:¿?\s*)?(?:que\s+es|que\s+significa|como\s+funciona|como\s+asi|"
    r"explicame|dime\s+que\s+es|por\s+que|y\s+por\s+que|que\s+dice\s+el\s+articulo)\b",
    re.I,
)

_OBJETOS_MEMORIAL = (
    "memorial", "impulso procesal", "pronto despacho", "demanda", "recurso",
    "contestacion", "sustitucion de poder", "subsanacion",
)
_CLAVES_CONCILIACION = (
    "acta de conciliacion", "acta conciliacion", "audiencia de conciliacion",
    "audiencia conciliacion", "conciliacion extrajudicial", "convocante", "convocado",
)
_CLAVES_TERMINOS = (
    "termino procesal", "terminos procesales", "computo de termino", "computo de terminos",
    "calculo de termino", "calculo de terminos", "control de terminos",
    "vencimiento de terminos", "vencimiento del proceso", "vencimientos del proceso",
    "excel de terminos", "cuadro de terminos",
    "informe de terminos", "reporte de terminos", "mis terminos", "estado de terminos",
    "estado de los terminos", "terminos rama", "plazo procesal",
)
_CLAVES_VIGILANCIA = (
    "estado de los procesos", "estado de mis procesos", "estado del proceso",
    "estado del expediente", "novedades de rama", "novedades en la rama",
    "publicaciones procesales", "publicaciones de rama",
    "que ha pasado con el proceso", "que ha pasado con los procesos",
    "verifica publicaciones", "revisar procesos", "consultar rama judicial",
)

_COMANDOS_ESTRICTOS = {"modo_interrogatorio", "reglas_permanentes"}

_RESPUESTA_SIN_MANEJADOR = {
    "generar_memorial": "No pude procesar el escrito. Indica el trámite y el nombre del cliente o radicado.",
    "conciliacion": "No pude procesar el documento de conciliación. Indica el tipo de documento y las partes.",
    "terminos_rama": "Para revisar el término, indica la fecha de notificación y los días hábiles, o pide el estado de tus términos.",
    "vigilancia_rama": "Para consultar Rama Judicial, indica el nombre del proceso o su radicado.",
    "gestion_radicados": "Indica el número de radicado o alias del proceso.",
    "modo_interrogatorio": "Grill-Me está activo; describe el asunto para iniciar la entrevista.",
    "reglas_permanentes": "No pude procesar el comando de reglas permanentes. Prueba «Mis reglas» o «Regla permanente: ...».",
}


def clasificar_intencion(texto):
    """Devuelve el módulo dueño de la consulta, o None para conversación general."""
    original = (texto or "").strip()
    t = _normalizar(original)
    if not t:
        return None

    # Comandos explícitos de control/configuración
    if _RE_REGLA_NUEVA.search(original) or _RE_REGLA_GESTION.search(t):
        return "reglas_permanentes"
    if _RE_GRILL.match(original):
        return "modo_interrogatorio"

    # Las preguntas puramente conceptuales o explicativas van al motor IA general
    if _RE_EXPLICACION.match(t):
        return None

    tiene_objeto_memorial = any(objeto in t for objeto in _OBJETOS_MEMORIAL)
    if tiene_objeto_memorial and _RE_ACCION.search(t):
        return "generar_memorial"

    if _RE_GESTION_RADICADOS.search(t) and not tiene_objeto_memorial:
        return "gestion_radicados"

    tiene_clave_conciliacion = any(clave in t for clave in _CLAVES_CONCILIACION)
    accion = bool(_RE_ACCION.search(t))
    if tiene_clave_conciliacion and not re.search(r"\b(?:memorial|impulso procesal)\b", t):
        if accion or any(clave in t for clave in ("convocante", "convocado")):
            return "conciliacion"

    if any(clave in t for clave in _CLAVES_TERMINOS):
        return "terminos_rama"
    if re.search(r"\b(?:calcula|calcular|computa|computar|registra|anota)\b", t) and re.search(
        r"\b(?:\d{1,2}|un|uno|una|dos|tres|cuatro|cinco|diez|quince|veinte|treinta)\s+dias(?:\s+habiles)?\b", t
    ):
        return "terminos_rama"

    if any(clave in t for clave in _CLAVES_VIGILANCIA):
        return "vigilancia_rama"

    if re.search(r"\b(?:estado|novedades?|publicaciones?|revisa|revisar|verifica|verificar|consulta|consultar)\b", t) and re.search(
        r"\b(?:procesos?|expedientes?|radicados?|rama judicial)\b", t
    ):
        return "vigilancia_rama"
    return None


def interceptar_chat(texto, interceptores):
    """Despacha al módulo dueño; si el interceptor cede el turno (None), deja pasar al motor IA."""
    modulo = clasificar_intencion(texto)
    if modulo is None:
        return None
    if interceptores is None:
        return None
    handler = interceptores.get(modulo)
    if handler is None:
        return _RESPUESTA_SIN_MANEJADOR.get(modulo)
    respuesta = handler(texto)
    if respuesta is not None:
        return respuesta
    # Solo comandos explícitos de modo devuelven ayuda si el handler devolvió None;
    # el resto cede el turno al motor general para no secuestrar preguntas jurídicas.
    if modulo in _COMANDOS_ESTRICTOS:
        return _RESPUESTA_SIN_MANEJADOR.get(modulo)
    return None
