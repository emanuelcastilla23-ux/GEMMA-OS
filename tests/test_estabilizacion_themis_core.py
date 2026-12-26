"""Pruebas de estabilización del motor THEMIS (Bloque 1).

100% mocks y tmp_path: sin red real, sin datos personales ni escritura en rutas reales.
"""
import builtins
import ssl
import subprocess
import sys
import types
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import motor
import telemetria_motores
import themis
import themis_base


def test_descargar_no_degrada_https_a_http_y_reporta_error(capsys):
    urls_intentadas = []

    def fake_urlopen(req, timeout=60):
        urls_intentadas.append(req.full_url)
        raise ssl.SSLError("CERTIFICATE_VERIFY_FAILED")

    with patch.object(themis_base.urllib.request, "urlopen", side_effect=fake_urlopen):
        with pytest.raises(RuntimeError) as exc_info:
            themis_base._descargar("https://ejemplo.invalid/norma.html")

    assert urls_intentadas == ["https://ejemplo.invalid/norma.html"]
    assert all(not u.startswith("http://") for u in urls_intentadas)
    assert "sin degradar a HTTP" in str(exc_info.value)
    assert "SSLError" in capsys.readouterr().err


def test_indexar_cachea_por_mtime_y_tamano(tmp_path, monkeypatch):
    monkeypatch.setattr(themis, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(themis, "_cache", {"firma": None, "chunks": [], "df": {}})
    doc = tmp_path / "ley_demo.md"
    doc.write_text("Articulo 10. Texto de prueba juridico.", encoding="utf-8")

    abiertas = []
    open_real = builtins.open

    def open_espia(path, *args, **kwargs):
        if str(path) == str(doc):
            abiertas.append(str(path))
        return open_real(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", open_espia)

    themis._indexar()
    themis._indexar()
    assert len(abiertas) == 1

    doc.write_text("Articulo 10. Texto modificado con mayor tamano.", encoding="utf-8")
    themis._indexar()
    assert len(abiertas) == 2


def test_fallo_contexto_expediente_deja_traza_visible(tmp_path, capsys):
    (tmp_path / "radicados.json").write_text("{corrupto", encoding="utf-8")
    res = themis.contexto_expediente("consulta sobre radicado 12345", base_app=str(tmp_path))
    assert res == ""
    err = capsys.readouterr().err
    assert "[themis]" in err
    assert "contexto_expediente" in err
    assert "JSONDecodeError" in err


def test_fallo_contexto_deja_traza_sanitizada(monkeypatch, capsys):
    def boom(_texto):
        raise RuntimeError("fallo con token=mi_secreto_123456 y Bearer abcDEF.12345")

    monkeypatch.setattr(themis, "buscar", boom)
    monkeypatch.setattr(themis, "contexto_expediente", lambda *_a, **_kw: "")
    res = themis.contexto("consulta sobre ley y articulo 1", forzar=True)
    assert res == ""
    err = capsys.readouterr().err
    assert "[themis]" in err
    assert "contexto" in err
    assert "mi_secreto_123456" not in err
    assert "abcDEF.12345" not in err
    assert "[REDACTADO]" in err


def _stub_audios(monkeypatch):
    monkeypatch.setitem(sys.modules, "audios", types.SimpleNamespace(preparar=lambda t, r: (t, r)))


def test_motor_themis_contexto_error_no_se_silencia(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(telemetria_motores, "RUTA", str(tmp_path / "estado_motores.json"))
    monkeypatch.setattr(motor, "TRABAJO", str(tmp_path / "trabajo"))
    monkeypatch.setattr(motor, "_pausado", lambda: False)
    monkeypatch.setattr(motor, "_codex_bin", lambda: "codex-stub")
    monkeypatch.setattr(motor.adjuntos, "construir_partes", lambda texto, _otros: [{"type": "text", "text": texto}])
    monkeypatch.setattr(motor.video, "preparar", lambda _t: ("", []))
    _stub_audios(monkeypatch)
    monkeypatch.setattr(themis, "contexto", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom api_key=sk-test1234567890")))

    def fake_run(cmd, **_kw):
        return subprocess.CompletedProcess(cmd, 0, stdout="Respuesta ok", stderr="")

    monkeypatch.setattr(motor.subprocess, "run", fake_run)
    r = motor.ejecutar("consulta juridica sobre tutela", modo_forzado="themis")
    assert r.returncode == 0
    err = capsys.readouterr().err
    assert "error cargando contexto themis" in err
    assert "sk-test1234567890" not in err
    assert "[REDACTADO]" in err


def test_motor_themis_telemetria_unica_y_sandbox_readonly(tmp_path, monkeypatch):
    estado_path = tmp_path / "estado_motores.json"
    monkeypatch.setattr(telemetria_motores, "RUTA", str(estado_path))
    monkeypatch.setattr(motor, "TRABAJO", str(tmp_path / "trabajo"))
    monkeypatch.setattr(motor, "_pausado", lambda: False)
    monkeypatch.setattr(motor, "_codex_bin", lambda: "codex-stub")
    monkeypatch.setattr(motor.adjuntos, "construir_partes", lambda texto, _otros: [{"type": "text", "text": texto}])
    monkeypatch.setattr(motor.video, "preparar", lambda _t: ("", []))
    _stub_audios(monkeypatch)
    monkeypatch.setattr(themis, "contexto", lambda *_a, **_kw: "")

    comandos = []
    eventos = []

    orig_marcar = telemetria_motores.marcar_procesando
    orig_consumo = telemetria_motores.registrar_consumo
    orig_error = telemetria_motores.registrar_error

    monkeypatch.setattr(
        telemetria_motores, "marcar_procesando",
        lambda m, activo: (eventos.append(("procesando", m, activo)), orig_marcar(m, activo))[1],
    )
    monkeypatch.setattr(
        telemetria_motores, "registrar_consumo",
        lambda m, *a, **kw: (eventos.append(("consumo", m)), orig_consumo(m, *a, **kw))[1],
    )
    monkeypatch.setattr(
        telemetria_motores, "registrar_error",
        lambda m, *a, **kw: (eventos.append(("error", m)), orig_error(m, *a, **kw))[1],
    )

    def fake_run(cmd, **_kw):
        comandos.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="Analisis juridico listo", stderr="")

    monkeypatch.setattr(motor.subprocess, "run", fake_run)

    r = motor.ejecutar("analiza articulo 10 del CGP", modo_forzado="themis")
    assert r.returncode == 0
    assert comandos
    cmd_codex = comandos[0]
    assert "--sandbox" in cmd_codex
    assert cmd_codex[cmd_codex.index("--sandbox") + 1] == "read-only"
    assert "danger-full-access" not in cmd_codex

    assert ("procesando", "Themis", True) in eventos
    assert eventos.count(("consumo", "Themis")) == 1
    assert not any(e[0] == "consumo" and e[1] != "Themis" for e in eventos)
    st_themis = telemetria_motores.stats("Themis")
    st_auto = telemetria_motores.stats("Auto")
    st_codex = telemetria_motores.stats("Codex")
    assert st_themis["peticiones_hoy"] == 1
    assert st_themis["procesando"] is False
    assert st_auto["peticiones_hoy"] == 0
    assert st_codex["peticiones_hoy"] == 0


def test_motor_themis_registra_error_en_themis_no_en_auto(tmp_path, monkeypatch):
    estado_path = tmp_path / "estado_motores.json"
    monkeypatch.setattr(telemetria_motores, "RUTA", str(estado_path))
    monkeypatch.setattr(motor, "TRABAJO", str(tmp_path / "trabajo"))
    monkeypatch.setattr(motor, "_pausado", lambda: False)
    monkeypatch.setattr(motor, "_codex_bin", lambda: "codex-stub")
    monkeypatch.setattr(motor.adjuntos, "construir_partes", lambda texto, _otros: [{"type": "text", "text": texto}])
    monkeypatch.setattr(motor.video, "preparar", lambda _t: ("", []))
    _stub_audios(monkeypatch)
    monkeypatch.setattr(motor.adjuntos, "preparar", lambda t, _r: (t, []))
    monkeypatch.setattr(themis, "contexto", lambda *_a, **_kw: "")

    def fake_run(cmd, **_kw):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="fallo simulado")

    monkeypatch.setattr(motor.subprocess, "run", fake_run)

    r = motor.ejecutar("consulta juridica con fallo", modo_forzado="themis")
    assert "no pudieron generar una respuesta" in (r.stdout or "")
    st_themis = telemetria_motores.stats("Themis")
    st_auto = telemetria_motores.stats("Auto")
    st_codex = telemetria_motores.stats("Codex")
    assert st_themis["bloqueo"] == "error"
    assert st_themis["procesando"] is False
    assert st_auto["bloqueo"] == ""
    assert st_codex["bloqueo"] == ""


def test_con_codex_conserva_danger_full_access_fuera_de_themis(tmp_path, monkeypatch):
    monkeypatch.setattr(motor, "TRABAJO", str(tmp_path / "trabajo"))
    monkeypatch.setattr(motor, "_codex_bin", lambda: "codex-stub")
    monkeypatch.setattr(motor.adjuntos, "construir_partes", lambda texto, _otros: [{"type": "text", "text": texto}])
    capturado = []

    def fake_run(cmd, **_kw):
        capturado.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr(motor.subprocess, "run", fake_run)
    motor._con_codex("edita archivo", [], "", solo_lectura=False, sandbox_restringido=False)
    assert capturado[0][capturado[0].index("--sandbox") + 1] == "danger-full-access"
