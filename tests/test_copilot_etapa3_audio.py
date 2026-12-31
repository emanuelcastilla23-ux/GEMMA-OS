"""Pruebas offline/headless para Etapa 3: Audio PipeWire, VAD, Huella de Voz y Transcriptor Dual."""

from __future__ import annotations

import io
import json
import os
import threading
import time
from types import SimpleNamespace
import wave

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
import pytest

from copilot import engine as _copilot_engine
from copilot.audio_capture import (
    AudioCapture,
    CHUNK_BYTES,
    EnergyVAD,
    FUENTE_AMBOS,
    FUENTE_MIC,
    FUENTE_PC,
    SAMPLE_RATE,
    VOZ_MICROFONO,
    VoiceClusterer,
    _construir_comando_captura,
)
from copilot.transcriber import (
    DualTranscriber,
    MOTOR_LOCAL,
    MOTOR_NUBE,
    pcm_a_wav_bytes,
)
from copilot.ui_web import CopilotWebBridge


@pytest.fixture(autouse=True)
def _mock_motor_offline(monkeypatch) -> None:
    """Evita llamadas reales a motor.responder en pruebas offline."""
    import motor

    def _sin_ia(*_args, **_kwargs):
        raise RuntimeError("offline test mock")

    monkeypatch.setattr(motor, "responder", _sin_ia)
    monkeypatch.setattr(_copilot_engine, "_llamar_gemma_os", _sin_ia)


def _tono_pcm(freq_hz: float, duracion_s: float, amplitud: float = 0.25, armonico: float = 0.0) -> bytes:
    t = np.arange(int(SAMPLE_RATE * duracion_s), dtype=np.float32) / SAMPLE_RATE
    senal = np.sin(2 * np.pi * freq_hz * t)
    if armonico > 0:
        senal = senal + armonico * np.sin(2 * np.pi * freq_hz * 3.0 * t)
        senal = senal / np.max(np.abs(senal))
    pcm = np.clip(senal * amplitud * 32767.0, -32768, 32767).astype(np.int16)
    return pcm.tobytes()


def _silencio_pcm(duracion_s: float) -> bytes:
    return np.zeros(int(SAMPLE_RATE * duracion_s), dtype=np.int16).tobytes()


def test_vad_corta_segmento_y_descarta_silencio():
    vad = EnergyVAD(rms_umbral=0.015, min_duracion_s=1.5, max_duracion_s=8.0, silencio_corte_s=0.6)

    # Silencio puro se descarta
    silencio = _silencio_pcm(2.0)
    for i in range(0, len(silencio), CHUNK_BYTES):
        seg, hay_voz, _ = vad.procesar_chunk(silencio[i : i + CHUNK_BYTES])
        assert seg is None
        assert hay_voz is False

    # Ráfaga demasiado corta (0.6s) se descarta al volver silencio
    corto = _tono_pcm(180.0, 0.6) + _silencio_pcm(0.8)
    emitidos = []
    for i in range(0, len(corto), CHUNK_BYTES):
        seg, _, _ = vad.procesar_chunk(corto[i : i + CHUNK_BYTES])
        if seg is not None:
            emitidos.append(seg)
    assert emitidos == []

    # Voz de 2.0s seguida de silencio de 0.8s produce exactamente 1 segmento
    voz = _tono_pcm(180.0, 2.0) + _silencio_pcm(0.8)
    for i in range(0, len(voz), CHUNK_BYTES):
        seg, _, _ = vad.procesar_chunk(voz[i : i + CHUNK_BYTES])
        if seg is not None:
            emitidos.append(seg)
    assert len(emitidos) == 1
    duracion_emitida = len(emitidos[0]) / (SAMPLE_RATE * 2)
    assert 1.5 <= duracion_emitida <= 8.0

    # Voz continua de 9.0s se corta al alcanzar max_duracion_s=8.0
    largo = _tono_pcm(200.0, 9.0)
    emitidos_largos = []
    for i in range(0, len(largo), CHUNK_BYTES):
        seg, _, _ = vad.procesar_chunk(largo[i : i + CHUNK_BYTES])
        if seg is not None:
            emitidos_largos.append(seg)
    assert len(emitidos_largos) == 1
    assert len(emitidos_largos[0]) <= int(8.2 * SAMPLE_RATE * 2)


def test_voice_clusterer_clasifica_voces_y_microfono():
    clusterer = VoiceClusterer(max_voces=3, umbral_distancia=0.14)

    voz_a = _tono_pcm(110.0, 1.5, armonico=0.1)
    voz_a_2 = _tono_pcm(112.0, 1.5, armonico=0.12)
    voz_b = _tono_pcm(220.0, 1.5, armonico=0.4)
    voz_c = _tono_pcm(330.0, 1.5, armonico=0.7)

    assert clusterer.clasificar(voz_a) == "Voz 1"
    assert clusterer.clasificar(voz_a_2) == "Voz 1"
    assert clusterer.clasificar(voz_b) == "Voz 2"
    assert clusterer.clasificar(voz_c) == "Voz 3"
    assert clusterer.clasificar(voz_b, es_microfono=True) == VOZ_MICROFONO


