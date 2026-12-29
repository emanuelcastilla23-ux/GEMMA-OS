"""Pruebas de integracion de las 4 capas en descargar_rama.py (Paso 2B).

100% aisladas en tmp_path + monkeypatch, datos sinteticos, sin red ni navegador real.
"""

from __future__ import annotations

import base64
import io
import json
import zipfile
from pathlib import Path

import pytest

import descarga_providencias_capas as capas
import descargar_rama

RAD_SINTETICO = "99001400300120230041200"
DESP_SINTETICO = "JUZGADO 001 CIVIL MUNICIPAL DE CIUDADPRUEBA"
PDF_VALIDO = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n" + (b"0" * 600) + b"\n%%EOF\n"
HTML_DISFRAZADO = b"<!DOCTYPE html><html><head><title>Login</title></head><body>Iniciar sesion</body></html>"


def _crear_docx_valido() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", "<w:document><w:body><w:p>Auto sintetico</w:p></w:body></w:document>")
    return buf.getvalue()


def _crear_zip_valido() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("anexo_01.txt", "Contenido sintetico de anexo")
    return buf.getvalue()


def _crear_pdf_con_uri(ruta: Path, texto: str, uri: str) -> bytes:
    """Genera un PDF real minimo con anotacion /URI usando PyMuPDF o pypdf."""
    if capas.LIBRERIA_PDF_ACTIVA in ("pymupdf", "fitz"):
        fitz = capas._MOD_PDF
        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((72, 72), f"{DESP_SINTETICO}\nESTADO No. 122\n")
        rect = fitz.Rect(72, 110, 500, 130)
        page.insert_textbox(rect, texto)
        page.insert_link({"kind": fitz.LINK_URI, "from": rect, "uri": uri})
        raw = doc.tobytes()
        doc.close()
        ruta.write_bytes(raw)
        return raw
    raise pytest.skip("Libreria PDF con soporte de creacion de anotaciones /URI no disponible")


def _proc_sintetico(**extra):
    base = {
        "radicado": RAD_SINTETICO,
        "nombre": "Expediente Sintetico Municipal",
        "despacho": DESP_SINTETICO,
        "historial_portal": [],
        "ultimas_publicaciones_visibles": [],
    }
    base.update(extra)
    return base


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


class FakeTimer:
    @staticmethod
    def singleShot(ms, fn):
        if ms >= 300000:
            return
        fn()


def _aislar_entorno_descarga(tmp_path, monkeypatch):
    carpeta_dl = tmp_path / "Descargas_Rama"
    carpeta_dl.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(descargar_rama, "CARPETA_DESCARGAS", str(carpeta_dl))
    monkeypatch.setattr(descargar_rama, "RUTA_LOG", str(tmp_path / "descargar_rama.log"))
    monkeypatch.setattr(descargar_rama, "log", lambda *a, **kw: None)
    monkeypatch.setattr(descargar_rama.terminos_rama, "registrar_desde_pdf", lambda *a, **kw: [])
    monkeypatch.setattr(
        descargar_rama,
        "registrar_descarga_probatoria",
        lambda *a, **kw: {"registro_probatorio": None, "carpeta_probatoria": None, "alertas_terminos": []},
    )
    monkeypatch.setattr(descargar_rama.degradacion_servicios, "limpiar_checkpoint", lambda *a, **kw: None)
    monkeypatch.setattr(
        descargar_rama.degradacion_servicios,
        "guardar_checkpoint",
        lambda *a, **kw: {"ok": True},
    )
    monkeypatch.setattr(descargar_rama, "QApplication", FakeApp)
    monkeypatch.setattr(descargar_rama, "QWebEngineProfile", FakeProfile)
    monkeypatch.setattr(descargar_rama, "QTimer", FakeTimer)
    monkeypatch.setattr(descargar_rama.shiboken6, "isValid", lambda *_: False)
    return carpeta_dl


# ---------------------------------------------------------------------------
# a) Cola de tarjetas + corte inmediato en tabla vacia (0 entries) + backtracking
# ---------------------------------------------------------------------------
def test_cola_tarjetas_corte_inmediato_tabla_vacia_y_backtracking(tmp_path, monkeypatch):
    _aislar_entorno_descarga(tmp_path, monkeypatch)
    monkeypatch.setattr(descargar_rama, "leer_pdf_completo", lambda *_: "AUTO RECONOCE PERSONERIA SINTETICO")

    # Verifica priorizacion de cola (Estado 122 arriba, cap maximo 5)
    proc = _proc_sintetico(
        ultimas_publicaciones_visibles=[{"titulo": "Estado 122", "fecha_iso": "2026-04-15"}],
    )
    tarjetas_crudas = [
        {"index": i, "href": f"https://portal.test/det/{i}", "titulo": f"Estado {100 + i}", "info": f"Estado {100 + i} 2026-04-10", "fecha": "2026-04-10"}
        for i in range(7)
    ]
    tarjetas_crudas.append(
        {"index": 7, "href": "https://portal.test/det/122", "titulo": "Estado 122", "info": "Estado 122 2026-04-15", "fecha": "2026-04-15"}
    )
    cola_ord = descargar_rama._ordenar_tarjetas_candidatas(tarjetas_crudas, proc, fecha_obj="2026-04-15")
    assert len(cola_ord) == 5
    assert cola_ord[0]["titulo"] == "Estado 122"

    # Ahora simulamos flujo completo: tarjeta 1 (tabla vacia 0 entries -> corte en 1 intento) -> tarjeta 2 (exito)
    b64_pdf = "B64:" + base64.b64encode(PDF_VALIDO).decode("ascii")
    collect_calls_por_url = {}

    class FakePageBacktrackVacia:
        class WebAction:
            Stop = 0

        def __init__(self, _profile):
            self.loadFinished = FakeSignal()
            self.current_url = ""

        def settings(self):
            return FakeSettings()

        def triggerAction(self, *_):
            return None

        def load(self, qurl):
            self.current_url = qurl.toString() if hasattr(qurl, "toString") else str(qurl)
            self.loadFinished.emit(True)

        def runJavaScript(self, script, cb):
            if "SELECCION" in script and "querySelectorAll('select')" in script:
                cb("OK:OPCION_SINTETICA")
            elif "^buscar$" in script:
                cb("CLICKED")
            elif "ver\\s+detalle" in script and "has_next" in script:
                cb(
                    json.dumps(
                        {
                            "count": 2,
                            "url_actual": "https://portal.test/resultados",
                            "has_next": False,
                            "cards": [
                                {
                                    "index": 0,
                                    "href": "https://portal.test/detalle/tarjeta-1-vacia",
                                    "titulo": "Estado 122",
                                    "info": "Estado 122 Fecha de publicacion 2026-04-15",
                                    "fecha": "2026-04-15",
                                },
                                {
                                    "index": 1,
                                    "href": "https://portal.test/detalle/tarjeta-2-buena",
                                    "titulo": "Estado 121",
                                    "info": "Estado 121 Fecha de publicacion 2026-04-15",
                                    "fecha": "2026-04-15",
                                },
                            ],
                        }
                    )
                )
            elif "querySelectorAll('table a[href]" in script:
                collect_calls_por_url[self.current_url] = collect_calls_por_url.get(self.current_url, 0) + 1
                if "tarjeta-1-vacia" in self.current_url:
                    cb(
                        json.dumps(
                            {
                                "base_url": self.current_url,
                                "docs": [],
                                "estado_dom": {
                                    "loaders": 0,
                                    "cargando": False,
                                    "filas_visibles": 0,
                                    "info_paginacion": "Showing 0 to 0 of 0 entries",
                                    "mensaje_tabla": "No data available in table",
                                    "datatable_inicializado": True,
                                },
                            }
                        )
                    )
                else:
                    cb(
                        json.dumps(
                            {
                                "base_url": self.current_url,
                                "docs": [
                                    {
                                        "tag": "a",
                                        "nombre": "0412-2023AUTORECONOCE.pdf",
                                        "href": "https://portal.test/documents/1/2/0412-2023AUTORECONOCE.pdf/uuid-1",
                                        "en_tabla": True,
                                    }
                                ],
                                "estado_dom": {"loaders": 0, "filas_visibles": 1, "datatable_inicializado": True},
                            }
                        )
                    )
            elif "AbortController" in script:
                cb(b64_pdf)
            else:
                cb("")

    monkeypatch.setattr(descargar_rama, "QWebEnginePage", FakePageBacktrackVacia)

    res = descargar_rama.navegar_y_descargar_auto(proc, "2026-04-15", "descarga auto")
    assert res["ok"] is True
    assert res["documento_descargado"] == "0412-2023AUTORECONOCE.pdf"
    assert res["tarjetas_inspeccionadas"] == 2
    assert Path(res["archivo_guardado"]).is_file()
    # Corte inmediato: la tarjeta vacia se evaluo 1 sola vez (nunca 30 reintentos de 45s)
    assert collect_calls_por_url.get("https://portal.test/detalle/tarjeta-1-vacia") == 1


