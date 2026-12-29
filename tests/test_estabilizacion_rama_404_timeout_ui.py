import io
import re
from pathlib import Path
from urllib.error import HTTPError

import pytest

import cpnu_cache
import revisar_rama as rr
import ui_html


RAD_MOCK = "00001000000020260000100"
BASE_UI = Path(__file__).resolve().parent.parent / "gemma_ui.html"


def _http_404(url="https://example.invalid/doc.pdf"):
    return HTTPError(url, 404, "Not Found", hdrs=None, fp=io.BytesIO(b""))


def test_pdf_estado_404_no_degrada_ciclo(monkeypatch):
    url_inicio = "https://example.invalid/inicio"
    url_det = "https://example.invalid/detalle/1"
    url_pdf_404 = "https://example.invalid/estado_404.pdf"
    url_pdf_ok = "https://example.invalid/estado_ok.pdf"

    proc = {
        "radicado": RAD_MOCK,
        "nombre": "ACTORA PRUEBA vs DEMANDADA PRUEBA",
        "despacho": "JUZGADO 001 CIVIL DE PRUEBA",
        "departamento": "BOLIVAR",
        "municipio": "CARTAGENA",
        "_fecha_fin_test": "2026-12-20",
    }

    html_inicio = (
        '<div class="PublicacionesEfectosProcesalesPortletV2">'
        '<a href="' + url_det + '">Estado No. 010</a>'
        '</div>'
    )
    html_det = (
        f'<a href="{url_pdf_404}">Estado_404.pdf</a>'
        f'<a href="{url_pdf_ok}">Estado_OK.pdf</a>'
    )
    eventos = []

    monkeypatch.setattr(
        rr,
        "resolver_filtros_inicio",
        lambda *a, **kw: {
            "soportado": True,
            "es_despacho_exacto": True,
            "ns": "_ns_",
            "urls_pag": [url_inicio],
            "url_base": url_inicio,
            "params": {},
        },
    )
    monkeypatch.setattr(
        rr,
        "_parsear_tarjetas_inicio",
        lambda html, base: [
            {
                "titulo": "Estado No. 010",
                "despacho": "JUZGADO 001 CIVIL DE PRUEBA",
                "fecha": "2026-12-18",
                "detail_url": url_det,
            }
        ],
    )

    def fake_get_bytes(opener, url, **kwargs):
        if url == url_det:
            return html_det.encode("utf-8")
        if url == url_pdf_404:
            raise _http_404(url)
        if url == url_pdf_ok:
            return b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
        return html_inicio.encode("utf-8")

    monkeypatch.setattr(rr, "_http_get_bytes", fake_get_bytes)
    monkeypatch.setattr(rr, "_cargar_cache_estados_hash", lambda: {})
    monkeypatch.setattr(rr, "_guardar_cache_estados_hash", lambda d: None)
    monkeypatch.setattr(rr, "registrar_consulta_bitacora", lambda *a, **kw: None)

    import adjuntos_actuaciones
    monkeypatch.setattr(
        adjuntos_actuaciones,
        "extraer_adjuntos_html",
        lambda html, base: [
            {"enlace": url_pdf_404, "nombre": "Estado_404.pdf"},
            {"enlace": url_pdf_ok, "nombre": "Estado_OK.pdf"},
        ],
    )

    import ocr_pdf_rama
    monkeypatch.setattr(
        ocr_pdf_rama,
        "extraer_texto_pdf",
        lambda *a, **kw: {
            "texto": f"Estado No. 010 radicado {RAD_MOCK} ACTORA PRUEBA vs DEMANDADA PRUEBA auto ordena",
            "metodo": "texto",
            "ocr_aplicado": False,
            "ocr_pendiente": False,
            "paginas": 1,
        },
    )

    import bitacora_ejecucion
    monkeypatch.setattr(
        bitacora_ejecucion,
        "registrar",
        lambda nivel, modulo, msg, evento="", contexto=None: eventos.append((nivel, evento, msg)),
    )

    cache_portal = {"pdfs": {}, "pdfs_bytes": {}}
    res = rr.consultar_corto_portal_acotado(proc, "2026-12-13", url_inicio, cache_portal)
    assert res.get("ok") is True
    assert res.get("errores_lectura_pdf", 0) == 0
    assert not res.get("truncado")
    assert any(ev == "pdf_estado_404" for _, ev, _ in eventos)
    assert not any(ev == "error_lectura_pdf_estado" for _, ev, _ in eventos)


