import plataforma
import hashlib, json, math, os, re, sys, tempfile, unicodedata, zipfile
from datetime import date, datetime, timedelta
from xml.sax.saxutils import escape

import calendario_judicial
from calendario_judicial import (
    CalendarioJudicial,
    DEFAULT_CONFIG_VACANCIA,
    DEFAULT_UMBRALES_SEMAFORO,
    NIVELES_SEMAFORO,
    PRIORIDAD_SEMAFORO,
    TZ_BOGOTA,
    a_fecha,
    ahora_bogota,
    ajustar_si_inhabil,
    calcular_semaforo_urgencia,
    calcular_vencimiento,
    calcular_vencimiento_detallado,
    calcular_vencimiento_meses_anios,
    cargar_config_vacancia,
    dias_habiles_restantes,
    es_dia_habil,
    festivos_colombia,
    festivos_colombia_detallados,
    guardar_config_vacancia,
    hoy_bogota,
    lunes_emiliani as _lunes_emiliani,
    motivo_inhabil,
    normalizar_config_vacancia,
    pascua as _pascua,
    resumir_semaforos,
    siguiente_dia_habil,
    sumar_dias_habiles,
)

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_JSON = os.path.join(BASE, "radicados.json")
RUTA_TERMINOS = os.path.join(BASE, "terminos.json")
CARPETA_SALIDA = os.path.expanduser("~/Documentos/Asistente")
RUTA_XLSX = os.path.join(CARPETA_SALIDA, "Control_Terminos_Procesales_USB.xlsx")

NUMEROS_TEXTO = {
    "un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5,
    "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10, "once": 11,
    "doce": 12, "trece": 13, "catorce": 14, "quince": 15, "veinte": 20,
    "veinticinco": 25, "treinta": 30,
}

MESES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4, "mayo": 5, "junio": 6,
    "julio": 7, "agosto": 8, "septiembre": 9, "setiembre": 9,
    "octubre": 10, "noviembre": 11, "dic": 12, "diciembre": 12,
}

def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()

def _parsear_fecha(txt):
    t = _norm(txt)
    hoy = hoy_bogota()
    if "hoy" in t:
        return hoy.isoformat()
    if "ayer" in t:
        return (hoy - timedelta(days=1)).isoformat()
    if "manana" in t:
        return (hoy + timedelta(days=1)).isoformat()
    m = re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", t)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            return None
    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](20\d{2})\b", t)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            return None
    m = re.search(r"\b(\d{1,2})\s+de\s+([a-z]+)(?:\s+(?:de|del)\s+(20\d{2}))?\b", t)
    if m and m.group(2) in MESES:
        d, mo = int(m.group(1)), MESES[m.group(2)]
        y = int(m.group(3)) if m.group(3) else hoy.year
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            return None
    return ""

def extraer_terminos_de_texto(texto):
    limpio = re.sub(r"\s+", " ", texto or "").strip()
    hallados = []
    patrones = [
        r"(?:t[ée]rmino|plazo|traslado)(?:\s+improrrogable|\s+legal|\s+judicial|\s+de)?\s+(?:de\s+)?(?:([a-z]+)\s*\(\s*(\d{1,2})\s*\)|(\d{1,2})|([a-z]+))\s+d[ií]as(?:\s+h[aá]biles)?",
        r"(?:concede|confiere|otorga|dentro\s+de\s+los)\s+(?:un\s+t[ée]rmino\s+de\s+)?(?:([a-z]+)\s*\(\s*(\d{1,2})\s*\)|(\d{1,2})|([a-z]+))\s+d[ií]as(?:\s+h[aá]biles)?",
    ]
    vistos = set()
    for pat in patrones:
        for m in re.finditer(pat, limpio, re.I):
            num_dig = m.group(2) or m.group(3)
            num_txt = _norm(m.group(1) or m.group(4) or "")
            dias = int(num_dig) if num_dig else NUMEROS_TEXTO.get(num_txt, 0)
            if dias <= 0 or dias > 60:
                continue
            ini = max(0, m.start() - 120)
            fin = min(len(limpio), m.end() + 180)
            contexto = limpio[ini:fin].strip()
            clave = (dias, _norm(contexto)[:80])
            if clave in vistos:
                continue
            vistos.add(clave)
            hallados.append({"dias_habiles": dias, "contexto": contexto})
    return hallados

LIMITE_TEXTO_IA = 12000

PROMPT_ANALISIS_DOCUMENTO = (
    "Eres un asistente jurídico colombiano. Analizas un documento del juzgado y extraes SOLO lo que dice el texto.\n"
    "Devuelve ÚNICAMENTE un JSON válido con esta forma exacta:\n"
    '{"concepto": "orden o requerimiento del juzgado, en 1-3 frases, sin encabezados", '
    '"fecha_notificacion": "YYYY-MM-DD o null", "dias_habiles": número o null, '
    '"radicado": "23 dígitos o null", "tipo": "ej. subsanación de demanda, traslado, requerimiento", '
    '"confianza": "alta|media|baja"}\n'
    "Reglas:\n"
    '- Ignora encabezados, membretes y pies de página ("República de Colombia", "Rama Judicial", '
    '"Consejo Superior de la Judicatura", "Tribunal Superior", "Juzgado", escudos, correos institucionales).\n'
    "- El concepto describe la orden concreta (subsanar, contestar, aportar, comparecer), no el encabezado "
    "ni el nombre del despacho.\n"
    "- fecha_notificacion: solo si el documento indica la fecha de notificación o del estado; si no aparece, null.\n"
    "- dias_habiles: solo el término concedido en días hábiles; si no aparece, null.\n"
    "- radicado: 23 dígitos sin puntos ni guiones; si no aparece completo, null.\n"
    "- No inventes datos. Si un dato no está en el texto, usa null.\n"
    "- confianza: alta si los datos clave están explícitos, media si alguno es inferido, baja si el texto es ambiguo.\n"
    "- No escribas nada fuera del JSON."
)

_ENCABEZADOS_IA = (
    "republica de colombia", "rama judicial", "consejo superior de la judicatura",
    "tribunal superior", "juzgado", "poder judicial", "escudo nacional",
)
_CONFIANZAS_IA = ("alta", "media", "baja")


