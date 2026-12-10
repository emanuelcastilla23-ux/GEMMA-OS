import glob
import os
import re
import time
import zipfile

import plataforma

CARPETA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "transcripciones")
ARCHIVO = plataforma.ruta_estado(".estado_escucha_activa")
MAX_NORMAL = 8000      # caracteres de lo ultimo que se oyo (escucha en curso)
MAX_TODO = 40000       # cuando pides un resumen de todo (escucha en curso)
MAX_SESION = 15000     # escucha ya terminada, pregunta normal
MAX_ANALISIS = 60000   # escucha ya terminada, analisis o resumen completo
VENTANA_SESION = 6 * 3600   # la ultima escucha sigue disponible 6 horas despues de terminar
_PIDE_TODO = re.compile(
    r"resum|desde el (inicio|principio|comienzo)|todo lo que (se )?(ha |han )?(dicho|hablado|dijeron)"
    r"|toda la (llamada|charla|conversaci|reuni|clase)",
    re.I,
)
_PIDE_ANALISIS = re.compile(r"debate|falaci|argument|an[aá]lisis|analiza|resum|conclusi|evalu|qui[eé]n (gan|argument)", re.I)
_PIDE_SESION = re.compile(
    r"debate|transcrip|escuchamos|escuchaste|escuch[eé]\b|lo que (se )?(dijo|dijeron|hablamos|hablaron)"
    r"|(la|esa|esta|aquella|[uú]ltima) (llamada|charla|conversaci[oó]n|reuni[oó]n|clase|grabaci[oó]n|discusi[oó]n|"
    r"entrevista|escucha|sesi[oó]n)|el audio|falacias? (del|de la|en el|en la)",
    re.I,
)
_NOMBRE = re.compile(r"transcripcion_(\d{8})_(\d{6})\.(txt|docx)$")
_estado = {"on": None}


def activa():
    # Por defecto esta encendida; se recuerda lo que elijas
    if _estado["on"] is None:
        try:
            with open(ARCHIVO, encoding="utf-8") as f:
                _estado["on"] = f.read().strip() != "off"
        except Exception:
            _estado["on"] = True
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
    return "if (window.activaEstado) window.activaEstado(" + ("true" if activa() else "false") + ");"


def marcar(escucha):
    # Se llama al iniciar la escucha: guarda la hora para encontrar su archivo
    escucha["inicio"] = time.time()


def mensaje_inicio():
    if activa():
        return (
            "Te escucho. Escucha activa: si me escribes mientras escucho, respondo según lo que oigo. "
            "Pulsa de nuevo el microfono para parar y guardar la transcripcion."
        )
    return "Te escucho. Pulsa de nuevo el microfono para parar."


# Boton "Activa" (debajo de "Mirar")
JS_ACTIVA = r"""
(function () {
  const css = document.createElement("style");
  css.textContent =
    "#activa{position:fixed;top:84px;left:8px;height:30px;padding:0 12px;border:0;" +
    "border-radius:15px;outline:0;cursor:pointer;font:600 12px Segoe UI,Arial,sans-serif;" +
    "background:rgba(255,255,255,.95);color:#2a2540;box-shadow:0 4px 14px rgba(0,0,0,.25)}" +
    "#activa.on{background:#2f7fe0;color:#fff}";
  document.head.appendChild(css);
  const b = document.createElement("button");
  b.id = "activa";
  b.textContent = "👂 Activa: ON";
  b.title = "Escucha activa: al escribirme mientras escucho, uso lo que oigo para responder";
  b.addEventListener("click", function () {
    console.log("__ACTIVA__");
    const e = document.getElementById("entrada");
    if (e) e.focus();
  });
  document.body.appendChild(b);
  window.activaEstado = function (on) {
    b.textContent = on ? "👂 Activa: ON" : "👂 Activa: off";
    b.classList.toggle("on", on);
  };
})();
"""


