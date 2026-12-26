import json
import os
import sys
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import descargar_rama
import revisar_rama
import ui_html


def _pub_verificada(fecha, archivo="Estado_010.pdf", vigente=True):
    return {
        "fecha": fecha,
        "fecha_iso": fecha,
        "archivo": archivo,
        "titulo": archivo,
        "descripcion": "Publicación verificada",
        "vigente": vigente,
        "fase": "estados_pdf",
        "despacho_confirmado": True,
        "radicado_completo": True,
        "verificado_en": f"{fecha} 10:00",
    }


def _pub_legacy(fecha, archivo="Estado_legacy.pdf", extra=None):
    item = {
        "fecha": fecha,
        "fecha_iso": fecha,
        "archivo": archivo,
        "titulo": archivo,
        "descripcion": "Entrada legacy sin verificación",
        "vigente": True,
    }
    if extra:
        item.update(extra)
    return item


def test_ui_excluye_publicaciones_legacy_sin_despacho_confirmado():
    pub_leg_sin_campos = _pub_legacy("2026-12-20", "Legacy_1.pdf")
    pub_leg_false = _pub_legacy(
        "2026-12-21",
        "Legacy_2.pdf",
        {
            "fase": "estados_pdf",
            "despacho_confirmado": False,
            "radicado_completo": True,
            "verificado_en": "2026-12-21 09:00",
        },
    )
    pub_leg_none = _pub_legacy(
        "2026-12-22",
        "Legacy_3.pdf",
        {
            "fase": "estados_pdf",
            "despacho_confirmado": None,
            "radicado_completo": True,
            "verificado_en": "2026-12-22 09:00",
        },
    )
    pub_ok = _pub_verificada("2026-12-10", "Estado_verificado.pdf")

    assert ui_html._es_publicacion_sin_verificar_despacho(pub_leg_sin_campos) is True
    assert ui_html._es_publicacion_sin_verificar_despacho(pub_leg_false) is True
    assert ui_html._es_publicacion_sin_verificar_despacho(pub_leg_none) is True
    assert ui_html._es_publicacion_sin_verificar_despacho(pub_ok) is False

    proc_mixto = {
        "estado_consulta": "ok_sin_resultados",
        "ultimas_publicaciones_visibles": [
            pub_leg_sin_campos,
            pub_leg_false,
            pub_leg_none,
            pub_ok,
        ],
    }
    resumen = ui_html._resumen_rama_proceso(proc_mixto)
    assert resumen["fechaISO"] == "2026-12-10"
    assert resumen["sinVerificarDespacho"] is False
    assert "sin verificar despacho" not in resumen["etiquetaEstado"].lower()
    assert ui_html._fecha_orden_proceso(proc_mixto, resumen) == "2026-12-10"

    proc_solo_legacy = {
        "estado_consulta": "ok_sin_resultados",
        "ultimas_publicaciones_visibles": [pub_leg_sin_campos, pub_leg_false, pub_leg_none],
        "historial_portal": [pub_leg_sin_campos],
        "novedades": [pub_leg_false],
    }
    resumen_leg = ui_html._resumen_rama_proceso(proc_solo_legacy)
    assert resumen_leg["estadoActuacion"] == "sin_actuaciones"
    assert resumen_leg["fechaISO"] == ""
    assert "publicación en estado" not in resumen_leg["etiquetaEstado"].lower()
    assert "sin verificar despacho" not in resumen_leg["etiquetaEstado"].lower()
    assert ui_html._fecha_orden_proceso(proc_solo_legacy, resumen_leg) == ""


