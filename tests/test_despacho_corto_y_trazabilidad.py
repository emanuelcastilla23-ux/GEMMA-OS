import json
from pathlib import Path

import carpeta_probatoria
import casos
import gestion_radicados
import revisar_rama
import terminos_rama
import ui_html
import vigilancia_rama


def _proceso_ejemplo():
    return {
        "radicado": "13001400300120260010000",
        "nombre": "ANDRES FELIPE MORALES CONTRA CLARA LUCIA TORRES",
        "despacho": "JUZGADO 01 CIVIL MUNICIPAL DE CARTAGENA",
        "formato": "corto",
    }


def test_elegir_por_corto_rechaza_homonimo_de_otro_despacho():
    proc = _proceso_ejemplo()
    candidatos = [
        {
            "titulo": "ESTADO CALI",
            "texto": "2026-00100 ANDRES FELIPE MORALES CLARA LUCIA TORRES JUZGADO 02 LABORAL DE CALI",
            "largo": False,
            "hits": 4,
        },
        {
            "titulo": "ESTADO OTRO JUZGADO CARTAGENA",
            "texto": "2026-00100 ANDRES FELIPE MORALES CLARA LUCIA TORRES JUZGADO 02 CIVIL MUNICIPAL DE CARTAGENA",
            "largo": False,
            "hits": 4,
        },
    ]

    confirmados, posibles = revisar_rama.elegir_por_corto(
        candidatos, 4, "corto", proc=proc, devolver_posibles=True
    )

    assert confirmados == []
    assert posibles == []
    assert revisar_rama.elegir_por_corto(candidatos, 4, "corto", proc=proc) == []


def test_elegir_por_corto_acepta_mismo_despacho_y_guarda_trazabilidad(tmp_path):
    proc = _proceso_ejemplo()
    cand_mismo = {
        "titulo": "ESTADO_042.pdf",
        "texto": "2026-00100 ANDRES MORALES JUZGADO 01 CIVIL MUNICIPAL DE CARTAGENA",
        "largo": False,
        "hits": 2,
        "fecha_iso": "2026-12-10",
    }

    confirmados, posibles = revisar_rama.elegir_por_corto(
        [cand_mismo], 4, "corto", proc=proc, devolver_posibles=True
    )
    assert confirmados == [cand_mismo]
    assert posibles == []

    ruta = tmp_path / "radicados.json"
    ruta.write_text(json.dumps({"procesos": [proc]}), encoding="utf-8")

    revisar_rama.aplicar_resultados_a_radicados(
        {
            proc["radicado"]: {
                "estado": "ok_con_resultados",
                "detalle": "1 publicación",
                "items": [dict(cand_mismo, fase="corto", despacho_confirmado=True, radicado_completo=False)],
                "fases_verificadas": ["corto"],
                "fases_truncadas": [],
            }
        },
        "2026-12-16",
        "2026-12-16 08:30",
        ruta=str(ruta),
    )

    guardado = json.loads(ruta.read_text(encoding="utf-8"))["procesos"][0]
    vis = guardado["ultimas_publicaciones_visibles"][0]
    assert vis["fase"] == "corto"
    assert vis["despacho_confirmado"] is True
    assert vis["radicado_completo"] is False
    assert vis["verificado_en"] == "2026-12-16 08:30"


def test_elegir_por_corto_solo_hits_mayor_igual_2_va_a_posibles():
    proc = _proceso_ejemplo()
    solo_nombre = {
        "titulo": "ESTADO SIN DESPACHO",
        "texto": "2026-00100 ANDRES MORALES CONTRA CLARA TORRES AUTO FIJA FECHA",
        "largo": False,
        "hits": 4,
    }
    un_hit = {
        "titulo": "ESTADO UN TOKEN",
        "texto": "2026-00100 ANDRES AUTO INADMITE",
        "largo": False,
        "hits": 1,
    }

    confirmados, posibles = revisar_rama.elegir_por_corto(
        [solo_nombre, un_hit], 4, "corto", proc=proc, devolver_posibles=True
    )

    assert confirmados == []
    assert posibles == [solo_nombre]
    assert revisar_rama.elegir_por_corto([solo_nombre], 1, "corto", proc=proc) == []


def test_entrada_antigua_sin_campos_se_muestra_en_gris_sin_verificar_despacho(monkeypatch):
    proc_antiguo = {
        "radicado": "13001400300120260010000",
        "nombre": "ANDRES MORALES CONTRA CLARA TORRES",
        "despacho": "JUZGADO 01 CIVIL MUNICIPAL DE CARTAGENA",
        "estado_consulta": "ok_sin_resultados",
        "historial_portal": [],
        "ultimas_publicaciones_visibles": [
            {
                "fecha": "2026-12-14",
                "archivo": "estado_antiguo.pdf",
                "vigente": True,
            },
            {
                "fecha": "2026-11-20",
                "archivo": "estado_verificado.pdf",
                "vigente": True,
                "fase": "corto",
                "despacho_confirmado": True,
                "radicado_completo": False,
                "verificado_en": "2026-12-16 08:30",
            },
        ],
    }

    resumen = ui_html._formatear_publicacion_ui(ui_html._resumen_rama_proceso(proc_antiguo))
    assert resumen["sinVerificarDespacho"] is False

    monkeypatch.setattr(gestion_radicados, "reconciliar_procesos_activos", lambda: None)
    monkeypatch.setattr(gestion_radicados, "cargar_db", lambda: {"procesos": [proc_antiguo]})
    monkeypatch.setattr(vigilancia_rama, "cargar_procesos", lambda: [proc_antiguo])
    monkeypatch.setattr(casos, "agenda", lambda dias=3650: [])
    monkeypatch.setattr(casos, "_terminos", lambda: [])
    monkeypatch.setattr(casos, "get_meta", lambda rad: {"prioridad": "media"})
    monkeypatch.setattr(terminos_rama, "alertas_terminos_radicado", lambda incluir_amarillo=True: [])
    monkeypatch.setattr(carpeta_probatoria, "resumen_carpeta_probatoria", lambda rad, crear=False: None)

    win = ui_html.HtmlAvatarWindow.__new__(ui_html.HtmlAvatarWindow)
    win._vig_timer = True
    win._cargar_novedades = lambda: {}
    win._sincronizar_aviso_vigilancia = lambda: None
    item_ui = win._lista_procesos()[0]

    assert item_ui["sinVerificarDespacho"] is False
    antigua, verificada = item_ui["publicacionesHistoricas"]
    assert antigua["sinVerificarDespacho"] is True
    assert antigua["tono"] == "gris"
    assert antigua["estadoEtiqueta"] == "sin verificar despacho"
    assert verificada["sinVerificarDespacho"] is False
    assert verificada["tono"] == "normal"

    html = Path(ui_html.__file__).with_name("gemma_ui.html").read_text(encoding="utf-8")
    assert "sin verificar despacho" in html
    assert "pub.sinVerificarDespacho" in html
    assert "p.sinVerificarDespacho" in html
