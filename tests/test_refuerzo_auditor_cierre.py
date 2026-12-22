import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bitacora_ejecucion
import plataforma
import revisar_rama
import vigilancia_rama


def _grupo_demo(rad="13001400300120260000100"):
    return [
        {
            "filtros": {
                "soportado": True,
                "cods_despacho": ["130014003001"],
                "id_depto": "",
                "id_muni": "",
                "id_esp": "",
            },
            "procesos": [
                {
                    "radicado": rad,
                    "nombre": "PROCESO DEMO A",
                    "despacho": "JUZGADO 01 DEMO",
                    "activo": True,
                }
            ],
        }
    ]


def test_despacho_fallo_pagina_marca_truncado_y_parcial(monkeypatch):
    rad = "13001400300120260000100"
    procs = _grupo_demo(rad)[0]["procesos"]
    monkeypatch.setattr(revisar_rama, "_agrupar_procesos_por_despacho", lambda *a, **kw: _grupo_demo(rad))
    monkeypatch.setattr(
        revisar_rama,
        "_http_get_bytes",
        lambda *a, **kw: (_ for _ in ()).throw(TimeoutError("timeout red")),
    )
    res_desp = revisar_rama.revisar_estados_por_despacho(
        procs, hoy="2026-12-22", url_inicio="https://portal.test/inicio", cache_portal={}
    )
    assert res_desp["truncado"] is True
    assert res_desp["parcial"] is True
    assert res_desp["motivos_trunc"]
    assert rad in res_desp["errores_por_radicado"]

    resultados = {rad: {"estado": "ok_sin_resultados", "detalle": "0 resultados", "items": []}}
    revisar_rama.fusionar_resultados_despacho(
        resultados, res_desp["por_radicado"], errores_por_radicado=res_desp["errores_por_radicado"]
    )
    assert resultados[rad]["estado"] == "revision_parcial"
    assert resultados[rad]["fases_truncadas"]
    assert "parcial" in resultados[rad]["detalle"].lower()


def test_despacho_fallo_detalle_y_pdf_marca_truncado_y_parcial(monkeypatch):
    rad = "13001400300120260000100"
    procs = _grupo_demo(rad)[0]["procesos"]
    html_inicio = (
        '<html>PublicacionesEfectosProcesalesPortletV2 '
        '<a href="https://portal.test/det/1">Estado 001</a></html>'
    )
    monkeypatch.setattr(revisar_rama, "_agrupar_procesos_por_despacho", lambda *a, **kw: _grupo_demo(rad))
    monkeypatch.setattr(
        revisar_rama,
        "_parsear_tarjetas_inicio",
        lambda html, url: [{"fecha": "2026-12-22", "detail_url": "https://portal.test/det/1"}],
    )

    # Caso fallo detalle
    def _get_falla_det(opener, url, **kw):
        if "det/1" in url:
            raise ConnectionError("sin conexion detalle")
        return html_inicio.encode("utf-8")

    monkeypatch.setattr(revisar_rama, "_http_get_bytes", _get_falla_det)
    res_det = revisar_rama.revisar_estados_por_despacho(
        procs, hoy="2026-12-22", url_inicio="https://portal.test/inicio", cache_portal={}
    )
    assert res_det["truncado"] is True
    assert res_det["parcial"] is True
    assert any("detalle" in m.lower() for m in res_det["motivos_trunc"])

    # Caso fallo PDF
    import adjuntos_actuaciones

    monkeypatch.setattr(
        adjuntos_actuaciones,
        "extraer_adjuntos_html",
        lambda html, url: [{"enlace": "https://portal.test/estado_1.pdf", "nombre": "ESTADO 001.pdf"}],
    )

    def _get_falla_pdf(opener, url, **kw):
        if url.endswith(".pdf"):
            raise TimeoutError("timeout pdf")
        return html_inicio.encode("utf-8")

    monkeypatch.setattr(revisar_rama, "_http_get_bytes", _get_falla_pdf)
    res_pdf = revisar_rama.revisar_estados_por_despacho(
        procs, hoy="2026-12-22", url_inicio="https://portal.test/inicio", cache_portal={}
    )
    assert res_pdf["truncado"] is True
    assert res_pdf["parcial"] is True
    assert any("pdf" in m.lower() for m in res_pdf["motivos_trunc"])


