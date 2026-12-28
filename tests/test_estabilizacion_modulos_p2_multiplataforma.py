import subprocess
import sys
from unittest.mock import MagicMock

import pytest

import companero_pantalla
import conversacion_activa
import copiloto_audiencia
import subprocess_compat
import temporizadores


BINARIOS_LINUX = ("arecord", "pactl", "xdotool", "kdotool", "systemctl", "/usr/bin/python")


def _assert_sin_binarios_linux(comando):
    texto = " ".join(str(x) for x in comando) if isinstance(comando, (list, tuple)) else str(comando)
    for prohibido in BINARIOS_LINUX:
        assert prohibido not in texto, f"Se intentó invocar binario Linux '{prohibido}': {texto}"


@pytest.mark.parametrize("plat", ["win32", "darwin"])
def test_companero_activar_usa_sys_executable_y_sin_usr_bin_python(monkeypatch, tmp_path, plat):
    llamadas = []

    def fake_popen(cmd, **kwargs):
        _assert_sin_binarios_linux(cmd)
        llamadas.append((cmd, kwargs))
        return MagicMock()

    monkeypatch.setattr(sys, "platform", plat)
    monkeypatch.setattr(companero_pantalla, "RUTA_ESTADO", str(tmp_path / "estado_companero.json"))
    monkeypatch.setattr(companero_pantalla, "RUTA_PID", str(tmp_path / ".companero.pid"))
    monkeypatch.setattr(companero_pantalla, "RUTA_MPV_PID", str(tmp_path / ".companero_mpv.pid"))
    monkeypatch.setattr(companero_pantalla, "_copiloto_activo", lambda: False)
    monkeypatch.setattr(companero_pantalla, "parar_voz_companero", lambda: None)
    monkeypatch.setattr(subprocess_compat, "Popen", fake_popen)

    resp = companero_pantalla.activar_companero("activa modo companero")
    assert isinstance(resp, str) and resp
    assert len(llamadas) == 1
    cmd, kwargs = llamadas[0]
    assert cmd[0] == sys.executable
    if plat == "win32":
        expected_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        assert kwargs.get("creationflags") == expected_flags
        assert "start_new_session" not in kwargs
    else:
        assert kwargs.get("start_new_session") is True


@pytest.mark.parametrize("plat", ["win32", "darwin"])
def test_temporizadores_no_invoca_systemctl_y_notifica_via_plataforma(monkeypatch, tmp_path, plat):
    llamadas_subproc = []
    notificaciones = []
    reproducciones = []

    def fake_run(cmd, **kwargs):
        _assert_sin_binarios_linux(cmd)
        llamadas_subproc.append(cmd)
        return MagicMock(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(sys, "platform", plat)
    monkeypatch.setattr(temporizadores, "RUTA_UNIDADES", str(tmp_path / "systemd"))
    monkeypatch.setattr(subprocess_compat, "run", fake_run)
    monkeypatch.setattr(
        temporizadores.plataforma,
        "notificar",
        lambda titulo, cuerpo, **kw: notificaciones.append((titulo, cuerpo, kw)) or True,
    )
    monkeypatch.setattr(
        temporizadores.plataforma,
        "reproducir",
        lambda ruta, **kw: reproducciones.append(ruta) or object(),
    )

    assert temporizadores._systemctl("daemon-reload") is False
    assert temporizadores._crear_unidades({"id": "t1"}) == ""
    temporizadores._eliminar_unidad("avatar-recordatorio-t1")
    assert llamadas_subproc == []

    temporizadores._notificar("Recordatorio de prueba")
    assert len(notificaciones) == 1
    assert notificaciones[0][1] == "Recordatorio de prueba"


@pytest.mark.parametrize("plat", ["win32", "darwin"])
def test_conversacion_activa_sin_arecord_ni_pulse_con_degradacion(monkeypatch, tmp_path, capsys, plat):
    llamadas = []

    def fake_popen(cmd, **kwargs):
        _assert_sin_binarios_linux(cmd)
        assert "-f pulse" not in " ".join(str(x) for x in cmd)
        llamadas.append((cmd, kwargs))
        raise FileNotFoundError("sin binario en entorno de prueba")

    monkeypatch.setattr(sys, "platform", plat)
    monkeypatch.setattr(conversacion_activa.shutil, "which", lambda _name: None)
    monkeypatch.setattr(subprocess_compat, "Popen", fake_popen)

    ruta_wav = str(tmp_path / "turno.wav")
    ok = conversacion_activa.grabar_turno_con_silencio(ruta_wav, max_seg=1)
    assert ok is False
    assert llamadas == []
    err = capsys.readouterr().err
    assert "micrófono" in err.lower()


@pytest.mark.parametrize("plat", ["win32", "darwin"])
def test_conversacion_activa_backend_ffmpeg_no_linux(monkeypatch, plat):
    monkeypatch.setattr(sys, "platform", plat)
    monkeypatch.setattr(
        conversacion_activa.shutil,
        "which",
        lambda name: f"/fake/{name}" if name in ("arecord", "ffmpeg") else None,
    )
    cmd, motivo = conversacion_activa._comando_grabacion_audio()
    assert motivo == ""
    assert cmd is not None
    _assert_sin_binarios_linux(cmd)
    if plat == "win32":
        assert "dshow" in cmd
    else:
        assert "avfoundation" in cmd


@pytest.mark.parametrize("plat", ["win32", "darwin"])
def test_copiloto_encapsula_binarios_linux_y_abre_con_plataforma(monkeypatch, tmp_path, capsys, plat):
    abiertos = []

    def fail_if_called(cmd, **kwargs):
        _assert_sin_binarios_linux(cmd)
        raise AssertionError(f"Subproceso inesperado en {plat}: {cmd}")

    monkeypatch.setattr(sys, "platform", plat)
    monkeypatch.setattr(copiloto_audiencia, "RUTA_WORD_VIVO", str(tmp_path / "copiloto.docx"))
    monkeypatch.setattr(subprocess_compat, "check_output", fail_if_called)
    monkeypatch.setattr(subprocess_compat, "run", fail_if_called)
    monkeypatch.setattr(subprocess_compat, "Popen", fail_if_called)
    monkeypatch.setattr(copiloto_audiencia.plataforma, "abrir", lambda ruta: abiertos.append(ruta) or True)

    assert copiloto_audiencia._fuente_audio_pulse("sistema") == "default"
    assert copiloto_audiencia._refrescar_onlyoffice_si_abierto(str(tmp_path / "copiloto.docx")) is False
    out = capsys.readouterr().out
    assert "exclusivo de linux" in out.lower()

    res = copiloto_audiencia.actualizar_word_copiloto(
        {"activo": True, "especialidad": "civil", "historial": [], "tema": "Prueba"},
        abrir=True,
    )
    assert res == str(tmp_path / "copiloto.docx")
    assert abiertos == [str(tmp_path / "copiloto.docx")]
