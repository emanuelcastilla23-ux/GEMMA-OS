import os
import subprocess_compat as subprocess
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
VENV_PY = os.path.join(BASE, "venv", "bin", "python")
SCRIPT = os.path.join(BASE, "transcribir.py")
CARPETA = os.path.join(HOME, "Documentos", "Asistente", "transcripciones")
EXT = {".mp3", ".m4a", ".ogg", ".oga", ".opus", ".wav", ".flac", ".aac", ".wma", ".amr"}
FIN = "[FIN DE LA TRANSCRIPCIÓN]"
MODELO = os.environ.get("AVATAR_WHISPER_MODELO", "small")


def es_audio(ruta):
    if not isinstance(ruta, (str, os.PathLike)):
        return False
    return os.path.splitext(str(ruta))[1].lower() in EXT


def _completa(ruta_txt):
    try:
        with open(ruta_txt, "rb") as f:
            f.seek(0, 2)
            n = f.tell()
            f.seek(max(0, n - 300))
            return FIN.encode("utf-8") in f.read()
    except OSError:
        return False


def transcribir(audio):
    # Devuelve (ruta_txt, error). Reutiliza la transcripcion si ya existe completa.
    nombre = os.path.splitext(os.path.basename(audio))[0]
    destino = os.path.join(CARPETA, nombre + ".txt")
    if os.path.exists(destino) and _completa(destino):
        return destino, ""
    if not os.path.exists(SCRIPT):
        return None, "falta transcribir.py en " + BASE
    py = VENV_PY if os.path.exists(VENV_PY) else sys.executable
    print("[avatar] transcribiendo audio: " + audio, file=sys.stderr, flush=True)
    try:
        r = subprocess.run([py, SCRIPT, audio, "--modelo", MODELO],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True)
    except Exception as e:
        return None, str(e)
    if r.returncode != 0 or not (os.path.exists(destino) and _completa(destino)):
        detalle = ((r.stderr or "") + (r.stdout or "")).strip()[-300:]
        return None, detalle or "error desconocido"
    print("[avatar] transcripcion lista: " + destino, file=sys.stderr, flush=True)
    return destino, ""


def preparar(texto, rutas):
    # Devuelve (texto, rutas) sin los audios y con el aviso de dónde está su transcripcion.
    if not rutas:
        return texto, rutas
    try:
        lista = list(rutas)
    except TypeError:
        return texto, rutas
    audios = [r for r in lista if es_audio(r)]
    if not audios:
        return texto, rutas
    restantes = [r for r in lista if not es_audio(r)]
    avisos = []
    for a in audios:
        ruta_txt, error = transcribir(str(a))
        nombre = os.path.basename(str(a))
        if ruta_txt:
            avisos.append(
                "[AUDIO ADJUNTO: %s. Ya fue transcrito automáticamente. No puedes escucharlo, "
                "pero sí leer su transcripción. Léela COMPLETA antes de responder: %s . "
                "No distingue quién habla. Las marcas de tiempo son solo para orientarte: no las muestres en tu respuesta.]" % (nombre, ruta_txt))
        else:
            avisos.append(
                "[AUDIO ADJUNTO: %s. No se pudo transcribir (%s). No lo analices ni inventes su "
                "contenido: díselo al usuario en una frase.]" % (nombre, error))
    return (texto or "") + "\n\n" + "\n".join(avisos), restantes
