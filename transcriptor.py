import threading, os
import subprocess_compat as subprocess
import numpy as np
from datetime import datetime
from faster_whisper import WhisperModel

SAMPLE_RATE = 16000
CHUNK_SEG = 6  # segundos de audio por bloque a transcribir
CARPETA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "transcripciones")


class Transcriptor:
    def __init__(self, fuente="@DEFAULT_SOURCE@", modelo="base"):
        # "@DEFAULT_SOURCE@" = micrófono
        # o el nombre de un .monitor = lo que suena en el PC
        self.fuente = fuente
        self.modelo = WhisperModel(modelo, device="cpu", compute_type="int8")
        self.activo = False
        self.proc = None
        self.archivo = None
        self.on_texto = None   # callback opcional: función(texto)
        self.on_estado = None  # callback opcional: función(activo: bool)
        self._lock = threading.Lock()

    def alternar(self):
        """Para el botón: si está escuchando, para; si no, empieza."""
        if self.activo:
            return self.detener()
        self.iniciar()
        return self.archivo

    def iniciar(self):
        if self.activo:
            return
        os.makedirs(CARPETA, exist_ok=True)
        nombre = datetime.now().strftime("transcripcion_%Y%m%d_%H%M%S.txt")
        self.archivo = os.path.join(CARPETA, nombre)
        proc = subprocess.Popen(
            ["parec", f"--device={self.fuente}", "--format=s16le",
             f"--rate={SAMPLE_RATE}", "--channels=1"],
            stdout=subprocess.PIPE,
        )
        self.proc = proc
        self.activo = True
        threading.Thread(
            target=self._bucle, args=(proc, self.archivo), daemon=True
        ).start()
        if self.on_estado:
            self.on_estado(True)

    def detener(self):
        archivo = self.archivo
        self.activo = False
        if self.proc:
            self.proc.terminate()
            self.proc = None
        if self.on_estado:
            self.on_estado(False)
        return archivo

    def _bucle(self, proc, archivo):
        bytes_bloque = SAMPLE_RATE * 2 * CHUNK_SEG
        while True:
            datos = proc.stdout.read(bytes_bloque)
            # al parar, llega el último trozo (más corto) y luego vacío
            if not datos or len(datos) < SAMPLE_RATE * 2:  # menos de 1 s: descartar
                break
            audio = np.frombuffer(datos, np.int16).astype(np.float32) / 32768.0
            with self._lock:
                segmentos, _ = self.modelo.transcribe(
                    audio, language="es", vad_filter=True
                )
                texto = " ".join(s.text.strip() for s in segmentos).strip()
            if texto:
                hora = datetime.now().strftime("%H:%M:%S")
                with open(archivo, "a", encoding="utf-8") as f:
                    f.write(f"[{hora}] {texto}\n")
                if self.on_texto:
                    self.on_texto(texto)
            if not self.activo:
                break