def _ts(ruta):
    m = _NOMBRE.search(ruta)
    if not m:
        return None
    try:
        return time.mktime(time.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S"))
    except Exception:
        return None


def _archivo_en_vivo(inicio):
    mejor, mejor_ts = None, 0
    for ruta in glob.glob(os.path.join(CARPETA, "transcripcion_*.txt")):
        ts = _ts(ruta)
        if ts is not None and ts >= inicio - 15 and ts > mejor_ts:
            mejor, mejor_ts = ruta, ts
    return mejor


def _ultima_sesion():
    # La transcripcion mas reciente (.docx o .txt) dentro de la ventana de tiempo
    mejor, mejor_t = None, 0
    for ruta in glob.glob(os.path.join(CARPETA, "transcripcion_*.*")):
        if _ts(ruta) is None:
            continue
        try:
            t = os.path.getmtime(ruta)
        except OSError:
            continue
        if time.time() - t <= VENTANA_SESION and t > mejor_t:
            mejor, mejor_t = ruta, t
    return mejor, mejor_t


def _lineas_docx(ruta):
    with zipfile.ZipFile(ruta) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<[^>]+>", "", xml)
    xml = xml.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
    return [l.strip() for l in xml.split("\n") if l.strip()]


def _leer_lineas(ruta):
    if ruta.lower().endswith(".docx"):
        return _lineas_docx(ruta)
    with open(ruta, encoding="utf-8", errors="ignore") as f:
        return [l.rstrip("\n") for l in f if l.strip()]


def _recortar(lineas, limite):
    # Si es muy larga: se conserva el principio (40 %) y el final (60 %)
    total = sum(len(l) + 1 for l in lineas)
    if total <= limite:
        return lineas, False
    cabeza, cola, usado = [], [], 0
    for l in lineas:
        if usado + len(l) > limite * 0.4:
            break
        cabeza.append(l)
        usado += len(l) + 1
    usado = 0
    for l in reversed(lineas[len(cabeza):]):
        if usado + len(l) > limite * 0.6:
            break
        cola.append(l)
        usado += len(l) + 1
    cola.reverse()
    return cabeza + ["[... se omiten líneas intermedias por el tamaño ...]"] + cola, True


REGLAS = (
    "Base tu respuesta ÚNICAMENTE en esta transcripción: no agregues información de fuera, no atribuyas frases que "
    "no aparecen y, si algo no consta, dilo. Si un pasaje es confuso o parece un error de reconocimiento de voz, "
    "márcalo como poco claro en vez de interpretarlo con seguridad."
)


def contexto(escucha, texto):
    # Texto para anteponer al mensaje: lo que se oyo ("" si no aplica)
    try:
        if not activa():
            return ""
        p = escucha.get("p")
        en_curso = p is not None and p.poll() is None
        if en_curso:
            return _contexto_en_curso(escucha, texto)
        if not _PIDE_SESION.search(texto or ""):
            return ""
        ruta, t = _ultima_sesion()
        if not ruta:
            return ""
        lineas = _leer_lineas(ruta)
        if not lineas:
            return ""
        limite = MAX_ANALISIS if _PIDE_ANALISIS.search(texto or "") else MAX_SESION
        lineas, recortada = _recortar(lineas, limite)
        hace = max(1, int((time.time() - t) / 60))
        intro = (
            "[ÚLTIMA ESCUCHA TERMINADA HACE %d MIN: transcripción de lo que el usuario y tú escucharon (cada línea "
            "empieza con la hora; \"Yo:\" es el usuario y \"Sistema:\" el audio del computador). %s]\n" % (hace, REGLAS)
        )
        print("[escucha activa] ultima sesion: %d líneas (%s)" % (len(lineas), os.path.basename(ruta)), flush=True)
        return intro + "Transcripción:\n" + "\n".join(lineas) + "\n[FIN DE LA TRANSCRIPCIÓN]\n\n"
    except Exception as e:
        print("[escucha activa] error: " + str(e), flush=True)
        return ""


def _contexto_en_curso(escucha, texto):
    archivo = _archivo_en_vivo(escucha.get("inicio", 0))
    lineas = []
    if archivo:
        lineas = _leer_lineas(archivo)
    intro = (
        "[ESCUCHA ACTIVA: estás escuchando junto con el usuario. Abajo está la transcripción en vivo de lo "
        "que se ha oído (cada línea empieza con la hora; \"Yo:\" es el usuario y \"Sistema:\" es el audio del "
        "computador, por ejemplo otras personas en una llamada o un video). Puede faltar lo dicho en los "
        "últimos segundos. Si el mensaje del usuario trata de lo que se escucha, respóndelo con base en esta "
        "transcripción; si no tiene relación, ignórala. %s]\n" % REGLAS
    )
    if not lineas:
        return ""
    limite = MAX_TODO if _PIDE_TODO.search(texto or "") else MAX_NORMAL
    elegidas, total = [], 0
    for linea in reversed(lineas):
        if total + len(linea) > limite and elegidas:
            break
        elegidas.append(linea)
        total += len(linea) + 1
    elegidas.reverse()
    nota = ""
    if len(elegidas) < len(lineas):
        nota = "(Solo se muestran las últimas %d de %d líneas; si el usuario pide un resumen de todo, se incluye más.)\n" % (
            len(elegidas), len(lineas))
    print("[escucha activa] %d líneas incluidas" % len(elegidas), flush=True)
    return intro + nota + "Transcripción en vivo:\n" + "\n".join(elegidas) + "\n[FIN DE LA ESCUCHA ACTIVA]\n\n"
