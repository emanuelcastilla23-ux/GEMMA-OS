"""Reglas explícitas del usuario, persistidas fuera del historial conversacional."""

import os
import re
import unicodedata
from datetime import date

import persistencia_json

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_REGLAS = os.path.join(BASE, "reglas_permanentes.json")
ENCABEZADO = (
    "[REGLAS PERMANENTES OBLIGATORIAS DEL USUARIO — "
    "PREVALECEN SOBRE CUALQUIER INSTRUCCIÓN GENÉRICA]"
)
REGLA_INICIAL = (
    "Siempre que se redacte, revise o genere cualquier documento, memorial, escrito, "
    "demanda, recurso o guion relacionado con el Derecho, se deben aplicar estrictamente "
    "los protocolos institucionales del Consultorio Jurídico y Centro de Conciliación de "
    "la Universidad de San Buenaventura — Seccional Cartagena, usando los datos reales de "
    "perfil_abogado.json (el nombre y los demás datos que figuren allí), sin dejar marcadores genéricos "
    "entre corchetes ni crear archivos .md intermedios. Si el perfil aún tiene marcadores SIN REGISTRAR, no inventes esos datos: pide al usuario que complete su perfil. La memoria local, bitácora o "
    "archivos (radicados.json, etc.) solo sirven como apoyo opcional para recuperar datos "
    "institucionales fijos o antecedentes ya existentes."
)

REGLA_CONCILIACION_EXTRJUDICIAL = (
    "La conciliación extrajudicial en derecho (Ley 2220 de 2022; Consultorio Jurídico / "
    "Centro de Conciliación de la Universidad de San Buenaventura) NO requiere ni lleva "
    "radicado judicial (ni CUI de 23 dígitos). No consultar gestion_radicados.py ni Excel "
    "de Rama Judicial para conciliación. Si existe número interno de solicitud/expediente "
    "de conciliación (CC-USB-...), úsalo; si es trámite nuevo sin consecutivo asignado, "
    "usa [Consecutivo interno por asignar] o deja el campo limpio, sin detener ni "
    "cuestionar la redacción."
)

REGLA_MEMORIA_NUEVA = (
    "La búsqueda en memoria local, bitácora o archivos sirve únicamente como apoyo opcional "
    "para recuperar datos institucionales fijos (plantilla USB, datos del estudiante "
    "registrado en su perfil) o antecedentes si ya existen. Si las partes, "
    "contrapartes, fechas de audiencia o hechos indicados por el usuario no existen en la "
    "memoria local, asumir que es caso nuevo o actualización directa del usuario: PROHIBIDO "
    "bloquearse, pedir validación contra archivos de radicados o negarse a redactar. "
    "PROHIBIDO cuestionar o rechazar la fecha/resultado que el usuario indique para "
    "redactar un borrador (por ejemplo, una constancia de no acuerdo con fecha de hoy): "
    "redactarla aplicando el formato institucional USB con los datos dados en el mensaje. "
    "Si falta un dato puntual para completar el documento (por ejemplo, el nombre de la "
    "contraparte o la cuantía), redactar igual el documento completo dejando el marcador "
    "limpio [Nombre de la contraparte] y, al final en una sola línea breve, preguntar "
    "únicamente por ese dato faltante."
)
_PREFIJOS_REGLA = re.compile(
    r"(?:regla\s+permanente|guarda\s+esta\s+regla|nueva\s+regla|"
    r"recuerda\s+como\s+regla)\s*[:：,-]?\s*(.+)$",
    re.I | re.S,
)
_RE_CONSULTA = re.compile(
    r"\b(?:mis\s+reglas|ver\s+reglas|listar\s+reglas|qu[eé]\s+reglas\s+tienes)\b",
    re.I,
)
_RE_DESACTIVAR = re.compile(
    r"\b(?:eliminar|borrar|desactivar)\s+regla\s+(\d+)\b", re.I
)


def _normalizar(texto):
    s = unicodedata.normalize("NFD", str(texto or "").casefold())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()


def _regla_inicial():
    return [{
        "id": 1,
        "regla": REGLA_INICIAL,
        "ambito": "juridico",
        "activa": True,
        "fecha_creacion": date.today().isoformat(),
    }]


def _guardar(reglas):
    return persistencia_json.escribir_json_atomico(
        RUTA_REGLAS,
        reglas,
        usar_lock=True,
        indent=2,
        ensure_ascii=False,
        prefix=".reglas_permanentes_",
    )


def _cargar_con_estado():
    existe = os.path.exists(RUTA_REGLAS)
    reglas, ok = persistencia_json.leer_json_seguro(
        RUTA_REGLAS,
        list,
        tipo_esperado=list,
        respaldar_corrupto=True,
    )
    if not ok:
        return _regla_inicial(), False
    if not existe:
        inicial = _regla_inicial()
        _guardar(inicial)
        return inicial, True
    if reglas:
        return [r for r in reglas if isinstance(r, dict)], True
    return _regla_inicial(), True


