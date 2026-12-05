import json
import os
import shutil
import subprocess_compat as subprocess
import tempfile
import threading
import time

from PySide6.QtCore import QObject, QRect, Qt, Signal, Slot
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

CARPETA = os.path.join(tempfile.gettempdir(), "avatar_mira")
ANCHO_MAX = 1600  # las capturas se reducen a este ancho antes de enviarlas
OCULTAR_AVATAR = True   # el avatar se hace invisible un instante mientras se toma la captura
ESPERA_OCULTAR = 0.45   # segundos que se espera a que desaparezca antes de capturar

# modo: "off" | "pantalla" | "area".  rect = (ancho_img, alto_img, x, y, w, h) en pixeles
estado = {"modo": "off", "rect": None}
_lock = threading.Lock()


# ------------------------------------------------------------------ ocultar el avatar
# La ventana del avatar es transparente, asi que basta con esconder su contenido para que
# no salga en la captura (sin moverla ni cerrarla).
_vista = {"view": None}
_ocultos = {"n": 0}
_cont = threading.Lock()


class _Ocultador(QObject):
    cambiar = Signal(bool)  # True = esconder, False = mostrar

    @Slot(bool)
    def aplicar(self, esconder):
        v = _vista["view"]
        if v is not None:
            v.page().runJavaScript(
                "document.documentElement.style.visibility='%s';" % ("hidden" if esconder else "visible"))


_ocultador = _Ocultador()
_ocultador.cambiar.connect(_ocultador.aplicar)  # asi tambien se puede pedir desde otros hilos


def registrar_ventana(view):
    _vista["view"] = view


class _sin_avatar:
    # with _sin_avatar(): ...captura...   (el avatar desaparece solo durante el bloque)
    def __enter__(self):
        if _vista["view"] is None or not OCULTAR_AVATAR:
            return self
        with _cont:
            _ocultos["n"] += 1
            primero = _ocultos["n"] == 1
        if primero:
            _ocultador.cambiar.emit(True)
            time.sleep(ESPERA_OCULTAR)
        return self

    def __exit__(self, *_a):
        if _vista["view"] is None or not OCULTAR_AVATAR:
            return False
        with _cont:
            _ocultos["n"] -= 1
            ultimo = _ocultos["n"] == 0
        if ultimo:
            _ocultador.cambiar.emit(False)
        return False


# ------------------------------------------------------------------ captura
def _borrar(ruta):
    try:
        if ruta and os.path.exists(ruta):
            os.remove(ruta)
    except Exception:
        pass


def _capturar_png(opcion):
    # Usa Spectacle en modo silencioso. Devuelve (ruta_png, error).
    exe = shutil.which("spectacle")
    if not exe:
        return None, "No encuentro Spectacle."
    os.makedirs(CARPETA, exist_ok=True)
    png = os.path.join(CARPETA, "captura_%d.png" % int(time.time() * 1000))
    try:
        subprocess.run(
            [exe, "-b", "-n", opcion, "-o", png],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30,
        )
    except Exception as e:
        return None, "No pude capturar la pantalla: " + str(e)
    # Spectacle devuelve el control antes de terminar de escribir: se espera a que el tamano se estabilice
    anterior = -1
    for _ in range(40):
        tam = os.path.getsize(png) if os.path.exists(png) else 0
        if tam > 0 and tam == anterior:
            break
        anterior = tam
        time.sleep(0.25)
    if not os.path.exists(png) or os.path.getsize(png) == 0:
        return None, "Spectacle no pudo capturar la pantalla."
    return png, ""


def _guardar_reducida(img):
    if img.isNull():
        return None, "La captura quedó vacía."
    if img.width() > ANCHO_MAX:
        img = img.scaledToWidth(ANCHO_MAX, Qt.SmoothTransformation)
    os.makedirs(CARPETA, exist_ok=True)
    jpg = os.path.join(CARPETA, "vista_%d.jpg" % int(time.time() * 1000))
    img.save(jpg, "JPG", 80)
    return jpg, ""


