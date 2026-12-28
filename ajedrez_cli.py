import io
import os
import plataforma
import re
import shutil
import sys

import chess
import chess.engine
import chess.pgn

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ajedrez

TIEMPO = 5.0            # segundos para analizar la posicion principal
LINEAS = 3              # mejores lineas que se muestran
TIEMPO_REVISION = 0.15  # segundos por jugada al revisar una partida
MAX_PLIES = 120         # maximo de jugadas (medias jugadas) a revisar
UMBRAL_ERROR = 150      # centipeones perdidos para marcar un error
UMBRAL_GRAVE = 300
FLECHAS = []  # mejores jugadas del ultimo analisis (para dibujar el tablero)
HILOS = 8
HASH_MB = 1024
PALABRAS_REVISION = re.compile(
    r"partida|revis|errores|error|analiza mi|analisis de mi|an[aá]lisis de mi", re.I
)


def ruta_motor():
    env = os.environ.get("STOCKFISH")
    if env and os.path.exists(env):
        return env
    for c in (
        shutil.which("stockfish"),
        "/usr/bin/stockfish",
        "/usr/games/stockfish",
        os.path.expanduser("~/.local/bin/stockfish"),
    ):
        if c and os.path.exists(c):
            return c
    return None


def cp(score):
    # centipeones desde el punto de vista de las blancas (mate = +-10000)
    return score.white().score(mate_score=10000)


def ev(v):
    if abs(v) >= 9000:
        return "mate"
    return "%+.2f" % (v / 100.0)


def formato(score):
    p = score.white()
    if p.is_mate():
        n = p.mate()
        return "mate en %d a favor de %s" % (abs(n), "blancas" if n > 0 else "negras")
    v = p.score() / 100.0
    if abs(v) < 0.25:
        ver = "posición igualada"
    elif abs(v) < 0.75:
        ver = "ligera ventaja de " + ("blancas" if v > 0 else "negras")
    elif abs(v) < 2:
        ver = "ventaja clara de " + ("blancas" if v > 0 else "negras")
    else:
        ver = "ventaja decisiva de " + ("blancas" if v > 0 else "negras")
    return "%+.2f, %s" % (v, ver)


