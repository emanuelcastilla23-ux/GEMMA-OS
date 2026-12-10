import plataforma
from plataforma import bloquear, desbloquear
import os
import subprocess_compat as subprocess
import sys

ruta = sys.argv[1]
# Solo una ventana de tablero a la vez: si ya hay una abierta, esta sale al instante
# (la abierta se recarga sola). El candado se libera cuando el proceso termina.
candado = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".tablero.lock"), "w", encoding="utf-8")
try:
    bloquear(candado, True)
except OSError:
    sys.exit(0)
try:
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtSvgWidgets import QSvgWidget
    from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget
except ImportError:
    # Sin el modulo de SVG de Qt: se abre con el visor de imagenes del sistema
    plataforma.abrir(ruta)
    sys.exit(0)

ruta_txt = os.path.join(os.path.dirname(os.path.abspath(ruta)), "tablero.txt")
app = QApplication(sys.argv)
ventana = QWidget()
ventana.setWindowTitle("Tablero - Stockfish")
ventana.setWindowFlag(Qt.WindowStaysOnTopHint, True)
ventana.resize(380, 430)
capa = QVBoxLayout(ventana)
capa.setContentsMargins(4, 4, 4, 4)
dibujo = QSvgWidget()
try:
    dibujo.renderer().setAspectRatioMode(Qt.KeepAspectRatio)
except Exception:
    pass
capa.addWidget(dibujo, 1)
texto = QLabel("")
texto.setAlignment(Qt.AlignCenter)
texto.setStyleSheet("font-weight: bold; font-size: 15px; padding: 4px;")
capa.addWidget(texto)
visto = {"svg": 0.0, "txt": 0.0}


def mtime(p):
    try:
        return os.path.getmtime(p)
    except OSError:
        return 0.0


def recargar():
    s, t = mtime(ruta), mtime(ruta_txt)
    if s == visto["svg"] and t == visto["txt"]:
        return
    if s != visto["svg"]:
        dibujo.load(ruta)
    visto["svg"], visto["txt"] = s, t
    # El texto solo vale si es igual o mas reciente que el dibujo
    if t and t >= s - 2:
        try:
            with open(ruta_txt, encoding="utf-8") as f:
                texto.setText(f.read().strip())
        except OSError:
            texto.setText("")
    else:
        texto.setText("")


recargar()
ventana.show()
temporizador = QTimer()
temporizador.timeout.connect(recargar)
temporizador.start(500)
sys.exit(app.exec())