@pytest.mark.parametrize(
    "proc_info",
    [
        {"idProceso": 999001, "esPrivado": True, "sujetosProcesales": "RESERVADO"},
        {"idProceso": 999002, "esPrivado": False, "sujetosProcesales": "PROCESO PRIVADO | JUZGADO PRUEBA"},
    ],
)
def test_cpnu_proceso_privado_no_consulta_actuaciones(tmp_path, proc_info):
    db = tmp_path / "cpnu.db"
    chk = tmp_path / "chk.json"
    urls = []

    def fake_fetcher(url):
        urls.append(url)
        if "/Procesos/Consulta/NumeroRadicacion" in url:
            return {"procesos": [proc_info]}
        raise AssertionError(f"No debe consultar actuaciones de proceso privado: {url}")

    res = cpnu_cache.consultar_cpnu_incremental(
        RAD_MOCK,
        fetcher_json=fake_fetcher,
        ruta_db=str(db),
        ruta_checkpoints=str(chk),
        max_intentos=1,
    )
    assert res["ok"] is True
    assert res["degradado"] is False
    assert res["proceso_privado"] is True
    assert res["estado"] == "proceso_privado"
    assert "Proceso privado en CPNU" in res["nota"]
    assert "Publicaciones Procesales" in res["nota"]
    assert len(urls) == 1
    assert "/Proceso/Actuaciones/" not in urls[0]


def test_cpnu_publico_404_revalida_id_una_sola_vez(monkeypatch, tmp_path):
    import gestion_radicados
    monkeypatch.setattr(gestion_radicados, "radicados_activos", lambda: {RAD_MOCK})
    db = tmp_path / "cpnu.db"
    chk = tmp_path / "chk.json"
    llamadas = []
    consulta_rad_n = {"n": 0}

    def fake_fetcher(url):
        llamadas.append(url)
        if "/Procesos/Consulta/NumeroRadicacion" in url:
            consulta_rad_n["n"] += 1
            id_p = 11111 if consulta_rad_n["n"] == 1 else 22222
            return {
                "procesos": [
                    {
                        "idProceso": id_p,
                        "esPrivado": False,
                        "sujetosProcesales": "DEMANDANTE PRUEBA | DEMANDADO PRUEBA",
                        "fechaUltimaActuacion": "2026-12-19T00:00:00",
                    }
                ]
            }
        if "/Proceso/Actuaciones/11111?pagina=1" in url:
            raise _http_404(url)
        if "/Proceso/Actuaciones/22222?pagina=1" in url:
            return {
                "paginacion": {"cantidadPaginas": 1},
                "actuaciones": [
                    {
                        "idRegActuacion": 5001,
                        "consActuacion": 1,
                        "fechaActuacion": "2026-12-19T00:00:00",
                        "actuacion": "Auto de prueba",
                        "anotacion": "Se admite demanda sintética",
                        "conDocumentos": False,
                    }
                ],
            }
        raise AssertionError(f"URL inesperada: {url}")

    res = cpnu_cache.consultar_cpnu_incremental(
        RAD_MOCK,
        fetcher_json=fake_fetcher,
        ruta_db=str(db),
        ruta_checkpoints=str(chk),
        max_intentos=1,
    )
    assert res["ok"] is True
    assert res["degradado"] is False
    assert res["id_proceso"] == 22222
    assert len(res["nuevas"]) == 1
    assert consulta_rad_n["n"] == 2
    assert sum(1 for u in llamadas if "/Proceso/Actuaciones/11111" in u) == 1
    assert sum(1 for u in llamadas if "/Proceso/Actuaciones/22222" in u) == 1


def test_presupuesto_proceso_dinamico_vacancia(monkeypatch):
    monkeypatch.delenv(rr.ENV_PRESUPUESTO_PROCESO_S, raising=False)
    assert rr.PRESUPUESTO_PROCESO_S == 45
    assert 110 <= rr.PRESUPUESTO_PROCESO_VACANCIA_S <= 120
    assert rr._presupuesto_proceso_s(dias_ventana=7) == 45.0
    assert rr._presupuesto_proceso_s(dias_ventana=30) == 45.0
    assert rr._presupuesto_proceso_s(dias_ventana=31) == float(rr.PRESUPUESTO_PROCESO_VACANCIA_S)
    assert rr._presupuesto_proceso_s(dias_ventana=60) == float(rr.PRESUPUESTO_PROCESO_VACANCIA_S)

    monkeypatch.setenv(rr.ENV_PRESUPUESTO_PROCESO_S, "15")
    assert rr._presupuesto_proceso_s(dias_ventana=60) == 15.0


