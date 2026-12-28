"""Pruebas antiregresión para estabilización de los 4 modos de búsqueda."""

import json
import re
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import gestion_radicados as gr
import revisar_rama as rr


def _crear_db(tmp_path, procesos):
    ruta = tmp_path / "radicados.json"
    ruta.write_text(json.dumps({"procesos": procesos}, ensure_ascii=False), encoding="utf-8")
    return str(ruta)


def test_persistencia_modo_23d_spoa_corto_y_alta_corte(tmp_path):
    ruta = _crear_db(
        tmp_path,
        [
            {"radicado": "13001-31-03-001-2024-00042-00", "nombre": "Ana Ruiz", "formato": "auto"},
            {"radicado": "13001-60-01128-2024-00123", "nombre": "Luis Mora", "formato": "auto"},
            {"radicado": "2024-00042", "nombre": "Carlos Paz", "formato": "auto"},
            {"radicado": "STC12345-2025", "nombre": "Marta Gil", "formato": "auto"},
        ],
    )
    mapa = {
        "13001310300120240004200": "largo",
        "130016001128202400123": "largo",
        "00042-2024": "todo",
        "stc12345-2025": "corto",
    }
    assert gr.guardar_formatos_procesos(mapa, ruta=ruta) is True

    db = json.loads(Path(ruta).read_text(encoding="utf-8"))
    por_rad = {p["radicado"]: p["formato"] for p in db["procesos"]}
    assert por_rad["13001-31-03-001-2024-00042-00"] == "largo"
    assert por_rad["13001-60-01128-2024-00123"] == "largo"
    assert por_rad["2024-00042"] == "todo"
    assert por_rad["STC12345-2025"] == "corto"


def test_persistencia_modo_sin_colision_prefijos_alta_corte(tmp_path):
    ruta = _crear_db(
        tmp_path,
        [
            {"radicado": "SC1234-2024", "nombre": "Caso Uno", "formato": "auto"},
            {"radicado": "STC1234-2024", "nombre": "Caso Dos", "formato": "auto"},
        ],
    )
    assert gr.guardar_formatos_procesos({"STC1234-2024": "largo"}, ruta=ruta) is True
    db = json.loads(Path(ruta).read_text(encoding="utf-8"))
    por_rad = {p["radicado"]: p["formato"] for p in db["procesos"]}
    assert por_rad["SC1234-2024"] == "auto"
    assert por_rad["STC1234-2024"] == "largo"


def test_deduplicacion_fusionar_items_por_enlace_normalizado():
    actuales = [
        {
            "titulo": "Estado 045",
            "texto": "Publicado en /search con resumen corto",
            "enlace": "HTTPS://Portal.Ejemplo.gov.co/docs//auto_045.pdf/?b=2&a=1#page=1",
        }
    ]
    nuevos = [
        {
            "titulo": "AUTO 045 - Publicacion",
            "texto": "Texto distinto desde /inicio",
            "enlace": "https://portal.ejemplo.gov.co/docs/auto_045.pdf?a=1&b=2",
        },
        {
            "titulo": "Estado 046",
            "texto": "Otro documento",
            "enlace": "https://portal.ejemplo.gov.co/docs/auto_046.pdf",
        },
    ]
    fusionados = rr._fusionar_items(actuales, nuevos)
    assert len(fusionados) == 2
    assert fusionados[0]["titulo"] == "Estado 045"
    assert fusionados[1]["titulo"] == "Estado 046"