def capturar_objetivo():
    # Captura lo que el usuario eligio mirar. Devuelve (ruta_jpg, error).
    with _lock:
        if estado["modo"] == "area" and estado["rect"]:
            with _sin_avatar():
                png, error = _capturar_png("-f")
            if not png:
                return None, error
            img = QImage(png)
            _borrar(png)
            if img.isNull():
                return None, "No pude leer la captura."
            W, H, x, y, w, h = estado["rect"]
            if (img.width(), img.height()) != (W, H):
                return None, "Cambió la disposición de las pantallas; vuelve a elegir el área."
            return _guardar_reducida(img.copy(x, y, w, h))
        with _sin_avatar():
            png, error = _capturar_png("-m")
        if not png:
            return None, error
        img = QImage(png)
        _borrar(png)
        return _guardar_reducida(img)


# ------------------------------------------------------------------ estado
def fijar_pantalla():
    estado.update(modo="pantalla", rect=None)


def apagar():
    estado.update(modo="off", rect=None)


def etiqueta():
    return {"off": "off", "pantalla": "pantalla", "area": "área"}[estado["modo"]]


def js_estado():
    return "if (window.miraEstado) window.miraEstado(%s, %s);" % (
        json.dumps(etiqueta()), "true" if estado["modo"] != "off" else "false")


# Boton "Mira" (debajo de "Voz")
JS_MIRA = r"""
(function () {
  const css = document.createElement("style");
  css.textContent =
    "#miraact{position:fixed;top:90px;right:8px;height:30px;padding:0 12px;border:0;" +
    "border-radius:15px;outline:0;cursor:pointer;font:600 12px Segoe UI,Arial,sans-serif;" +
    "background:rgba(255,255,255,.95);color:#2a2540;box-shadow:0 4px 14px rgba(0,0,0,.25)}" +
    "#miraact.on{background:#19a974;color:#fff}";
  document.head.appendChild(css);
  const b = document.createElement("button");
  b.id = "miraact";
  b.textContent = "🎯 Mira: off";
  b.title = "Elegir qué ve el asistente (pantalla o un área) para hablar sobre eso";
  b.addEventListener("click", function () {
    console.log("__MIRAACT__");
    const e = document.getElementById("entrada");
    if (e) e.focus();
  });
  document.body.appendChild(b);
  window.miraEstado = function (txt, on) {
    b.textContent = "🎯 Mira: " + txt;
    b.classList.toggle("on", on);
  };
})();
"""


# ------------------------------------------------------------------ para cada mensaje
def preparar(texto, rutas):
    # Devuelve (texto_previo, rutas_con_la_captura, ruta_temporal)
    rutas = list(rutas or [])
    if estado["modo"] == "off":
        return "", rutas, None
    ruta, error = capturar_objetivo()
    if not ruta:
        print("[mira] " + error, flush=True)
        return "[MIRA ACTIVA: no pude capturar la pantalla ahora (%s). Responde sin la imagen.]\n\n" % error, rutas, None
    donde = "el área que el usuario eligió" if estado["modo"] == "area" else "toda su pantalla"
    previo = (
        "[MIRA ACTIVA: junto a este mensaje va una captura reciente de lo que el usuario tiene a la vista (%s). "
        "Úsala como contexto para responder lo que pregunta. Si la pregunta no tiene relación con lo que se ve, "
        "ignora la imagen. No describas la imagen si no hace falta y no inventes lo que no se vea.]\n\n" % donde
    )
    print("[mira] captura adjunta (%s)" % estado["modo"], flush=True)
    return previo, rutas + [ruta], ruta


def borrar(ruta):
    _borrar(ruta)


def enganchar_vigia(vigia):
    # Los botones "Mirar" y "Vigia" tambien usan lo que elegiste mirar
    original = vigia.capturar

    def nueva():
        if estado["modo"] != "off":
            return capturar_objetivo()
        with _sin_avatar():
            return original()

    vigia.capturar = nueva


def detener():
    shutil.rmtree(CARPETA, ignore_errors=True)


