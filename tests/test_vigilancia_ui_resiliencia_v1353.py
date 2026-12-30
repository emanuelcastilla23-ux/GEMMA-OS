import json
from types import SimpleNamespace

from PySide6.QtCore import QProcess

import ui_html
import vigilancia_fondo as vf


RAD_SYN_1 = "99001000000000000000001"
RAD_SYN_2 = "99001000000000000000002"
RAD_SYN_3 = "99001000000000000000003"


class _TimerFalso:
    def __init__(self):
        self.activo = False
        self.intervalos = []
        self.single_shot = False
        self.detenido = 0

    def setSingleShot(self, val):
        self.single_shot = bool(val)

    def start(self, ms=None):
        self.activo = True
        self.intervalos.append(ms)

    def stop(self):
        self.activo = False
        self.detenido += 1


class _ProcFalso:
    def __init__(self, stdout_txt="", stderr_txt="", exit_code=0, exit_status=QProcess.ExitStatus.NormalExit):
        self._stdout = stdout_txt
        self._stderr = stderr_txt
        self._exit_code = exit_code
        self._exit_status = exit_status
        self.iniciado_con = None

    def readAllStandardOutput(self):
        return self._stdout.encode("utf-8")

    def readAllStandardError(self):
        return self._stderr.encode("utf-8")

    def exitStatus(self):
        return self._exit_status

    def exitCode(self):
        return self._exit_code

    def state(self):
        return QProcess.ProcessState.NotRunning


def _crear_ventana_falsa():
    v = ui_html.HtmlAvatarWindow.__new__(ui_html.HtmlAvatarWindow)
    v._vig_proc = None
    v._vig_inicio_pared = None
    v._vig_manual = False
    v._vig_reintento_pendientes = []
    v._vig_reintento_usado = False
    v._vig_en_reintento_selectivo = False
    v._vig_pendientes_ui = []
    v._vig_reintento_timer = _TimerFalso()
    v._vig_watchdog = _TimerFalso()
    v._vig_timer = _TimerFalso()
    v._eventos_js = []
    v._js = lambda fn, *args: v._eventos_js.append((fn, args))
    v._lista_procesos = lambda: []
    v._sincronizar_aviso_vigilancia = lambda _info: {"mostrar": False}
    v._detener_watchdog_vig = lambda: None
    v._notificar_sonido_revision = lambda con_novedades=False: None
    v._notificar_escritorio_async = lambda *args, **kwargs: None
    v._resumen_llamadas = 0

    def _resumen_fake():
        v._resumen_llamadas += 1

    v._resumen = _resumen_fake
    return v


