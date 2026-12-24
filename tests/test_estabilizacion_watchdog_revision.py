import os
import signal
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QProcess

import revisar_rama as rr
import ui_html
import vigilancia_fondo as vf
import vigilancia_rama as vr


class _FakeTimer:
    def __init__(self):
        self.activo = False
        self.detenido = 0

    def start(self):
        self.activo = True

    def stop(self):
        self.activo = False
        self.detenido += 1


class _FakeQProcess:
    def __init__(self, pid=4321, corriendo=True, wait_ok=True):
        self._pid = pid
        self._corriendo = corriendo
        self._wait_ok = wait_ok
        self.terminated = 0
        self.killed = 0

    def state(self):
        return QProcess.ProcessState.Running if self._corriendo else QProcess.ProcessState.NotRunning

    def processId(self):
        return self._pid

    def terminate(self):
        self.terminated += 1
        self._corriendo = False

    def kill(self):
        self.killed += 1
        self._corriendo = False

    def waitForFinished(self, _ms):
        if self._wait_ok:
            self._corriendo = False
        return self._wait_ok


class _FakeVentana:
    VIGILANCIA_MAX_PARED_S = 900.0
    VIGILANCIA_WATCHDOG_MS = 5000

    _limite_pared_vigilancia = ui_html.HtmlAvatarWindow._limite_pared_vigilancia
    _detener_watchdog_vig = ui_html.HtmlAvatarWindow._detener_watchdog_vig
    _terminar_vig_proc = ui_html.HtmlAvatarWindow._terminar_vig_proc
    _vigilancia_watchdog_tick = ui_html.HtmlAvatarWindow._vigilancia_watchdog_tick
    _vigilancia_error = ui_html.HtmlAvatarWindow._vigilancia_error
    _vigilancia_fin = ui_html.HtmlAvatarWindow._vigilancia_fin
    _cancelar_revision = ui_html.HtmlAvatarWindow._cancelar_revision
    _revisar_formatos = ui_html.HtmlAvatarWindow._revisar_formatos

    def __init__(self, proc=None):
        self._vig_proc = proc
        self._vig_manual = True
        self._vig_inicio_pared = 1000.0
        self._vig_timer = _FakeTimer()
        self._vig_watchdog = _FakeTimer()
        self.eventos_js = []
        self.ticks = 0

    def _js(self, fn, *args):
        self.eventos_js.append((fn, args))

    def _lista_procesos(self):
        return []

    def _guardar_formatos(self, mapa):
        return True

    def _vigilancia_tick(self):
        self.ticks += 1


