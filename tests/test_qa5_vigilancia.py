import json

import cpnu_cache
import gestion_radicados
import terminos_rama
import vigilancia_rama


RAD_DELETED = "11111111111111111111111"


def _write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def test_stale_cpnu_query_cannot_recreate_deleted_cache(tmp_path, monkeypatch):
    registry = tmp_path / "radicados.json"
    _write_json(registry, {"procesos": []})
    monkeypatch.setattr(gestion_radicados, "RUTA_JSON", str(registry))
    db = tmp_path / "cache.sqlite"

    result = cpnu_cache.guardar_actuaciones_incremental(
        RAD_DELETED,
        [{"idRegActuacion": "synthetic-1", "actuacion": "synthetic"}],
        meta_proceso={"idProceso": 1, "llaveProceso": RAD_DELETED},
        ruta_db=str(db),
    )

    assert result["nuevas"] == []
    assert cpnu_cache.obtener_estado_proceso_cache(RAD_DELETED, ruta_db=str(db)) is None


def test_stale_term_snapshot_cannot_restore_deleted_process_term(tmp_path, monkeypatch):
    registry = tmp_path / "radicados.json"
    terms_path = tmp_path / "terminos.json"
    workbook = tmp_path / "terms.xlsx"
    _write_json(registry, {"procesos": []})
    monkeypatch.setattr(gestion_radicados, "RUTA_JSON", str(registry))
    monkeypatch.setattr(terminos_rama, "RUTA_JSON", str(registry))
    monkeypatch.setattr(terminos_rama, "RUTA_TERMINOS", str(terms_path))
    monkeypatch.setattr(terminos_rama, "RUTA_XLSX", str(workbook))
    monkeypatch.setattr(terminos_rama, "CARPETA_SALIDA", str(tmp_path))

    terminos_rama.guardar_terminos(
        {
            "terminos": [{
                "id": "stale",
                "radicado": RAD_DELETED,
                "fecha_vencimiento": "2030-01-01",
                "estado": "activo",
            }]
        }
    )

    assert json.loads(terms_path.read_text(encoding="utf-8"))["terminos"] == []


def test_stale_vigilance_state_does_not_restore_deleted_process(tmp_path, monkeypatch):
    registry = tmp_path / "radicados.json"
    state_path = tmp_path / "estado.json"
    _write_json(registry, {"procesos": []})
    monkeypatch.setattr(gestion_radicados, "RUTA_JSON", str(registry))
    monkeypatch.setattr(vigilancia_rama, "RUTA_JSON", str(registry))
    monkeypatch.setattr(vigilancia_rama, "RUTA_ESTADO", str(state_path))
    monkeypatch.setattr(terminos_rama, "RUTA_JSON", str(registry))
    monkeypatch.setattr(
        terminos_rama,
        "evaluar_alertas",
        lambda **kwargs: ([], []),
    )
    monkeypatch.setattr(
        vigilancia_rama,
        "exportar_excel_publicaciones",
        lambda *args, **kwargs: ("", 0, 0, {}),
    )
    stale = {
        "procesos_activos": 1,
        "hallazgos_nuevos": [{"radicado": RAD_DELETED, "titulo": "synthetic"}],
        "radicados_pendientes": [RAD_DELETED],
        "descargas_pendientes": [RAD_DELETED + "|2030-01-01"],
    }

    estado = vigilancia_rama._persistir_estado_vigilancia(stale)

    assert estado["procesos_activos"] == 0
    assert estado["hallazgos_nuevos"] == []
    assert estado["radicados_pendientes"] == []
    assert estado["descargas_pendientes"] == []
    assert json.loads(state_path.read_text(encoding="utf-8"))["hallazgos_nuevos"] == []
