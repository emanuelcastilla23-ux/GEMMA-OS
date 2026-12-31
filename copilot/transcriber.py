"""Transcriptor dual en memoria (Local faster-whisper / Nube Gemini) sin archivos en disco."""

from __future__ import annotations

import base64
import io
import json
import logging
import os
import threading
from typing import Any, Callable
from urllib import error, request
import wave

import numpy as np

from .audio_capture import CHANNELS, SAMPLE_RATE, SAMPLE_WIDTH
from .engine import obtener_api_key

_LOGGER = logging.getLogger(__name__)

MOTOR_LOCAL = "Local Whisper"
MOTOR_NUBE = "Nube"
DEFAULT_WHISPER_MODEL = os.environ.get("GEMMA_WHISPER_MODEL", "base")
DEFAULT_GEMINI_AUDIO_MODEL = os.environ.get("GEMMA_TRANSCRIBE_MODEL", "gemini-2.5-flash")


def normalizar_motor_transcripcion(motor: str) -> str:
    limpio = str(motor or "").strip().lower()
    if "nube" in limpio or "gemini" in limpio or "cloud" in limpio:
        return MOTOR_NUBE
    return MOTOR_LOCAL


def pcm_a_wav_bytes(
    pcm_bytes: bytes,
    sample_rate: int = SAMPLE_RATE,
    channels: int = CHANNELS,
    sample_width: int = SAMPLE_WIDTH,
) -> bytes:
    """Empaqueta PCM int16 en un contenedor WAV válido completamente en RAM."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sample_width)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


class DualTranscriber:
    """Motor dual seleccionable en caliente: faster-whisper local o Gemini en la nube."""

    def __init__(
        self,
        *,
        motor_inicial: str = MOTOR_LOCAL,
        whisper_model_name: str | None = None,
        gemini_model: str | None = None,
        api_key: str | None = None,
        on_estado: Callable[[str, str], None] | None = None,
        whisper_factory: Callable[..., Any] | None = None,
        gemini_caller: Callable[[bytes, str, str], str] | None = None,
    ) -> None:
        self._motor = normalizar_motor_transcripcion(motor_inicial)
        self.whisper_model_name = (whisper_model_name or DEFAULT_WHISPER_MODEL).strip() or "base"
        self.gemini_model = (gemini_model or DEFAULT_GEMINI_AUDIO_MODEL).strip() or "gemini-2.5-flash"
        self._api_key = api_key
        self._on_estado = on_estado
        self._whisper_factory = whisper_factory
        self._gemini_caller = gemini_caller

        self._whisper_model: Any = None
        self._whisper_error: str = ""
        self._whisper_lock = threading.Lock()
        self._motor_lock = threading.Lock()

    @property
    def motor(self) -> str:
        with self._motor_lock:
            return self._motor

    def set_motor(self, motor: str) -> str:
        nuevo = normalizar_motor_transcripcion(motor)
        with self._motor_lock:
            self._motor = nuevo
        self._notificar_estado("motor_cambiado", f"Motor activo: {nuevo}")
        return nuevo

    def _notificar_estado(self, estado: str, mensaje: str) -> None:
        if self._on_estado:
            try:
                self._on_estado(estado, mensaje)
            except Exception as exc:
                _LOGGER.debug("Error en callback estado transcriptor: %s", exc)

    def _cargar_whisper(self) -> Any:
        with self._whisper_lock:
            if self._whisper_model is not None:
                return self._whisper_model
            self._notificar_estado(
                "cargando_whisper",
                f"Cargando Whisper ({self.whisper_model_name})...",
            )
            try:
                if self._whisper_factory is not None:
                    modelo = self._whisper_factory(
                        self.whisper_model_name,
                        device="cpu",
                        compute_type="int8",
                    )
                else:
                    from faster_whisper import WhisperModel  # type: ignore[import-not-found]

                    modelo = WhisperModel(
                        self.whisper_model_name,
                        device="cpu",
                        compute_type="int8",
                    )
                self._whisper_model = modelo
                self._whisper_error = ""
                self._notificar_estado("whisper_listo", f"Whisper ({self.whisper_model_name}) listo.")
                return modelo
            except Exception as exc:
                self._whisper_error = str(exc)
                self._notificar_estado(
                    "error_whisper",
                    f"Whisper local no disponible: {exc}",
                )
                return None

    def _transcribir_local(self, pcm_bytes: bytes) -> tuple[str, str]:
        modelo = self._cargar_whisper()
        if modelo is None:
            return "", f"error_whisper:{self._whisper_error or 'no disponible'}"
        try:
            n_muestras = len(pcm_bytes) // 2
            if n_muestras <= 0:
                return "", "vacio"
            audio = (
                np.frombuffer(pcm_bytes[: n_muestras * 2], dtype=np.int16).astype(np.float32)
                / 32768.0
            )
            segmentos, _info = modelo.transcribe(
                audio,
                language="es",
                vad_filter=True,
                beam_size=1,
            )
            texto = " ".join(
                str(getattr(s, "text", "") or "").strip() for s in segmentos
            ).strip()
            return texto, "whisper_local"
        except Exception as exc:
            self._notificar_estado("error_whisper", f"Error transcribiendo con Whisper: {exc}")
            return "", f"error_whisper:{exc}"

    def _llamar_gemini_audio(self, wav_bytes: bytes, api_key: str, model: str) -> str:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={api_key}"
        )
        audio_b64 = base64.b64encode(wav_bytes).decode("ascii")
        payload = {
            "contents": [
                {
                    "parts": [
                        {
                            "text": (
                                "Transcribe literalmente en español el siguiente audio de una audiencia judicial. "
                                "Devuelve únicamente el texto hablado, sin comillas ni comentarios. "
                                "Si solo hay silencio o ruido ininteligible, responde vacío."
                            )
                        },
                        {
                            "inline_data": {
                                "mime_type": "audio/wav",
                                "data": audio_b64,
                            }
                        },
                    ]
                }
            ],
            "generationConfig": {
                "temperature": 0.0,
            },
        }
        data = json.dumps(payload).encode("utf-8")
        req = request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with request.urlopen(req, timeout=20) as resp:
            cuerpo = json.loads(resp.read().decode("utf-8"))

        candidatos = cuerpo.get("candidates") or []
        if not candidatos:
            return ""
        partes = (candidatos[0].get("content") or {}).get("parts") or []
        return " ".join(str(p.get("text") or "").strip() for p in partes).strip()

    def _transcribir_nube(self, pcm_bytes: bytes) -> tuple[str, str]:
        api_key = (self._api_key if self._api_key is not None else obtener_api_key()).strip()
        if not api_key:
            self._notificar_estado(
                "sin_api_key",
                "Motor Nube sin GEMINI_API_KEY configurada.",
            )
            return "", "sin_api_key"
        try:
            wav_bytes = pcm_a_wav_bytes(pcm_bytes)
            if self._gemini_caller is not None:
                texto = self._gemini_caller(wav_bytes, api_key, self.gemini_model)
            else:
                texto = self._llamar_gemini_audio(wav_bytes, api_key, self.gemini_model)
            return str(texto or "").strip(), "gemini_nube"
        except (error.URLError, error.HTTPError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
            self._notificar_estado("error_nube", f"Error transcribiendo en Nube: {exc}")
            return "", f"error_nube:{exc}"

    def transcribir(self, pcm_bytes: bytes, *, motor: str | None = None) -> tuple[str, str]:
        """Transcribe PCM int16 16kHz mono en RAM según el motor seleccionado."""
        if not pcm_bytes:
            return "", "vacio"
        motor_uso = normalizar_motor_transcripcion(motor) if motor is not None else self.motor
        if motor_uso == MOTOR_NUBE:
            return self._transcribir_nube(pcm_bytes)
        return self._transcribir_local(pcm_bytes)
