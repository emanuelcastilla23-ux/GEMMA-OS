"""Pruebas antiregresión para persistencia_json y blindaje de archivos JSON críticos (Parte A)."""

from __future__ import annotations

import json
import os
import sys
import threading
from pathlib import Path
from unittest import mock

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import gestion_radicados as gr
import persistencia_json as pj
import revisar_rama as rr
import vigilancia_fondo as vf
import vigilancia_rama as vr


def _baks(carpeta: Path, nombre: str) -> list[Path]:
    return sorted(carpeta.glob(f"{nombre}.corrupt.*.bak"))


def test_leer_json_seguro_inexistente_no_crea_bak(tmp_path):
    ruta = tmp_path / "no_existe.json"
    datos, ok = pj.leer_json_seguro(ruta, lambda: {"procesos": []}, tipo_esperado=dict)
    assert ok is True
    assert datos == {"procesos": []}
    assert _baks(tmp_path, "no_existe.json") == []
    assert not ruta.exists()


@pytest.mark.parametrize(
    "contenido",
    [
        "",
        "{truncado",
        "null",
        "[]",
        '{"procesos": "no_es_lista"}',
    ],
)
def test_radicados_corrupto_crea_bak_y_actualizar_db_no_sobrescribe(tmp_path, contenido):
    ruta = tmp_path / "radicados.json"
    ruta.write_text(contenido, encoding="utf-8")

    def _mutar(db):
        db.setdefault("procesos", []).append({"radicado": "13001400300120250000100"})
        return True, "intento_guardar"

    with pytest.raises(gr.ErrorPersistenciaCorrupta):
        gr.actualizar_db(_mutar, ruta=str(ruta))
    # El archivo original NO debe haberse sobrescrito con {"procesos": [...]}
    assert ruta.read_text(encoding="utf-8") == contenido
    baks = _baks(tmp_path, "radicados.json")
    assert len(baks) >= 1
    assert baks[0].read_text(encoding="utf-8") == contenido


def test_radicados_inexistente_permite_creacion_normal(tmp_path):
    ruta = tmp_path / "radicados.json"

    def _mutar(db):
        db["procesos"].append({"radicado": "13001400300120250000200", "activo": True})
        return True, True

    assert gr.actualizar_db(_mutar, ruta=str(ruta)) is True
    assert ruta.exists()
    data = json.loads(ruta.read_text(encoding="utf-8"))
    assert len(data["procesos"]) == 1
    assert _baks(tmp_path, "radicados.json") == []


def test_actualizar_json_atomico_concurrente_preserva_claves(tmp_path):
    ruta = tmp_path / "estado_vigilancia.json"
    pj.escribir_json_atomico(
        ruta,
        {
            "fallos_consecutivos_fondo": 0,
            "ultimo_aviso_atraso_ts": "2026-01-01 08:00:00",
            "alertas_terminos_notificadas": {"t1": "2026-01-01 08:00:00"},
        },
    )

    errores = []

    def _worker(idx):
        try:
            def _mut(d):
                d["fallos_consecutivos_fondo"] = int(d.get("fallos_consecutivos_fondo", 0)) + 1
                d[f"k_{idx}"] = True

            ok = pj.actualizar_json_atomico(ruta, _mut, dict, tipo_esperado=dict)
            assert ok is True
        except Exception as exc:
            errores.append(exc)

    hilos = [threading.Thread(target=_worker, args=(i,)) for i in range(12)]
    for t in hilos:
        t.start()
    for t in hilos:
        t.join()

    assert errores == []
    final = json.loads(ruta.read_text(encoding="utf-8"))
    assert final["fallos_consecutivos_fondo"] == 12
    assert final["ultimo_aviso_atraso_ts"] == "2026-01-01 08:00:00"
    assert final["alertas_terminos_notificadas"] == {"t1": "2026-01-01 08:00:00"}
    assert (tmp_path / "estado_vigilancia.json.lock").exists()