def test_revisar_rama_purga_legacy_en_ok_sin_resultados_y_conserva_verificadas(tmp_path):
    ruta_db = tmp_path / "radicados.json"
    rad = "99001400300120250000100"
    db = {
        "fecha_inicio_global": "2026-01-01",
        "procesos": [
            {
                "radicado": rad,
                "nombre": "Proceso Sintetico Alpha",
                "despacho": "Juzgado 001 Civil Municipal de Ciudad Prueba",
                "activo": True,
                "ultimas_publicaciones_visibles": [
                    _pub_legacy("2026-12-20", "Legacy_1.pdf"),
                    _pub_legacy(
                        "2026-12-21",
                        "Legacy_2.pdf",
                        {
                            "fase": "estados_pdf",
                            "despacho_confirmado": False,
                            "radicado_completo": True,
                            "verificado_en": "2026-12-21 08:00",
                        },
                    ),
                    _pub_verificada("2026-12-10", "Estado_verificado.pdf", vigente=True),
                ],
                "novedades": [
                    _pub_legacy("2026-12-20", "Legacy_nov.pdf"),
                    _pub_verificada("2026-12-10", "Estado_verificado.pdf", vigente=True),
                ],
            }
        ],
    }
    ruta_db.write_text(json.dumps(db, ensure_ascii=False, indent=2), encoding="utf-8")

    resultados = {
        rad: {
            "estado": "ok_sin_resultados",
            "detalle": "Sin novedades nuevas.",
            "items": [],
            "fases_verificadas": ["estados_pdf"],
            "fases_truncadas": [],
        }
    }
    revisar_rama.aplicar_resultados_a_radicados(
        resultados, "2026-12-26", "2026-12-26 16:00", ruta=str(ruta_db), radicados_consultados=[rad]
    )

    data_out = json.loads(ruta_db.read_text(encoding="utf-8"))
    proc_out = data_out["procesos"][0]
    visibles = proc_out["ultimas_publicaciones_visibles"]
    novedades = proc_out["novedades"]

    assert len(visibles) == 1
    assert visibles[0]["archivo"] == "Estado_verificado.pdf"
    assert visibles[0]["despacho_confirmado"] is True
    assert visibles[0]["vigente"] is False
    assert visibles[0]["fecha_consulta"] == "2026-12-26"

    assert len(novedades) == 1
    assert novedades[0]["titulo"] == "Estado_verificado.pdf"
    assert novedades[0]["despacho_confirmado"] is True


def test_descargar_rama_ignora_fecha_legacy_al_inferir_fecha_obj():
    proc_con_mixto = {
        "radicado": "99001400300120250000100",
        "nombre": "Proceso Sintetico Beta",
        "despacho": "Juzgado 001 Civil Municipal de Ciudad Prueba",
        "ultimas_publicaciones_visibles": [
            _pub_legacy("2026-12-25", "Legacy_reciente.pdf"),
            _pub_legacy(
                "2026-12-24",
                "Legacy_false.pdf",
                {"fase": "estados_pdf", "despacho_confirmado": False, "verificado_en": "2026-12-24 09:00"},
            ),
            _pub_verificada("2026-12-10", "Verificado_ok.pdf"),
        ],
        "historial_portal": [],
        "novedades": [],
    }

    capturado = {}

    def fake_navegar(proc, fecha_obj, consulta, fecha_detectada=""):
        capturado["fecha_obj"] = fecha_obj
        return {"ok": False, "fecha_obj": fecha_obj}

    with mock.patch.object(descargar_rama, "seleccionar_proceso", return_value=(proc_con_mixto, "")), \
         mock.patch.object(descargar_rama, "navegar_y_descargar_auto", side_effect=fake_navegar):
        descargar_rama.ejecutar_solicitud("99001400300120250000100")

    assert capturado["fecha_obj"] == "2026-12-10"

    proc_solo_legacy = dict(proc_con_mixto)
    proc_solo_legacy["ultimas_publicaciones_visibles"] = [_pub_legacy("2026-12-25", "Legacy_unico.pdf")]
    capturado.clear()

    with mock.patch.object(descargar_rama, "seleccionar_proceso", return_value=(proc_solo_legacy, "")), \
         mock.patch.object(descargar_rama, "navegar_y_descargar_auto", side_effect=fake_navegar):
        descargar_rama.ejecutar_solicitud("99001400300120250000100")

    assert capturado["fecha_obj"] == ""


class _FakeSignal:
    def __init__(self):
        self._cbs = []

    def connect(self, cb):
        self._cbs.append(cb)

    def disconnect(self, cb):
        if cb in self._cbs:
            self._cbs.remove(cb)

    def emit(self, *args):
        for cb in list(self._cbs):
            cb(*args)