def _extraer_json_ia(salida):
    """Convierte la salida del modelo en dict, tolerando fences ```json y texto alrededor."""
    limpio = (salida or "").strip()
    if not limpio:
        return None
    limpio = re.sub(r"^```[a-zA-Z]*\s*", "", limpio)
    limpio = re.sub(r"\s*```$", "", limpio).strip()
    for candidato in (limpio,):
        try:
            data = json.loads(candidato)
        except (TypeError, ValueError):
            continue
        if isinstance(data, dict):
            return data
    m = re.search(r"\{[\s\S]*\}", limpio)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _limpiar_concepto_ia(concepto):
    lineas = [linea.strip() for linea in str(concepto or "").splitlines()]
    while lineas and (not lineas[0] or _norm(lineas[0]).startswith(_ENCABEZADOS_IA)):
        lineas.pop(0)
    return re.sub(r"\s+", " ", " ".join(lineas)).strip()


def _fecha_iso_ia(valor):
    txt = str(valor or "").strip()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", txt):
        return ""
    try:
        date.fromisoformat(txt)
    except ValueError:
        return ""
    return txt


def _dias_ia(valor):
    if valor is None or isinstance(valor, bool):
        return None
    try:
        dias = int(str(valor).strip())
    except (TypeError, ValueError):
        return None
    return dias if 1 <= dias <= 365 else None


def _radicado_ia(valor):
    digitos = re.sub(r"\D", "", str(valor or ""))
    return digitos if len(digitos) == 23 else ""


def _confianza_ia(valor):
    txt = _norm(str(valor or ""))
    return txt if txt in _CONFIANZAS_IA else "baja"


def analizar_documento_juzgado(texto, ejecutar=None, hoy=None, archivo=""):
    """Analiza con IA el texto de un documento del juzgado y calcula el vencimiento.

    `ejecutar` permite inyectar el motor (firma motor.ejecutar(texto, rutas, previo));
    por defecto usa el motor de IA de la app. Nunca inventa valores: si el JSON falla
    o un dato no aparece, lo deja vacío y explica qué falta.
    """
    texto = texto or ""
    resultado = {
        "ok": False,
        "archivo": str(archivo or ""),
        "texto": texto,
        "concepto": "",
        "fecha_notificacion": "",
        "dias_habiles": None,
        "radicado": "",
        "tipo": "",
        "confianza": "baja",
        "vencimiento": "",
        "dias_restantes": None,
        "aviso": "",
    }
    if not texto.strip():
        resultado["aviso"] = (
            "El documento no tiene texto legible. Si es un PDF escaneado, pásalo por OCR."
        )
        return resultado

    motor_ejecutar = ejecutar
    if motor_ejecutar is None:
        try:
            import motor as _motor
            motor_ejecutar = _motor.ejecutar
        except Exception:
            motor_ejecutar = None
    if motor_ejecutar is None:
        resultado["aviso"] = (
            "No hay motor de IA disponible. Revisa el texto extraído y completa los datos a mano."
        )
        return resultado

    usr_prompt = (
        "DOCUMENTO DEL JUZGADO:\n---\n"
        + texto[:LIMITE_TEXTO_IA]
        + "\n---\nDevuelve solo el JSON."
    )
    try:
        respuesta = motor_ejecutar(usr_prompt, [], PROMPT_ANALISIS_DOCUMENTO)
        salida = getattr(respuesta, "stdout", "") or str(respuesta or "")
    except Exception as error:
        resultado["aviso"] = (
            f"El motor de IA falló ({type(error).__name__}). "
            "Revisa el texto extraído y completa los datos a mano."
        )
        return resultado

    data = _extraer_json_ia(salida)
    if data is None:
        resultado["aviso"] = (
            "La IA no devolvió un JSON válido. Revisa el texto extraído y completa los datos a mano."
        )
        return resultado

    resultado.update({
        "ok": True,
        "concepto": _limpiar_concepto_ia(data.get("concepto")),
        "fecha_notificacion": _fecha_iso_ia(data.get("fecha_notificacion")),
        "dias_habiles": _dias_ia(data.get("dias_habiles")),
        "radicado": _radicado_ia(data.get("radicado")),
        "tipo": re.sub(r"\s+", " ", str(data.get("tipo") or "")).strip(),
        "confianza": _confianza_ia(data.get("confianza")),
    })

    avisos = []
    if not resultado["concepto"]:
        avisos.append("No pude identificar la orden del juzgado.")
    if not resultado["fecha_notificacion"]:
        avisos.append("No se detectó la fecha de notificación: complétala a mano.")
    if not resultado["dias_habiles"]:
        avisos.append("No se detectó el término en días hábiles: complétalo a mano.")
    if not resultado["radicado"]:
        avisos.append("No se detectó un radicado de 23 dígitos.")
    if resultado["confianza"] == "baja":
        avisos.append("Confianza baja: revisa concepto, fecha y días a mano.")
    resultado["aviso"] = " ".join(avisos)

    if resultado["fecha_notificacion"] and resultado["dias_habiles"]:
        _, vencimiento = calendario_judicial.calcular_vencimiento(
            resultado["fecha_notificacion"], resultado["dias_habiles"]
        )
        resultado["vencimiento"] = vencimiento
        resultado["dias_restantes"] = calendario_judicial.dias_habiles_restantes(
            vencimiento, hoy=hoy
        )
    return resultado


_ULTIMA_LECTURA_FALLIDA = False


def _podar_respaldos_corruptos(ruta, max_respaldos=5):
    """Conserva como máximo los `max_respaldos` archivos .corrupt.*.bak más recientes."""
    try:
        objetivo = os.path.abspath(str(ruta))
        carpeta = os.path.dirname(objetivo) or "."
        prefijo = f"{os.path.basename(objetivo)}.corrupt."
        candidatos = []
        for nombre in os.listdir(carpeta):
            if not (nombre.startswith(prefijo) and nombre.endswith(".bak")):
                continue
            ruta_bak = os.path.join(carpeta, nombre)
            if not os.path.isfile(ruta_bak):
                continue
            try:
                mtime = os.path.getmtime(ruta_bak)
            except OSError:
                mtime = 0.0
            candidatos.append((mtime, nombre, ruta_bak))
        candidatos.sort(key=lambda it: (it[0], it[1]), reverse=True)
        for _, _, ruta_vieja in candidatos[max_respaldos:]:
            try:
                os.remove(ruta_vieja)
            except OSError:
                pass
    except OSError:
        pass