def test_ui_html_reintento_pendiente_y_proceso_privado():
    r_reint = ui_html._resumen_rama_proceso({"estado_consulta": "reintento_pendiente"})
    assert r_reint["estadoActuacion"] == "consulta_parcial"
    assert "Sin actuaciones registradas" not in r_reint["actuacion"]

    r_priv_sin_pub = ui_html._resumen_rama_proceso(
        {
            "estado_consulta": "ok_sin_resultados",
            "estado_cpnu": "proceso_privado",
            "proceso_privado_cpnu": True,
        }
    )
    assert r_priv_sin_pub["estadoActuacion"] == "proceso_privado"
    assert "privado" in r_priv_sin_pub["etiquetaEstado"].lower()
    assert "no disponible" not in r_priv_sin_pub["actuacion"].lower()

    r_priv_con_pub = ui_html._resumen_rama_proceso(
        {
            "estado_consulta": "ok_con_resultados",
            "estado_cpnu": "proceso_privado",
            "proceso_privado_cpnu": True,
            "historial_portal": [
                {
                    "titulo": "Estado No. 012",
                    "fecha_iso": "2026-12-18",
                    "fase": "corto",
                    "despacho_confirmado": True,
                    "radicado_completo": True,
                    "verificado_en": "2026-12-20",
                }
            ],
        }
    )
    assert r_priv_con_pub["estadoActuacion"] == "consulta_actual"
    assert r_priv_con_pub["fuente"] == "Publicaciones"
    assert "Estado No. 012" in r_priv_con_pub["actuacion"]


def test_gemma_ui_scroll_protegido_cuando_chat_vacio():
    html = BASE_UI.read_text(encoding="utf-8")
    assert re.search(
        r"function bajar\(\)\s*\{[^}]*chatFeed\.children\.length === 0[^}]*workspaceContainer\.scrollTop = 0;",
        html,
        re.S,
    )
    assert re.search(
        r"iniciando = false;\s*if \(chatFeed\.children\.length === 0\)\s*\{\s*workspaceContainer\.scrollTop = 0;\s*\}",
        html,
        re.S,
    )
    assert re.search(
        r"if \(n === 'asistente'\)\s*\{\s*if \(chatFeed\.children\.length === 0\) workspaceContainer\.scrollTop = 0;",
        html,
        re.S,
    )


