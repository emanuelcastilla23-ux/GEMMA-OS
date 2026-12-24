import json
import os
import signal
import subprocess
import sys
import time
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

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

    _revision_en_curso = ui_html.HtmlAvatarWindow._revision_en_curso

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


def test_js_inspeccionar_estado_vacio_clay_y_resultados_nuevos():
    js_src = rr.JS_INSPECCIONAR
    # Verifica selectores y detección de estado vacío Liferay Clay (sin red ni Qt)
    assert "taglib-empty-result-message" in js_src
    assert "c-empty-state-animation" in js_src
    assert "ha\\s+encontrado" in js_src
    assert "search-result-item" in js_src
    assert "search_results_portlet" in js_src
    assert "textoSinVacio" in js_src

    # Simulación con node: DOM vacío Clay que repite el radicado buscado
    node_script = r"""
const rad = '13001400300120240012300';
const emptyText = 'No se ha encontrado ningún resultado. No se ha encontrado ningún resultado para las palabras clave: ' + rad + '.';
const emptyEl = { innerText: emptyText, querySelector: () => null, closest: () => null };
global.window = { location: { href: 'https://portal.test/search?q=' + rad } };
global.document = {
  title: 'Búsqueda - Publicaciones Procesales',
  body: { innerText: 'Publicaciones Procesales\nBúsqueda\n' + emptyText },
  querySelectorAll: (sel) => {
    if (sel.includes('taglib-empty-result-message') && !sel.includes('list-group-item')) return [emptyEl];
    return [];
  },
  querySelector: (sel) => {
    if (sel.includes('taglib-empty-result-message') || sel.includes('c-empty-state-animation')) return emptyEl;
    return null;
  },
};
const fn = """ + js_src + r""";
const resVacio = JSON.parse(fn(rad, [], 'completo', 1));
if (!resVacio.cero_resultados) { console.error('FAIL cero_resultados', resVacio); process.exit(1); }
if (resVacio.raw_rad_hit) { console.error('FAIL raw_rad_hit should be false on empty state', resVacio); process.exit(1); }
if (!resVacio.tiene_ui) { console.error('FAIL tiene_ui', resVacio); process.exit(1); }

// Simulación de resultado con nuevo markup search_results_portlet .sheet .autofit-row
const itemTxt = 'Estado electrónico 15 de diciembre de 2026 Radicado ' + rad;
const linkEl = { innerText: 'Estado electrónico', href: 'https://portal.test/publicacion/1' };
const itemEl = {
  innerText: itemTxt,
  closest: () => null,
  matches: (s) => s.includes('autofit-row'),
  querySelector: (s) => (s === 'a[href]' ? linkEl : null),
};
global.document = {
  title: 'Búsqueda - Publicaciones Procesales',
  body: { innerText: 'Publicaciones Procesales\n1 resultado\n' + itemTxt },
  querySelectorAll: (sel) => (sel.includes('autofit-row') ? [itemEl] : []),
  querySelector: (sel) => (sel.includes('search_results_portlet') ? {} : null),
};
const resItem = JSON.parse(fn(rad, [], 'completo', 1));
if (resItem.cero_resultados) { console.error('FAIL should not be empty', resItem); process.exit(1); }
if (resItem.items.length !== 1 || !resItem.items[0].largo) { console.error('FAIL item extract', resItem); process.exit(1); }
console.log('OK_NODE_JS_INSPECCIONAR');
"""
    res = subprocess.run(["node", "-e", node_script], capture_output=True, text=True, timeout=15)
    assert res.returncode == 0, f"stderr={res.stderr} stdout={res.stdout}"
    assert "OK_NODE_JS_INSPECCIONAR" in res.stdout


def test_topes_timeout_y_reintentos_fase_portal():
    assert rr.TIMEOUT_FASE_PORTAL_S <= 30
    assert rr.MAX_REINTENTOS_FASE_PORTAL <= 1
    assert rr.TIMEOUT_BUSQUEDA_VIVA_MS <= 30000
    assert rr.TIMEOUT_MAX_PORTAL_S == 90