def _respaldar_terminos_corrupto(ruta, contenido_crudo=None):
    """Crea respaldo con timestamp si el archivo existe y tiene contenido."""
    ts = ahora_bogota().strftime("%Y%m%d_%H%M%S_%f")
    destino = f"{ruta}.corrupt.{ts}.bak"
    try:
        if contenido_crudo is None:
            with open(ruta, "rb") as src:
                contenido_crudo = src.read()
        if not contenido_crudo:
            return ""
        with open(destino, "wb") as dst:
            dst.write(contenido_crudo)
        _podar_respaldos_corruptos(ruta, max_respaldos=5)
        return destino
    except Exception:
        return ""


def _registrar_aviso_terminos_corrupto(motivo, respaldo=""):
    print(
        f"[terminos_rama] WARN: terminos.json corrupto o inválido ({motivo}). "
        f"Respaldo: {respaldo or 'no creado'}",
        flush=True,
    )
    try:
        import bitacora_ejecucion
        bitacora_ejecucion.registrar(
            "WARN",
            "terminos_rama",
            f"terminos.json corrupto o inválido ({motivo})",
            evento="terminos_json_corrupto",
            contexto={"respaldo_creado": bool(respaldo)},
        )
    except Exception:
        pass


def ultima_lectura_fallida():
    return bool(_ULTIMA_LECTURA_FALLIDA)


