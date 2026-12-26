"""Temperatura por tipo de consulta y regla de rigor para los motores.

- rigurosa (0.1): leyes, jurisprudencia, plazos, radicados, memoriales.
- equilibrada (0.4): análisis, consultas mixtas o sin señales claras.
- creativa (0.8): ideas, propuestas, alternativas.
Los valores se pueden editar en config_temperatura.json.
"""
import json
import os
import re
import unicodedata

import persistencia_json

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA = os.path.join(BASE, "config_temperatura.json")
POR_DEFECTO = {"rigurosa": 0.1, "equilibrada": 0.4, "creativa": 0.8, "themis": 0.3}
MARCA = "[REGLA DE RIGOR]"
REGLA = (
    MARCA + " No inventes leyes, artículos, sentencias, radicados, fechas ni citas. "
    "Si no puedes verificar una fuente, escribe «no verificado» en vez de citarla. "
    "Las ideas pueden ser creativas, pero márcalas como ideas."
)

_RIGOR = re.compile(
    r"\b(?:ley|leyes|articulo|articulos|art|decreto|decretos|sentencia|sentencias|"
    r"jurisprudencia|jurisprudencial|corte|radicado|radicados|termino|terminos|plazo|plazos|"
    r"vence|vencen|vencimiento|cita|citas|citar|norma|normas|codigo|cgp|cpp|cpaca|"
    r"constitucion|constitucional|memorial|demanda|contestacion|recurso|apelacion|casacion|"
    r"juzgado|proceso|procesos|fuente|fuentes|verifica|verificar|exacto|exacta|fecha|fechas|"
    r"calcula|calcular|tutela|audiencia|radicacion|sustitucion)\b"
)
_CREATIVA = re.compile(
    r"\b(?:idea|ideas|lluvia de ideas|brainstorm|brainstorming|creativo|creativa|creativos|"
    r"creativas|imagina|imaginar|inventa|propon|proponme|propuesta|propuestas|alternativa|"
    r"alternativas|sugiere|sugerencia|sugerencias|opciones|enfoque|enfoques|estrategia|"
    r"estrategias|se te ocurre|que opinas|nombre para|slogan)\b"
)


def _norm(txt):
    s = unicodedata.normalize("NFD", (txt or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s).strip()


def _limpio(texto):
    """Texto sin el bloque de rigor (para no clasificar la propia regla)."""
    return str(texto or "").split(MARCA)[0]


def categoria(texto):
    if "[THEMIS]" in str(texto or ""):
        return "themis"
    t = _norm(_limpio(texto))
    r = bool(_RIGOR.search(t))
    c = bool(_CREATIVA.search(t))
    if r and c:
        return "equilibrada"
    if r:
        return "rigurosa"
    if c:
        return "creativa"
    return "equilibrada"


def _valores():
    v = dict(POR_DEFECTO)
    ruta_ui = os.path.join(BASE, "config_ui_editorial.json")
    datos_ui, ok_ui = persistencia_json.leer_json_seguro(
        ruta_ui,
        dict,
        tipo_esperado=dict,
        respaldar_corrupto=True,
    )
    if ok_ui:
        t_ui = datos_ui.get("temperatura")
        if isinstance(t_ui, (int, float)):
            v["equilibrada"] = max(0.0, min(1.0, float(t_ui)))
    datos, ok = persistencia_json.leer_json_seguro(
        RUTA,
        dict,
        tipo_esperado=dict,
        respaldar_corrupto=True,
    )
    if ok:
        for k, x in datos.items():
            if k in v:
                try:
                    v[k] = max(0.0, min(1.0, float(x)))
                except (ValueError, TypeError):
                    pass
    return v


def fijar_equilibrada(valor):
    """Sincroniza el control deslizante de temperatura de la UI con config_temperatura.json."""
    val = round(max(0.0, min(1.0, float(valor))), 2)
    actual = _valores()
    actual["equilibrada"] = val
    try:
        persistencia_json.escribir_json_atomico(RUTA, actual, usar_lock=True)
    except Exception:
        pass
    return val


def temperatura_para(texto):
    return _valores()[categoria(texto)]


def con_rigor(texto):
    """Agrega la regla de rigor al prompt (una sola vez)."""
    texto = str(texto or "")
    return texto if MARCA in texto else texto + "\n\n" + REGLA


def aplicar_ollama(datos):
    """Agrega options.temperature a una petición de Ollama con mensajes o prompt."""
    if not isinstance(datos, dict):
        return datos
    texto = None
    msgs = datos.get("messages")
    if isinstance(msgs, list):
        for m in reversed(msgs):
            if isinstance(m, dict) and m.get("role") == "user":
                texto = m.get("content")
                break
    elif isinstance(datos.get("prompt"), str):
        texto = datos["prompt"]
    if not isinstance(texto, str):
        return datos
    nuevo = dict(datos)
    opciones = dict(nuevo.get("options") or {})
    opciones.setdefault("temperature", temperatura_para(texto))
    nuevo["options"] = opciones
    return nuevo