def test_watchdog_corta_tras_suspension_de_reloj_pared(monkeypatch):
    proc = _FakeQProcess(pid=5678, corriendo=True, wait_ok=True)
    win = _FakeVentana(proc=proc)
    win._vig_inicio_pared = 1000.0
    win._vig_watchdog.start()

    señales = []
    monkeypatch.setattr(os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(os, "killpg", lambda pgid, sig: señales.append((pgid, sig)))
    # Reloj monotónico casi no avanza (simula suspensión), pero time.time() salta > 900s
    monkeypatch.setattr(ui_html.time, "monotonic", lambda: 10.0)
    monkeypatch.setattr(ui_html.time, "time", lambda: 2000.0)

    win._vigilancia_watchdog_tick()

    assert win._vig_proc is None
    assert win._vig_manual is False
    assert win._vig_inicio_pared is None
    assert win._vig_watchdog.activo is False
    if os.name != "nt":
        assert (5678, signal.SIGTERM) in señales
    toasts = [args[0] for fn, args in win.eventos_js if fn == "toast"]
    assert any("límite de tiempo" in t or "suspendido" in t for t in toasts)


def test_watchdog_escala_a_sigkill_si_no_termina(monkeypatch):
    proc = _FakeQProcess(pid=6789, corriendo=True, wait_ok=False)
    win = _FakeVentana(proc=proc)
    win._vig_inicio_pared = 100.0

    señales = []
    monkeypatch.setattr(os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(os, "killpg", lambda pgid, sig: señales.append((pgid, sig)))
    monkeypatch.setattr(ui_html.time, "time", lambda: 1200.0)

    win._vigilancia_watchdog_tick()

    assert win._vig_proc is None
    if os.name != "nt":
        assert (6789, signal.SIGTERM) in señales
        assert (6789, signal.SIGKILL) in señales


def test_error_occurred_limpia_estado_y_permite_reintentar():
    proc = _FakeQProcess(pid=2222, corriendo=True)
    win = _FakeVentana(proc=proc)
    win._vig_watchdog.start()

    win._vigilancia_error(proc, QProcess.ProcessError.FailedToStart)

    assert win._vig_proc is None
    assert win._vig_manual is False
    assert win._vig_inicio_pared is None
    assert win._vig_watchdog.activo is False

    win._revisar_formatos({"001": "auto"})
    assert win.ticks == 1
    toasts = [args[0] for fn, args in win.eventos_js if fn == "toast"]
    assert not any("Ya hay una revisión en curso" in t for t in toasts)


def test_cancelar_revision_y_boton_en_html(monkeypatch):
    proc = _FakeQProcess(pid=3333, corriendo=True, wait_ok=True)
    win = _FakeVentana(proc=proc)
    win._vig_watchdog.start()

    señales = []
    monkeypatch.setattr(os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(os, "killpg", lambda pgid, sig: señales.append((pgid, sig)))

    win._cancelar_revision()

    assert win._vig_proc is None
    assert win._vig_manual is False
    assert win._vig_inicio_pared is None
    assert win._vig_watchdog.activo is False
    if os.name != "nt":
        assert (3333, signal.SIGTERM) in señales
    toasts = [args[0] for fn, args in win.eventos_js if fn == "toast"]
    assert "Revisión cancelada" in toasts

    ruta_html = Path(ui_html.BASE) / "gemma_ui.html"
    html = ruta_html.read_text(encoding="utf-8")
    assert "Cancelar revisión" in html
    assert "Iniciar revisión" in html
    assert "cancelar_revision" in html

    ruta_ui = Path(ui_html.BASE) / "ui_html.py"
    py = ruta_ui.read_text(encoding="utf-8")
    assert 'accion == "cancelar_revision"' in py


def test_ciclo_vigilancia_corta_reintentos_por_presupuesto_pared(monkeypatch, tmp_path):
    monkeypatch.setattr(vr, "RUTA_JSON", str(tmp_path / "radicados.json"))
    monkeypatch.setattr(vr, "RUTA_ESTADO", str(tmp_path / "estado_vigilancia.json"))
    monkeypatch.setattr(vr, "cargar_procesos", lambda: [
        {"radicado": "001", "nombre": "Demo", "despacho": "J1", "estado_consulta": "error_portal", "fallos_consecutivos": 1}
    ])
    monkeypatch.setattr(vr, "_persistir_estado_vigilancia", lambda e: {
        **e,
        "excel_generado": "",
        "total_excel": 0,
        "con_novedad_excel": 0,
        "resumen_excel": {},
    })

    reloj = {"t": 100.0}
    llamadas = []

    def fake_time():
        return reloj["t"]

    def fake_ejecutar(nombre_script, args=None, timeout=240, deadline_pared=None):
        llamadas.append((nombre_script, list(args or []), timeout, deadline_pared))
        # Simula que la primera ejecución consumió casi todo el presupuesto de pared
        reloj["t"] += 15.0
        return False, "timeout simulado"

    monkeypatch.setattr(vr.time, "time", fake_time)
    monkeypatch.setattr(vr, "_ejecutar_script", fake_ejecutar)

    vr._ciclo_vigilancia_bloqueado(
        notificar=False,
        esperas_reintento_ciclo=(120, 300),
        sleep_fn=lambda _s: None,
        presupuesto_pared_s=10.0,
    )

    # Debe ejecutarse solo la primera vez y cortar toda la cadena de reintentos
    assert len(llamadas) == 1
    assert llamadas[0][0] == "revisar_rama.py"
    assert llamadas[0][3] == pytest.approx(110.0)


def test_ejecutar_comando_corta_por_reloj_pared_con_killpg(monkeypatch):
    class _FakeSubproc:
        def __init__(self, *a, **kw):
            self.pid = 7777
            self.stdout = None
            self.stderr = None
            self._rc = None

        def poll(self):
            return self._rc

        def terminate(self):
            self._rc = -15

        def kill(self):
            self._rc = -9

        def wait(self, timeout=None):
            return self._rc

    señales = []
    pasos = {"n": 0}
    mono = {"t": 1.0}

    def fake_time():
        pasos["n"] += 1
        return 100.0 if pasos["n"] <= 1 else 2000.0

    def fake_monotonic():
        mono["t"] += 0.2
        return mono["t"]

    monkeypatch.setattr(vr.subprocess, "Popen", _FakeSubproc)
    monkeypatch.setattr(os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(os, "killpg", lambda pgid, sig: señales.append((pgid, sig)))
    monkeypatch.setattr(vr.time, "time", fake_time)
    monkeypatch.setattr(vr.time, "monotonic", fake_monotonic)
    monkeypatch.setattr(vr.time, "sleep", lambda _s: None)

    with pytest.raises(subprocess.TimeoutExpired):
        vr._ejecutar_comando_con_reloj_pared(
            ["python", "revisar_rama.py"],
            timeout_s=720.0,
            deadline_pared=150.0,
        )

    if os.name != "nt":
        assert (7777, signal.SIGTERM) in señales


def test_revisar_estados_por_despacho_respeta_deadline_pared(monkeypatch):
    monkeypatch.setattr(rr, "_crear_opener_portal", lambda: object())
    monkeypatch.setattr(
        rr,
        "_agrupar_procesos_por_despacho",
        lambda procesos, url_ini, cache_portal, opener: [
            {"filtros": {"cods_despacho": ["100"]}, "procesos": procesos}
        ],
    )
    http_llamadas = []
    monkeypatch.setattr(
        rr,
        "_http_get_bytes",
        lambda *a, **k: (http_llamadas.append(1) or b""),
    )

    res = rr.revisar_estados_por_despacho(
        [{"radicado": "08001400300120240000100", "despacho": "Juzgado 1", "activo": True}],
        url_inicio="https://portal.invalid/inicio",
        cache_portal={"inicio_html": None, "catalogo_despachos": None, "pdfs": {}},
        deadline_pared=time.time() - 1.0,
    )

    assert http_llamadas == []
    assert res["truncado"] is True
    assert res["parcial"] is True
    assert "08001400300120240000100" in res["errores_por_radicado"]


def test_vigilancia_fondo_sigterm_termina_hijo(monkeypatch):
    llamado = {"ok": False}
    monkeypatch.setattr(
        vf,
        "vr",
        SimpleNamespace(terminar_proceso_activo=lambda: llamado.__setitem__("ok", True)),
    )
    with pytest.raises(SystemExit) as exc:
        vf._manejador_sigterm(signal.SIGTERM, None)
    assert exc.value.code == 143
    assert llamado["ok"] is True


def test_orden_sigkill_padre_supera_gracia_hijo(monkeypatch):
    esperas_ms = []

    class _ProcConEspera(_FakeQProcess):
        def waitForFinished(self, ms):
            esperas_ms.append(ms)
            return super().waitForFinished(ms)

    proc = _ProcConEspera(pid=8888, corriendo=True, wait_ok=False)
    win = _FakeVentana(proc=proc)
    monkeypatch.setattr(os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(os, "killpg", lambda _pgid, _sig: None)

    win._terminar_vig_proc(proc)
    assert esperas_ms and esperas_ms[0] >= 2500

    gracia_usada = []
    monkeypatch.setattr(vr, "_PROC_ACTIVO", object())
    monkeypatch.setattr(
        vr,
        "_terminar_grupo_proceso",
        lambda _p, gracia_s=1.5: gracia_usada.append(gracia_s),
    )
    vr.terminar_proceso_activo()
    assert gracia_usada and gracia_usada[0] <= 0.8
    assert (esperas_ms[0] / 1000.0) > gracia_usada[0]


def test_senales_tardias_tras_cancelar_o_watchdog_no_disparan_toasts():
    proc_viejo = _FakeQProcess(pid=9999, corriendo=False)
    win = _FakeVentana(proc=None)
    win._vig_manual = True
    win._vig_inicio_pared = 123.0

    win._vigilancia_error(proc_viejo, QProcess.ProcessError.Crashed)
    win._vigilancia_fin(proc_viejo)

    assert win.eventos_js == []
    assert win._vig_proc is None
    assert win._vig_manual is True
    assert win._vig_inicio_pared == 123.0