def test_formatear_resumen_fuentes_discriminado_y_legacy(tmp_path):
    # Publicaciones OK + CPNU 503 (sin listar radicados de publicaciones)
    rf_cpnu_503 = {
        "publicaciones": {"estado": "ok", "ok": True, "completos": 5, "parciales": 0, "no_confirmadas": 0, "error": ""},
        "cpnu": {"estado": "degradado", "ok": False, "consultados": 0, "con_error": 5, "error": "HTTP 503 Service Unavailable"},
        "radicados_pendientes_publicaciones": [],
    }
    linea_1 = vf.formatear_resumen_fuentes(rf_cpnu_503, activos=5)
    assert "Publicaciones Procesales OK (5/5)" in linea_1
    assert "CPNU no disponible (HTTP 503)" in linea_1
    assert vf.explicar_error_externo("", estado="parcial", resumen_fuentes=rf_cpnu_503, activos=5) == linea_1

    # CPNU OK + Publicaciones timeout (muestra el radicado pendiente de Publicaciones)
    rf_pub_to = {
        "publicaciones": {"estado": "parcial", "ok": False, "completos": 4, "parciales": 0, "no_confirmadas": 1, "error": "timeout"},
        "cpnu": {"estado": "ok", "ok": True, "consultados": 5, "con_error": 0, "error": ""},
        "radicados_pendientes_publicaciones": [RAD_SYN_1],
    }
    linea_2 = vf.formatear_resumen_fuentes(rf_pub_to, activos=5)
    assert linea_2.startswith("CPNU OK (5/5)")
    assert "Publicaciones Procesales: 1 proceso con timeout" in linea_2
    assert RAD_SYN_1 in linea_2

    # Ambos con fallo
    rf_ambos = {
        "publicaciones": {"estado": "error", "ok": False, "completos": 0, "parciales": 0, "no_confirmadas": 2, "error": "timeout"},
        "cpnu": {"estado": "degradado_temporal", "ok": False, "consultados": 0, "con_error": 2, "breaker_abierto": True, "error": "HTTP 503"},
        "radicados_pendientes_publicaciones": [RAD_SYN_1, RAD_SYN_2],
    }
    linea_3 = vf.formatear_resumen_fuentes(rf_ambos, activos=2)
    assert "Publicaciones Procesales: 2 procesos con timeout" in linea_3
    assert RAD_SYN_1 in linea_3 and RAD_SYN_2 in linea_3
    assert "CPNU no disponible (HTTP 503)" in linea_3

    # Entrada legacy en bitacora_ejecucion.jsonl sin resumen_fuentes + entrada nueva engañosa ("ok" con fallo en fuente)
    bitacora = tmp_path / "bitacora_ejecucion.jsonl"
    legacy = {
        "ts": "2026-01-01T10:00:00",
        "nivel": "INFO",
        "modulo": "vigilancia_rama",
        "evento": "ciclo_vigilancia",
        "mensaje": "ciclo vigilancia completado activos=3 novedades=0 no_confirmadas=0",
        "contexto": {"activos": 3, "novedades": 0, "no_confirmadas": 0, "revisar_ok": True},
    }
    nueva_con_fallo = {
        "ts": "2026-01-02T10:00:00",
        "nivel": "INFO",
        "modulo": "vigilancia_rama",
        "evento": "ciclo_vigilancia",
        "mensaje": "ciclo vigilancia completado",
        "contexto": {
            "estado_revision": "ok",
            "activos": 5,
            "completos": 5,
            "no_confirmadas": 0,
            "resumen_fuentes": rf_cpnu_503,
        },
    }
    bitacora.write_text(
        json.dumps(legacy, ensure_ascii=False) + "\n" + json.dumps(nueva_con_fallo, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    revs = ui_html.obtener_revisiones_recientes(ruta_bitacora=str(bitacora), limite=5)
    assert len(revs) == 2
    # Más reciente primero: jamás maquilla fallo como OK
    assert revs[0]["estado"] == "parcial"
    assert revs[0]["resumen_fuentes_linea"] == linea_1
    # Legacy retrocompatible
    assert revs[1]["estado"] == "ok"
    assert revs[1]["resumen_fuentes"] == {}
    assert revs[1]["resumen_fuentes_linea"] == ""
    assert revs[1]["radicados_pendientes"] == []


def test_vigilancia_fondo_reenvia_radicados_y_emite_resumen(monkeypatch, capsys):
    llamadas = []
    rf = {
        "publicaciones": {"estado": "parcial", "ok": False, "completos": 1, "parciales": 0, "no_confirmadas": 1, "error": "timeout"},
        "cpnu": {"estado": "ok", "ok": True, "consultados": 2, "con_error": 0, "error": ""},
        "radicados_pendientes_publicaciones": [RAD_SYN_2],
    }

    def _ciclo_fake(**kwargs):
        llamadas.append(kwargs)
        return {
            "revisar_ok": False,
            "ultima_revision": "2026-01-02 10:15:00",
            "en_curso": False,
            "procesos_activos": 2,
            "completos": 1,
            "parciales": 0,
            "no_confirmadas": 1,
            "causa_real": "timeout",
            "resumen_fuentes": rf,
            "radicados_pendientes": [RAD_SYN_2],
            "radicados_no_confirmados": [RAD_SYN_2],
            "hallazgos_nuevos": [],
            "resumen_excel": {"errores_portal": 1},
        }

    monkeypatch.setattr(vf.vr, "ciclo_vigilancia", _ciclo_fake)
    monkeypatch.setattr(vf, "_actualizar_fallos_fondo", lambda fallo=False: 1 if fallo else 0)
    monkeypatch.setattr(vf, "evaluar_atraso_vigilancia", lambda _p: {"atrasada": False, "horas_atraso": 0, "mensaje": ""})

    rc = vf.main(["--solo-pendientes", "--radicados", f"{RAD_SYN_1},{RAD_SYN_2},{RAD_SYN_1}"])
    assert rc == 0
    assert len(llamadas) == 1
    assert llamadas[0]["solo_pendientes"] is True
    assert llamadas[0]["radicados_filtro"] == [RAD_SYN_1, RAD_SYN_2]

    out = capsys.readouterr().out
    linea_vig = next(ln for ln in out.splitlines() if ln.startswith("__VIGILANCIA__"))
    payload = json.loads(linea_vig[len("__VIGILANCIA__"):])
    assert payload["resumen_fuentes"] == rf
    assert payload["radicados_pendientes"] == [RAD_SYN_2]
    assert payload["radicados_pendientes_publicaciones"] == [RAD_SYN_2]
    assert "CPNU OK (2/2)" in payload["resumen_fuentes_linea"]
    assert RAD_SYN_2 in payload["resumen_fuentes_linea"]
    assert payload["es_reintento_selectivo"] is True


def test_reintento_diferido_unico_y_cancelaciones(monkeypatch):
    v = _crear_ventana_falsa()
    monkeypatch.setattr(ui_html, "evaluar_aviso_ocr_pendientes", lambda _info: {"cantidad": 0})

    payload_fallo = {
        "ok": False,
        "en_curso": False,
        "errores_portal": 1,
        "procesos_activos": 3,
        "causa_real": "HTTP 503",
        "radicados_pendientes": [RAD_SYN_1],
        "radicados_pendientes_publicaciones": [RAD_SYN_1],
        "resumen_fuentes": {
            "publicaciones": {"estado": "parcial", "ok": False, "completos": 2, "parciales": 0, "no_confirmadas": 1, "error": "HTTP 503"},
            "cpnu": {"estado": "ok", "ok": True, "consultados": 3, "con_error": 0, "error": ""},
            "radicados_pendientes_publicaciones": [RAD_SYN_1],
        },
        "resumen_fuentes_linea": f"CPNU OK (3/3) · Publicaciones Procesales: 1 proceso no disponible (HTTP 503) ({RAD_SYN_1})",
        "hallazgos": [],
    }
    proc_1 = _ProcFalso(stdout_txt="__VIGILANCIA__" + json.dumps(payload_fallo, ensure_ascii=False) + "\n__HALLAZGOS__[]\n")
    v._vig_proc = proc_1
    v._vigilancia_fin(proc_1)

    # 1) Agenda exactamente 1 vez con 300_000 ms
    assert v._vig_reintento_timer.activo is True
    assert v._vig_reintento_timer.intervalos == [ui_html.HtmlAvatarWindow.VIGILANCIA_REINTENTO_DIFERIDO_MS]
    assert v._vig_reintento_pendientes == [RAD_SYN_1]
    assert v._vig_reintento_usado is True

    # 2) El reintento diferido lanza en modo selectivo solo con RAD_SYN_1 (QTimer single-shot se desactiva al disparar)
    ticks = []
    monkeypatch.setattr(v, "_vigilancia_tick", lambda radicados=None, es_reintento_auto=False: ticks.append((radicados, es_reintento_auto)))
    v._vig_reintento_timer.activo = False
    v._ejecutar_reintento_diferido()
    assert ticks == [([RAD_SYN_1], True)]

    # 3) Si el propio reintento diferido vuelve a fallar, NO encadena otro automático
    v._vig_en_reintento_selectivo = True
    proc_2 = _ProcFalso(stdout_txt="__VIGILANCIA__" + json.dumps(payload_fallo, ensure_ascii=False) + "\n__HALLAZGOS__[]\n")
    v._vig_proc = proc_2
    v._vigilancia_fin(proc_2)
    assert v._vig_reintento_timer.activo is False
    assert len(v._vig_reintento_timer.intervalos) == 1
    assert v._vig_reintento_usado is True

    # 4) Al cerrar sin pendientes, restablece el cupo y limpia pendientes UI
    payload_ok = {
        "ok": True,
        "en_curso": False,
        "errores_portal": 0,
        "procesos_activos": 3,
        "radicados_pendientes": [],
        "radicados_pendientes_publicaciones": [],
        "hallazgos": [],
    }
    proc_3 = _ProcFalso(stdout_txt="__VIGILANCIA__" + json.dumps(payload_ok, ensure_ascii=False) + "\n__HALLAZGOS__[]\n")
    v._vig_proc = proc_3
    v._vigilancia_fin(proc_3)
    assert v._vig_reintento_usado is False
    assert v._vig_pendientes_ui == []
    assert v._vig_reintento_timer.activo is False

    # 5) Si se agenda de nuevo y el usuario dispara revisión manual / cancelar / cerrar app, se cancela el timer
    assert v._agendar_reintento_diferido([RAD_SYN_3]) is True
    assert v._vig_reintento_timer.activo is True
    v._reintentar_pendientes_manual([RAD_SYN_3])
    assert v._vig_reintento_timer.activo is False
    assert ticks[-1] == ([RAD_SYN_3], False)

    # Revisión normal de 15 min también cancela timer pendiente
    v._vig_reintento_usado = False
    assert v._agendar_reintento_diferido([RAD_SYN_2]) is True
    inicios_proc = []

    class _QProcStub:
        def __init__(self, _parent=None):
            self.finished = SimpleNamespace(connect=lambda _fn: None)
            self.errorOccurred = SimpleNamespace(connect=lambda _fn: None)

        def setProcessEnvironment(self, _env):
            pass

        def setWorkingDirectory(self, _cwd):
            pass

        def setChildProcessModifier(self, _fn):
            pass

        def start(self, exe, args):
            inicios_proc.append((exe, args))

    monkeypatch.setattr("PySide6.QtCore.QProcess", _QProcStub)
    ui_html.HtmlAvatarWindow._vigilancia_tick(v)
    assert v._vig_reintento_timer.activo is False
    assert v._vig_reintento_usado is False
    assert len(inicios_proc) == 1
    assert "--radicados" not in inicios_proc[0][1]


def test_boton_reintentar_pendientes_y_no_maquilla_parcial(tmp_path):
    # Verifica el contrato de UI en gemma_ui.html y que el resumen no expone pendientes en estado ok
    html_path = tmp_path / "check"
    html_src = ui_html.os.path.join(ui_html.BASE, "gemma_ui.html")
    with open(html_src, encoding="utf-8") as _fh:
        contenido = _fh.read()
    assert "Reintentar pendientes" in contenido
    assert "reintentar_pendientes" in contenido
    assert "ultEst !== 'ok' && ultEst !== 'novedades' && !revEnCursoUI" in contenido
    assert "rv.resumen_fuentes_linea" in contenido
    assert html_path.parent.exists()

    # Estado OK en bitácora sin pendientes
    bitacora = tmp_path / "bitacora_ejecucion.jsonl"
    ok_item = {
        "ts": "2026-01-03T10:00:00",
        "nivel": "INFO",
        "modulo": "vigilancia_rama",
        "evento": "ciclo_vigilancia",
        "mensaje": "ciclo vigilancia completado",
        "contexto": {
            "estado_revision": "ok",
            "activos": 2,
            "completos": 2,
            "no_confirmadas": 0,
            "resumen_fuentes": {
                "publicaciones": {"estado": "ok", "ok": True, "completos": 2, "parciales": 0, "no_confirmadas": 0, "error": ""},
                "cpnu": {"estado": "ok", "ok": True, "consultados": 2, "con_error": 0, "error": ""},
                "radicados_pendientes_publicaciones": [],
            },
        },
    }
    bitacora.write_text(json.dumps(ok_item, ensure_ascii=False) + "\n", encoding="utf-8")
    revs = ui_html.obtener_revisiones_recientes(ruta_bitacora=str(bitacora), limite=5)
    assert revs[0]["estado"] == "ok"
    assert revs[0]["radicados_pendientes"] == []


def test_resumen_fuentes_selectivo_usa_denominador_filtrado(monkeypatch, capsys):
    rf_sel = {
        "total_objetivo": 1,
        "es_reintento_selectivo": True,
        "publicaciones": {
            "estado": "ok",
            "ok": True,
            "completos": 1,
            "parciales": 0,
            "no_confirmadas": 0,
            "total_objetivo": 1,
            "error": "",
        },
        "cpnu": {
            "estado": "ok",
            "ok": True,
            "consultados": 1,
            "con_error": 0,
            "total_objetivo": 1,
            "error": "",
        },
        "radicados_pendientes_publicaciones": [],
    }
    linea_sel = vf.formatear_resumen_fuentes(rf_sel, activos=5, es_reintento_selectivo=True)
    assert linea_sel == "Publicaciones Procesales OK (1/1) · CPNU OK (1/1)"

    # Sin total_objetivo explícito pero marcado selectivo, tampoco usa activos=5
    rf_sel_sin_obj = {
        "publicaciones": {"estado": "ok", "ok": True, "completos": 1, "parciales": 0, "no_confirmadas": 0, "error": ""},
        "cpnu": {"estado": "ok", "ok": True, "consultados": 1, "con_error": 0, "error": ""},
        "radicados_pendientes_publicaciones": [],
    }
    assert vf.formatear_resumen_fuentes(rf_sel_sin_obj, activos=5, es_reintento_selectivo=True) == (
        "Publicaciones Procesales OK (1/1) · CPNU OK (1/1)"
    )

    # Flujo completo vigilancia_fondo.main con 5 activos y --radicados <1_radicado>
    def _ciclo_fake(**kwargs):
        return {
            "revisar_ok": True,
            "ultima_revision": "2026-01-04 10:00:00",
            "en_curso": False,
            "procesos_activos": 5,
            "total_objetivo": 1,
            "es_reintento_selectivo": True,
            "completos": 1,
            "parciales": 0,
            "no_confirmadas": 0,
            "resumen_fuentes": rf_sel,
            "radicados_pendientes": [],
            "radicados_no_confirmados": [],
            "hallazgos_nuevos": [],
            "resumen_excel": {"errores_portal": 0},
        }

    monkeypatch.setattr(vf.vr, "ciclo_vigilancia", _ciclo_fake)
    monkeypatch.setattr(vf, "_actualizar_fallos_fondo", lambda fallo=False: 0)
    monkeypatch.setattr(vf, "evaluar_atraso_vigilancia", lambda _p: {"atrasada": False, "horas_atraso": 0, "mensaje": ""})

    rc = vf.main(["--solo-pendientes", "--radicados", RAD_SYN_1])
    assert rc == 0
    out = capsys.readouterr().out
    linea_vig = next(ln for ln in out.splitlines() if ln.startswith("__VIGILANCIA__"))
    payload = json.loads(linea_vig[len("__VIGILANCIA__"):])
    assert payload["resumen_fuentes_linea"] == "Publicaciones Procesales OK (1/1) · CPNU OK (1/1)"
    assert "(1/5)" not in payload["resumen_fuentes_linea"]
    assert payload["es_reintento_selectivo"] is True