# ---------------------------------------------------------------------------
# b) Backtracking cuando tarjeta 1 no contiene el radicado y tarjeta 2 si
# ---------------------------------------------------------------------------
def test_backtracking_radicado_ausente_en_tarjeta1_exito_en_tarjeta2(tmp_path, monkeypatch):
    _aislar_entorno_descarga(tmp_path, monkeypatch)
    b64_pdf = "B64:" + base64.b64encode(PDF_VALIDO).decode("ascii")
    tarjetas_visitadas = []

    def fake_leer_pdf(ruta):
        if "estado_rama.pdf" in str(ruta):
            if len(tarjetas_visitadas) == 1:
                return f"{DESP_SINTETICO}\nESTADO No. 122\n99001400300120230099900 OTRO PROCESO\n"
            return f"{DESP_SINTETICO}\nESTADO No. 121\n{RAD_SINTETICO} AUTO ORDENA SEGUIR EJECUCION\n"
        return "AUTO ORDENA SEGUIR EJECUCION SINTETICO"

    monkeypatch.setattr(descargar_rama, "leer_pdf_completo", fake_leer_pdf)

    class FakePageRadAusente:
        class WebAction:
            Stop = 0

        def __init__(self, _profile):
            self.loadFinished = FakeSignal()
            self.current_url = ""

        def settings(self):
            return FakeSettings()

        def triggerAction(self, *_):
            return None

        def load(self, qurl):
            self.current_url = qurl.toString() if hasattr(qurl, "toString") else str(qurl)
            if "/detalle/" in self.current_url:
                tarjetas_visitadas.append(self.current_url)
            self.loadFinished.emit(True)

        def runJavaScript(self, script, cb):
            if "SELECCION" in script and "querySelectorAll('select')" in script:
                cb("OK:OPCION_SINTETICA")
            elif "^buscar$" in script:
                cb("CLICKED")
            elif "ver\\s+detalle" in script and "has_next" in script:
                cb(
                    json.dumps(
                        {
                            "count": 2,
                            "has_next": False,
                            "cards": [
                                {
                                    "index": 0,
                                    "href": "https://portal.test/detalle/estado-sin-rad",
                                    "titulo": "Estado 122",
                                    "info": "Estado 122 2026-04-15",
                                    "fecha": "2026-04-15",
                                },
                                {
                                    "index": 1,
                                    "href": "https://portal.test/detalle/estado-con-rad",
                                    "titulo": "Estado 121",
                                    "info": "Estado 121 2026-04-14",
                                    "fecha": "2026-04-14",
                                },
                            ],
                        }
                    )
                )
            elif "querySelectorAll('table a[href]" in script:
                if "estado-sin-rad" in self.current_url:
                    docs = [
                        {"tag": "a", "nombre": "ESTADO_122.pdf", "href": "https://portal.test/documents/1/ESTADO_122.pdf", "en_tabla": True},
                        {"tag": "a", "nombre": "0999-2023AUTO.pdf", "href": "https://portal.test/documents/1/0999-2023AUTO.pdf", "en_tabla": True},
                    ]
                else:
                    docs = [
                        {"tag": "a", "nombre": "ESTADO_121.pdf", "href": "https://portal.test/documents/2/ESTADO_121.pdf", "en_tabla": True},
                        {"tag": "a", "nombre": "0412-2023AUTO_EJECUCION.pdf", "href": "https://portal.test/documents/2/0412-2023AUTO_EJECUCION.pdf", "en_tabla": True},
                    ]
                cb(json.dumps({"base_url": self.current_url, "docs": docs, "estado_dom": {"loaders": 0, "filas_visibles": len(docs)}}))
            elif '.dataTables_wrapper .dataTables_filter' in script:
                cb(False)
            elif "AbortController" in script:
                cb(b64_pdf)
            else:
                cb("")

    monkeypatch.setattr(descargar_rama, "QWebEnginePage", FakePageRadAusente)

    res = descargar_rama.navegar_y_descargar_auto(_proc_sintetico(), "2026-04-15", "descarga auto")
    assert res["ok"] is True
    assert res["tarjetas_inspeccionadas"] == 2
    assert res["documento_descargado"] == "0412-2023AUTO_EJECUCION.pdf"
    assert len(tarjetas_visitadas) == 2


# ---------------------------------------------------------------------------
# c) Extraccion de /URI embebido en PDF del Estado y descarga Capa 3 + Capa 4
# ---------------------------------------------------------------------------
def test_extraccion_uri_embebido_en_pdf_estado_y_descarga_capa3_capa4(tmp_path, monkeypatch):
    _aislar_entorno_descarga(tmp_path, monkeypatch)
    uri_sharepoint = "https://ramajudicial.sharepoint.com/:b:/s/despacho/auto_0412_2023.pdf?e=AbCd"
    pdf_estado_path = tmp_path / "estado_sintetico_con_uri.pdf"
    pdf_estado_bytes = _crear_pdf_con_uri(
        pdf_estado_path,
        f"{RAD_SINTETICO} Expediente Sintetico Municipal AUTO LIBRA MANDAMIENTO",
        uri_sharepoint,
    )
    b64_estado = "B64:" + base64.b64encode(pdf_estado_bytes).decode("ascii")

    monkeypatch.setattr(
        descargar_rama,
        "leer_pdf_completo",
        lambda ruta: f"{DESP_SINTETICO}\nESTADO No. 122\n{RAD_SINTETICO} AUTO LIBRA MANDAMIENTO\n"
        if "estado_rama.pdf" in str(ruta)
        else "AUTO LIBRA MANDAMIENTO DESCARGADO DE SHAREPOINT",
    )

    urls_http_pedidas = []

    def fake_http_get(url, headers, cookies, timeout):
        urls_http_pedidas.append(url)
        return {
            "status_code": 200,
            "url_final": url,
            "content_type": "application/pdf",
            "content_disposition": 'attachment; filename="auto_0412_2023.pdf"',
            "raw": PDF_VALIDO,
        }

    monkeypatch.setattr(capas, "_http_get_resiliente", fake_http_get)

    class FakePageSoloEstado:
        class WebAction:
            Stop = 0

        def __init__(self, _profile):
            self.loadFinished = FakeSignal()

        def settings(self):
            return FakeSettings()

        def triggerAction(self, *_):
            return None

        def load(self, _qurl):
            self.loadFinished.emit(True)

        def runJavaScript(self, script, cb):
            if "querySelectorAll('table a[href]" in script:
                cb(
                    json.dumps(
                        {
                            "base_url": "https://portal.test/detalle/pub-122",
                            "docs": [
                                {
                                    "tag": "a",
                                    "nombre": "ESTADO_122.pdf",
                                    "href": "https://portal.test/documents/1/ESTADO_122.pdf",
                                    "en_tabla": True,
                                }
                            ],
                            "estado_dom": {"loaders": 0, "filas_visibles": 1},
                        }
                    )
                )
            elif "AbortController" in script:
                cb(b64_estado)
            else:
                cb("")

    monkeypatch.setattr(descargar_rama, "QWebEnginePage", FakePageSoloEstado)

    res = descargar_rama.navegar_y_descargar_auto(
        _proc_sintetico(),
        "2026-04-15",
        "descarga auto",
        enlace_directo="https://portal.test/detalle/pub-122",
    )
    assert res["ok"] is True
    assert res["capa_resuelta"] == "capa_c_uri_estado"
    assert Path(res["archivo_guardado"]).is_file()
    # Confirma que Capa 3 adapto la URL SharePoint agregando download=1
    assert any("sharepoint.com" in u and "download=1" in u for u in urls_http_pedidas)


