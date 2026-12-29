"""Suite permanente de pruebas del refactor limpio de estabilizacion en ~/GEMMA-OS.

100% aislada en tmp_path con datos sinteticos y mocks reales (cero red, cero escrituras
en radicados.json, runtime/, Casos/ ni archivos de produccion).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import cpnu_cache
import revisar_rama
import ui_html
import vigilancia_fondo
import vigilancia_rama

GEMMA_DIR = Path(__file__).resolve().parent.parent
RUNTIME_REAL = GEMMA_DIR / "runtime"

# Datos sinteticos (sin nombres propios, partes ni radicados reales)
COD_DESP = "990013103001"
RAD_1 = f"{COD_DESP}20250010100"
RAD_2 = f"{COD_DESP}20250010200"
DESP_NOMBRE = "Juzgado 001 Civil del Circuito de CiudadPrueba"
URL_INICIO = "https://portal.test/inicio"
URL_BUSQ = "https://portal.test/search?q="
PORTLET_ID = "PublicacionesEfectosProcesalesPortletV2"
HOY_ISO = "2026-04-15"

HTML_INICIO_OK = f"""
<html><body>
<div id="p_p_id_{PORTLET_ID}_">
  <select name="_{PORTLET_ID}_departamento">
    <option value="99">DEPARTAMENTO PRUEBA</option>
  </select>
  <select name="_{PORTLET_ID}_municipio">
    <option value="99001">CIUDADPRUEBA</option>
  </select>
  <select name="_{PORTLET_ID}_entidad">
    <option value="31">JUZGADO DE CIRCUITO</option>
  </select>
  <select name="_{PORTLET_ID}_especialidad">
    <option value="03">CIVIL</option>
  </select>
  <select name="_{PORTLET_ID}_despacho">
    <option value="{COD_DESP}">JUZGADO 001 CIVIL DEL CIRCUITO DE CIUDADPRUEBA</option>
  </select>
</div>
</body></html>
"""

HTML_LISTADO_DESPACHO = f"""
<html><body>
<div class="resultados">
  <article>
    <a href="https://portal.test/detalle/estado-2026-04-14">ESTADO 015 DEL 14 DE ABRIL DE 2026</a>
    <span>2026-04-14</span>
  </article>
</div>
</body></html>
"""

HTML_DETALLE_DESPACHO = """
<html><body>
  <a href="https://portal.test/docs/ESTADO_015_2026-04-14.pdf">ESTADO_015_2026-04-14.pdf</a>
