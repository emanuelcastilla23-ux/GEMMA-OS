from collections import deque
import os
import re
import shutil
import signal
import subprocess_compat as subprocess
import sys
import time
import queue
import threading
from datetime import datetime, timedelta

import numpy as np
from faster_whisper import WhisperModel

SAMPLE_RATE = 16000
CHUNK_SEG = 12
MODELO = "small"
CARPETA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "transcripciones")
LOCK_HABLANDO = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".hablando.lock")

PROMPT_CONTEXTO = (
    "Conversación natural en español de Colombia con Emanuel, estudiante de Derecho del "
    "Consultorio Jurídico USB Cartagena. Términos frecuentes: radicado, memorial, tutela, "
    "subsanación, conciliación, audiencia, juzgado, auto, recurso de reposición, apelación, "
    "cómputo de términos, auditoría de admisibilidad, Ley 2213, juramento estimatorio, CGP, Rama Judicial, acompáñame, basta, CachyOS, Python."
)

ALUCINACIONES_SILENCIO = re.compile(
    r"^(subt[ií]tulos|gracias por ver|am[eé]n|suscr[ií]bete|m[uú]sica|aplausos|\.+|\s*)$",
    re.I,
)

FUENTES = {
    "mic": ("@DEFAULT_SOURCE@", "Yo"),
    "sistema": ("@DEFAULT_MONITOR@", "Sistema"),
}

modo = sys.argv[1] if len(sys.argv) > 1 else "sistema"
parar = threading.Event()
signal.signal(signal.SIGTERM, lambda *a: parar.set())
signal.signal(signal.SIGINT, lambda *a: parar.set())

modelo = WhisperModel(MODELO, device="cpu", compute_type="int8")


def _limpiar_lock_viejo(max_seg=45):
    try:
        if os.path.exists(LOCK_HABLANDO):
            if (time.time() - os.path.getmtime(LOCK_HABLANDO)) > max_seg:
                os.remove(LOCK_HABLANDO)
    except Exception:
        pass


def _normalizar_audio(audio_f32):
    pico = float(np.abs(audio_f32).max()) if audio_f32.size else 0.0
    if 0.002 < pico < 0.40:
        ganancia = min(10.0, 0.50 / pico)
        audio_f32 = np.clip(audio_f32 * ganancia, -1.0, 1.0)
    return audio_f32


class _CapturaSoundDevice:
    """Adaptador multiplataforma con la misma interfaz .stdout.read()/.terminate()/.kill() que Popen(parec)."""

    def __init__(self, sample_rate):
        import sounddevice as sd
        self._buf = bytearray()
        self._cond = threading.Condition()
        self._closed = False

        def _cb(indata, _frames, _time, _status):
            with self._cond:
                if not self._closed:
                    self._buf.extend(bytes(indata))
                    self._cond.notify_all()

        self._stream = sd.RawInputStream(
            samplerate=sample_rate, channels=1, dtype="int16", blocksize=sample_rate // 5, callback=_cb
        )
        self._stream.start()
        self.stdout = self

    def read(self, n):
        with self._cond:
            while len(self._buf) < n and not self._closed:
                self._cond.wait(timeout=0.5)
            trozo = bytes(self._buf[:n])
            del self._buf[:n]
            return trozo

    def terminate(self):
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        try:
            self._stream.stop()
            self._stream.close()
        except Exception:
            pass

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.terminate()


def _iniciar_captura_audio(dispositivo):
    if shutil.which("parec"):
        return subprocess.Popen(
            ["parec", f"--device={dispositivo}", "--format=s16le", f"--rate={SAMPLE_RATE}", "--channels=1"],
            stdout=subprocess.PIPE,
        )
    if dispositivo == "@DEFAULT_MONITOR@":
        raise RuntimeError("La captura del audio interno del sistema requiere PulseAudio/PipeWire (parec).")
    return _CapturaSoundDevice(SAMPLE_RATE)


def ejecutar_modo_conversar():
    """Escucha por turnos en vivo en todas las especialidades sin recortar inicios de frase."""
    try:
        if os.path.exists(LOCK_HABLANDO):
            os.remove(LOCK_HABLANDO)
    except Exception:
        pass

    p = _iniciar_captura_audio("@DEFAULT_SOURCE@")
    bytes_step = SAMPLE_RATE * 2 // 5  # bloques de 0.2s
    frames = []
    pre_buffer = deque(maxlen=5)       # 1.0s previo para no cortar la primera sílaba
    historial_rms = deque(maxlen=35)
    hablo = False
    silencio = 0.0
    ultimo_log = 0.0

    for _ in range(4):
        d_cal = p.stdout.read(bytes_step)
        if d_cal and len(d_cal) == bytes_step:
            arr_c = np.frombuffer(d_cal, np.int16).astype(np.float32)
            historial_rms.append(float(np.sqrt(np.mean(arr_c * arr_c))))

    print("LISTO", flush=True)
    try:
        while not parar.is_set():
            datos = p.stdout.read(bytes_step)
            if not datos or len(datos) < bytes_step:
                break

            _limpiar_lock_viejo()
            if os.path.exists(LOCK_HABLANDO):
                frames.clear()
                pre_buffer.clear()
                hablo = False
                silencio = 0.0
                continue

            arr = np.frombuffer(datos, np.int16).astype(np.float32)
            rms = float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0
            historial_rms.append(rms)

            piso = float(np.percentile(historial_rms, 35)) if historial_rms else 180.0
            umbral = max(120.0, piso * 1.38)

            if (time.time() - ultimo_log) >= 5.0:
                print(f"[mic] rms={rms:.1f} piso={piso:.1f} umbral={umbral:.1f}", file=sys.stderr, flush=True)
                ultimo_log = time.time()

            if rms >= umbral:
                silencio = 0.0
                if not hablo:
                    hablo = True
                    frames.extend(pre_buffer)
                    pre_buffer.clear()
                frames.append(datos)
            else:
                if not hablo:
                    pre_buffer.append(datos)
                else:
                    frames.append(datos)
                    silencio += 0.2
                    if silencio >= 1.05 or len(frames) >= 90:
                        bruto = b"".join(frames)
                        frames.clear()
                        hablo = False
                        silencio = 0.0
                        try:
                            audio = np.frombuffer(bruto, np.int16).astype(np.float32) / 32768.0
                            audio = _normalizar_audio(audio)
                            segmentos, _ = modelo.transcribe(
                                audio,
                                language="es",
                                initial_prompt=PROMPT_CONTEXTO,
                                vad_filter=False,
                                beam_size=5,
                                condition_on_previous_text=False,
                                no_speech_threshold=0.65,
                            )
                            texto = " ".join(s.text.strip() for s in segmentos).strip()
                            texto = re.sub(r"\s+", " ", texto)
                        except Exception as e:
                            print(f"[conversar] error al transcribir: {e}", file=sys.stderr, flush=True)
                            texto = ""

                        if (
                            texto
                            and len(texto) >= 2
                            and not ALUCINACIONES_SILENCIO.match(texto)
                            and not os.path.exists(LOCK_HABLANDO)
                        ):
                            print(f"[conversar] escuchado: {texto}", file=sys.stderr, flush=True)
                            print("TURNO:" + texto, flush=True)
    finally:
        try:
            p.terminate()
            p.wait(timeout=1)
        except Exception:
            p.kill()