def test_vigilancia_fondo_y_rama_preservan_claves_estado(tmp_path, monkeypatch):
    ruta_est = tmp_path / "estado_vigilancia.json"
    monkeypatch.setattr(vr, "RUTA_ESTADO", str(ruta_est))

    pj.escribir_json_atomico(
        ruta_est,
        {
            "ultima_revision": "2026-01-01 09:00:00",
            "fallos_consecutivos_fondo": 2,
            "ultimo_aviso_atraso_ts": "2026-01-01 07:00:00",
            "alertas_terminos_notificadas": {"abc|2026-01-02|proximo": "2026-01-01 07:00:00"},
        },
    )

    assert vf._actualizar_fallos_fondo(fallo=True) == 3
    with mock.patch.object(vr, "_notificar_escritorio", return_value=True):
        ok, _ = vr.notificar_alertas_terminos_con_cooldown(
            [{"id": "def", "fecha_vencimiento": "2026-01-03", "estado": "proximo", "texto": "prueba"}],
            ruta_estado=str(ruta_est),
        )
    assert ok is True

    data = json.loads(ruta_est.read_text(encoding="utf-8"))
    assert data["fallos_consecutivos_fondo"] == 3
    assert data["ultimo_aviso_atraso_ts"] == "2026-01-01 07:00:00"
    assert "abc|2026-01-02|proximo" in data["alertas_terminos_notificadas"]
    assert "def|2026-01-03|proximo" in data["alertas_terminos_notificadas"]


def test_cache_estados_despacho_atomico_y_corrupto(tmp_path):
    ruta = tmp_path / "cache_estados_despacho.json"
    entradas = {"sha256_abc": {"ocr_pendiente": False, "texto": "demo"}}
    rr._guardar_cache_estados_hash(entradas, ruta=str(ruta))
    cargado = rr._cargar_cache_estados_hash(ruta=str(ruta))
    assert cargado == entradas
    assert (tmp_path / "cache_estados_despacho.json.lock").exists()
    # Sin archivos temporales huérfanos
    assert list(tmp_path.glob("*.tmp")) == []

    # Corrupción -> respaldo .corrupt.<ts>.bak y retorno {}
    ruta.write_text("{roto", encoding="utf-8")
    assert rr._cargar_cache_estados_hash(ruta=str(ruta)) == {}
    assert len(_baks(tmp_path, "cache_estados_despacho.json")) == 1


def test_novedades_ui_y_ocr_usam_persistencia_json(tmp_path):
    ruta_nov = tmp_path / "novedades_ui.json"
    pj.escribir_json_atomico(ruta_nov, {"13001400300120250000100": "2026-01-01 10:00:00"}, usar_lock=True)
    assert json.loads(ruta_nov.read_text(encoding="utf-8")) == {"13001400300120250000100": "2026-01-01 10:00:00"}
    assert list(tmp_path.glob("*.tmp")) == []

    # Verifica que actualizar_json_atomico aborte sobre estado corrupto
    ruta_est = tmp_path / "estado_vigilancia.json"
    ruta_est.write_text("", encoding="utf-8")
    actualizado = pj.actualizar_json_atomico(
        ruta_est,
        lambda d: d.__setitem__("pdfs_ocr_pendientes", []),
        dict,
        tipo_esperado=dict,
        respaldar_corrupto=True,
    )
    assert actualizado is False
    assert ruta_est.read_text(encoding="utf-8") == ""
    assert len(_baks(tmp_path, "estado_vigilancia.json")) == 1


def test_persistencia_json_no_referencia_avatar():
    src = Path(os.path.join(BASE, "persistencia_json.py")).read_text(encoding="utf-8")
    assert "avatar" not in src.lower()


def test_registrar_proceso_y_datos_error_sin_bitacora_ante_corrupcion(tmp_path, monkeypatch):
    ruta = tmp_path / "radicados.json"
    ruta.write_text("{corrupto", encoding="utf-8")
    monkeypatch.setattr(gr, "RUTA_JSON", str(ruta))

    import bitacora_consultorio

    llamadas_bitacora = []
    monkeypatch.setattr(
        bitacora_consultorio,
        "registrar_evento",
        lambda **kwargs: llamadas_bitacora.append(kwargs),
    )

    msg_proc = gr.registrar_proceso(
        "Registra el radicado 13001400300120250000300 a nombre de Cliente Prueba en el Juzgado Primero Civil"
    )
    assert "error" in msg_proc.lower()
    assert "registrado correctamente" not in msg_proc.lower()

    msg_datos = gr.registrar_datos(
        "Cliente Prueba",
        "13001400300120250000400",
        "Juzgado Primero Civil",
    )
    assert "error" in msg_datos.lower()
    assert "registrado correctamente" not in msg_datos.lower()

    assert llamadas_bitacora == []
    assert ruta.read_text(encoding="utf-8") == "{corrupto"
    assert len(_baks(tmp_path, "radicados.json")) >= 2


