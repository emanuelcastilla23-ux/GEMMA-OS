"""Motor de Claude por API (sin dependencias externas).

La clave se lee de la variable de entorno ANTHROPIC_API_KEY o del archivo
.env que esté junto a este módulo. Nunca se escribe en el código.

Prueba rápida:
    python motores_api.py "responde solo con la palabra hola"
"""
import temperatura
import json
import os
import plataforma
import sys
import urllib.error
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
URL = "https://api.anthropic.com/v1/messages"
VERSION_API = "2023-06-01"

# IDs oficiales de la API Messages de Anthropic (con respaldo automático si una cuenta aún no tiene 4-6).
MODELOS = {
    "opus": "claude-opus-4-6",
    "sonnet": "claude-sonnet-4-6",
    "haiku": "claude-haiku-4-5",
}
_RESPALDO_SONNET = "claude-sonnet-4-5-20250929"
MODELO_POR_DEFECTO = os.environ.get("CLAUDE_MODELO") or MODELOS["sonnet"]


def _clave():
    clave = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if clave:
        return clave
    try:
        with open(os.path.join(BASE, ".env"), encoding="utf-8") as f:
            for linea in f:
                linea = linea.strip()
                if linea.startswith("ANTHROPIC_API_KEY="):
                    return linea.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def disponible():
    """True si hay una clave configurada."""
    return bool(_clave())


def responder(texto, sistema="", modelo=None, max_tokens=4096, timeout=90, _sin_temperatura=False):
    """Envía un mensaje a Claude y devuelve el texto de la respuesta."""
    clave = _clave()
    if not clave:
        raise RuntimeError(
            "Falta ANTHROPIC_API_KEY (variable de entorno o archivo .env)"
        )
    cuerpo = {
        "model": modelo or MODELO_POR_DEFECTO,
        "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": texto}],
    }
    if sistema:
        cuerpo["system"] = sistema
    if not _sin_temperatura:
        cuerpo["temperature"] = temperatura.temperatura_para(texto)
    peticion = urllib.request.Request(
        URL,
        data=json.dumps(cuerpo).encode("utf-8"),
        headers={
            "content-type": "application/json",
            "x-api-key": clave,
            "anthropic-version": VERSION_API,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(peticion, timeout=timeout) as r:
            datos = json.load(r)
    except urllib.error.HTTPError as e:
        detalle = e.read().decode("utf-8", "replace")[:300]
        if e.code == 400 and "temperature" in detalle.lower() and not _sin_temperatura:
            return responder(texto, sistema, modelo, max_tokens, timeout, _sin_temperatura=True)
        if e.code == 404 and (modelo or MODELO_POR_DEFECTO) != _RESPALDO_SONNET:
            return responder(texto, sistema, _RESPALDO_SONNET, max_tokens, timeout, _sin_temperatura=_sin_temperatura)
        raise RuntimeError("Claude API " + str(e.code) + ": " + detalle) from None
    except urllib.error.URLError as e:
        raise RuntimeError("No pude conectar con la API de Claude: " + str(e.reason)) from None
    return "".join(
        b.get("text", "") for b in datos.get("content", []) if b.get("type") == "text"
    ).strip()


def guardar_clave(clave):
    """Guarda ANTHROPIC_API_KEY en el .env junto a este modulo (permisos 600)."""
    clave = (clave or "").strip()
    if not clave or any(c.isspace() for c in clave):
        raise ValueError("La clave esta vacia o contiene espacios.")
    ruta = os.path.join(BASE, ".env")
    lineas = []
    try:
        with open(ruta, encoding="utf-8") as f:
            lineas = [
                linea for linea in f.read().splitlines()
                if not linea.strip().startswith("ANTHROPIC_API_KEY=")
            ]
    except OSError:
        pass
    lineas.append("ANTHROPIC_API_KEY=" + clave)
    tmp = ruta + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lineas) + "\n")
    plataforma.reemplazar_atomico(tmp, ruta)
    try:
        os.chmod(ruta, 0o600)
    except OSError:
        pass


if __name__ == "__main__":
    pregunta = " ".join(sys.argv[1:]) or "responde solo con la palabra hola"
    print(responder(pregunta))