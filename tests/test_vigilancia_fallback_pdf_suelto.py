"""Pruebas unitarias para el fallback acotado de PDFs sueltos sin ESTADO*.pdf y confinamiento de articleId."""

import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import revisar_rama


BASE_URL = "https://portal.ejemplo.invalid"
PORTLET_ID = "co_com_avanti_efectosProcesales_PublicacionesEfectosProcesalesPortletV2_INSTANCE_SYNTH02"
NS = f"_{PORTLET_ID}_"
RAD_LARGO = "99001310300120250029300"
RAD_LARGO_2 = "99001310300120250041700"
RAD_AJENO_23 = "99001310300120240088800"


def _proceso_sintetico(radicado=RAD_LARGO, formato="auto"):
    return {
        "radicado": radicado,
        "nombre": "PARTE DEMANDANTE SINTETICA VS PARTE DEMANDADA SINTETICA",
        "despacho": "JUZGADO 001 CIVIL DEL CIRCUITO SINTETICO",
        "activo": True,
        "formato": formato,
    }


def _pdf_minimo_texto(texto_p1, texto_p2="", texto_p3=""):
    """Construye bytes de un PDF válido mínimo con texto nativo por página (sin dependencias externas)."""
    paginas = [texto_p1]
    if texto_p2:
        paginas.append(texto_p2)
    if texto_p3:
        paginas.append(texto_p3)

    def _esc(s):
        return str(s).replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    objs = []
    # 1: Catalog, 2: Pages, 3: Font
    kids_refs = []
    next_id = 4
    page_objs = []
    for txt in paginas:
        page_id = next_id
        content_id = next_id + 1
        next_id += 2
        kids_refs.append(f"{page_id} 0 R")
        stream = f"BT /F1 8 Tf 20 750 Td ({_esc(txt)}) Tj ET".encode("latin-1", "ignore")
        page_objs.append((page_id, content_id, stream))

    objs.append(b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n")
    objs.append(
        f"2 0 obj << /Type /Pages /Kids [{' '.join(kids_refs)}] /Count {len(kids_refs)} >> endobj\n".encode("ascii")
    )
    objs.append(b"3 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n")
    for page_id, content_id, stream in page_objs:
        objs.append(
            f"{page_id} 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_id} 0 R >> endobj\n".encode("ascii")
        )
        objs.append(
            f"{content_id} 0 obj << /Length {len(stream)} >> stream\n".encode("ascii")
            + stream
            + b"\nendstream endobj\n"
        )

    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(buf)


def _html_tabla_docs(nombres_docs):
    filas = []
    for idx, nombre in enumerate(nombres_docs, start=1):
        filas.append(
            f"<tr><td>{idx}</td>"
            f'<td><a href="{BASE_URL}/documents/99001/{nombre}" title="{nombre}">{nombre}</a></td></tr>'
        )
    return (
        '<!DOCTYPE html><html lang="es"><body>'
        '<div id="tabla-docs-1-0_wrapper" class="dataTables_wrapper">'
        '<table id="tabla-docs-1-0" class="dataTable"><tbody>'
        + "".join(filas)
        + "</tbody></table></div></body></html>"
    )


def _instalar_portal_mock(monkeypatch, nombres_docs, pdfs_por_nombre):
    """Intercepta _http_get_bytes simulando /inicio, detail.jsp y descarga de PDFs sin red."""
    descargas_pdf = []

    def fake_http_get_bytes(_opener, url, **_kwargs):
        url_s = str(url)
        parsed = urlparse(url_s)
        qs = parse_qs(parsed.query)
        jsp = (qs.get(f"{NS}jspPage") or [""])[0]
        if "detail.jsp" in jsp:
            return _html_tabla_docs(nombres_docs).encode("utf-8")
        if parsed.path == "/inicio":
            html_ini = (
                "<!DOCTYPE html><html><body>"
                f'<div id="{PORTLET_ID}">'
                "<div>Despacho: 990013103001 - JUZGADO 001 CIVIL DEL CIRCUITO SINTETICO "
                "<span>Fecha de Publicación:</span> 2026-04-15 "
                f'<a href="{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&amp;{NS}articleId=701" '
                'title="Ver PUBLICACION AUTOS SUELTOS 2026-04-15">Ver detalle</a>'
                "</div></div></body></html>"
            )
            return html_ini.encode("utf-8")
        if parsed.path.startswith("/documents/99001/"):
            nombre = parsed.path.rsplit("/", 1)[-1]
            descargas_pdf.append(nombre)
            if nombre in pdfs_por_nombre:
                return pdfs_por_nombre[nombre]
            return _pdf_minimo_texto("Auto generico sin coincidencia de expediente.")
        raise RuntimeError(f"Ruta no esperada en mock: {url_s}")

    monkeypatch.setattr(revisar_rama, "_http_get_bytes", fake_http_get_bytes)
    return descargas_pdf


def test_fallback_detecta_auto_suelto_generico_radicado_largo_y_corto(tmp_path, monkeypatch):
    """a) Sin ESTADO*.pdf, auto genérico con radicado largo o corto en página 1 -> detectado y reportado."""
    # Caso 1: radicado largo de 23 dígitos en página 1
    pdfs_largo = {
        "015_Auto_resuelve.pdf": _pdf_minimo_texto(
            f"JUZGADO 001 CIVIL DEL CIRCUITO SINTETICO AUTO RESUELVE RADICADO {RAD_LARGO}"
        )
    }
    descargas_1 = _instalar_portal_mock(monkeypatch, ["015_Auto_resuelve.pdf"], pdfs_largo)
    res_1 = revisar_rama.revisar_estados_por_despacho(
        [_proceso_sintetico(RAD_LARGO)],
        hoy="2026-04-16",
        url_inicio=f"{BASE_URL}/inicio",
        cache_portal={},
        ruta_cache=str(tmp_path / "cache_e1.json"),
        ruta_cache_url=str(tmp_path / "cache_u1.json"),
    )
    items_1 = res_1["por_radicado"].get(RAD_LARGO) or []
    assert len(items_1) == 1
    assert items_1[0]["titulo"] == "015_Auto_resuelve.pdf"
    assert items_1[0]["despacho_confirmado"] is True
    assert items_1[0]["radicado_completo"] is True
    assert items_1[0]["tiene_providencia_suelta"] is True
    assert descargas_1 == ["015_Auto_resuelve.pdf"]

    # Caso 2: radicado corto (2025-293) en página 1
    pdfs_corto = {
        "015_Auto_resuelve.pdf": _pdf_minimo_texto(
            "JUZGADO 001 CIVIL DEL CIRCUITO SINTETICO AUTO RESUELVE RAD 2025-293"
        )
    }
    descargas_2 = _instalar_portal_mock(monkeypatch, ["015_Auto_resuelve.pdf"], pdfs_corto)
    res_2 = revisar_rama.revisar_estados_por_despacho(
        [_proceso_sintetico(RAD_LARGO)],
        hoy="2026-04-16",
        url_inicio=f"{BASE_URL}/inicio",
        cache_portal={},
        ruta_cache=str(tmp_path / "cache_e2.json"),
        ruta_cache_url=str(tmp_path / "cache_u2.json"),
    )
    items_2 = res_2["por_radicado"].get(RAD_LARGO) or []
    assert len(items_2) == 1
    assert items_2[0]["titulo"] == "015_Auto_resuelve.pdf"
    assert items_2[0]["despacho_confirmado"] is True
    assert items_2[0]["radicado_completo"] is False
    assert descargas_2 == ["015_Auto_resuelve.pdf"]


def test_publicacion_con_estado_pdf_no_ejecuta_fallback_autos_sueltos(tmp_path, monkeypatch):
    """b) Publicación CON ESTADO*.pdf -> 0 descargas de autos sueltos."""
    docs = ["ESTADO_015.pdf", "015_Auto_resuelve.pdf", "016_Auto_requiere.pdf"]
    pdfs = {
        "ESTADO_015.pdf": _pdf_minimo_texto("ESTADO No 015 SIN COINCIDENCIA DE PROCESO MONITOREADO"),
        "015_Auto_resuelve.pdf": _pdf_minimo_texto(f"AUTO RADICADO {RAD_LARGO}"),
        "016_Auto_requiere.pdf": _pdf_minimo_texto(f"AUTO RADICADO {RAD_LARGO}"),
    }
    descargas = _instalar_portal_mock(monkeypatch, docs, pdfs)
    res = revisar_rama.revisar_estados_por_despacho(
        [_proceso_sintetico(RAD_LARGO)],
        hoy="2026-04-16",
        url_inicio=f"{BASE_URL}/inicio",
        cache_portal={},
        ruta_cache=str(tmp_path / "cache_e.json"),
        ruta_cache_url=str(tmp_path / "cache_u.json"),
    )
    assert descargas == ["ESTADO_015.pdf"]
    assert not (res["por_radicado"].get(RAD_LARGO) or [])


def test_auto_suelto_con_radicado_ajeno_en_nombre_se_salta_sin_descargar(tmp_path, monkeypatch):
    """c) Auto suelto cuyo nombre trae otro radicado (corto o 23 dígitos) se descarta sin descargarlo."""
    docs = [
        "Auto_2024-888.pdf",
        f"Providencia_{RAD_AJENO_23}.pdf",
        "015_Auto_resuelve_2026-04-15.pdf",
    ]
    pdfs = {
        "015_Auto_resuelve_2026-04-15.pdf": _pdf_minimo_texto(f"AUTO RESUELVE RADICADO {RAD_LARGO}"),
    }
    descargas = _instalar_portal_mock(monkeypatch, docs, pdfs)
    res = revisar_rama.revisar_estados_por_despacho(
        [_proceso_sintetico(RAD_LARGO)],
        hoy="2026-04-16",
        url_inicio=f"{BASE_URL}/inicio",
        cache_portal={},
        ruta_cache=str(tmp_path / "cache_e.json"),
        ruta_cache_url=str(tmp_path / "cache_u.json"),
    )
    assert descargas == ["015_Auto_resuelve_2026-04-15.pdf"]
    assert "Auto_2024-888.pdf" not in descargas
    assert f"Providencia_{RAD_AJENO_23}.pdf" not in descargas
    assert len(res["por_radicado"].get(RAD_LARGO) or []) == 1


def test_cortes_por_limite_pdfs_presupuesto_tiempo_y_corte_temprano(monkeypatch):
    """d) Corte limpio por MAX_PDFS_FALLBACK_SIN_ESTADO, presupuesto de tiempo y corte temprano."""
    det_url = f"{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&{NS}articleId=701"
    tj = {"fecha": "2026-04-15", "titulo": "AUTOS SUELTOS", "despacho": "JUZGADO 001 CIVIL"}
    opener = revisar_rama._crear_opener_portal()

    # 1) Corte por tope MAX_PDFS_FALLBACK_SIN_ESTADO (5 de 8 PDFs genéricos)
    docs_8 = [(f"{BASE_URL}/documents/99001/0{i}_Auto_generico.pdf", f"0{i}_Auto_generico.pdf") for i in range(1, 9)]
    desc_lim = []

    def fake_get_sin_match(_op, url, **_kw):
        desc_lim.append(str(url))
        return _pdf_minimo_texto("Auto generico de tramite sin radicado objetivo.")

    monkeypatch.setattr(revisar_rama, "_http_get_bytes", fake_get_sin_match)
    res_lim = revisar_rama._inspeccionar_pdfs_sueltos_sin_estado(
        opener,
        docs_8,
        [_proceso_sintetico(RAD_LARGO)],
        det_url=det_url,
        tj=tj,
        max_pdfs=revisar_rama.MAX_PDFS_FALLBACK_SIN_ESTADO,
        presupuesto_s=10.0,
    )
    assert res_lim["cortado_limite"] is True
    assert res_lim["pdfs_inspeccionados"] == revisar_rama.MAX_PDFS_FALLBACK_SIN_ESTADO
    assert len(desc_lim) == revisar_rama.MAX_PDFS_FALLBACK_SIN_ESTADO

    # 2) Corte por presupuesto de tiempo agotado
    desc_tiempo = []

    def fake_get_tiempo(_op, url, **_kw):
        desc_tiempo.append(str(url))
        return _pdf_minimo_texto("Auto generico sin coincidencia.")

    monkeypatch.setattr(revisar_rama, "_http_get_bytes", fake_get_tiempo)
    marcas = iter([100.0, 100.2, 100.5, 112.0])
    ultimo = [100.0]

    def reloj_falso():
        try:
            ultimo[0] = next(marcas)
        except StopIteration:
            ultimo[0] += 1.0
        return ultimo[0]

    res_tiempo = revisar_rama._inspeccionar_pdfs_sueltos_sin_estado(
        opener,
        docs_8,
        [_proceso_sintetico(RAD_LARGO)],
        det_url=det_url,
        tj=tj,
        max_pdfs=5,
        presupuesto_s=10.0,
        reloj=reloj_falso,
    )
    assert res_tiempo["cortado_tiempo"] is True
    assert res_tiempo["pdfs_inspeccionados"] == 2
    assert len(desc_tiempo) == 2

    # 3) Corte temprano apenas todos los radicados pendientes hacen match (sin leer el resto ni duplicar URL)
    docs_temprano = [
        (f"{BASE_URL}/documents/99001/01_Auto_a.pdf", "01_Auto_a.pdf"),
        (f"{BASE_URL}/documents/99001/01_Auto_a.pdf", "01_Auto_a.pdf"),
        (f"{BASE_URL}/documents/99001/02_Auto_b.pdf", "02_Auto_b.pdf"),
        (f"{BASE_URL}/documents/99001/03_Auto_c.pdf", "03_Auto_c.pdf"),
        (f"{BASE_URL}/documents/99001/04_Auto_d.pdf", "04_Auto_d.pdf"),
    ]
    desc_temp = []

    def fake_get_temp(_op, url, **_kw):
        desc_temp.append(str(url))
        if url.endswith("01_Auto_a.pdf"):
            return _pdf_minimo_texto(f"AUTO PRIMERO RADICADO {RAD_LARGO}")
        if url.endswith("02_Auto_b.pdf"):
            return _pdf_minimo_texto(f"AUTO SEGUNDO RADICADO {RAD_LARGO_2}")
        return _pdf_minimo_texto("AUTO NO DEBE DESCARGARSE")

    monkeypatch.setattr(revisar_rama, "_http_get_bytes", fake_get_temp)
    res_temp = revisar_rama._inspeccionar_pdfs_sueltos_sin_estado(
        opener,
        docs_temprano,
        [_proceso_sintetico(RAD_LARGO), _proceso_sintetico(RAD_LARGO_2)],
        det_url=det_url,
        tj=tj,
        max_pdfs=5,
        presupuesto_s=10.0,
    )
    assert res_temp["cortado_temprano"] is True
    assert res_temp["pdfs_inspeccionados"] == 2
    assert len(desc_temp) == 2
    assert RAD_LARGO in res_temp["por_radicado"]
    assert RAD_LARGO_2 in res_temp["por_radicado"]


def test_es_url_detalle_confinada_exige_mismo_article_id_cuando_base_lo_tiene():
    """e) _es_url_detalle_confinada rechaza enlaces sin articleId cuando la URL base sí lo incluye."""
    det_url = f"{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&{NS}articleId=701"
    # Mismo articleId -> válido
    assert revisar_rama._es_url_detalle_confinada(
        f"{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&{NS}articleId=701&{NS}cur=2",
        det_url,
    )
    # Sin articleId cuando la base sí lo tiene -> rechazado
    assert not revisar_rama._es_url_detalle_confinada(
        f"{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&{NS}cur=2",
        det_url,
    )
    # Otro articleId -> rechazado
    assert not revisar_rama._es_url_detalle_confinada(
        f"{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&{NS}articleId=999&{NS}cur=2",
        det_url,
    )
    # Escape hacia /search -> rechazado
    assert not revisar_rama._es_url_detalle_confinada(
        f"{BASE_URL}/web/publicaciones-procesales/search?q=2025-293&{NS}articleId=701",
        det_url,
    )
