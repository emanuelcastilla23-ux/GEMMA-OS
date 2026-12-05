import os
import re
import subprocess_compat as subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
PY = os.path.join(BASE, "venv", "bin", "python")
CLI = os.path.join(BASE, "ajedrez_cli.py")
TIEMPO_MAX = 90

FEN_RE = re.compile(
    r"(?<![\w/])([rnbqkpRNBQKP1-8]{1,8}(?:/[rnbqkpRNBQKP1-8]{1,8}){7})"
    r"\s+([wb])\s+([KQkq]{1,4}|-)\s+(-|[a-h][36])(?:\s+(\d+)\s+(\d+))?"
)
MOV_RE = re.compile(
    r"\b\d{1,3}\.{1,3}\s*"
    r"(?:O-O(?:-O)?|0-0(?:-0)?|[KQRBNCATD]?[a-h]?[1-8]?x?[a-h][1-8](?:=[QRBNDTAC])?)[+#]?"
)
_MAPA = {"C": "N", "A": "B", "T": "R", "D": "Q", "R": "K"}
_ES = re.compile(r"(?<![A-Za-z])[CATD][a-h]?[1-8]?x?[a-h][1-8]")
_EN = re.compile(r"(?<![A-Za-z])[BNQ][a-h]?[1-8]?x?[a-h][1-8]")


def es_a_en(texto):
    # Pasa la notacion en espanol (C, A, T, D, R) a la inglesa (N, B, R, Q, K)
    texto = texto.replace("0-0-0", "O-O-O").replace("0-0", "O-O")
    if not _ES.search(texto) or _EN.search(texto):
        return texto
    texto = re.sub(
        r"(?<![A-Za-z])([CATDR])(?=[a-h1-8x])", lambda m: _MAPA[m.group(1)], texto
    )
    return re.sub(r"=([CATD])", lambda m: "=" + _MAPA[m.group(1)], texto)


def extraer(texto):
    # Devuelve ("fen", fen) o ("pgn", jugadas) o None
    m = FEN_RE.search(texto)
    if m:
        partes = [m.group(1), m.group(2), m.group(3), m.group(4), m.group(5) or "0", m.group(6) or "1"]
        return ("fen", " ".join(partes))
    jugadas = list(MOV_RE.finditer(texto))
    if len(jugadas) >= 2:
        inicio = jugadas[0].start()
        cab = texto.find("[Event")
        if 0 <= cab < inicio:
            inicio = cab
        return ("pgn", es_a_en(texto[inicio:]))
    return None


VISOR = os.path.join(BASE, "ver_tablero.py")


def _abrir_tablero(err):
    # Lanza el visor: si ya hay uno abierto, el nuevo sale solo y el abierto recarga el dibujo
    try:
        m = re.search(r"TABLERO:(\S+)", err or "")
        if not m or not os.path.exists(VISOR):
            return
        subprocess.Popen(
            [sys.executable, VISOR, m.group(1)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception as e:
        print("[ajedrez] no pude abrir el tablero: " + str(e), flush=True)


def contexto(texto):
    # Texto con el analisis de Stockfish para anteponer al mensaje ("" si no aplica)
    try:
        if extraer(texto) is None:
            return ""
        if not (os.path.exists(PY) and os.path.exists(CLI)):
            return ""
        r = subprocess.run(
            [PY, CLI],
            input=texto,
            capture_output=True,
            text=True,
            timeout=TIEMPO_MAX,
        )
        if r.returncode == 0 and r.stdout.strip():
            print("[ajedrez] analisis de Stockfish incluido", flush=True)
            _abrir_tablero(r.stderr)
            return r.stdout.strip() + "\n\n"
        print("[ajedrez] sin analisis: " + (r.stderr or "").strip()[-300:], flush=True)
    except Exception as e:
        print("[ajedrez] error: " + str(e), flush=True)
    return ""