def test_revisar_estados_por_despacho_pdf_404_no_marca_parcial_y_500_si(monkeypatch, tmp_path):
    url_inicio = "https://example.invalid/inicio"
    url_det = "https://example.invalid/detalle/1"
    url_pdf_404 = "https://example.invalid/estado_404.pdf"
    url_pdf_500 = "https://example.invalid/estado_500.pdf"

    proc = {
        "radicado": RAD_MOCK,
        "nombre": "ACTORA PRUEBA vs DEMANDADA PRUEBA",
        "despacho": "JUZGADO 001 CIVIL DE PRUEBA",
        "departamento": "BOLIVAR",
        "municipio": "CARTAGENA",
        "activo": True,
    }
    html_inicio = (
        '<div class="PublicacionesEfectosProcesalesPortletV2">'
        f'<a href="{url_det}">Estado No. 010</a>'
        "</div>"
    )
    html_det = f'<a href="{url_pdf_404}">Estado_404.pdf</a>'

    monkeypatch.setattr(
        rr,
        "resolver_filtros_inicio",
        lambda *a, **kw: {
            "soportado": True,
            "es_despacho_exacto": True,
            "ns": "_ns_",
            "urls_pag": [url_inicio],
            "url_base": url_inicio,
            "params": {},
        },
    )
    monkeypatch.setattr(
        rr,
        "_parsear_tarjetas_inicio",
        lambda html, base: [
            {
                "titulo": "Estado No. 010",
                "despacho": "JUZGADO 001 CIVIL DE PRUEBA",
                "fecha": "2026-12-18",
                "detail_url": url_det,
            }
        ],
    )
    monkeypatch.setattr(rr, "registrar_consulta_bitacora", lambda *a, **kw: None)

    import adjuntos_actuaciones
    import bitacora_ejecucion

    def _run_caso(url_pdf, exc):
        eventos = []
        cache_portal = {"inicio_html": html_inicio, "pdfs": {}, "pdfs_bytes": {}}
        monkeypatch.setattr(
            adjuntos_actuaciones,
            "extraer_adjuntos_html",
            lambda html, base: [{"enlace": url_pdf, "nombre": Path(url_pdf).name}],
        )
        monkeypatch.setattr(
            bitacora_ejecucion,
            "registrar",
            lambda nivel, modulo, msg, evento="", contexto=None: eventos.append((nivel, evento, msg)),
        )

        def fake_get_bytes(opener, url, **kwargs):
            if url == url_det:
                return html_det.encode("utf-8")
            if url == url_pdf:
                raise exc
            return html_inicio.encode("utf-8")

        monkeypatch.setattr(rr, "_http_get_bytes", fake_get_bytes)
        res = rr.revisar_estados_por_despacho(
            [proc],
            hoy="2026-12-20",
            url_inicio=url_inicio,
            cache_portal=cache_portal,
            ruta_cache=str(tmp_path / "cache_estados.json"),
        )
        return res, cache_portal, eventos

    # (a) y (b): HTTP 404 -> WARN pdf_estado_404, sin parcial ni fallo de portal
    res_404, cache_404, ev_404 = _run_caso(url_pdf_404, _http_404(url_pdf_404))
    assert any(n == "WARN" and e == "pdf_estado_404" for n, e, _ in ev_404)
    assert not any(e == "error_descarga_pdf_estado" for _, e, _ in ev_404)
    assert res_404.get("parcial") is False
    assert res_404.get("truncado") is False
    assert not cache_404.get("portal_caido")

    # (c): HTTP 500 -> sigue marcando parcial y registrando error_descarga_pdf_estado
    exc_500 = HTTPError(url_pdf_500, 500, "Internal Server Error", hdrs=None, fp=io.BytesIO(b""))
    res_500, _cache_500, ev_500 = _run_caso(url_pdf_500, exc_500)
    assert any(e == "error_descarga_pdf_estado" for _, e, _ in ev_500)
    assert res_500.get("parcial") is True or res_500.get("truncado") is True


def test_vigilancia_rama_propaga_proceso_privado_y_ui_html(tmp_path):
    import json
    import vigilancia_rama as vr

    ruta_rad = tmp_path / "radicados.json"
    ruta_db = tmp_path / "cpnu.db"
    ruta_rad.write_text(
        json.dumps({"procesos": [{"radicado": RAD_MOCK, "nombre": "ACTORA PRUEBA", "activo": True}]}),
        encoding="utf-8",
    )

    nota_priv = cpnu_cache.MSG_PROCESO_PRIVADO_CPNU
    res = vr._consultar_cpnu_procesos(
        [{"radicado": RAD_MOCK}],
        ruta_db=str(ruta_db),
        ruta_radicados=str(ruta_rad),
        guardar_radicados=True,
        fetcher_json=lambda url, timeout=10, **kw: {
            "procesos": [{"idProceso": 999, "esPrivado": True, "llaveProceso": RAD_MOCK}]
        },
    )
    info = res["por_radicado"][RAD_MOCK]
    assert info["estado_cpnu"] == "proceso_privado"
    assert info["proceso_privado_cpnu"] is True
    assert info["cpnu_nota"] == nota_priv

    guardado = json.loads(ruta_rad.read_text(encoding="utf-8"))
    proc_g = guardado["procesos"][0]
    assert proc_g["estado_cpnu"] == "proceso_privado"
    assert proc_g["proceso_privado_cpnu"] is True
    assert proc_g["cpnu_nota"] == nota_priv

    resumen = ui_html._resumen_rama_proceso(proc_g)
    assert resumen["estadoActuacion"] == "proceso_privado"
    assert resumen["etiquetaEstado"] == "Proceso privado en CPNU"
    assert nota_priv in resumen["actuacion"]


def test_ui_html_renderiza_proceso_privado_chip_tarjeta_y_ficha():
    html = BASE_UI.read_text(encoding="utf-8")
    assert "p.estadoActuacion === 'proceso_privado'" in html
    assert re.search(
        r"const textoChip = .*p\.estadoActuacion === 'proceso_privado'",
        html,
    )
    assert re.search(
        r"p\.estadoActuacion === 'sin_actuaciones'\s*\|\|\s*p\.estadoActuacion === 'proceso_privado'\s*\?\s*'Estado'",
        html,
    )
    assert "Proceso privado en CPNU" in html