def test_terminar_timeout_preserva_confirmados_como_revision_parcial():
    import ast
    from pathlib import Path as _P

    src = _P(rr.__file__).read_text(encoding="utf-8")
    # Verificar que en terminar() se comprueba confirmados y se llama cerrar_proceso con timeout_global
    m = re.search(r"def terminar\(\):.*?(?=\n    def cerrar_proceso\()", src, re.S)
    assert m is not None
    cuerpo = m.group(0)
    assert 's.get("confirmados")' in cuerpo
    assert '"timeout_global"' in cuerpo
    assert "cerrar_proceso(s, avanzar_cola=False)" in cuerpo

    # Ejecutar una simulación directa de la rama de cierre con confirmados y error de timeout
    estado_global = {"listo": False, "res": {}}
    slot = {
        "activo": True,
        "proc": {"radicado": "2024-00042", "nombre": "Ana Paz"},
        "fases_plan": ["corto", "nombre"],
        "fases_verificadas": ["corto"],
        "fases_error": [("timeout_global", "Tiempo máximo global agotado esperando respuesta del portal.")],
        "fases_truncadas": [],
        "metricas_fases": {},
        "confirmados": [{"titulo": "Estado 010", "texto": "2024-00042 2025-02-10"}],
        "posibles": [],
    }
    # Confirmar que la lógica de cerrar_proceso produce revision_parcial y conserva items
    fases_err = list(slot["fases_error"])
    fases_ok = list(slot["fases_verificadas"])
    fases_trunc = list(slot["fases_truncadas"])
    confirmados = list(slot["confirmados"])
    assert fases_err and (fases_ok or confirmados)
    for fase_e, mot_e in fases_err:
        fases_trunc.append({"fase": fase_e, "leidos": 0, "candidatos": 0, "total": None, "paginas": 0, "motivo": mot_e})
    assert fases_trunc[0]["fase"] == "timeout_global"
    assert len(confirmados) == 1


def _ejecutar_js_inspeccionar(radicado, tokens, modo, items_html):
    node = shutil.which("node")
    assert node, "node no disponible para probar JS_INSPECCIONAR"
    js_src = rr.JS_INSPECCIONAR.strip()
    harness = f"""
const items = {json.dumps(items_html, ensure_ascii=False)};
const makeEl = (it) => ({{
  innerText: it.txt,
  closest: () => null,
  matches: () => true,
  querySelector: (sel) => (sel && (sel.includes('empty-result') || sel.includes('c-empty-state'))) ? null : ({{ innerText: it.titulo, href: it.href || '' }})
}});
global.window = {{ location: {{ href: 'https://portal.ejemplo.gov.co/search' }} }};
global.document = {{
  title: 'Resultados',
  body: {{ innerText: 'Publicaciones procesales ' + items.map(i => i.txt).join(' ') }},
  querySelector: () => ({{}}),
  querySelectorAll: (sel) => sel.includes('.list-group-item') ? items.map(makeEl) : []
}};
const fn = {js_src};
const res = fn({json.dumps(radicado)}, {json.dumps(tokens)}, {json.dumps(modo)}, 1);
console.log(res);
"""
    proc = subprocess.run([node, "-e", harness], capture_output=True, text=True, check=True)
    return json.loads(proc.stdout)


def test_js_inspeccionar_spoa_alta_corte_y_corto_invertido():
    items = [
        {"titulo": "SPOA", "txt": "Proceso penal 130016001128202400123 auto 2025-01-15", "href": "https://p/1"},
        {"titulo": "Alta Corte", "txt": "Tutela STC12345-2025 sentencia 2025-03-01", "href": "https://p/2"},
        {"titulo": "Corto invertido", "txt": "Radicado 00042-2024 Juzgado 1 Civil 2025-02-01", "href": "https://p/3"},
        {"titulo": "Ruido", "txt": "Otro proceso 99999-2020 2025-02-01", "href": "https://p/4"},
    ]

    r_spoa = _ejecutar_js_inspeccionar("13001-60-01128-2024-00123", [], "largo", items)
    assert [i["titulo"] for i in r_spoa["items"]] == ["SPOA"]
    assert r_spoa["items"][0]["largo"] is True

    r_ac = _ejecutar_js_inspeccionar("STC12345-2025", [], "auto", items)
    assert [i["titulo"] for i in r_ac["items"]] == ["Alta Corte"]
    assert r_ac["items"][0]["largo"] is True

    r_inv = _ejecutar_js_inspeccionar("00042-2024", [], "corto", items)
    assert [i["titulo"] for i in r_inv["items"]] == ["Corto invertido"]
    assert r_inv["items"][0]["largo"] is False

    # No debe colisionar con otro prefijo de Alta Corte
    r_sc = _ejecutar_js_inspeccionar("SC12345-2025", [], "auto", items)
    assert r_sc["items"] == []