</body></html>
"""


def _snapshot_runtime_real() -> dict[str, tuple[int, int]]:
    if not RUNTIME_REAL.exists():
        return {}
    snap: dict[str, tuple[int, int]] = {}
    for root, _dirs, files in os.walk(RUNTIME_REAL):
        for fn in files:
            p = Path(root) / fn
            try:
                st = p.stat()
                snap[str(p.relative_to(RUNTIME_REAL))] = (st.st_size, st.st_mtime_ns)
            except OSError:
                continue
    return snap


@pytest.fixture()
def entorno_aislado(tmp_path, monkeypatch):
    """Redirige todas las rutas de estado, cache, radicados y bitacora hacia tmp_path."""
    rt = tmp_path / "runtime"
    rt.mkdir(parents=True, exist_ok=True)
    rutas = {
        "base": tmp_path,
        "runtime": rt,
        "radicados": tmp_path / "radicados.json",
        "cache_url": rt / "cache_url_portal.json",
        "cache_estados": rt / "cache_estados_despacho.json",
        "estado_vigilancia": tmp_path / "estado_vigilancia.json",
        "bitacora": rt / "bitacora_ejecucion.jsonl",
        "cpnu_db": rt / "cpnu_cache.db",
        "checkpoints": rt / "checkpoints.json",
    }
    monkeypatch.setenv("GEMMA_RUNTIME_DIR", str(rt))
    monkeypatch.setenv("GEMMA_BITACORA_EJECUCION", str(rutas["bitacora"]))
    monkeypatch.setenv("RAMA_URL_TEST", URL_BUSQ)

    monkeypatch.setattr(revisar_rama, "RUTA_JSON", str(rutas["radicados"]))
    monkeypatch.setattr(revisar_rama, "RUTA_CACHE_URL_PORTAL", str(rutas["cache_url"]))
    monkeypatch.setattr(revisar_rama, "RUTA_CACHE_ESTADOS_DESPACHO", str(rutas["cache_estados"]))
    monkeypatch.setattr(vigilancia_rama, "RUTA_JSON", str(rutas["radicados"]))
    monkeypatch.setattr(vigilancia_rama, "RUTA_ESTADO", str(rutas["estado_vigilancia"]))
    try:
        import gestion_radicados

        for attr in ("RUTA_JSON", "RUTA_RADICADOS", "RUTA"):
            if hasattr(gestion_radicados, attr):
                monkeypatch.setattr(gestion_radicados, attr, str(rutas["radicados"]))
        monkeypatch.setattr(gestion_radicados, "radicados_activos", lambda ruta=None: {RAD_1, RAD_2})
    except Exception:
        pass
    if hasattr(vigilancia_fondo, "RUTA_ESTADO"):
        monkeypatch.setattr(vigilancia_fondo, "RUTA_ESTADO", str(rutas["estado_vigilancia"]))
    if hasattr(vigilancia_fondo, "RUTA_ESTADO_VIGILANCIA"):
        monkeypatch.setattr(vigilancia_fondo, "RUTA_ESTADO_VIGILANCIA", str(rutas["estado_vigilancia"]))
    if hasattr(vigilancia_fondo, "BASE"):
        monkeypatch.setattr(vigilancia_fondo, "BASE", str(tmp_path))
    if hasattr(vigilancia_rama, "RUTA_BITACORA"):
        monkeypatch.setattr(vigilancia_rama, "RUTA_BITACORA", str(rutas["bitacora"]))
    monkeypatch.setattr(ui_html, "BASE", str(tmp_path))

    try:
        import bitacora_ejecucion

        monkeypatch.setattr(bitacora_ejecucion, "RUTA_DEFECTO", str(rutas["bitacora"]))
        if hasattr(bitacora_ejecucion, "RUTA_BITACORA"):
            monkeypatch.setattr(bitacora_ejecucion, "RUTA_BITACORA", str(rutas["bitacora"]))
    except Exception:
        pass

    return rutas


def _proceso_sintetico(rad: str, nombre: str = "Exp Sintetico", **extra) -> dict:
    base = {
        "radicado": rad,
        "nombre": nombre,
        "despacho": DESP_NOMBRE,
        "activo": True,
        "ultima_verificacion": HOY_ISO,
        "ultima_fecha_confirmada": "2026-04-10",
        "historial_portal": [],
    }
    base.update(extra)
    return base


# ---------------------------------------------------------------------------
# 1) Aislamiento total
# ---------------------------------------------------------------------------
def test_aislamiento_total_no_escribe_en_runtime_real(entorno_aislado):
    antes = _snapshot_runtime_real()

    ok = revisar_rama._actualizar_cache_url_portal(
        cambios_urls={"https://portal.test/a.pdf": {"status": "ok", "ts": time.time()}},
        ruta=str(entorno_aislado["cache_url"]),
    )
    assert ok is True
    assert entorno_aislado["cache_url"].exists()

    vigilancia_rama._persistir_estado_vigilancia({"ultima_revision": "2026-04-15 10:00:00", "novedades_pendientes": []})
    assert entorno_aislado["estado_vigilancia"].exists()

    despues = _snapshot_runtime_real()
    assert antes == despues, "Se detectaron cambios inesperados en ~/GEMMA-OS/runtime/"


# ---------------------------------------------------------------------------
# 2a) Motor de pase unico (revisar_rama.py)
# ---------------------------------------------------------------------------
def _mock_pase_unico_base(monkeypatch, fake_obtener_bytes):
    monkeypatch.setattr(revisar_rama, "_crear_opener_portal", lambda: object())
    monkeypatch.setattr(revisar_rama, "_obtener_bytes_y_headers", fake_obtener_bytes)
    monkeypatch.setattr(
        revisar_rama,
        "resolver_filtros_inicio",
        lambda *a, **kw: {
            "soportado": True,
            "cods_despacho": [COD_DESP],
            "id_depto": "99",
            "id_muni": "99001",
            "id_esp": "03",
        },
    )


def test_pase_unico_dos_radicados_mismo_despacho_un_barrido_sin_webengine(entorno_aislado, monkeypatch):
    from datetime import date

    hoy_real = date.today().isoformat()
    procs = [
        _proceso_sintetico(RAD_1, "Exp Alfa", ultima_verificacion=hoy_real, ultima_fecha_confirmada=hoy_real),
        _proceso_sintetico(RAD_2, "Exp Beta", ultima_verificacion=hoy_real, ultima_fecha_confirmada=hoy_real),
    ]
    llamadas_webengine = []
    monkeypatch.setattr(
        revisar_rama,
        "_consultar_todos_webengine",
        lambda *a, **kw: llamadas_webengine.append(True),
    )

    urls_pedidas: list[str] = []

    def fake_obtener_bytes(opener, url, timeout=30, **kw):
        urls_pedidas.append(url)
        if "detalle/estado-actual" in url:
            return HTML_DETALLE_DESPACHO.encode("utf-8"), {"status": 200}
        if url.endswith(".pdf"):
            return b"%PDF-1.4\nfake", {"status": 200, "etag": '"v1"', "content_length": "12"}
        return HTML_INICIO_OK.encode("utf-8"), {"status": 200}

    _mock_pase_unico_base(monkeypatch, fake_obtener_bytes)
    monkeypatch.setattr(
        revisar_rama,
        "_parsear_tarjetas_inicio",
        lambda html, base_url="": [
            {
                "titulo": f"ESTADO 015 DEL {hoy_real}",
                "fecha": hoy_real,
                "detail_url": "https://portal.test/detalle/estado-actual",
            }
        ],
    )
    monkeypatch.setattr(
        revisar_rama,
        "_extraer_texto_pdf_bytes",
        lambda raw, *a, **kw: (
            f"ESTADO No. 015\n{DESP_NOMBRE}\nRadicado {RAD_1}\nRadicado {RAD_2}\n",
            {"paginas": 1, "ocr_aplicado": False},
        ),
    )

    resultados = revisar_rama.consultar_todos(
        procs,
        ruta_cache_url=str(entorno_aislado["cache_url"]),
        ruta_cache_estados=str(entorno_aislado["cache_estados"]),
    )

    assert llamadas_webengine == [], "No debe invocar QtWebEngine en ciclo ordinario"
    assert set(resultados.keys()) == {RAD_1, RAD_2}
    # 1 solo barrido HTTP por despacho (la URL de detalle y el PDF se piden una sola vez para ambos)
    detalles_pedidos = [u for u in urls_pedidas if "detalle/estado-actual" in u]
    pdfs_pedidos = [u for u in urls_pedidas if u.endswith(".pdf")]
    assert len(detalles_pedidos) == 1
    assert len(pdfs_pedidos) == 1
    assert resultados[RAD_1]["metricas_fases"]["despacho"]["consultas_despacho"] == 1


def test_error_presupuesto_agotado_no_marca_portal_caido(entorno_aislado, monkeypatch):
    procs = [_proceso_sintetico(RAD_1, "Exp Presupuesto")]

    def fake_obtener_bytes(opener, url, timeout=30, **kw):
        raise revisar_rama.ErrorPresupuestoAgotado(revisar_rama.MSG_PRESUPUESTO_AGOTADO)

    _mock_pase_unico_base(monkeypatch, fake_obtener_bytes)

    resultados = revisar_rama.consultar_todos(
        procs,
        ruta_cache_url=str(entorno_aislado["cache_url"]),
        ruta_cache_estados=str(entorno_aislado["cache_estados"]),
    )
    res = resultados[RAD_1]
    assert res["presupuesto_agotado"] is True
    assert res["portal_caido"] is False
    assert res["estado"] == "revision_parcial"


# ---------------------------------------------------------------------------
# 2b) Cache por URL thread-safe (revisar_rama.py)
# ---------------------------------------------------------------------------
def test_cache_url_concurrente_sin_lost_update(entorno_aislado):
    ruta = str(entorno_aislado["cache_url"])
    errores: list[Exception] = []

    def writer(prefijo: str):
        try:
            for i in range(25):
                ok = revisar_rama._actualizar_cache_url_portal(
                    cambios_urls={f"https://portal.test/{prefijo}/{i}.pdf": {"status": "ok", "ts": time.time()}},
                    cambios_hashes={f"{prefijo}_{i}": {"ok": True}},
                    ruta=ruta,
                )
                assert ok is True
        except Exception as exc:
            errores.append(exc)

    t1 = threading.Thread(target=writer, args=("hiloA",))
    t2 = threading.Thread(target=writer, args=("hiloB",))
    t1.start()
    t2.start()
    t1.join(timeout=30)
    t2.join(timeout=30)

    assert not errores
    cargado = revisar_rama._cargar_cache_url_portal(ruta=ruta, ruta_legacy=str(entorno_aislado["cache_estados"]))
    assert len(cargado["urls"]) == 50
    assert len(cargado["hashes"]) == 50


def test_cache_url_persiste_si_despacho_termina_truncado(entorno_aislado, monkeypatch):
    procs = [_proceso_sintetico(RAD_1, "Exp Truncado")]
    llamadas_pdf = {"n": 0}

    def fake_obtener_bytes(opener, url, timeout=30, **kw):
        if "detalle/uno" in url:
            return (
                b'<html><body>'
                b'<a href="https://portal.test/docs/ESTADO_001.pdf">ESTADO_001.pdf</a>'
                b'<a href="https://portal.test/docs/ESTADO_002.pdf">ESTADO_002.pdf</a>'
                b'</body></html>',
                {"status": 200},
            )
        if url.endswith("ESTADO_001.pdf"):
            llamadas_pdf["n"] += 1
            return b"%PDF-1.4\nprimero", {"status": 200, "etag": '"etag-1"'}
        if url.endswith("ESTADO_002.pdf"):
            llamadas_pdf["n"] += 1
            raise revisar_rama.ErrorPresupuestoAgotado(revisar_rama.MSG_PRESUPUESTO_AGOTADO)
        return HTML_INICIO_OK.encode("utf-8"), {"status": 200}

    _mock_pase_unico_base(monkeypatch, fake_obtener_bytes)
    monkeypatch.setattr(
        revisar_rama,
        "_parsear_tarjetas_inicio",
        lambda *a, **kw: [
            {"titulo": "ESTADO 001", "fecha": "2026-04-14", "detail_url": "https://portal.test/detalle/uno"}
        ],
    )
    monkeypatch.setattr(
        revisar_rama,
        "_extraer_texto_pdf_bytes",
        lambda *a, **kw: (f"ESTADO 001\n{DESP_NOMBRE}\n{RAD_1}", {"paginas": 1}),
    )

    rev = revisar_rama.revisar_estados_por_despacho(
        procs,
        hoy=HOY_ISO,
        url_inicio=URL_INICIO,
        ruta_cache_url=str(entorno_aislado["cache_url"]),
        ruta_cache=str(entorno_aislado["cache_estados"]),
    )
    assert rev["presupuesto_agotado"] is True
    assert rev["portal_caido"] is False
    cache_disk = revisar_rama._cargar_cache_url_portal(
        ruta=str(entorno_aislado["cache_url"]),
        ruta_legacy=str(entorno_aislado["cache_estados"]),
    )
    assert any("ESTADO_001.pdf" in u for u in cache_disk["urls"])


def test_cache_url_negativa_head_validadores_ttl_y_legacy(entorno_aislado, monkeypatch):
    ahora = 1_776_000_000.0

    # Negativa 404 y OCR > 10p
    acc_404, _ = revisar_rama._verificar_cache_url(
        "https://portal.test/noexiste.pdf", {"status": "404", "ts": ahora - 60}, ahora=ahora
    )
    acc_ocr, _ = revisar_rama._verificar_cache_url(
        "https://portal.test/grande.pdf", {"status": "ocr_omitido", "ts": ahora - 60}, ahora=ahora
    )
    assert acc_404 == "skip_negativo"
    assert acc_ocr == "skip_negativo"

    # Revalidacion HEAD con ETag y Content-Length
    head_resp = {"status": 200, "etag": '"v1"', "content_length": "100"}
    monkeypatch.setattr(revisar_rama, "_http_head_headers", lambda *a, **kw: head_resp)

    ent_etag = {"status": "ok", "ts": ahora - 86400, "etag": '"v1"'}
    assert revisar_rama._verificar_cache_url("https://portal.test/e.pdf", ent_etag, opener=object(), ahora=ahora)[0] == "hit"
    head_resp["etag"] = '"v2"'
    assert revisar_rama._verificar_cache_url("https://portal.test/e.pdf", ent_etag, opener=object(), ahora=ahora)[0] == "miss"

    head_resp.clear()
    head_resp.update({"status": 200, "content_length": "250"})
    ent_cl = {"status": "ok", "ts": ahora - 86400, "content_length": "250"}
    assert revisar_rama._verificar_cache_url("https://portal.test/c.pdf", ent_cl, opener=object(), ahora=ahora)[0] == "hit"
    head_resp["content_length"] = "251"
    assert revisar_rama._verificar_cache_url("https://portal.test/c.pdf", ent_cl, opener=object(), ahora=ahora)[0] == "miss"

    # TTL corto (<= 30 min) para recientes y detail_url sin validadores HTTP
    assert revisar_rama._ttl_url_sin_validador(tipo="detalle") <= 30 * 60
    assert revisar_rama._ttl_url_sin_validador(tipo="pdf", fecha_publicacion=HOY_ISO, hoy_iso=HOY_ISO) <= 30 * 60
    assert revisar_rama._ttl_url_sin_validador(tipo="pdf", fecha_publicacion="2026-03-01", hoy_iso=HOY_ISO) > 30 * 60

    # Compatibilidad con cache_estados_despacho.json legado
    entorno_aislado["cache_estados"].write_text(
        json.dumps({"entradas": {"sha_legado_1": {"nombre": "ESTADO_LEGADO.pdf", "filas": []}}}),
        encoding="utf-8",
    )
    cargado = revisar_rama._cargar_cache_url_portal(
        ruta=str(entorno_aislado["cache_url"]),
        ruta_legacy=str(entorno_aislado["cache_estados"]),
    )
    assert "sha_legado_1" in cargado["hashes"]


# ---------------------------------------------------------------------------
# 2c) Ventana 2C, prioridad 1C e idempotencia (revisar_rama.py)
# ---------------------------------------------------------------------------
def test_ventana_2c_ordinaria_vs_radicado_nuevo():
    p_ord = _proceso_sintetico(RAD_1, ultima_verificacion="2026-04-14", ultima_fecha_confirmada="2026-04-10")
    _d_ord, _h_ord, amp_ord, mot_ord = revisar_rama.calcular_ventana_revision(p_ord, hoy_iso=HOY_ISO)
    assert amp_ord is False
    assert mot_ord == "ventana_ordinaria"
    assert 5 <= revisar_rama.DIAS_HABILES_VENTANA_ORDINARIA <= 7

    p_nuevo = {
        "radicado": RAD_2,
        "nombre": "Exp Nuevo",
        "despacho": DESP_NOMBRE,
        "activo": True,
        "historial_portal": [],
    }
    d_n, h_n, amp_n, mot_n = revisar_rama.calcular_ventana_revision(p_nuevo, hoy_iso=HOY_ISO)
    assert amp_n is True
    assert mot_n == "radicado_nuevo"
    assert d_n < h_n


def test_prioridad_1c_estado_y_traslado_fecha_desc():
    docs = [
        ("https://portal.test/otro.docx", "ANEXO_MISC.docx"),
        ("https://portal.test/estado_old.pdf", "ESTADO_010_2026-04-08.pdf"),
        ("https://portal.test/auto.pdf", "AUTO_2026-04-14.pdf"),
        ("https://portal.test/traslado_new.pdf", "TRASLADO_004_2026-04-13.pdf"),
        ("https://portal.test/estado_new.pdf", "ESTADO_012_2026-04-14.pdf"),
    ]
    ordenados = [nom for _u, nom in revisar_rama._ordenar_docs_1c(docs)]
    assert ordenados[:3] == [
        "ESTADO_012_2026-04-14.pdf",
        "TRASLADO_004_2026-04-13.pdf",
        "ESTADO_010_2026-04-08.pdf",
    ]
    assert ordenados[-1] == "ANEXO_MISC.docx"


def test_parsear_fecha_es_cuatro_formatos_y_extraer_numero_despacho():
    assert revisar_rama.parsear_fecha_es("el día 14 de abril 2026") == "2026-04-14"
    assert revisar_rama.parsear_fecha_es("Publicación 14 de abril de 2026") == "2026-04-14"
    assert revisar_rama.parsear_fecha_es("ESTADO_Abril_14_2026.pdf") == "2026-04-14"
    assert revisar_rama.parsear_fecha_es("2026-04-14 aviso") == "2026-04-14"
    assert revisar_rama.parsear_fecha_es("14/04/2026") == "2026-04-14"

    assert revisar_rama.extraer_numero_despacho("Juzgado 004 Civil Municipal") == 4
    assert revisar_rama.extraer_numero_despacho("Juzgado Septimo Administrativo") == 7
    assert revisar_rama.extraer_numero_despacho("Juzgado Decimo Segundo Penal") == 12


def test_truncado_y_recuperacion_conserva_historial_y_clasifica_historicos():
    item_prev = {
        "fecha_iso": "2026-04-10",
        "titulo": "ESTADO 010",
        "enlace": "https://portal.test/docs/ESTADO_010.pdf",
    }
    proc = _proceso_sintetico(
        RAD_1,
        ultima_fecha_confirmada="2026-04-10",
        historial_portal=[item_prev],
    )
    # Simula recuperacion que solo devuelve un estado anterior ya conocido
    item_viejo = {
        "fecha_iso": "2026-04-05",
        "titulo": "ESTADO 005",
        "enlace": "https://portal.test/docs/ESTADO_005.pdf",
    }
    avances_nuevos, hallazgos_hist = revisar_rama._clasificar_avances_proceso(proc, [item_prev, item_viejo])
    assert avances_nuevos == []
    assert len(hallazgos_hist) == 2

    fusionado = revisar_rama._fusionar_historial_portal(proc["historial_portal"], [item_viejo])
    enlaces = {x["enlace"] for x in fusionado}
    assert item_prev["enlace"] in enlaces
    assert item_viejo["enlace"] in enlaces


# ---------------------------------------------------------------------------
# 2d) CPNU (cpnu_cache.py)
# ---------------------------------------------------------------------------
def test_cpnu_proceso_privado_sin_404(entorno_aislado):
    urls = []

    def fake_pedir(url, timeout=30):
        urls.append(url)
        if "Consulta/NumeroRadicacion" in url:
            return {
                "procesos": [
                    {
                        "idProceso": 123456,
                        "esPrivado": True,
                        "sujetosProcesales": "PROCESO PRIVADO",
                    }
                ]
            }
        raise AssertionError(f"No debe consultar actuaciones de proceso privado: {url}")

    res = cpnu_cache.consultar_cpnu_incremental(
        RAD_1,
        fetcher_json=fake_pedir,
        ruta_db=str(entorno_aislado["cpnu_db"]),
        ruta_checkpoints=str(entorno_aislado["checkpoints"]),
    )
    assert res["ok"] is True
    assert res["proceso_privado"] is True
    assert res["estado"] == "proceso_privado"
    assert len(urls) == 1


def test_cpnu_revalidacion_unica_id_proceso_en_publicos(entorno_aislado):
    llamadas = {"rad": 0, "act_old": 0, "act_new": 0}

    def fake_pedir(url, timeout=30):
        if "Consulta/NumeroRadicacion" in url:
            llamadas["rad"] += 1
            id_p = 111 if llamadas["rad"] == 1 else 222
            return {"procesos": [{"idProceso": id_p, "esPrivado": False, "fechaUltimaActuacion": "2026-04-14"}]}
        if "/Actuaciones/111" in url:
            llamadas["act_old"] += 1
            raise RuntimeError("HTTP 404 Not Found")
        if "/Actuaciones/222" in url:
            llamadas["act_new"] += 1
            return {
                "actuaciones": [
                    {
                        "idRegActuacion": 999,
                        "fechaActuacion": "2026-04-14T00:00:00",
                        "actuacion": "Auto sintetico",
                        "anotacion": "Nota sintetica",
                    }
                ],
                "paginacion": {"cantidadPaginas": 1},
            }
        raise AssertionError(url)

    res = cpnu_cache.consultar_cpnu_incremental(
        RAD_2,
        fetcher_json=fake_pedir,
        ruta_db=str(entorno_aislado["cpnu_db"]),
        ruta_checkpoints=str(entorno_aislado["checkpoints"]),
    )
    assert res["ok"] is True
    assert llamadas["rad"] == 2
    assert llamadas["act_old"] == 1
    assert llamadas["act_new"] == 1
    assert len(res["nuevas"]) == 1


# ---------------------------------------------------------------------------
# 2e) Fuente unica 1C, ciclo sin bloqueos y fallos (vigilancia_rama / fondo)
# ---------------------------------------------------------------------------
def test_novedad_nueva_en_fuente_unica_y_limpieza_con_marcar_vista(entorno_aislado):
    proc = _proceso_sintetico(
        RAD_1,
        "Exp Novedad",
        avances_nuevos=[
            {
                "titulo": "ESTADO 020",
                "fecha_iso": "2026-04-14",
                "fecha_publicacion": "2026-04-14",
                "es_historico": False,
                "tiene_providencia_suelta": True,
            }
        ],
    )
    hallazgos = vigilancia_rama._extraer_avances_nuevos_ciclo([proc], {}, hoy_iso=HOY_ISO)
    assert len(hallazgos) == 1

    vigilancia_rama._persistir_estado_vigilancia(
        {
            "ultima_revision": "2026-04-15 10:00:00",
            "hallazgos_nuevos": hallazgos,
            "novedades_pendientes": hallazgos,
            "novedades_pendientes_count": len(hallazgos),
        }
    )
    leidas = vigilancia_rama.obtener_novedades_pendientes(str(entorno_aislado["estado_vigilancia"]))
    assert len(leidas) == 1

    quitadas = vigilancia_rama.marcar_novedad_vista(RAD_1, ruta_estado=str(entorno_aislado["estado_vigilancia"]))
    assert quitadas == 1
    assert vigilancia_rama.obtener_novedades_pendientes(str(entorno_aislado["estado_vigilancia"])) == []


def test_hallazgo_historico_no_genera_novedad_ni_dispara_playwright(entorno_aislado, monkeypatch):
    proc_hist = _proceso_sintetico(
        RAD_1,
        "Exp Historico",
        avances_nuevos=[],
        hallazgos_historicos=[{"titulo": "ESTADO VIEJO", "fecha_iso": "2026-03-01", "es_historico": True}],
        estado_consulta="ok_con_resultados",
    )
    item_viejo = {"radicado": RAD_1, "fecha": "2026-03-01", "fecha_publicacion": "2026-03-01", "fuente": "Publicaciones"}
    assert vigilancia_rama.es_avance_reciente_descargable(item_viejo, hoy=HOY_ISO) is False

    scripts_llamados = []
    monkeypatch.setattr(vigilancia_rama, "cargar_procesos", lambda: [proc_hist])
    monkeypatch.setattr(vigilancia_rama, "_consultar_cpnu_procesos", lambda *a, **kw: {"ok": True, "por_radicado": {}})
    monkeypatch.setattr(vigilancia_rama, "_recopilar_alertas_terminos", lambda *a, **kw: (True, [], []))
    monkeypatch.setattr(
        vigilancia_rama,
        "exportar_excel_publicaciones",
        lambda *a, **kw: ("", 0, 0, {"errores_portal": 0}),
    )
    monkeypatch.setattr(
        vigilancia_rama,
        "_ejecutar_script",
        lambda script, *a, **kw: scripts_llamados.append(script) or (True, "{}"),
    )

    vigilancia_rama._ciclo_vigilancia_bloqueado(notificar=False)
    assert "descargar_rama.py" not in scripts_llamados
    assert vigilancia_rama.obtener_novedades_pendientes(str(entorno_aislado["estado_vigilancia"])) == []


def test_ausencia_sleep_120_y_novedades_ui_json():
    src_vr = (GEMMA_DIR / "vigilancia_rama.py").read_text(encoding="utf-8")
    src_ui = (GEMMA_DIR / "ui_html.py").read_text(encoding="utf-8")
    lineas_codigo_vr = [
        ln for ln in src_vr.splitlines()
        if not ln.lstrip().startswith("#")
    ]
    assert not any("sleep(120)" in ln for ln in lineas_codigo_vr)
    assert "ESPERAS_REINTENTO_CICLO_S" not in src_vr
    assert "novedades_ui.json" not in src_ui
    assert "novedades_ui.json" not in src_vr


def test_fallos_consecutivos_presupuesto_agotado_vs_error_real(entorno_aislado, monkeypatch):
    monkeypatch.setattr(vigilancia_fondo.vr, "cargar_procesos", lambda: [_proceso_sintetico(RAD_1)])
    monkeypatch.setattr(vigilancia_fondo.vr, "_notificar_escritorio", lambda *a, **kw: None)
    monkeypatch.setattr(vigilancia_fondo.vr, "notificar_alertas_terminos_con_cooldown", lambda *a, **kw: None)
    monkeypatch.setattr(vigilancia_fondo, "evaluar_atraso_vigilancia", lambda *a, **kw: {"atrasada": False, "horas_atraso": 0, "mensaje": ""})
    monkeypatch.setattr(vigilancia_fondo, "_notificar_atraso", lambda *a, **kw: None)
    captured = []
    monkeypatch.setattr(
        vigilancia_fondo,
        "_emitir",
        lambda msg: captured.append(json.loads(msg[len("__VIGILANCIA__"):])) if str(msg).startswith("__VIGILANCIA__") else None,
    )
    # 1) presupuesto_agotado NO suma a fallos_consecutivos_fondo
    monkeypatch.setattr(
        vigilancia_fondo.vr,
        "ciclo_vigilancia",
        lambda **kw: {
            "revisar_ok": False,
            "motivo_ciclo": "presupuesto_agotado",
            "presupuesto_agotado": True,
            "errores_portal": 0,
            "no_confirmadas": 0,
            "cpnu_ok": True,
            "ultima_revision": "2026-04-15 10:00:00",
            "hallazgos_nuevos": [],
            "novedades_pendientes": [],
        },
    )
    vigilancia_fondo.main()
    assert captured[-1]["fallos_consecutivos_fondo"] == 0

    # 2) Error real del portal SI suma
    monkeypatch.setattr(
        vigilancia_fondo.vr,
        "ciclo_vigilancia",
        lambda **kw: {
            "revisar_ok": False,
            "motivo_ciclo": "error_portal",
            "presupuesto_agotado": False,
            "errores_portal": 1,
            "no_confirmadas": 1,
            "cpnu_ok": True,
            "ultima_revision": "2026-04-15 10:05:00",
            "hallazgos_nuevos": [],
            "novedades_pendientes": [],
        },
    )
    vigilancia_fondo.main()
    assert captured[-1]["fallos_consecutivos_fondo"] == 1


# ---------------------------------------------------------------------------
# 2f) Coherencia 4/4 en UI (ui_html.py y gemma_ui.html)
# ---------------------------------------------------------------------------
def test_ui_coherencia_4_de_4_privado_autoscroll_y_js_valido(entorno_aislado, monkeypatch):
    html_path = GEMMA_DIR / "gemma_ui.html"
    html = html_path.read_text(encoding="utf-8")

    # Render proceso_privado y guarda de autoscroll intactos
    assert "estadoActuacion === 'proceso_privado'" in html
    assert "chatFeed.children.length === 0" in html
    assert "workspaceContainer.scrollTop = 0" in html
    assert "parcial(es)" in html
    assert "novedades_pendientes" in html
    assert "Últimas revisiones" in html
    assert "Actividad reciente" in html

    # Coherencia backend: 1 novedad pendiente -> baja a 0 al marcar vista
    est_item = {
        "clave": f"{RAD_1}|publicaciones|2026-04-14|estado 020",
        "radicado": RAD_1,
        "nombre": "Exp UI",
        "titulo": "ESTADO 020",
        "fecha": "2026-04-14",
        "fuente": "Publicaciones",
    }
    entorno_aislado["estado_vigilancia"].write_text(
        json.dumps({"novedades_pendientes": [est_item], "novedades_pendientes_count": 1}),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        vigilancia_rama,
        "RUTA_ESTADO",
        str(entorno_aislado["estado_vigilancia"]),
    )
    monkeypatch.setattr(
        ui_html,
        "cargar_novedades_pendientes_ui",
        lambda ruta_estado=None: vigilancia_rama.obtener_novedades_pendientes(str(entorno_aislado["estado_vigilancia"])),
    )

    assert len(ui_html.cargar_novedades_pendientes_ui()) == 1

    class _FakeWin:
        def __init__(self):
            self._js = MagicMock()
            self._lista_procesos = lambda: []
            self._resumen = MagicMock()

    win = _FakeWin()
    assert ui_html.HtmlAvatarWindow._marcar_novedad_vista(win, RAD_1) == 1
    assert len(ui_html.cargar_novedades_pendientes_ui()) == 0

    # Verificar sintaxis de todos los bloques <script> con node --check
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node no esta disponible en PATH para validar gemma_ui.html")
    scripts = re.findall(r"<script(?:\s[^>]*)?>([\s\S]*?)</script>", html, flags=re.I)
    assert scripts, "No se encontraron bloques <script> en gemma_ui.html"
    for idx, code in enumerate(scripts):
        if not code.strip():
            continue
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(code)
            tmp_js = tf.name
        try:
            proc = subprocess.run(
                [node_bin, "--check", tmp_js],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=30,
            )
            assert proc.returncode == 0, f"Error de sintaxis JS en bloque #{idx}: {proc.stderr}"
        finally:
            try:
                os.unlink(tmp_js)
            except OSError:
                pass


def test_ui_formato_resumen_completos_y_parciales():
    html = (GEMMA_DIR / "gemma_ui.html").read_text(encoding="utf-8")
    assert "rv.completos != null ? rv.completos : rv.verificados" in html
    assert "parcN > 0 ? ' completos' : ' verificados'" in html
    assert "parcN + ' parcial(es)'" in html


def test_proceso_privado_sin_actuaciones_ni_publicaciones_no_duplica_nota():
    nota = "Proceso privado en CPNU (actuaciones restringidas; vigilancia vía Publicaciones Procesales)"
    proc = _proceso_sintetico(
        RAD_1,
        "Exp Privado Sintetico",
        proceso_privado_cpnu=True,
        cpnu_nota=nota,
        historial_portal=[],
    )
    res = ui_html._resumen_rama_proceso(proc)
    assert res["estadoActuacion"] == "proceso_privado"
    assert res["etiquetaEstado"] == "Proceso privado en CPNU"
    assert res["actuacion"] == "No hay actuaciones registradas"
    assert res["cpnuNota"] == nota
    assert nota not in res["actuacion"]
    html = (GEMMA_DIR / "gemma_ui.html").read_text(encoding="utf-8")
    assert "p.cpnuNota || 'Proceso privado en CPNU" in html