def test_pdf_estado_unico_404_marca_parcial(monkeypatch):
    url_inicio = "https://example.invalid/inicio"
    url_det = "https://example.invalid/detalle/1"
    url_pdf_404 = "https://example.invalid/estado_unico_404.pdf"

    proc = {
        "radicado": RAD_MOCK,
        "nombre": "ACTORA PRUEBA vs DEMANDADA PRUEBA",
        "despacho": "JUZGADO 001 CIVIL DE PRUEBA",
        "departamento": "BOLIVAR",
        "municipio": "CARTAGENA",
        "_fecha_fin_test": "2026-12-20",
    }

    html_inicio = (
        '<div class="PublicacionesEfectosProcesalesPortletV2">'
        '<a href="' + url_det + '">Estado No. 010</a>'
        '</div>'
    )
    html_det = f'<a href="{url_pdf_404}">Estado_Unico_404.pdf</a>'
    eventos = []

    monkeypatch.setattr(
        rr,
        "resolver_filtros_inicio",
        lambda *a, **kw: {
            "soportado": True,
            "es_despacho_exacto": True,
            "ns": "_ns_",
            "urls_pag": [url_inicio],
            "url_base": url_inicio,
            "params": {},
        },
    )
    monkeypatch.setattr(
        rr,
        "_parsear_tarjetas_inicio",
        lambda html, base: [
            {
                "titulo": "Estado No. 010",
                "despacho": "JUZGADO 001 CIVIL DE PRUEBA",
                "fecha": "2026-12-18",
                "detail_url": url_det,
            }
        ],
    )

    def fake_get_bytes(opener, url, **kwargs):
        if url == url_det:
            return html_det.encode("utf-8")
        if url == url_pdf_404:
            raise _http_404(url)
        return html_inicio.encode("utf-8")

    monkeypatch.setattr(rr, "_http_get_bytes", fake_get_bytes)
    monkeypatch.setattr(rr, "_cargar_cache_estados_hash", lambda: {})
    monkeypatch.setattr(rr, "_guardar_cache_estados_hash", lambda d: None)
    monkeypatch.setattr(rr, "registrar_consulta_bitacora", lambda *a, **kw: None)

    import adjuntos_actuaciones
    monkeypatch.setattr(
        adjuntos_actuaciones,
        "extraer_adjuntos_html",
        lambda html, base: [{"enlace": url_pdf_404, "nombre": "Estado_Unico_404.pdf"}],
    )

    import bitacora_ejecucion
    monkeypatch.setattr(
        bitacora_ejecucion,
        "registrar",
        lambda nivel, modulo, msg, evento="", contexto=None: eventos.append((nivel, evento, msg)),
    )

    cache_portal = {"pdfs": {}, "pdfs_bytes": {}}
    res = rr.consultar_corto_portal_acotado(proc, "2026-12-13", url_inicio, cache_portal)
    assert any(n == "WARN" and e == "pdf_estado_404" for n, e, _ in eventos)
    assert res.get("pdfs_estado_leidos") == 0
    assert res.get("pdfs_estado_404") == 1
    assert res.get("truncado") is True
    assert "HTTP 404" in (res.get("motivo_truncado") or "")


def test_parsear_fecha_es_sin_el_dia():
    assert (
        rr.parsear_fecha_es("Notificación por Estado No.158 de 18 de diciembre de 2026")
        == "2026-12-18"
    )
    assert rr.parsear_fecha_es("Fijado el día 18 de diciembre de 2026") == "2026-12-18"
    assert rr.parsear_fecha_es("2026-12-18") == "2026-12-18"
    assert rr.parsear_fecha_es("18/12/2026") == "2026-12-18"


