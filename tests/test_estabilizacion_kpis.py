"""Tests de estabilización para las 5 tarjetas KPI del panel superior.

100% aislados con tmp_path y mocks; sin red ni datos reales.
"""
import json
import os
import re
import subprocess
import sys
import types
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import calendario_judicial
import telemetria_motores
import ui_html


def _crear_stub_resumen(base_dir: Path):
    """Crea una instancia mínima compatible con ui_html.ModernWindow._resumen."""
    stub = types.SimpleNamespace()
    stub._label_by_mode = {"gemini": "Gemini", "claude": "Claude"}
    stub._engine_current_mode = "gemini"
    stub.llamadas_js = []
    stub._js = lambda *args: stub.llamadas_js.append(args)
    return stub


def test_resumen_historial_fecha_y_legado_ignorado(tmp_path, monkeypatch):
    """a) Cuenta sesiones con solo 'fecha' (YYYY-MM-DD HH:MM) e ignora legado sin timestamp real."""
    hist_dir = tmp_path / "historial"
    hist_dir.mkdir()
    ahora = calendario_judicial.ahora_bogota()

    s1 = {
        "id": "ses_demo_1",
        "titulo": "Consulta uno",
        "motor": "Auto",
        "fecha": (ahora - timedelta(days=1)).strftime("%Y-%m-%d %H:%M"),
        "mensajes": [{"rol": "user", "texto": "hola"}],
    }
    s2 = {
        "id": "ses_demo_2",
        "titulo": "Consulta dos",
        "motor": "Auto",
        "fecha": (ahora - timedelta(days=3)).strftime("%Y-%m-%d %H:%M"),
        "mensajes": [{"rol": "usuario", "texto": "pregunta"}],
    }
    s_prev = {
        "id": "ses_demo_prev",
        "titulo": "Consulta previa",
        "motor": "Auto",
        "fecha": (ahora - timedelta(days=10)).strftime("%Y-%m-%d %H:%M"),
        "mensajes": [{"rol": "user", "texto": "antes"}],
    }
    legado = {
        "id": "legado_historial_anterior",
        "titulo": "Legado",
        "mensajes": [{"rol": "user", "texto": "viejo"} for _ in range(5)],
    }

    (hist_dir / "ses_demo_1.json").write_text(json.dumps(s1), encoding="utf-8")
    (hist_dir / "ses_demo_2.json").write_text(json.dumps(s2), encoding="utf-8")
    (hist_dir / "ses_demo_prev.json").write_text(json.dumps(s_prev), encoding="utf-8")
    (hist_dir / "legado_historial_anterior.json").write_text(json.dumps(legado), encoding="utf-8")

    monkeypatch.setattr(ui_html, "BASE", str(tmp_path))
    monkeypatch.setattr(
        telemetria_motores, "RUTA", str(tmp_path / "estado_motores.json")
    )
    monkeypatch.setattr(telemetria_motores, "_SESION_INICIADA", False)
    monkeypatch.setattr(
        "gestion_radicados.cargar_db", lambda: {"procesos": []}
    )

    stub = _crear_stub_resumen(tmp_path)
    ui_html.HtmlAvatarWindow._resumen(stub)

    assert len(stub.llamadas_js) == 1
    accion, payload = stub.llamadas_js[0]
    assert accion == "resumen"
    assert payload["c7"] == 2
    assert payload["c14"] == 1


