"""Observador de partidas de Lichess (ver instalar_vigia_ajedrez.py)."""
from plataforma import bloquear, desbloquear, python_app, ruta_estado
import json
import os
import re
import subprocess_compat as subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
MODO_ARCHIVO = ruta_estado(".estado_motor")
CONFIG = os.path.join(BASE, "ajedrez_config.json")
CLI = os.path.join(BASE, "ajedrez_cli.py")
VISOR = os.path.join(BASE, "ver_tablero.py")
TEXTO = os.path.join(BASE, "tablero.txt")
URL = os.environ.get("LICHESS_URL", "https://lichess.org")
PY_SISTEMA = os.environ.get("AVATAR_PY_SISTEMA") or python_app()
PAUSA = 3
PAUSA_LIMITE = 65
PIEZAS_ES = {"K": "R", "Q": "D", "R": "T", "B": "A", "N": "C"}
SAN = re.compile(
    r"(?<![A-Za-z0-9])([KQRBN])([a-h]?[1-8]?x?[a-h][1-8])(=[QRBN])?(?![A-Za-z0-9])"
)


def log(msg):
    print(time.strftime("%H:%M:%S") + " " + msg, flush=True)


def san_es(texto):
    def cambia(m):
        prom = ("=" + PIEZAS_ES[m.group(3)[1]]) if m.group(3) else ""
        return PIEZAS_ES[m.group(1)] + m.group(2) + prom

    return SAN.sub(cambia, texto)


def modo_stockfish():
    try:
        with open(MODO_ARCHIVO, encoding="utf-8") as f:
            return f.read().strip() == "stockfish"
    except OSError:
        return False


def padre_vivo(padre):
    if not padre:
        return True
    try:
        os.kill(padre, 0)
        return True
    except OSError:
        return False


def leer_usuario():
    try:
        with open(CONFIG, encoding="utf-8") as f:
            return str(json.load(f).get("lichess", "")).strip()
    except Exception:
        return ""


def escribir_texto(texto):
    tmp = TEXTO + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(texto)
    os.replace(tmp, TEXTO)


def consultar(usuario):
    # Devuelve (estado, datos): ok / nada / limite / error
    ruta = "/api/user/" + urllib.parse.quote(usuario) + "/current-game?clocks=false&evals=false&opening=false"
    req = urllib.request.Request(
        URL + ruta, headers={"Accept": "application/json", "User-Agent": "avatar-ajedrez"}
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return "ok", json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return "nada", None
        if e.code == 429:
            return "limite", None
        return "error", "HTTP " + str(e.code)
    except Exception as e:
        return "error", str(e)


def permitida(g):
    # Solo partidas NO clasificatorias (si el dato falta, se trata como clasificatoria)
    return g.get("rated") is False


def color_usuario(g, usuario):
    u = usuario.lower()
    for color in ("white", "black"):
        us = ((g.get("players") or {}).get(color) or {}).get("user") or {}
        if u in (str(us.get("name", "")).lower(), str(us.get("id", "")).lower()):
            return color == "white"
    return None


def posicion(g):
    import chess

    inicio = g.get("initialFen")
    tablero = chess.Board(inicio) if inicio and inicio != "startpos" else chess.Board()
    for san in (g.get("moves") or "").split():
        tablero.push_san(san)
    return tablero


def analizar(fen):
    r = subprocess.run(
        [sys.executable, CLI], input=fen, capture_output=True, text=True, timeout=120
    )
    return r.returncode, r.stdout, r.stderr


def resumen(salida):
    m = re.search(r"^1\) (\S+) \[(.*?)\]", salida, re.M)
    if not m:
        return ""
    return "Recomendada: %s (%s)" % (san_es(m.group(1)), m.group(2).split(",")[0])


def abrir_visor(err):
    m = re.search(r"TABLERO:(\S+)", err or "")
    if not m or not os.path.exists(VISOR):
        return
    subprocess.Popen(
        [PY_SISTEMA, VISOR, m.group(1)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def paso(g, usuario, ultimo):
    # Procesa la partida en curso y devuelve la nueva marca de "ya analizado"
    if g.get("variant", "standard") != "standard":
        if ultimo != "variante":
            log("Variante no soportada: " + str(g.get("variant")))
        return "variante"
    if g.get("status") not in (None, "started", "created"):
        return ultimo
    if not permitida(g):
        if ultimo != "clasificatoria":
            log("Partida clasificatoria: no la analizo.")
            escribir_texto("Partida clasificatoria: no se analiza.")
        return "clasificatoria"
    blancas = color_usuario(g, usuario)
    if blancas is None:
        if ultimo != "color":
            log("No pude saber tu color en esta partida (usuario: " + usuario + ")")
        return "color"
    tablero = posicion(g)
    clave = (g.get("id"), len(tablero.move_stack))
    if clave == ultimo:
        return ultimo
    if tablero.turn != blancas:
        escribir_texto("Turno del rival...")
        return clave
    codigo, salida, err = analizar(tablero.fen())
    if codigo != 0:
        log("Stockfish fallo: " + (err or "")[-300:])
        return ultimo
    escribir_texto(resumen(salida) or "Sin recomendacion")
    abrir_visor(err)
    log("Analizada la jugada " + str(len(tablero.move_stack) + 1))
    return clave


def main():
    padre = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 0
    candado = open(os.path.join(BASE, ".vigia_ajedrez.lock"), "w", encoding="utf-8")
    try:
        bloquear(candado, True)
    except OSError:
        return
    log("Vigia de ajedrez iniciado.")
    ultimo = None
    avisado = False
    while padre_vivo(padre):
        if not modo_stockfish():
            ultimo = None
            time.sleep(2)
            continue
        usuario = leer_usuario()
        if not usuario:
            if not avisado:
                log("Falta tu usuario de Lichess en ajedrez_config.json")
                avisado = True
            time.sleep(10)
            continue
        espera = PAUSA
        try:
            estado, g = consultar(usuario)
            if estado == "ok":
                ultimo = paso(g, usuario, ultimo)
            elif estado == "nada":
                if ultimo is not None:
                    escribir_texto("Sin partida en curso.")
                ultimo = None
            elif estado == "limite":
                log("Lichess pide esperar; pauso un minuto.")
                espera = PAUSA_LIMITE
            else:
                log("Error consultando Lichess: " + str(g))
                espera = 10
        except Exception as e:
            log("Error: " + str(e))
            espera = 10
        time.sleep(espera)


if __name__ == "__main__":
    main()