if modo == "conversar":
    ejecutar_modo_conversar()
    sys.exit(0)

claves = ["mic", "sistema"] if modo == "ambos" else [modo if modo in FUENTES else "sistema"]
con_etiqueta = len(claves) > 1
estado = {"escritas": 0}

os.makedirs(CARPETA, exist_ok=True)
inicio = datetime.now()
ruta = os.path.join(CARPETA, inicio.strftime("transcripcion_%Y%m%d_%H%M%S.txt"))

cola = queue.Queue()
BYTES_SEG = SAMPLE_RATE * 2


def capturar(proc, etiqueta):
    bytes_bloque = BYTES_SEG * CHUNK_SEG
    while True:
        datos = proc.stdout.read(bytes_bloque)
        if datos and len(datos) >= BYTES_SEG:
            inicio_bloque = datetime.now() - timedelta(seconds=len(datos) / BYTES_SEG)
            cola.put((etiqueta, inicio_bloque, datos))
        if len(datos) < bytes_bloque:
            break
    cola.put(None)


def transcribir(n_fuentes):
    terminadas = 0
    while terminadas < n_fuentes:
        item = cola.get()
        if item is None:
            terminadas += 1
            continue
        etiqueta, inicio_bloque, datos = item
        try:
            audio = np.frombuffer(datos, np.int16).astype(np.float32) / 32768.0
            audio = _normalizar_audio(audio)
            segmentos, _ = modelo.transcribe(
                audio,
                language="es",
                initial_prompt=PROMPT_CONTEXTO,
                vad_filter=True,
                beam_size=5,
                condition_on_previous_text=False,
            )
            texto = " ".join(s.text.strip() for s in segmentos).strip()
        except Exception as e:
            print(f"[{etiqueta}] error al transcribir: {e}", file=sys.stderr, flush=True)
            continue
        if texto:
            hora = inicio_bloque.strftime("%H:%M:%S")
            prefijo = f"[{hora}] " + (f"{etiqueta}: " if con_etiqueta else "")
            with open(ruta, "a", encoding="utf-8") as f:
                f.write(prefijo + texto + "\n")
            estado["escritas"] += 1


NOMBRES_MODO = {"mic": "microfono", "sistema": "audio del sistema", "ambos": "microfono y audio del sistema"}


def a_docx(ruta_txt):
    from docx import Document

    doc = Document()
    doc.add_heading("Transcripción", level=1)
    doc.add_paragraph(
        inicio.strftime("%d/%m/%Y %H:%M") + " · fuente: " + NOMBRES_MODO.get(modo, modo)
    )
    with open(ruta_txt, encoding="utf-8") as f:
        for linea in f:
            linea = linea.rstrip("\n")
            if not linea:
                continue
            p = doc.add_paragraph()
            hora, sep, resto = linea.partition("] ")
            if sep:
                p.add_run(hora + "] ").bold = True
                p.add_run(resto)
            else:
                p.add_run(linea)
    ruta_docx = ruta_txt[:-4] + ".docx"
    doc.save(ruta_docx)
    os.remove(ruta_txt)
    return ruta_docx


procs, lectores = [], []
for clave in claves:
    dispositivo, etiqueta = FUENTES[clave]
    p = _iniciar_captura_audio(dispositivo)
    procs.append(p)
    h = threading.Thread(target=capturar, args=(p, etiqueta), daemon=True)
    h.start()
    lectores.append(h)

trabajador = threading.Thread(target=transcribir, args=(len(claves),), daemon=True)
trabajador.start()

print("LISTO", flush=True)
while not parar.is_set() and any(h.is_alive() for h in lectores):
    parar.wait(0.5)

for p in procs:
    p.terminate()
for h in lectores:
    h.join()
trabajador.join()

if not estado["escritas"]:
    print("VACIO", flush=True)
else:
    final = ruta
    try:
        final = a_docx(ruta)
    except Exception:
        pass
    print("ARCHIVO:" + final, flush=True)