class _FakeSettings:
    def setAttribute(self, *_args):
        pass


class _FakeProfile:
    class HttpCacheType:
        MemoryHttpCache = 0

    class PersistentCookiesPolicy:
        NoPersistentCookies = 0

    def __init__(self):
        self.downloadRequested = _FakeSignal()

    def setHttpCacheType(self, *_args):
        pass

    def setPersistentCookiesPolicy(self, *_args):
        pass


def _simular_descarga_con_estado(tmp_path, docs_tabla, pista_estado, nombre_adjunto_esperado=None):
    rad = "99001400300120250000100"
    proc = {
        "radicado": rad,
        "nombre": "Proceso Sintetico Gamma",
        "despacho": "Juzgado 001 Civil Municipal de Ciudad Prueba",
    }
    descargas_dir = tmp_path / "descargas"
    descargas_dir.mkdir(exist_ok=True)
    bytes_pdf = b"%PDF-1.4\n" + (b"0" * 700) + b"\n%%EOF"
    b64_pdf = __import__("base64").b64encode(bytes_pdf).decode("ascii")

    callbacks_fetch = {"descargados": []}

    class _FakePage:
        def __init__(self, _profile):
            self.loadFinished = _FakeSignal()

        def settings(self):
            return _FakeSettings()

        def load(self, _url):
            pass

        def triggerAction(self, *_args):
            pass

        def runJavaScript(self, script, cb=None):
            if script == descargar_rama.JS_COLLECT_DOCS:
                if cb:
                    cb(json.dumps(docs_tabla))
                return
            if "fetch(" in script:
                callbacks_fetch["descargados"].append(script)
                if cb:
                    cb("B64:" + b64_pdf)
                return
            if cb:
                cb(True)

    class _FakeApp:
        def __init__(self, _argv):
            self.quit_called = False

        @staticmethod
        def instance():
            return None

        def exec(self):
            # Dispara directamente la recolección de docs saltando la navegación real
            page_holder["page"].runJavaScript(descargar_rama.JS_COLLECT_DOCS, page_holder["cb"])
            return 0

        def quit(self):
            self.quit_called = True

        def sendPostedEvents(self, *_args):
            pass

        def processEvents(self):
            pass

    page_holder = {}
    orig_page_init = _FakePage.__init__

    def _capture_page(self, profile):
        orig_page_init(self, profile)
        page_holder["page"] = self
        self.loadFinished.connect(lambda _ok: None)

    def _fake_single_shot(_ms, fn):
        if fn:
            fn()

    class _FakePageCaptured(_FakePage):
        def __init__(self, profile):
            _capture_page(self, profile)

        def load(self, _url):
            # Sobrescribe flujo de filtro para invocar directamente recolectar_docs_detalle
            self.runJavaScript = self._run_js

        def _run_js(self, script, cb=None):
            if script == descargar_rama.JS_COLLECT_DOCS:
                if cb:
                    page_holder["cb"] = cb
                    cb(json.dumps(docs_tabla))
                return
            if "fetch(" in script:
                callbacks_fetch["descargados"].append(script)
                if cb:
                    cb("B64:" + b64_pdf)
                return
            if cb:
                cb(True)

    class _FakeAppDirect(_FakeApp):
        def exec(self):
            return 0

    with mock.patch.object(descargar_rama, "CARPETA_DESCARGAS", str(descargas_dir)), \
         mock.patch.object(descargar_rama, "QApplication", _FakeAppDirect), \
         mock.patch.object(descargar_rama, "QWebEngineProfile", _FakeProfile), \
         mock.patch.object(descargar_rama, "QWebEnginePage", _FakePageCaptured), \
         mock.patch.object(descargar_rama, "QTimer") as mock_timer, \
         mock.patch.object(descargar_rama, "leer_pdf_completo", return_value="TEXTO ESTADO"), \
         mock.patch.object(descargar_rama, "verificar_despacho_estado", return_value={"ok": True}), \
         mock.patch.object(descargar_rama, "extraer_pista_desde_estado", return_value=pista_estado), \
         mock.patch.object(descargar_rama, "proceso_sin_providencia_suelta", return_value=(False, "")), \
         mock.patch.object(descargar_rama.degradacion_servicios, "limpiar_checkpoint"), \
         mock.patch.object(descargar_rama.degradacion_servicios, "guardar_checkpoint", return_value={}), \
         mock.patch.object(descargar_rama.terminos_rama, "registrar_desde_pdf", return_value=[]), \
         mock.patch.object(descargar_rama, "registrar_descarga_probatoria", return_value={}), \
         mock.patch.object(descargar_rama.shiboken6, "isValid", return_value=False):
        mock_timer.singleShot.side_effect = _fake_single_shot
        # Disparar directamente JS_COLLECT_DOCS a través de on_load_inicio + filtro inmediato
        orig_exec = _FakeAppDirect.exec

        def _exec_and_trigger(self):
            # Simula que terminó la etapa de filtro llamando ejecutar_paso_filtro -> recolectar_docs_detalle
            p = page_holder["page"]
            p.loadFinished.emit(True)
            return orig_exec(self)

        _FakeAppDirect.exec = _exec_and_trigger
        # En on_load_inicio fase=inicio -> ejecutar_paso_filtro -> runJavaScript -> cb(True)
        # Reemplazamos ejecutar_paso_filtro mediante JS_FILTER_DOCS no requerido si devolvemos dict con nombre
        res = descargar_rama.navegar_y_descargar_auto(proc, "2026-12-10", rad)
    return res, callbacks_fetch["descargados"]