# ---------------------------------------------------------------------------
# d) Integracion CPNU publico (sin navegador) vs proceso privado (omite sin red)
# ---------------------------------------------------------------------------
def test_integracion_cpnu_publico_sin_navegador_vs_privado_pasa_al_portal(tmp_path, monkeypatch):
    carpeta_dl = _aislar_entorno_descarga(tmp_path, monkeypatch)
    ruta_json = tmp_path / "radicados.json"
    monkeypatch.setattr(descargar_rama, "RUTA_JSON", str(ruta_json))
    monkeypatch.setattr(descargar_rama, "leer_pdf_completo", lambda *_: "AUTO CPNU PUBLICO SINTETICO")

    # 1) Proceso publico: CPNU resuelve sin abrir Chromium
    ruta_json.write_text(json.dumps({"procesos": [_proc_sintetico()]}), encoding="utf-8")
    archivo_cpnu = carpeta_dl / "auto_cpnu_publico.pdf"
    archivo_cpnu.write_bytes(PDF_VALIDO)

    def fake_cpnu_ok(rad, carpeta, proc=None, timeout=25):
        return {
            "ok": True,
            "capa": "cpnu",
            "ruta": str(archivo_cpnu),
            "formato": "pdf",
            "tamano": len(PDF_VALIDO),
            "url": "https://consultaprocesos.ramajudicial.gov.co/api/v2/Descarga/Doc/1",
            "documento": "auto_cpnu_publico.pdf",
        }

    def prohibido_navegador(*a, **kw):
        raise AssertionError("No debe abrir Chromium cuando CPNU publico resuelve la descarga")

    real_cpnu = capas.intentar_descarga_cpnu
    monkeypatch.setattr(capas, "intentar_descarga_cpnu", fake_cpnu_ok)
    monkeypatch.setattr(descargar_rama, "navegar_y_descargar_auto", prohibido_navegador)

    res_pub = descargar_rama.ejecutar_solicitud(f"Descarga el auto del radicado {RAD_SINTETICO}")
    assert res_pub["ok"] is True
    assert res_pub["capa_resuelta"] == "capa_b_cpnu"
    assert res_pub["modo"] == "cpnu"
    assert res_pub["documento_descargado"] == "auto_cpnu_publico.pdf"

    # 2) Proceso privado: CPNU real omite al instante sin red y cae al portal
    ruta_json.write_text(
        json.dumps({"procesos": [_proc_sintetico(proceso_privado_cpnu=True)]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(capas, "intentar_descarga_cpnu", real_cpnu)
    monkeypatch.setattr(
        capas.cpnu_cache,
        "_http_get_json",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("No debe hacer red para proceso privado")),
    )
    llamadas_portal = []
    monkeypatch.setattr(
        descargar_rama,
        "navegar_y_descargar_auto",
        lambda proc, fecha_obj, consulta, fecha_detectada="", enlace_directo="": (
            llamadas_portal.append(proc["radicado"]) or {"ok": True, "modo": "incognito", "documento_descargado": "portal.pdf"}
        ),
    )

    res_priv = descargar_rama.ejecutar_solicitud(f"Descarga el auto del radicado {RAD_SINTETICO}")
    assert res_priv["ok"] is True
    assert llamadas_portal == [RAD_SINTETICO]


# ---------------------------------------------------------------------------
# e) Rechazo HTML disfrazado de PDF y aceptacion de .docx / .zip con firma real
# ---------------------------------------------------------------------------
def test_rechazo_html_disfrazado_pdf_y_aceptacion_docx_zip_validos(tmp_path):
    # HTML disfrazado como .pdf -> rechazado estrictamente
    dest_pdf = tmp_path / "falso_auto.pdf"
    ok_html, mot_html, _ = descargar_rama.guardar_archivo_atomico(
        str(dest_pdf), HTML_DISFRAZADO, nombre_sugerido="falso_auto.pdf", solo_pdf=True
    )
    assert ok_html is False
    assert "pdf_firma_invalida" in mot_html or "html" in mot_html.lower()
    assert not dest_pdf.exists()

    # .docx valido con firma PK + word/document.xml -> aceptado
    docx_bytes = _crear_docx_valido()
    dest_docx = tmp_path / "auto_valido.docx"
    ok_docx, mot_docx, fmt_docx = descargar_rama.guardar_archivo_atomico(
        str(dest_docx), docx_bytes, nombre_sugerido="auto_valido.docx", solo_pdf=False
    )
    assert ok_docx is True, mot_docx
    assert fmt_docx == "docx"
    assert dest_docx.is_file()

    # .zip valido con firma PK -> aceptado
    zip_bytes = _crear_zip_valido()
    dest_zip = tmp_path / "anexos_validos.zip"
    ok_zip, mot_zip, fmt_zip = descargar_rama.guardar_archivo_atomico(
        str(dest_zip), zip_bytes, nombre_sugerido="anexos_validos.zip", solo_pdf=False
    )
    assert ok_zip is True, mot_zip
    assert fmt_zip == "zip"
    assert dest_zip.is_file()

    # Path traversal rechazado por confinar_ruta_destino
    with pytest.raises(ValueError):
        capas.confinar_ruta_destino(str(tmp_path), "../../escape.pdf")
    # _construir_nombre_destino siempre confina dentro de carpeta_destino
    ruta_seg = descargar_rama._construir_nombre_destino(
        _proc_sintetico(), "2026-04-15", "../../escape.docx", carpeta_destino=str(tmp_path)
    )
    assert Path(ruta_seg).parent.resolve() == tmp_path.resolve()
    assert ruta_seg.endswith(".docx")


# ---------------------------------------------------------------------------
# f) Triple blindaje: modo Largo vs Corto/Auto, /search y rechazo PDF ajeno
# ---------------------------------------------------------------------------
def test_modo_largo_match_corto_con_blindaje_despacho_e_identidad(tmp_path, monkeypatch):
    rad_2026 = "99001400300120260057000"
    proc_largo = _proc_sintetico(radicado=rad_2026, formato="Largo")
    proc_corto = _proc_sintetico(radicado=rad_2026, formato="Corto")
    proc_auto = _proc_sintetico(radicado=rad_2026, formato="Auto")
    proc_sin_clave = _proc_sintetico(radicado=rad_2026)

    cand_corto_rad = [
        {"nombre": "RAD. 2026-00570. AUTO REQUIERE EPS.pdf", "href": "https://portal.test/documents/1/RAD_2026-00570_AUTO.pdf"}
    ]
    cand_corto = [{"nombre": "0570-2026AUTOINADMITE.pdf", "href": "https://portal.test/documents/1/0570-2026AUTOINADMITE.pdf"}]
    cand_largo = [{"nombre": f"{rad_2026}_AUTO.pdf", "href": f"https://portal.test/documents/1/{rad_2026}_AUTO.pdf"}]

    # 1) En modo Largo con despacho_confirmado=False rechaza match corto
    assert descargar_rama._coincide_radicado_archivo(
        "RAD. 2026-00570. AUTO REQUIERE EPS.pdf", rad_2026, permitir_corto=False, proc=proc_largo
    ) == ""
    _, pts_largo_no_conf = descargar_rama._seleccionar_mejor_auto(
        cand_corto_rad, rad_2026, proc_largo, despacho_confirmado=False
    )
    assert pts_largo_no_conf < 40

    # 2) En modo Largo con despacho_confirmado=True acepta candidato de nombre corto y prioriza 23d
    doc_largo_corto, pts_largo_corto = descargar_rama._seleccionar_mejor_auto(
        cand_corto_rad, rad_2026, proc_largo, despacho_confirmado=True
    )
    assert doc_largo_corto is not None and pts_largo_corto >= 130

    doc_largo_ambos, pts_largo_ambos = descargar_rama._seleccionar_mejor_auto(
        cand_corto_rad + cand_largo, rad_2026, proc_largo, despacho_confirmado=True
    )
    assert doc_largo_ambos is not None
    assert doc_largo_ambos["nombre"] == f"{rad_2026}_AUTO.pdf"
    assert pts_largo_ambos >= 150 and pts_largo_ambos > pts_largo_corto

    # _extraer_enlace_verificado: con despacho_confirmado=True acepta corto en Largo/Corto/Auto; sin confirmacion rechaza
    pub_corta = {
        "despacho_confirmado": True,
        "fase": "corto",
        "fecha_iso": "2026-04-15",
        "enlace": "https://portal.test/documents/1/2/RAD.%202026-00570.%20AUTO.pdf/uuid-1",
    }
    pub_no_conf = dict(pub_corta, despacho_confirmado=False)
    proc_largo["historial_portal"] = [pub_corta]
    proc_corto["historial_portal"] = [pub_corta]
    proc_auto["historial_portal"] = [pub_corta]
    proc_sin_clave["historial_portal"] = [pub_corta]
    assert descargar_rama._extraer_enlace_verificado(proc_largo, fecha_obj="2026-04-15") != ""
    assert descargar_rama._extraer_enlace_verificado(proc_corto, fecha_obj="2026-04-15") != ""
    assert descargar_rama._extraer_enlace_verificado(proc_auto, fecha_obj="2026-04-15") != ""
    assert descargar_rama._extraer_enlace_verificado(proc_sin_clave, fecha_obj="2026-04-15") != ""
    assert descargar_rama._extraer_enlace_verificado(
        _proc_sintetico(radicado=rad_2026, formato="Largo", historial_portal=[pub_no_conf]),
        fecha_obj="2026-04-15",
    ) == ""

    # En modo Corto/Auto sigue aceptando 0570-2026AUTOINADMITE.pdf con despacho_confirmado=True
    doc_corto, pts_corto = descargar_rama._seleccionar_mejor_auto(cand_corto, rad_2026, proc_corto, despacho_confirmado=True)
    assert doc_corto is not None and pts_corto >= 130
    doc_auto, pts_auto = descargar_rama._seleccionar_mejor_auto(cand_corto, rad_2026, proc_auto, despacho_confirmado=True)
    assert doc_auto is not None and pts_auto >= 130

    # 3) Blindaje 3 end-to-end en modo Largo con archivo corto (RAD. 2026-00570. AUTO REQUIERE EPS.pdf):
    # rechaza y borra PDF de otro radicado/municipio, acepta PDF del mismo despacho/radicado
    if capas.LIBRERIA_PDF_ACTIVA not in ("pymupdf", "fitz") or capas._MOD_PDF is None:
        return
    carpeta_dl = _aislar_entorno_descarga(tmp_path, monkeypatch)
    monkeypatch.setattr(descargar_rama, "leer_pdf_completo", lambda *_: "AUTO REQUIERE EPS SINTETICO")

    def _pdf_txt(rad_txt: str, desp_txt: str) -> bytes:
        doc = capas._MOD_PDF.open()
        p = doc.new_page()
        p.insert_text((50, 72), f"Consejo Superior de la Judicatura\n{desp_txt}\nRadicado: {rad_txt}\nAUTO REQUIERE EPS")
        raw = doc.tobytes()
        doc.close()
        return raw

    rad_otro = "88002400300920260057000"
    b64_otro = "B64:" + base64.b64encode(_pdf_txt(rad_otro, "JUZGADO 009 CIVIL MUNICIPAL DE OTRACIUDAD")).decode("ascii")
    b64_ok = "B64:" + base64.b64encode(_pdf_txt(rad_2026, DESP_SINTETICO)).decode("ascii")

    class FakePageLargoCortoIdentidad:
        class WebAction:
            Stop = 0

        def __init__(self, _profile):
            self.loadFinished = FakeSignal()
            self.current_url = ""

        def settings(self):
            return FakeSettings()

        def triggerAction(self, *_):
            return None

        def load(self, qurl):
            self.current_url = qurl.toString() if hasattr(qurl, "toString") else str(qurl)
            self.loadFinished.emit(True)

        def runJavaScript(self, script, cb):
            if "SELECCION" in script and "querySelectorAll('select')" in script:
                cb("OK:OPCION_SINTETICA")
            elif "^buscar$" in script:
                cb("CLICKED")
            elif "ver\\s+detalle" in script and "has_next" in script:
                cb(json.dumps({
                    "count": 2,
                    "has_next": False,
                    "cards": [
                        {"index": 0, "href": "https://portal.test/detalle/t1-otro", "titulo": "Estado 10", "info": "Estado 10 2026-04-15", "fecha": "2026-04-15"},
                        {"index": 1, "href": "https://portal.test/detalle/t2-ok", "titulo": "Estado 9", "info": "Estado 9 2026-04-15", "fecha": "2026-04-15"},
                    ],
                }))
            elif "querySelectorAll('table a[href]" in script:
                if "t1-otro" in self.current_url:
                    cb(json.dumps({
                        "base_url": self.current_url,
                        "docs": [{"tag": "a", "nombre": "RAD. 2026-00570. AUTO AJENO.pdf", "href": "https://portal.test/documents/1/RAD_2026-00570_AJENO.pdf", "en_tabla": True}],
                        "estado_dom": {"loaders": 0, "filas_visibles": 1},
                    }))
                else:
                    cb(json.dumps({
                        "base_url": self.current_url,
                        "docs": [{"tag": "a", "nombre": "RAD. 2026-00570. AUTO REQUIERE EPS.pdf", "href": "https://portal.test/documents/2/RAD_2026-00570_OK.pdf", "en_tabla": True}],
                        "estado_dom": {"loaders": 0, "filas_visibles": 1},
                    }))
            elif "AbortController" in script:
                cb(b64_otro if "AJENO" in script else b64_ok)
            else:
                cb("")

    monkeypatch.setattr(descargar_rama, "QWebEnginePage", FakePageLargoCortoIdentidad)
    res_largo = descargar_rama.navegar_y_descargar_auto(
        _proc_sintetico(radicado=rad_2026, formato="Largo"), "2026-04-15", "descarga auto"
    )
    assert res_largo["ok"] is True
    assert res_largo["tarjetas_inspeccionadas"] == 2
    assert res_largo["documento_descargado"] == "RAD. 2026-00570. AUTO REQUIERE EPS.pdf"
    archivos_en_disco = [p.name for p in carpeta_dl.iterdir()]
    assert not any("AJENO" in n.upper() for n in archivos_en_disco)
    assert any("REQUIERE" in n.upper() for n in archivos_en_disco)


def test_blindaje1_js_filter_y_recolectar_docs_ignoran_search_y_degradan_contexto(tmp_path, monkeypatch):
    # Contrato estático de JS_FILTER_DOCS: confinado a DataTables y sin btn.click()
    assert ".dataTables_wrapper .dataTables_filter" in descargar_rama.JS_FILTER_DOCS
    assert "document.querySelectorAll('input" not in descargar_rama.JS_FILTER_DOCS
    assert "btn.click()" not in descargar_rama.JS_FILTER_DOCS
    assert "SearchBarPortlet" in descargar_rama.JS_FILTER_DOCS

    # _parsear_respuesta_collect_docs descarta resultados de /search y enlaces fuera de tabla
    raw_search = json.dumps({
        "base_url": "https://publicacionesprocesales.ramajudicial.gov.co/web/publicaciones-procesales/search?q=0412",
        "docs": [
            {
                "tag": "a",
                "nombre": "0412-2023AUTO_OTRO_JUZGADO.pdf",
                "href": "https://publicacionesprocesales.ramajudicial.gov.co/documents/9/9/0412-2023AUTO_OTRO_JUZGADO.pdf",
                "en_tabla": False,
            }
        ],
        "estado_dom": {"loaders": 0, "filas_visibles": 1},
    })
    docs_search, est_search = descargar_rama._parsear_respuesta_collect_docs(raw_search)
    assert docs_search == []
    assert est_search.get("perdida_contexto") is True

    raw_fuera_tabla = json.dumps({
        "base_url": "https://publicacionesprocesales.ramajudicial.gov.co/web/publicaciones-procesales/inicio?p_p_id=pub&detail.jsp",
        "docs": [
            {
                "tag": "a",
                "nombre": "0412-2023FUERA.pdf",
                "href": "https://publicacionesprocesales.ramajudicial.gov.co/documents/9/9/0412-2023FUERA.pdf",
                "en_tabla": False,
            }
        ],
        "estado_dom": {"loaders": 0, "filas_visibles": 0},
    })
    docs_ft, est_ft = descargar_rama._parsear_respuesta_collect_docs(raw_fuera_tabla)
    assert docs_ft == []
    assert not est_ft.get("perdida_contexto")

    # Flujo integrado: si la tarjeta cae en /search, descarta y hace backtracking a la siguiente tarjeta
    _aislar_entorno_descarga(tmp_path, monkeypatch)
    monkeypatch.setattr(descargar_rama, "leer_pdf_completo", lambda *_: "AUTO SINTETICO VALIDO")
    b64_pdf = "B64:" + base64.b64encode(PDF_VALIDO).decode("ascii")

    class FakePageSearchLeak:
        class WebAction:
            Stop = 0

        def __init__(self, _profile):
            self.loadFinished = FakeSignal()
            self.current_url = ""

        def settings(self):
            return FakeSettings()

        def triggerAction(self, *_):
            return None

        def load(self, qurl):
            self.current_url = qurl.toString() if hasattr(qurl, "toString") else str(qurl)
            self.loadFinished.emit(True)

        def runJavaScript(self, script, cb):
            if "SELECCION" in script and "querySelectorAll('select')" in script:
                cb("OK:OPCION_SINTETICA")
            elif "^buscar$" in script:
                cb("CLICKED")
            elif "ver\\s+detalle" in script and "has_next" in script:
                cb(json.dumps({
                    "count": 2,
                    "has_next": False,
                    "cards": [
                        {"index": 0, "href": "https://portal.test/search?q=0412", "titulo": "Estado 122", "info": "Estado 122 2026-04-15", "fecha": "2026-04-15"},
                        {"index": 1, "href": "https://portal.test/detalle/pub-121", "titulo": "Estado 121", "info": "Estado 121 2026-04-15", "fecha": "2026-04-15"},
                    ],
                }))
            elif "querySelectorAll('table a[href]" in script:
                if "/search" in self.current_url:
                    cb(raw_search)
                else:
                    cb(json.dumps({
                        "base_url": self.current_url,
                        "docs": [{
                            "tag": "a",
                            "nombre": f"{RAD_SINTETICO}_AUTO_REAL.pdf",
                            "href": f"https://portal.test/documents/1/{RAD_SINTETICO}_AUTO_REAL.pdf",
                            "en_tabla": True,
                        }],
                        "estado_dom": {"loaders": 0, "filas_visibles": 1, "datatable_inicializado": True},
                    }))
            elif "AbortController" in script:
                cb(b64_pdf)
            else:
                cb("")

    monkeypatch.setattr(descargar_rama, "QWebEnginePage", FakePageSearchLeak)
    res = descargar_rama.navegar_y_descargar_auto(_proc_sintetico(), "2026-04-15", "descarga auto")
    assert res["ok"] is True
    assert res["tarjetas_inspeccionadas"] == 2
    assert res["documento_descargado"] == f"{RAD_SINTETICO}_AUTO_REAL.pdf"


def test_extraer_encabezado_despacho_ignora_consejo_superior():
    texto = (
        "República de Colombia\n"
        "Rama Judicial del Poder Público\n"
        "Consejo Superior de la Judicatura\n"
        "JUZGADO 001 CIVIL MUNICIPAL DE CIUDADPRUEBA\n"
        "ESTADO No. 15\n"
    )
    enc = descargar_rama.extraer_encabezado_despacho(texto)
    assert "CONSEJO SUPERIOR" not in enc.upper()
    assert "JUZGADO 001 CIVIL MUNICIPAL" in enc.upper()


def test_blindaje3_backtracking_si_pdf_descargado_pertenece_a_otro_radicado(tmp_path, monkeypatch):
    if capas.LIBRERIA_PDF_ACTIVA not in ("pymupdf", "fitz") or capas._MOD_PDF is None:
        pytest.skip("PyMuPDF no disponible")
    carpeta_dl = _aislar_entorno_descarga(tmp_path, monkeypatch)
    monkeypatch.setattr(descargar_rama, "leer_pdf_completo", lambda *_: "AUTO SINTETICO")

    def _pdf_con_rad(rad_txt: str, desp_txt: str) -> bytes:
        doc = capas._MOD_PDF.open()
        p = doc.new_page()
        p.insert_text((50, 72), f"Consejo Superior de la Judicatura\n{desp_txt}\nRadicado: {rad_txt}\nAUTO")
        raw = doc.tobytes()
        doc.close()
        return raw

    rad_ajeno = "88002400300920230041200"
    b64_ajeno = "B64:" + base64.b64encode(_pdf_con_rad(rad_ajeno, "JUZGADO 009 CIVIL MUNICIPAL DE OTRACIUDAD")).decode("ascii")
    b64_propio = "B64:" + base64.b64encode(_pdf_con_rad(RAD_SINTETICO, DESP_SINTETICO)).decode("ascii")

    class FakePagePdfAjenoLuegoPropio:
        class WebAction:
            Stop = 0

        def __init__(self, _profile):
            self.loadFinished = FakeSignal()
            self.current_url = ""

        def settings(self):
            return FakeSettings()

        def triggerAction(self, *_):
            return None

        def load(self, qurl):
            self.current_url = qurl.toString() if hasattr(qurl, "toString") else str(qurl)
            self.loadFinished.emit(True)

        def runJavaScript(self, script, cb):
            if "SELECCION" in script and "querySelectorAll('select')" in script:
                cb("OK:OPCION_SINTETICA")
            elif "^buscar$" in script:
                cb("CLICKED")
            elif "ver\\s+detalle" in script and "has_next" in script:
                cb(json.dumps({
                    "count": 2,
                    "has_next": False,
                    "cards": [
                        {"index": 0, "href": "https://portal.test/detalle/t1-ajeno", "titulo": "Estado 122", "info": "Estado 122 2026-04-15", "fecha": "2026-04-15"},
                        {"index": 1, "href": "https://portal.test/detalle/t2-propio", "titulo": "Estado 121", "info": "Estado 121 2026-04-15", "fecha": "2026-04-15"},
                    ],
                }))
            elif "querySelectorAll('table a[href]" in script:
                if "t1-ajeno" in self.current_url:
                    cb(json.dumps({
                        "base_url": self.current_url,
                        "docs": [{"tag": "a", "nombre": "0412-2023AUTO_AJENO.pdf", "href": "https://portal.test/documents/1/0412-2023AUTO_AJENO.pdf", "en_tabla": True}],
                        "estado_dom": {"loaders": 0, "filas_visibles": 1},
                    }))
                else:
                    cb(json.dumps({
                        "base_url": self.current_url,
                        "docs": [{"tag": "a", "nombre": "0412-2023AUTO_PROPIO.pdf", "href": "https://portal.test/documents/2/0412-2023AUTO_PROPIO.pdf", "en_tabla": True}],
                        "estado_dom": {"loaders": 0, "filas_visibles": 1},
                    }))
            elif "AbortController" in script:
                cb(b64_ajeno if "AJENO" in script else b64_propio)
            else:
                cb("")

    monkeypatch.setattr(descargar_rama, "QWebEnginePage", FakePagePdfAjenoLuegoPropio)
    res = descargar_rama.navegar_y_descargar_auto(_proc_sintetico(), "2026-04-15", "descarga auto")
    assert res["ok"] is True
    assert res["tarjetas_inspeccionadas"] == 2
    assert res["documento_descargado"] == "0412-2023AUTO_PROPIO.pdf"
    # El PDF ajeno fue eliminado sin dejar rastro en disco
    archivos_en_disco = [p.name for p in carpeta_dl.iterdir()]
    assert not any("AJENO" in n.upper() for n in archivos_en_disco)
    assert any("PROPIO" in n.upper() for n in archivos_en_disco)


# ---------------------------------------------------------------------------
# g) Paginacion completa DataTables en detalle (pagina 2+) + radicado 23d con separadores
# ---------------------------------------------------------------------------
def test_paginacion_datatables_pagina2_y_radicado_23d_con_guiones_en_modo_largo(tmp_path, monkeypatch):
    _aislar_entorno_descarga(tmp_path, monkeypatch)
    monkeypatch.setattr(descargar_rama, "leer_pdf_completo", lambda *_: "AUTO SINTETICO PAGINA 2")
    b64_pdf = "B64:" + base64.b64encode(PDF_VALIDO).decode("ascii")

    # Contrato estatico de JS_NEXT_DOCS_PAGE: confinado a DataTables y verifica /search y detail.jsp
    assert ".dataTables_wrapper" in descargar_rama.JS_NEXT_DOCS_PAGE
    assert "SearchBarPortlet" in descargar_rama.JS_NEXT_DOCS_PAGE
    assert "detail\\.jsp" in descargar_rama.JS_NEXT_DOCS_PAGE

    rad_guiones = "99001-40-03-001-2023-00412-00"
    rad_bajo = "99001_40_03_001_2023_00412_00"
    rad_esp = "99001 40 03 001 2023 00412 00"
    proc_largo = _proc_sintetico(formato="Largo")

    # Normalizacion de separadores en 23 digitos; corto solo permitido cuando permitir_corto=True (despacho confirmado)
    assert descargar_rama._coincide_radicado_archivo(f"AUTO_{rad_guiones}.pdf", RAD_SINTETICO, proc=proc_largo) == "completo"
    assert descargar_rama._coincide_radicado_archivo(f"AUTO_{rad_bajo}.pdf", RAD_SINTETICO, proc=proc_largo) == "completo"
    assert descargar_rama._coincide_radicado_archivo(f"AUTO_{rad_esp}.pdf", RAD_SINTETICO, proc=proc_largo) == "completo"
    assert descargar_rama._coincide_radicado_archivo("0412-2023_AUTO_CORTO.pdf", RAD_SINTETICO, permitir_corto=False, proc=proc_largo) == ""
    assert descargar_rama._coincide_radicado_archivo("0412-2023_AUTO_CORTO.pdf", RAD_SINTETICO, permitir_corto=True, proc=proc_largo) == "corto"

    llamadas_filter = []
    llamadas_next = []

    class FakePagePaginacionDT:
        class WebAction:
            Stop = 0

        def __init__(self, _profile):
            self.loadFinished = FakeSignal()
            self.current_url = ""
            self.dt_page = 1

        def settings(self):
            return FakeSettings()

        def triggerAction(self, *_):
            return None

        def load(self, qurl):
            self.current_url = qurl.toString() if hasattr(qurl, "toString") else str(qurl)
            self.dt_page = 1
            self.loadFinished.emit(True)

        def runJavaScript(self, script, cb):
            if "SELECCION" in script and "querySelectorAll('select')" in script:
                cb("OK:OPCION_SINTETICA")
            elif "^buscar$" in script:
                cb("CLICKED")
            elif "ver\\s+detalle" in script and "has_next" in script:
                cb(json.dumps({
                    "count": 1,
                    "has_next": False,
                    "cards": [
                        {
                            "index": 0,
                            "href": "https://publicacionesprocesales.ramajudicial.gov.co/web/publicaciones-procesales/inicio?p_p_id=pub&detail.jsp",
                            "titulo": "ESTADO N° 054",
                            "info": "ESTADO N° 054 Fecha de publicacion 2026-04-15",
                            "fecha": "2026-04-15",
                        }
                    ],
                }))
            elif "querySelectorAll('table a[href]" in script:
                if self.dt_page == 1:
                    docs = [
                        {"tag": "a", "nombre": f"99001-40-03-001-2023-0000{i}-00.pdf", "href": f"https://portal.test/documents/1/doc_{i}.pdf", "en_tabla": True}
                        for i in range(1, 11)
                    ]
                    cb(json.dumps({
                        "base_url": self.current_url,
                        "docs": docs,
                        "estado_dom": {"loaders": 0, "filas_visibles": 10, "datatable_inicializado": True, "dt_has_next": True, "dt_pagina_actual": 1},
                    }))
                else:
                    docs = [
                        {"tag": "a", "nombre": f"AUTO_{rad_guiones}.pdf", "href": f"https://portal.test/documents/1/AUTO_{rad_guiones}.pdf", "en_tabla": True},
                    ]
                    cb(json.dumps({
                        "base_url": self.current_url,
                        "docs": docs,
                        "estado_dom": {"loaders": 0, "filas_visibles": 1, "datatable_inicializado": True, "dt_has_next": False, "dt_pagina_actual": 2},
                    }))
            elif "paginate_button.next" in script and "CONTEXT_LOST" in script:
                llamadas_next.append(self.dt_page)
                self.dt_page += 1
                cb("CLICKED")
            elif ".dataTables_wrapper .dataTables_filter" in script:
                llamadas_filter.append(script)
                cb(True)
            elif "AbortController" in script:
                cb(b64_pdf)
            else:
                cb("")

    monkeypatch.setattr(descargar_rama, "QWebEnginePage", FakePagePaginacionDT)
    res = descargar_rama.navegar_y_descargar_auto(proc_largo, "2026-04-15", "descarga auto")
    assert res["ok"] is True
    assert res["documento_descargado"] == f"AUTO_{rad_guiones}.pdf"
    assert res["paginas_dt_recorridas"] == 2
    assert len(llamadas_next) == 1
    # En modo Largo no depende de filtrar 23 digitos crudos en la caja de texto
    assert llamadas_filter == []


# ---------------------------------------------------------------------------
# h) Priorizacion por titulo ESTADO N° y ampliacion de ventana a fecha_detectada
# ---------------------------------------------------------------------------
def test_priorizacion_estado_num_con_simbolo_grado_y_fallback_fecha_detectada(tmp_path, monkeypatch):
    _aislar_entorno_descarga(tmp_path, monkeypatch)
    monkeypatch.setattr(descargar_rama, "leer_pdf_completo", lambda *_: "AUTO SINTETICO ESTADO 54")
    b64_pdf = "B64:" + base64.b64encode(PDF_VALIDO).decode("ascii")

    proc = _proc_sintetico(
        formato="Largo",
        ultimas_publicaciones_visibles=[
            {
                "fecha": "2026-11-26",
                "fecha_detectada": "2026-12-16",
                "archivo": "ESTADO N° 054 DE 2026.pdf",
                "descripcion": "PUBLICACION ESTADO N° 054",
                "despacho_confirmado": True,
            }
        ],
    )
    assert descargar_rama.es_documento_estado_general("ESTADO N° 054 DE 2026.pdf") is True

    # Verifica que ESTADO N° 054 rankea primero incluso frente a otra tarjeta de la misma fecha
    tarjetas = [
        {"index": 0, "href": "https://portal.test/det/a", "titulo": "AVISO GENERAL", "info": "AVISO GENERAL 2026-11-26", "fecha": "2026-11-26"},
        {"index": 1, "href": "https://portal.test/det/b", "titulo": "ESTADO N° 54", "info": "ESTADO N° 54 2026-11-26", "fecha": "2026-11-26"},
    ]
    cola = descargar_rama._ordenar_tarjetas_candidatas(tarjetas, proc, fecha_obj="2026-11-26")
    assert cola[0]["titulo"] == "ESTADO N° 54"

    # Simula que ventana inicial (2026-11-26) solo tiene tarjeta vacia y ventana fecha_detectada (2026-12-16) trae el auto
    busquedas_rangos = []

    class FakePageVentanaDetectada:
        class WebAction:
            Stop = 0

        def __init__(self, _profile):
            self.loadFinished = FakeSignal()
            self.current_url = ""
            self.es_segunda_ventana = False

        def settings(self):
            return FakeSettings()

        def triggerAction(self, *_):
            return None

        def load(self, qurl):
            self.current_url = qurl.toString() if hasattr(qurl, "toString") else str(qurl)
            self.loadFinished.emit(True)

        def runJavaScript(self, script, cb):
            if "SELECCION" in script and "querySelectorAll('select')" in script:
                cb("OK:OPCION_SINTETICA")
            elif "^buscar$" in script:
                if "2026-12-16" in script:
                    self.es_segunda_ventana = True
                    busquedas_rangos.append("fecha_detectada")
                else:
                    busquedas_rangos.append("fecha_obj")
                cb("CLICKED")
            elif "ver\\s+detalle" in script and "has_next" in script:
                if not self.es_segunda_ventana:
                    cb(json.dumps({
                        "count": 1,
                        "has_next": False,
                        "cards": [
                            {"index": 0, "href": "https://portal.test/detalle/vacia-nov", "titulo": "Estado 53", "info": "Estado 53 2026-11-26", "fecha": "2026-11-26"}
                        ],
                    }))
                else:
                    cb(json.dumps({
                        "count": 1,
                        "has_next": False,
                        "cards": [
                            {"index": 0, "href": "https://portal.test/detalle/estado-54-dic", "titulo": "ESTADO N° 054", "info": "ESTADO N° 054 2026-12-16", "fecha": "2026-12-16"}
                        ],
                    }))
            elif "querySelectorAll('table a[href]" in script:
                if "vacia-nov" in self.current_url:
                    cb(json.dumps({
                        "base_url": self.current_url,
                        "docs": [],
                        "estado_dom": {"loaders": 0, "filas_visibles": 0, "mensaje_tabla": "No data available in table", "datatable_inicializado": True},
                    }))
                else:
                    cb(json.dumps({
                        "base_url": self.current_url,
                        "docs": [
                            {"tag": "a", "nombre": f"{RAD_SINTETICO}_AUTO.pdf", "href": f"https://portal.test/documents/1/{RAD_SINTETICO}_AUTO.pdf", "en_tabla": True}
                        ],
                        "estado_dom": {"loaders": 0, "filas_visibles": 1, "datatable_inicializado": True},
                    }))
            elif "AbortController" in script:
                cb(b64_pdf)
            else:
                cb("")

    monkeypatch.setattr(descargar_rama, "QWebEnginePage", FakePageVentanaDetectada)
    res = descargar_rama.navegar_y_descargar_auto(proc, "2026-11-26", "descarga auto", fecha_detectada="2026-12-16")
    assert res["ok"] is True
    assert "fecha_detectada" in busquedas_rangos
    assert res["documento_descargado"] == f"{RAD_SINTETICO}_AUTO.pdf"
    assert res["tarjetas_inspeccionadas"] == 2


def test_validar_identidad_pdf_acepta_sufijo_oficial_municipio_y_rechaza_otro():
    if capas.LIBRERIA_PDF_ACTIVA not in ("pymupdf", "fitz") or capas._MOD_PDF is None:
        pytest.skip("PyMuPDF no disponible")

    def _pdf_mem(texto: str) -> bytes:
        doc = capas._MOD_PDF.open()
        p = doc.new_page()
        p.insert_text((50, 72), texto)
        raw = doc.tobytes()
        doc.close()
        return raw

    proc = _proc_sintetico()
    # Mismo municipio con sufijo oficial ("DE INDIAS") -> valido
    pdf_sufijo = _pdf_mem(f"{DESP_SINTETICO} DE INDIAS\nRadicado: {RAD_SINTETICO}\nAUTO")
    res_ok = capas.validar_identidad_procesal_pdf(pdf_sufijo, proc, RAD_SINTETICO)
    assert res_ok["ok"] is True

    # Municipio contradictorio real -> sigue rechazado
    pdf_otro = _pdf_mem(f"JUZGADO 001 CIVIL MUNICIPAL DE OTRACIUDAD\nRadicado: {RAD_SINTETICO}\nAUTO")
    res_bad = capas.validar_identidad_procesal_pdf(pdf_otro, proc, RAD_SINTETICO)
    assert res_bad["ok"] is False
    assert res_bad["motivo"] == "municipio_contradictorio"


# ---------------------------------------------------------------------------
# i) Corte limpio por presupuesto global de tiempo (85s) sin colgarse
# ---------------------------------------------------------------------------
def test_corte_limpio_por_presupuesto_de_tiempo_devuelve_json_valido(tmp_path, monkeypatch):
    _aislar_entorno_descarga(tmp_path, monkeypatch)

    assert descargar_rama.PRESUPUESTO_GLOBAL_SEGUNDOS == 85.0
    assert descargar_rama.MARGEN_VENTANA_ADICIONAL_SEGUNDOS == 20.0
    assert descargar_rama.MAX_TARJETAS_TOTAL_SESION == 5

    # Reloj determinista que avanza al abrir cada tarjeta hasta superar 85s
    reloj = {"t": 1000.0}
    monkeypatch.setattr(descargar_rama.time, "monotonic", lambda: reloj["t"])

    ventanas_abiertas = []
    tarjetas_abiertas = []

    class FakePagePresupuesto:
        class WebAction:
            Stop = 0

        def __init__(self, _profile):
            self.loadFinished = FakeSignal()
            self.current_url = ""

        def settings(self):
            return FakeSettings()

        def triggerAction(self, *_):
            return None

        def load(self, qurl):
            self.current_url = qurl.toString() if hasattr(qurl, "toString") else str(qurl)
            if "/inicio" in self.current_url:
                ventanas_abiertas.append(self.current_url)
            elif "/detalle/" in self.current_url:
                tarjetas_abiertas.append(self.current_url)
                # Simula costo de 50s por tarjeta: tras 2 tarjetas supera los 85s
                reloj["t"] += 50.0
            self.loadFinished.emit(True)

        def runJavaScript(self, script, cb):
            if "SELECCION" in script and "querySelectorAll('select')" in script:
                cb("OK:OPCION_SINTETICA")
            elif "^buscar$" in script:
                cb("CLICKED")
            elif "ver\\s+detalle" in script and "has_next" in script:
                cb(
                    json.dumps(
                        {
                            "count": 3,
                            "has_next": False,
                            "cards": [
                                {
                                    "index": 0,
                                    "href": "https://portal.test/detalle/t1",
                                    "titulo": "Estado 101",
                                    "info": "Estado 101 2026-04-15",
                                    "fecha": "2026-04-15",
                                },
                                {
                                    "index": 1,
                                    "href": "https://portal.test/detalle/t2",
                                    "titulo": "Estado 100",
                                    "info": "Estado 100 2026-04-14",
                                    "fecha": "2026-04-14",
                                },
                                {
                                    "index": 2,
                                    "href": "https://portal.test/detalle/t3",
                                    "titulo": "Estado 99",
                                    "info": "Estado 99 2026-04-13",
                                    "fecha": "2026-04-13",
                                },
                            ],
                        }
                    )
                )
            elif "querySelectorAll('table a[href]" in script:
                cb(
                    json.dumps(
                        {
                            "base_url": self.current_url,
                            "docs": [],
                            "estado_dom": {
                                "loaders": 0,
                                "cargando": False,
                                "filas_visibles": 0,
                                "mensaje_tabla": "No data available in table",
                                "datatable_inicializado": True,
                            },
                        }
                    )
                )
            else:
                cb("")

    monkeypatch.setattr(descargar_rama, "QWebEnginePage", FakePagePresupuesto)

    res = descargar_rama.navegar_y_descargar_auto(
        _proc_sintetico(), "2026-04-15", "descarga auto", fecha_detectada="2026-04-20"
    )
    # Debe devolver JSON serializable y estructurado sin colgarse
    payload_json = json.loads(json.dumps(res, ensure_ascii=False))
    assert payload_json["ok"] is False
    assert payload_json["timeout_presupuesto"] is True
    assert payload_json["presupuesto_segundos"] == 85.0
    assert payload_json["tarjetas_inspeccionadas"] == 2
    assert len(tarjetas_abiertas) == 2
    # Nunca debe abrir una segunda ventana adicional ni la 3ra tarjeta tras agotar 85s
    assert len(ventanas_abiertas) == 1
    assert "capas revisadas" in payload_json["mensaje_usuario"].lower()
    assert "tarjetas revisadas" in payload_json["mensaje_usuario"].lower()
    assert isinstance(payload_json["capas_intentadas"], list) and payload_json["capas_intentadas"]
    assert payload_json["nav_search"] == 0


# ---------------------------------------------------------------------------
# j) Modo aislado (GEMMA_DOCS_DIR temporal / GEMMA_MODO_AISLADO=1) y nav_search
# ---------------------------------------------------------------------------
def test_modo_aislado_no_escribe_fuera_de_temporal_y_retorna_nav_search(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMMA_MODO_AISLADO", raising=False)
    monkeypatch.delenv("GEMMA_DOCS_DIR", raising=False)
    assert descargar_rama._en_modo_aislado() is False

    casos_real = Path(descargar_rama.BASE) / "Casos"
    monkeypatch.setenv("GEMMA_DOCS_DIR", str(casos_real))
    assert descargar_rama._en_modo_aislado() is False

    monkeypatch.setenv("GEMMA_DOCS_DIR", str(tmp_path))
    assert descargar_rama._en_modo_aislado() is True

    monkeypatch.delenv("GEMMA_DOCS_DIR", raising=False)
    monkeypatch.setenv("GEMMA_MODO_AISLADO", "1")
    assert descargar_rama._en_modo_aislado() is True

    # Verifica 0 escrituras en terminos, carpeta probatoria, degradacion y bitacora con GEMMA_DOCS_DIR temporal
    monkeypatch.delenv("GEMMA_MODO_AISLADO", raising=False)
    monkeypatch.setenv("GEMMA_DOCS_DIR", str(tmp_path))

    escrituras_prohibidas = []

    def _prohibido(nombre):
        def _fn(*a, **kw):
            escrituras_prohibidas.append(nombre)
            raise AssertionError(f"Escritura prohibida en modo aislado: {nombre}")
        return _fn

    monkeypatch.setattr(descargar_rama.terminos_rama, "registrar_desde_pdf", _prohibido("terminos_json_xlsx"))
    monkeypatch.setattr(descargar_rama.terminos_rama, "estado_alerta_y_carpeta_proceso", _prohibido("carpeta_terminos"))
    monkeypatch.setattr(descargar_rama.degradacion_servicios, "limpiar_checkpoint", _prohibido("limpiar_checkpoint"))
    monkeypatch.setattr(descargar_rama.degradacion_servicios, "guardar_checkpoint", _prohibido("guardar_checkpoint"))
    monkeypatch.setattr(descargar_rama.bitacora_ejecucion, "registrar", _prohibido("bitacora_jsonl"))
    monkeypatch.setattr(descargar_rama, "leer_pdf_completo", lambda *_: "AUTO SINTETICO AISLADO")

    ruta_json = tmp_path / "radicados.json"
    ruta_json.write_text(json.dumps({"procesos": [_proc_sintetico()]}), encoding="utf-8")
    monkeypatch.setattr(descargar_rama, "RUTA_JSON", str(ruta_json))

    dl_dir = tmp_path / "Descargas_Rama"
    dl_dir.mkdir(parents=True, exist_ok=True)
    archivo_cpnu = dl_dir / "auto_aislado.pdf"
    archivo_cpnu.write_bytes(PDF_VALIDO)

    monkeypatch.setattr(
        capas,
        "intentar_descarga_cpnu",
        lambda rad, carpeta, proc=None, timeout=25: {
            "ok": True,
            "capa": "cpnu",
            "ruta": str(archivo_cpnu),
            "formato": "pdf",
            "tamano": len(PDF_VALIDO),
            "documento": "auto_aislado.pdf",
        },
    )

    descargar_rama.log("Mensaje de prueba aislado", nivel="INFO")
    res = descargar_rama.ejecutar_solicitud(f"Descarga el auto del radicado {RAD_SINTETICO}")
    payload = json.loads(json.dumps(res, ensure_ascii=False))
    assert payload["ok"] is True
    assert payload["nav_search"] == 0
    assert isinstance(payload["nav_search"], int)
    assert payload["terminos_detectados_y_calculados"] == []
    assert payload["registro_probatorio"] is None
    assert escrituras_prohibidas == []
    assert Path(payload["archivo_guardado"]).resolve().is_relative_to(tmp_path.resolve())




