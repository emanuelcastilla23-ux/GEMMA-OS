"""Suite aislada y multiplataforma para el Mapa Procesal en ~/GEMMA-OS.

100% con tmp_path y monkeypatch, datos sintéticos, cero escrituras en runtime/
o Casos/ reales, cero /tmp, cero fcntl, encoding="utf-8" explícito.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import casos
import cpnu_cache
import gestion_radicados
import mapa_procesal
import plataforma
import terminos_rama
import vigilancia_rama

GEMMA_DIR = Path(__file__).resolve().parent.parent
RUNTIME_REAL = GEMMA_DIR / "runtime"

# Datos 100% sintéticos (sin nombres propios, partes ni radicados reales)
RAD_1 = "99001310300120250090100"
RAD_2 = "99001310300120250090200"
DESP_SINT = "Juzgado 001 Civil de Circuito Prueba"
NOTA_PRIVADO = "Proceso privado en CPNU (actuaciones restringidas; vigilancia vía Publicaciones Procesales)"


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
def entorno_mp(tmp_path, monkeypatch):
    """Aísla por completo rutas de casos, runtime, radicados, términos y vigilancia."""
    casos_dir = tmp_path / "Casos"
    rt_dir = tmp_path / "runtime"
    casos_dir.mkdir(parents=True, exist_ok=True)
    rt_dir.mkdir(parents=True, exist_ok=True)

    rutas = {
        "base": tmp_path,
        "casos": casos_dir,
        "runtime": rt_dir,
        "radicados": tmp_path / "radicados.json",
        "cache_url": rt_dir / "cache_url_portal.json",
        "estado_vigilancia": tmp_path / "estado_vigilancia.json",
        "lock_vigilancia": tmp_path / ".vigilancia.lock",
        "bitacora": rt_dir / "bitacora_ejecucion.jsonl",
        "terminos": tmp_path / "terminos.json",
        "cpnu_db": rt_dir / "cpnu_cache.db",
    }

    monkeypatch.setenv("GEMMA_RUNTIME_DIR", str(rt_dir))
    monkeypatch.setenv("GEMMA_BITACORA_EJECUCION", str(rutas["bitacora"]))

    monkeypatch.setattr(casos, "CARPETA_CASOS", str(casos_dir))
    monkeypatch.setattr(gestion_radicados, "RUTA_JSON", str(rutas["radicados"]))
    monkeypatch.setattr(vigilancia_rama, "RUTA_JSON", str(rutas["radicados"]))
    monkeypatch.setattr(vigilancia_rama, "RUTA_ESTADO", str(rutas["estado_vigilancia"]))
    monkeypatch.setattr(vigilancia_rama, "RUTA_LOCK", str(rutas["lock_vigilancia"]))
    monkeypatch.setattr(terminos_rama, "RUTA_JSON", str(rutas["terminos"]))
    monkeypatch.setattr(terminos_rama, "RUTA_TERMINOS", str(rutas["terminos"]))
    monkeypatch.setattr(cpnu_cache, "RUTA_CPNU_DB", str(rutas["cpnu_db"]))

    try:
        import bitacora_ejecucion

        monkeypatch.setattr(bitacora_ejecucion, "RUTA_DEFECTO", str(rutas["bitacora"]))
        if hasattr(bitacora_ejecucion, "RUTA_BITACORA"):
            monkeypatch.setattr(bitacora_ejecucion, "RUTA_BITACORA", str(rutas["bitacora"]))
    except Exception:
        pass

    return rutas


def _escribir_json(ruta: Path, payload: dict) -> None:
    ruta.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def _crear_pdf_falso(carpeta: Path, nombre: str, subcarpeta: str = "") -> Path:
    destino = carpeta / subcarpeta if subcarpeta else carpeta
    destino.mkdir(parents=True, exist_ok=True)
    pdf = destino / nombre
    pdf.write_bytes(b"%PDF-1.4\n% sintetico\n")
    return pdf


def _configurar_cpnu_mock(monkeypatch, estado=None, actuaciones=None, adjuntos=None):
    monkeypatch.setattr(cpnu_cache, "obtener_estado_proceso_cache", lambda rad: estado)
    monkeypatch.setattr(cpnu_cache, "obtener_actuaciones_cache", lambda rad: list(actuaciones or []))
    monkeypatch.setattr(cpnu_cache, "obtener_adjuntos_actuacion_cache", lambda rad: list(adjuntos or []))


# ---------------------------------------------------------------------------
# 1) Auto-ingesta y clasificación oficial
# ---------------------------------------------------------------------------
def test_auto_ingesta_clasificacion_terminos_privado_y_pdfs(entorno_mp, monkeypatch):
    antes = _snapshot_runtime_real()
    carpeta_rad = entorno_mp["casos"] / RAD_1
    pdf_adj = _crear_pdf_falso(carpeta_rad, "auto_admisorio_20260410.pdf", "Providencias")
    pdf_pub = _crear_pdf_falso(carpeta_rad, "estado_015_20260414.pdf", "Providencias")

    hoy = date.today()
    vence_str = (hoy + timedelta(days=2)).isoformat()

    _escribir_json(
        entorno_mp["radicados"],
        {
            "procesos": [
                {
                    "radicado": RAD_1,
                    "nombre": "Expediente Sintético Uno",
                    "despacho": DESP_SINT,
                    "tipo_proceso": "Civil",
                    "proceso_privado_cpnu": True,
                    "cpnu_nota": NOTA_PRIVADO,
                    "historial_portal": [
                        {
                            "fecha_iso": "2026-04-14",
                            "titulo": "ESTADO 015 DEL 14 DE ABRIL",
                            "detalle": "Publicación ordinaria de estado",
                            "origen": "Publicaciones",
                        },
                        {
                            "fecha_iso": "2026-04-12",
                            "titulo": "Fijación en lista 004",
                            "detalle": "Se corre traslado de recurso de reposición",
                            "origen": "Publicaciones",
                        },
                    ],
                }
            ]
        },
    )

    _configurar_cpnu_mock(
        monkeypatch,
        estado={"despacho": DESP_SINT, "ultima_consulta_ts": 1_776_000_000},
        actuaciones=[
            {
                "clave_actuacion": "ACT-001",
                "fecha_actuacion": "2026-04-10",
                "actuacion": "Auto admisorio sintético",
                "anotacion": "Notificación electrónica de prueba",
                "con_documentos": True,
            }
        ],
        adjuntos=[
            {
                "clave_actuacion": "ACT-001",
                "nombre": pdf_adj.name,
                "ruta_local": str(pdf_adj),
            }
        ],
    )

    _escribir_json(
        entorno_mp["terminos"],
        {
            "terminos": [
                {
                    "id": "T-1",
                    "radicado": RAD_1,
                    "concepto": "Recurso de reposición",
                    "fecha_notificacion": "2026-04-12",
                    "fecha_vencimiento": vence_str,
                    "dias_habiles": 3,
                    "estado": "activo",
                }
            ]
        },
    )

    monkeypatch.setattr(
        vigilancia_rama,
        "_recopilar_publicaciones_proceso",
        lambda proc: list(proc.get("historial_portal") or []),
    )

    mapa = mapa_procesal.cargar_mapa_procesal(RAD_1)

    assert mapa["ok"] is True
    assert mapa["radicado"] == RAD_1
    assert mapa["proceso"]["proceso_privado_cpnu"] is True
    assert mapa["proceso"]["cpnu_nota"] == NOTA_PRIVADO
    assert mapa["resumen"]["proceso_privado_cpnu"] is True
    assert mapa["resumen"]["cpnu_nota"] == NOTA_PRIVADO

    tipos = {n["tipo"] for n in mapa["nodos"]}
    assert {"actuacion", "estado", "traslado"}.issubset(tipos)
    assert mapa["resumen"]["actuaciones"] == 1
    assert mapa["resumen"]["estados"] == 1
    assert mapa["resumen"]["traslados"] == 1

    # PDF asociado a actuación CPNU y PDF asociado a estado
    nodo_act = next(n for n in mapa["nodos"] if n["tipo"] == "actuacion")
    assert any(d["ruta"] == str(pdf_adj.resolve()) for d in nodo_act["documentos"])
    nodo_est = next(n for n in mapa["nodos"] if n["tipo"] == "estado")
    assert any(d["ruta"] == str(pdf_pub.resolve()) for d in nodo_est["documentos"])

    # Término enriquecido con semáforo y vinculado al traslado por fecha
    assert len(mapa["terminos"]) == 1
    assert mapa["terminos"][0].get("semaforo") in ("vencido", "rojo", "amarillo", "verde")
    assert mapa["resumen"]["semaforo"]["total"] == 1
    nodo_tras = next(n for n in mapa["nodos"] if n["tipo"] == "traslado")
    assert len(nodo_tras["terminos"]) == 1
    assert nodo_tras["terminos"][0]["semaforo"] == mapa["terminos"][0]["semaforo"]

    assert _snapshot_runtime_real() == antes


# ---------------------------------------------------------------------------
# 2) Persistencia local y aislamiento total del motor judicial
# ---------------------------------------------------------------------------
def test_guardar_mapa_procesal_atomico_y_aislado(entorno_mp):
    antes = _snapshot_runtime_real()

    payload_usuario = {
        "vista_preferida": "tablero",
        "notas_por_nodo": {"actuacion|2026-04-10|auto sintetico": "Revisar notificación en término"},
        "etiquetas_por_nodo": {"actuacion|2026-04-10|auto sintetico": ["Prioritario", "Prueba"]},
        "nodos_manuales": [
            {
                "id": "manual|1",
                "fecha_iso": "2026-04-15",
                "titulo": "Recordatorio interno",
                "detalle": "Verificar expediente digital",
                "nota": "Nota manual con tildes áéíóú",
                "etiquetas": ["Seguimiento"],
            }
        ],
        "enlaces": [{"origen": "manual|1", "destino": "actuacion|2026-04-10|auto sintetico", "etiqueta": "Deriva"}],
        "posiciones": {"manual|1": {"x": 120.5, "y": 240.25}},
    }

    res = mapa_procesal.guardar_mapa_procesal(RAD_1, payload_usuario)
    assert res["ok"] is True
    assert res["guardado_en"]
    assert res["error"] == ""

    ruta_mapa = entorno_mp["casos"] / RAD_1 / "mapa_procesal.json"
    assert ruta_mapa.is_file()
    guardado = json.loads(ruta_mapa.read_text(encoding="utf-8"))
    assert guardado["schema_version"] == mapa_procesal.SCHEMA_VERSION
    assert guardado["vista_preferida"] == "tablero"
    assert guardado["notas_por_nodo"]["actuacion|2026-04-10|auto sintetico"] == "Revisar notificación en término"
    assert guardado["nodos_manuales"][0]["nota"] == "Nota manual con tildes áéíóú"
    assert guardado["actualizado_en"] == res["guardado_en"]

    # NO crea ni modifica archivos oficiales del motor judicial
    assert not entorno_mp["radicados"].exists()
    assert not entorno_mp["cache_url"].exists()
    assert not entorno_mp["estado_vigilancia"].exists()
    assert not entorno_mp["bitacora"].exists()
    assert _snapshot_runtime_real() == antes


# ---------------------------------------------------------------------------
# 3) Preservación de conocimiento del usuario y fail-safe
# ---------------------------------------------------------------------------
def test_preservacion_notas_archivado_y_failsafe_corrupto(entorno_mp, monkeypatch):
    id_act_1 = mapa_procesal._id_nodo_oficial("actuacion", "2026-04-10", "Auto inicial")
    capa = {
        "vista_preferida": "grafo",
        "notas_por_nodo": {id_act_1: "Nota persistente del abogado"},
        "etiquetas_por_nodo": {id_act_1: ["Clave"]},
        "nodos_manuales": [{"id": "manual|99", "fecha_iso": "2026-04-11", "titulo": "Apunte manual"}],
        "enlaces": [{"origen": "manual|99", "destino": id_act_1, "etiqueta": "Referencia"}],
        "posiciones": {id_act_1: {"x": 50.0, "y": 75.0}, "manual|99": {"x": 200.0, "y": 150.0}},
    }
    assert mapa_procesal.guardar_mapa_procesal(RAD_1, capa)["ok"] is True

    # Llegan nuevas actuaciones oficiales (nuevo CPNU + Estado + Traslado)
    _escribir_json(
        entorno_mp["radicados"],
        {
            "procesos": [
                {
                    "radicado": RAD_1,
                    "nombre": "Exp Evolución",
                    "despacho": DESP_SINT,
                    "historial_portal": [
                        {"fecha_iso": "2026-04-15", "titulo": "ESTADO 016", "detalle": "Fijación estado"},
                        {"fecha_iso": "2026-04-16", "titulo": "TRASLADO 005", "detalle": "Corre traslado"},
                    ],
                }
            ]
        },
    )
    monkeypatch.setattr(
        vigilancia_rama,
        "_recopilar_publicaciones_proceso",
        lambda proc: list(proc.get("historial_portal") or []),
    )
    _configurar_cpnu_mock(
        monkeypatch,
        actuaciones=[
            {"fecha_actuacion": "2026-04-10", "actuacion": "Auto inicial", "anotacion": "Base"},
            {"fecha_actuacion": "2026-04-17", "actuacion": "Auto posterior", "anotacion": "Nuevo"},
        ],
    )

    m1 = mapa_procesal.cargar_mapa_procesal(RAD_1)
    assert m1["ok"] is True
    assert m1["vista_preferida"] == "grafo"
    n_act1 = next(n for n in m1["nodos"] if n["id"] == id_act_1)
    assert n_act1["nota"] == "Nota persistente del abogado"
    assert n_act1["etiquetas"] == ["Clave"]
    assert n_act1["posicion"] == {"x": 50.0, "y": 75.0}
    assert any(n["id"] == "manual|99" and n["manual"] for n in m1["nodos"])
    assert len(m1["enlaces"]) == 1
    assert m1["resumen"]["actuaciones"] == 2
    assert m1["resumen"]["estados"] == 1
    assert m1["resumen"]["traslados"] == 1

    # Ahora la actuación con nota deja de venir en caché -> se preserva como archivado
    _configurar_cpnu_mock(
        monkeypatch,
        actuaciones=[
            {"fecha_actuacion": "2026-04-17", "actuacion": "Auto posterior", "anotacion": "Nuevo"},
        ],
    )
    m2 = mapa_procesal.cargar_mapa_procesal(RAD_1)
    assert m2["ok"] is True
    n_arch = next(n for n in m2["nodos"] if n["id"] == id_act_1)
    assert n_arch["tipo"] == "archivado"
    assert n_arch["archivado"] is True
    assert n_arch["oficial"] is False
    assert n_arch["nota"] == "Nota persistente del abogado"
    assert n_arch["etiquetas"] == ["Clave"]
    assert m2["resumen"]["archivados"] == 1

    # Archivo mapa_procesal.json corrupto -> fail-safe sin excepción y con respaldo
    ruta_mapa = entorno_mp["casos"] / RAD_1 / "mapa_procesal.json"
    ruta_mapa.write_text("{json_corrupto:::", encoding="utf-8")
    m3 = mapa_procesal.cargar_mapa_procesal(RAD_1)
    assert m3["ok"] is True
    assert any("corrupto" in adv.lower() for adv in m3["advertencias"])
    respaldos = list(ruta_mapa.parent.glob("mapa_procesal.json.*corrupt*")) + list(
        ruta_mapa.parent.glob("mapa_procesal*.bak*")
    )
    assert respaldos, "Debe crearse respaldo del mapa_procesal.json corrupto"


# ---------------------------------------------------------------------------
# 4) Seguridad anti path traversal
# ---------------------------------------------------------------------------
def test_resolver_pdf_seguro_bloquea_traversal_y_acepta_local(entorno_mp):
    carpeta_rad = entorno_mp["casos"] / RAD_1
    pdf_ok = _crear_pdf_falso(carpeta_rad, "providencia_ok.pdf", "Providencias")
    pdf_fuera = _crear_pdf_falso(entorno_mp["casos"] / RAD_2, "ajeno.pdf")
    secreto_raiz = entorno_mp["base"] / "secreto.pdf"
    secreto_raiz.write_bytes(b"%PDF-1.4\nsecreto\n")

    # Acepta ruta relativa y absoluta dentro de carpeta_caso
    assert mapa_procesal.resolver_pdf_seguro(RAD_1, "Providencias/providencia_ok.pdf") == str(pdf_ok.resolve())
    assert mapa_procesal.resolver_pdf_seguro(RAD_1, str(pdf_ok)) == str(pdf_ok.resolve())

    # Rechaza traversal, rutas fuera de la carpeta, inexistentes y entradas vacías
    assert mapa_procesal.resolver_pdf_seguro(RAD_1, "../" + RAD_2 + "/ajeno.pdf") is None
    assert mapa_procesal.resolver_pdf_seguro(RAD_1, "../../secreto.pdf") is None
    assert mapa_procesal.resolver_pdf_seguro(RAD_1, "Providencias/../../" + RAD_2 + "/ajeno.pdf") is None
    assert mapa_procesal.resolver_pdf_seguro(RAD_1, str(pdf_fuera)) is None
    assert mapa_procesal.resolver_pdf_seguro(RAD_1, str(secreto_raiz)) is None
    assert mapa_procesal.resolver_pdf_seguro(RAD_1, "Providencias/no_existe.pdf") is None
    assert mapa_procesal.resolver_pdf_seguro(RAD_1, "Providencias") is None
    assert mapa_procesal.resolver_pdf_seguro("", "Providencias/providencia_ok.pdf") is None
    assert mapa_procesal.resolver_pdf_seguro(RAD_1, "") is None


# ---------------------------------------------------------------------------
# 5) No interferencia con la vigilancia judicial
# ---------------------------------------------------------------------------
def test_no_interferencia_con_vigilancia_activa(entorno_mp, monkeypatch):
    mock_http = MagicMock(side_effect=AssertionError("No debe disparar consulta CPNU/HTTP"))
    monkeypatch.setattr(cpnu_cache, "consultar_cpnu_incremental", mock_http)

    # Caso A: ui_en_curso=True
    assert mapa_procesal.vigilancia_activa(ui_en_curso=True) is True
    r_ui = mapa_procesal.refrescar_radicado_puntual(RAD_1, ui_en_curso=True)
    assert r_ui["estado"] == "en_cola_vigilancia"
    assert r_ui["vigilancia_en_curso"] is True
    mock_http.assert_not_called()

    # Caso B: estado_vigilancia.json con en_curso=True (sin tocar fallos_consecutivos_fondo)
    estado_inicial = {"en_curso": True, "fallos_consecutivos_fondo": 3}
    _escribir_json(entorno_mp["estado_vigilancia"], estado_inicial)
    assert mapa_procesal.vigilancia_activa(ui_en_curso=False) is True
    r_est = mapa_procesal.refrescar_radicado_puntual(RAD_1, ui_en_curso=False)
    assert r_est["estado"] == "en_cola_vigilancia"
    assert r_est["vigilancia_en_curso"] is True
    mock_http.assert_not_called()
    assert json.loads(entorno_mp["estado_vigilancia"].read_text(encoding="utf-8")) == estado_inicial

    # Mientras la vigilancia está activa, guardar_mapa_procesal sigue guardando normalmente
    guardado = mapa_procesal.guardar_mapa_procesal(RAD_1, {"vista_preferida": "linea_tiempo"})
    assert guardado["ok"] is True
    assert (entorno_mp["casos"] / RAD_1 / "mapa_procesal.json").is_file()

    # Caso C: lock de vigilancia tomado (sin usar fcntl directamente)
    _escribir_json(entorno_mp["estado_vigilancia"], {"en_curso": False, "fallos_consecutivos_fondo": 3})
    entorno_mp["lock_vigilancia"].write_text("locked", encoding="utf-8")

    def _bloquear_ocupado(_f, no_bloquear=True):
        raise BlockingIOError("lock ocupado simulado")

    monkeypatch.setattr(plataforma, "bloquear", _bloquear_ocupado)
    assert mapa_procesal.vigilancia_activa(ui_en_curso=False) is True
    r_lock = mapa_procesal.refrescar_radicado_puntual(RAD_1, ui_en_curso=False)
    assert r_lock["estado"] == "en_cola_vigilancia"
    assert r_lock["vigilancia_en_curso"] is True
    mock_http.assert_not_called()


# ---------------------------------------------------------------------------
# 6) Contratos UI y sintaxis JS (multiplataforma)
# ---------------------------------------------------------------------------
def test_contratos_ui_y_sintaxis_js_gemma_ui(tmp_path):
    html_path = GEMMA_DIR / "gemma_ui.html"
    html = html_path.read_text(encoding="utf-8")

    assert 'id="mpOverlay"' in html
    assert "window.MapaProcesal" in html
    assert "Analizar en Asistente" in html
    assert ".mp-" in html
    assert "window.switchTab = function" in html
    assert "function bajar()" in html
    assert "novedades_pendientes" in html

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node no está disponible en PATH; se omite node --check")

    scripts = re.findall(r"<script(?:\s[^>]*)?>([\s\S]*?)</script>", html, flags=re.I)
    assert scripts, "No se encontraron bloques <script> en gemma_ui.html"
    for idx, code in enumerate(scripts):
        if not code.strip():
            continue
        tmp_js = tmp_path / f"inline_script_{idx}.js"
        tmp_js.write_text(code, encoding="utf-8")
        proc = subprocess.run(
            [node_bin, "--check", str(tmp_js)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        assert proc.returncode == 0, f"Error de sintaxis JS en bloque #{idx}: {proc.stderr}"


# ---------------------------------------------------------------------------
# 7) Regresión: deduplicación de publicaciones/CPNU con y sin fecha + migración
# ---------------------------------------------------------------------------
def test_deduplicacion_publicaciones_fecha_y_migracion_notas(entorno_mp, monkeypatch):
    carpeta_rad = entorno_mp["casos"] / RAD_1
    pdf_estado = _crear_pdf_falso(carpeta_rad, "ESTADO 215-2026.pdf", "Providencias")
    pdf_auto = _crear_pdf_falso(carpeta_rad, "0570-2026AUTOINADMITE.pdf", "Providencias")

    titulo_norm_estado = mapa_procesal._norm("ESTADO 215-2026.pdf")
    id_viejo_vacio = f"estado||{titulo_norm_estado}"
    id_viejo_sin_fecha = f"estado|sin-fecha|{titulo_norm_estado}"
    id_canonico_estado = mapa_procesal._id_nodo_oficial("estado", "2026-12-14", "ESTADO 215-2026.pdf")

    # Guardar nota/etiqueta/posición/enlace bajo el ID antiguo sin fecha (`tipo||titulo_norm`)
    assert mapa_procesal.guardar_mapa_procesal(
        RAD_1,
        {
            "notas_por_nodo": {id_viejo_vacio: "Apunte previo sin fecha"},
            "etiquetas_por_nodo": {id_viejo_vacio: ["Urgente"]},
            "posiciones": {id_viejo_vacio: {"x": 111.0, "y": 222.0}},
            "nodos_manuales": [{"id": "manual|1", "fecha_iso": "2026-12-14", "titulo": "Seguimiento"}],
            "enlaces": [{"origen": "manual|1", "destino": id_viejo_vacio, "etiqueta": "Revisar"}],
        },
    )["ok"] is True

    _escribir_json(
        entorno_mp["radicados"],
        {
            "procesos": [
                {
                    "radicado": RAD_1,
                    "nombre": "Expediente Dedup Sintético",
                    "despacho": DESP_SINT,
                }
            ]
        },
    )

    # Mismo PDF entrando una vez con 2026-12-14 y otra sin fecha, más otro PDF distinto del mismo día
    monkeypatch.setattr(
        vigilancia_rama,
        "_recopilar_publicaciones_proceso",
        lambda _proc: [
            {
                "fecha_iso": "",
                "fecha": "Sin fecha",
                "titulo": "ESTADO 215-2026.pdf",
                "detalle": "Resumen breve",
                "origen": "Publicaciones Procesales",
            },
            {
                "fecha_iso": "2026-12-14",
                "fecha": "2026-12-14",
                "titulo": "ESTADO 215-2026.pdf",
                "detalle": "Publicación oficial completa del estado electrónico 215",
                "origen": "Portal Estados",
                "documentos": [{"nombre": pdf_estado.name, "ruta": str(pdf_estado)}],
            },
            {
                "fecha_iso": "",
                "fecha": "DICIEMBRE 14 DE 2026",
                "titulo": "0570-2026AUTOINADMITE.pdf",
                "detalle": "Auto inadmite demanda publicado el 14/12/2026",
                "origen": "Portal Estados",
                "documentos": [{"nombre": pdf_auto.name, "ruta": str(pdf_auto)}],
            },
        ],
    )
    _configurar_cpnu_mock(
        monkeypatch,
        actuaciones=[
            {
                "fecha_actuacion": "",
                "actuacion": "Auto de trámite sintético",
                "anotacion": "Corto",
            },
            {
                "clave_actuacion": "ACT-900",
                "fecha_actuacion": "14/12/2026",
                "actuacion": "Auto de trámite sintético",
                "anotacion": "Anotación completa de prueba en CPNU",
            },
        ],
    )

    mapa = mapa_procesal.cargar_mapa_procesal(RAD_1)
    assert mapa["ok"] is True

    nodos_pub = [n for n in mapa["nodos"] if n["origen"] == "publicaciones"]
    assert len(nodos_pub) == 2
    assert mapa["resumen"]["estados"] == 2
    assert mapa["resumen"]["archivados"] == 0
    assert mapa["resumen"]["actuaciones"] == 1

    nodo_estado = next(n for n in nodos_pub if n["titulo"] == "ESTADO 215-2026.pdf")
    nodo_auto = next(n for n in nodos_pub if n["titulo"] == "0570-2026AUTOINADMITE.pdf")

    assert nodo_estado["id"] == id_canonico_estado
    assert nodo_estado["fecha_iso"] == "2026-12-14"
    assert "completa" in nodo_estado["detalle"]
    assert len({os.path.normcase(d["ruta"]) for d in nodo_estado["documentos"]}) == len(nodo_estado["documentos"])
    assert nodo_estado["nota"] == "Apunte previo sin fecha"
    assert nodo_estado["etiquetas"] == ["Urgente"]
    assert nodo_estado["posicion"] == {"x": 111.0, "y": 222.0}

    assert nodo_auto["fecha_iso"] == "2026-12-14"
    assert nodo_auto["id"] != nodo_estado["id"]

    # Enlace migrado al ID canónico y sin nodos archivados falsos
    assert any(e["origen"] == "manual|1" and e["destino"] == id_canonico_estado for e in mapa["enlaces"])
    assert all(n["id"] not in (id_viejo_vacio, id_viejo_sin_fecha) for n in mapa["nodos"])

    # Actuación CPNU deduplicada conservando fecha extraída y detalle completo
    nodo_act = next(n for n in mapa["nodos"] if n["tipo"] == "actuacion")
    assert nodo_act["fecha_iso"] == "2026-12-14"
    assert "completa" in nodo_act["detalle"]