def cargar_terminos():
    global _ULTIMA_LECTURA_FALLIDA
    if not os.path.exists(RUTA_TERMINOS):
        _ULTIMA_LECTURA_FALLIDA = False
        return {"terminos": []}
    crudo = b""
    try:
        with open(RUTA_TERMINOS, "rb") as f:
            crudo = f.read()
        data = json.loads(crudo.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("terminos.json debe ser un objeto JSON dict")
        if "terminos" in data:
            if not isinstance(data["terminos"], list):
                raise ValueError("la clave 'terminos' debe ser una lista")
        elif not isinstance(data.get("items"), list):
            raise ValueError("falta lista 'terminos' en terminos.json")
        _ULTIMA_LECTURA_FALLIDA = False
        return data
    except Exception as exc:
        _ULTIMA_LECTURA_FALLIDA = True
        respaldo = _respaldar_terminos_corrupto(RUTA_TERMINOS, crudo)
        _registrar_aviso_terminos_corrupto(type(exc).__name__ if str(exc) == "" else str(exc), respaldo)
        return {"terminos": []}

def _limpiar_archivos_legacy_terminos():
    """Compatibilidad histórica: no crea ni elimina archivos auxiliares."""
    return None


def guardar_terminos(data):
    import gestion_radicados

    with gestion_radicados.bloqueo_radicados(gestion_radicados.RUTA_JSON):
        if isinstance(data, dict):
            clave = "terminos" if "terminos" in data or "items" not in data else "items"
            terminos = data.get(clave)
            if isinstance(terminos, list):
                activos = gestion_radicados.radicados_activos()
                data[clave] = [
                    termino for termino in terminos
                    if not re.sub(r"\D", "", str(termino.get("radicado") or ""))
                    or re.sub(r"\D", "", str(termino.get("radicado") or "")) in activos
                ]
        os.makedirs(CARPETA_SALIDA, exist_ok=True)
        carpeta = os.path.dirname(os.path.abspath(RUTA_TERMINOS))
        fd, temporal = tempfile.mkstemp(prefix=".terminos_", suffix=".tmp", dir=carpeta)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as archivo:
                json.dump(data, archivo, ensure_ascii=False, indent=2)
                archivo.flush()
                os.fsync(archivo.fileno())
            plataforma.reemplazar_atomico(temporal, RUTA_TERMINOS)
        finally:
            if os.path.exists(temporal):
                os.remove(temporal)
        exportar_excel_terminos(data)
    return data


def eliminar_terminos_radicado(radicado):
    import gestion_radicados

    with gestion_radicados.bloqueo_radicados(gestion_radicados.RUTA_JSON):
        return _eliminar_terminos_radicado_bloqueado(radicado)


def cambiar_estado_termino(identificador, estado):
    """Actualiza el estado de un término sin alterar el esquema legado."""
    if estado not in {"activo", "subsanado", "cumplido"}:
        raise ValueError("Estado de término no válido.")
    data = cargar_terminos()
    lista = data.get("terminos", data.get("items", []))
    for termino in lista:
        if str(termino.get("id", "")) == str(identificador):
            termino["estado"] = estado
            guardar_terminos(data)
            return termino
    raise ValueError("No se encontró el término solicitado.")


def eliminar_termino(identificador):
    """Elimina un término individual identificado por su id."""
    data = cargar_terminos()
    clave = "terminos" if "terminos" in data or "items" not in data else "items"
    lista = data.get(clave, [])
    nueva = [t for t in lista if str(t.get("id", "")) != str(identificador)]
    if len(nueva) == len(lista):
        return False
    data[clave] = nueva
    guardar_terminos(data)
    return True


def _eliminar_terminos_radicado_bloqueado(radicado):
    """Elimina atómicamente los términos de un radicado y actualiza su exportación."""
    objetivo = re.sub(r"\D", "", str(radicado or ""))
    if not objetivo:
        raise ValueError("Radicado inválido para eliminar términos.")
    if os.path.exists(RUTA_TERMINOS):
        with open(RUTA_TERMINOS, encoding="utf-8") as archivo:
            data = json.load(archivo)
    else:
        data = {"terminos": []}
    if not isinstance(data, dict):
        raise ValueError("terminos.json debe contener un objeto JSON.")
    terminos = data.get("terminos", data.get("items", []))
    if not isinstance(terminos, list) or not all(isinstance(item, dict) for item in terminos):
        raise ValueError("terminos.json debe contener una lista de términos.")
    clave = "terminos" if "terminos" in data or "items" not in data else "items"
    data[clave] = [
        item for item in terminos
        if re.sub(r"\D", "", str(item.get("radicado", ""))) != objetivo
    ]
    carpeta = os.path.dirname(os.path.abspath(RUTA_TERMINOS)) or "."
    os.makedirs(carpeta, exist_ok=True)
    fd, temporal = tempfile.mkstemp(prefix=".terminos_", suffix=".tmp", dir=carpeta)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as archivo:
            json.dump(data, archivo, ensure_ascii=False, indent=2)
            archivo.flush()
            os.fsync(archivo.fileno())
        plataforma.reemplazar_atomico(temporal, RUTA_TERMINOS)
    except Exception:
        if os.path.exists(temporal):
            os.remove(temporal)
        raise
    exportar_excel_terminos(data)


def renderizar_markdown(data=None):
    """Mantenido por compatibilidad: ya no genera .md ni .docx; todo sale en Excel."""
    return ""
def _col_letra(idx):
    s = ""
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        s = chr(65 + rem) + s
    return s

def enriquecer_termino_semaforo(termino, hoy=None, umbrales=None):
    """Calcula y adjunta el semáforo de urgencia (vencido, rojo, amarillo, verde) al término."""
    rest = dias_habiles_restantes(
        termino["fecha_vencimiento"],
        hoy=hoy,
        incluir_vacancia=termino.get("incluir_vacancia", True),
    )
    sem = calcular_semaforo_urgencia(dias_restantes=rest, umbrales=umbrales)
    termino["dias_restantes"] = rest
    termino["semaforo"] = sem["nivel"]
    termino["etiqueta_semaforo"] = sem["etiqueta"]
    termino["semaforo_detalle"] = sem
    return sem


def exportar_excel_terminos(data=None, hoy=None):
    """Genera el cuadro de cómputo de términos procesales en Excel corporativo decorado."""
    os.makedirs(CARPETA_SALIDA, exist_ok=True)
    data = data or cargar_terminos()
    hoy = a_fecha(hoy) if hoy is not None else hoy_bogota()
    ahora_txt = ahora_bogota().strftime("%Y-%m-%d %H:%M")

    # Mapa de despachos desde radicados.json por si algún término antiguo no lo tiene
    despachos_rad = {}
    if os.path.exists(RUTA_JSON):
        try:
            with open(RUTA_JSON, encoding="utf-8") as f:
                procesos_raw = json.load(f).get("procesos", [])
            for p in procesos_raw:
                despachos_rad[str(p.get("radicado", "")).strip()] = (p.get("despacho") or "").strip().upper()
        except Exception:
            pass

    activos = [t for t in data.get("terminos", []) if t.get("estado", "activo") == "activo"]
    # Ordenar por urgencia del semáforo: rojo (vence hoy y 1-2d), vencido, amarillo (3-5d), verde (>5d)
    def _clave_orden(item):
        sem = calcular_semaforo_urgencia(
            fecha_vencimiento_iso=item["fecha_vencimiento"],
            hoy=hoy,
            incluir_vacancia=item.get("incluir_vacancia", True),
        )
        r = sem["dias_restantes"]
        niv = sem["nivel"]
        if niv == "rojo":
            return (0, r)
        if niv == "vencido":
            return (1, abs(r))
        if niv == "amarillo":
            return (2, r)
        return (3, r)

    activos.sort(key=_clave_orden)

    cnt_vencidos = 0
    cnt_rojo = 0
    cnt_hoy = 0
    cnt_amarillo = 0
    cnt_verde = 0
    filas_excel = []
    estilos_nivel = {"vencido": 7, "rojo": 8, "amarillo": 9, "verde": 10}

    for idx, t in enumerate(activos, 1):
        sem = enriquecer_termino_semaforo(t, hoy=hoy)
        rad = str(t.get("radicado") or "SIN RADICADO").strip()
        proceso = (t.get("proceso") or "PROCESO SIN NOMBRE").strip().upper()
        despacho = (t.get("despacho") or despachos_rad.get(rad) or "JUZGADO NO ESPECIFICADO").strip().upper()
        concepto = re.sub(r"\s+", " ", (t.get("concepto") or "Actuación procesal")).strip()
        f_notif = str(t.get("fecha_notificacion") or "")
        f_ini = str(t.get("inicio_computo") or "")
        plazo = f"{t.get('dias_habiles', 0)} día(s) hábil(es)"
        f_venc = f"{t.get('fecha_vencimiento', '')} (5:00 p. m.)"

        nivel = sem["nivel"]
        etiqueta = sem["etiqueta"]
        estilo_semaforo = estilos_nivel[nivel]
        if nivel == "vencido":
            cnt_vencidos += 1
        elif nivel == "rojo":
            cnt_rojo += 1
            if sem["vence_hoy"]:
                cnt_hoy += 1
        elif nivel == "amarillo":
            cnt_amarillo += 1
        else:
            cnt_verde += 1

        filas_excel.append((
            idx, etiqueta, proceso, rad, despacho, concepto,
            f_notif, f_ini, plazo, f_venc, estilo_semaforo
        ))

    # Hoja 1: Control de Términos Procesales (10 columnas: A..J)
    # Estilos:
    # 0: Default
    # 1: Banner Título (Navy #1B365D, blanco bold 12pt, centrado)
    # 2: Subtítulo KPI (Azul hielo #E8EEF5, navy bold 10pt, izquierda)
    # 3: Cabecera Tabla (Navy #1B365D, blanco bold 10pt, centrado)
    # 4: Fila par texto izquierda (Blanco #FFFFFF, borde #CBD5E1)
    # 5: Fila impar texto izquierda (Gris muy suave #F8FAFC, borde #CBD5E1)
    # 6: Fila par/impar centrado (para N° y fechas)
    # 7: Semáforo VENCIDO (Fondo #FCE8E6, texto #C5221F bold)
    # 8: Semáforo VENCE HOY (Fondo #FAD2CF, texto #A50E0E bold)
    # 9: Semáforo ALERTA <=2d (Fondo #FEF7E0, texto #B06000 bold)
    # 10: Semáforo EN CURSO (Fondo #E6F4EA, texto #137333 bold)
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<fonts count="8">'
        '<font><sz val="10"/><color rgb="FF1F2937"/><name val="Arial"/></font>'
        '<font><b/><sz val="12"/><color rgb="FFFFFFFF"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FF1B365D"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FFFFFFFF"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FFC5221F"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FFA50E0E"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FFB06000"/><name val="Arial"/></font>'
        '<font><b/><sz val="10"/><color rgb="FF137333"/><name val="Arial"/></font>'
        '</fonts>'
        '<fills count="10">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FF1B365D"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFE8EEF5"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFFFFFFF"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFF8FAFC"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFFCE8E6"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFFAD2CF"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFFEF7E0"/><bgColor indexed="64"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFE6F4EA"/><bgColor indexed="64"/></patternFill></fill>'
        '</fills>'
        '<borders count="2">'
        '<border><left/><right/><top/><bottom/><diagonal/></border>'
        '<border>'
        '<left style="thin"><color rgb="FFCBD5E1"/></left>'
        '<right style="thin"><color rgb="FFCBD5E1"/></right>'
        '<top style="thin"><color rgb="FFCBD5E1"/></top>'
        '<bottom style="thin"><color rgb="FFCBD5E1"/></bottom>'
        '<diagonal/>'
        '</border>'
        '</borders>'
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="11">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="2" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="3" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="4" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="5" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="4" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="4" fillId="6" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="5" fillId="7" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="6" fillId="8" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '<xf numFmtId="0" fontId="7" fillId="9" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center" wrapText="1"/></xf>'
        '</cellXfs>'
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        '</styleSheet>'
    )

    def _celda(col_idx, row_idx, val, style_id):
        ref = f"{_col_letra(col_idx)}{row_idx}"
        txt = escape(str(val if val is not None else ""))
        return f'<c r="{ref}" s="{style_id}" t="inlineStr"><is><t>{txt}</t></is></c>'

    rows_s1 = []
    tit = "CONSULTORIO JURÍDICO USB CARTAGENA — CONTROL DE TÉRMINOS PROCESALES (ART. 118 CGP)"
    rows_s1.append(f'<row r="1" ht="30" customHeight="1">{"".join([_celda(1, 1, tit, 1)] + [_celda(c, 1, "", 1) for c in range(2, 11)])}</row>')

    sub = (
        f"Actualizado: {ahora_txt}   |   Activos: {len(filas_excel)}   |   "
        f"Vencido: {cnt_vencidos}   |   Rojo (0-2d, hoy: {cnt_hoy}): {cnt_rojo}   |   "
        f"Amarillo (3-5d): {cnt_amarillo}   |   Verde (>5d): {cnt_verde}"
    )
    rows_s1.append(f'<row r="2" ht="22" customHeight="1">{"".join([_celda(1, 2, sub, 2)] + [_celda(c, 2, "", 2) for c in range(2, 11)])}</row>')
    rows_s1.append('<row r="3" ht="8" customHeight="1"/>')

    headers = [
        "N°",
        "Semáforo / Estado del Término",
        "Parte / Proceso",
        "Radicado Número",
        "Juzgado / Despacho",
        "Actuación / Concepto del Término",
        "Notificación / Estado",
        "Inicio Cómputo (Art. 118 CGP)",
        "Plazo Legal / Judicial",
        "Vencimiento Exacto",
    ]
    rows_s1.append(f'<row r="4" ht="28" customHeight="1">{"".join(_celda(i, 4, h, 3) for i, h in enumerate(headers, 1))}</row>')

    if not filas_excel:
        vacio = [_celda(1, 5, "No hay términos procesales activos registrados en este momento.", 4)] + [_celda(c, 5, "", 4) for c in range(2, 11)]
        rows_s1.append(f'<row r="5" ht="28" customHeight="1">{"".join(vacio)}</row>')
        ultima_fila = 5
        merges_s1 = '<mergeCells count="3"><mergeCell ref="A1:J1"/><mergeCell ref="A2:J2"/><mergeCell ref="A5:J5"/></mergeCells>'
    else:
        for idx_f, fila in enumerate(filas_excel, start=5):
            (num, etiqueta, proceso, rad, despacho, concepto, f_notif, f_ini, plazo, f_venc, st_sem) = fila
            st_txt = 4 if (idx_f % 2 == 1) else 5
            lineas_est = max(2, math.ceil(len(concepto) / 56))
            alto = max(34, min(140, lineas_est * 15 + 10))
            celdas = [
                _celda(1, idx_f, num, 6),
                _celda(2, idx_f, etiqueta, st_sem),
                _celda(3, idx_f, proceso, st_txt),
                _celda(4, idx_f, rad, 6),
                _celda(5, idx_f, despacho, st_txt),
                _celda(6, idx_f, concepto, st_txt),
                _celda(7, idx_f, f_notif, 6),
                _celda(8, idx_f, f_ini, 6),
                _celda(9, idx_f, plazo, 6),
                _celda(10, idx_f, f_venc, st_sem),
            ]
            rows_s1.append(f'<row r="{idx_f}" ht="{alto}" customHeight="1">{"".join(celdas)}</row>')
        ultima_fila = 4 + len(filas_excel)
        merges_s1 = '<mergeCells count="2"><mergeCell ref="A1:J1"/><mergeCell ref="A2:J2"/></mergeCells>'

    cols_s1 = (
        '<cols>'
        '<col min="1" max="1" width="6" customWidth="1"/>'
        '<col min="2" max="2" width="28" customWidth="1"/>'
        '<col min="3" max="3" width="26" customWidth="1"/>'
        '<col min="4" max="4" width="26" customWidth="1"/>'
        '<col min="5" max="5" width="32" customWidth="1"/>'
        '<col min="6" max="6" width="54" customWidth="1"/>'
        '<col min="7" max="7" width="18" customWidth="1"/>'
        '<col min="8" max="8" width="20" customWidth="1"/>'
        '<col min="9" max="9" width="18" customWidth="1"/>'
        '<col min="10" max="10" width="24" customWidth="1"/>'
        '</cols>'
    )

    sheet1_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="4" topLeftCell="A5" activePane="bottomLeft" state="frozen"/>'
        '</sheetView></sheetViews>'
        f'{cols_s1}'
        f'<sheetData>{"".join(rows_s1)}</sheetData>'
        f'{merges_s1}'
        f'<autoFilter ref="A4:J{ultima_fila}"/>'
        '</worksheet>'
    )

    # Hoja 2: Resumen y Reglas del Art. 118 CGP
    rows_s2 = [
        f'<row r="1" ht="28" customHeight="1">{_celda(1, 1, "RESUMEN EJECUTIVO Y CRITERIOS LEGALES DE CÓMPUTO (ART. 118 CGP)", 1)}{_celda(2, 1, "", 1)}</row>',
        '<row r="2" ht="8" customHeight="1"/>',
        f'<row r="3" ht="24" customHeight="1">{_celda(1, 3, "Indicador / Regla Procesal", 3)}{_celda(2, 3, "Valor / Criterio Aplicado", 3)}</row>',
        f'<row r="4" ht="24" customHeight="1">{_celda(1, 4, "Fecha y hora de corte", 4)}{_celda(2, 4, ahora_txt, 4)}</row>',
        f'<row r="5" ht="24" customHeight="1">{_celda(1, 5, "Semáforo VENCIDO (< 0 días hábiles)", 5)}{_celda(2, 5, cnt_vencidos, 7 if cnt_vencidos else 5)}</row>',
        f'<row r="6" ht="24" customHeight="1">{_celda(1, 6, "Semáforo ROJO (0 a 2 días hábiles; hoy: " + str(cnt_hoy) + ")", 4)}{_celda(2, 6, cnt_rojo, 8 if cnt_rojo else 4)}</row>',
        f'<row r="7" ht="24" customHeight="1">{_celda(1, 7, "Semáforo AMARILLO (3 a 5 días hábiles)", 5)}{_celda(2, 7, cnt_amarillo, 9 if cnt_amarillo else 5)}</row>',
        f'<row r="8" ht="24" customHeight="1">{_celda(1, 8, "Semáforo VERDE (> 5 días hábiles)", 4)}{_celda(2, 8, cnt_verde, 10 if cnt_verde else 4)}</row>',
        f'<row r="9" ht="34" customHeight="1">{_celda(1, 9, "Inicio del cómputo (Art. 118 CGP)", 5)}{_celda(2, 9, "El término empieza a correr a partir del día hábil siguiente al de la notificación por estado o traslado.", 5)}</row>',
        f'<row r="10" ht="34" customHeight="1">{_celda(1, 10, "Días inhábiles descontados", 4)}{_celda(2, 10, "Sábados, domingos, festivos nacionales/Emiliani de Colombia y vacancia judicial configurable (20 dic - 10 ene y Semana Santa).", 4)}</row>',
        f'<row r="11" ht="26" customHeight="1">{_celda(1, 11, "Hora límite de radicación", 5)}{_celda(2, 11, "5:00 p. m. del día de vencimiento (cierre de despacho judicial).", 5)}</row>',
    ]
    sheet2_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<cols><col min="1" max="1" width="38" customWidth="1"/><col min="2" max="2" width="76" customWidth="1"/></cols>'
        f'<sheetData>{"".join(rows_s2)}</sheetData>'
        '<mergeCells count="1"><mergeCell ref="A1:B1"/></mergeCells>'
        '</worksheet>'
    )

    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets>'
        '<sheet name="Control_Terminos_CGP" sheetId="1" r:id="rId1"/>'
        '<sheet name="Reglas_Art118_CGP" sheetId="2" r:id="rId2"/>'
        '</sheets>'
        '</workbook>'
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )
    wb_rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        '</Relationships>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '</Types>'
    )

    tmp_xlsx = f"{RUTA_XLSX}.tmp.{os.getpid()}"
    with zipfile.ZipFile(tmp_xlsx, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels_xml)
        z.writestr("xl/workbook.xml", workbook_xml)
        z.writestr("xl/_rels/workbook.xml.rels", wb_rels_xml)
        z.writestr("xl/styles.xml", styles_xml)
        z.writestr("xl/worksheets/sheet1.xml", sheet1_xml)
        z.writestr("xl/worksheets/sheet2.xml", sheet2_xml)
    plataforma.reemplazar_atomico(tmp_xlsx, RUTA_XLSX)

    return RUTA_XLSX

