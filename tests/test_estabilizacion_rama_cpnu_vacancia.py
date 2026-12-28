"""Pruebas de estabilización: ventana retrospectiva en vacancia, integración CPNU+chat y anti-enmascaramiento."""

import json
import os
import sys
from datetime import date
from unittest.mock import patch

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import calendario_judicial
import cpnu_cache
import enrutador_intenciones
import gestion_radicados
import hud_prompt
import revisar_rama
import vigilancia_rama

RAD_FICTICIO = "00001000200120260012300"


def test_primera_revision_en_vacancia_usa_ventana_retrospectiva():
    proc = {
        "nombre": "CASO FICTICIO ALFA",
        "radicado": RAD_FICTICIO,
        "despacho": "Juzgado 01 Civil Municipal",
        "desde": "2026-12-27",
        "ultima_verificacion": "",
        "historial_portal": [],
        "_fecha_fin_test": "2026-12-27",
    }
    desde_eff = revisar_rama._desde_proceso(proc, hoy_iso="2026-12-27")
    assert desde_eff < "2026-12-01", f"Se esperaba ventana anterior a vacancia (noviembre o antes), got {desde_eff}"

    desde_v, hasta_v = revisar_rama.ventana_ultimos_dias_habiles(
        "2026-12-27",
        dias_habiles=revisar_rama.DIAS_HABILES_PRIMERA_REVISION,
        incluir_vacancia=True,
    )
    assert desde_eff == desde_v
    assert hasta_v == "2026-12-27"
    # La fecha desde no debe caer en vacancia judicial (debe ser hábil judicial real)
    assert calendario_judicial.es_dia_habil(date.fromisoformat(desde_eff), incluir_vacancia=True)

    # Revisión posterior ya verificada durante vacancia tampoco debe quedar en 0 días hábiles
    proc_verif = {
        "nombre": "CASO FICTICIO BETA",
        "radicado": RAD_FICTICIO,
        "desde": "2026-12-27",
        "ultima_verificacion": "2026-12-26 09:00:00",
        "historial_portal": [{"fecha_iso": "2026-11-20", "titulo": "Auto anterior"}],
        "_fecha_fin_test": "2026-12-27",
    }
    desde_post = revisar_rama._resolver_desde_efectivo(proc_verif, desde="2026-12-27", hoy_iso="2026-12-27")
    assert desde_post < "2026-12-20", f"En vacancia, la revisión posterior debe saltar hacia antes del 20 dic: {desde_post}"


def test_consultar_corto_portal_no_recorta_tarjetas_contra_hoy():
    proc = {
        "nombre": "CASO FICTICIO GAMMA",
        "radicado": RAD_FICTICIO,
        "despacho": "Juzgado 01 Civil Municipal",
        "desde": "2026-12-27",
        "ultima_verificacion": "",
        "historial_portal": [],
        "_fecha_fin_test": "2026-12-27",
    }
    html_inicio = (
        "<html><body>PublicacionesEfectosProcesalesPortletV2"
        "<div class='card'><a href='https://portal.test/det1'>Auto Noviembre</a>"
        "<span>2026-11-18</span><span>Juzgado 01 Civil Municipal</span></div>"
        "</body></html>"
    )
    html_det = "<html><body><p>Radicado 00001000200120260012300</p></body></html>"

    def fake_get(opener, url, **kwargs):
        if "det1" in url:
            return html_det.encode("utf-8")
        return html_inicio.encode("utf-8")

    cache_portal = {"inicio_html": html_inicio, "catalogo_despachos": None, "pdfs": {}}
    with (
        patch.object(
            revisar_rama,
            "resolver_filtros_inicio",
            return_value={"soportado": True, "cods_despacho": ["000010002000"], "es_despacho_exacto": True},
        ),
        patch.object(revisar_rama, "_http_get_bytes", side_effect=fake_get),
        patch.object(
            revisar_rama,
            "_parsear_tarjetas_inicio",
            return_value=[{
                "fecha": "2026-11-18",
                "titulo": "Auto Noviembre",
                "detail_url": "https://portal.test/det1",
                "despacho": "Juzgado 01 Civil Municipal",
            }],
        ),
    ):
        res = revisar_rama.consultar_corto_portal_acotado(
            proc,
            desde="2026-12-27",
            url_inicio="https://portal.test/inicio",
            cache_portal=cache_portal,
        )
    assert res["soportado"] is True
    assert res["ok"] is True
    assert res["publicaciones_despacho_total"] == 1
    assert res["publicaciones_revisadas"] == 1