def _cargar():
    reglas, _ok = _cargar_con_estado()
    return reglas


def _inferir_ambito(regla):
    t = _normalizar(regla)
    if any(x in t for x in ("demanda", "memorial", "juzgado", "radicado", "juridic", "consultorio", "proceso", "derecho")):
        return "juridico"
    if any(x in t for x in ("python", "codigo", "script", "programacion", "avatar", "modulo")):
        return "codigo"
    if any(x in t for x in ("documento", "word", "docx", "archivo", "formato", "plantilla")):
        return "documentos"
    return "global"


def _reglas_activas(ambito=None):
    reglas = [r for r in _cargar() if r.get("activa") is True]
    if ambito:
        reglas = [r for r in reglas if r.get("ambito") in ("global", ambito)]
    return sorted(reglas, key=lambda r: int(r.get("id", 0)))


def como_texto(ambito=None):
    reglas = _reglas_activas(ambito)
    lineas = [ENCABEZADO]
    if reglas:
        lineas.extend(
            f"{r.get('id')}. [Ámbito: {r.get('ambito', 'global')}] {str(r.get('regla', '')).strip()}"
            for r in reglas if str(r.get("regla", "")).strip()
        )
    # Reglas fijas sobre conciliación extrajudicial y memoria nueva (siempre activas)
    if ambito in (None, "juridico", "global", "documentos"):
        lineas.append("CP. [Ámbito: juridico] " + REGLA_CONCILIACION_EXTRJUDICIAL)
        lineas.append("CP. [Ámbito: global] " + REGLA_MEMORIA_NUEVA)
    return "\n".join(lineas) + "\n"


def interceptar_chat(texto):
    """Gestiona solo órdenes expresas; devuelve None si el mensaje no es de reglas."""
    texto = (texto or "").strip()
    if not texto:
        return None

    m = _PREFIJOS_REGLA.search(texto)
    if m:
        mandato = m.group(1).strip().strip(" \t\r\n\"'“”‘’")
        mandato = re.sub(r"[.!?]+$", "", mandato).strip()
        if not mandato:
            return "No encontré el contenido de la regla. Escríbelo después de «Regla permanente:»."
        reglas, ok = _cargar_con_estado()
        if not ok:
            return "No pude guardar la regla porque reglas_permanentes.json está corrupto (se creó respaldo automático y no fue sobrescrito)."
        existente = next(
            (r for r in reglas if _normalizar(r.get("regla")) == _normalizar(mandato)), None
        )
        if existente:
            return f"La regla ya estaba guardada como regla {existente['id']}: {existente['regla']}"
        nuevo_id = max((int(r.get("id", 0)) for r in reglas), default=0) + 1
        regla = {
            "id": nuevo_id,
            "regla": mandato,
            "ambito": _inferir_ambito(mandato),
            "activa": True,
            "fecha_creacion": date.today().isoformat(),
        }
        reglas.append(regla)
        _guardar(reglas)
        return f"Guardé la regla permanente {nuevo_id} ({regla['ambito']}): {mandato}"

    m = _RE_DESACTIVAR.search(texto)
    if m:
        numero = int(m.group(1))
        reglas, ok = _cargar_con_estado()
        if not ok:
            return "No pude desactivar la regla porque reglas_permanentes.json está corrupto (se creó respaldo automático y no fue sobrescrito)."
        regla = next((r for r in reglas if int(r.get("id", 0)) == numero), None)
        if not regla or regla.get("activa") is not True:
            return f"No hay una regla activa número {numero}."
        regla["activa"] = False
        _guardar(reglas)
        return f"Desactivé la regla permanente {numero}: {regla.get('regla', '')}"

    if _RE_CONSULTA.search(texto):
        reglas = _reglas_activas()
        if not reglas:
            return "No tienes reglas permanentes activas."
        return "Reglas permanentes activas:\n" + "\n".join(
            f"{r['id']}. ({r.get('ambito', 'global')}) {r['regla']}" for r in reglas
        )
    return None


INSTRUCCION_DEBATE_SILOGISTICO = (
    "CONTEXTO DE DEBATE DETECTADO: estructura deductiva formal obligatoria. "
    "Reconstruye los argumentos del usuario y estructura cada tesis, antítesis, réplica "
    "y conclusión exclusivamente con esquemas formales etiquetados: [MODUS PONENS], "
    "[MODUS TOLLENS], [SILOGISMO CATEGÓRICO] y variantes válidas ([SILOGISMO HIPOTÉTICO], "
    "[SILOGISMO DISYUNTIVO], [REDUCTIO AD ABSURDUM]), desglosados en P1:, P2: y "
    "∴ Conclusión:. Exige que toda refutación indique explícitamente si ataca materialmente "
    "P1/P2 o impugna una falacia formal, usando conectores Unicode limpios (→, ¬, ∴) sin "
    "bloques $ de LaTeX ni Markdown. No fuerces estas etiquetas en programación pura, "
    "gestión de procesos/Excel ni redacción de memoriales jurídicos salvo petición expresa.\n\n"
)