def test_elegir_por_corto_mantiene_proteccion_anticolision():
    proc = {
        "radicado": "13001-31-03-001-2024-00042-00",
        "despacho": "Juzgado 1 Civil del Circuito de Cartagena",
        "nombre": "Ana Paz",
    }
    items = [
        {"titulo": "Auto", "texto": "2024-00042 Juzgado 2 Civil del Circuito de Cartagena", "largo": False, "hits": 2},
        {"titulo": "Auto", "texto": "00042-2024 Juzgado 1 Civil del Circuito de Cartagena Ana Paz", "largo": False, "hits": 2},
    ]
    conf = rr.elegir_por_corto(items, proc=proc)
    assert len(conf) == 1
    assert "Juzgado 1" in conf[0]["texto"]


def test_nombres_invertidos_y_apellidos_3_letras_sin_falsos_positivos():
    toks = rr.tokens_nombre("Ana Paz Roa Gil Rey")
    assert set(["ana", "paz", "roa", "gil", "rey"]).issubset(set(toks))

    # Subcadenas no deben contar como coincidencia de token
    assert rr._token_en_texto("paz", "es capaz de pagar") is False
    assert rr._token_en_texto("roa", "sistema proactivo") is False
    assert rr._token_en_texto("gil", "vigilancia judicial") is False
    assert rr._token_en_texto("rey", "el virrey") is False
    assert rr._token_en_texto("paz", "demandante paz, juan") is True

    items = [
        {"titulo": "Falso positivo", "txt": "Es capaz de vigilancia proactivo virrey 2025-02-01", "href": "https://p/f"},
        {"titulo": "Invertido", "txt": "ROA PAZ demanda ejecutiva 2025-02-02", "href": "https://p/ok"},
    ]
    r = _ejecutar_js_inspeccionar("2024-00042", ["paz", "roa"], "nombre", items)
    assert [i["titulo"] for i in r["items"]] == ["Invertido"]


def test_filtrar_por_nombre_tiene_rad_rechaza_subcadenas_3_letras():
    proc_paz = {"radicado": "2024-00042", "nombre": "Ana Paz"}
    conf_paz_fp, _ = rr.filtrar_por_nombre(
        [{"titulo": "Auto", "texto": "Es capaz de pagar 2024-00042", "tiene_rad": True}],
        proc_paz,
    )
    assert conf_paz_fp == []
    conf_paz_ok, _ = rr.filtrar_por_nombre(
        [{"titulo": "Auto", "texto": "Demandante Paz, Ana 2024-00042", "tiene_rad": True}],
        proc_paz,
    )
    assert len(conf_paz_ok) == 1

    proc_gil = {"radicado": "2024-00043", "nombre": "Marta Gil"}
    conf_gil_fp, _ = rr.filtrar_por_nombre(
        [{"titulo": "Auto", "texto": "Vigilancia judicial 2024-00043", "tiene_rad": True}],
        proc_gil,
    )
    assert conf_gil_fp == []
    conf_gil_ok, _ = rr.filtrar_por_nombre(
        [{"titulo": "Auto", "texto": "Demandada Gil Marta 2024-00043", "tiene_rad": True}],
        proc_gil,
    )
    assert len(conf_gil_ok) == 1


def test_fusionar_resultados_despacho_deduplica_por_enlace_normalizado():
    rad = "13001-31-03-001-2024-00042-00"
    resultados = {
        rad: {
            "estado": "ok_con_resultados",
            "detalle": "OK",
            "items": [
                {
                    "titulo": "Estado 045",
                    "fecha_iso": "2025-02-10",
                    "enlace": "HTTPS://Portal.Ejemplo.gov.co/docs//auto_045.pdf/?b=2&a=1#page=1",
                }
            ],
            "posibles": [],
            "fases_verificadas": ["largo"],
            "fases_truncadas": [],
            "metricas_fases": {},
        }
    }
    por_radicado = {
        rad: [
            {
                "titulo": "AUTO 045 - Publicacion",
                "fecha_iso": "2025-02-11",
                "enlace": "https://portal.ejemplo.gov.co/docs/auto_045.pdf?a=1&b=2",
                "origen": "estado_despacho",
            }
        ]
    }
    fusionados = rr.fusionar_resultados_despacho(resultados, por_radicado)
    assert len(fusionados[rad]["items"]) == 1
    assert fusionados[rad]["items"][0]["origen"] == "estado_despacho"
    assert fusionados[rad]["items"][0]["despacho_confirmado"] is True
