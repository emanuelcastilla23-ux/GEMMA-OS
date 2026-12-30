"""Pruebas unitarias y de regresión para la paginación acotada de adjuntos en detail.jsp."""

import sys
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import revisar_rama


BASE_URL = "https://portal.ejemplo.invalid"
PORTLET_ID = "co_com_avanti_efectosProcesales_PublicacionesEfectosProcesalesPortletV2_INSTANCE_SYNTH01"
NS = f"_{PORTLET_ID}_"
RAD_SINTETICO = "99001310300120250029300"


def _proceso_sintetico(radicado=RAD_SINTETICO):
    return {
        "radicado": radicado,
        "nombre": "PARTE DEMANDANTE SINTETICA VS PARTE DEMANDADA SINTETICA",
        "despacho": "JUZGADO 001 CIVIL DEL CIRCUITO SINTETICO",
        "activo": True,
    }


def _html_tabla_docs(nombres_docs, next_href="", extra_links_html="", cur_actual=1):
    filas = []
    for idx, nombre in enumerate(nombres_docs, start=1):
        filas.append(
            f"<tr><td>{idx}</td>"
            f'<td><a href="{BASE_URL}/documents/99001/{nombre}" title="{nombre}">{nombre}</a></td></tr>'
        )
    pag_html = ""
    if next_href:
        pag_html = (
            '<div class="dataTables_paginate">'
            f'<a class="paginate_button next" href="{next_href}">Siguiente</a>'
            "</div>"
        )
    return (
        '<!DOCTYPE html><html lang="es"><body>'
        f'<div id="tabla-docs-1-0_wrapper" class="dataTables_wrapper" data-cur="{cur_actual}">'
        '<table id="tabla-docs-1-0" class="dataTable"><tbody>'
        + "".join(filas)
        + "</tbody></table>"
        + pag_html
        + extra_links_html
        + "</div></body></html>"
    )


def _instalar_portal_mock(monkeypatch, render_detail):
    """Intercepta _http_get_bytes simulando /inicio y detail.jsp sin sockets ni red."""
    registro_urls = []

    def fake_http_get_bytes(_opener, url, **_kwargs):
        registro_urls.append(str(url))
        parsed = urlparse(str(url))
        qs = parse_qs(parsed.query)
        jsp = (qs.get(f"{NS}jspPage") or [""])[0]
        if "detail.jsp" in jsp:
            cur_det = int((qs.get(f"{NS}cur") or qs.get("cur") or ["1"])[0])
            return render_detail(cur_det).encode("utf-8")
        if parsed.path == "/inicio":
            html_ini = (
                "<!DOCTYPE html><html><body>"
                f'<div id="{PORTLET_ID}">'
                "<div>Despacho: 990013103001 - JUZGADO 001 CIVIL DEL CIRCUITO SINTETICO "
                "<span>Fecha de Publicación:</span> 2026-04-15 "
                f'<a href="{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&amp;{NS}articleId=501" '
                'title="Ver PUBLICACION AUTOS SUELTOS 2026-04-15">Ver detalle</a>'
                "</div></div></body></html>"
            )
            return html_ini.encode("utf-8")
        raise RuntimeError(f"Ruta no esperada en mock: {url}")

    monkeypatch.setattr(revisar_rama, "_http_get_bytes", fake_http_get_bytes)
    return registro_urls


def test_publicacion_sin_estado_pdf_detecta_radicado_corto_en_pagina_3(tmp_path, monkeypatch):
    """a) Sin ESTADO*.pdf, 25 autos sueltos paginados en detail.jsp; radicado corto 2025-293 en página 3 -> detectado."""

    def render_detail(cur):
        if cur == 1:
            docs = [f"AUTO_2025-{100 + i}.pdf" for i in range(10)]
            nxt = f"{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&amp;{NS}articleId=501&amp;{NS}cur=2"
            return _html_tabla_docs(docs, next_href=nxt, cur_actual=1)
        if cur == 2:
            docs = [f"AUTO_2025-{200 + i}.pdf" for i in range(10)]
            nxt = f"{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&amp;{NS}articleId=501&amp;{NS}cur=3"
            return _html_tabla_docs(docs, next_href=nxt, cur_actual=2)
        docs = [
            "AUTO_2025-290.pdf",
            "AUTO_2025-291.pdf",
            "AUTO_2025-293.pdf",
            "AUTO_2025-294.pdf",
            "AUTO_2025-295.pdf",
        ]
        return _html_tabla_docs(docs, next_href="", cur_actual=3)

    reqs = _instalar_portal_mock(monkeypatch, render_detail)
    res = revisar_rama.revisar_estados_por_despacho(
        [_proceso_sintetico()],
        hoy="2026-04-16",
        url_inicio=f"{BASE_URL}/inicio",
        cache_portal={},
        ruta_cache=str(tmp_path / "cache_estados.json"),
        ruta_cache_url=str(tmp_path / "cache_urls.json"),
    )

    items = res["por_radicado"].get(RAD_SINTETICO) or []
    assert len(items) == 1
    assert items[0]["titulo"] == "AUTO_2025-293.pdf"
    assert items[0]["despacho_confirmado"] is True
    assert items[0]["tiene_providencia_suelta"] is True
    detail_reqs = [u for u in reqs if "detail.jsp" in u]
    assert len(detail_reqs) == 3


