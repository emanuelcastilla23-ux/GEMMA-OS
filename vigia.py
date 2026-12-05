import os
import shutil
import subprocess_compat as subprocess
import tempfile
import threading
import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, qGray

import motor

# ---- Ajustes (puedes cambiarlos) ----
CARPETA = os.path.join(tempfile.gettempdir(), "avatar_vigia")
INTERVALO = 120        # segundos entre revisiones del vigia
PRIMERA_ESPERA = 15    # segundos hasta la primera revision al activarlo
ENTRE_CONSEJOS = 180   # segundos minimos entre un consejo y el siguiente
UMBRAL = 6.0           # cuanto debe cambiar la pantalla para volver a analizarla
ANCHO_MAX = 1600       # las capturas se reducen a este ancho
# Que se captura: "-m" monitor donde esta el cursor, "-f" todos los monitores, "-a" ventana activa
MODO_CAPTURA = "-m"

PROMPT_MIRAR = (
    "Te adjunto una captura de mi pantalla actual. Dime en pocas frases qué ves y, "
    "si puedes, dame un consejo útil sobre lo que estoy haciendo. "
    "No uses herramientas ni modifiques archivos."
)
PROMPT_VIGIA = (
    "Te adjunto una captura de mi pantalla. Eres mi asistente y la miras de vez en cuando. "
    "Solo si ves algo en lo que puedas ayudarme de verdad (un error, un consejo útil, "
    "algo que se pueda mejorar o un riesgo), responde con un consejo breve de 1 a 3 frases. "
    "Si no hay nada útil que decir, responde exactamente: SILENCIO. "
    "No describas la pantalla sin necesidad. Sin markdown, sin herramientas y sin modificar archivos."
)

# Botones de la ventana: "Mirar" (una vez) y "Vigia" (activar/desactivar)
JS_VIGIA = r"""
(function () {
  const css = document.createElement("style");
  css.textContent =
    "#mirar,#vigia{position:fixed;top:48px;height:30px;padding:0 12px;border:0;" +
    "border-radius:15px;outline:0;cursor:pointer;font:600 12px Segoe UI,Arial,sans-serif;" +
    "background:rgba(255,255,255,.95);color:#2a2540;box-shadow:0 4px 14px rgba(0,0,0,.25)}" +
    "#mirar{left:8px}#vigia{left:84px}" +
    "#vigia.on{background:#e04a5f;color:#fff;animation:pulsoV 1.6s infinite}" +
    "@keyframes pulsoV{0%,100%{box-shadow:0 0 0 0 rgba(224,74,95,.55)}" +
    "50%{box-shadow:0 0 0 7px rgba(224,74,95,0)}}";
  document.head.appendChild(css);

  const m = document.createElement("button");
  m.id = "mirar";
  m.textContent = "👁 Mirar";
  m.title = "Mirar mi pantalla ahora (usa lo que escribas en la caja como pregunta)";
  m.addEventListener("click", function () {
    const e = document.getElementById("entrada");
    const t = e ? e.value.trim() : "";
    if (e) { e.value = ""; e.focus(); }
    setEstado("pensando");
    console.log("__MIRAR__" + t);
  });
  document.body.appendChild(m);

  const v = document.createElement("button");
  v.id = "vigia";
  v.textContent = "Vigía: off";
  v.title = "Vigilar la pantalla y avisarme solo si ve algo útil";
  v.addEventListener("click", function () {
    console.log("__VIGIA__");
    const e = document.getElementById("entrada");
    if (e) e.focus();
  });
  document.body.appendChild(v);

  window.vigiaEstado = function (activo) {
    v.textContent = activo ? "👁 Vigía: ON" : "Vigía: off";
    v.classList.toggle("on", activo);
  };
})();
"""

_estado = {"activo": False, "huella": None, "ultimo_consejo": 0.0, "gen": 0, "decir": None}
_lock = threading.Lock()


def js_estado():
    return "if (window.vigiaEstado) window.vigiaEstado(" + ("true" if _estado["activo"] else "false") + ");"


def _borrar(ruta):
    try:
        if ruta and os.path.exists(ruta):
            os.remove(ruta)
    except Exception:
        pass