def test_ciclo_reintento_pendiente_y_ocr_no_reporta_limpio(tmp_path, monkeypatch):
    rad_r = "13001400300120260000200"
    rad_o = "13001400300120260000300"
    procs = [
        {
            "radicado": rad_r,
            "nombre": "PROCESO DEMO R",
            "activo": True,
            "estado_consulta": "reintento_pendiente",
            "fallos_consecutivos": 1,
            "causa_degradacion": "timeout temporal",
        },
        {
            "radicado": rad_o,
            "nombre": "PROCESO DEMO O",
            "activo": True,
            "estado_consulta": "ok_sin_resultados",
            "pdfs_ocr_pendientes": [{"paginas": 12, "motivo": "tamano"}],
        },
    ]
    ruta_json = tmp_path / "radicados.json"
    ruta_json.write_text(json.dumps({"procesos": procs}), encoding="utf-8")
    ruta_estado = tmp_path / "estado_vigilancia.json"
    ruta_xlsx = tmp_path / "pub.xlsx"
    ruta_bit = tmp_path / "bitacora.jsonl"

    monkeypatch.setattr(vigilancia_rama, "RUTA_JSON", str(ruta_json))
    monkeypatch.setattr(vigilancia_rama, "RUTA_ESTADO", str(ruta_estado))
    monkeypatch.setattr(vigilancia_rama, "RUTA_LOCK", str(tmp_path / "vig.lock"))
    monkeypatch.setattr(vigilancia_rama, "RUTA_ALERTA", str(tmp_path / "alerta.txt"))
    monkeypatch.setattr(vigilancia_rama, "CARPETA_INFORMES", str(tmp_path))
    monkeypatch.setattr(vigilancia_rama, "cargar_procesos", lambda: procs)
    monkeypatch.setattr(vigilancia_rama, "_ejecutar_script", lambda *a, **kw: (True, "ok"))
    monkeypatch.setattr(vigilancia_rama, "_recopilar_alertas_terminos", lambda **kw: (True, [], []))
    monkeypatch.setattr(vigilancia_rama, "_notificar_escritorio", lambda *a, **kw: True)
    import gestion_radicados
    monkeypatch.setattr(gestion_radicados, "radicados_activos", lambda: {rad_r, rad_o})
    monkeypatch.setattr(vigilancia_rama, "exportar_excel_publicaciones", lambda *a, **kw: (str(ruta_xlsx), 2, 0, {"errores_portal": 0, "revisiones_parciales": 1, "con_resultados": 0, "sin_indexar": 0, "pendientes": 1}))
    monkeypatch.setattr(bitacora_ejecucion, "RUTA_DEFECTO", str(ruta_bit))

    # Ejecutar ciclo
    res = vigilancia_rama.ciclo_vigilancia(notificar=False, esperas_reintento_ciclo=())
    assert res["revisar_ok"] is False
    assert res["degradado"] is True
    assert res["reanudable"] is True
    assert rad_r in res["radicados_pendientes"]
    assert rad_o in res["radicados_pendientes"]
    assert res["reintentos_pendientes_count"] == 1
    assert res["pdfs_ocr_pendientes_count"] == 1


def test_notificar_escritorio_registra_warn_si_falla_o_no_hay_notify_send(tmp_path, monkeypatch):
    ruta_bit = tmp_path / "bitacora.jsonl"
    monkeypatch.setenv("GEMMA_BITACORA_EJECUCION", str(ruta_bit))
    monkeypatch.setattr(bitacora_ejecucion, "RUTA_DEFECTO", str(ruta_bit))
    monkeypatch.setattr(plataforma, "ES_MAC", False)
    monkeypatch.setattr(plataforma, "ES_WIN", False)
    monkeypatch.setattr(plataforma.shutil, "which", lambda cmd: None)

    assert plataforma.notificar("Titulo", "Cuerpo") is False
    ok = vigilancia_rama._notificar_escritorio("Titulo Privado", "Nombre Parte Ficticio")
    assert ok is False

    lineas = [json.loads(x) for x in ruta_bit.read_text(encoding="utf-8").splitlines() if x.strip()]
    assert any(e.get("nivel") == "WARN" and e.get("evento") == "notificacion_fallida" for e in lineas)
    texto_log = ruta_bit.read_text(encoding="utf-8")
    assert "Nombre Parte Ficticio" not in texto_log
    assert "Titulo Privado" not in texto_log
