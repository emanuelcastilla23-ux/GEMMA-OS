"""Pruebas unitarias para las 4 capas de descarga robusta de providencias."""

from __future__ import annotations

import io
import os
import zipfile

import pytest

import cpnu_cache
import descarga_providencias_capas as capas


def _crear_zip_bytes(entradas: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for nombre, contenido in entradas.items():
            zf.writestr(nombre, contenido)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# a) Capa 2: tabla_portal_vacia
# ---------------------------------------------------------------------------


def test_tabla_portal_vacia_estados():
    assert capas.tabla_portal_vacia({
        "loaders": 0,
        "texto_tabla": "No data available in table",
        "filas_visibles": 0,
    }) is True
    assert capas.tabla_portal_vacia({
        "loaders": 0,
        "info_paginacion": "Showing 0 to 0 of 0 entries",
    }) is True
    assert capas.tabla_portal_vacia({
        "loaders": 0,
        "texto": "Ningún dato disponible en esta tabla",
    }) is True
    assert capas.tabla_portal_vacia({
        "loaders": 0,
        "info_paginacion": "Mostrando 0 de 0 registros",
    }) is True
    assert capas.tabla_portal_vacia({
        "loaders": 0,
        "datatable_inicializado": True,
        "filas_visibles": 0,
    }) is True

    # Cargando con loader -> nunca vacía todavía
    assert capas.tabla_portal_vacia({
        "loaders": 1,
        "texto_tabla": "No data available in table",
        "filas_visibles": 0,
    }) is False
    assert capas.tabla_portal_vacia({
        "loaders": 0,
        "cargando": True,
        "datatable_inicializado": True,
        "filas_visibles": 0,
    }) is False

    # Con filas visibles -> no vacía
    assert capas.tabla_portal_vacia({
        "loaders": 0,
        "datatable_inicializado": True,
        "filas_visibles": 2,
        "texto": "Mostrando 1 a 2 de 2",
    }) is False


# ---------------------------------------------------------------------------
# b) Capa 2: normalizar_candidatos_dom
# ---------------------------------------------------------------------------


def test_normalizar_candidatos_dom_fuentes_y_descarte():
    base = "https://publicacionesprocesales.ramajudicial.gov.co"
    items = [
        {
            "tag": "a",
            "href": "/documents/101/202/Auto%20Admisorio%202026.pdf/123e4567-e89b-12d3-a456-426614174000",
            "texto": "Descargar",
        },
        {
            "tag": "a",
            "href": "https://org.sharepoint.com/:b:/s/juzgado/AbCdEf?e=xyz",
            "texto": "Providencia.pdf",
        },
        {
            "tag": "a",
            "href": "https://1drv.ms/b/s!FakeToken123",
            "texto": "Auto OneDrive",
        },
        {
            "tag": "a",
            "href": "https://drive.google.com/file/d/1AbCdEfGhIjKlMnOp/view?usp=sharing",
            "texto": "Anexo.zip",
        },
        {
            "tag": "iframe",
            "src": "https://visor.ejemplo.gov.co/preview?file=estado_01.pdf",
        },
        {
            "tag": "button",
            "onclick": "window.open('/archivos/notificacion_sintetica.eml')",
            "texto": "Ver correo",
        },
        # Basura / navegación que debe descartarse
        {"tag": "a", "href": "javascript:void(0)", "texto": "Nada"},
        {"tag": "a", "href": "#", "texto": "Inicio"},
        {"tag": "a", "href": "/c/portal/login", "texto": "Ingresar"},
        {"tag": "a", "href": "https://login.microsoftonline.com/common/oauth2/authorize"},
        {"tag": "a", "href": "mailto:juzgado@ejemplo.gov.co"},
        # Duplicado del primer enlace Liferay
        {
            "tag": "a",
            "href": "/documents/101/202/Auto%20Admisorio%202026.pdf/123e4567-e89b-12d3-a456-426614174000",
            "texto": "Repetido",
        },
    ]

    res = capas.normalizar_candidatos_dom(items, base_url=base)
    assert len(res) == 6

    por_fuente = {r["tipo_fuente"]: r for r in res}
    assert set(por_fuente.keys()) == {"liferay", "sharepoint", "onedrive", "gdrive", "iframe", "directo"}

    assert por_fuente["liferay"]["nombre"] == "Auto Admisorio 2026.pdf"
    assert por_fuente["liferay"]["extension"] == ".pdf"
    assert por_fuente["iframe"]["nombre"] == "estado_01.pdf"
    assert por_fuente["directo"]["extension"] == ".eml"


# ---------------------------------------------------------------------------
# c) Capa 2: extraer_uris_pdf_estado
# ---------------------------------------------------------------------------


def test_extraer_uris_pdf_estado_pdf_sintetico(tmp_path, monkeypatch):
    rad_obj = "99001310300120260012300"
    rad_otro = "99001310300120260099900"
    pdf_path = tmp_path / "estado_sintetico.pdf"

    if capas.LIBRERIA_PDF_ACTIVA in ("pymupdf", "fitz") and capas._MOD_PDF is not None:
        mod = capas._MOD_PDF
        doc = mod.open()
        page = doc.new_page(width=595, height=842)
        page.insert_text((40, 100), f"Radicado {rad_otro} - Proceso B - Ver auto")
        page.insert_link({
            "kind": mod.LINK_URI,
            "from": mod.Rect(300, 88, 420, 108),
            "uri": "https://portal.ejemplo.gov.co/documents/1/2/otro_auto.pdf",
        })
        page.insert_text((40, 220), f"Radicado {rad_obj} - Parte Sintetica Alpha - Ver providencia")
        page.insert_link({
            "kind": mod.LINK_URI,
            "from": mod.Rect(350, 208, 480, 228),
            "uri": "https://org.sharepoint.com/:b:/s/despacho/Auto123?e=tok",
        })
        # Enlace duplicado en la misma fila
        page.insert_link({
            "kind": mod.LINK_URI,
            "from": mod.Rect(485, 208, 540, 228),
            "uri": "https://org.sharepoint.com/:b:/s/despacho/Auto123?e=tok",
        })
        doc.save(str(pdf_path))
        doc.close()

        uris = capas.extraer_uris_pdf_estado(str(pdf_path), rad_obj, nombre_parte="Parte Sintetica Alpha")
        assert len(uris) == 2
        assert uris[0]["url"] == "https://org.sharepoint.com/:b:/s/despacho/Auto123?e=tok"
        assert uris[0]["prioridad"] == 100
        assert uris[0]["pagina"] == 1
        assert uris[0]["tipo_fuente"] == "sharepoint"
        assert rad_obj in uris[0]["texto_cercano"]
        assert uris[1]["prioridad"] < uris[0]["prioridad"]

    # Fallback limpio si no hay librería PDF disponible
    monkeypatch.setattr(capas, "_MOD_PDF", None)
    assert capas.extraer_uris_pdf_estado(str(pdf_path), rad_obj) == []


# ---------------------------------------------------------------------------
# d) Capa 3: adaptar_url_descarga_cloud y descargar_url_resiliente
# ---------------------------------------------------------------------------


def test_adaptar_url_descarga_cloud():
    sp = "https://org.sharepoint.com/:b:/s/juzgado/Doc1?e=abc"
    sp_out = capas.adaptar_url_descarga_cloud(sp)
    assert sp_out == "https://org.sharepoint.com/:b:/s/juzgado/Doc1?e=abc&download=1"
    # No duplica download=1 si ya existe
    assert capas.adaptar_url_descarga_cloud(sp_out) == sp_out

    od = "https://1drv.ms/b/s!TokenXYZ?e=123"
    assert capas.adaptar_url_descarga_cloud(od) == "https://1drv.ms/b/s!TokenXYZ?e=123&download=1"

    gd = "https://drive.google.com/file/d/1XyZ_AbC-987654/view?usp=sharing"
    assert capas.adaptar_url_descarga_cloud(gd) == "https://drive.google.com/uc?export=download&id=1XyZ_AbC-987654"

    directo = "https://portal.ejemplo.gov.co/auto.pdf"
    assert capas.adaptar_url_descarga_cloud(directo) == directo


def test_descargar_url_resiliente_reintento_y_rechazo_html(tmp_path, monkeypatch):
    destino_ok = tmp_path / "auto_cloud.pdf"
    llamadas = []

    def fake_get_ok(url, headers, cookies, timeout):
        llamadas.append(url)
        if len(llamadas) == 1:
            return {
                "status_code": 503,
                "url_final": url,
                "content_type": "text/plain",
                "content_disposition": "",
                "raw": b"Service Unavailable",
            }
        return {
            "status_code": 200,
            "url_final": "https://cdn.ejemplo.gov.co/final/auto_cloud.pdf",
            "content_type": "application/pdf",
            "content_disposition": 'attachment; filename="auto_cloud.pdf"',
            "raw": b"%PDF-1.7\n%sintetico valido\n%%EOF\n",
        }

    monkeypatch.setattr(capas, "_http_get_resiliente", fake_get_ok)
    res_ok = capas.descargar_url_resiliente(
        "https://drive.google.com/file/d/FILEID123/view",
        str(destino_ok),
        timeout=10,
    )
    assert res_ok["ok"] is True
    assert res_ok["formato"] == "pdf"
    assert res_ok["intentos"] == 2
    assert len(llamadas) == 2
    assert llamadas[0] == "https://drive.google.com/uc?export=download&id=FILEID123"
    assert destino_ok.read_bytes().startswith(b"%PDF-")

    # HTML de login rechazado sin dejar archivo corrupto
    destino_html = tmp_path / "login_falso.pdf"

    def fake_get_html(url, headers, cookies, timeout):
        return {
            "status_code": 200,
            "url_final": "https://login.microsoftonline.com/signin",
            "content_type": "text/html; charset=utf-8",
            "content_disposition": "",
            "raw": b"<!DOCTYPE html><html><body><form>Sign in</form></body></html>",
        }

    monkeypatch.setattr(capas, "_http_get_resiliente", fake_get_html)
    res_html = capas.descargar_url_resiliente("https://org.sharepoint.com/:b:/s/doc", str(destino_html))
    assert res_html["ok"] is False
    assert res_html["motivo"] == "html_login_o_visor"
    assert not destino_html.exists()


# ---------------------------------------------------------------------------
# e) Capa 4: validar_archivo_descargado y confinar_ruta_destino
# ---------------------------------------------------------------------------


def test_validar_archivo_descargado_formatos():
    # PDF válido
    r_pdf = capas.validar_archivo_descargado(b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n", nombre_sugerido="auto.pdf")
    assert r_pdf["ok"] is True and r_pdf["formato"] == "pdf"

    # HTML disfrazado de .pdf -> rechazado
    r_fake_pdf = capas.validar_archivo_descargado(
        b"<html><body>Error 403</body></html>",
        nombre_sugerido="auto.pdf",
        content_type="application/pdf",
    )
    assert r_fake_pdf["ok"] is False
    assert r_fake_pdf["motivo"] == "pdf_firma_invalida"

    # DOCX y ZIP válidos
    docx_bytes = _crear_zip_bytes({
        "[Content_Types].xml": b"<Types/>",
        "word/document.xml": b"<w:document><w:body><w:p>Auto</w:p></w:body></w:document>",
    })
    r_docx = capas.validar_archivo_descargado(docx_bytes, nombre_sugerido="oficio.docx")
    assert r_docx["ok"] is True and r_docx["formato"] == "docx"

    zip_bytes = _crear_zip_bytes({"anexo.txt": b"contenido de prueba"})
    r_zip = capas.validar_archivo_descargado(zip_bytes, nombre_sugerido="anexos.zip")
    assert r_zip["ok"] is True and r_zip["formato"] == "zip"

    # EML válido
    eml_bytes = (
        b"From: despacho@ejemplo.gov.co\r\n"
        b"To: parte@ejemplo.com\r\n"
        b"Subject: Notificacion de providencia\r\n"
        b"MIME-Version: 1.0\r\n\r\n"
        b"Se notifica auto de prueba.\r\n"
    )
    r_eml = capas.validar_archivo_descargado(eml_bytes, nombre_sugerido="notificacion.eml")
    assert r_eml["ok"] is True and r_eml["formato"] == "eml"

    # Ejecutable y HTML rechazados
    r_exe = capas.validar_archivo_descargado(b"MZ\x90\x00\x03\x00\x00\x00", nombre_sugerido="payload.exe")
    assert r_exe["ok"] is False
    r_html = capas.validar_archivo_descargado(b"<!DOCTYPE html><html><body>Hola</body></html>", nombre_sugerido="vista.html")
    assert r_html["ok"] is False


def test_confinar_ruta_destino_anti_traversal(tmp_path):
    base = tmp_path / "destino"
    base.mkdir()

    segura = capas.confinar_ruta_destino(base, "providencia_01.pdf")
    assert os.path.normcase(segura).startswith(os.path.normcase(os.path.realpath(base)) + os.sep)

    for maliciosa in (
        "../escape.pdf",
        "..\\escape.pdf",
        "sub/../../escape.pdf",
        os.path.abspath(str(tmp_path / "fuera.pdf")),
        "",
        "..",
    ):
        with pytest.raises(ValueError):
            capas.confinar_ruta_destino(base, maliciosa)

    # Symlink que apunta fuera del directorio destino
    fuera = tmp_path / "secreto.pdf"
    fuera.write_bytes(b"%PDF-1.4\n")
    enlace = base / "link_malo.pdf"
    try:
        os.symlink(fuera, enlace)
    except (OSError, NotImplementedError):
        return
    with pytest.raises(ValueError):
        capas.confinar_ruta_destino(base, "link_malo.pdf")


# ---------------------------------------------------------------------------
# f) Capa 1: intentar_descarga_cpnu
# ---------------------------------------------------------------------------


def test_intentar_descarga_cpnu_privado_y_publico(tmp_path, monkeypatch):
    llamadas_red = []

    def prohibido_red(*args, **kwargs):
        llamadas_red.append((args, kwargs))
        raise AssertionError("No debe invocar red en proceso privado")

    monkeypatch.setattr(cpnu_cache, "_http_get_json", prohibido_red)
    monkeypatch.setattr(capas, "_http_get_resiliente", prohibido_red)

    res_priv = capas.intentar_descarga_cpnu(
        "99001310300120260012300",
        str(tmp_path),
        proc={"proceso_privado_cpnu": True},
    )
    assert res_priv == {"ok": False, "omitido": True, "motivo": "proceso_privado_cpnu"}
    assert llamadas_red == []

    # Proceso público con adjunto mockeado en caché/API (sin tocar DB real)
    monkeypatch.setattr(cpnu_cache, "obtener_adjuntos_actuacion_cache", lambda rad, **kw: [])
    monkeypatch.setattr(
        cpnu_cache,
        "obtener_actuaciones_cache",
        lambda rad, solo_con_documentos=False, **kw: [
            {"id_reg_actuacion": "998877", "con_documentos": True}
        ],
    )
    monkeypatch.setattr(
        cpnu_cache,
        "_http_get_json",
        lambda url, timeout=25: {
            "documentos": [
                {
                    "idRegDocumento": "554433",
                    "nombre": "Auto_Providencia_Sintetica.pdf",
                    "url": "https://consultaprocesos.ramajudicial.gov.co:448/api/v2/Descarga/Documento/554433",
                }
            ]
        },
    )
    monkeypatch.setattr(
        capas,
        "_http_get_resiliente",
        lambda url, headers, cookies, timeout: {
            "status_code": 200,
            "url_final": url,
            "content_type": "application/pdf",
            "content_disposition": "",
            "raw": b"%PDF-1.7\n%auto cpnu sintetico\n%%EOF\n",
        },
    )

    res_pub = capas.intentar_descarga_cpnu(
        "99001310300120260012300",
        str(tmp_path),
        proc={"proceso_privado_cpnu": False},
        timeout=15,
    )
    assert res_pub["ok"] is True
    assert res_pub["capa"] == "cpnu"
    assert res_pub["formato"] == "pdf"
    assert os.path.isfile(res_pub["ruta"])
    assert os.path.normcase(os.path.dirname(os.path.realpath(res_pub["ruta"]))) == os.path.normcase(os.path.realpath(tmp_path))


# ---------------------------------------------------------------------------
# g) Blindaje 2 y 3: modo Largo/Corto + validar_identidad_procesal_pdf
# ---------------------------------------------------------------------------


def _crear_pdf_texto_sintetico(ruta, lineas: list[str]) -> bytes:
    if capas.LIBRERIA_PDF_ACTIVA not in ("pymupdf", "fitz") or capas._MOD_PDF is None:
        pytest.skip("PyMuPDF no disponible en este entorno")
    mod = capas._MOD_PDF
    doc = mod.open()
    page = doc.new_page(width=595, height=842)
    y = 72
    for ln in lineas:
        page.insert_text((50, y), ln)
        y += 20
    raw = doc.tobytes()
    doc.close()
    ruta.write_bytes(raw)
    return raw


def test_validar_identidad_procesal_pdf_rechaza_radicado_ajeno_y_acepta_objetivo(tmp_path, monkeypatch):
    rad_obj = "99001400300120230041200"
    rad_ajeno = "88002400300520230041200"  # Mismo sufijo 2023-00412, distinto prefijo/municipio
    proc = {
        "radicado": rad_obj,
        "despacho": "JUZGADO 001 CIVIL MUNICIPAL DE CIUDADALFA",
        "nombre": "Parte Sintetica Uno",
    }

    pdf_ajeno = tmp_path / "auto_ajeno.pdf"
    _crear_pdf_texto_sintetico(
        pdf_ajeno,
        [
            "República de Colombia",
            "Rama Judicial del Poder Público",
            "Consejo Superior de la Judicatura",
            "JUZGADO 005 CIVIL MUNICIPAL DE CIUDADBETA",
            f"Proceso Radicado: {rad_ajeno[:5]}-{rad_ajeno[5:12]}-{rad_ajeno[12:16]}-{rad_ajeno[16:21]}-{rad_ajeno[21:]}",
            "AUTO INTERLOCUTORIO SINTETICO",
        ],
    )
    res_ajeno = capas.validar_identidad_procesal_pdf(str(pdf_ajeno), proc, rad_obj)
    assert res_ajeno["ok"] is False
    assert res_ajeno["motivo"] == "radicado_23_distinto_en_pdf"
    assert rad_ajeno in res_ajeno["radicados_encontrados"]

    pdf_ok = tmp_path / "auto_objetivo.pdf"
    _crear_pdf_texto_sintetico(
        pdf_ok,
        [
            "República de Colombia",
            "Rama Judicial",
            "Consejo Superior de la Judicatura",
            "JUZGADO 001 CIVIL MUNICIPAL DE CIUDADALFA",
            f"Radicado: {rad_obj}",
            "AUTO ADMISORIO SINTETICO",
        ],
    )
    res_ok = capas.validar_identidad_procesal_pdf(str(pdf_ok), proc, rad_obj)
    assert res_ok["ok"] is True
    assert rad_obj in res_ok["radicados_encontrados"]
    assert "JUZGADO 001" in res_ok["despacho_detectado"].upper()

    # Despacho/número contradictorio (sin radicado 23 en el texto) -> rechaza ignorando membretes genéricos
    pdf_desp_mal = tmp_path / "auto_otro_juzgado.pdf"
    _crear_pdf_texto_sintetico(
        pdf_desp_mal,
        [
            "República de Colombia",
            "Consejo Superior de la Judicatura",
            "JUZGADO 009 CIVIL MUNICIPAL DE CIUDADBETA",
            "AUTO DE TRAMITE SINTETICO 2023-00412",
        ],
    )
    res_desp = capas.validar_identidad_procesal_pdf(str(pdf_desp_mal), proc, rad_obj)
    assert res_desp["ok"] is False
    assert "despacho" in res_desp["motivo"] or "municipio" in res_desp["motivo"]

    # Degradación limpia si falta librería PDF
    monkeypatch.setattr(capas, "_MOD_PDF", None)
    res_deg = capas.validar_identidad_procesal_pdf(str(pdf_ajeno), proc, rad_obj)
    assert res_deg["ok"] is True
    assert res_deg["degradado"] is True


def test_modo_largo_vs_corto_auto_y_prioridad_uri():
    rad_obj = "99001400300120260057000"
    assert capas.modo_radicado_es_largo({"formato": "Largo"}) is True
    # Con despacho_confirmado=False siempre rechaza match corto (incluso en Largo/Auto/Corto)
    assert capas.permitir_match_corto({"formato": "largo"}, despacho_confirmado=False) is False
    assert capas.permitir_match_corto({"formato": "auto"}, despacho_confirmado=False) is False
    assert capas.permitir_match_corto({"formato": "corto"}, despacho_confirmado=False) is False
    # Con despacho_confirmado=True permite match corto también en modo Largo (23d conserva mayor prioridad)
    assert capas.permitir_match_corto({"formato": "largo"}, despacho_confirmado=True) is True
    assert capas.permitir_match_corto({"formato": "corto"}, despacho_confirmado=True) is True
    assert capas.permitir_match_corto({"formato": "auto"}, despacho_confirmado=True) is True
    assert capas.permitir_match_corto({"formato": "todo"}, despacho_confirmado=True) is True
    assert capas.permitir_match_corto({}, despacho_confirmado=True) is True

    # _calcular_prioridad_uri: sin despacho confirmado (permitir_corto=False) rechaza corto;
    # con despacho confirmado (permitir_corto=True) acepta corto pero prioriza 23 dígitos
    prio_corto_ok = capas._calcular_prioridad_uri(
        "RAD. 2026-00570. AUTO REQUIERE EPS.pdf",
        "Estado general",
        "https://portal.test/documents/1/RAD.%202026-00570.%20AUTO%20REQUIERE%20EPS.pdf",
        rad_obj,
        "Parte Sintetica",
        permitir_corto=True,
    )
    prio_corto_rechaza = capas._calcular_prioridad_uri(
        "RAD. 2026-00570. AUTO REQUIERE EPS.pdf",
        "Estado general",
        "https://portal.test/documents/1/RAD.%202026-00570.%20AUTO%20REQUIERE%20EPS.pdf",
        rad_obj,
        "Parte Sintetica",
        permitir_corto=False,
    )
    prio_completo = capas._calcular_prioridad_uri(
        f"Auto {rad_obj}",
        "Estado general",
        f"https://portal.test/documents/1/{rad_obj}.pdf",
        rad_obj,
        "Parte Sintetica",
        permitir_corto=False,
    )
    assert prio_corto_ok == 80
    assert prio_corto_rechaza == 10
    assert prio_completo == 100
    assert prio_completo > prio_corto_ok