def test_construir_comando_pipewire_parec_y_pw_record():
    def _which_parec(name: str):
        return "/usr/bin/parec" if name == "parec" else None

    cmd_pc, backend_pc = _construir_comando_captura(
        es_microfono=False,
        default_sink="alsa_output.pci-0000_00_1f.3.analog-stereo",
        which_fn=_which_parec,
    )
    assert backend_pc == "parec"
    assert "alsa_output.pci-0000_00_1f.3.analog-stereo.monitor" in cmd_pc

    cmd_mic, backend_mic = _construir_comando_captura(
        es_microfono=True,
        default_sink="alsa_output.pci-0000_00_1f.3.analog-stereo",
        which_fn=_which_parec,
    )
    assert backend_mic == "parec"
    assert "-d" not in cmd_mic

    def _which_pw(name: str):
        return "/usr/bin/pw-record" if name == "pw-record" else None

    cmd_pw, backend_pw = _construir_comando_captura(
        es_microfono=False,
        default_sink="sink_pipewire",
        which_fn=_which_pw,
    )
    assert backend_pw == "pw-record"
    assert "--target" in cmd_pw
    assert "sink_pipewire.monitor" in cmd_pw


class _FakeStdout:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = list(chunks)
        self._idx = 0
        self.closed = False

    def read(self, _n: int) -> bytes:
        if self.closed:
            return b""
        if self._idx < len(self._chunks):
            c = self._chunks[self._idx]
            self._idx += 1
            return c
        time.sleep(0.02)
        return b""

    def close(self) -> None:
        self.closed = True


class _FakeProc:
    def __init__(self, chunks: list[bytes]) -> None:
        self.stdout = _FakeStdout(chunks)
        self.terminated = False
        self.killed = False
        self._rc: int | None = None

    def poll(self) -> int | None:
        return self._rc

    def terminate(self) -> None:
        self.terminated = True
        self._rc = 0
        self.stdout.close()

    def kill(self) -> None:
        self.killed = True
        self._rc = -9
        self.stdout.close()

    def wait(self, timeout: float | None = None) -> int:
        return 0 if self._rc is None else self._rc


def test_audio_capture_pausa_y_detiene_sin_huerfanos():
    pcm = _tono_pcm(150.0, 1.8) + _silencio_pcm(0.9)
    chunks = [pcm[i : i + CHUNK_BYTES] for i in range(0, len(pcm), CHUNK_BYTES)]
    procs_creados: list[_FakeProc] = []
    cmds_usados: list[list[str]] = []
    segmentos: list[tuple[bytes, str, bool]] = []
    evento_seg = threading.Event()

    def _popen(cmd, stdout=None, stderr=None):
        cmds_usados.append(list(cmd))
        p = _FakeProc(chunks)
        procs_creados.append(p)
        return p

    def _on_seg(data: bytes, voz_id: str, es_mic: bool):
        segmentos.append((data, voz_id, es_mic))
        evento_seg.set()

    cap = AudioCapture(
        on_segmento=_on_seg,
        popen_factory=_popen,
        default_sink_fn=lambda: "teams_sink",
        which_fn=lambda name: "/usr/bin/parec" if name == "parec" else None,
        min_duracion_s=1.5,
        silencio_corte_s=0.6,
    )
    cap.iniciar(FUENTE_PC)
    assert evento_seg.wait(timeout=2.0)
    assert len(segmentos) >= 1
    assert segmentos[0][1] == "Voz 1"
    assert segmentos[0][2] is False
    assert "teams_sink.monitor" in cmds_usados[0]

    cap.pausar()
    assert cap.pausado is True
    cap.reanudar()
    assert cap.pausado is False

    # Cambiar a Ambos lanza 2 procesos (PC + Micro) y termina el anterior
    cap.cambiar_fuente(FUENTE_AMBOS)
    time.sleep(0.1)
    assert procs_creados[0].terminated is True

    cap.detener()
    assert cap.activo is False
    assert all(p.terminated or p.poll() is not None for p in procs_creados)