def test_parsear_tarjetas_inicio_fallback_titulo_y_bloque_posterior():
    html_titulo = (
        '<div class="card">'
        '<p>Despacho: JUZGADO 001 CIVIL DE PRUEBA</p>'
        '<a href="detail.jsp?id=101" title="Ver Notificación por Estado No.158 de 18 de diciembre de 2026">'
        'Ver detalle</a>'
        '</div>'
    )
    t1 = rr._parsear_tarjetas_inicio(html_titulo, "https://example.invalid/inicio")
    assert len(t1) == 1
    assert t1[0]["fecha"] == "2026-12-18"

    html_post = (
        '<div class="card">'
        '<p>Despacho: JUZGADO 001 CIVIL DE PRUEBA</p>'
        '<a href="detail.jsp?id=102">Abrir publicación</a>'
        '<span>Fecha de Publicación: 2026-12-18</span>'
        '</div>'
        '<div class="card">'
        '<p>Despacho: JUZGADO 001 CIVIL DE PRUEBA</p>'
        '<a href="detail.jsp?id=103">Otra publicación</a>'
        '<span>19 de diciembre de 2026</span>'
        '</div>'
    )
    t2 = rr._parsear_tarjetas_inicio(html_post, "https://example.invalid/inicio")
    assert len(t2) == 2
    assert t2[0]["fecha"] == "2026-12-18"
    assert t2[1]["fecha"] == "2026-12-19"


def test_extraer_metadatos_estado_pdf_sin_el_dia():
    txt_encabezado = (
        "JUZGADO 001 CIVIL DE PRUEBA\n"
        "Notificación por Estado No.158 de 18 de diciembre de 2026\n"
        f"00001-2026 | VERBAL | ACTORA | DEMANDADA\n"
    )
    meta = rr.extraer_metadatos_estado_pdf(txt_encabezado, rad=RAD_MOCK)
    assert meta["fecha_iso"] == "2026-12-18"
    assert meta["fecha_publicacion_conocida"] is True
    assert meta["numero_estado"] == "158"


def test_ventana_retrospectiva_sin_actuaciones_persistidas_y_persistencia_corto(tmp_path):
    import json

    proc = {
        "radicado": RAD_MOCK,
        "nombre": "ACTORA PRUEBA vs DEMANDADA PRUEBA",
        "despacho": "JUZGADO 001 CIVIL DE PRUEBA",
        "ultima_verificacion": "2026-12-28 08:00",
        "historial_portal": [],
    }
    desde_eff = rr._desde_proceso(proc, "2026-12-28", hoy_iso="2026-12-28")
    assert desde_eff <= "2026-12-18"

    ruta = tmp_path / "radicados.json"
    ruta.write_text(
        json.dumps(
            {
                "fecha_inicio_global": "2026-12-28",
                "procesos": [proc],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    resultados = {
        RAD_MOCK: {
            "estado": "ok_con_resultados",
            "detalle": "1 coincidencia en corto",
            "fases_verificadas": ["corto"],
            "fases_truncadas": [],
            "items": [
                {
                    "titulo": "Notificación por Estado No.158 de 18 de diciembre de 2026",
                    "fecha_iso": "2026-12-18",
                    "enlace": "https://example.invalid/detail.jsp?id=158",
                    "radicado": RAD_MOCK,
                    "despacho": "JUZGADO 001 CIVIL DE PRUEBA",
                    "origen": "portal_inicio",
                    "texto": "Estado No.158 de 18 de diciembre de 2026",
                }
            ],
        }
    }
    nuevos, errores, parciales, posibles, verificados = rr.aplicar_resultados_a_radicados(
        resultados,
        hoy="2026-12-28",
        hora="2026-12-28 09:00",
        ruta=str(ruta),
        radicados_consultados={RAD_MOCK},
    )
    assert nuevos == 1
    assert verificados == 1
    assert not errores
    data_post = json.loads(ruta.read_text(encoding="utf-8"))
    p_post = data_post["procesos"][0]
    assert any(n.get("fecha_iso") == "2026-12-18" for n in p_post.get("novedades", []))
    assert any(v.get("fecha") == "2026-12-18" for v in p_post.get("ultimas_publicaciones_visibles", []))


def test_extraer_numero_despacho_especialidad_intermedia():
    assert rr.extraer_numero_despacho("Juzgado Municipal - Civil 002 de Cartagena") == 2
    assert rr.extraer_numero_despacho("Juzgado 002 Civil Municipal") == 2

    proc = {
        "radicado": "13001400300220260000100",
        "despacho": "Juzgado 002 Civil Municipal de Cartagena",
        "departamento": "BOLIVAR",
        "municipio": "CARTAGENA",
    }
    assert (
        rr._coincide_despacho_encabezado_estado(
            "Juzgado Municipal - Civil 002 de Cartagena", proc
        )
        is True
    )