def test_publicacion_embebida_datatables_cliente_detecta_sin_requests_extra(tmp_path, monkeypatch):
    """a-bis) Payload embebido en HTML (DataTables cliente con 18 filas en tbody) detecta en 1 solo request HTTP."""

    def render_detail(cur):
        docs = [f"AUTO_2025-{100 + i}.pdf" for i in range(17)] + ["AUTO_2025-293.pdf"]
        return _html_tabla_docs(docs, next_href="", cur_actual=cur)

    reqs = _instalar_portal_mock(monkeypatch, render_detail)
    res = revisar_rama.revisar_estados_por_despacho(
        [_proceso_sintetico()],
        hoy="2026-04-16",
        url_inicio=f"{BASE_URL}/inicio",
        cache_portal={},
        ruta_cache=str(tmp_path / "cache_estados.json"),
        ruta_cache_url=str(tmp_path / "cache_urls.json"),
    )

    items = res["por_radicado"].get(RAD_SINTETICO) or []
    assert len(items) == 1
    assert items[0]["titulo"] == "AUTO_2025-293.pdf"
    detail_reqs = [u for u in reqs if "detail.jsp" in u]
    assert len(detail_reqs) == 1


def test_sin_paginacion_extra_si_menos_de_10_o_match_en_pagina_1(tmp_path, monkeypatch):
    """b) Con <10 autos o cuando ya hizo match en página 1 NO dispara requests adicionales."""

    def render_menos_10(cur):
        docs = [f"AUTO_2025-{100 + i}.pdf" for i in range(6)]
        nxt = f"{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&amp;{NS}articleId=501&amp;{NS}cur=2"
        return _html_tabla_docs(docs, next_href=nxt, cur_actual=cur)

    reqs1 = _instalar_portal_mock(monkeypatch, render_menos_10)
    revisar_rama.revisar_estados_por_despacho(
        [_proceso_sintetico()],
        hoy="2026-04-16",
        url_inicio=f"{BASE_URL}/inicio",
        cache_portal={},
        ruta_cache=str(tmp_path / "cache_e1.json"),
        ruta_cache_url=str(tmp_path / "cache_u1.json"),
    )
    assert len([u for u in reqs1 if "detail.jsp" in u]) == 1

    def render_match_p1(cur):
        docs = [f"AUTO_2025-{100 + i}.pdf" for i in range(9)] + ["AUTO_2025-293.pdf"]
        nxt = f"{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&amp;{NS}articleId=501&amp;{NS}cur=2"
        return _html_tabla_docs(docs, next_href=nxt, cur_actual=cur)

    reqs2 = _instalar_portal_mock(monkeypatch, render_match_p1)
    res2 = revisar_rama.revisar_estados_por_despacho(
        [_proceso_sintetico()],
        hoy="2026-04-16",
        url_inicio=f"{BASE_URL}/inicio",
        cache_portal={},
        ruta_cache=str(tmp_path / "cache_e2.json"),
        ruta_cache_url=str(tmp_path / "cache_u2.json"),
    )
    assert len(res2["por_radicado"].get(RAD_SINTETICO) or []) == 1
    assert len([u for u in reqs2 if "detail.jsp" in u]) == 1


