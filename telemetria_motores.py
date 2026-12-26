"""Telemetría en tiempo real por motor: consumo, peticiones y cooldown persistente."""
import json, os, re, time, urllib.request
from datetime import date, datetime

import persistencia_json

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA = os.path.join(BASE, "estado_motores.json")
MOTORES = ["Auto", "Claude", "Codex", "Gemini", "DeepSeek", "OpenCode", "GitHub Copilot", "Ollama", "Antigravity", "Themis", "Debate", "Stockfish"]
MOTORES_LOCALES = {"Ollama", "Stockfish"}
_VACIO = {
    "tokens_entrada": 0, "tokens_salida": 0, "tokens_totales": 0,
    "peticiones_hoy": 0, "peticiones_sesion": 0, "reset_timestamp": 0.0,
    "bloqueo": "", "ultimo_error": "", "procesando": False, "ultimo_dia": "",
}

def normalizar_motor(nombre):
    n = str(nombre or "").strip().lower()
    if not n or n == "auto": return "Auto"
    if "claude" in n: return "Claude"
    if "codex" in n: return "Codex"
    if "gemini" in n: return "Gemini"
    if "deepseek" in n: return "DeepSeek"
    if "opencode" in n or "open code" in n: return "OpenCode"
    if "copilot" in n: return "GitHub Copilot"
    if "llama" in n or "ollama" in n: return "Ollama"
    if "antigravity" in n: return "Antigravity"
    if "themis" in n: return "Themis"
    if "debate" in n: return "Debate"
    if "stockfish" in n: return "Stockfish"
    return "Auto"

def _estado_inicial():
    return {m: dict(_VACIO) for m in MOTORES}

def _guardar(datos):
    persistencia_json.escribir_json_atomico(RUTA, datos, usar_lock=True)

def _cargar():
    datos, ok = persistencia_json.leer_json_seguro(
        RUTA,
        _estado_inicial,
        tipo_esperado=dict,
        respaldar_corrupto=True,
        usar_lock=True,
    )
    if not ok or not os.path.exists(RUTA):
        _guardar(datos)
        return datos
    base = _estado_inicial()
    for m in MOTORES:
        if isinstance(datos.get(m), dict):
            base[m].update(datos[m])
    return base

_SESION_INICIADA = False

def _fecha_hoy_bogota():
    try:
        from calendario_judicial import hoy_bogota
        return hoy_bogota().isoformat()
    except Exception:
        from datetime import timedelta, timezone
        return datetime.now(timezone(timedelta(hours=-5))).date().isoformat()

def _hoy(datos):
    global _SESION_INICIADA
    hoy = _fecha_hoy_bogota()
    cambio_dia = False
    for m in MOTORES:
        if datos[m].get("ultimo_dia") != hoy:
            datos[m]["peticiones_hoy"] = 0
            datos[m]["peticiones_sesion"] = 0
            datos[m]["ultimo_dia"] = hoy
            cambio_dia = True
    if not _SESION_INICIADA:
        hubo_reset = False
        for m in MOTORES:
            if int(datos[m].get("peticiones_sesion", 0) or 0) != 0:
                datos[m]["peticiones_sesion"] = 0
                hubo_reset = True
        _SESION_INICIADA = True
        if hubo_reset or cambio_dia:
            _guardar(datos)
    elif cambio_dia:
        _guardar(datos)
    return datos

def _segundos_hasta_fecha_o_hora(txt):
    limpio = re.sub(r"(\d+)(st|nd|rd|th)", r"\1", str(txt or "").strip(), flags=re.I)
    for fmt in ("%b %d, %Y %I:%M %p", "%B %d, %Y %I:%M %p", "%b %d %Y %I:%M %p"):
        try:
            diff = int(datetime.strptime(limpio, fmt).timestamp() - time.time())
            return diff if diff > 0 else None
        except ValueError:
            pass
    m = re.search(r"(\d{1,2}):(\d{2})\s*(am|pm)?", limpio, re.I)
    if not m: return None
    h, mm, ap = int(m.group(1)), int(m.group(2)), (m.group(3) or "").lower()
    if ap == "pm" and h != 12: h += 12
    elif ap == "am" and h == 12: h = 0
    if h > 23 or mm > 59: return None
    a = time.localtime()
    obj = time.mktime((a.tm_year, a.tm_mon, a.tm_mday, h, mm, 0, 0, 0, -1))
    if obj <= time.time(): obj += 86400
    return int(obj - time.time())

