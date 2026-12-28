"""Pruebas de orden cronológico real, notificaciones estructuradas y tarjetas limpias."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import revisar_rama
import ui_html
import vigilancia_rama


def test_orden_cronologico_mezclado_con_vencido_y_sin_fecha():
    items = [
        {"id": "oct", "fecha_iso": "2026-10-26", "titulo": "Auto octubre"},
        {"id": "sin_fecha", "fecha_iso": "", "titulo": "Sin fecha"},
        {"id": "nov13_vencido", "fecha_iso": "2026-11-13", "semaforo": {"nivel": "vencido"}, "titulo": "Vencido"},
        {"id": "dic14", "fecha_iso": "2026-12-14", "titulo": "Auto diciembre"},
        {"id": "nov20", "fecha_iso": "2026-11-20", "titulo": "Auto 20 nov"},
        {"id": "nov25", "fecha_iso": "2026-11-25", "titulo": "Auto 25 nov"},
    ]
    ordenados = vigilancia_rama.ordenar_por_fecha_reciente(items)
    assert [x["id"] for x in ordenados] == [
        "dic14",
        "nov25",
        "nov20",
        "nov13_vencido",
        "oct",
        "sin_fecha",
    ]


def test_fecha_orden_proceso_toma_fecha_iso_mas_reciente():
    verif = {
        "fase": "corto",
        "despacho_confirmado": True,
        "radicado_completo": False,
        "verificado_en": "2026-12-14 08:00",
    }
    proc = {
        "radicado": "13001000000000000000001",
        "historial_portal": [{"titulo": "Auto anterior", "fecha_iso": "2026-11-13", **verif}],
        "ultimas_publicaciones_visibles": [
            {"archivo": "estado_1.pdf", "fecha": "2026-10-26", **verif},
            {"archivo": "estado_2.pdf", "fecha": "2026-12-14", **verif},
        ],
    }
    assert ui_html._fecha_orden_proceso(proc) == "2026-12-14"


def test_resumen_revision_estructurado_y_sin_jerga():
    resumen = vigilancia_rama.formatear_resumen_revision(
        hora="2026-12-22 04:26",
        completos=4,
        parciales=[
            {
                "proceso": "Proceso Prueba A",
                "motivo": "fase corto truncada (15/15 revisados en 2 pág(s)) sin corte seguro por fecha",
            }
        ],
        novedades=[
            {"fecha_iso": "2026-11-20", "titulo": "Auto admisorio"},
            {"fecha_iso": "2026-12-14", "titulo": "Auto fija fecha"},
        ],
        ocr_pendientes=1,
        sin_cambios=2,
    )
    assert "Revisión Rama Judicial · 04:26 — 4 completos, 1 parcial" in resumen
    assert "\nNovedades\n" in resumen
    assert "\nPendientes de revisar\n" in resumen
    assert "Al día / sin cambios: 2 proceso(s)" in resumen
    # Orden: 14 Dic antes que 20 Nov
    pos_dic = resumen.find("Auto fija fecha")
    pos_nov = resumen.find("Auto admisorio")
    assert 0 <= pos_dic < pos_nov
    # Libre de jerga técnica
    low = resumen.lower()
    assert "fase corto truncada" not in low
    assert "subconjunto leído" not in low
    assert "sin corte seguro por fecha" not in low


def test_limpiar_jerga_detalle_rama():
    crudo = (
        "Revisión parcial/incompleta: fase corto truncada (15/15 revisados en 2 pág(s)) "
        "sin corte seguro por fecha. Se hallaron 1 publicación(es) en el subconjunto leído."
    )
    limpio = vigilancia_rama.limpiar_jerga_detalle_rama(crudo)
    low = limpio.lower()
    assert "fase corto truncada" not in low
    assert "subconjunto leído" not in low
    assert "sin corte seguro por fecha" not in low
    assert "15 de 15" in limpio


def test_sin_contradiccion_en_tarjeta_con_publicacion_por_estado():
    proc = {
        "radicado": "13001000000000000000002",
        "estado_consulta": "ok_sin_resultados",
        "historial_portal": [],
        "ultimas_publicaciones_visibles": [
            {
                "archivo": "Estado_045.pdf",
                "fecha": "2026-11-25",
                "numero_estado": "045",
                "fase": "corto",
                "despacho_confirmado": True,
                "radicado_completo": True,
                "verificado_en": "2026-12-22 04:00",
            }
        ],
    }
    res = ui_html._formatear_publicacion_ui(ui_html._resumen_rama_proceso(proc))
    assert res["tipoActuacion"] == "publicacion"
    assert res["estadoActuacion"] == "publicacion_estado"
    assert "Sin actuaciones en la Rama" not in res["etiquetaEstado"]
    assert "Publicación en estado" in res["etiquetaEstado"]
    assert "25 Nov 2026" in res["etiquetaEstado"]


def test_topes_inicio_ampliados_y_acotados():
    assert revisar_rama.MAX_PAGINAS_SEGURIDAD_CORTO == 60
    assert 20 <= revisar_rama.MAX_PAGINAS_INICIO <= 40
    assert 60 <= revisar_rama.MAX_DETALLES_INICIO <= 120


def test_gemma_ui_ordena_reciente_y_evita_duplicados():
    html = (ROOT / "gemma_ui.html").read_text(encoding="utf-8")
    assert "function fechaOrdenISO(p)" in html
    assert "function compararPorFechaReciente(a, b)" in html
    assert "filtrados.sort(compararPorFechaReciente)" in html
    assert "procesos.filter(novedadReciente).sort(compararPorFechaReciente)" in html
    assert "alTxt.toLowerCase().startsWith(semEtq)" in html
    assert "? '<span style=\"color: var(--text-secondary);\">Publicación</span>'" not in html


def test_resumen_revision_parcial_solo_ocr_sin_frase_contradictoria():
    resumen = vigilancia_rama.formatear_resumen_revision(
        hora="2026-12-22 04:40",
        completos=4,
        parciales=[{"proceso": "Proceso Prueba B", "motivo": ""}],
        ocr_pendientes=2,
        sin_cambios=4,
    )
    assert "muchas publicaciones recientes" not in resumen.lower()
    assert "PDF(s) pendiente(s) de OCR" in resumen