def test_corta_por_pagina_repetida_tope_de_paginas_y_confinamiento_search(monkeypatch):
    """c) Páginas repetidas, tablas muy largas y enlaces hacia /search cortan limpiamente sin bucle."""

    det_url = f"{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&{NS}articleId=501"
    opener = revisar_rama._crear_opener_portal()

    # 1) Página repetida (mismo listado en página 2 que en página 1)
    def render_repetida(cur):
        docs = [f"AUTO_2025-{100 + i}.pdf" for i in range(10)]
        nxt = f"{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&amp;{NS}articleId=501&amp;{NS}cur={cur + 1}"
        return _html_tabla_docs(docs, next_href=nxt, cur_actual=cur)

    reqs_rep = _instalar_portal_mock(monkeypatch, render_repetida)
    html_p1 = render_repetida(1)
    docs_p1 = [(f"{BASE_URL}/documents/99001/AUTO_2025-{100 + i}.pdf", f"AUTO_2025-{100 + i}.pdf") for i in range(10)]
    res_rep = revisar_rama._paginar_adjuntos_detalle(
        opener,
        det_url,
        html_p1,
        docs_p1,
        portlet_ns=NS,
        max_paginas=8,
        presupuesto_s=5.0,
    )
    assert res_rep["cortado_repetida"] is True
    assert res_rep["paginas_leidas"] == 2
    assert len(res_rep["docs"]) == 10
    assert len(reqs_rep) == 1

    # 2) Tabla con 20 páginas distintas -> corta en tope max_paginas=4
    def render_infinita(cur):
        docs = [f"AUTO_P{cur}_{i}.pdf" for i in range(10)]
        nxt = f"{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&amp;{NS}articleId=501&amp;{NS}cur={cur + 1}"
        return _html_tabla_docs(docs, next_href=nxt, cur_actual=cur)

    reqs_tope = _instalar_portal_mock(monkeypatch, render_infinita)
    html_inf_p1 = render_infinita(1)
    docs_inf_p1 = [(f"{BASE_URL}/documents/99001/AUTO_P1_{i}.pdf", f"AUTO_P1_{i}.pdf") for i in range(10)]
    res_tope = revisar_rama._paginar_adjuntos_detalle(
        opener,
        det_url,
        html_inf_p1,
        docs_inf_p1,
        portlet_ns=NS,
        max_paginas=4,
        presupuesto_s=5.0,
    )
    assert res_tope["truncado_limite"] is True
    assert res_tope["paginas_leidas"] == 4
    assert len(res_tope["docs"]) == 40
    assert len(reqs_tope) == 3

    # 3) Confinamiento estricto: jamás seguir enlaces a /search ni a otro articleId
    assert not revisar_rama._es_url_detalle_confinada(
        f"{BASE_URL}/web/publicaciones-procesales/search?q=2025-293&cur=2",
        det_url,
    )
    assert not revisar_rama._es_url_detalle_confinada(
        f"{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&{NS}articleId=999&{NS}cur=2",
        det_url,
    )
    assert revisar_rama._es_url_detalle_confinada(
        f"{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&{NS}articleId=501&{NS}cur=2",
        det_url,
    )


def test_presupuesto_tiempo_agotado_devuelve_parcial_sin_excepcion(monkeypatch):
    """d) Al agotarse el presupuesto de tiempo por publicación devuelve lo recolectado sin excepción ni cuelgue."""

    def render_paginas(cur):
        docs = [f"AUTO_P{cur}_{i}.pdf" for i in range(10)]
        nxt = f"{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&amp;{NS}articleId=501&amp;{NS}cur={cur + 1}"
        return _html_tabla_docs(docs, next_href=nxt, cur_actual=cur)

    reqs = _instalar_portal_mock(monkeypatch, render_paginas)
    det_url = f"{BASE_URL}/inicio?{NS}jspPage=%2Fdetail.jsp&{NS}articleId=501"
    html_p1 = render_paginas(1)
    docs_p1 = [(f"{BASE_URL}/documents/99001/AUTO_P1_{i}.pdf", f"AUTO_P1_{i}.pdf") for i in range(10)]
    opener = revisar_rama._crear_opener_portal()

    # Reloj sintético: permite página 2 y agota el presupuesto antes de página 3
    marcas = iter([100.0, 100.1, 102.5])
    ultimo = [100.0]

    def reloj_falso():
        try:
            ultimo[0] = next(marcas)
        except StopIteration:
            ultimo[0] += 1.0
        return ultimo[0]

    res = revisar_rama._paginar_adjuntos_detalle(
        opener,
        det_url,
        html_p1,
        docs_p1,
        portlet_ns=NS,
        max_paginas=8,
        presupuesto_s=1.0,
        reloj=reloj_falso,
    )

    assert res["truncado_tiempo"] is True
    assert res["paginas_leidas"] == 2
    assert len(res["docs"]) == 20
    assert len(reqs) == 1