def test_revision_en_curso_desacoplado_de_procesos_y_boton_cancelar(monkeypatch):
    proc = _FakeQProcess(pid=4444, corriendo=True, wait_ok=True)
    win = _FakeVentana(proc=proc)
    assert win._revision_en_curso() is True

    # Si ya hay revisión activa, _revisar_formatos emite revision_en_curso(True)
    win._revisar_formatos({"001": "auto"})
    assert ("revision_en_curso", (True,)) in win.eventos_js

    # Al cancelar emite revision_en_curso(False)
    monkeypatch.setattr(os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(os, "killpg", lambda _pgid, _sig: None)
    win._cancelar_revision()
    assert win._revision_en_curso() is False
    assert ("revision_en_curso", (False,)) in win.eventos_js

    # Verificar que en gemma_ui.html g.procesos NO apaga ocupado ni elimina #cancelarRevisionBtn
    html = (Path(ui_html.BASE) / "gemma_ui.html").read_text(encoding="utf-8")
    assert "revision_en_curso" in html
    assert "cancelarRevisionBtn" in html

    bloque = html[html.index("// ---- ¿Cómo revisar proceso?"):html.index("document.getElementById('icsBtn')")]
    idx_proc_hook = bloque.index("g.procesos = function")
    idx_rev_hook = bloque.index("g.revision_en_curso = function")
    sub_proc = bloque[idx_proc_hook:idx_rev_hook]
    assert "ocupado = false" not in sub_proc
    assert "clearTimeout(timerRev)" not in sub_proc
    assert "ocupado = !!activo" in bloque[idx_rev_hook:]


def test_cortocircuito_portal_caido_y_presupuesto_proceso(monkeypatch, tmp_path):
    assert rr.PRESUPUESTO_PROCESO_S == 45
    assert rr._presupuesto_proceso_s() == 45.0
    monkeypatch.setenv(rr.ENV_PRESUPUESTO_PROCESO_S, "12")
    assert rr._presupuesto_proceso_s() == 12.0
    monkeypatch.delenv(rr.ENV_PRESUPUESTO_PROCESO_S, raising=False)

    monkeypatch.setenv(
        rr.bitacora_ejecucion.ENV_BITACORA_RUTA,
        str(tmp_path / "bitacora_cortocircuito.jsonl"),
    )

    llamadas = []

    def fake_http_get_bytes(url, opener=None, timeout=None, servicio="", operacion="", max_intentos=1):
        llamadas.append((url, timeout, operacion))
        raise TimeoutError("portal sin respuesta simulado")

    monkeypatch.setattr(rr.resiliencia, "http_get_bytes", fake_http_get_bytes)

    # 1) _http_get_bytes acota timeout al presupuesto restante y corta si se agota
    ahora = time.time()
    with pytest.raises(rr.resiliencia.ErrorServicioTimeout):
        rr._http_get_bytes(
            object(),
            "https://portal.invalid/search?q=1",
            timeout=25,
            reintentos=2,
            esperas_reintento=(1.0, 1.0),
            sleep_fn=lambda _s: None,
            deadline_pared=ahora + 3.0,
        )
    assert len(llamadas) == 1
    assert llamadas[0][2] == "portal_publicaciones_get"
    assert llamadas[0][1] <= 3.1

    # Con presupuesto vencido, ni siquiera invoca opener/portal_publicaciones_get
    llamadas.clear()
    with pytest.raises(rr.resiliencia.ErrorServicioTimeout):
        rr._http_get_bytes(
            object(),
            "https://portal.invalid/search?q=2",
            timeout=25,
            reintentos=1,
            sleep_fn=lambda _s: None,
            deadline_pared=ahora - 1.0,
        )
    assert llamadas == []

    # 2) Cortocircuito en consultar_corto_portal_acotado: falla 1 vez en portal_publicaciones_get
    #    y marca cache_portal["portal_caido"], bloqueando consultas secundarias y revisar_estados_por_despacho
    llamadas.clear()
    cache_portal = {"inicio_html": None, "catalogo_despachos": None, "pdfs": {}}
    proc = {
        "radicado": "13001400300120240012300",
        "nombre": "CASO SINTETICO CORTOCIRCUITO",
        "despacho": "JUZGADO 01 CIVIL MUNICIPAL DE CARTAGENA",
        "activo": True,
    }
    res_corto = rr.consultar_corto_portal_acotado(
        proc,
        "2026-12-01",
        "https://portal.invalid/web/publicaciones-procesales/inicio",
        cache_portal,
        deadline_pared=time.time() + 10.0,
    )
    assert res_corto["ok"] is False
    assert res_corto["portal_caido"] is True
    assert rr.MSG_PORTAL_CAIDO.lower() in res_corto["error"].lower()
    assert "formato html" not in res_corto["error"].lower()
    # Cortocircuito inmediato: solo 1 intento en portal_publicaciones_get (timeout acotado <= 10s), sin reintentos extra
    assert len(llamadas) == 1
    assert all(t <= 10.1 for _, t, _ in llamadas)
    assert cache_portal.get("portal_caido")

    # Segunda llamada con el mismo cache_portal no realiza ninguna petición HTTP adicional
    llamadas_tras_caida = len(llamadas)
    res_corto_2 = rr.consultar_corto_portal_acotado(
        proc,
        "2026-12-01",
        "https://portal.invalid/web/publicaciones-procesales/inicio",
        cache_portal,
        deadline_pared=time.time() + 10.0,
    )
    assert res_corto_2["ok"] is False
    assert res_corto_2["portal_caido"] is True
    assert len(llamadas) == llamadas_tras_caida

    # revisar_estados_por_despacho tampoco hace llamadas tras cortocircuito
    res_desp = rr.revisar_estados_por_despacho(
        [proc],
        url_inicio="https://portal.invalid/web/publicaciones-procesales/inicio",
        cache_portal=cache_portal,
        deadline_pared=time.time() + 10.0,
    )
    assert res_desp["soportado"] is False
    assert len(llamadas) == llamadas_tras_caida


def test_portal_caido_en_fase_largo_omite_revision_despacho(monkeypatch):
    class _FakeSignal:
        def __init__(self):
            self._cbs = []

        def connect(self, cb):
            self._cbs.append(cb)

        def disconnect(self, cb):
            if cb in self._cbs:
                self._cbs.remove(cb)

    class _FakeProfile:
        class HttpCacheType:
            MemoryHttpCache = 0

        class PersistentCookiesPolicy:
            NoPersistentCookies = 0

        def setHttpCacheType(self, _t):
            pass

        def setPersistentCookiesPolicy(self, _p):
            pass

    class _FakePage:
        def __init__(self, _profile):
            self.loadFinished = _FakeSignal()

        def load(self, _url):
            raise AssertionError("No debe cargar URL cuando presupuesto ya venció en fase=largo")

    class _FakeApp:
        @staticmethod
        def instance():
            return _FakeApp()

        def exec(self):
            return 0

        def quit(self):
            pass

    llamadas_despacho = []
    monkeypatch.setenv("RAMA_URL_TEST", "https://portal.invalid/search")
    monkeypatch.setattr(rr, "QApplication", _FakeApp)
    monkeypatch.setattr(rr, "QWebEngineProfile", _FakeProfile)
    monkeypatch.setattr(rr, "QWebEnginePage", _FakePage)
    monkeypatch.setattr(rr, "_destruir_webengine", lambda *a, **kw: None)
    monkeypatch.setattr(
        rr,
        "revisar_estados_por_despacho",
        lambda *a, **kw: llamadas_despacho.append((a, kw)) or {"por_radicado": {}, "errores_por_radicado": {}},
    )
    monkeypatch.setattr(rr, "_presupuesto_proceso_s", lambda *_a, **_kw: 0.0)
    monkeypatch.setattr(rr, "QTimer", type("_FakeTimerCls", (), {
        "singleShot": staticmethod(lambda ms, fn: fn() if (fn and ms < 60000) else None),
        "__init__": lambda self: None,
        "setInterval": lambda self, _ms: None,
        "timeout": _FakeSignal(),
        "start": lambda self: None,
        "stop": lambda self: None,
    }))

    proc = {
        "radicado": "13001400300120240012300",
        "nombre": "CASO SINTETICO FASE LARGO",
        "despacho": "JUZGADO 01 CIVIL MUNICIPAL DE CARTAGENA",
        "activo": True,
    }
    res = rr.consultar_todos(
        [proc],
        max_simultaneas=1,
        incluir_revision_despacho=True,
        presupuesto_proceso_s=0.0,
    )

    assert "13001400300120240012300" in res
    assert res["13001400300120240012300"]["estado"] == "error_portal"
    assert llamadas_despacho == []


class _FakeQProcessStateCierre:
    NotRunning = 0
    Running = 2


class _FakeExitStatusCierre:
    NormalExit = 0
    CrashExit = 1


class _FakeQProcessCierre:
    ProcessState = _FakeQProcessStateCierre
    ExitStatus = _FakeExitStatusCierre

    def __init__(self, stdout="", stderr="", exit_code=0, exit_status=0, state=0):
        self._stdout = stdout.encode("utf-8") if isinstance(stdout, str) else stdout
        self._stderr = stderr.encode("utf-8") if isinstance(stderr, str) else stderr
        self._exit_code = exit_code
        self._exit_status = exit_status
        self._state = state

    def state(self):
        return self._state

    def readAllStandardOutput(self):
        return self._stdout

    def readAllStandardError(self):
        return self._stderr

    def exitCode(self):
        return self._exit_code

    def exitStatus(self):
        return self._exit_status


def _crear_win_cierre(proc, es_manual=False):
    win = types.SimpleNamespace()
    win._vig_proc = proc
    win._vig_manual = es_manual
    win._vig_inicio_pared = 1000.0
    win._watchdog_detenido = False
    win._js_eventos = []
    win._notifs_escritorio = []

    def _detener():
        win._watchdog_detenido = True

    def _js(tipo, *args):
        win._js_eventos.append((tipo, args))

    def _notif(titulo, cuerpo):
        win._notifs_escritorio.append((titulo, cuerpo))
        return None

    win._detener_watchdog_vig = _detener
    win._limite_pared_vigilancia = lambda: 600.0
    win._lista_procesos = lambda: []
    win._sincronizar_aviso_vigilancia = lambda info: None
    win._iniciar_reproceso_ocr = lambda modo="auto": None
    win._js = _js
    win._notificar_escritorio_async = _notif
    win._vigilancia_fin = lambda p: ui_html.HtmlAvatarWindow._vigilancia_fin(win, p)
    win._vigilancia_watchdog_tick = lambda: ui_html.HtmlAvatarWindow._vigilancia_watchdog_tick(win)
    return win


def test_watchdog_not_running_delega_a_vigilancia_fin_sin_duplicar(monkeypatch):
    monkeypatch.setattr(ui_html, "QProcess", _FakeQProcessCierre)
    monkeypatch.setattr(ui_html, "evaluar_aviso_ocr_pendientes", lambda info: {"cantidad": 0})
    monkeypatch.setattr(ui_html.time, "time", lambda: 1005.0)

    info = {"ok": True, "errores_portal": 0, "total_revisados": 3, "hallazgos": []}
    salida = "__VIGILANCIA__" + json.dumps(info) + "\n__HALLAZGOS__[]\n"
    proc = _FakeQProcessCierre(stdout=salida, state=_FakeQProcessStateCierre.NotRunning)
    win = _crear_win_cierre(proc, es_manual=False)

    # El watchdog detecta NotRunning antes de que llegue la señal finished.
    win._vigilancia_watchdog_tick()
    assert win._vig_proc is None
    assert win._watchdog_detenido is True

    toasts = [args for tipo, args in win._js_eventos if tipo == "toast"]
    assert len(toasts) == 1
    assert "3 proceso(s)" in toasts[0][0]
    assert len(win._notifs_escritorio) == 1

    # Una señal finished tardía no debe duplicar ni toast ni notificación de escritorio.
    win._vigilancia_fin(proc)
    toasts_despues = [args for tipo, args in win._js_eventos if tipo == "toast"]
    assert len(toasts_despues) == 1
    assert len(win._notifs_escritorio) == 1


@pytest.mark.parametrize("es_manual", [False, True])
def test_cierre_limpio_cero_novedades_emite_toast_y_notificacion(monkeypatch, es_manual):
    monkeypatch.setattr(ui_html, "QProcess", _FakeQProcessCierre)
    monkeypatch.setattr(ui_html, "evaluar_aviso_ocr_pendientes", lambda info: {"cantidad": 0})

    info = {"ok": True, "errores_portal": 0, "total_revisados": 5, "hallazgos": []}
    salida = "__VIGILANCIA__" + json.dumps(info) + "\n__HALLAZGOS__[]\n"
    proc = _FakeQProcessCierre(stdout=salida, state=_FakeQProcessStateCierre.NotRunning)
    win = _crear_win_cierre(proc, es_manual=es_manual)

    win._vigilancia_fin(proc)

    toasts = [args for tipo, args in win._js_eventos if tipo == "toast"]
    assert len(toasts) == 1
    assert "5 proceso(s)" in toasts[0][0]
    assert len(win._notifs_escritorio) == 1
    assert "sin novedades nuevas" in win._notifs_escritorio[0][1]


def test_cierre_con_hallazgos_no_duplica_notificacion_escritorio(monkeypatch):
    monkeypatch.setattr(ui_html, "QProcess", _FakeQProcessCierre)
    monkeypatch.setattr(ui_html, "evaluar_aviso_ocr_pendientes", lambda info: {"cantidad": 0})

    fake_persistencia = types.SimpleNamespace(actualizar_json_atomico=MagicMock())
    monkeypatch.setitem(sys.modules, "persistencia_json", fake_persistencia)

    hallazgos = [{"radicado": "13001310300120260000100", "nombre": "Proceso Demo"}]
    info = {"ok": True, "errores_portal": 0, "hallazgos": hallazgos}
    salida = "__VIGILANCIA__" + json.dumps(info) + "\n__HALLAZGOS__" + json.dumps(hallazgos) + "\n"
    proc = _FakeQProcessCierre(stdout=salida, state=_FakeQProcessStateCierre.NotRunning)
    win = _crear_win_cierre(proc, es_manual=False)

    win._vigilancia_fin(proc)

    toasts = [args for tipo, args in win._js_eventos if tipo == "toast"]
    assert len(toasts) == 1
    assert "Novedad: Proceso Demo" in toasts[0][0]
    # Con hallazgos_nuevos > 0 vigilancia_fondo ya notificó; ui_html no debe duplicar.
    assert len(win._notifs_escritorio) == 0


def test_explicar_error_externo_clasifica_y_sanitiza():
    # Timeout
    t = vf.explicar_error_externo("HTTPSConnectionPool: Read timed out (read timeout=30)")
    assert "tiempo de espera agotado" in t.lower()
    assert "rama judicial" in t.lower()

    # DNS / sin red / conexión rechazada
    r = vf.explicar_error_externo("[Errno -2] Name or service not known: getaddrinfo failed")
    assert "sin conexión" in r.lower() or "servidor inaccesible" in r.lower()

    # HTTP 5xx
    for code in ("500", "502", "503", "504"):
        s = vf.explicar_error_externo(f"HTTP {code} Bad Gateway")
        assert f"HTTP {code}" in s
        assert "error temporal del servidor" in s.lower()

    # HTTP 403 / 429
    for code in ("403", "429"):
        l = vf.explicar_error_externo(f"Respuesta HTTP {code}")
        assert "rechazó o limitó" in l.lower()
        assert code in l

    # Error de formato / parseo HTML
    h = vf.explicar_error_externo("BeautifulSoup parse error: html distinto sin selector")
    assert "página distinta" in h.lower()
    assert "actuaciones" in h.lower()

    # Cancelación manual
    c = vf.explicar_error_externo("", estado="cancelada")
    assert "cancelada manualmente" in c.lower()

    # Parcial sin causa específica
    p = vf.explicar_error_externo("", estado="parcial")
    assert "parcial" in p.lower()

    # Fallback sanitizado: sin traceback, sin rutas /home/, nunca solo "Error externo"
    fb = vf.explicar_error_externo(
        'Traceback (most recent call last):\n  File "/home/usuario/app/x.py", line 42, in run\nRuntimeError: Error raro del gateway'
    )
    assert "Traceback" not in fb
    assert "/home/" not in fb
    assert fb.strip().lower() != "error externo"
    assert "Error raro del gateway" in fb

    fb_vacio = vf.explicar_error_externo("Error externo")
    assert fb_vacio.strip().lower() != "error externo"
    assert "rama judicial" in fb_vacio.lower()


def test_obtener_revisiones_recientes_compatibilidad_y_orden(tmp_path):
    ruta = tmp_path / "bitacora_ejecucion.jsonl"
    entradas = [
        # Línea no relacionada (debe ignorarse)
        {"ts": "2026-12-24T10:00:00Z", "nivel": "INFO", "modulo": "otro", "evento": "info", "mensaje": "ruido"},
        # 1. Antigua sin campos nuevos (ok)
        {"ts": "2026-12-24T11:00:00Z", "nivel": "INFO", "modulo": "vigilancia_rama", "evento": "ciclo_vigilancia",
         "mensaje": "Ciclo vigilancia completado: activos=5, novedades=0, no_confirmadas=0, parciales=0",
         "contexto": {"revisar_ok": True, "degradado": False, "errores_portal": 0}},
        # 2. Antigua sin campos nuevos (WARN -> parcial)
        {"ts": "2026-12-24T12:00:00Z", "nivel": "WARN", "modulo": "vigilancia_rama", "evento": "ciclo_vigilancia",
         "mensaje": "Ciclo vigilancia completado: activos=5, novedades=0, no_confirmadas=2, parciales=1",
         "contexto": {"revisar_ok": True, "degradado": True, "errores_portal": 2, "causa_real": "Read timed out"}},
        # 3. Antigua sin campos nuevos (ERROR -> error_externo)
        {"ts": "2026-12-24T13:00:00Z", "nivel": "ERROR", "modulo": "vigilancia_rama", "evento": "ciclo_vigilancia",
         "mensaje": "Ciclo vigilancia completado: activos=5, novedades=0, no_confirmadas=5, parciales=0",
         "contexto": {"revisar_ok": False, "errores_portal": 5, "causa_real": "HTTP 503 Service Unavailable"}},
        # 4. Nueva con campos nuevos (novedades)
        {"ts": "2026-12-24T14:00:00Z", "nivel": "INFO", "modulo": "vigilancia_rama", "evento": "ciclo_vigilancia",
         "mensaje": "Ciclo vigilancia completado: activos=5, novedades=1, no_confirmadas=0, parciales=0",
         "contexto": {"estado_revision": "novedades", "activos": 5, "novedades": 1, "no_confirmadas": 0,
                      "explicacion": "Revisión completada con 1 novedad(es) en 5 proceso(s)."}},
        # 5. Nueva con campos nuevos (parcial)
        {"ts": "2026-12-24T15:00:00Z", "nivel": "WARN", "modulo": "vigilancia_rama", "evento": "ciclo_vigilancia",
         "mensaje": "Ciclo vigilancia completado: activos=5, novedades=0, no_confirmadas=2, parciales=1",
         "contexto": {"estado_revision": "parcial", "activos": 5, "novedades": 0, "no_confirmadas": 2,
                      "explicacion": "El portal de la Rama Judicial tardó demasiado en responder (tiempo de espera agotado)."}},
        # 6. Más reciente (error_externo)
        {"ts": "2026-12-24T16:00:00Z", "nivel": "ERROR", "modulo": "vigilancia_rama", "evento": "ciclo_vigilancia",
         "mensaje": "Ciclo vigilancia completado: activos=5, novedades=0, no_confirmadas=5, parciales=0",
         "contexto": {"estado_revision": "error_externo", "activos": 5, "novedades": 0, "no_confirmadas": 5,
                      "explicacion": "No se pudo conectar con el portal de la Rama Judicial (sin conexión a internet o servidor inaccesible)."}},
    ]
    ruta.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in entradas) + "\n", encoding="utf-8")

    res = ui_html.obtener_revisiones_recientes(ruta_bitacora=str(ruta), limite=5)
    assert len(res) == 5
    # Orden: más reciente primero (16:00 -> 15:00 -> 14:00 -> 13:00 -> 12:00)
    assert [r["estado"] for r in res] == ["error_externo", "parcial", "novedades", "error_externo", "parcial"]
    assert res[0]["ts"] == "2026-12-24T16:00:00Z"
    assert "sin conexión" in res[0]["explicacion"].lower()
    assert res[1]["verificados"] == 3
    assert res[1]["no_confirmadas"] == 2
    assert "tiempo de espera" in res[1]["explicacion"].lower()
    assert res[3]["ts"] == "2026-12-24T13:00:00Z"
    assert "HTTP 503" in res[3]["explicacion"]
    assert res[4]["ts"] == "2026-12-24T12:00:00Z"
    assert "tiempo de espera" in res[4]["explicacion"].lower()


def test_sanitizar_y_explicar_error_externo_redacta_secretos():
    muestra = (
        "Fallo raro con Authorization: Bearer sk-secret-token-999 "
        "api_key=MYSECRET123 token:abc123xyz password=\"clave_privada\" secret=topsecret"
    )
    secretos = ("sk-secret-token-999", "MYSECRET123", "abc123xyz", "clave_privada", "topsecret")

    limpio = vf._sanitizar_error_externo(muestra)
    explicacion = vf.explicar_error_externo(muestra)

    for s in secretos:
        assert s not in limpio
        assert s not in explicacion
    assert "[REDACTED]" in limpio
    assert "[REDACTED]" in explicacion