def test_novedad_reciente_ventana_24h_node():
    """b) novedadReciente en gemma_ui.html devuelve true <=24h y false a 48h/72h."""
    html = (ROOT / "gemma_ui.html").read_text(encoding="utf-8")
    scripts = re.findall(r"<script[^>]*>([\s\S]*?)</script>", html, flags=re.I)
    js_match = next(s for s in scripts if "function novedadReciente" in s)

    m_f1 = re.search(r"function fechaProcesoValida\([^\n]+", js_match)
    m_f2 = re.search(
        r"function diferenciaDiasProceso\([^)]*\)\s*\{[\s\S]*?\n    \}", js_match
    )
    m_f3 = re.search(
        r"function novedadReciente\([^)]*\)\s*\{[\s\S]*?\n    \}", js_match
    )
    assert m_f1 and m_f2 and m_f3

    harness = "\n".join([
        m_f1.group(0),
        m_f2.group(0),
        m_f3.group(0),
        "const ahora = Date.now();",
        "const iso = (ms) => new Date(ms).toISOString();",
        "const base = { tipoActuacion: 'actuacion', conNovedad: true, estadoActuacion: 'ok' };",
        "const dFmt = (ms) => { const d = new Date(ms); return d.getFullYear() + '-' + String(d.getMonth()+1).padStart(2,'0') + '-' + String(d.getDate()).padStart(2,'0'); };",
        "const out = {",
        "  h20: novedadReciente({ ...base, fechaActuacionISO: iso(ahora - 20*3600*1000), fechaISO: dFmt(ahora - 20*3600*1000) }),",
        "  h48: novedadReciente({ ...base, fechaActuacionISO: iso(ahora - 48*3600*1000), fechaISO: dFmt(ahora - 48*3600*1000) }),",
        "  h72: novedadReciente({ ...base, fechaActuacionISO: iso(ahora - 72*3600*1000), fechaISO: dFmt(ahora - 72*3600*1000) }),",
        "  d2: novedadReciente({ ...base, fechaISO: dFmt(ahora - 48*3600*1000) }),",
        "  d3: novedadReciente({ ...base, fechaISO: dFmt(ahora - 72*3600*1000) }),",
        "};",
        "console.log(JSON.stringify(out));",
    ])
    res = subprocess.run(
        ["node", "-e", harness],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    data = json.loads(res.stdout.strip())
    assert data["h20"] is True
    assert data["h48"] is False
    assert data["h72"] is False
    assert data["d2"] is False
    assert data["d3"] is False


def test_resumen_portal_posible_coincidencia_y_hora_estado_vigilancia(tmp_path, monkeypatch):
    """c) Cuenta posible_coincidencia sin incluir errores y lee ultima_revision de estado_vigilancia.json."""
    procesos = [
        {"activo": True, "estado_consulta": "ok_con_actuaciones", "ultima_revision": "2026-12-20 08:00"},
        {"activo": True, "estado_consulta": "posible_coincidencia", "ultima_revision": "2026-12-20 08:05"},
        {"activo": True, "estado_consulta": "error_portal", "ultima_revision": "2026-12-20 08:10"},
        {"activo": True, "estado_consulta": "reintento_pendiente", "ultima_revision": "2026-12-20 08:12"},
        {"activo": True, "estado_consulta": "revision_parcial", "ultima_revision": "2026-12-20 08:15"},
        {"activo": False, "estado_consulta": "ok", "ultima_revision": "2026-12-25 10:00"},
    ]
    (tmp_path / "estado_vigilancia.json").write_text(
        json.dumps({"ultima_revision": "2026-12-26 04:55"}), encoding="utf-8"
    )
    monkeypatch.setattr(ui_html, "BASE", str(tmp_path))
    monkeypatch.setattr(
        telemetria_motores, "RUTA", str(tmp_path / "estado_motores.json")
    )
    monkeypatch.setattr(telemetria_motores, "_SESION_INICIADA", False)
    monkeypatch.setattr(
        "gestion_radicados.cargar_db", lambda: {"procesos": procesos}
    )

    stub = _crear_stub_resumen(tmp_path)
    ui_html.HtmlAvatarWindow._resumen(stub)

    payload = stub.llamadas_js[0][1]
    assert payload["portal_total"] == 5
    assert payload["portal_ok"] == 2
    assert payload["revision"] == "2026-12-26 04:55"

    # Fallback a max(ultima_revision) cuando estado_vigilancia.json no tiene dato
    (tmp_path / "estado_vigilancia.json").write_text("{}", encoding="utf-8")
    stub.llamadas_js.clear()
    ui_html.HtmlAvatarWindow._resumen(stub)
    payload_fb = stub.llamadas_js[0][1]
    assert payload_fb["revision"] == "2026-12-20 08:15"


def test_telemetria_reinicia_sesion_sin_perder_historial(tmp_path, monkeypatch):
    """d) Reinicia peticiones_sesion al arrancar nueva sesión conservando peticiones_hoy y tokens."""
    ruta_estado = tmp_path / "estado_motores.json"
    hoy_bog = calendario_judicial.hoy_bogota().isoformat()
    estado_previo = telemetria_motores._estado_inicial()
    estado_previo["Gemini"].update({
        "tokens_entrada": 1200,
        "tokens_salida": 800,
        "tokens_totales": 2000,
        "peticiones_hoy": 15,
        "peticiones_sesion": 62,
        "ultimo_dia": hoy_bog,
    })
    ruta_estado.write_text(json.dumps(estado_previo), encoding="utf-8")

    monkeypatch.setattr(telemetria_motores, "RUTA", str(ruta_estado))
    monkeypatch.setattr(telemetria_motores, "_SESION_INICIADA", False)

    st = telemetria_motores.stats("Gemini")
    assert st["peticiones_sesion"] == 0
    assert st["peticiones_hoy"] == 15
    assert st["tokens_totales"] == 2000

    st2 = telemetria_motores.registrar_consumo("Gemini", "hola", "mundo")
    assert st2["peticiones_sesion"] == 1
    assert st2["peticiones_hoy"] == 16
    assert st2["tokens_totales"] > 2000


def test_cambio_motor_y_sin_resumen_null():
    """d/e) Cambiar de motor llama _resumen() y _refrescar_procesos_agenda no envía resumen(null)."""
    src = (ROOT / "ui_html.py").read_text(encoding="utf-8")
    assert 'self._js("resumen", self._resumen())' not in src

    m_ref = re.search(r"def _refrescar_procesos_agenda\(self\):([\s\S]*?)\n    def ", src)
    assert m_ref and "self._resumen()" in m_ref.group(1)

    m_act = re.search(r'elif accion == "motor":([\s\S]*?)\n            elif ', src)
    assert m_act and "self._resumen()" in m_act.group(1)

    m_set = re.search(r"def set_engine\(self, mode, animated=False\):([\s\S]*?)\n    def ", src)
    assert m_set and "self._resumen()" in m_set.group(1)
