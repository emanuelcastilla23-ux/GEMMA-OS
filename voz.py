import os
import re

import adjuntos
import plataforma

# Guarda si el usuario quiere que el asistente SIEMPRE responda en voz alta
ARCHIVO = plataforma.ruta_estado(".estado_voz")
_estado = {"on": None}


def activa():
    if _estado["on"] is None:
        try:
            with open(ARCHIVO, encoding="utf-8") as f:
                _estado["on"] = f.read().strip() == "on"
        except Exception:
            _estado["on"] = False
    return _estado["on"]


def alternar():
    _estado["on"] = not activa()
    try:
        with open(ARCHIVO, "w", encoding="utf-8") as f:
            f.write("on" if _estado["on"] else "off")
    except Exception:
        pass
    return _estado["on"]


def js_estado():
    return "if (window.vozEstado) window.vozEstado(" + ("true" if activa() else "false") + ");"


# Boton "Voz" (debajo del microfono)
JS_VOZ = r"""
(function () {
  const css = document.createElement("style");
  css.textContent =
    "#voz{position:fixed;top:54px;right:8px;height:30px;padding:0 12px;border:0;" +
    "border-radius:15px;outline:0;cursor:pointer;font:600 12px Segoe UI,Arial,sans-serif;" +
    "background:rgba(255,255,255,.95);color:#2a2540;box-shadow:0 4px 14px rgba(0,0,0,.25)}" +
    "#voz.on{background:#7a56e0;color:#fff}";
  document.head.appendChild(css);
  const b = document.createElement("button");
  b.id = "voz";
  b.textContent = "🔊 Voz: off";
  b.title = "Responder siempre en voz alta";
  b.addEventListener("click", function () {
    console.log("__VOZ__");
    const e = document.getElementById("entrada");
    if (e) e.focus();
  });
  document.body.appendChild(b);
  window.vozEstado = function (on) {
    b.textContent = on ? "🔊 Voz: ON" : "🔊 Voz: off";
    b.classList.toggle("on", on);
  };
})();
"""

_TIEMPO = re.compile(
    r"[\[\(]?\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?"
    r"(?:\s*(?:-|–|>|-->)\s*\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d+)?)?[\]\)]?"
)
_ETIQUETA = re.compile(r"^(micr[oó]fono|mic|sistema|usuario|yo|speaker\s*\d*)\s*:\s*", re.I)
_CABECERA = re.compile(r"^(transcripci[oó]n|fecha|fuente|modo|archivo|duraci[oó]n)\b.{0,70}$", re.I)


def limpiar(texto):
    # Deja solo lo que se dijo: quita cabeceras, marcas de tiempo y etiquetas
    partes = []
    for linea in (texto or "").splitlines():
        s = linea.strip()
        if not s or s.startswith("#") or set(s) <= set("-=_* "):
            continue
        if _CABECERA.match(s):
            continue
        s = _TIEMPO.sub("", s).strip()
        s = _ETIQUETA.sub("", s).strip()
        if s:
            partes.append(s)
    return " ".join(partes).strip()


def leer_transcripcion(ruta):
    try:
        if ruta.lower().endswith(".docx"):
            texto = adjuntos.texto_docx(ruta)
        else:
            with open(ruta, encoding="utf-8", errors="ignore") as f:
                texto = f.read()
    except Exception:
        return ""
    return limpiar(texto)
