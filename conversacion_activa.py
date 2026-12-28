import array, math, os, shutil, struct, sys, tempfile, time, wave
import subprocess_compat as subprocess


def _comando_grabacion_audio():
    """Selecciona el backend de captura de micrófono según el sistema operativo."""
    if sys.platform.startswith("linux"):
        if shutil.which("pw-cat"):
            return ["pw-cat", "--record", "--rate=16000", "--channels=1", "--format=s16", "-"], ""
        if shutil.which("pw-record"):
            return ["pw-record", "--rate=16000", "--channels=1", "--format=s16"], ""
        if shutil.which("arecord"):
            return ["arecord", "-q", "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw"], ""
        if shutil.which("ffmpeg"):
            return ["ffmpeg", "-y", "-loglevel", "quiet", "-f", "pulse", "-i", "default", "-ar", "16000", "-ac", "1", "-f", "s16le", "pipe:1"], ""
        return None, "No se encontró un backend de micrófono en Linux (pw-cat, pw-record, arecord o ffmpeg)."

    if sys.platform.startswith("win"):
        if shutil.which("ffmpeg"):
            return ["ffmpeg", "-y", "-loglevel", "quiet", "-f", "dshow", "-i", "audio=default", "-ar", "16000", "-ac", "1", "-f", "s16le", "pipe:1"], ""
        return None, "No se encontró un dispositivo o backend de micrófono compatible en Windows (instala ffmpeg)."

    if sys.platform == "darwin":
        if shutil.which("ffmpeg"):
            return ["ffmpeg", "-y", "-loglevel", "quiet", "-f", "avfoundation", "-i", ":default", "-ar", "16000", "-ac", "1", "-f", "s16le", "pipe:1"], ""
        return None, "No se encontró un dispositivo o backend de micrófono compatible en macOS (instala ffmpeg)."

    return None, "Sistema operativo sin backend de captura de micrófono configurado."


def grabar_turno_con_silencio(ruta_wav, max_seg=25, silencio_corte=1.35, umbral_rms=380):
    """
    Graba desde el micrófono por bloques de 0.25s.
    Espera hasta detectar voz real y corta automáticamente tras `silencio_corte` segundos de pausa.
    """
    rec_cmd, motivo = _comando_grabacion_audio()
    if not rec_cmd:
        if sys.stderr is not None and motivo:
            print(f"[conversacion_activa] {motivo}", file=sys.stderr, flush=True)
        return False

    popen_kwargs = {"stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL}
    if sys.platform.startswith("win"):
        popen_kwargs.update(subprocess.kwargs_subproceso_oculto(sys.platform))

    try:
        proc = subprocess.Popen(rec_cmd, **popen_kwargs)
    except (FileNotFoundError, OSError) as exc:
        if sys.stderr is not None:
            print(f"[conversacion_activa] No se pudo iniciar la captura de micrófono: {exc}", file=sys.stderr, flush=True)
        return False
    chunk_bytes = 16000 * 2 // 4  # 0.25 segundos a 16kHz 16-bit mono
    frames = []
    hablo_ya = False
    silencio_acum = 0.0
    t_inicio = time.time()

    try:
        while (time.time() - t_inicio) < max_seg:
            data = proc.stdout.read(chunk_bytes)
            if not data:
                break
            frames.append(data)

            # Calcular nivel de volumen RMS del bloque
            n_samples = len(data) // 2
            if n_samples > 0:
                samples = struct.unpack(f"<{n_samples}h", data[:n_samples * 2])
                rms = math.sqrt(sum(s * s for s in samples) / n_samples)
            else:
                rms = 0.0

            if rms >= umbral_rms:
                hablo_ya = True
                silencio_acum = 0.0
            elif hablo_ya:
                silencio_acum += 0.25
                if silencio_acum >= silencio_corte:
                    break
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=1)
        except Exception:
            proc.kill()

    if not hablo_ya or len(frames) < 3:
        return False

    with wave.open(ruta_wav, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"".join(frames))
    return True