def registrar_termino(
    proceso,
    radicado,
    despacho,
    fecha_notif_iso,
    dias_habiles,
    concepto,
    origen="manual",
    incluir_vacancia=True,
    tipo_notificacion="estado",
    dias_gracia_notificacion=0,
    config_vacancia=None,
):
    data = cargar_terminos()
    inicio_iso, venc_iso = calcular_vencimiento(
        fecha_notif_iso,
        dias_habiles,
        incluir_vacancia=incluir_vacancia,
        config=config_vacancia,
        dias_gracia_notificacion=dias_gracia_notificacion,
        tipo_notificacion=tipo_notificacion,
    )
    rest = dias_habiles_restantes(
        venc_iso,
        incluir_vacancia=incluir_vacancia,
        config=config_vacancia,
    )
    sem = calcular_semaforo_urgencia(dias_restantes=rest)
    concepto_norm = _norm(concepto)
    concepto_hash = hashlib.sha256(concepto_norm.encode("utf-8")).hexdigest()[:8]
    nuevo = {
        "id": f"{radicado}_{fecha_notif_iso}_{dias_habiles}_{concepto_hash}",
        "proceso": proceso,
        "radicado": radicado,
        "despacho": despacho,
        "fecha_notificacion": fecha_notif_iso,
        "inicio_computo": inicio_iso,
        "dias_habiles": dias_habiles,
        "fecha_vencimiento": venc_iso,
        "dias_restantes": rest,
        "semaforo": sem["nivel"],
        "etiqueta_semaforo": sem["etiqueta"],
        "semaforo_detalle": sem,
        "concepto": concepto,
        "origen": origen,
        "incluir_vacancia": bool(incluir_vacancia),
        "tipo_notificacion": tipo_notificacion,
        "estado": "activo",
    }
    lista = data.setdefault("terminos", [])
    for i, ex in enumerate(lista):
        if (
            ex.get("radicado") == radicado
            and ex.get("fecha_notificacion") == fecha_notif_iso
            and ex.get("dias_habiles") == dias_habiles
            and _norm(ex.get("concepto", "")) == concepto_norm
        ):
            lista[i] = nuevo
            guardados = guardar_terminos(data)
            if not any(item.get("id") == nuevo["id"] for item in guardados.get("terminos", [])):
                raise ValueError("No se puede registrar un término para un proceso inactivo o eliminado.")
            return nuevo
    lista.append(nuevo)
    guardados = guardar_terminos(data)
    if not any(item.get("id") == nuevo["id"] for item in guardados.get("terminos", [])):
        raise ValueError("No se puede registrar un término para un proceso inactivo o eliminado.")
    return nuevo

