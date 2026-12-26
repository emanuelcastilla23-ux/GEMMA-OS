"""Pruebas unitarias sintéticas para la extracción consistente de numero_estado."""
import pytest

from revisar_rama import _extraer_numero_estado
from ui_html import _formatear_publicacion_ui, _resumen_rama_proceso


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("ESTADO 215-2026.pdf", "215-2026"),
        ("ESTADO N° 123 DEL 27 DE NOVIEMBRE DE 2026.pdf", "123"),
        ("01 ESTADO No.175-NOVIEMBRE 11 DE 2026.pdf", "175"),
        ("01 ESTADO No.101-08-07-2026.pdf", "101"),
        ("160 ESTADO 160 DE 27 DE OCTUBRE DE 2026.pdf", "160"),
        ("ESTADOS Nº 42-2026.pdf", "42-2026"),
        ("ESTADO N. 88 DEL 05 DE MAYO DE 2026.pdf", "88"),
        ("ESTADO Nro. 019 - 2026.pdf", "019-2026"),
        ("estado n° 7 del 1 de marzo de 2026.pdf", "7"),
        ("0570-2026AUTOINADMITE.pdf", ""),
        ("ESTADO 2026.pdf", ""),
        ("ESTADO DEL 2026", ""),
        ("ESTADO 1999.pdf", ""),
        ("AUTO ADMISORIO.pdf", ""),
    ],
)
def test_extraer_numero_estado_variantes_y_guardias(texto, esperado):
    assert _extraer_numero_estado(texto) == esperado


def test_extraer_numero_estado_usa_nombre_doc_si_texto_no_trae_numero():
    assert _extraer_numero_estado("AUTO ADMISORIO", nombre_doc="ESTADO No. 55-2026.pdf") == "55-2026"
    assert _extraer_numero_estado("ESTADO 2026.pdf", nombre_doc="ESTADO N° 91 DEL 10 DE JUNIO.pdf") == "91"


def _pub_verificada(**extra):
    base = {
        "fase": "fijacion",
        "despacho_confirmado": True,
        "radicado_completo": True,
        "verificado_en": "2026-11-27T10:00:00",
    }
    base.update(extra)
    return base


def test_resumen_rama_proceso_prioriza_campo_y_aplica_fallback():
    proceso_explicito = {
        "estado_consulta": "ok_con_novedad",
        "historial_portal": [
            _pub_verificada(
                titulo="ESTADO N° 123 DEL 27 DE NOVIEMBRE DE 2026.pdf",
                fecha_iso="2026-11-27",
                numero_estado="999",
            )
        ],
    }
    res_exp = _resumen_rama_proceso(proceso_explicito)
    assert res_exp["numeroEstado"] == "999"

    proceso_fallback = {
        "estado_consulta": "ok_con_novedad",
        "historial_portal": [
            _pub_verificada(
                titulo="01 ESTADO No.175-NOVIEMBRE 11 DE 2026.pdf",
                fecha_iso="2026-11-11",
                numero_estado="",
            )
        ],
    }
    res_fb = _resumen_rama_proceso(proceso_fallback)
    assert res_fb["numeroEstado"] == "175"

    proceso_visible = {
        "estado_consulta": "sin_consulta",
        "ultimas_publicaciones_visibles": [
            _pub_verificada(
                archivo="ESTADO 215-2026.pdf",
                fecha="2026-10-15",
                numero_estado="",
            )
        ],
    }
    res_vis = _formatear_publicacion_ui(_resumen_rama_proceso(proceso_visible))
    assert res_vis["numeroEstado"] == "215-2026"
    assert "estado 215-2026" in res_vis["etiquetaEstado"]

    proceso_guardia = {
        "estado_consulta": "sin_consulta",
        "ultimas_publicaciones_visibles": [
            _pub_verificada(
                archivo="0570-2026AUTOINADMITE.pdf",
                fecha="2026-10-15",
                numero_estado="",
            )
        ],
    }
    res_guard = _resumen_rama_proceso(proceso_guardia)
    assert res_guard["numeroEstado"] == ""
