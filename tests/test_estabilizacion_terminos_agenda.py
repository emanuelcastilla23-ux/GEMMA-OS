"""Tests de estabilización para Términos Judiciales y Agenda (doble filtro).

Cubre:
1) Zona horaria America/Bogota unificada (hoy_bogota/ahora_bogota, cooldown con "Z", TZID en .ics).
2) Art. 118 inc. 4-5 CGP en calcular_vencimiento_meses_anios y validación de fechas en _parsear_fecha.
3) Hash determinista SHA-256 y deduplicación por concepto normalizado en registrar_termino.
4) Trazas visibles en stderr ante fallos de vacancia/semáforos/cooldown y fsync en guardar_config_vacancia.
"""

import json
import os
import subprocess
import sys
from datetime import date, datetime, timezone
from unittest import mock

import pytest

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

import calendario_judicial as cj
import casos
import terminos_rama as tr
import vigilancia_rama as vr


def test_zona_horaria_bogota_helpers():
    ahora = cj.ahora_bogota()
    hoy = cj.hoy_bogota()
    assert ahora.tzinfo is not None
    assert ahora.utcoffset().total_seconds() == -5 * 3600
    assert isinstance(hoy, date)
    assert hoy == ahora.date()


def test_filtrar_alertas_terminos_nuevas_con_timestamp_z():
    # 2026-06-10T15:00:00Z == 2026-06-10T10:00:00-05:00 (Bogotá)
    item = {
        "id": "T1",
        "radicado": "11001310300120260000100",
        "fecha_vencimiento": "2026-06-12",
        "estado": "activo",
    }
    clave = vr._clave_alerta_termino(item)
    reg = {clave: "2026-06-10T15:00:00Z"}

    # 2 horas después en Bogotá (12:00 -05:00) -> sigue en cooldown de 24h
    ref_dentro = datetime(2026, 6, 10, 12, 0, 0, tzinfo=cj.TZ_BOGOTA)
    assert vr.filtrar_alertas_terminos_nuevas([item], registro_previo=reg, ahora=ref_dentro, cooldown_horas=24) == []

    # 23h después en Bogotá (09:00 -05:00 del día siguiente) -> sigue en cooldown
    ref_23h = datetime(2026, 6, 11, 9, 0, 0, tzinfo=cj.TZ_BOGOTA)
    assert vr.filtrar_alertas_terminos_nuevas([item], registro_previo=reg, ahora=ref_23h, cooldown_horas=24) == []

    # 25h después en Bogotá (11:00 -05:00 del día siguiente) -> fuera de cooldown
    ref_fuera = datetime(2026, 6, 11, 11, 0, 0, tzinfo=cj.TZ_BOGOTA)
    assert len(vr.filtrar_alertas_terminos_nuevas([item], registro_previo=reg, ahora=ref_fuera, cooldown_horas=24)) == 1


def test_exportar_ics_incluye_tzid_bogota(tmp_path):
    ruta_ics = str(tmp_path / "agenda.ics")
    evento = {
        "tipo": "audiencia",
        "titulo": "Audiencia inicial de prueba",
        "fecha": "2026-06-15 09:30",
        "radicado": "11001310300120260000100",
        "id": "EV-1",
    }
    with mock.patch.object(casos, "agenda", return_value=[evento]):
        casos.exportar_ics(ruta=ruta_ics)

    contenido = open(ruta_ics, encoding="utf-8").read()
    assert "BEGIN:VTIMEZONE" in contenido
    assert "TZID:America/Bogota" in contenido
    assert "DTSTART;TZID=America/Bogota:20260615T093000" in contenido
    assert "DTEND;TZID=America/Bogota:20260615T103000" in contenido


def test_art_118_meses_anios_sin_desplazar_por_vacancia():
    # Notif 2026-12-18 + 1 mes -> 2027-01-18 (lunes hábil), NUNCA 2027-02-12
    _, venc = cj.calcular_vencimiento_meses_anios("2026-12-18", meses=1)
    assert venc == "2027-01-18"

    # Fin de mes: 2027-01-31 + 1 mes -> 2027-02-28 (domingo) -> siguiente hábil 2027-03-01 (lunes)
    _, venc_fm = cj.calcular_vencimiento_meses_anios("2027-01-31", meses=1)
    assert venc_fm == "2027-03-01"

    # Prórroga si vencimiento cae en fin de semana / festivo: 2026-07-17 + 1 mes -> 2026-08-17 (Asunción festivo) -> 2026-08-18
    _, venc_fest = cj.calcular_vencimiento_meses_anios("2026-07-17", meses=1)
    assert venc_fest == "2026-08-18"