# ------------------------------------------------------------------ elegir un area con el mouse
class _Selector(QWidget):
    def __init__(self, recorte, origen, al_terminar):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setCursor(Qt.CrossCursor)
        self.setMouseTracking(True)
        self.recorte = recorte      # QImage de la pantalla donde esta el avatar
        self.origen = origen        # (x, y) del recorte dentro de la captura completa
        self.pm = QPixmap.fromImage(recorte)
        self.al_terminar = al_terminar
        self.p0 = None
        self.p1 = None
        self.terminado = False

    def _rect(self):
        if self.p0 is None or self.p1 is None:
            return None
        return QRect(self.p0, self.p1).normalized()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.drawPixmap(self.rect(), self.pm)
        p.fillRect(self.rect(), QColor(0, 0, 0, 120))
        r = self._rect()
        if r is not None and r.width() > 1 and r.height() > 1:
            kx = self.pm.width() / max(self.width(), 1)
            ky = self.pm.height() / max(self.height(), 1)
            p.drawPixmap(r, self.pm, QRect(int(r.x() * kx), int(r.y() * ky), int(r.width() * kx), int(r.height() * ky)))
            p.setPen(QPen(QColor(25, 169, 116), 3))
            p.drawRect(r)
        p.setPen(QColor(255, 255, 255))
        p.drawText(20, 34, "Arrastra para elegir qué debo mirar  ·  Esc o clic derecho para cancelar")
        p.end()

    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            self._cerrar(None)
        elif e.button() == Qt.LeftButton:
            self.p0 = e.position().toPoint()
            self.p1 = self.p0
            self.update()

    def mouseMoveEvent(self, e):
        if self.p0 is not None:
            self.p1 = e.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton or self.p0 is None:
            return
        r = self._rect()
        if r is None or r.width() < 24 or r.height() < 24:
            self.p0 = self.p1 = None
            self.update()
            return
        kx = self.recorte.width() / max(self.width(), 1)
        ky = self.recorte.height() / max(self.height(), 1)
        self._cerrar((self.origen[0] + int(r.x() * kx), self.origen[1] + int(r.y() * ky),
                      int(r.width() * kx), int(r.height() * ky)))

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self._cerrar(None)

    def _cerrar(self, sel):
        if self.terminado:
            return
        self.terminado = True
        self.close()
        self.al_terminar(sel)


class _Puente(QObject):
    captura = Signal(str)

    @Slot(str)
    def mostrar(self, ruta):
        _mostrar_selector(ruta)


_puente = _Puente()
_puente.captura.connect(_puente.mostrar)  # se conecta una sola vez
_ctx = {}


def _mostrar_selector(ruta):
    view, pantalla, callback = _ctx["view"], _ctx["pantalla"], _ctx["callback"]
    _ocultador.aplicar(False)
    img = QImage(ruta) if ruta else QImage()
    _borrar(ruta)
    if img.isNull():
        callback(False, "No pude capturar la pantalla para elegir el área.")
        return
    # Parte de la captura completa que corresponde a la pantalla donde esta el avatar
    vg = None
    for s in QGuiApplication.screens():
        g = s.geometry()
        vg = g if vg is None else vg.united(g)
    k = img.width() / max(vg.width(), 1)
    g = pantalla.geometry()
    ox, oy = round((g.x() - vg.x()) * k), round((g.y() - vg.y()) * k)
    recorte = img.copy(ox, oy, round(g.width() * k), round(g.height() * k))

    def terminar(sel):
        if sel is None:
            callback(False, "Cancelado. No cambié lo que miro.")
            return
        x, y, w, h = sel
        estado.update(modo="area", rect=(img.width(), img.height(), x, y, w, h))
        callback(True, "Mira activa: solo veo el área que elegiste. Cada mensaje que me escribas (o me hables) "
                       "va con una captura de esa zona. Lo que se ve se envía al motor que uses (OpenAI o Google).")

    sel = _Selector(recorte, (ox, oy), terminar)
    _ctx["selector"] = sel  # evita que se destruya
    sel.setGeometry(g)
    sel.createWinId()
    if sel.windowHandle() is not None:
        sel.windowHandle().setScreen(pantalla)
    sel.showFullScreen()
    sel.activateWindow()
    sel.setFocus()


def elegir_area(view, callback):
    # Congela la pantalla donde esta el avatar y deja dibujar un rectangulo.
    # callback(ok, mensaje) se llama al terminar.
    _vista["view"] = view
    _ctx.update(view=view, pantalla=view.screen(), callback=callback)
    _ocultador.aplicar(True)  # el avatar no sale en la captura (y no cambia de lugar)

    def trabajo():
        time.sleep(0.5)
        png, _error = _capturar_png("-f")
        _puente.captura.emit(png or "")

    threading.Thread(target=trabajo, daemon=True).start()