def registrar_desde_pdf(proceso, radicado, despacho, fecha_publicacion, texto_pdf, nombre_doc=""):
    detectados = extraer_terminos_de_texto(texto_pdf)
    if not detectados:
        return []
    f_base = fecha_publicacion or hoy_bogota().isoformat()
    registrados = []
    for d in detectados[:2]:
        concepto = f"[{nombre_doc}] {d['contexto']}" if nombre_doc else d["contexto"]
        reg = registrar_termino(proceso, radicado, despacho, f_base, d["dias_habiles"], concepto, origen="pdf_auto")
        registrados.append(reg)
    return registrados

def evaluar_alertas(umbral_dias=2, hoy=None, persistir=True):
    data = cargar_terminos()
    lectura_fallida = _ULTIMA_LECTURA_FALLIDA
    hoy_d = a_fecha(hoy) if hoy is not None else hoy_bogota()
    import gestion_radicados
    activos = gestion_radicados.radicados_activos()
    proximos, todos = [], []
    lista = data.get("terminos", []) if isinstance(data, dict) else []
    for t in lista:
        if not isinstance(t, dict) or t.get("estado", "activo") != "activo":
            continue
        if re.sub(r"\D", "", str(t.get("radicado", ""))) not in activos:
            continue
        sem = enriquecer_termino_semaforo(t, hoy=hoy_d)
        rest = sem["dias_restantes"]
        todos.append(t)
        if 0 <= rest <= umbral_dias:
            proximos.append(t)
    if persistir and not lectura_fallida:
        guardar_terminos(data)
    return proximos, todos