def parse_cooldown(texto):
    low = str(texto or "").lower()
    m_ms = re.search(r'"?retryafterms"?\s*[:=]\s*(\d+)', low)
    if m_ms and int(m_ms.group(1)) >= 1000:
        return int(int(m_ms.group(1)) / 1000)
    m = re.search(r"(?:retry|try again|wait)\s+in\s+(?:(\d+)\s*d)?\s*(?:(\d+)\s*h)?\s*(?:(\d+)\s*m)?\s*(?:(\d+)\s*s)?", low)
    if m and any(m.groups()):
        tot = int(m.group(1) or 0)*86400 + int(m.group(2) or 0)*3600 + int(m.group(3) or 0)*60 + int(m.group(4) or 0)
        if tot > 0: return tot
    m = re.search(r"(?:try again at|resets? at)\s+([a-z]+\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}\s+\d{1,2}:\d{2}\s*(?:am|pm)|\d{1,2}:\d{2}(?:\s*(?:am|pm))?)", low)
    if m:
        s = _segundos_hasta_fecha_o_hora(m.group(1))
        if s and s > 0: return s
    m = re.search(r"retry-after[:\s]+(\d+)", low)
    return int(m.group(1)) if m else None

def registrar_consumo(motor, texto_entrada="", texto_salida="", tokens_in=None, tokens_out=None):
    motor = normalizar_motor(motor)
    datos = _hoy(_cargar())
    tin = int(tokens_in if tokens_in is not None else max(1, len(str(texto_entrada or "")) // 4))
    tout = int(tokens_out if tokens_out is not None else max(1, len(str(texto_salida or "")) // 4))
    datos[motor]["tokens_entrada"] += tin
    datos[motor]["tokens_salida"] += tout
    datos[motor]["tokens_totales"] += tin + tout
    datos[motor]["peticiones_hoy"] += 1
    datos[motor]["peticiones_sesion"] += 1
    datos[motor]["bloqueo"] = ""
    datos[motor]["reset_timestamp"] = 0.0
    datos[motor]["procesando"] = False
    _guardar(datos)
    return datos[motor]

def registrar_error(motor, texto, returncode=1):
    motor = normalizar_motor(motor)
    raw = str(texto or "")
    low = raw.lower()
    datos = _hoy(_cargar())
    datos[motor]["procesando"] = False
    es_gen = any(x in low for x in ("opencode no pudo completar", "no pude obtener una respuesta", "no están disponibles ahora", "no pudieron generar una respuesta"))
    if es_gen and datos[motor].get("bloqueo") in ("cuota", "credito_auth", "ollama_offline"):
        _guardar(datos)
        return None
    lineas = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    datos[motor]["ultimo_error"] = (" | ".join(lineas)[-320:]) if lineas else "Sin salida del CLI"
    segs = parse_cooldown(raw)
    if segs is None and any(x in low for x in ("429", "quota", "rate limit", "usage limit", "hit your usage limit", "freeusagelimiterror", "used today", "exceeded")):
        segs = 30 * 60
    if segs and segs > 0:
        datos[motor]["bloqueo"] = "cuota"
        datos[motor]["reset_timestamp"] = time.time() + segs
        _guardar(datos)
        return segs
    if any(x in low for x in ("insufficient balance", "out of credits", "billing", "402", "not logged in", "authentication", "unauthorized", "401", "403")):
        datos[motor]["bloqueo"] = "credito_auth"
        datos[motor]["reset_timestamp"] = 0.0
        _guardar(datos)
        return None
    if motor == "Ollama" and any(x in low for x in ("connection refused", "could not connect", "11434", "not found")):
        datos[motor]["bloqueo"] = "ollama_offline"
        datos[motor]["reset_timestamp"] = 0.0
        _guardar(datos)
        return None
    datos[motor]["bloqueo"] = "error"
    datos[motor]["reset_timestamp"] = 0.0
    _guardar(datos)
    return None

def registrar_fallo(motor, texto, returncode=1):
    return registrar_error(motor, texto, returncode=returncode)

def registrar_resultado(motor, ok=False, raw_error="", returncode=0, texto_entrada="", texto_salida="", tokens_in=None, tokens_out=None):
    motor = normalizar_motor(motor)
    sal = (texto_salida or "").strip()
    crudo = (raw_error or sal).strip()
    if not ok or not sal or sal.startswith(("No pude obtener una respuesta", "Los motores automáticos", "OpenCode no pudo completar", "⚠️", "⛔")):
        return registrar_error(motor, crudo, returncode=returncode or 1)
    return registrar_consumo(motor, texto_entrada, sal, tokens_in=tokens_in, tokens_out=tokens_out)

def marcar_procesando(motor, activo):
    motor = normalizar_motor(motor)
    datos = _hoy(_cargar())
    datos[motor]["procesando"] = bool(activo)
    _guardar(datos)

def segundos_restantes(motor):
    motor = normalizar_motor(motor)
    datos = _hoy(_cargar())
    ts = float(datos[motor].get("reset_timestamp") or 0)
    rest = ts - time.time()
    if rest <= 0:
        if ts > 0:
            datos[motor]["reset_timestamp"] = 0.0
            if datos[motor].get("bloqueo") == "cuota": datos[motor]["bloqueo"] = ""
            _guardar(datos)
        return 0
    return int(rest)

def stats(motor):
    return _hoy(_cargar())[normalizar_motor(motor)]

def estado(motor):
    if segundos_restantes(motor) > 0: return "cooldown"
    return "procesando" if stats(motor).get("procesando") else "disponible"

def formatear_tiempo(s):
    s = max(0, int(s))
    d, rem = divmod(s, 86400)
    h, rem = divmod(rem, 3600)
    m, sec = divmod(rem, 60)
    if d: return "%dd %02dh %02dm" % (d, h, m)
    if h: return "%02dh %02dm %02ds" % (h, m, sec)
    return ("%02dm %02ds" % (m, sec)) if m else ("%02ds" % sec)

def formatear_tokens(n):
    n = int(n or 0)
    return ("%.1fk" % (n / 1000.0)) if n >= 1000 else str(n)

def sincronizar_telemetria_local():
    datos = _hoy(_cargar())
    ahora = time.time()
    for m in MOTORES:
        ts = float(datos[m].get("reset_timestamp") or 0)
        if 0 < ts <= ahora:
            if datos[m].get("bloqueo") == "cuota": datos[m]["bloqueo"] = ""
            datos[m]["reset_timestamp"] = 0.0
    online = False
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=0.35) as r:
            online = (r.status == 200)
    except Exception:
        pass
    if online and datos["Ollama"].get("bloqueo") == "ollama_offline":
        datos["Ollama"]["bloqueo"] = ""
    elif not online and datos["Ollama"].get("bloqueo") not in ("cuota", "credito_auth"):
        datos["Ollama"]["bloqueo"] = "ollama_offline"
    _guardar(datos)
    return datos

def pildora_ui(motor, compact=False, processing=False):
    motor = normalizar_motor(motor)
    st = stats(motor)
    secs = segundos_restantes(motor)
    bloq = st.get("bloqueo", "")
    tot, tin, tout = formatear_tokens(st["tokens_totales"]), formatear_tokens(st["tokens_entrada"]), formatear_tokens(st["tokens_salida"])
    req = st["peticiones_hoy"]
    en_curso = bool(processing or st.get("procesando"))
    if compact:
        if en_curso: return "⚡ %s tok" % tot
        if secs > 0: return "⏳ %s · %s tok" % (formatear_tiempo(secs), tot)
        if bloq == "credito_auth": return "⛔ Sin saldo · %s tok" % tot
        if bloq == "ollama_offline": return "⚠️ Ollama off · %s tok" % tot
        if bloq == "error": return "⚠️ Error · %s tok" % tot
        return "● %s · %s tok" % (motor, tot)
    if en_curso: return "⚡ Generando... · %s tok (↑%s / ↓%s) · %d req" % (tot, tin, tout, req)
    if secs > 0: return "⏳ Espera %s · Gastado: %s tok (↑%s / ↓%s) · %d req" % (formatear_tiempo(secs), tot, tin, tout, req)
    if bloq == "credito_auth": return "⛔ Sin créditos/Auth · Gastado: %s tok (↑%s / ↓%s) · %d req" % (tot, tin, tout, req)
    if bloq == "ollama_offline": return "⚠️ Ollama apagado · Local ($0): %s tok · %d req" % (tot, req)
    if bloq == "error": return "⚠️ Error CLI (ver cursor) · Gastado: %s tok (↑%s / ↓%s) · %d req" % (tot, tin, tout, req)
    if motor in MOTORES_LOCALES: return "● Listo (Local · $0) · %s tok (↑%s / ↓%s) · %d req" % (tot, tin, tout, req)
    return "● Listo · %s tok (↑%s / ↓%s) · %d req" % (tot, tin, tout, req)

def pildora(motor):
    return pildora_ui(motor)

def tooltip(motor):
    motor = normalizar_motor(motor)
    st = stats(motor)
    secs = segundos_restantes(motor)
    bloq = st.get("bloqueo", "")
    est = ("generando" if st.get("procesando") else ("espera %s" % formatear_tiempo(secs) if secs > 0 else ({"credito_auth": "sin créditos/auth", "ollama_offline": "ollama apagado", "error": "error CLI"}.get(bloq) or "listo")))
    costo = "Local ($0)" if motor in MOTORES_LOCALES else "API/CLI"
    err = st.get("ultimo_error", "")
    return "%s [%s] | %s | entrada %d | salida %d | total %d tok | hoy %d req | sesión %d req%s" % (
        motor, costo, est, st["tokens_entrada"], st["tokens_salida"], st["tokens_totales"], st["peticiones_hoy"], st["peticiones_sesion"], (" | detalle: " + err) if err else ""
    )
