import array, math, os, shutil, struct, tempfile, time, wave
import subprocess_compat as subprocess

def grabar_turno_con_silencio(ruta_wav, max_seg=25, silencio_corte=1.35, umbral_rms=380):
    """
    Graba desde el micrófono por bloques de 0.25s.
    Espera hasta detectar voz real y corta automáticamente tras `silencio_corte` segundos de pausa.
    """
    rec_cmd = None
    if shutil.which("pw-record"):
        rec_cmd = ["pw-record", "--rate=16000", "--channels=1", "--format=s16"]
    elif shutil.which("arecord"):
        rec_cmd = ["arecord", "-q", "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw"]
    elif shutil.which("ffmpeg"):
        rec_cmd = ["ffmpeg", "-y", "-loglevel", "quiet", "-f", "pulse", "-i", "default", "-ar", "16000", "-ac", "1", "-f", "s16le", "pipe:1"]

    if not rec_cmd:
        return False

    # Si es pw-record usamos salida raw vía stdout con pw-cat
    if rec_cmd[0] == "pw-record" and shutil.which("pw-cat"):
        rec_cmd = ["pw-cat", "--record", "--rate=16000", "--channels=1", "--format=s16", "-"]

    proc = subprocess.Popen(rec_cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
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