def _coincide_radicado_alerta(rad_a, rad_b):
    sa = str(rad_a or "").strip()
    sb = str(rad_b or "").strip()
    if not sa or not sb:
        return False
    if sa.casefold() == sb.casefold():
        return True
    da = re.sub(r"\D", "", sa)
    db = re.sub(r"\D", "", sb)
    return bool(da and db and da == db)


def _resumen_carpeta_seguro(radicado, crear=False, raiz_casos=None):
    if not str(radicado or "").strip():
        return None
    try:
        import carpeta_probatoria
        return carpeta_probatoria.resumen_carpeta_probatoria(radicado, crear=crear, raiz_casos=raiz_casos)
    except Exception:
        return None


def alertas_terminos_radicado(radicado=None, hoy=None, incluir_amarillo=True, raiz_casos=None):
    """Retorna alertas activas de términos próximos/vencidos enriquecidas con vínculo a carpeta probatoria."""
    data = cargar_terminos()
    hoy_d = a_fecha(hoy) if hoy is not None else hoy_bogota()
    import gestion_radicados
    activos = gestion_radicados.radicados_activos()
    niveles = ("vencido", "rojo", "amarillo") if incluir_amarillo else ("vencido", "rojo")
    alertas = []
    for t in data.get("terminos", []):
        if not isinstance(t, dict) or t.get("estado", "activo") != "activo":
            continue
        rad_t = str(t.get("radicado") or "").strip()
        if re.sub(r"\D", "", rad_t) not in activos:
            continue
        if radicado is not None and not _coincide_radicado_alerta(rad_t, radicado):
            continue
        copia = dict(t)
        sem = enriquecer_termino_semaforo(copia, hoy=hoy_d)
        if sem["nivel"] not in niveles:
            continue
        copia["carpeta_probatoria"] = _resumen_carpeta_seguro(rad_t, crear=False, raiz_casos=raiz_casos)
        alertas.append(copia)
    alertas.sort(key=lambda x: (
        PRIORIDAD_SEMAFORO.get(x.get("semaforo") or "verde", 3),
        abs(int(x.get("dias_restantes", 0))),
    ))
    return alertas


def estado_alerta_y_carpeta_proceso(radicado, hoy=None, crear_carpeta=False, raiz_casos=None):
    """Estado consolidado de semáforo, alertas próximas y carpeta probatoria para un radicado."""
    import gestion_radicados
    if re.sub(r"\D", "", str(radicado or "")) not in gestion_radicados.radicados_activos():
        return {
            "radicado": str(radicado or "").strip(),
            "semaforo": None,
            "resumen_semaforo": resumir_semaforos([], hoy=hoy),
            "alertas_terminos": [],
            "carpeta_probatoria": None,
        }
    data = cargar_terminos()
    hoy_d = a_fecha(hoy) if hoy is not None else hoy_bogota()
    activos = []
    for t in data.get("terminos", []):
        if not isinstance(t, dict) or t.get("estado", "activo") != "activo":
            continue
        if not _coincide_radicado_alerta(t.get("radicado"), radicado):
            continue
        copia = dict(t)
        enriquecer_termino_semaforo(copia, hoy=hoy_d)
        activos.append(copia)
    resumen_sem = resumir_semaforos(activos, hoy=hoy_d)
    alertas = alertas_terminos_radicado(radicado, hoy=hoy_d, incluir_amarillo=True, raiz_casos=raiz_casos)
    carpeta = _resumen_carpeta_seguro(radicado, crear=crear_carpeta, raiz_casos=raiz_casos)
    return {
        "radicado": str(radicado or "").strip(),
        "semaforo": resumen_sem.get("peor_semaforo"),
        "resumen_semaforo": resumen_sem,
        "alertas_terminos": alertas,
        "carpeta_probatoria": carpeta,
    }

def procesar_consulta_chat(texto):
    t = _norm(texto)
    m_dias = re.search(r"\b(\d{1,2})\s+d[ií]as(?:\s+h[aá]biles)?\b", t)
    if not m_dias:
        for w, n in NUMEROS_TEXTO.items():
            if re.search(rf"\b{w}\s+d[ií]as(?:\s+h[aá]biles)?\b", t):
                m_dias = n
                break
    else:
        m_dias = int(m_dias.group(1))

    f_iso = _parsear_fecha(texto)
    quiere_registrar = any(k in t for k in ("registra", "guarda", "anota", "agenda", "agrega", "crea"))

    proc_match = None
    if os.path.exists(RUTA_JSON):
        with open(RUTA_JSON, encoding="utf-8") as f:
            procs = json.load(f).get("procesos", [])
        for p in procs:
            tokens = [w for w in _norm(p.get("nombre", "")).split() if len(w) >= 4]
            if any(w in t for w in tokens) or p.get("radicado", "") in t:
                proc_match = p
                break

    if m_dias and (f_iso or quiere_registrar):
        f_base = f_iso or hoy_bogota().isoformat()
        ini_iso, venc_iso = calcular_vencimiento(f_base, m_dias)
        rest = dias_habiles_restantes(venc_iso)
        if quiere_registrar and proc_match:
            reg = registrar_termino(
                proc_match["nombre"], proc_match["radicado"], proc_match.get("despacho", ""),
                f_base, m_dias, texto.strip(), origen="chat"
            )
            return json.dumps({"accion": "termino_registrado", "termino": reg, "semaforo": reg.get("semaforo_detalle"), "excel": RUTA_XLSX}, ensure_ascii=False)
        sem = calcular_semaforo_urgencia(dias_restantes=rest)
        return json.dumps({
            "accion": "calculo_rapido",
            "fecha_notificacion": f_base,
            "dias_habiles": m_dias,
            "inicio_computo_cgp": ini_iso,
            "fecha_vencimiento": venc_iso,
            "dias_habiles_restantes_hoy": rest,
            "semaforo": sem,
            "alerta_proxima": sem["es_alerta"],
        }, ensure_ascii=False)

    proximos, todos = evaluar_alertas(umbral_dias=2)
    resumen_sem = resumir_semaforos(todos)
    alertas_prox = alertas_terminos_radicado(incluir_amarillo=True)
    return json.dumps({
        "accion": "estado_terminos",
        "hoy": hoy_bogota().isoformat(),
        "resumen_semaforo": resumen_sem,
        "alertas_2_dias_o_menos": proximos,
        "alertas_proximas": alertas_prox,
        "todos_los_terminos_activos": todos,
        "excel": RUTA_XLSX,
    }, ensure_ascii=False)