def num_jugada(i, san):
    return ("%d. %s" % (i // 2 + 1, san)) if i % 2 == 0 else ("%d... %s" % (i // 2 + 1, san))


def analizar(engine, board):
    lineas = []
    if board.is_game_over():
        res = board.outcome()
        if board.is_checkmate():
            lineas.append("La posición es jaque mate.")
        else:
            lineas.append("La partida terminó en tablas o sin jugadas legales (%s)." % (res.termination.name if res else "fin"))
        return lineas
    info = engine.analyse(board, chess.engine.Limit(time=TIEMPO), multipv=LINEAS)
    FLECHAS[:] = [inf["pv"][0] for inf in info if inf.get("pv")]
    prof = info[0].get("depth")
    lineas.append("Evaluación (desde blancas): %s%s" % (formato(info[0]["score"]), (" | profundidad %s" % prof) if prof else ""))
    lineas.append("Mejores líneas:")
    for i, inf in enumerate(info, 1):
        pv = inf.get("pv") or []
        if not pv:
            continue
        try:
            lineas.append("%d) %s [%s]: %s" % (i, board.san(pv[0]), formato(inf["score"]), board.variation_san(pv[:8])))
        except Exception:
            lineas.append("%d) %s" % (i, pv[0].uci()))
    return lineas


def revisar(engine, game):
    nodos = list(game.mainline())[:MAX_PLIES]
    if len(nodos) < 4:
        return []
    b = game.board()
    posiciones = [b.copy()]
    for n in nodos:
        b.push(n.move)
        posiciones.append(b.copy())
    evals, mejores = [], []
    for pos in posiciones:
        if pos.is_checkmate():
            evals.append(-10000 if pos.turn == chess.WHITE else 10000)
            mejores.append(None)
        elif pos.is_game_over():
            evals.append(0)
            mejores.append(None)
        else:
            inf = engine.analyse(pos, chess.engine.Limit(time=TIEMPO_REVISION))
            evals.append(cp(inf["score"]))
            pv = inf.get("pv") or []
            mejores.append(pv[0] if pv else None)
    errores = []
    for i, nodo in enumerate(nodos):
        blancas = posiciones[i].turn == chess.WHITE
        perdida = (evals[i] - evals[i + 1]) if blancas else (evals[i + 1] - evals[i])
        if perdida >= UMBRAL_ERROR:
            mejor = mejores[i]
            alt = None
            if mejor is not None and mejor != nodo.move:
                alt = posiciones[i].san(mejor)
            tipo = "error grave" if perdida >= UMBRAL_GRAVE else "error"
            errores.append((i, perdida, posiciones[i].san(nodo.move), blancas, evals[i], evals[i + 1], tipo, alt))
    out = ["Revisión de la partida (%d jugadas revisadas):" % len(nodos)]
    if not errores:
        out.append("No encontré errores grandes (más de 1,5 peones de pérdida).")
        return out
    errores.sort(key=lambda e: -e[1])
    top = sorted(errores[:8], key=lambda e: e[0])
    for i, perdida, san, blancas, antes, despues, tipo, alt in top:
        txt = "- %s (%s): %s; la evaluación pasó de %s a %s" % (
            num_jugada(i, san), "blancas" if blancas else "negras", tipo, ev(antes), ev(despues)
        )
        if alt:
            txt += ". Mejor era " + alt
        out.append(txt)
    if len(errores) > 8:
        out.append("(Hay %d jugadas dudosas en total; muestro las 8 más costosas.)" % len(errores))
    return out


def dibujar(board):
    # Tablero con flechas: verde = mejor jugada, azul y gris = alternativas
    try:
        import chess.svg

        colores = ["green", "#1565c0", "#888888"]
        flechas = [
            chess.svg.Arrow(mv.from_square, mv.to_square, color=colores[i])
            for i, mv in enumerate(FLECHAS[:3])
        ]
        ultimo = board.peek() if board.move_stack else None
        svg = chess.svg.board(
            board, arrows=flechas, lastmove=ultimo, orientation=board.turn, size=560
        )
        ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tablero.svg")
        tmp = ruta + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(svg)
        plataforma.reemplazar_atomico(tmp, ruta)
        print("TABLERO:" + ruta, file=sys.stderr)
    except Exception as e:
        print("No pude dibujar el tablero: " + str(e), file=sys.stderr)


def main():
    texto = sys.stdin.read()
    ext = ajedrez.extraer(texto)
    if ext is None:
        return 0
    tipo, dato = ext
    ruta = ruta_motor()
    if not ruta:
        print("No encontre Stockfish", file=sys.stderr)
        return 1
    game = None
    try:
        if tipo == "fen":
            board = chess.Board(dato)
        else:
            game = chess.pgn.read_game(io.StringIO(dato))
            if game is None or not list(game.mainline_moves()):
                print("No pude leer las jugadas", file=sys.stderr)
                return 1
            board = game.end().board()
    except Exception as e:
        print("Posicion o partida no valida: " + str(e), file=sys.stderr)
        return 1

    engine = chess.engine.SimpleEngine.popen_uci(ruta)
    try:
        try:
            engine.configure({"Threads": HILOS, "Hash": HASH_MB})
        except Exception:
            pass
        salida = [
            "[ANÁLISIS DE STOCKFISH: datos verificados por el motor. Úsalos como fuente de verdad: "
            "explica con tus palabras las ideas, planes y tácticas, pero no inventes variantes "
            "ni evaluaciones distintas a estas.]",
            "Posición analizada (FEN): " + board.fen(),
            "Turno: " + ("blancas" if board.turn == chess.WHITE else "negras") + (" (en jaque)" if board.is_check() else ""),
        ]
        salida += analizar(engine, board)
        dibujar(board)
        if game is not None and PALABRAS_REVISION.search(texto):
            salida += revisar(engine, game)
        salida.append("[FIN DEL ANÁLISIS DE STOCKFISH]")
        print("\n".join(salida))
    finally:
        try:
            engine.quit()
        except Exception:
            pass
    return 0


sys.exit(main())