def test_transcriptor_dual_local_nube_y_cambio_en_caliente():
    llamadas_whisper = {"init": 0, "transcribe": 0}
    estados: list[str] = []

    class _FakeWhisper:
        def __init__(self, model_name, device="cpu", compute_type="int8"):
            llamadas_whisper["init"] += 1
            assert model_name == "base"
            assert device == "cpu"
            assert compute_type == "int8"

        def transcribe(self, audio, language="es", vad_filter=True, beam_size=1):
            llamadas_whisper["transcribe"] += 1
            assert language == "es"
            assert vad_filter is True
            return [SimpleNamespace(text="No es cierto que usted firmó")], None

    wav_recibidos: list[bytes] = []

    def _fake_gemini(wav_bytes: bytes, api_key: str, model: str) -> str:
        wav_recibidos.append(wav_bytes)
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            assert wf.getframerate() == SAMPLE_RATE
            assert wf.getnchannels() == 1
        assert api_key == "fake-key"
        return "Texto transcrito en la nube"

    tr = DualTranscriber(
        motor_inicial=MOTOR_LOCAL,
        api_key="fake-key",
        on_estado=lambda est, _msg: estados.append(est),
        whisper_factory=_FakeWhisper,
        gemini_caller=_fake_gemini,
    )
    # Carga perezosa: aún no se ha inicializado
    assert llamadas_whisper["init"] == 0

    pcm = _tono_pcm(180.0, 1.0)
    texto_local, origen_local = tr.transcribir(pcm)
    assert texto_local == "No es cierto que usted firmó"
    assert origen_local == "whisper_local"
    assert llamadas_whisper["init"] == 1
    assert "cargando_whisper" in estados and "whisper_listo" in estados

    # Cambio en caliente a Nube
    assert tr.set_motor(MOTOR_NUBE) == MOTOR_NUBE
    texto_nube, origen_nube = tr.transcribir(pcm)
    assert texto_nube == "Texto transcrito en la nube"
    assert origen_nube == "gemini_nube"
    assert len(wav_recibidos) == 1

    # Nube sin API key no crashea
    tr_sin_key = DualTranscriber(motor_inicial=MOTOR_NUBE, api_key="")
    txt, orig = tr_sin_key.transcribir(pcm)
    assert txt == ""
    assert orig == "sin_api_key"

    # Helper WAV en RAM
    wav_bytes = pcm_a_wav_bytes(pcm)
    assert wav_bytes[:4] == b"RIFF"


def test_flujo_completo_audio_a_rol_mapeado_y_evaluacion(tmp_path):
    _ = QApplication.instance() or QApplication([])

    class _FakeWhisper:
        def __init__(self, *args, **kwargs):
            pass

        def transcribe(self, audio, **kwargs):
            return [SimpleNamespace(text="No es cierto que usted estuvo allí")], None

    tr = DualTranscriber(motor_inicial=MOTOR_LOCAL, api_key="", whisper_factory=_FakeWhisper)
    bridge = CopilotWebBridge(
        guiones_dir=tmp_path / "guiones",
        resumenes_dir=tmp_path / "resumenes",
        api_key="",
        transcriber=tr,
    )

    # Voz 1 sin asignar -> aviso discreto y usa tarjeta activa
    bridge.seleccionar_hablante("Testigo")
    res_sin_asignar = json.loads(
        bridge.procesar_transcripcion("No recuerdo la fecha exacta", "Voz 1", "Testimonio")
    )
    assert res_sin_asignar["ok"] is True
    assert res_sin_asignar["rol_interviniente"] == "Testigo"
    assert "Detectada Voz 1" in res_sin_asignar["aviso_voz"]
    assert res_sin_asignar["resultado"]["hay_reajuste"] is True

    # Asignar 1-a-1 Voz 1 -> Contraparte y procesar objeción sugestiva
    bridge.asignar_voz_rol("Voz 1", "Contraparte")
    recibidas: list[dict] = []
    bridge.transcripcion_recibida.connect(lambda raw: recibidas.append(json.loads(raw)))

    # Inyectar segmento PCM directo en la cola y arrancar worker
    bridge._asegurar_worker_audio()
    bridge._on_segmento_audio(_tono_pcm(170.0, 1.5), "Voz 1", False)
    deadline = time.monotonic() + 2.0
    while not recibidas and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.02)

    assert len(recibidas) == 1
    assert recibidas[0]["voz_id"] == "Voz 1"
    assert "No es cierto" in recibidas[0]["texto"]

    res_obj = json.loads(
        bridge.procesar_transcripcion(recibidas[0]["texto"], recibidas[0]["voz_id"], "Interrogatorio")
    )
    assert res_obj["ok"] is True
    assert res_obj["rol_interviniente"] == "Contraparte"
    assert res_obj["aviso_voz"] == ""
    assert res_obj["resultado"]["hay_objecion"] is True
    assert res_obj["hablante_activo"] == "Contraparte"

    # Cierre efímero detiene pipeline y purga RAM
    cerrado = json.loads(bridge.cerrar_efimero())
    assert cerrado["ok"] is True
    assert cerrado["audio_activo"] is False
    assert bridge.mapa_voces == {}
    assert bridge.historial_notas == []
    assert bridge.historial_alertas == []