def test_ciclo_vigilancia_integra_cpnu_y_hud_prompt_contexto(tmp_path, monkeypatch):
    r_json = tmp_path / "radicados.json"
    r_cpnu = tmp_path / "cpnu_cache.db"
    r_estado = tmp_path / "vigilancia_estado.json"
    r_lock = tmp_path / "vigilancia.lock"

    datos_ini = {
        "fecha_inicio_global": "2026-11-01",
        "procesos": [{
            "nombre": "PROCESO PRUEBA CPNU",
            "radicado": RAD_FICTICIO,
            "despacho": "Juzgado 01 Civil Municipal",
            "desde": "2026-11-01",
            "activo": True,
            "estado_consulta": "ok_sin_resultados",
            "detalle_estado": "Portal verificado en fase largo; sin publicaciones.",
            "ultimas_publicaciones_visibles": [
                {"fecha_iso": "2026-11-10", "titulo": "Estado 045", "despacho_confirmado": True}
            ],
            "ultima_revision": "2026-12-27 08:00:00",
            "novedades": [],
        }],
    }
    r_json.write_text(json.dumps(datos_ini, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setenv("GEMMA_CPNU_DB", str(r_cpnu))
    monkeypatch.setattr(gestion_radicados, "RUTA_JSON", str(r_json))
    monkeypatch.setattr(vigilancia_rama, "RUTA_JSON", str(r_json))
    monkeypatch.setattr(vigilancia_rama, "RUTA_ESTADO", str(r_estado))
    monkeypatch.setattr(vigilancia_rama, "RUTA_LOCK", str(r_lock))

    def fake_cpnu_fetch(url):
        if "NumeroRadicacion" in url:
            return {
                "procesos": [{
                    "idProceso": 999111,
                    "llaveProceso": RAD_FICTICIO,
                    "despacho": "Juzgado 01 Civil Municipal",
                    "fechaUltimaActuacion": "2026-11-25T00:00:00",
                }]
            }
        return {
            "paginacion": {"cantidadPaginas": 1},
            "actuaciones": [{
                "idRegActuacion": "ACT-001",
                "consActuacion": 12,
                "fechaActuacion": "2026-11-25T00:00:00",
                "actuacion": "Auto Fija Fecha",
                "anotacion": "Se fija audiencia virtual de prueba",
                "fechaRegistro": "2026-11-25T10:00:00",
                "conDocumentos": False,
            }],
        }

    orig_consultar = cpnu_cache.consultar_cpnu_incremental

    def wrapped_consultar(rad, **kwargs):
        kwargs["fetcher_json"] = fake_cpnu_fetch
        kwargs["ruta_db"] = str(r_cpnu)
        return orig_consultar(rad, **kwargs)

    with (
        patch.object(vigilancia_rama, "_ejecutar_script", return_value=(True, "")),
        patch.object(cpnu_cache, "consultar_cpnu_incremental", side_effect=wrapped_consultar),
        patch.object(vigilancia_rama, "_recopilar_alertas_terminos", return_value=(True, [], {})),
        patch.object(vigilancia_rama, "exportar_excel_publicaciones", return_value=(str(tmp_path / "out.xlsx"), 1, 0, {})),
    ):
        est = vigilancia_rama.ciclo_vigilancia(notificar=False, esperas_reintento_ciclo=())

    assert est["cpnu_ok"] is True
    assert est["revisar_ok"] is True
    guardado = json.loads(r_json.read_text(encoding="utf-8"))
    proc_g = guardado["procesos"][0]
    assert proc_g["estado_cpnu"] == "ok"
    assert proc_g["ultima_actuacion_cpnu"]["fecha_actuacion"] == "2026-11-25"
    assert proc_g["ultima_actuacion_cpnu"]["actuacion"] == "Auto Fija Fecha"

    # Verificar contexto_rama usando la copia en tmp_path
    with patch.object(os.path, "dirname", return_value=str(tmp_path)):
        ctx = hud_prompt.contexto_rama("como van los procesos", permitir_memorial=False)
    assert "Auto Fija Fecha" in ctx
    assert "2026-11-25" in ctx
    assert "Estado 045" in ctx
    assert "Portal verificado en fase largo" in ctx
    assert "CPNU=" in ctx
    assert "Publicaciones=" in ctx


@pytest.mark.parametrize(
    "consulta",
    [
        "como van los procesos",
        "cómo van los procesos",
        "estado de los procesos",
        "últimas actuaciones",
        "ultimas actuaciones",
    ],
)
def test_consultas_naturales_estado_y_actuaciones(tmp_path, monkeypatch, consulta):
    assert enrutador_intenciones.clasificar_intencion(consulta) == "vigilancia_rama"
    assert enrutador_intenciones.es_orden_revision_rama(consulta) is True

    r_json = tmp_path / "radicados.json"
    datos = {
        "procesos": [{
            "nombre": "CASO DEMO CHAT",
            "radicado": RAD_FICTICIO,
            "despacho": "Juzgado 01 Civil Municipal",
            "activo": True,
            "estado_consulta": "ok_sin_resultados",
            "detalle_estado": "Sin novedades en publicaciones hoy.",
            "ultimas_publicaciones_visibles": [
                {"fecha_iso": "2026-11-12", "titulo": "Estado 010"}
            ],
            "estado_cpnu": "ok",
            "ultima_actuacion_cpnu": {
                "fecha_actuacion": "2026-11-26",
                "actuacion": "Auto Admite Prueba",
                "anotacion": "Notificación registrada",
                "estado_consulta": "ok",
            },
            "novedades": [],
        }]
    }
    r_json.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(vigilancia_rama, "RUTA_JSON", str(r_json))

    with patch.object(
        vigilancia_rama,
        "exportar_excel_publicaciones",
        return_value=(str(tmp_path / "reporte.xlsx"), 1, 0, {"sin_indexar": 1, "con_resultados": 0, "errores_portal": 0, "revisiones_parciales": 0}),
    ):
        resp = vigilancia_rama.interceptar_chat(consulta)

    assert resp is not None
    assert "Auto Admite Prueba" in resp
    assert "2026-11-26" in resp
    assert "CPNU:" in resp
    assert "Publicaciones:" in resp


def test_waf_inicio_y_fallo_cpnu_no_enmascaran_como_ok(tmp_path, monkeypatch):
    # A) /inicio sin portlet (WAF o HTML inesperado)
    proc = {
        "nombre": "CASO WAF",
        "radicado": RAD_FICTICIO,
        "despacho": "Juzgado 01 Civil Municipal",
        "desde": "2026-11-01",
        "activo": True,
        "_fecha_fin_test": "2026-12-27",
    }
    cache_portal = {"inicio_html": None, "catalogo_despachos": None, "pdfs": {}}
    with (
        patch.object(
            revisar_rama,
            "resolver_filtros_inicio",
            return_value={"soportado": True, "cods_despacho": ["000010002000"], "es_despacho_exacto": True},
        ),
        patch.object(revisar_rama, "_http_get_bytes", return_value=b"<html><body>Access Denied WAF</body></html>"),
    ):
        res_corto = revisar_rama.consultar_corto_portal_acotado(
            proc,
            desde="2026-11-01",
            url_inicio="https://portal.test/inicio",
            cache_portal=cache_portal,
        )
    assert res_corto["soportado"] is False
    assert res_corto.get("waf_o_html_invalido") is True
    assert "PublicacionesEfectosProcesalesPortletV2" in res_corto.get("error", "")

    # B) revisar_estados_por_despacho con WAF/inicio_no_soportado no devuelve vacío silencioso
    res_desp = revisar_rama.revisar_estados_por_despacho(
        [proc],
        url_inicio="https://portal.test/inicio",
        cache_portal=cache_portal,
        hoy="2026-12-27",
    )
    assert res_desp["soportado"] is False
    assert res_desp.get("parcial") is True
    assert RAD_FICTICIO in (res_desp.get("errores_por_radicado") or {})

    # C) Fallo de CPNU mientras Publicaciones responde => degradado=True y revisar_ok=False
    r_json = tmp_path / "radicados.json"
    r_cpnu = tmp_path / "cpnu_cache.db"
    r_estado = tmp_path / "vigilancia_estado.json"
    r_lock = tmp_path / "vigilancia.lock"
    r_json.write_text(json.dumps({"procesos": [proc]}, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setenv("GEMMA_CPNU_DB", str(r_cpnu))
    monkeypatch.setattr(gestion_radicados, "RUTA_JSON", str(r_json))
    monkeypatch.setattr(vigilancia_rama, "RUTA_JSON", str(r_json))
    monkeypatch.setattr(vigilancia_rama, "RUTA_ESTADO", str(r_estado))
    monkeypatch.setattr(vigilancia_rama, "RUTA_LOCK", str(r_lock))

    def fake_cpnu_timeout(url):
        raise TimeoutError("CPNU timeout simulado")

    orig_consultar = cpnu_cache.consultar_cpnu_incremental

    def wrapped_timeout(rad, **kwargs):
        kwargs["fetcher_json"] = fake_cpnu_timeout
        kwargs["ruta_db"] = str(r_cpnu)
        return orig_consultar(rad, **kwargs)

    with (
        patch.object(vigilancia_rama, "_ejecutar_script", return_value=(True, "")),
        patch.object(cpnu_cache, "consultar_cpnu_incremental", side_effect=wrapped_timeout),
        patch.object(vigilancia_rama, "_recopilar_alertas_terminos", return_value=(True, [], {})),
        patch.object(vigilancia_rama, "exportar_excel_publicaciones", return_value=(str(tmp_path / "out.xlsx"), 1, 0, {})),
    ):
        est = vigilancia_rama.ciclo_vigilancia(notificar=False, esperas_reintento_ciclo=())

    assert est["cpnu_ok"] is False
    assert est["degradado"] is True
    assert est["revisar_ok"] is False
    assert "CPNU falló" in est["causa_real"]
    assert "Publicaciones Procesales respondió" in est["causa_real"]


def test_ui_resumen_rama_muestra_actuacion_cpnu_y_no_sin_actuaciones():
    import ui_html

    proc = {
        "nombre": "CASO FICTICIO CPNU",
        "radicado": RAD_FICTICIO,
        "estado_consulta": "ok_sin_resultados",
        "estado_cpnu": "ok",
        "ultima_actuacion_cpnu": {
            "fecha_actuacion": "2026-12-10",
            "actuacion": "Auto admite demanda",
            "anotacion": "Se admite demanda ficticia",
            "fecha_consulta": "2026-12-28 00:00:00",
        },
        "historial_portal": [],
        "ultimas_publicaciones_visibles": [],
    }
    res = ui_html._resumen_rama_proceso(proc)
    assert res["fuente"] == "CPNU"
    assert res["estadoActuacion"] == "cpnu"
    assert res["fechaISO"] == "2026-12-10"
    assert "Auto admite demanda" in res["actuacion"]
    assert "CPNU" in res["etiquetaEstado"]
    assert res["etiquetaEstado"] != "Sin actuaciones registradas"
    assert res["actuacion"] != "Sin actuaciones registradas"


def test_ui_resumen_rama_estado_degradado_y_cero_resultados():
    import ui_html

    proc_degradado = {
        "nombre": "CASO FICTICIO DEGRADADO",
        "radicado": RAD_FICTICIO,
        "estado_consulta": "ok_sin_resultados",
        "estado_cpnu": "error_cpnu",
        "cpnu_error": "Timeout simulado",
        "historial_portal": [],
        "ultimas_publicaciones_visibles": [],
    }
    res_deg = ui_html._resumen_rama_proceso(proc_degradado)
    assert res_deg["estadoActuacion"] == "consulta_parcial"
    assert "CPNU no disponible" in res_deg["etiquetaEstado"]
    assert res_deg["actuacion"] != "Sin actuaciones registradas"

    proc_vacio = {
        "nombre": "CASO FICTICIO VACIO",
        "radicado": RAD_FICTICIO,
        "estado_consulta": "ok_sin_resultados",
        "estado_cpnu": "sin_resultados",
        "historial_portal": [],
        "ultimas_publicaciones_visibles": [],
    }
    res_vacio = ui_html._resumen_rama_proceso(proc_vacio)
    assert res_vacio["estadoActuacion"] == "sin_actuaciones"
    assert res_vacio["etiquetaEstado"] == "Sin actuaciones registradas"


def test_ui_consultar_rama_dispara_revision_individual(tmp_path, monkeypatch):
    import ui_html

    enviados = []

    class DummyBridge:
        def _submit_text(self, txt):
            enviados.append(txt)

        consultar_rama = ui_html.HtmlAvatarWindow.consultar_rama

    db_ficticia = {
        "procesos": [{"nombre": "CASO FICTICIO BTN", "radicado": RAD_FICTICIO, "activo": True}]
    }
    with patch("gestion_radicados.cargar_db", return_value=db_ficticia):
        b = DummyBridge()
        b.consultar_rama(RAD_FICTICIO)

    assert len(enviados) == 1
    assert RAD_FICTICIO in enviados[0]
    assert "Rama Judicial" in enviados[0]
    assert "en vivo" in enviados[0].lower()

    r_json = tmp_path / "radicados.json"
    r_json.write_text(json.dumps(db_ficticia, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(vigilancia_rama, "RUTA_JSON", str(r_json))

    llamado = {"ciclo": False, "forzar_completo": False}

    def fake_ciclo(**kwargs):
        llamado["ciclo"] = True
        llamado["forzar_completo"] = bool(kwargs.get("forzar_completo"))
        return {
            "excel_generado": str(tmp_path / "out.xlsx"),
            "total_excel": 1,
            "con_novedad_excel": 0,
            "resumen_excel": {"sin_indexar": 1, "con_resultados": 0, "errores_portal": 0, "revisiones_parciales": 0},
        }

    with (
        patch.object(vigilancia_rama, "ciclo_vigilancia", side_effect=fake_ciclo),
        patch.object(vigilancia_rama, "_abrir_excel_si_escritorio"),
    ):
        resp = vigilancia_rama.interceptar_chat(enviados[0])

    assert resp is not None
    assert llamado["ciclo"] is True
    assert llamado["forzar_completo"] is True


def test_gemma_ui_renderiza_cpnu_y_consulta_parcial():
    ruta_html = os.path.join(BASE, "gemma_ui.html")
    with open(ruta_html, "r", encoding="utf-8") as f:
        html = f.read()

    assert "p.estadoActuacion === 'cpnu'" in html
    assert "p.estadoActuacion === 'consulta_parcial'" in html
    assert "Última actuación CPNU" in html
    assert "Revisar en vivo el estado y última actuación del radicado" in html
