import math
import os
import shutil
import struct
import sys
import wave
from PySide6.QtCore import QUrl
from PySide6.QtMultimedia import QMediaDevices, QSoundEffect
import subprocess_compat as subprocess


def resolver_ruta_asset(ruta_relativa: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
    return os.path.join(base, ruta_relativa)


def _sintetizar_wav(ruta: str, notas: list[tuple[float, float, float]], duracion_total: float, ganancia: float = 0.55) -> None:
    sr = 44100
    total_muestras = int(sr * duracion_total)
    buffer = [0.0] * total_muestras

    for inicio_s, freq, decaimiento in notas:
        i0 = int(inicio_s * sr)
        for i in range(i0, total_muestras):
            t = (i - i0) / sr
            ataque = min(1.0, t / 0.008)
            salida = min(1.0, (total_muestras - i) / (sr * 0.015))
            env = ataque * salida * math.exp(-t * decaimiento)
            onda = math.sin(math.tau * freq * t) + 0.28 * math.sin(math.tau * freq * 2.0 * t)
            buffer[i] += onda * env * ganancia

    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    with wave.open(ruta, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for muestra in buffer:
            val = max(-0.95, min(0.95, muestra))
            frames.extend(struct.pack("<h", int(val * 32767)))
        wf.writeframes(bytes(frames))


def generar_paquete_sonidos(carpeta: str) -> dict[str, str]:
    recetas = {
        "abrir": ([(0.0, 523.25, 16.0), (0.060, 783.99, 13.0)], 0.22),
        "cerrar": ([(0.0, 659.25, 17.0), (0.055, 440.00, 15.0)], 0.20),
        "enviar": ([(0.0, 987.77, 42.0)], 0.09),
        "respuesta": ([(0.0, 587.33, 12.0), (0.075, 880.00, 10.0)], 0.28),
        "exito": ([(0.0, 523.25, 14.0), (0.065, 659.25, 13.0), (0.130, 1046.50, 10.0)], 0.32),
        "error": ([(0.0, 220.00, 18.0), (0.100, 185.00, 16.0)], 0.25),
    }
    rutas = {}
    for nombre, (notas, dur) in recetas.items():
        ruta = os.path.join(carpeta, f"{nombre}.wav")
        _sintetizar_wav(ruta, notas, dur)
        rutas[nombre] = ruta
    return rutas


class ReproductorSonidosHUD:
    """Reproductor multiplataforma (Windows, macOS y Linux) sin bloqueo de UI."""

    EVENTOS = ("abrir", "cerrar", "enviar", "respuesta", "exito", "error")

    def __init__(self, carpeta_sonidos: str | None = None, silenciado: bool = False, volumen: float = 0.85, parent=None):
        self._carpeta = carpeta_sonidos or resolver_ruta_asset(os.path.join("assets", "sonidos"))
        self._silenciado = silenciado
        self._volumen = max(0.0, min(1.0, volumen))
        self._procs: list[subprocess.Popen] = []
        self._qt_efectos: dict[str, QSoundEffect] = {}

        if sys.platform == "darwin":
            self._cmd = shutil.which("afplay")
        elif sys.platform.startswith("linux"):
            self._cmd = next((shutil.which(c) for c in ("pw-play", "paplay", "aplay") if shutil.which(c)), None)
        else:
            self._cmd = None

        if os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
            try:
                dev = QMediaDevices.defaultAudioOutput()
                if not dev.isNull():
                    for ev in self.EVENTOS:
                        ruta = os.path.join(self._carpeta, f"{ev}.wav")
                        if os.path.exists(ruta):
                            ef = QSoundEffect(dev, parent)
                            ef.setSource(QUrl.fromLocalFile(ruta))
                            ef.setVolume(self._volumen)
                            self._qt_efectos[ev] = ef
            except Exception:
                pass

    @property
    def silenciado(self) -> bool:
        return self._silenciado

    def set_silenciado(self, valor: bool) -> None:
        self._silenciado = bool(valor)

    def _limpiar_procesos(self) -> None:
        self._procs = [p for p in self._procs if p.poll() is None]

    def tocar(self, evento: str) -> bool:
        if self._silenciado or os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
            return False
        ruta = os.path.join(self._carpeta, f"{evento}.wav")
        if not os.path.exists(ruta):
            return False

        try:
            if sys.platform == "win32":
                import winsound
                winsound.PlaySound(ruta, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
                return True

            if self._cmd:
                self._limpiar_procesos()
                args = [self._cmd, "-v", f"{self._volumen:.2f}", ruta] if sys.platform == "darwin" else [self._cmd, ruta]
                proc = subprocess.Popen(
                    args,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                self._procs.append(proc)
                return True

            ef = self._qt_efectos.get(evento)
            if ef is not None:
                ef.play()
                return True
        except Exception:
            return False
        return False


if __name__ == "__main__":
    destino = os.path.expanduser("~/gemma-os-public/assets/sonidos")
    generados = generar_paquete_sonidos(destino)
    print("Sonidos generados:", list(generados.keys()))

# Alias de compatibilidad para reproducción de eventos
def _reproducir_seguro(self, evento: str = '') -> None:
    for nombre in ('sonar_evento', 'tocar_evento', 'play_evento', 'reproducir_sonido'):
        fn = getattr(self, nombre, None)
        if callable(fn):
            try:
                fn(evento)
                return
            except TypeError:
                try:
                    fn()
                    return
                except Exception:
                    pass
            except Exception:
                pass

if not hasattr(ReproductorSonidosHUD, 'reproducir'):
    ReproductorSonidosHUD.reproducir = _reproducir_seguro
