"""Captura de audio en vivo (PipeWire/Pulse + fallback sounddevice), VAD y huella de voz en RAM."""

from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import time
from typing import Any, Callable

import numpy as np

_LOGGER = logging.getLogger(__name__)

SAMPLE_RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2  # int16 (s16le)
CHUNK_FRAMES = 1600  # 100 ms a 16 kHz
CHUNK_BYTES = CHUNK_FRAMES * CHANNELS * SAMPLE_WIDTH

FUENTE_PC = "Audio PC · Teams"
FUENTE_MIC = "Micrófono"
FUENTE_AMBOS = "Ambos (PC + Micro)"
FUENTE_SOLO_NOTAS = "Solo Notas"
VOZ_MICROFONO = "Micrófono (Tú)"


def normalizar_fuente_audio(fuente: str) -> str:
    """Normaliza la etiqueta de fuente del selector UI."""
    limpio = str(fuente or "").strip().lower()
    if not limpio or "nota" in limpio:
        return FUENTE_SOLO_NOTAS
    if "ambos" in limpio or ("pc" in limpio and "micro" in limpio):
        return FUENTE_AMBOS
    if "micro" in limpio or "mic" in limpio:
        return FUENTE_MIC
    return FUENTE_PC


def obtener_sink_por_defecto(runner: Callable[..., Any] | None = None) -> str:
    """Obtiene el sink por defecto de PipeWire/PulseAudio mediante pactl."""
    ejecutar = runner or subprocess.run
    try:
        res = ejecutar(
            ["pactl", "get-default-sink"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        sink = (getattr(res, "stdout", "") or "").strip()
        if sink and getattr(res, "returncode", 1) == 0:
            return sink
    except Exception:
        pass
    return ""


def calcular_rms(pcm_bytes: bytes) -> float:
    """Calcula la energía RMS normalizada [0.0, 1.0] de un buffer PCM int16."""
    if not pcm_bytes:
        return 0.0
    n_muestras = len(pcm_bytes) // 2
    if n_muestras <= 0:
        return 0.0
    muestras = np.frombuffer(pcm_bytes[: n_muestras * 2], dtype=np.int16).astype(np.float32)
    muestras /= 32768.0
    return float(np.sqrt(np.mean(muestras * muestras)))


def extraer_perfil_voz(pcm_bytes: bytes, sample_rate: int = SAMPLE_RATE) -> np.ndarray | None:
    """Extrae un vector compacto en RAM (bandas espectrales + centroide + pitch + ZCR)."""
    n_muestras = len(pcm_bytes) // 2
    if n_muestras < int(sample_rate * 0.25):
        return None
    senal = np.frombuffer(pcm_bytes[: n_muestras * 2], dtype=np.int16).astype(np.float32) / 32768.0
    senal = senal - np.mean(senal)
    energia_total = float(np.sqrt(np.mean(senal * senal)))
    if energia_total < 1e-4:
        return None

    # Espectro de magnitud con ventana Hann
    ventana = np.hanning(len(senal)).astype(np.float32)
    espectro = np.abs(np.fft.rfft(senal * ventana))
    freqs = np.fft.rfftfreq(len(senal), d=1.0 / sample_rate)
    denom = float(np.sum(espectro)) + 1e-8

    # 6 bandas de energía relevantes para voz humana (Hz)
    limites = (80.0, 180.0, 320.0, 600.0, 1200.0, 2400.0, 4800.0)
    bandas = []
    for f0, f1 in zip(limites[:-1], limites[1:]):
        mascara = (freqs >= f0) & (freqs < f1)
        if np.any(mascara):
            bandas.append(float(np.sum(espectro[mascara])) / denom)
        else:
            bandas.append(0.0)

    # Centroide espectral normalizado (0..1 sobre 4800 Hz)
    centroide = float(np.sum(freqs * espectro) / denom) / 4800.0
    centroide = float(np.clip(centroide, 0.0, 1.0))

    # Estimación ligera de pitch F0 por autocorrelación (70 Hz - 340 Hz)
    pitch_norm = 0.0
    tramo = senal[: min(len(senal), sample_rate)]
    if len(tramo) > int(sample_rate * 0.05):
        corr = np.correlate(tramo, tramo, mode="full")[len(tramo) - 1 :]
        lag_min = max(1, int(sample_rate / 340.0))
        lag_max = min(len(corr) - 1, int(sample_rate / 70.0))
        if lag_max > lag_min and corr[0] > 1e-6:
            segmento = corr[lag_min:lag_max]
            idx_pico = int(np.argmax(segmento)) + lag_min
            f0 = sample_rate / float(idx_pico)
            pitch_norm = float(np.clip((f0 - 70.0) / (340.0 - 70.0), 0.0, 1.0))

    # Zero-crossing rate
    zcr = float(np.mean(np.abs(np.diff(np.signbit(senal)))))

    vector = np.array([*bandas, centroide * 1.4, pitch_norm * 1.8, zcr], dtype=np.float32)
    norma = float(np.linalg.norm(vector))
    if norma < 1e-8:
        return None
    return vector / norma


class VoiceClusterer:
    """Agrupador ligero en RAM que etiqueta segmentos en 'Voz 1', 'Voz 2', 'Voz 3'."""

    def __init__(self, max_voces: int = 3, umbral_distancia: float = 0.14) -> None:
        self.max_voces = max(1, int(max_voces))
        self.umbral_distancia = float(umbral_distancia)
        self._centroides: list[np.ndarray] = []
        self._conteos: list[int] = []
        self._lock = threading.Lock()

    def clasificar(self, pcm_bytes: bytes, *, es_microfono: bool = False) -> str:
        if es_microfono:
            return VOZ_MICROFONO
        perfil = extraer_perfil_voz(pcm_bytes)
        if perfil is None:
            return "Voz 1"

        with self._lock:
            if not self._centroides:
                self._centroides.append(perfil.copy())
                self._conteos.append(1)
                return "Voz 1"

            distancias = [float(np.linalg.norm(perfil - c)) for c in self._centroides]
            mejor_idx = int(np.argmin(distancias))
            mejor_dist = distancias[mejor_idx]

            if mejor_dist > self.umbral_distancia and len(self._centroides) < self.max_voces:
                self._centroides.append(perfil.copy())
                self._conteos.append(1)
                return f"Voz {len(self._centroides)}"

            # Actualizar centroide con media móvil controlada
            n = self._conteos[mejor_idx]
            peso = 1.0 / min(n + 1, 10)
            nuevo = (1.0 - peso) * self._centroides[mejor_idx] + peso * perfil
            norma = float(np.linalg.norm(nuevo))
            if norma > 1e-8:
                nuevo = nuevo / norma
            self._centroides[mejor_idx] = nuevo
            self._conteos[mejor_idx] = n + 1
            return f"Voz {mejor_idx + 1}"

    def limpiar(self) -> None:
        with self._lock:
            self._centroides.clear()
            self._conteos.clear()


class EnergyVAD:
    """VAD ligero por energía RMS y silencio: corta segmentos entre 1.5s y 8.0s."""

    def __init__(
        self,
        *,
        sample_rate: int = SAMPLE_RATE,
        rms_umbral: float = 0.012,
        min_duracion_s: float = 1.5,
        max_duracion_s: float = 8.0,
        silencio_corte_s: float = 0.7,
    ) -> None:
        self.sample_rate = sample_rate
        self.rms_umbral = float(rms_umbral)
        self.min_bytes = int(min_duracion_s * sample_rate * SAMPLE_WIDTH)
        self.max_bytes = int(max_duracion_s * sample_rate * SAMPLE_WIDTH)
        self.silencio_corte_s = float(silencio_corte_s)

        self._buffer = bytearray()
        self._en_voz = False
        self._silencio_acumulado_s = 0.0

    def procesar_chunk(self, chunk: bytes) -> tuple[bytes | None, bool, float]:
        """Procesa un chunk PCM int16. Devuelve (segmento_listo | None, hay_voz, rms)."""
        rms = calcular_rms(chunk)
        duracion_s = (len(chunk) / float(SAMPLE_WIDTH)) / float(self.sample_rate)
        hay_voz = rms >= self.rms_umbral

        if hay_voz:
            self._en_voz = True
            self._silencio_acumulado_s = 0.0
            self._buffer.extend(chunk)
            if len(self._buffer) >= self.max_bytes:
                return self._emitir(), True, rms
            return None, True, rms

        if self._en_voz:
            self._buffer.extend(chunk)
            self._silencio_acumulado_s += duracion_s
            if self._silencio_acumulado_s >= self.silencio_corte_s:
                return self._emitir(), False, rms
            if len(self._buffer) >= self.max_bytes:
                return self._emitir(), False, rms
        return None, False, rms

    def flush(self) -> bytes | None:
        if self._en_voz and len(self._buffer) >= self.min_bytes:
            return self._emitir()
        self.limpiar()
        return None

    def _emitir(self) -> bytes | None:
        data = bytes(self._buffer)
        self._buffer.clear()
        self._en_voz = False
        self._silencio_acumulado_s = 0.0
        if len(data) < self.min_bytes:
            return None
        return data

    def limpiar(self) -> None:
        self._buffer.clear()
        self._en_voz = False
        self._silencio_acumulado_s = 0.0


def _construir_comando_captura(
    *,
    es_microfono: bool,
    default_sink: str = "",
    which_fn: Callable[[str], str | None] = shutil.which,
) -> tuple[list[str], str] | tuple[None, str]:
    """Construye comando `parec` o `pw-record` para monitor de sink o micrófono."""
    parec = which_fn("parec")
    pw_record = which_fn("pw-record")
    dispositivo_pc = f"{default_sink}.monitor" if default_sink else ""

    if parec:
        cmd = [
            parec,
            "--raw",
            "--format=s16le",
            f"--rate={SAMPLE_RATE}",
            f"--channels={CHANNELS}",
        ]
        if not es_microfono and dispositivo_pc:
            cmd.extend(["-d", dispositivo_pc])
        elif not es_microfono:
            cmd.extend(["-d", "@DEFAULT_MONITOR@"])
        return cmd, "parec"

    if pw_record:
        cmd = [
            pw_record,
            "--raw",
            "--format",
            "s16",
            "--rate",
            str(SAMPLE_RATE),
            "--channels",
            str(CHANNELS),
        ]
        if not es_microfono and dispositivo_pc:
            cmd.extend(["--target", dispositivo_pc])
        cmd.append("-")
        return cmd, "pw-record"

    return None, ""


class AudioCapture:
    """Gestiona la captura PCM 16kHz mono en RAM desde PipeWire/Pulse o sounddevice."""

    def __init__(
        self,
        *,
        on_segmento: Callable[[bytes, str, bool], None] | None = None,
        on_actividad: Callable[[bool, float], None] | None = None,
        on_estado: Callable[[str, str], None] | None = None,
        clusterer: VoiceClusterer | None = None,
        rms_umbral: float = 0.012,
        min_duracion_s: float = 1.5,
        max_duracion_s: float = 8.0,
        silencio_corte_s: float = 0.7,
        popen_factory: Callable[..., Any] | None = None,
        default_sink_fn: Callable[[], str] | None = None,
        which_fn: Callable[[str], str | None] | None = None,
        sounddevice_module: Any = None,
    ) -> None:
        self._on_segmento = on_segmento
        self._on_actividad = on_actividad
        self._on_estado = on_estado
        self.clusterer = clusterer or VoiceClusterer()
        self._rms_umbral = rms_umbral
        self._min_duracion_s = min_duracion_s
        self._max_duracion_s = max_duracion_s
        self._silencio_corte_s = silencio_corte_s

        self._popen_factory = popen_factory or subprocess.Popen
        self._default_sink_fn = default_sink_fn or obtener_sink_por_defecto
        self._which_fn = which_fn or shutil.which
        self._sd_module = sounddevice_module

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._pausado = False
        self._activo = False
        self._fuente = FUENTE_PC
        self._estado = "detenido"
        self._mensaje = ""
        self._procesos: list[Any] = []
        self._hilos: list[threading.Thread] = []
        self._vads: list[EnergyVAD] = []
        self._ultimo_audio_ts = 0.0

    @property
    def activo(self) -> bool:
        return self._activo

    @property
    def pausado(self) -> bool:
        return self._pausado

    @property
    def fuente(self) -> str:
        return self._fuente

    @property
    def estado(self) -> str:
        return self._estado

    @property
    def mensaje(self) -> str:
        return self._mensaje

    def _notificar_estado(self, estado: str, mensaje: str = "") -> None:
        self._estado = estado
        self._mensaje = mensaje
        if self._on_estado:
            try:
                self._on_estado(estado, mensaje)
            except Exception as exc:
                _LOGGER.debug("Error en callback on_estado: %s", exc)

    def _nuevo_vad(self) -> EnergyVAD:
        return EnergyVAD(
            sample_rate=SAMPLE_RATE,
            rms_umbral=self._rms_umbral,
            min_duracion_s=self._min_duracion_s,
            max_duracion_s=self._max_duracion_s,
            silencio_corte_s=self._silencio_corte_s,
        )

    def iniciar(self, fuente: str | None = None) -> None:
        self.detener()
        with self._lock:
            if fuente is not None:
                self._fuente = normalizar_fuente_audio(fuente)
            if self._fuente == FUENTE_SOLO_NOTAS:
                self._activo = False
                self._pausado = False
                self._notificar_estado("solo_notas", "Modo solo notas (sin captura de audio).")
                return

            self._stop_event = threading.Event()
            self._pausado = False
            self._activo = True
            self._ultimo_audio_ts = time.monotonic()

            if self._fuente == FUENTE_AMBOS:
                objetivos = [(False, "PC"), (True, "Micro")]
            elif self._fuente == FUENTE_MIC:
                objetivos = [(True, "Micro")]
            else:
                objetivos = [(False, "PC")]

            for es_micro, etiqueta in objetivos:
                vad = self._nuevo_vad()
                self._vads.append(vad)
                hilo = threading.Thread(
                    target=self._bucle_captura,
                    args=(es_micro, etiqueta, vad, self._stop_event),
                    name=f"gemma-audio-{etiqueta.lower()}",
                    daemon=True,
                )
                self._hilos.append(hilo)
                hilo.start()

            self._notificar_estado("escuchando", f"Escuchando: {self._fuente}")

    def cambiar_fuente(self, fuente: str) -> None:
        self.iniciar(fuente=fuente)

    def pausar(self) -> None:
        self._pausado = True
        for vad in list(self._vads):
            vad.limpiar()
        if self._on_actividad:
            try:
                self._on_actividad(False, 0.0)
            except Exception:
                pass
        if self._activo:
            self._notificar_estado("pausado", "Escucha en pausa.")

    def reanudar(self) -> None:
        if not self._activo and self._fuente != FUENTE_SOLO_NOTAS:
            self.iniciar(self._fuente)
            return
        self._pausado = False
        self._ultimo_audio_ts = time.monotonic()
        if self._activo:
            self._notificar_estado("escuchando", f"Escuchando: {self._fuente}")

    def detener(self) -> None:
        with self._lock:
            self._stop_event.set()
            self._activo = False
            self._pausado = False
            procesos = list(self._procesos)
            self._procesos.clear()
            hilos = list(self._hilos)
            self._hilos.clear()
            vads = list(self._vads)
            self._vads.clear()

        for proc in procesos:
            self._terminar_proceso(proc)

        for hilo in hilos:
            if hilo.is_alive() and hilo is not threading.current_thread():
                hilo.join(timeout=1.2)

        for vad in vads:
            vad.limpiar()

        self.clusterer.limpiar()
        self._notificar_estado("detenido", "Captura detenida.")

    def limpiar_buffers(self) -> None:
        for vad in list(self._vads):
            vad.limpiar()
        self.clusterer.limpiar()

    def _terminar_proceso(self, proc: Any) -> None:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=0.8)
                except Exception:
                    proc.kill()
                    try:
                        proc.wait(timeout=0.4)
                    except Exception:
                        pass
            if getattr(proc, "stdout", None) is not None:
                try:
                    proc.stdout.close()
                except Exception:
                    pass
            if getattr(proc, "stderr", None) is not None:
                try:
                    proc.stderr.close()
                except Exception:
                    pass
        except Exception as exc:
            _LOGGER.debug("Error cerrando proceso de audio: %s", exc)

    def _procesar_chunk_entrante(self, chunk: bytes, es_microfono: bool, vad: EnergyVAD) -> None:
        if not chunk:
            return
        self._ultimo_audio_ts = time.monotonic()
        if self._pausado:
            return

        segmento, hay_voz, rms = vad.procesar_chunk(chunk)
        if self._on_actividad:
            try:
                self._on_actividad(hay_voz, rms)
            except Exception:
                pass
        if segmento and self._on_segmento:
            voz_id = self.clusterer.clasificar(segmento, es_microfono=es_microfono)
            try:
                self._on_segmento(segmento, voz_id, es_microfono)
            except Exception as exc:
                _LOGGER.debug("Error en callback on_segmento: %s", exc)

    def _bucle_captura(
        self,
        es_microfono: bool,
        etiqueta: str,
        vad: EnergyVAD,
        stop_event: threading.Event,
    ) -> None:
        default_sink = "" if es_microfono else self._default_sink_fn()
        cmd, backend = _construir_comando_captura(
            es_microfono=es_microfono,
            default_sink=default_sink,
            which_fn=self._which_fn,
        )

        if cmd is not None:
            proc = None
            try:
                proc = self._popen_factory(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                )
                with self._lock:
                    if stop_event.is_set():
                        self._terminar_proceso(proc)
                        return
                    self._procesos.append(proc)

                bytes_leidos = 0
                while not stop_event.is_set():
                    chunk = proc.stdout.read(CHUNK_BYTES)
                    if not chunk:
                        break
                    bytes_leidos += len(chunk)
                    self._procesar_chunk_entrante(chunk, es_microfono, vad)

                if bytes_leidos > 0 or stop_event.is_set():
                    return
                _LOGGER.warning("Backend %s (%s) no entregó bytes; intentando fallback.", backend, etiqueta)
            except Exception as exc:
                _LOGGER.warning("Fallo iniciando %s (%s): %s", backend, etiqueta, exc)
            finally:
                if proc is not None:
                    self._terminar_proceso(proc)
                    with self._lock:
                        if proc in self._procesos:
                            self._procesos.remove(proc)

        if stop_event.is_set():
            return

        # Fallback automático a sounddevice
        self._bucle_sounddevice(es_microfono, etiqueta, vad, stop_event)

    def _bucle_sounddevice(
        self,
        es_microfono: bool,
        etiqueta: str,
        vad: EnergyVAD,
        stop_event: threading.Event,
    ) -> None:
        sd = self._sd_module
        if sd is None:
            try:
                import sounddevice as sd_mod  # type: ignore[import-not-found]

                sd = sd_mod
            except Exception as exc:
                self._notificar_estado("sin_audio", f"No hay captura de audio disponible ({exc}).")
                return

        def _callback(indata: Any, _frames: int, _time_info: Any, _status: Any) -> None:
            if stop_event.is_set() or self._pausado:
                return
            try:
                arr = np.asarray(indata, dtype=np.int16)
                if arr.ndim > 1:
                    arr = arr[:, 0]
                self._procesar_chunk_entrante(arr.tobytes(), es_microfono, vad)
            except Exception:
                pass

        try:
            with sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                blocksize=CHUNK_FRAMES,
                callback=_callback,
            ):
                while not stop_event.is_set():
                    stop_event.wait(0.15)
        except Exception as exc:
            _LOGGER.warning("Fallback sounddevice (%s) falló: %s", etiqueta, exc)
            self._notificar_estado("sin_audio", f"Sin audio detectado en {etiqueta}: {exc}")
