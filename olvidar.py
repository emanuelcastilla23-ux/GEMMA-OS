import importlib
import json
import os
import shutil
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
RUTA_MEMORIA = os.path.join(BASE, "memoria.json")

# Cómo manda el avatar los mensajes del botón al código (se detectó en motor.py al instalar)
ENVIAR = "console.log"

# Posición del botón (píxeles). Cámbialas si choca con otro botón.
ARRIBA_PX = 152
DERECHA_PX = 12

_JS = r"""
(function () {
  if (document.getElementById("olvidar")) { return; }
  var css = document.createElement("style");
  css.textContent =
    "#olvidar{position:fixed;top:__ARRIBA__px;right:__DERECHA__px;z-index:99999;" +
    "font:700 11px sans-serif;padding:6px 10px;border:0;border-radius:14px;" +
    "background:#f1f1f1;color:#2a2a3a;cursor:pointer;box-shadow:0 1px 4px rgba(0,0,0,.25)}" +
    "#olvidar.seguro{background:#e5484d;color:#fff}" +
    "#olvidar.listo{background:#2fa36b;color:#fff}";
  document.head.appendChild(css);
  var b = document.createElement("button");
  b.id = "olvidar";
  b.textContent = "\ud83e\uddf9 Olvidar";
  document.body.appendChild(b);
  var estado = "normal";
  var temporizador = null;
  function poner(e, texto, ms) {
    estado = e;
    b.className = (e === "normal" || e === "trabajando") ? "" : e;
    b.textContent = texto;
    clearTimeout(temporizador);
    if (ms) { temporizador = setTimeout(function () { poner("normal", "\ud83e\uddf9 Olvidar", 0); }, ms); }
  }
  b.addEventListener("click", function () {
    if (estado === "normal") {
      poner("seguro", "\u00bfSeguro? Otro clic", 5000);
    } else if (estado === "seguro") {
      poner("trabajando", "Olvidando...", 20000);
      console.log("__OLVIDAR__");
    } else if (estado === "listo") {
      poner("trabajando", "Restaurando...", 20000);
      console.log("__DESHACER_OLVIDO__");
    }
  });
  window.olvidarEstado = function (e, texto, ms) { poner(e, texto, ms); };
})();
"""

JS_OLVIDAR = (_JS.replace("console.log", ENVIAR)
                 .replace("__ARRIBA__", str(ARRIBA_PX))
                 .replace("__DERECHA__", str(DERECHA_PX)))

# Lo último que se olvidó, para poder deshacerlo
_ultimo = {"respaldo": None, "buffer": []}


def _recargar(modulo):
    # Vuelve a leer memoria.json en el módulo de memoria del avatar, por si guarda una copia en RAM
    if modulo is None:
        return
    try:
        importlib.reload(modulo)
    except Exception as e:
        print("[avatar] olvidar: no pude recargar la memoria: %s" % e, file=sys.stderr, flush=True)


def olvidar_ahora(buffer, memoria_modulo=None):
    # Hace copia de memoria.json, la vacía y vacía lo acumulado de Discord. NO toca prompts ni skills.
    res = {"ok": True, "entradas": 0, "discord": 0, "error": ""}
    try:
        _ultimo["respaldo"] = None
        if os.path.exists(RUTA_MEMORIA):
            try:
                with open(RUTA_MEMORIA, encoding="utf-8") as f:
                    res["entradas"] = len(json.load(f))
            except Exception:
                res["entradas"] = 0
            respaldo = RUTA_MEMORIA + ".bak_olvido_" + time.strftime("%Y%m%d_%H%M%S")
            shutil.copy(RUTA_MEMORIA, respaldo)
            with open(RUTA_MEMORIA + ".nuevo", "w", encoding="utf-8") as f:
                f.write("[]")
            os.replace(RUTA_MEMORIA + ".nuevo", RUTA_MEMORIA)
            _ultimo["respaldo"] = respaldo
        _ultimo["buffer"] = list(buffer)
        res["discord"] = len(buffer)
        buffer.clear()
        _recargar(memoria_modulo)
        print("[avatar] olvidar: %d recuerdos y %d frases de Discord borrados" % (res["entradas"], res["discord"]),
              file=sys.stderr, flush=True)
    except Exception as e:
        res["ok"] = False
        res["error"] = str(e)
        print("[avatar] olvidar: error: %s" % e, file=sys.stderr, flush=True)
    return res


def deshacer(buffer, memoria_modulo=None):
    # Restaura lo último que se olvidó (copia de memoria.json y frases de Discord)
    res = {"ok": True, "entradas": 0, "discord": 0, "error": ""}
    try:
        respaldo = _ultimo.get("respaldo")
        if not respaldo and not _ultimo.get("buffer"):
            res["ok"] = False
            res["error"] = "No hay nada que restaurar"
            return res
        if respaldo and os.path.exists(respaldo):
            shutil.copy(respaldo, RUTA_MEMORIA)
            try:
                with open(RUTA_MEMORIA, encoding="utf-8") as f:
                    res["entradas"] = len(json.load(f))
            except Exception:
                pass
        buffer.extend(_ultimo.get("buffer", []))
        res["discord"] = len(_ultimo.get("buffer", []))
        _ultimo["respaldo"] = None
        _ultimo["buffer"] = []
        _recargar(memoria_modulo)
        print("[avatar] olvidar: restaurado", file=sys.stderr, flush=True)
    except Exception as e:
        res["ok"] = False
        res["error"] = str(e)
    return res


def js_resultado(res, accion):
    # JS que actualiza el texto del botón según el resultado
    if not res.get("ok"):
        texto = "Error: " + str(res.get("error", ""))[:40]
        return "olvidarEstado(%s, %s, 6000);" % (json.dumps("normal"), json.dumps(texto, ensure_ascii=True))
    if accion == "olvidar":
        texto = "Olvidado (%d + %d) · Deshacer" % (res["entradas"], res["discord"])
        return "olvidarEstado(%s, %s, 12000);" % (json.dumps("listo"), json.dumps(texto, ensure_ascii=True))
    return "olvidarEstado(%s, %s, 3000);" % (json.dumps("normal"), json.dumps("Restaurado", ensure_ascii=True))
