"""Motor de generación de guiones de audiencia usando Gemini + plantillas procesales."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
from typing import Any
from urllib import error, request

from .reglas_procesales import (
    crear_guion_desde_plantilla,
    normalizar_jurisdiccion,
    obtener_causales_objecion,
    obtener_plantilla,
)
from .schemas import EtapaAudiencia, GuionAudiencia, PreguntaTestigo

GEMMA_OS_DIR = Path(__file__).resolve().parent.parent
DEFAULT_MODEL = os.environ.get("GEMMA_COPILOT_MODEL", "gemini-2.5-flash")
_GEMINI_FALLBACK_MODELS = (
    "gemini-2.5-flash",
    "gemini-2.0-flash",
    "gemini-2.5-flash-lite",
    "gemini-1.5-flash-latest",
)
_ENV_NOMBRES_GEMINI = ("GEMINI_API_KEY", "GOOGLE_API_KEY")
_RUTAS_ENV_CANDIDATAS = (
    GEMMA_OS_DIR / ".env",
)


def _cargar_env_en_memoria() -> None:
    """Carga variables faltantes desde GEMMA-OS/.env (solo lectura)."""
    for ruta in _RUTAS_ENV_CANDIDATAS:
        if not ruta.is_file():
            continue
        try:
            for linea in ruta.read_text(encoding="utf-8", errors="ignore").splitlines():
                linea = linea.strip()
                if not linea or linea.startswith("#") or "=" not in linea:
                    continue
                clave, valor = linea.split("=", 1)
                clave = clave.strip()
                limpio = valor.strip().strip('"').strip("'")
                if clave and limpio and not os.environ.get(clave, "").strip():
                    os.environ[clave] = limpio
        except OSError:
            continue


_cargar_env_en_memoria()


def _resumir_error_seguro(exc: Exception | str, api_key: str = "") -> str:
    """Resume un error de red/API sin exponer nunca la API key."""
    texto = str(exc or "").strip()
    if not texto:
        texto = type(exc).__name__ if isinstance(exc, Exception) else "Error desconocido"
    if api_key:
        texto = texto.replace(api_key, "***")
    texto = re.sub(r"([?&]key=)[^&\s\"']+", r"\1***", texto, flags=re.IGNORECASE)
    texto = re.sub(r"AIza[0-9A-Za-z_\-]{10,}", "***", texto)
    texto = re.sub(r"\s+", " ", texto).strip()
    return texto[:180]


def _leer_env_valor(ruta: Path, nombres: tuple[str, ...]) -> str:
    if not ruta.is_file():
        return ""
    try:
        for linea in ruta.read_text(encoding="utf-8", errors="ignore").splitlines():
            linea = linea.strip()
            if not linea or linea.startswith("#") or "=" not in linea:
                continue
            clave, valor = linea.split("=", 1)
            clave = clave.strip()
            if clave in nombres:
                limpio = valor.strip().strip('"').strip("'")
                if limpio:
                    return limpio
    except OSError:
        return ""
    return ""


def obtener_api_key() -> str:
    """Obtiene la API key de Gemini desde entorno o archivos .env en solo lectura."""
    for nombre in _ENV_NOMBRES_GEMINI:
        valor = os.environ.get(nombre, "").strip()
        if valor:
            return valor

    for ruta in _RUTAS_ENV_CANDIDATAS:
        valor = _leer_env_valor(ruta, _ENV_NOMBRES_GEMINI)
        if valor:
            os.environ.setdefault("GEMINI_API_KEY", valor)
            return valor
    return ""


def extraer_texto_pdf(ruta: str | Path, max_chars: int = 25000) -> str:
    """Extrae texto de un PDF usando pypdf o fitz (PyMuPDF) si está disponible."""
    archivo = Path(ruta)
    if not archivo.is_file():
        return ""

    partes: list[str] = []
    # 1. Intentar pypdf
    try:
        from pypdf import PdfReader  # type: ignore[import-not-found]

        reader = PdfReader(str(archivo))
        for page in reader.pages:
            texto = page.extract_text() or ""
            if texto.strip():
                partes.append(texto.strip())
            if sum(len(p) for p in partes) >= max_chars:
                break
        return "\n\n".join(partes)[:max_chars]
    except Exception:
        pass

    # 2. Respaldo con PyMuPDF (fitz) — ya disponible en ~/GEMMA-OS/venv
    try:
        import fitz  # type: ignore[import-not-found]

        with fitz.open(str(archivo)) as doc:
            for page in doc:
                texto = page.get_text("text") or ""
                if texto.strip():
                    partes.append(texto.strip())
                if sum(len(p) for p in partes) >= max_chars:
                    break
        return "\n\n".join(partes)[:max_chars]
    except Exception:
        return ""


def extraer_texto_pdfs(rutas: list[str | Path], max_chars_total: int = 40000) -> str:
    """Concatena el texto extraído de varios PDFs respetando el límite total."""
    bloques: list[str] = []
    restante = max_chars_total
    for ruta in rutas:
        if restante <= 0:
            break
        archivo = Path(ruta)
        texto = extraer_texto_pdf(archivo, max_chars=min(restante, 15000))
        if texto:
            bloque = f"### Documento: {archivo.name}\n{texto}"
            bloques.append(bloque)
            restante -= len(bloque)
    return "\n\n".join(bloques)


def construir_prompt(
    *,
    titulo: str,
    jurisdiccion: str,
    rol_procesal: str,
    radicado: str,
    hechos: str,
    testigos: list[str],
    texto_documentos: str,
) -> str:
    clave = normalizar_jurisdiccion(jurisdiccion)
    plantilla = obtener_plantilla(clave)
    etapas_base = [
        {"orden": e["orden"], "nombre": e["nombre"], "turno_principal": e["turno_principal"], "fundamento": e.get("fundamento", "")}
        for e in plantilla["etapas"]
    ]

    return (
        "Eres un abogado procesalista colombiano experto en audiencias orales. "
        "Genera un guion de audiencia estrictamente en JSON válido (sin markdown extra).\n\n"
        f"Jurisdicción: {plantilla['nombre']}\n"
        f"Normativa base: {plantilla['normativa']}\n"
        f"Título: {titulo}\n"
        f"Radicado: {radicado or 'No indicado'}\n"
        f"Rol procesal del usuario: {rol_procesal}\n"
        f"Testigos: {', '.join(testigos) if testigos else 'Por definir'}\n"
        f"Etapas de referencia: {json.dumps(etapas_base, ensure_ascii=False)}\n\n"
        f"Hechos / resumen del caso:\n{hechos or 'Sin hechos adicionales.'}\n\n"
        f"Extracto de documentos PDF:\n{texto_documentos or 'Sin PDFs cargados.'}\n\n"
        "Devuelve un objeto JSON con esta estructura exacta:\n"
        "{\n"
        '  "titulo": "string",\n'
        '  "hechos_resumen": "resumen ejecutivo de los hechos clave",\n'
        '  "observaciones": "estrategia general y riesgos probatorios",\n'
        '  "etapas": [\n'
        "    {\n"
        '      "orden": 1,\n'
        '      "nombre": "nombre de la etapa",\n'
        '      "objetivo": "qué se busca lograr",\n'
        '      "turno_principal": "Juez | Apoderado | Contraparte | Testigos",\n'
        '      "fundamento": "artículo procesal",\n'
        '      "duracion_min": 10,\n'
        '      "intervencion_sugerida": "texto guía concreto y usable en audiencia",\n'
        '      "preguntas": [\n'
        "        {\n"
        '          "testigo": "nombre del testigo",\n'
        '          "texto": "pregunta concreta no sugestiva (o de contrainterrogatorio si aplica)",\n'
        '          "objetivo": "qué hecho prueba",\n'
        '          "tipo": "directo",\n'
        '          "orden": 1,\n'
        '          "alerta_objecion": "riesgo de objeción si existe"\n'
        "        }\n"
        "      ]\n"
        "    }\n"
        "  ]\n"
        "}"
    )


def _limpiar_json_texto(texto: str) -> str:
    limpio = texto.strip()
    bloque = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", limpio, flags=re.IGNORECASE)
    if bloque:
        limpio = bloque.group(1).strip()
    elif limpio.startswith("```"):
        limpio = re.sub(r"^```(?:json)?\s*", "", limpio, flags=re.IGNORECASE)
        limpio = re.sub(r"\s*```$", "", limpio)
    inicio = limpio.find("{")
    fin = limpio.rfind("}")
    if inicio != -1 and fin > inicio:
        limpio = limpio[inicio : fin + 1]
    return limpio.strip()


def _normalizar_modelo_gemini(model: str) -> str:
    """Normaliza el ID de modelo para la API REST v1beta de Gemini."""
    limpio = str(model or DEFAULT_MODEL).strip()
    for prefijo in ("models/", "google/"):
        if limpio.lower().startswith(prefijo):
            limpio = limpio[len(prefijo):]
    return limpio or "gemini-2.5-flash"


def _importar_motor_gemma_os() -> Any:
    """Importa el módulo nativo `motor` de GEMMA-OS."""
    ruta_str = str(GEMMA_OS_DIR)
    if GEMMA_OS_DIR.is_dir() and ruta_str not in sys.path:
        sys.path.insert(0, ruta_str)
    import motor  # type: ignore[import-not-found]

    return motor


def _llamar_gemma_os(
    prompt: str,
    *,
    modo_forzado: str | None = None,
    solo_lectura: bool = False,
) -> tuple[dict[str, Any], str]:
    """Invoca el motor de IA ya configurado en GEMMA-OS y devuelve (json_dict, origen)."""
    motor_mod = _importar_motor_gemma_os()
    responder_fn = getattr(motor_mod, "responder", None)
    if not callable(responder_fn):
        raise RuntimeError("GEMMA-OS/motor.py no expone la función responder().")

    modo_fn = getattr(motor_mod, "modo", None)
    motor_nombre = str(
        modo_forzado or (modo_fn() if callable(modo_fn) else "auto")
    ).strip() or "auto"

    res = responder_fn(prompt, modo_forzado=modo_forzado, solo_lectura=solo_lectura)
    rc = getattr(res, "returncode", 1)
    out = str(getattr(res, "stdout", "") or "").strip()
    err = str(getattr(res, "stderr", "") or "").strip()
    marcas_error = (
        "No pude obtener una respuesta",
        "no están disponibles ahora",
        "no pudieron generar una respuesta",
        "Error del motor:",
    )
    if rc != 0 or not out or any(m in out for m in marcas_error):
        detalle = err or out or f"returncode={rc}"
        raise RuntimeError(f"GEMMA-OS ({motor_nombre}) no respondió: {detalle[:160]}")

    texto_json = _limpiar_json_texto(out)
    resultado = json.loads(texto_json)
    if not isinstance(resultado, dict):
        raise RuntimeError(f"GEMMA-OS ({motor_nombre}) no devolvió un objeto JSON válido.")
    return resultado, f"gemma-os:{motor_nombre}"


def _llamar_gemini_rest(prompt: str, api_key: str, model: str, timeout: int = 45) -> dict[str, Any]:
    primario = _normalizar_modelo_gemini(model)
    candidatos_modelo = [primario] + [m for m in _GEMINI_FALLBACK_MODELS if m != primario]
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.25,
            "responseMimeType": "application/json",
        },
    }
    data = json.dumps(payload).encode("utf-8")
    cuerpo: dict[str, Any] | None = None
    ultimo_error: Exception | None = None

    for mod_actual in candidatos_modelo:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{mod_actual}:generateContent"
        )
        req = request.Request(
            url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
            },
            method="POST",
        )
        try:
            with request.urlopen(req, timeout=timeout) as resp:
                cuerpo = json.loads(resp.read().decode("utf-8"))
            break
        except error.HTTPError as exc:
            ultimo_error = exc
            if exc.code == 404:
                continue
            raise

    if cuerpo is None:
        if ultimo_error is not None:
            raise ultimo_error
        raise RuntimeError("No se pudo obtener respuesta de Gemini REST.")

    candidatos = cuerpo.get("candidates") or []
    if not candidatos:
        raise RuntimeError("Gemini no devolvió candidatos en la respuesta.")
    partes = (candidatos[0].get("content") or {}).get("parts") or []
    if not partes or "text" not in partes[0]:
        raise RuntimeError("Respuesta de Gemini sin texto útil.")

    texto_json = _limpiar_json_texto(partes[0]["text"])
    resultado = json.loads(texto_json)
    if not isinstance(resultado, dict):
        raise RuntimeError("Gemini no devolvió un objeto JSON válido.")
    return resultado


def generar_guion(
    *,
    titulo: str,
    jurisdiccion: str,
    rol_procesal: str,
    radicado: str = "",
    hechos: str = "",
    testigos: list[str] | None = None,
    rutas_pdf: list[str | Path] | None = None,
    model: str | None = None,
    api_key: str | None = None,
    permitir_respaldo: bool = True,
    usar_gemma_os: bool | None = None,
) -> GuionAudiencia:
    """Genera un GuionAudiencia priorizando GEMMA-OS, luego Gemini REST y por último plantilla local."""
    clave_jur = normalizar_jurisdiccion(jurisdiccion)
    lista_testigos = [t.strip() for t in (testigos or []) if t.strip()]
    lista_pdfs = [str(p) for p in (rutas_pdf or []) if str(p).strip()]
    texto_docs = extraer_texto_pdfs(lista_pdfs) if lista_pdfs else ""
    modelo_final = _normalizar_modelo_gemini(model or DEFAULT_MODEL)
    key_final = (api_key if api_key is not None else obtener_api_key()).strip()
    intentar_gemma_os = (api_key is None) if usar_gemma_os is None else bool(usar_gemma_os)

    prompt = construir_prompt(
        titulo=titulo,
        jurisdiccion=clave_jur,
        rol_procesal=rol_procesal,
        radicado=radicado,
        hechos=hechos,
        testigos=lista_testigos,
        texto_documentos=texto_docs,
    )

    respuesta: dict[str, Any] | None = None
    origen_usado = "offline"
    modelo_usado = modelo_final
    errores: list[str] = []

    # Prioridad #1: motor ya configurado en GEMMA-OS
    if intentar_gemma_os:
        try:
            respuesta, origen_usado = _llamar_gemma_os(prompt)
            modelo_usado = origen_usado
        except Exception as exc:
            errores.append(f"GEMMA-OS: {_resumir_error_seguro(exc)}")

    # Prioridad #2: fallback REST con GEMINI_API_KEY
    if respuesta is None and key_final:
        try:
            respuesta = _llamar_gemini_rest(prompt, key_final, modelo_final)
            origen_usado = "gemini"
            modelo_usado = modelo_final
        except (error.URLError, error.HTTPError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
            errores.append(f"Gemini ({modelo_final}): {_resumir_error_seguro(exc, key_final)}")
    elif respuesta is None and not key_final:
        errores.append("Sin GEMINI_API_KEY configurada")

    # Prioridad #3: plantilla offline
    if respuesta is None:
        detalle = " | ".join(errores) or "Sin motores IA disponibles"
        if not permitir_respaldo:
            raise RuntimeError(detalle)
        return crear_guion_desde_plantilla(
            titulo=titulo,
            jurisdiccion=clave_jur,
            rol_procesal=rol_procesal,
            radicado=radicado,
            hechos_resumen=hechos,
            testigos=lista_testigos,
            documentos_fuente=lista_pdfs,
            observaciones=(
                f"Respaldo local ({detalle}): se creó un borrador estructurado con la "
                "plantilla procesal colombiana para edición manual."
            ),
        )

    etapas_raw = respuesta.get("etapas") or []
    etapas = [
        EtapaAudiencia.from_dict(e)
        for e in etapas_raw
        if isinstance(e, dict)
    ]
    if not etapas:
        guion_base = crear_guion_desde_plantilla(
            titulo=titulo,
            jurisdiccion=clave_jur,
            rol_procesal=rol_procesal,
            radicado=radicado,
            hechos_resumen=hechos,
            testigos=lista_testigos,
            documentos_fuente=lista_pdfs,
        )
        etapas = guion_base.etapas

    # Asegurar preguntas tipadas si vinieron vacías con testigos definidos
    for etapa in etapas:
        if not etapa.preguntas and isinstance(etapa.preguntas, list):
            etapa.preguntas = [
                p for p in etapa.preguntas if isinstance(p, PreguntaTestigo)
            ]

    return GuionAudiencia(
        titulo=str(respuesta.get("titulo") or titulo).strip() or f"Audiencia {clave_jur.capitalize()}",
        jurisdiccion=clave_jur,
        rol_procesal=rol_procesal.strip() or "Apoderado",
        radicado=radicado.strip(),
        hechos_resumen=str(respuesta.get("hechos_resumen") or hechos).strip(),
        testigos=lista_testigos,
        documentos_fuente=lista_pdfs,
        etapas=etapas,
        alertas_objecion=obtener_causales_objecion(clave_jur),
        observaciones=str(respuesta.get("observaciones") or "").strip(),
        modelo_ia=modelo_usado,
        origen=origen_usado,
    )


MAX_HISTORIAL_SALA = 15

_STOPWORDS_ES = frozenset({
    "para", "como", "pero", "sobre", "entre", "desde", "hasta", "donde",
    "cuando", "quien", "quienes", "esta", "este", "estos", "estas", "esos",
    "esas", "aqui", "aquí", "alla", "allá", "usted", "ustedes", "ellos",
    "ellas", "nosotros", "haber", "tener", "hacer", "decir", "puede",
    "puedo", "seria", "sería", "habia", "había", "estaba", "estuvo",
    "fueron", "sido", "tiene", "tengo", "hizo", "dijo", "dice", "porque",
    "aunque", "todo", "todos", "toda", "todas", "algo", "nada", "mucho",
    "poco", "otro", "otra", "otros", "otras", "mismo", "misma", "antes",
    "despues", "después", "ahora", "luego", "entonces", "tambien", "también",
    "solo", "sólo", "bien", "claro", "senor", "señor", "señora", "señoria",
    "señoría", "juez", "testigo", "contraparte", "etapa", "audiencia",
})

_NEGACIONES_ES = (
    "no ", "nunca", "jamás", "jamas", "tampoco", "ningún", "ningun",
    "ninguno", "ninguna", "falso", "niego", "negó", "nego",
)


def _normalizar_rol_interviniente(rol: str) -> str:
    """Normaliza el rol de quien interviene a uno de: Contraparte, Testigo, Juez, Tú o ''."""
    limpio = str(rol or "").strip().lower()
    if not limpio:
        return ""
    if "juez" in limpio or "jueza" in limpio or "magistrad" in limpio or "despacho" in limpio:
        return "Juez"
    if "testigo" in limpio or "perito" in limpio or "declarant" in limpio:
        return "Testigo"
    if "contraparte" in limpio or "fiscal" in limpio or "demandad" in limpio or "opositor" in limpio:
        return "Contraparte"
    if limpio in ("tú", "tu", "yo", "mic", "microfono", "micrófono") or "micrófono" in limpio or "microfono" in limpio or "(tú)" in limpio or "(tu)" in limpio:
        return "Tú"
    return str(rol).strip()


def _normalizar_historial_sala(
    historial_sala: list[dict[str, Any] | str] | None,
    limite: int = MAX_HISTORIAL_SALA,
) -> list[dict[str, str]]:
    """Convierte historial_sala a una ventana acotada de los últimos `limite` turnos."""
    if not historial_sala:
        return []
    turnos: list[dict[str, str]] = []
    for item in historial_sala:
        if isinstance(item, dict):
            texto = str(item.get("texto_limpio") or item.get("texto") or "").strip()
            if not texto:
                continue
            rol = _normalizar_rol_interviniente(
                str(item.get("rol") or item.get("rol_interviniente") or "")
            )
            etapa = str(item.get("etapa") or "Audiencia").strip()
            turnos.append({"rol": rol or "Sala", "etapa": etapa, "texto": texto})
        elif isinstance(item, str) and item.strip():
            turnos.append({"rol": "Sala", "etapa": "Audiencia", "texto": item.strip()})
    return turnos[-limite:] if limite > 0 else turnos


def _formatear_historial_sala(turnos: list[dict[str, str]]) -> str:
    """Formatea la memoria viva de sala como líneas `[ROL | Etapa]: texto`."""
    if not turnos:
        return "Sin intervenciones previas registradas en esta sesión."
    return "\n".join(
        f"[{t['rol'].upper()} | {t['etapa']}]: {t['texto']}" for t in turnos
    )


def _normativa_etiqueta(clave_jur: str) -> str:
    plantilla = obtener_plantilla(clave_jur)
    return f"{plantilla.get('nombre', clave_jur)} ({plantilla.get('normativa', 'Normativa procesal colombiana')})"


def _extraer_contexto_guion(
    guion: GuionAudiencia | dict[str, Any] | None,
    jurisdiccion: str = "",
) -> dict[str, Any]:
    """Extrae la ficha compacta del caso desde `guion` (objeto o dict)."""
    hechos = ""
    rol_usuario = "Apoderado"
    testigos: list[str] = []
    titulo = ""
    jur_raw = jurisdiccion
    if isinstance(guion, GuionAudiencia):
        titulo = guion.titulo
        hechos = guion.hechos_resumen
        rol_usuario = guion.rol_procesal or rol_usuario
        testigos = [t for t in guion.testigos if str(t).strip()]
        jur_raw = jur_raw or guion.jurisdiccion
    elif isinstance(guion, dict):
        titulo = str(guion.get("titulo") or "")
        hechos = str(guion.get("hechos_resumen") or "")
        rol_usuario = str(guion.get("rol_procesal") or rol_usuario)
        testigos = [str(t).strip() for t in (guion.get("testigos") or []) if str(t).strip()]
        jur_raw = jur_raw or str(guion.get("jurisdiccion") or "")
    clave_jur = normalizar_jurisdiccion(jur_raw or "civil")
    return {
        "titulo": titulo.strip(),
        "jurisdiccion": clave_jur,
        "normativa": _normativa_etiqueta(clave_jur),
        "rol_usuario": rol_usuario.strip() or "Apoderado",
        "hechos": hechos.strip(),
        "testigos": testigos,
    }


def _bloque_identidad_y_ficha(
    ctx: dict[str, Any],
    etapa_texto: str,
    objetivo_etapa: str,
    turnos_sala: list[dict[str, str]],
) -> str:
    """Construye el bloque de identidad táctica, ficha del caso y memoria de sala."""
    testigos_txt = ", ".join(ctx["testigos"]) if ctx["testigos"] else "No especificados"
    return (
        "IDENTIDAD Y FUNCIÓN:\n"
        "Eres un copiloto táctico de litigio colombiano en tiempo real dentro de una audiencia oral. "
        "Sé conciso, procesalmente exacto y cero relleno: cada palabra debe servir para decidir o hablar ya.\n\n"
        "FICHA DEL CASO:\n"
        f"- Jurisdicción y normativa: {ctx['normativa']}\n"
        f"- Rol procesal del usuario: {ctx['rol_usuario']}\n"
        f"- Etapa actual: {etapa_texto}\n"
        f"- Objetivo de la etapa actual: {objetivo_etapa or 'No especificado'}\n"
        f"- Testigos: {testigos_txt}\n"
        f"- Hechos / contexto clave: {ctx['hechos'] or 'No especificado'}\n\n"
        f"MEMORIA VIVA DE SALA (últimos {len(turnos_sala)} turnos):\n"
        f"{_formatear_historial_sala(turnos_sala)}\n"
    )


def _tokens_contenido(texto: str) -> set[str]:
    palabras = re.findall(r"[a-záéíóúñ]{4,}", texto.lower())
    return {p for p in palabras if p not in _STOPWORDS_ES}


def _tiene_negacion(texto: str) -> bool:
    tl = f"{texto.lower()} "
    return any(n in tl for n in _NEGACIONES_ES)


def _numeros_en_texto(texto: str) -> set[str]:
    return set(re.findall(r"\b\d+(?:[.,:/-]\d+)*\b", texto))


def _detectar_contradiccion_historial(
    texto_actual: str,
    rol_actual: str,
    turnos_sala: list[dict[str, str]],
) -> dict[str, str] | None:
    """Detecta cambios de polaridad o de cifras/fechas frente a un turno previo del mismo rol."""
    if not turnos_sala or not rol_actual:
        return None
    actual_norm = texto_actual.strip().lower()
    tokens_act = _tokens_contenido(texto_actual)
    if not tokens_act:
        return None
    neg_act = _tiene_negacion(texto_actual)
    nums_act = _numeros_en_texto(texto_actual)

    for prev in reversed(turnos_sala):
        if _normalizar_rol_interviniente(prev["rol"]) != rol_actual:
            continue
        prev_txt = prev["texto"].strip()
        if not prev_txt or prev_txt.lower() == actual_norm:
            continue
        tokens_prev = _tokens_contenido(prev_txt)
        comunes = tokens_act & tokens_prev
        if not comunes:
            continue
        neg_prev = _tiene_negacion(prev_txt)
        nums_prev = _numeros_en_texto(prev_txt)

        if neg_act != neg_prev and (len(comunes) >= 2 or (len(comunes) >= 1 and (nums_act or nums_prev))):
            return {
                "prev_texto": prev_txt,
                "prev_etapa": prev["etapa"],
                "motivo": f"cambio de afirmación/negación sobre {', '.join(sorted(comunes)[:3])}",
            }
        if nums_act and nums_prev and nums_act != nums_prev and len(comunes) >= 1:
            return {
                "prev_texto": prev_txt,
                "prev_etapa": prev["etapa"],
                "motivo": (
                    f"cambio en dato numérico/fecha ({', '.join(sorted(nums_prev)[:2])} "
                    f"→ {', '.join(sorted(nums_act)[:2])})"
                ),
            }
    return None


def _evaluar_heuristica_en_vivo(
    *,
    texto_evento: str,
    etapa_texto: str,
    jurisdiccion: str,
    hechos_resumen: str = "",
    rol_interviniente: str = "",
    objetivo_etapa: str = "",
    historial_sala: list[dict[str, str]] | None = None,
    detalle_error: str = "Sin GEMINI_API_KEY configurada",
) -> dict[str, Any]:
    """Respaldo heurístico local determinista consciente del rol y de historial_sala."""
    t = texto_evento.strip()
    tl = t.lower()
    rol = _normalizar_rol_interviniente(rol_interviniente)
    causales = obtener_causales_objecion(jurisdiccion)
    fund_default = causales[0].fundamento if causales else "Normativa procesal colombiana vigente"
    turnos = _normalizar_historial_sala(historial_sala)

    # Detección de patrones de objeción
    def _buscar_causal(*claves: str) -> tuple[str, str]:
        for c in causales:
            blob = f"{c.codigo} {c.nombre} {c.descripcion}".lower()
            if any(k in blob for k in claves):
                return c.nombre, c.fundamento
        return ("Objeción procesal", fund_default)

    # Rol Juez: NUNCA sugerir objetar al juez; registrar orden / decisión procesal
    if rol == "Juez":
        siguiente = (
            f"Cumplir la orden en la etapa «{etapa_texto}» y preparar la siguiente intervención"
            + (f" ({objetivo_etapa})." if objetivo_etapa else ".")
        )
        return {
            "tipo": "orden",
            "hay_objecion": False,
            "hay_reajuste": False,
            "severidad": "baja",
            "causal": "Orden / Decisión procesal",
            "fundamento": "Dirección de la audiencia",
            "frase_juez": "",
            "pregunta_sugerida": siguiente,
            "explicacion": f"Decisión registrada del despacho: «{t[:140]}». Siguiente paso: {siguiente}",
            "origen": "offline",
            "detalle_error": detalle_error,
            "etapa": etapa_texto,
            "jurisdiccion": jurisdiccion,
            "rol_interviniente": rol,
        }

    # Revisión de contradicción contra turnos previos del mismo rol en memoria viva de sala
    if rol == "Testigo":
        contra_hist = _detectar_contradiccion_historial(t, rol, turnos)
        if contra_hist is not None:
            cita = contra_hist["prev_texto"][:110]
            etapa_prev = contra_hist["prev_etapa"]
            return {
                "tipo": "contradiccion",
                "hay_objecion": False,
                "hay_reajuste": True,
                "severidad": "alta",
                "causal": "Contradicción con intervención previa",
                "fundamento": "Impugnación de credibilidad (memoria de sala)",
                "frase_juez": "",
                "pregunta_sugerida": (
                    f"{rol}, hace un momento en «{etapa_prev}» usted afirmó «{cita}» "
                    f"y ahora señala «{t[:90]}». ¿Cuál de las dos versiones es la verdadera?"
                ),
                "explicacion": (
                    f"Posible contradicción detectada frente a turno previo de {rol} "
                    f"({contra_hist['motivo']})."
                ),
                "origen": "offline",
            "detalle_error": detalle_error,
                "etapa": etapa_texto,
                "jurisdiccion": jurisdiccion,
                "rol_interviniente": rol,
            }

    # Rol Tú: evaluar brevemente si cubre el objetivo de la etapa actual
    if rol == "Tú":
        cubre = bool(objetivo_etapa) and any(
            w in tl for w in re.findall(r"\w{4,}", objetivo_etapa.lower())
        )
        if not objetivo_etapa:
            cubre = len(t.split()) >= 4
        msg = (
            f"Tu intervención se alinea con el objetivo de «{etapa_texto}»."
            if cubre
            else f"Conviene precisar cómo tu intervención aporta al objetivo de «{etapa_texto}»"
            + (f": {objetivo_etapa}." if objetivo_etapa else ".")
        )
        return {
            "tipo": "evaluacion",
            "hay_objecion": False,
            "hay_reajuste": not cubre,
            "severidad": "baja",
            "causal": "Cobertura del objetivo de la etapa" if cubre else "Ajuste sugerido en tu intervención",
            "fundamento": etapa_texto,
            "frase_juez": "",
            "pregunta_sugerida": "" if cubre else f"Enfoca tu pregunta directamente en: {objetivo_etapa or etapa_texto}.",
            "explicacion": msg,
            "origen": "offline",
            "detalle_error": detalle_error,
            "etapa": etapa_texto,
            "jurisdiccion": jurisdiccion,
            "rol_interviniente": rol,
        }

    # Rol Testigo: priorizar contradicciones y repregunta / reajuste
    if rol == "Testigo":
        claves_contra = (
            "no recuerdo",
            "no estoy seguro",
            "creo que",
            "antes dije",
            "en realidad no",
            "me equivoqué",
            "contradic",
            "otra fecha",
            "distinto",
            "nunca",
            "no estuve",
            "falso",
        )
        if any(p in tl for p in claves_contra):
            pista = f" respecto a «{t[:70]}»" if t else ""
            return {
                "tipo": "contradiccion",
                "hay_objecion": False,
                "hay_reajuste": True,
                "severidad": "alta",
                "causal": "Contradicción o imprecisión del testigo",
                "fundamento": "Impugnación de credibilidad y precisión probatoria",
                "frase_juez": "",
                "pregunta_sugerida": (
                    f"Testigo, para precisar el registro{pista}: ¿qué circunstancia exacta de "
                    "tiempo, modo y lugar respalda lo que acaba de afirmar?"
                ),
                "explicacion": (
                    "Posible contradicción con los hechos del guion"
                    + (f" ({hechos_resumen[:80]}...)." if hechos_resumen else ".")
                ),
                "origen": "offline",
            "detalle_error": detalle_error,
                "etapa": etapa_texto,
                "jurisdiccion": jurisdiccion,
                "rol_interviniente": rol,
            }

        return {
            "tipo": "reajuste",
            "hay_objecion": False,
            "hay_reajuste": True,
            "severidad": "baja",
            "causal": "Seguimiento al testimonio",
            "fundamento": "Control probatorio en interrogatorio",
            "frase_juez": "",
            "pregunta_sugerida": (
                f"¿Puede precisar la fuente directa de lo afirmado sobre «{t[:60]}» "
                "y si existe documento o testigo que lo confirme?"
            ),
            "explicacion": "No se detecta contradicción abierta; se sugiere repregunta de corroboración.",
            "origen": "offline",
            "detalle_error": detalle_error,
            "etapa": etapa_texto,
            "jurisdiccion": jurisdiccion,
            "rol_interviniente": rol,
        }

    # Rol Contraparte o sin rol (compatibilidad previa): priorizar detección de objeciones
    if any(p in tl for p in ("no es cierto que", "¿verdad que", "verdad que", "cierto que usted", "díganos si es verdad")):
        nombre, fund = _buscar_causal("sugestiv", "inductiv")
        return {
            "tipo": "objecion",
            "hay_objecion": True,
            "hay_reajuste": False,
            "severidad": "alta",
            "causal": nombre if nombre != "Objeción procesal" else "Pregunta sugestiva",
            "fundamento": fund,
            "frase_juez": "Objeción, señoría: pregunta sugestiva que induce la respuesta del testigo.",
            "pregunta_sugerida": "",
            "explicacion": "La formulación sugiere directamente la respuesta esperada.",
            "origen": "offline",
            "detalle_error": detalle_error,
            "etapa": etapa_texto,
            "jurisdiccion": jurisdiccion,
            "rol_interviniente": rol,
        }

    if any(p in tl for p in ("me contaron", "escuché decir", "dicen que", "un vecino dijo", "le dijeron que", "de oídas", "rumor")):
        nombre, fund = _buscar_causal("referencia", "oidas", "oídas", "especul")
        return {
            "tipo": "objecion",
            "hay_objecion": True,
            "hay_reajuste": False,
            "severidad": "alta",
            "causal": nombre if nombre != "Objeción procesal" else "Testimonio de referencia / rumor",
            "fundamento": fund,
            "frase_juez": "Objeción, señoría: el testigo declara sobre hechos que no le constan personalmente.",
            "pregunta_sugerida": "",
            "explicacion": "El relato se basa en dichos de terceros sin percepción directa.",
            "origen": "offline",
            "detalle_error": detalle_error,
            "etapa": etapa_texto,
            "jurisdiccion": jurisdiccion,
            "rol_interviniente": rol,
        }

    if any(p in tl for p in ("suponga", "imagínese", "qué habría pasado", "si hubiera", "hipotéticamente", "cree que")):
        nombre, fund = _buscar_causal("especul", "conclus", "hipot")
        return {
            "tipo": "objecion",
            "hay_objecion": True,
            "hay_reajuste": False,
            "severidad": "media",
            "causal": nombre if nombre != "Objeción procesal" else "Pregunta especulativa",
            "fundamento": fund,
            "frase_juez": "Objeción, señoría: pregunta especulativa que pide al testigo conjeturas.",
            "pregunta_sugerida": "",
            "explicacion": "Solicita opiniones o hipótesis ajenas a los hechos percibidos.",
            "origen": "offline",
            "detalle_error": detalle_error,
            "etapa": etapa_texto,
            "jurisdiccion": jurisdiccion,
            "rol_interviniente": rol,
        }

    if any(p in tl for p in ("siempre", "nunca", "por qué usted mintió", "por qué engaña", "deje de evadir", "responda sí o no")):
        nombre, fund = _buscar_causal("capcios", "argumentat", "compuest")
        return {
            "tipo": "objecion",
            "hay_objecion": True,
            "hay_reajuste": False,
            "severidad": "alta",
            "causal": nombre if nombre != "Objeción procesal" else "Pregunta capciosa o argumentativa",
            "fundamento": fund,
            "frase_juez": "Objeción, señoría: pregunta capciosa que induce a error o coacciona al testigo.",
            "pregunta_sugerida": "",
            "explicacion": "Introduce premisas no probadas o tono argumentativo.",
            "origen": "offline",
            "detalle_error": detalle_error,
            "etapa": etapa_texto,
            "jurisdiccion": jurisdiccion,
            "rol_interviniente": rol,
        }

    if any(p in tl for p in ("ya se respondió", "otra vez", "repetida", "insisto en que diga", "irrelevante", "nada que ver")):
        nombre, fund = _buscar_causal("repetitiv", "impertinent", "conduc")
        return {
            "tipo": "objecion",
            "hay_objecion": True,
            "hay_reajuste": False,
            "severidad": "media",
            "causal": nombre if nombre != "Objeción procesal" else "Pregunta repetitiva o impertinente",
            "fundamento": fund,
            "frase_juez": "Objeción, señoría: pregunta repetitiva o impertinente frente al objeto del litigio.",
            "pregunta_sugerida": "",
            "explicacion": "Reitera hechos ya absueltos o se aparta del tema de prueba.",
            "origen": "offline",
            "detalle_error": detalle_error,
            "etapa": etapa_texto,
            "jurisdiccion": jurisdiccion,
            "rol_interviniente": rol,
        }

    # Detección de contradicción / reajuste de pregunta
    if any(p in tl for p in ("no recuerdo", "no estoy seguro", "creo que", "antes dije", "en realidad no", "me equivoqué", "contradic", "otra fecha", "distinto")):
        pista = f" respecto a «{t[:70]}»" if t else ""
        return {
            "tipo": "contradiccion",
            "hay_objecion": False,
            "hay_reajuste": True,
            "severidad": "media",
            "causal": "Contradicción o imprecisión del testigo",
            "fundamento": "Impugnación de credibilidad y precisión probatoria",
            "frase_juez": "",
            "pregunta_sugerida": (
                f"Testigo, para precisar el registro{pista}: ¿qué circunstancia exacta de "
                "tiempo, modo y lugar respalda lo que acaba de afirmar?"
            ),
            "explicacion": (
                "Se detectó imprecisión o posible contradicción frente al hilo del caso"
                + (f" ({hechos_resumen[:60]}...)." if hechos_resumen else ".")
            ),
            "origen": "offline",
            "detalle_error": detalle_error,
            "etapa": etapa_texto,
            "jurisdiccion": jurisdiccion,
            "rol_interviniente": rol,
        }

    # Detección de contradicción contra turnos previos de Contraparte / rol en memoria viva
    if rol == "Contraparte":
        contra_hist = _detectar_contradiccion_historial(t, rol, turnos)
        if contra_hist is not None:
            cita = contra_hist["prev_texto"][:110]
            etapa_prev = contra_hist["prev_etapa"]
            return {
                "tipo": "contradiccion",
                "hay_objecion": False,
                "hay_reajuste": True,
                "severidad": "alta",
                "causal": "Contradicción con intervención previa",
                "fundamento": "Impugnación de credibilidad (memoria de sala)",
                "frase_juez": "",
                "pregunta_sugerida": (
                    f"Señoría, la contraparte sostuvo en «{etapa_prev}» «{cita}», "
                    f"lo que contradice su afirmación actual: «{t[:90]}»."
                ),
                "explicacion": (
                    f"Posible contradicción detectada frente a turno previo de {rol} "
                    f"({contra_hist['motivo']})."
                ),
                "origen": "offline",
            "detalle_error": detalle_error,
                "etapa": etapa_texto,
                "jurisdiccion": jurisdiccion,
                "rol_interviniente": rol,
            }

    return {
        "tipo": "ninguna",
        "hay_objecion": False,
        "hay_reajuste": False,
        "severidad": "baja",
        "causal": "",
        "fundamento": "",
        "frase_juez": "",
        "pregunta_sugerida": "",
        "explicacion": "Sin causal evidente de objeción ni contradicción.",
        "origen": "offline",
        "detalle_error": detalle_error,
        "etapa": etapa_texto,
        "jurisdiccion": jurisdiccion,
        "rol_interviniente": rol,
    }


def evaluar_intervencion_en_vivo(
    guion: GuionAudiencia | dict[str, Any] | None,
    etapa_actual: EtapaAudiencia | str | None,
    texto_evento: str,
    jurisdiccion: str = "",
    rol_interviniente: str = "",
    historial_sala: list[dict[str, Any] | str] | None = None,
    *,
    model: str | None = None,
    api_key: str | None = None,
    usar_gemma_os: bool | None = None,
) -> dict[str, Any]:
    """Evalúa en tiempo real una intervención de audiencia según el rol y la memoria de sala.

    Prioridad: #1 GEMMA-OS (`motor.responder`), #2 Gemini REST, #3 heurística offline.
    """
    ctx = _extraer_contexto_guion(guion, jurisdiccion)
    clave_jur = ctx["jurisdiccion"]
    hechos = ctx["hechos"]

    objetivo_etapa = ""
    if isinstance(etapa_actual, EtapaAudiencia):
        etapa_texto = etapa_actual.nombre
        objetivo_etapa = etapa_actual.objetivo
    else:
        etapa_texto = str(etapa_actual or "Audiencia en curso").strip()

    rol_norm = _normalizar_rol_interviniente(rol_interviniente)
    turnos_sala = _normalizar_historial_sala(historial_sala, limite=MAX_HISTORIAL_SALA)
    evento = (texto_evento or "").strip()
    if not evento:
        return {
            "tipo": "ninguna",
            "hay_objecion": False,
            "hay_reajuste": False,
            "severidad": "baja",
            "causal": "",
            "fundamento": "",
            "frase_juez": "",
            "pregunta_sugerida": "",
            "explicacion": "Texto de evento vacío.",
            "origen": "offline",
            "detalle_error": "Texto de evento vacío",
            "etapa": etapa_texto,
            "jurisdiccion": clave_jur,
            "rol_interviniente": rol_norm,
        }

    key_final = (api_key if api_key is not None else obtener_api_key()).strip()
    modelo_final = _normalizar_modelo_gemini(model or DEFAULT_MODEL)
    intentar_gemma_os = (api_key is None) if usar_gemma_os is None else bool(usar_gemma_os)

    if not intentar_gemma_os and not key_final:
        return _evaluar_heuristica_en_vivo(
            texto_evento=evento,
            etapa_texto=etapa_texto,
            jurisdiccion=clave_jur,
            hechos_resumen=hechos,
            rol_interviniente=rol_norm,
            objetivo_etapa=objetivo_etapa,
            historial_sala=turnos_sala,
            detalle_error="Sin GEMINI_API_KEY configurada",
        )

    instruccion_rol = {
        "Contraparte": (
            "ROL ACTUAL: Contraparte. Prioriza detectar objeciones procesales (sugestiva, capciosa, "
            "impertinente, repetitiva, referencia) y contradicciones frente a la memoria de sala; "
            "redacta `frase_juez` lista para decir al juez."
        ),
        "Testigo": (
            "ROL ACTUAL: Testigo. Contrasta esta declaración con los hechos del guion y con turnos "
            "previos en MEMORIA VIVA DE SALA para detectar contradicciones y proponer una repregunta "
            "o reajuste inmediato en `pregunta_sugerida`."
        ),
        "Juez": (
            "ROL ACTUAL: Juez. Registra la orden o decisión procesal y el siguiente paso recomendado. "
            "NUNCA sugieras objetar al juez (`hay_objecion` DEBE ser false y `frase_juez` vacío)."
        ),
        "Tú": (
            "ROL ACTUAL: Tú (el abogado usuario). Evalúa brevemente si la pregunta o intervención cubre "
            "el objetivo de la etapa actual (`tipo: 'evaluacion'`, `hay_objecion: false`)."
        ),
    }.get(
        rol_norm,
        "Evalúa si existe objeción procesal, contradicción frente a la memoria de sala o reajuste de pregunta.",
    )

    causales_lista = [
        f"- {c.nombre} ({c.fundamento})"
        for c in obtener_causales_objecion(clave_jur)[:8]
    ]
    prompt = (
        f"{_bloque_identidad_y_ficha(ctx, etapa_texto, objetivo_etapa, turnos_sala)}\n"
        f"{instruccion_rol}\n"
        f"Causales frecuentes:\n{chr(10).join(causales_lista)}\n\n"
        f"INTERVENCIÓN ACTUAL A EVALUAR [{rol_norm.upper() if rol_norm else 'SALA'} | {etapa_texto}]:\n"
        f"\"{evento}\"\n\n"
        "Responde SOLO en JSON válido con esta estructura exacta:\n"
        "{\n"
        '  "tipo": "objecion | contradiccion | reajuste | orden | evaluacion | ninguna",\n'
        '  "hay_objecion": true/false,\n'
        '  "hay_reajuste": true/false,\n'
        '  "severidad": "alta | media | baja",\n'
        '  "causal": "causal procesal o etiqueta si aplica",\n'
        '  "fundamento": "norma o artículo colombiano",\n'
        '  "frase_juez": "frase corta y respetuosa lista para decirle al juez (vacío si es Juez o Tú)",\n'
        '  "pregunta_sugerida": "repregunta o siguiente paso recomendado",\n'
        '  "explicacion": "razón breve (cita el turno previo si hubo contradicción)"\n'
        "}"
    )

    res: dict[str, Any] | None = None
    origen_usado = "offline"
    errores: list[str] = []

    if intentar_gemma_os:
        try:
            res, origen_usado = _llamar_gemma_os(prompt)
        except Exception as exc:
            errores.append(f"GEMMA-OS: {_resumir_error_seguro(exc)}")

    if res is None and key_final:
        try:
            res = _llamar_gemini_rest(prompt, key_final, modelo_final, timeout=15)
            origen_usado = "gemini"
        except (error.URLError, error.HTTPError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
            errores.append(_resumir_error_seguro(exc, key_final))
    elif res is None and not key_final:
        errores.append("Sin GEMINI_API_KEY configurada")

    if res is not None:
        tipo = str(res.get("tipo") or "ninguna").strip().lower()
        if tipo not in ("objecion", "contradiccion", "reajuste", "orden", "evaluacion", "ninguna"):
            tipo = "ninguna"
        hay_obj = bool(res.get("hay_objecion") or tipo == "objecion")
        hay_reaj = bool(res.get("hay_reajuste") or tipo in ("contradiccion", "reajuste"))
        frase_juez = str(res.get("frase_juez") or "").strip()
        if rol_norm == "Juez":
            tipo = "orden" if tipo in ("objecion", "ninguna") else tipo
            hay_obj = False
            frase_juez = ""
        elif rol_norm == "Tú" and hay_obj:
            tipo = "evaluacion"
            hay_obj = False
            frase_juez = ""
        return {
            "tipo": tipo,
            "hay_objecion": hay_obj,
            "hay_reajuste": hay_reaj,
            "severidad": str(res.get("severidad") or ("alta" if hay_obj else "media" if hay_reaj else "baja")),
            "causal": str(res.get("causal") or "").strip(),
            "fundamento": str(res.get("fundamento") or "").strip(),
            "frase_juez": frase_juez,
            "pregunta_sugerida": str(res.get("pregunta_sugerida") or "").strip(),
            "explicacion": str(res.get("explicacion") or "").strip(),
            "origen": origen_usado,
            "detalle_error": "",
            "etapa": etapa_texto,
            "jurisdiccion": clave_jur,
            "rol_interviniente": rol_norm,
        }

    return _evaluar_heuristica_en_vivo(
        texto_evento=evento,
        etapa_texto=etapa_texto,
        jurisdiccion=clave_jur,
        hechos_resumen=hechos,
        rol_interviniente=rol_norm,
        objetivo_etapa=objetivo_etapa,
        historial_sala=turnos_sala,
        detalle_error=" | ".join(errores) or "Sin motores IA disponibles",
    )


def _respuesta_copiloto_local(
    *,
    pregunta: str,
    ctx: dict[str, Any],
    etapa_texto: str,
    objetivo_etapa: str,
    turnos_sala: list[dict[str, str]],
    detalle_error: str = "Sin GEMINI_API_KEY configurada",
) -> dict[str, Any]:
    """Respaldo estructurado sin API key para consultas directas en plena audiencia."""
    pl = pregunta.lower()
    jur = ctx["jurisdiccion"]
    ultimo_turno = turnos_sala[-1] if turnos_sala else None
    ultimo_rol = _normalizar_rol_interviniente(ultimo_turno["rol"]) if ultimo_turno else ""
    ref_ultimo = (
        f"Respecto a lo último en sala ([{ultimo_turno['rol'].upper()}]: «{ultimo_turno['texto'][:90]}»), "
        if ultimo_turno
        else ""
    )

    norma_reposicion = {
        "penal": "Arts. 176 y 178 Ley 906 de 2004 (recurso de reposición en audiencia)",
        "laboral": "Art. 63 CPTSS (reposición oral contra autos interlocutorios)",
    }.get(jur, "Art. 318 CGP (procedencia y oportunidad del recurso de reposición)")

    norma_objecion = {
        "penal": "Art. 395 Ley 906 de 2004 (oposiciones durante el interrogatorio)",
        "laboral": "Art. 48 y Art. 54 CPTSS / Art. 220 CGP por remisión (dirección y objeciones)",
    }.get(jur, "Art. 220 CGP (control del juez y objeciones al interrogatorio)")

    if any(k in pl for k in ("reposici", "recurso", "apelaci", "auto")):
        return {
            "respuesta": (
                f"{ref_ultimo}interpón el recurso de forma oral e inmediata antes de que cierre la decisión, "
                f"indicando el agravio procesal y la norma vulnerada dentro de «{etapa_texto}»."
            ),
            "fundamento_normativo": norma_reposicion,
            "frase_sugerida": (
                "Señoría, respetuosamente interpongo recurso de reposición contra la decisión adoptada, "
                "toda vez que afecta el debido proceso y el objeto probatorio fijado en esta etapa. "
                "Solicito se revoque y se proceda conforme a derecho."
            ),
            "origen": "offline",
            "detalle_error": detalle_error,
            "etapa": etapa_texto,
            "jurisdiccion": jur,
        }

    if any(k in pl for k in ("objec", "sugestiv", "capcios", "impertinent", "referencia", "oídas", "oidas")):
        causales = obtener_causales_objecion(jur)
        fund = causales[0].fundamento if causales else norma_objecion
        if ultimo_rol == "Testigo":
            cuerpo_obj = (
                "Las objeciones se formulan contra preguntas improcedentes de la contraparte antes de que el testigo responda. "
                "Como el testigo ya declaró, solicita excluir o precisar el dicho por vía de contrainterrogatorio o constancia."
            )
            frase_obj = (
                "Señoría, solicito se deje constancia de que lo manifestado por el testigo no proviene de "
                "percepción directa o requiere aclaración en contrainterrogatorio."
            )
        else:
            prefijo_obj = ref_ultimo if ultimo_rol == "Contraparte" else ""
            cuerpo_obj = (
                f"{prefijo_obj}objeta de inmediato antes de que el testigo responda, señalando la causal "
                "específica sin argumentar hechos."
            )
            frase_obj = (
                "Objeción, señoría: la pregunta vulnera las reglas del interrogatorio. "
                "Solicito se conmine a reformularla sin inducir ni suponer hechos."
            )
        return {
            "respuesta": cuerpo_obj,
            "fundamento_normativo": f"{norma_objecion} · {fund}",
            "frase_sugerida": frase_obj,
            "origen": "offline",
            "detalle_error": detalle_error,
            "etapa": etapa_texto,
            "jurisdiccion": jur,
        }

    if any(k in pl for k in ("contradic", "impugn", "testigo", "minti", "mentir", "credibil")):
        return {
            "respuesta": (
                f"{ref_ultimo}confronta primero el hecho exacto ya registrado en sala y luego haz una "
                "pregunta cerrada de tiempo, modo y lugar para dejar constancia de la contradicción."
            ),
            "fundamento_normativo": (
                "Art. 403 Ley 906 de 2004 (impugnación de credibilidad)"
                if jur == "penal"
                else "Arts. 220 y 221 CGP (valoración y contradicción de la prueba testimonial)"
            ),
            "frase_sugerida": (
                "Testigo, para precisión del registro: hace un momento usted manifestó una versión distinta. "
                "Sírvase confirmar exactamente cuál de las dos afirmaciones es la verdadera."
            ),
            "origen": "offline",
            "detalle_error": detalle_error,
            "etapa": etapa_texto,
            "jurisdiccion": jur,
        }

    return {
        "respuesta": (
            f"{ref_ultimo}modo respaldo local ({detalle_error}): enfoca tu intervención en el objetivo de "
            f"«{etapa_texto}» ({objetivo_etapa or 'sostener tu teoría del caso'}) usando tu rol de "
            f"{ctx['rol_usuario']} bajo {ctx['normativa']}."
        ),
        "fundamento_normativo": ctx["normativa"],
        "frase_sugerida": (
            f"Señoría, en el marco de {etapa_texto} y conforme a la normativa aplicable, "
            "solicito se deje constancia de este punto y se continúe con el trámite correspondiente."
        ),
        "origen": "offline",
        "detalle_error": detalle_error,
        "etapa": etapa_texto,
        "jurisdiccion": jur,
    }


def consultar_copiloto_en_vivo(
    guion: GuionAudiencia | dict[str, Any] | None,
    etapa_actual: EtapaAudiencia | str | None,
    pregunta_usuario: str,
    jurisdiccion: str = "",
    historial_sala: list[dict[str, Any] | str] | None = None,
    *,
    model: str | None = None,
    api_key: str | None = None,
    usar_gemma_os: bool | None = None,
) -> dict[str, Any]:
    """Responde consultas tácticas directas del abogado durante la audiencia en curso."""
    ctx = _extraer_contexto_guion(guion, jurisdiccion)
    clave_jur = ctx["jurisdiccion"]

    objetivo_etapa = ""
    if isinstance(etapa_actual, EtapaAudiencia):
        etapa_texto = etapa_actual.nombre
        objetivo_etapa = etapa_actual.objetivo
    else:
        etapa_texto = str(etapa_actual or "Audiencia en curso").strip()

    pregunta = str(pregunta_usuario or "").strip()
    if pregunta.startswith("?"):
        pregunta = pregunta[1:].strip()
    turnos_sala = _normalizar_historial_sala(historial_sala, limite=MAX_HISTORIAL_SALA)

    if not pregunta:
        return {
            "respuesta": "Escribe una pregunta concreta para el copiloto (ej. qué artículo invocar o cómo redactar una reposición).",
            "fundamento_normativo": ctx["normativa"],
            "frase_sugerida": "",
            "origen": "offline",
            "detalle_error": "Pregunta vacía",
            "etapa": etapa_texto,
            "jurisdiccion": clave_jur,
        }

    key_final = (api_key if api_key is not None else obtener_api_key()).strip()
    modelo_final = _normalizar_modelo_gemini(model or DEFAULT_MODEL)
    intentar_gemma_os = (api_key is None) if usar_gemma_os is None else bool(usar_gemma_os)

    if not intentar_gemma_os and not key_final:
        return _respuesta_copiloto_local(
            pregunta=pregunta,
            ctx=ctx,
            etapa_texto=etapa_texto,
            objetivo_etapa=objetivo_etapa,
            turnos_sala=turnos_sala,
            detalle_error="Sin GEMINI_API_KEY configurada",
        )

    prompt = (
        f"{_bloque_identidad_y_ficha(ctx, etapa_texto, objetivo_etapa, turnos_sala)}\n"
        "CONSULTA DIRECTA DEL ABOGADO USUARIO (responde para lectura rápida en sala):\n"
        f"\"{pregunta}\"\n\n"
        "Responde SOLO en JSON válido con esta estructura exacta:\n"
        "{\n"
        '  "respuesta": "respuesta táctica directa y concisa (máx 4 líneas)",\n'
        '  "fundamento_normativo": "artículo(s) exactos de CGP / Ley 906 / CPTSS o jurisprudencia aplicable",\n'
        '  "frase_sugerida": "frase corta y respetuosa lista para decir en voz alta al juez"\n'
        "}"
    )

    res: dict[str, Any] | None = None
    origen_usado = "offline"
    errores: list[str] = []

    if intentar_gemma_os:
        try:
            res, origen_usado = _llamar_gemma_os(prompt)
        except Exception as exc:
            errores.append(f"GEMMA-OS: {_resumir_error_seguro(exc)}")

    if res is None and key_final:
        try:
            res = _llamar_gemini_rest(prompt, key_final, modelo_final, timeout=15)
            origen_usado = "gemini"
        except (error.URLError, error.HTTPError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
            errores.append(_resumir_error_seguro(exc, key_final))
    elif res is None and not key_final:
        errores.append("Sin GEMINI_API_KEY configurada")

    if res is not None:
        return {
            "respuesta": str(res.get("respuesta") or "").strip(),
            "fundamento_normativo": str(res.get("fundamento_normativo") or ctx["normativa"]).strip(),
            "frase_sugerida": str(res.get("frase_sugerida") or "").strip(),
            "origen": origen_usado,
            "detalle_error": "",
            "etapa": etapa_texto,
            "jurisdiccion": clave_jur,
        }

    return _respuesta_copiloto_local(
        pregunta=pregunta,
        ctx=ctx,
        etapa_texto=etapa_texto,
        objetivo_etapa=objetivo_etapa,
        turnos_sala=turnos_sala,
        detalle_error=" | ".join(errores) or "Sin motores IA disponibles",
    )