def test_cache_estados_despacho_rmw_aborta_ante_corrupcion(tmp_path):
    ruta = tmp_path / "cache_estados_despacho.json"
    ruta.write_text("{corrupto", encoding="utf-8")

    rr.guardar_estado_pdf_cacheado(
        b"%PDF-1.4 contenido de prueba suficientemente largo para cachear",
        "Estado No. 12 del 2026-01-10 con texto suficientemente largo para persistencia",
        nombre_doc="estado_12.pdf",
        ruta_cache=str(ruta),
    )
    assert ruta.read_text(encoding="utf-8") == "{corrupto"
    assert len(_baks(tmp_path, "cache_estados_despacho.json")) >= 1

    rr.leer_estado_pdf_cacheado(
        b"%PDF-1.4 otro contenido de prueba suficientemente largo para cachear",
        nombre_doc="estado_13.pdf",
        ruta_cache=str(ruta),
        lector_pdf=lambda _: "Texto extraido valido y suficientemente largo para cachear",
    )
    assert ruta.read_text(encoding="utf-8") == "{corrupto"


def test_ui_novedades_aborta_ante_corrupcion(tmp_path, monkeypatch):
    import ui_html

    ruta_nov = tmp_path / "novedades_ui.json"
    ruta_nov.write_text("{roto", encoding="utf-8")
    monkeypatch.setattr(ui_html, "BASE", str(tmp_path))

    class _DummyUI:
        _vig_manual = False

        def _sincronizar_aviso_vigilancia(self, info=None):
            return {"mostrar": False}

        def _iniciar_reproceso_ocr(self, modo="auto"):
            return None

        def _lista_procesos(self):
            return []

        def _js(self, *args):
            return None

    class _DummyProc:
        def readAllStandardOutput(self):
            payload = json.dumps([{"radicado": "13001400300120250000500", "nombre": "Demo"}])
            return f"__HALLAZGOS__{payload}\n".encode("utf-8")

        def readAllStandardError(self):
            return b""

        def exitStatus(self):
            return ui_html.QProcess.ExitStatus.NormalExit if hasattr(ui_html, "QProcess") else 0

        def exitCode(self):
            return 0

    dummy = _DummyUI()
    assert ui_html.HtmlAvatarWindow._cargar_novedades(dummy) == {}
    assert len(_baks(tmp_path, "novedades_ui.json")) >= 1

    class _FakeExitStatus:
        NormalExit = 0

    class _FakeQProcess:
        ExitStatus = _FakeExitStatus

    monkeypatch.setitem(sys.modules, "PySide6", mock.MagicMock())
    monkeypatch.setattr(ui_html, "QProcess", _FakeQProcess, raising=False)
    ui_html.HtmlAvatarWindow._vigilancia_fin(dummy, _DummyProc())
    assert ruta_nov.read_text(encoding="utf-8") == "{roto"


def test_persistir_estado_vigilancia_aborta_corrupto_y_excel_fuera_de_lock(tmp_path, monkeypatch):
    ruta_est = tmp_path / "estado_vigilancia.json"
    ruta_rad = tmp_path / "radicados.json"
    ruta_rad.write_text('{"procesos": []}', encoding="utf-8")
    ruta_est.write_text("{roto", encoding="utf-8")

    monkeypatch.setattr(vr, "RUTA_ESTADO", str(ruta_est))
    monkeypatch.setattr(vr, "RUTA_JSON", str(ruta_rad))
    monkeypatch.setattr(gr, "RUTA_JSON", str(ruta_rad))
    monkeypatch.setattr(vr, "_recopilar_alertas_terminos", lambda persistir=False: (True, [], []))

    en_lock = []

    def _fake_exportar(hallazgos, retornar_meta=False):
        prof = pj._profundidad_actual()
        en_lock.append(prof.get(os.path.abspath(str(ruta_est)), 0))
        return ("", 0, 0, {}) if retornar_meta else ""

    monkeypatch.setattr(vr, "exportar_excel_publicaciones", _fake_exportar)

    vr._persistir_estado_vigilancia(
        {
            "hallazgos_nuevos": [],
            "radicados_pendientes": [],
            "radicados_no_confirmados": [],
            "procesos_no_confirmados": [],
            "descargas_pendientes": [],
            "pdfs_ocr_pendientes": [],
        }
    )

    assert en_lock == [0]
    assert ruta_est.read_text(encoding="utf-8") == "{roto"
    assert len(_baks(tmp_path, "estado_vigilancia.json")) >= 1