def test_descargar_rama_aborta_si_radicado_no_figura_en_estado_pdf():
    rad = "99001400300120250000100"
    filtros = descargar_rama.derivar_filtros({"radicado": rad})
    pat_rad = (
        rf"(?:{descargar_rama.re.escape(filtros['anio'])}[\s._-]*0*{descargar_rama.re.escape(filtros['consecutivo_sin_ceros'])}\b"
        rf"|\b0*{descargar_rama.re.escape(filtros['consecutivo_sin_ceros'])}[\s._-]+{descargar_rama.re.escape(filtros['anio'])}\b"
        rf"|{descargar_rama.re.escape(rad)})"
    )
    # Caso 1: Estado PDF leído, fila vacía, sin adjunto directo -> ABORTA
    assert descargar_rama._debe_abortar_radicado_ausente_en_estado(True, "", [], pat_rad) is True
    # Caso 2: Estado PDF leído, fila vacía, solo adjuntos de otros procesos -> ABORTA
    otros = [{"nombre": "Auto_2025-00999_otro.pdf", "href": "https://portal.ejemplo/otro.pdf"}]
    assert descargar_rama._debe_abortar_radicado_ausente_en_estado(True, "", otros, pat_rad) is True
    # Caso 3: Estado PDF leído, fila vacía, PERO hay adjunto directo por radicado -> NO aborta
    directo = [{"nombre": "Auto_2025-00001_providencia.pdf", "href": "https://portal.ejemplo/auto.pdf"}]
    assert descargar_rama._debe_abortar_radicado_ausente_en_estado(True, "", directo, pat_rad) is False
    # Caso 4: Estado PDF leído y fila presente -> NO aborta
    assert descargar_rama._debe_abortar_radicado_ausente_en_estado(True, "2025-00001 Auto", [], pat_rad) is False
    # Caso 5: No se leyó estado PDF -> NO aborta por esta guarda
    assert descargar_rama._debe_abortar_radicado_ausente_en_estado(False, "", [], pat_rad) is False


def test_descargar_rama_mensaje_honesto_en_fuente():
    import inspect

    src = inspect.getsource(descargar_rama.navegar_y_descargar_auto)
    assert "_debe_abortar_radicado_ausente_en_estado(" in src
    assert 'st["radicado_no_en_estado"] = True' in src
    assert '"sin_providencia_suelta": False' in src
    assert "no aparece en esta publicación/estado del despacho" in src