def interceptar_chat(texto):
    t = _norm(texto)
    if len(t.split()) < 2:
        return None
    if any(k in t for k in ("memorial", "impulso", "subsanacion", "conciliacion", "audiencia", "copiloto", "audita", "auditar")):
        return None

    es_consulta_terminos = (
        any(k in t for k in (
            "computo de termino", "computo de terminos",
            "calculo de termino", "calculo de terminos",
            "control de terminos", "terminos procesales",
            "excel de terminos", "cuadro de terminos",
            "informe de terminos", "reporte de terminos",
            "como van los terminos", "como van mis terminos",
            "vencimiento de terminos", "terminos rama",
            "mis terminos", "que terminos tengo", "cuales terminos",
            "revisa los terminos", "revisar los terminos",
            "consulta los terminos", "estado de los terminos", "estado de terminos",
        ))
        or (
            any(v in t for v in ("calcula", "calcular", "computa", "computar", "registra", "anota", "dame", "muestra", "genera", "hazme", "haz"))
            and (
                re.search(r"\b(\d{1,2}|un|uno|una|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|quince|veinte|treinta)\s+d[ií]as(?:\s+h[aá]biles)?\b", t)
                or re.search(r"\bterminos?\b", t)
            )
            and not any(x in t for x in ("procesos", "publicaciones", "demanda", "tutela", "estudio", "temporizador", "pomodoro"))
        )
    )

    if not es_consulta_terminos:
        return None

    res_json = json.loads(procesar_consulta_chat(texto))
    accion = res_json.get("accion")

    if accion == "calculo_rapido":
        rest = res_json["dias_habiles_restantes_hoy"]
        sem = res_json.get("semaforo") or calcular_semaforo_urgencia(dias_restantes=rest)
        msg = (
            f"Cómputo Art. 118 CGP ({res_json['dias_habiles']} días hábiles desde {res_json['fecha_notificacion']}):\n"
            f"- Inicio del término: {res_json['inicio_computo_cgp']}\n"
            f"- Vencimiento exacto: {res_json['fecha_vencimiento']} (5:00 p. m.) — [{sem['etiqueta_corta']}] {sem['etiqueta']}."
        )
        if any(k in t for k in ("excel", "cuadro", "informe", "reporte")):
            ruta_xlsx = exportar_excel_terminos()
            if not os.environ.get("AVATAR_SIN_GUI"):
                try:
                    plataforma.abrir(ruta_xlsx)
                except Exception:
                    pass
            msg += f"\n- Control general en Excel: {ruta_xlsx}"
        return msg

    ruta_xlsx = exportar_excel_terminos()
    if not os.environ.get("AVATAR_SIN_GUI"):
        try:
            plataforma.abrir(ruta_xlsx)
        except Exception:
            pass

    if accion == "termino_registrado":
        reg = res_json["termino"]
        sem = reg.get("semaforo_detalle") or calcular_semaforo_urgencia(dias_restantes=reg.get("dias_restantes", 0))
        return (
            f"Término registrado y cuadro en Excel actualizado:\n"
            f"- Proceso: {reg['proceso']} | Vence: {reg['fecha_vencimiento']} (5:00 p. m.) | [{sem['etiqueta_corta']}] {sem['etiqueta']}\n"
            f"- Archivo Excel: {ruta_xlsx}"
        )

    todos = res_json.get("todos_los_terminos_activos") or []
    resumen_sem = res_json.get("resumen_semaforo") or resumir_semaforos(todos)
    alertados = [
        x for x in todos
        if (x.get("semaforo") or (x.get("semaforo_detalle") or {}).get("nivel")) in ("vencido", "rojo", "amarillo")
    ]
    alertados.sort(key=lambda x: (
        PRIORIDAD_SEMAFORO.get(x.get("semaforo") or "verde", 3),
        abs(int(x.get("dias_restantes", 0))),
    ))

    lineas = [
        (
            f"Cuadro de cómputo de términos generado en Excel ({len(todos)} activo(s) — "
            f"Vencido: {resumen_sem.get('vencido', 0)}, Rojo: {resumen_sem.get('rojo', 0)}, "
            f"Amarillo: {resumen_sem.get('amarillo', 0)}, Verde: {resumen_sem.get('verde', 0)}):"
        ),
        f"- Archivo Excel: {ruta_xlsx}",
    ]
    for item in alertados[:6]:
        sem_it = item.get("semaforo_detalle") or calcular_semaforo_urgencia(dias_restantes=item.get("dias_restantes", 0))
        carp_it = item.get("carpeta_probatoria") or _resumen_carpeta_seguro(item.get("radicado"), crear=False)
        suf_carp = f" | Carpeta probatoria: {carp_it['ruta']}" if carp_it and carp_it.get("ruta") else ""
        lineas.append(f"  • [{sem_it['etiqueta_corta']}] {item.get('proceso', 'Proceso')}: {sem_it['etiqueta']} ({item.get('fecha_vencimiento', '')}){suf_carp}")
    return "\n".join(lineas)

if __name__ == "__main__":
    arg = " ".join(sys.argv[1:]).strip()
    print(procesar_consulta_chat(arg or "estado de terminos"))
