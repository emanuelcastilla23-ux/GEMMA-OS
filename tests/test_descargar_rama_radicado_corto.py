"""Pruebas aisladas de emparejamiento de radicados cortos/pegados y enlace verificado en descargar_rama.py.

100% datos sinteticos, tmp_path + monkeypatch, sin red ni navegador real.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

import descargar_rama

RAD_SINTETICO = "99001311000120260057000"
RAD_CON_GUIONES = "99001-31-10-001-2026-00570-00"
DESP_SINTETICO = "JUZGADO 001 DE FAMILIA DE CIUDADPRUEBA"
PDF_VALIDO = b"%PDF-1.4\n" + (b"0" * 600) + b"\n%%EOF\n"


def _proc_sintetico(**extra):
    base = {
        "radicado": RAD_SINTETICO,
        "nombre": "Expediente Sintetico Alfa",
        "despacho": DESP_SINTETICO,
        "historial_portal": [],
    }
    base.update(extra)
    return base


# ---------------------------------------------------------------------------
# a) Emparejamiento positivo y guard de radicado corto/pegado a texto
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "archivo,esperado",
    [
        ("0570-2026AUTOINADMITE.pdf", "corto"),
        ("2026-0570AUTO.pdf", "corto"),
        ("2026-00570.pdf", "corto"),
        (f"{RAD_CON_GUIONES}_AUTO.pdf", "completo"),
        (f"{RAD_SINTETICO}.pdf", "completo"),
    ],
)
def test_emparejamiento_radicado_corto_y_completo(archivo, esperado):
    assert descargar_rama._coincide_radicado_archivo(archivo, RAD_SINTETICO, permitir_corto=True) == esperado


def test_emparejamiento_rechaza_falsos_positivos_y_respeta_guard_despacho():
    # Consecutivos distintos pegados a digitos no deben coincidir
    assert descargar_rama._coincide_radicado_archivo("10570-2026AUTO.pdf", RAD_SINTETICO) == ""
    assert descargar_rama._coincide_radicado_archivo("2026-05701AUTO.pdf", RAD_SINTETICO) == ""
    assert descargar_rama._coincide_radicado_archivo("0571-2026AUTOINADMITE.pdf", RAD_SINTETICO) == ""

    # Guard contra falsos positivos: sin despacho confirmado, solo pasa match completo
    assert descargar_rama._coincide_radicado_archivo("0570-2026AUTOINADMITE.pdf", RAD_SINTETICO, permitir_corto=False) == ""
    assert descargar_rama._coincide_radicado_archivo(f"{RAD_CON_GUIONES}.pdf", RAD_SINTETICO, permitir_corto=False) == "completo"


# ---------------------------------------------------------------------------
# b) _debe_abortar_radicado_ausente_en_estado
# ---------------------------------------------------------------------------
def test_no_aborta_con_adjunto_suelto_radicado_corto_pegado():
    candidatos = [
        {"nombre": "0571-2026AUTOINADMITE.pdf", "href": "https://portal.test/a.pdf"},
        {"nombre": "0570-2026AUTOINADMITE.pdf", "href": "https://portal.test/b.pdf"},
    ]
    assert (
        descargar_rama._debe_abortar_radicado_ausente_en_estado(
            estado_pdf_leido=True,
            fila="",
            candidatos_sueltos=candidatos,
            radicado=RAD_SINTETICO,
            despacho_confirmado=True,
        )
        is False
    )


def test_aborta_cuando_ni_estado_ni_adjuntos_corresponden_o_despacho_sin_confirmar():
    ajenos = [
        {"nombre": "0571-2026AUTOINADMITE.pdf", "href": "https://portal.test/a.pdf"},
        {"nombre": "2026-0999AUTO.pdf", "href": "https://portal.test/b.pdf"},
    ]
    assert (
        descargar_rama._debe_abortar_radicado_ausente_en_estado(
            estado_pdf_leido=True,
            fila="",
            candidatos_sueltos=ajenos,
            radicado=RAD_SINTETICO,
            despacho_confirmado=True,
        )
        is True
    )
    # Match corto con despacho_confirmado=False debe abortar por seguridad
    corto_mismo_proc = [{"nombre": "0570-2026AUTOINADMITE.pdf", "href": "https://portal.test/b.pdf"}]
    assert (
        descargar_rama._debe_abortar_radicado_ausente_en_estado(
            estado_pdf_leido=True,
            fila="",
            candidatos_sueltos=corto_mismo_proc,
            radicado=RAD_SINTETICO,
            despacho_confirmado=False,
        )
        is True
    )


# ---------------------------------------------------------------------------
# c) Seleccion y puntuacion de procesar_estado_y_elegir_auto
# ---------------------------------------------------------------------------
def test_seleccionar_mejor_auto_prioriza_radicado_corto_pegado_sobre_ajenos():
    proc = _proc_sintetico()
    candidatos = [
        {"nombre": "0571-2026AUTOINADMITE_DEMANDA.pdf", "href": "https://portal.test/ajeno1.pdf"},
        {"nombre": "2026-0888AUTO_INADMITE.pdf", "href": "https://portal.test/ajeno2.pdf"},
        {"nombre": "0570-2026AUTOINADMITE.pdf", "href": "https://portal.test/objetivo.pdf"},
    ]
    mejor, pts = descargar_rama._seleccionar_mejor_auto(
        candidatos,
        RAD_SINTETICO,
        proc,
        anotacion="AUTO INADMITE DEMANDA",
        palabras_extra="descarga auto",
        despacho_confirmado=True,
    )
    assert mejor is not None
    assert mejor["nombre"] == "0570-2026AUTOINADMITE.pdf"
    assert pts >= 130


def test_procesar_estado_y_elegir_auto_flujo_completo_sin_red(tmp_path, monkeypatch):
    """Ejercita navegar_y_descargar_auto con enlace verificado + mocks Qt para validar filtro y seleccion real."""
    carpeta_dl = tmp_path / "Descargas_Rama"
    carpeta_dl.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(descargar_rama, "CARPETA_DESCARGAS", str(carpeta_dl))
    monkeypatch.setattr(descargar_rama, "RUTA_LOG", str(tmp_path / "descargar_rama.log"))
    monkeypatch.setattr(descargar_rama, "log", lambda *a, **kw: None)
    monkeypatch.setattr(
        descargar_rama,
        "leer_pdf_completo",
        lambda ruta: f"{DESP_SINTETICO}\nESTADO No. 010\nSin coincidencias textuales en OCR"
        if "estado_rama.pdf" in str(ruta)
        else "AUTO INADMITE DEMANDA SINTETICA",
    )
    monkeypatch.setattr(
        descargar_rama.terminos_rama,
        "registrar_desde_pdf",
        lambda *a, **kw: [],
    )
    monkeypatch.setattr(
        descargar_rama,
        "registrar_descarga_probatoria",
        lambda *a, **kw: {"registro_probatorio": None, "carpeta_probatoria": None, "alertas_terminos": []},
    )
    monkeypatch.setattr(descargar_rama.degradacion_servicios, "limpiar_checkpoint", lambda *a, **kw: None)

    docs_iniciales = [
        {"nombre": "ESTADO_010_2026.pdf", "href": "https://portal.test/ESTADO_010_2026.pdf"},
        {"nombre": "0571-2026AUTOINADMITE.pdf", "href": "https://portal.test/0571.pdf"},
    ]
    docs_filtrados = [
        {"nombre": "0570-2026AUTOINADMITE.pdf", "href": "https://portal.test/0570.pdf"},
    ]
    consultas_filtro = []
    b64_pdf = "B64:" + base64.b64encode(PDF_VALIDO).decode("ascii")

    class FakeSignal:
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

    class FakeApp:
        def exec(self):
            return 0

        def quit(self):
            return None

        def sendPostedEvents(self, *a, **kw):
            return None

        def processEvents(self):
            return None

        @classmethod
        def instance(cls):
            return cls()

    class FakeProfile:
        class HttpCacheType:
            MemoryHttpCache = 0

        class PersistentCookiesPolicy:
            NoPersistentCookies = 0

        def __init__(self):
            self.downloadRequested = FakeSignal()

        def setHttpCacheType(self, *_):
            return None

        def setPersistentCookiesPolicy(self, *_):
            return None

    class FakeSettings:
        def setAttribute(self, *_):
            return None

    class FakePage:
        class WebAction:
            Stop = 0

        def __init__(self, _profile):
            self.loadFinished = FakeSignal()
            self._filtrado = False

        def settings(self):
            return FakeSettings()

        def triggerAction(self, *_):
            return None

        def load(self, _url):
            self.loadFinished.emit(True)

        def runJavaScript(self, script, cb):
            if "JS_COLLECT_DOCS" in script or "querySelectorAll('table a[href]" in script:
                cb(json.dumps(docs_filtrados if self._filtrado else docs_iniciales))
            elif 'querySelectorAll(\'input[type="text"], input[type="search"]\')' in script:
                consultas_filtro.append(script)
                self._filtrado = True
                cb(True)
            elif "AbortController" in script:
                cb(b64_pdf)
            else:
                cb("")

    class FakeTimer:
        @staticmethod
        def singleShot(ms, fn):
            if ms >= 300000:
                return
            fn()

    monkeypatch.setattr(descargar_rama, "QApplication", FakeApp)
    monkeypatch.setattr(descargar_rama, "QWebEngineProfile", FakeProfile)
    monkeypatch.setattr(descargar_rama, "QWebEnginePage", FakePage)
    monkeypatch.setattr(descargar_rama, "QTimer", FakeTimer)
    monkeypatch.setattr(descargar_rama.shiboken6, "isValid", lambda *_: False)

    res = descargar_rama.navegar_y_descargar_auto(
        _proc_sintetico(),
        "2026-04-15",
        "descarga el auto",
        enlace_directo="https://portal.test/detalle/pub-010",
    )

    assert res["ok"] is True
    assert res["documento_descargado"] == "0570-2026AUTOINADMITE.pdf"
    assert Path(res["archivo_guardado"]).is_file()
    # Valida que el filtro interno uso consecutivo_sin_ceros ("570") y no "00570"
    assert any('"570"' in s for s in consultas_filtro)
    assert not any('"00570"' in s for s in consultas_filtro)


# ---------------------------------------------------------------------------
# d) Priorizacion de enlace verificado en ejecutar_solicitud + fallback limpio
# ---------------------------------------------------------------------------
def test_ejecutar_solicitud_prioriza_enlace_verificado_en_historial(tmp_path, monkeypatch):
    enlace_det = "https://publicacionesprocesales.ramajudicial.gov.co/detalle/estado-99"
    ruta_json = tmp_path / "radicados.json"
    ruta_json.write_text(
        json.dumps(
            {
                "procesos": [
                    _proc_sintetico(
                        historial_portal=[
                            {
                                "fecha_iso": "2026-04-10",
                                "despacho_confirmado": True,
                                "fase": "despacho",
                                "enlace": "https://publicacionesprocesales.ramajudicial.gov.co/detalle/viejo",
                            },
                            {
                                "fecha_iso": "2026-04-15",
                                "despacho_confirmado": True,
                                "fase": "despacho",
                                "enlace": enlace_det,
                            },
                        ]
                    )
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(descargar_rama, "RUTA_JSON", str(ruta_json))

    llamadas = []

    def fake_navegar(proc, fecha_obj, palabras_extra, fecha_detectada="", enlace_directo=""):
        llamadas.append({"fecha_obj": fecha_obj, "enlace_directo": enlace_directo})
        return {"ok": True, "documento_descargado": "0570-2026AUTOINADMITE.pdf"}

    monkeypatch.setattr(descargar_rama, "navegar_y_descargar_auto", fake_navegar)

    res = descargar_rama.ejecutar_solicitud(f"Descarga el auto del radicado {RAD_SINTETICO}")
    assert res["ok"] is True
    assert len(llamadas) == 1
    assert llamadas[0]["enlace_directo"] == enlace_det
    assert llamadas[0]["fecha_obj"] == "2026-04-15"


def test_ejecutar_solicitud_fallback_si_enlace_falla_o_falta(tmp_path, monkeypatch):
    enlace_det = "https://publicacionesprocesales.ramajudicial.gov.co/detalle/caido"
    ruta_json = tmp_path / "radicados.json"
    ruta_json.write_text(
        json.dumps(
            {
                "procesos": [
                    _proc_sintetico(
                        historial_portal=[
                            {
                                "fecha_iso": "2026-04-15",
                                "despacho_confirmado": True,
                                "fase": "despacho",
                                "enlace": enlace_det,
                            }
                        ]
                    )
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(descargar_rama, "RUTA_JSON", str(ruta_json))
    monkeypatch.setattr(descargar_rama, "log", lambda *a, **kw: None)

    llamadas = []

    def fake_navegar(proc, fecha_obj, palabras_extra, fecha_detectada="", enlace_directo=""):
        llamadas.append(enlace_directo)
        if enlace_directo:
            return {"ok": False, "degradado": True, "mensaje": "Fallo enlace directo"}
        return {"ok": True, "documento_descargado": "0570-2026AUTOINADMITE.pdf"}

    monkeypatch.setattr(descargar_rama, "navegar_y_descargar_auto", fake_navegar)

    res = descargar_rama.ejecutar_solicitud(f"Descarga el auto del radicado {RAD_SINTETICO}")
    assert res["ok"] is True
    assert llamadas == [enlace_det, ""]

    # Sin enlace (o sin despacho_confirmado=True): cae directo al flujo general
    ruta_json.write_text(
        json.dumps(
            {
                "procesos": [
                    _proc_sintetico(
                        historial_portal=[
                            {
                                "fecha_iso": "2026-04-15",
                                "despacho_confirmado": False,
                                "fase": "despacho",
                                "enlace": enlace_det,
                            }
                        ]
                    )
                ]
            }
        ),
        encoding="utf-8",
    )
    llamadas.clear()
    res2 = descargar_rama.ejecutar_solicitud(f"Descarga el auto del radicado {RAD_SINTETICO}")
    assert res2["ok"] is True
    assert llamadas == [""]


# ---------------------------------------------------------------------------
# e) URLs Liferay (/documents/<id>/<folder>/<archivo>.pdf/<uuid>)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "url,fallback,esperado",
    [
        (
            "/documents/12345/67890/0570-2026AUTOINADMITE.pdf/a1b2c3d4-e5f6-7890-abcd-ef1234567890?t=123",
            "",
            "0570-2026AUTOINADMITE.pdf",
        ),
        (
            "https://publicacionesprocesales.ramajudicial.gov.co/documents/12345/67890/ESTADO%20215-2026.pdf/b2c3d4e5-f678-90ab-cdef-1234567890ab?download=true",
            "",
            "ESTADO 215-2026.pdf",
        ),
        (
            "https://publicacionesprocesales.ramajudicial.gov.co/documents/12345/67890/0570-2026%20AUTO.PDF/c3d4e5f6-7890-abcd-ef12-34567890abcd",
            "",
            "0570-2026 AUTO.PDF",
        ),
        (
            "https://publicacionesprocesales.ramajudicial.gov.co/documents/12345/67890/a1b2c3d4-e5f6-7890-abcd-ef1234567890",
            "0570-2026AUTOINADMITE.pdf",
            "0570-2026AUTOINADMITE.pdf",
        ),
        (
            "https://publicacionesprocesales.ramajudicial.gov.co/documents/12345/67890/recurso_sin_ext",
            "",
            "recurso_sin_ext",
        ),
    ],
)
def test_nombre_desde_url_portal_liferay(url, fallback, esperado):
    assert descargar_rama._nombre_desde_url_portal(url, fallback=fallback) == esperado


def test_extraer_enlace_verificado_prefiere_auto_liferay_sobre_estado():
    url_estado = (
        "https://publicacionesprocesales.ramajudicial.gov.co"
        "/documents/12345/67890/ESTADO%20215-2026.pdf/b2c3d4e5-f678-90ab-cdef-1234567890ab?t=123"
    )
    url_auto = (
        "https://publicacionesprocesales.ramajudicial.gov.co"
        "/documents/12345/67890/0570-2026AUTOINADMITE.pdf/a1b2c3d4-e5f6-7890-abcd-ef1234567890?t=123"
    )
    url_ajeno = (
        "https://publicacionesprocesales.ramajudicial.gov.co"
        "/documents/12345/67890/0571-2026AUTOINADMITE.pdf/d4e5f678-90ab-cdef-1234-567890abcdef"
    )
    proc = _proc_sintetico(
        historial_portal=[
            {
                "fecha_iso": "2026-04-15",
                "despacho_confirmado": True,
                "fase": "despacho",
                "titulo": "ESTADO 215-2026.pdf",
                "enlace": url_estado,
            },
            {
                "fecha_iso": "2026-04-15",
                "despacho_confirmado": True,
                "fase": "despacho",
                "titulo": "0571-2026AUTOINADMITE.pdf",
                "enlace": url_ajeno,
            },
            {
                "fecha_iso": "2026-04-15",
                "despacho_confirmado": True,
                "fase": "despacho",
                "titulo": "Auto inadmite",
                "enlace": url_auto,
            },
        ]
    )
    assert descargar_rama._extraer_enlace_verificado(proc, fecha_obj="2026-04-15") == url_auto


def test_es_directo_pdf_liferay_con_uuid_resuelve_nombre_pdf(tmp_path, monkeypatch):
    url_liferay = (
        "https://publicacionesprocesales.ramajudicial.gov.co"
        "/documents/12345/67890/0570-2026AUTOINADMITE.pdf/a1b2c3d4-e5f6-7890-abcd-ef1234567890?t=123"
    )
    assert descargar_rama._es_enlace_pdf_directo(url_liferay) is True

    carpeta_dl = tmp_path / "Descargas_Rama"
    carpeta_dl.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(descargar_rama, "CARPETA_DESCARGAS", str(carpeta_dl))
    monkeypatch.setattr(descargar_rama, "RUTA_LOG", str(tmp_path / "descargar_rama.log"))
    monkeypatch.setattr(descargar_rama, "log", lambda *a, **kw: None)
    monkeypatch.setattr(descargar_rama, "leer_pdf_completo", lambda *_: "AUTO INADMITE DEMANDA SINTETICA")
    monkeypatch.setattr(descargar_rama.terminos_rama, "registrar_desde_pdf", lambda *a, **kw: [])
    monkeypatch.setattr(
        descargar_rama,
        "registrar_descarga_probatoria",
        lambda *a, **kw: {"registro_probatorio": None, "carpeta_probatoria": None, "alertas_terminos": []},
    )
    monkeypatch.setattr(descargar_rama.degradacion_servicios, "limpiar_checkpoint", lambda *a, **kw: None)

    b64_pdf = "B64:" + base64.b64encode(PDF_VALIDO).decode("ascii")

    class FakeSignal:
        def connect(self, cb):
            return None

        def disconnect(self, cb):
            return None

    class FakeApp:
        def exec(self):
            return 0

        def quit(self):
            return None

        def sendPostedEvents(self, *a, **kw):
            return None

        def processEvents(self):
            return None

        @classmethod
        def instance(cls):
            return cls()

    class FakeProfile:
        class HttpCacheType:
            MemoryHttpCache = 0

        class PersistentCookiesPolicy:
            NoPersistentCookies = 0

        def __init__(self):
            self.downloadRequested = FakeSignal()

        def setHttpCacheType(self, *_):
            return None

        def setPersistentCookiesPolicy(self, *_):
            return None

    class FakeSettings:
        def setAttribute(self, *_):
            return None

    class FakePage:
        class WebAction:
            Stop = 0

        def __init__(self, _profile):
            self.loadFinished = FakeSignal()

        def settings(self):
            return FakeSettings()

        def triggerAction(self, *_):
            return None

        def load(self, _url):
            raise AssertionError("No debe abrir página cuando es enlace directo PDF Liferay")

        def runJavaScript(self, script, cb):
            if "AbortController" in script:
                cb(b64_pdf)
            else:
                cb("")

    class FakeTimer:
        @staticmethod
        def singleShot(ms, fn):
            if ms >= 300000:
                return
            fn()

    monkeypatch.setattr(descargar_rama, "QApplication", FakeApp)
    monkeypatch.setattr(descargar_rama, "QWebEngineProfile", FakeProfile)
    monkeypatch.setattr(descargar_rama, "QWebEnginePage", FakePage)
    monkeypatch.setattr(descargar_rama, "QTimer", FakeTimer)
    monkeypatch.setattr(descargar_rama.shiboken6, "isValid", lambda *_: False)

    res = descargar_rama.navegar_y_descargar_auto(
        _proc_sintetico(),
        "2026-04-15",
        "descarga auto",
        enlace_directo=url_liferay,
    )
    assert res["ok"] is True
    assert res["documento_descargado"] == "0570-2026AUTOINADMITE.pdf"
    assert "a1b2c3d4" not in Path(res["archivo_guardado"]).name
    assert "0570-2026autoinadmite.pdf" in Path(res["archivo_guardado"]).name
    assert Path(res["archivo_guardado"]).is_file()


def test_recolectar_docs_detalle_normaliza_uuid_a_pdf_desde_href(tmp_path, monkeypatch):
    url_estado = (
        "https://publicacionesprocesales.ramajudicial.gov.co"
        "/documents/12345/67890/ESTADO%20215-2026.pdf/b2c3d4e5-f678-90ab-cdef-1234567890ab"
    )
    url_auto = (
        "https://publicacionesprocesales.ramajudicial.gov.co"
        "/documents/12345/67890/0570-2026AUTOINADMITE.pdf/a1b2c3d4-e5f6-7890-abcd-ef1234567890?t=123"
    )
    carpeta_dl = tmp_path / "Descargas_Rama"
    carpeta_dl.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(descargar_rama, "CARPETA_DESCARGAS", str(carpeta_dl))
    monkeypatch.setattr(descargar_rama, "RUTA_LOG", str(tmp_path / "descargar_rama.log"))
    monkeypatch.setattr(descargar_rama, "log", lambda *a, **kw: None)
    monkeypatch.setattr(
        descargar_rama,
        "leer_pdf_completo",
        lambda ruta: f"{DESP_SINTETICO}\nESTADO No. 215"
        if "estado_rama.pdf" in str(ruta)
        else "AUTO INADMITE DEMANDA SINTETICA",
    )
    monkeypatch.setattr(descargar_rama.terminos_rama, "registrar_desde_pdf", lambda *a, **kw: [])
    monkeypatch.setattr(
        descargar_rama,
        "registrar_descarga_probatoria",
        lambda *a, **kw: {"registro_probatorio": None, "carpeta_probatoria": None, "alertas_terminos": []},
    )
    monkeypatch.setattr(descargar_rama.degradacion_servicios, "limpiar_checkpoint", lambda *a, **kw: None)

    docs_con_uuid = [
        {"nombre": "b2c3d4e5-f678-90ab-cdef-1234567890ab", "href": url_estado},
        {"nombre": "a1b2c3d4-e5f6-7890-abcd-ef1234567890", "href": url_auto},
    ]
    b64_pdf = "B64:" + base64.b64encode(PDF_VALIDO).decode("ascii")

    class FakeSignal:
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

    class FakeApp:
        def exec(self):
            return 0

        def quit(self):
            return None

        def sendPostedEvents(self, *a, **kw):
            return None

        def processEvents(self):
            return None

        @classmethod
        def instance(cls):
            return cls()

    class FakeProfile:
        class HttpCacheType:
            MemoryHttpCache = 0

        class PersistentCookiesPolicy:
            NoPersistentCookies = 0

        def __init__(self):
            self.downloadRequested = FakeSignal()

        def setHttpCacheType(self, *_):
            return None

        def setPersistentCookiesPolicy(self, *_):
            return None

    class FakeSettings:
        def setAttribute(self, *_):
            return None

    class FakePage:
        class WebAction:
            Stop = 0

        def __init__(self, _profile):
            self.loadFinished = FakeSignal()

        def settings(self):
            return FakeSettings()

        def triggerAction(self, *_):
            return None

        def load(self, _url):
            self.loadFinished.emit(True)

        def runJavaScript(self, script, cb):
            if "querySelectorAll('table a[href]" in script:
                cb(json.dumps(docs_con_uuid))
            elif "AbortController" in script:
                cb(b64_pdf)
            else:
                cb("")

    class FakeTimer:
        @staticmethod
        def singleShot(ms, fn):
            if ms >= 300000:
                return
            fn()

    monkeypatch.setattr(descargar_rama, "QApplication", FakeApp)
    monkeypatch.setattr(descargar_rama, "QWebEngineProfile", FakeProfile)
    monkeypatch.setattr(descargar_rama, "QWebEnginePage", FakePage)
    monkeypatch.setattr(descargar_rama, "QTimer", FakeTimer)
    monkeypatch.setattr(descargar_rama.shiboken6, "isValid", lambda *_: False)

    res = descargar_rama.navegar_y_descargar_auto(
        _proc_sintetico(),
        "2026-04-15",
        "descarga auto",
        enlace_directo="https://portal.test/detalle/pub-215",
    )
    assert res["ok"] is True
    assert res["documento_descargado"] == "0570-2026AUTOINADMITE.pdf"
    assert "a1b2c3d4" not in Path(res["archivo_guardado"]).name