def limpiar(texto):
    lineas = [l for l in (texto or "").splitlines() if l.strip() and not l.startswith(">")]
    return "\n".join(lineas).replace("*", "").strip()


def capturar():
    # Devuelve (ruta, error). Usa Spectacle en modo silencioso.
    exe = shutil.which("spectacle")
    if not exe:
        return None, "No encuentro Spectacle, que es lo que uso para ver la pantalla."
    os.makedirs(CARPETA, exist_ok=True)
    png = os.path.join(CARPETA, "pantalla_%d.png" % int(time.time() * 1000))
    try:
        subprocess.run(
            [exe, "-b", "-n", MODO_CAPTURA, "-o", png],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except Exception as e:
        return None, "No pude capturar la pantalla: " + str(e)
    if not os.path.exists(png) or os.path.getsize(png) == 0:
        return None, "Spectacle no pudo capturar la pantalla."
    img = QImage(png)
    if img.isNull():
        _borrar(png)
        return None, "No pude leer la captura de pantalla."
    if img.width() > ANCHO_MAX:
        img = img.scaledToWidth(ANCHO_MAX, Qt.SmoothTransformation)
    jpg = png[:-4] + ".jpg"
    img.save(jpg, "JPG", 80)
    _borrar(png)
    return jpg, ""


def huella(ruta):
    img = QImage(ruta).scaled(48, 27, Qt.IgnoreAspectRatio, Qt.FastTransformation)
    return [qGray(img.pixel(x, y)) for y in range(27) for x in range(48)]


def diferencia(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / max(len(a), 1)


def mirar(texto, decir):
    # Una sola mirada, pedida por el usuario (boton "Mirar")
    with _lock:
        decir("Mirando tu pantalla...")
        ruta, error = capturar()
        if not ruta:
            decir(error)
            return
        try:
            pedido = PROMPT_MIRAR
            if texto:
                pedido = "Te adjunto una captura de mi pantalla actual. " + texto
            r = motor.ejecutar(pedido, [ruta], "")
            respuesta = limpiar(r.stdout) or limpiar(r.stderr)[-300:] or "No pude analizar la captura."
            decir(respuesta)
        except Exception as e:
            decir("No pude analizar tu pantalla: " + str(e))
        finally:
            _borrar(ruta)


def _revisar():
    if not _lock.acquire(blocking=False):
        return
    ruta = None
    try:
        ruta, error = capturar()
        if not ruta:
            print("[vigia] " + error, flush=True)
            return
        h = huella(ruta)
        anterior = _estado["huella"]
        if anterior is not None and diferencia(h, anterior) < UMBRAL:
            return
        if time.time() - _estado["ultimo_consejo"] < ENTRE_CONSEJOS:
            return
        _estado["huella"] = h
        r = motor.ejecutar(PROMPT_VIGIA, [ruta], "")
        if r.returncode != 0:
            print("[vigia] el motor no pudo analizar la pantalla", flush=True)
            return
        texto = limpiar(r.stdout)
        if not texto or "SILENCIO" in texto.upper():
            print("[vigia] nada que decir", flush=True)
            return
        _estado["ultimo_consejo"] = time.time()
        if _estado["decir"]:
            _estado["decir"](texto)
    finally:
        _borrar(ruta)
        _lock.release()


def _bucle(gen):
    espera = PRIMERA_ESPERA
    while _estado["activo"] and _estado["gen"] == gen:
        for _ in range(int(espera)):
            if not _estado["activo"] or _estado["gen"] != gen:
                return
            time.sleep(1)
        espera = INTERVALO
        if _estado["activo"] and _estado["gen"] == gen:
            try:
                _revisar()
            except Exception as e:
                print("[vigia] error: " + str(e), flush=True)


def alternar(decir):
    # Activa o desactiva el vigia. Devuelve True si quedo activo.
    if _estado["activo"]:
        _estado["activo"] = False
        _estado["gen"] += 1
        return False
    _estado.update(activo=True, huella=None, decir=decir, gen=_estado["gen"] + 1)
    threading.Thread(target=_bucle, args=(_estado["gen"],), daemon=True).start()
    return True


def detener():
    _estado["activo"] = False
    _estado["gen"] += 1
    try:
        shutil.rmtree(CARPETA, ignore_errors=True)
    except Exception:
        pass