def test_parsear_fecha_rechaza_fechas_imposibles():
    assert tr._parsear_fecha("31/02/2026") is None
    assert tr._parsear_fecha("32/13/2026") is None
    assert tr._parsear_fecha("2026-02-31") is None
    assert tr._parsear_fecha("31 de febrero de 2026") is None
    assert tr._parsear_fecha("18/12/2026") == "2026-12-18"
    assert tr._parsear_fecha("2026-12-18") == "2026-12-18"
    assert tr._parsear_fecha("5 de enero de 2027") == "2027-01-05"


def test_registrar_termino_hash_determinista_y_coexistencia(tmp_path):
    ruta_term = str(tmp_path / "terminos.json")
    ruta_rad = str(tmp_path / "radicados.json")
    rad = "11001310300120260009900"
    with open(ruta_rad, "w", encoding="utf-8") as f:
        json.dump({"procesos": [{"radicado": rad, "activo": True}]}, f)

    import gestion_radicados
    with (
        mock.patch.object(tr, "RUTA_TERMINOS", ruta_term),
        mock.patch.object(tr, "RUTA_JSON", ruta_rad),
        mock.patch.object(gestion_radicados, "RUTA_JSON", ruta_rad),
    ):
        t1 = tr.registrar_termino(
            "Proceso Demo", rad, "Juzgado 01", "2026-06-10", 3, "Auto que inadmite demanda"
        )
        t2 = tr.registrar_termino(
            "Proceso Demo", rad, "Juzgado 01", "2026-06-10", 3, "Auto que resuelve recurso"
        )
        assert t1["id"] != t2["id"]
        guardados = tr.cargar_terminos()["terminos"]
        assert len(guardados) == 2

        # Determinismo entre subprocesos con distinto PYTHONHASHSEED
        code = (
            "import sys; sys.path.insert(0, %r); import terminos_rama as tr, hashlib; "
            "print(hashlib.sha256(tr._norm('Auto que inadmite demanda').encode('utf-8')).hexdigest()[:8])"
            % BASE
        )
        id_suffix_a = subprocess.check_output(
            [sys.executable, "-c", code],
            env={**os.environ, "PYTHONHASHSEED": "1"},
            text=True,
        ).strip()
        id_suffix_b = subprocess.check_output(
            [sys.executable, "-c", code],
            env={**os.environ, "PYTHONHASHSEED": "99999"},
            text=True,
        ).strip()
        assert id_suffix_a == id_suffix_b
        assert t1["id"].endswith("_" + id_suffix_a)


def test_trazas_stderr_y_fsync_vacancia(tmp_path, capsys):
    # Vacancia corrupta emite traza a stderr y degrada a defaults
    ruta_bad = str(tmp_path / "vacancia_judicial.json")
    with open(ruta_bad, "w", encoding="utf-8") as f:
        f.write("{corrupto")
    cfg = cj.cargar_config_vacancia(ruta=ruta_bad)
    assert cfg["activa"] is True
    err = capsys.readouterr().err
    assert "calendario_judicial" in err

    # Fecha inválida en resumir_semaforos emite traza a stderr
    res = cj.resumir_semaforos([{"fecha_vencimiento": "fecha-invalida"}])
    assert res["total"] == 0
    err = capsys.readouterr().err
    assert "resumir_semaforos" in err

    # guardar_config_vacancia ejecuta flush + os.fsync antes de os.replace
    ruta_ok = str(tmp_path / "vacancia_ok.json")
    with mock.patch("os.fsync") as mock_fsync:
        cj.guardar_config_vacancia({"activa": True, "semana_santa": False}, ruta=ruta_ok)
        assert mock_fsync.called
    assert os.path.isfile(ruta_ok)

    # Fallo al persistir cooldown en vigilancia_rama emite traza a stderr
    item = {
        "id": "T2",
        "radicado": "11001310300120260000100",
        "fecha_vencimiento": "2026-06-12",
        "estado": "activo",
    }
    ruta_est = str(tmp_path / "estado_vigilancia.json")
    with (
        mock.patch.object(vr, "_notificar_escritorio", return_value=True),
        mock.patch("persistencia_json.actualizar_json_atomico", side_effect=OSError("disk full")),
    ):
        vr.notificar_alertas_terminos_con_cooldown([item], ruta_estado=ruta_est)
    err = capsys.readouterr().err
    assert "vigilancia_rama" in err
