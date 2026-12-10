import argparse
import os
import sys

HOME = os.path.expanduser("~")
BASE = os.environ.get("AVATAR_DIR") or os.path.join(HOME, "avatar")
VENV_PY = os.path.join(BASE, "venv", "bin", "python")
SALIDA = os.path.join(HOME, "Documentos", "Asistente", "transcripciones")


def usar_venv_del_avatar():
    # Si faster-whisper no esta en este Python, se relanza con el venv del avatar.
    try:
        import faster_whisper  # noqa: F401
        return
    except ImportError:
        pass
    if os.path.exists(VENV_PY) and not os.environ.get("TRANSCRIBIR_EN_VENV"):
        os.environ["TRANSCRIBIR_EN_VENV"] = "1"
        os.execv(VENV_PY, [VENV_PY] + sys.argv)
    print("Falta faster-whisper. Crea el entorno con:", file=sys.stderr)
    print("  python -m venv ~/GEMMA-OS/venv", file=sys.stderr)
    print("  ~/GEMMA-OS/venv/bin/pip install faster-whisper python-docx numpy", file=sys.stderr)
    sys.exit(1)


def marca(segundos):
    s = int(segundos)
    return "%02d:%02d:%02d" % (s // 3600, (s % 3600) // 60, s % 60)


def main():
    ap = argparse.ArgumentParser(description="Transcribe un audio a texto con marcas de tiempo.")
    ap.add_argument("audio", help="ruta del audio (mp3, m4a, ogg, opus, wav, mp4...)")
    ap.add_argument("--modelo", default="small", help="tiny, base, small (por defecto) o medium (más preciso y más lento)")
    ap.add_argument("--idioma", default="es", help="código del idioma (es por defecto)")
    ap.add_argument("--salida", default=SALIDA, help="carpeta donde guardar el .txt")
    args = ap.parse_args()

    ruta = os.path.abspath(os.path.expanduser(args.audio))
    if not os.path.isfile(ruta):
        print("No encuentro el archivo: " + ruta, file=sys.stderr)
        sys.exit(1)

    usar_venv_del_avatar()
    from faster_whisper import WhisperModel

    os.makedirs(args.salida, exist_ok=True)
    nombre = os.path.splitext(os.path.basename(ruta))[0]
    destino = os.path.join(args.salida, nombre + ".txt")

    print("Cargando el modelo '%s' (la primera vez se descarga)..." % args.modelo, file=sys.stderr)
    modelo = WhisperModel(args.modelo, device="cpu", compute_type="int8",
                          cpu_threads=min(os.cpu_count() or 4, 8))
    segmentos, info = modelo.transcribe(ruta, language=args.idioma, vad_filter=True, beam_size=1)
    total = float(info.duration or 0)

    with open(destino, "w", encoding="utf-8") as f:
        f.write("# Transcripción de %s\n" % os.path.basename(ruta))
        f.write("# Duración: %s | Modelo: faster-whisper %s | No distingue quién habla\n\n" % (marca(total), args.modelo))
        f.flush()
        for seg in segmentos:
            texto = seg.text.strip()
            if not texto:
                continue
            f.write("[%s] %s\n" % (marca(seg.start), texto))
            f.flush()
            if total:
                print("\r  %3d %%  (%s / %s)" % (min(100, int(seg.end * 100 / total)), marca(seg.end), marca(total)),
                      end="", file=sys.stderr, flush=True)
        f.write("\n[FIN DE LA TRANSCRIPCIÓN]\n")

    print("", file=sys.stderr)
    print("Transcripción lista: " + destino)


main()
