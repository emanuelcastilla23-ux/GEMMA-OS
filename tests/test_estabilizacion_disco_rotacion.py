"""Pruebas aisladas de cuotas, poda y rotación de disco."""

from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

import persistencia_json
import revisar_rama
import terminos_rama


RAIZ_GEMMA = Path(__file__).resolve().parent.parent
RAIZ_AVATAR = RAIZ_GEMMA.parent / "avatar"
LIMITE_LOG_BYTES = 2 * 1024 * 1024


def test_persistencia_json_poda_corrupt_bak_max_5(tmp_path, monkeypatch):
    objetivo = tmp_path / "estado.json"
    objetivo.write_text("{corrupto", encoding="utf-8")
    no_tocar = tmp_path / "estado.json.bak"
    no_tocar.write_text("respaldo manual", encoding="utf-8")

    base_ts = time.time() - 100
    for i in range(7):
        viejo = tmp_path / f"estado.json.corrupt.20260101_00000{i}_000000.bak"
        viejo.write_text(f"v{i}", encoding="utf-8")
        os.utime(viejo, (base_ts + i, base_ts + i))

    respaldo = persistencia_json._respaldar_archivo_corrupto(str(objetivo))
    assert respaldo and os.path.isfile(respaldo)

    restantes = sorted(
        p.name for p in tmp_path.glob("estado.json.corrupt.*.bak")
    )
    assert len(restantes) == 5
    assert Path(respaldo).name in restantes
    assert no_tocar.exists()

    # Tolerancia a errores de borrado
    def _remove_falla(_ruta):
        raise OSError("bloqueado")

    extra = tmp_path / "estado.json.corrupt.20250101_000000_000000.bak"
    extra.write_text("extra", encoding="utf-8")
    os.utime(extra, (base_ts - 50, base_ts - 50))
    monkeypatch.setattr(persistencia_json.os, "remove", _remove_falla)
    respaldo2 = persistencia_json._respaldar_archivo_corrupto(str(objetivo))
    assert respaldo2


def test_terminos_rama_poda_corrupt_bak_max_5(tmp_path, monkeypatch):
    objetivo = tmp_path / "terminos.json"
    objetivo.write_text("{invalido", encoding="utf-8")
    manual = tmp_path / "terminos.json.bak"
    manual.write_text("manual", encoding="utf-8")

    base_ts = time.time() - 100
    for i in range(7):
        viejo = tmp_path / f"terminos.json.corrupt.20260101_00000{i}_000000.bak"
        viejo.write_bytes(b"viejo")
        os.utime(viejo, (base_ts + i, base_ts + i))

    respaldo = terminos_rama._respaldar_terminos_corrupto(str(objetivo))
    assert respaldo and os.path.isfile(respaldo)

    restantes = sorted(
        p.name for p in tmp_path.glob("terminos.json.corrupt.*.bak")
    )
    assert len(restantes) == 5
    assert Path(respaldo).name in restantes
    assert manual.exists()

    def _remove_falla(_ruta):
        raise OSError("bloqueado")

    monkeypatch.setattr(terminos_rama.os, "remove", _remove_falla)
    extra = tmp_path / "terminos.json.corrupt.20250101_000000_000000.bak"
    extra.write_bytes(b"extra")
    os.utime(extra, (base_ts - 50, base_ts - 50))
    assert terminos_rama._respaldar_terminos_corrupto(str(objetivo))


def test_ocr_pendientes_limpia_tmp_en_error(tmp_path, monkeypatch):
    monkeypatch.setattr(revisar_rama, "BASE", str(tmp_path))

    def _replace_falla(_src, _dst):
        raise OSError("disco lleno")

    monkeypatch.setattr(revisar_rama.os, "replace", _replace_falla)
    res = revisar_rama._guardar_pdf_ocr_pendiente(b"%PDF-1.4 contenido prueba")
    assert res == ""

    carpeta = tmp_path / "runtime" / "ocr_pendientes"
    assert carpeta.is_dir()
    assert list(carpeta.glob("*.tmp.*")) == []
    assert list(carpeta.glob("*.pdf")) == []


def test_ocr_pendientes_ttl_y_cuota_protege_actual(tmp_path, monkeypatch):
    monkeypatch.setattr(revisar_rama, "BASE", str(tmp_path))
    monkeypatch.setattr(revisar_rama, "_OCR_PENDIENTES_MAX_BYTES", 2000)

    carpeta = tmp_path / "runtime" / "ocr_pendientes"
    carpeta.mkdir(parents=True)

    ahora = time.time()
    vencido = carpeta / "vencido.pdf"
    vencido.write_bytes(b"x" * 100)
    os.utime(vencido, (ahora - 15 * 86400, ahora - 15 * 86400))

    viejo_en_cuota = carpeta / "viejo.pdf"
    viejo_en_cuota.write_bytes(b"a" * 900)
    os.utime(viejo_en_cuota, (ahora - 3 * 86400, ahora - 3 * 86400))

    reciente = carpeta / "reciente.pdf"
    reciente.write_bytes(b"b" * 900)
    os.utime(reciente, (ahora - 3600, ahora - 3600))

    nuevo_bytes = b"%PDF-1.4 " + (b"z" * 1500)
    destino = revisar_rama._guardar_pdf_ocr_pendiente(nuevo_bytes)
    assert destino and os.path.isfile(destino)
    assert not vencido.exists()
    assert not viejo_en_cuota.exists()
    assert not reciente.exists()

    # Incluso si el nuevo archivo supera por sí solo la cuota, no se borra
    total_nuevo = b"%PDF-1.4 " + (b"w" * 2500)
    destino2 = revisar_rama._guardar_pdf_ocr_pendiente(total_nuevo)
    assert destino2 and os.path.isfile(destino2)


def test_rotacion_vigia_ajedrez_log_ambos_repos(tmp_path):
    for ruta in (RAIZ_GEMMA / "avatar.py", RAIZ_AVATAR / "avatar.py"):
        texto = ruta.read_text(encoding="utf-8")
        assert "vigia_ajedrez.log" in texto
        assert "2 * 1024 * 1024" in texto
        assert (
            'plataforma.reemplazar_atomico(_log_vig, _log_vig + ".1")' in texto
            or 'os.replace(_log_vig, _log_vig + ".1")' in texto
        )

    # Ejecuta la misma lógica en tmp_path verificando rotación y sobrescritura de .1
    log = tmp_path / "vigia_ajedrez.log"
    rotado = tmp_path / "vigia_ajedrez.log.1"
    rotado.write_bytes(b"anterior")
    log.write_bytes(b"x" * (LIMITE_LOG_BYTES + 1))

    if os.path.isfile(log) and os.path.getsize(log) > LIMITE_LOG_BYTES:
        os.replace(log, str(log) + ".1")

    assert not log.exists()
    assert rotado.stat().st_size == LIMITE_LOG_BYTES + 1

    # No rota si está en o por debajo del límite
    log.write_bytes(b"y" * LIMITE_LOG_BYTES)
    if os.path.isfile(log) and os.path.getsize(log) > LIMITE_LOG_BYTES:
        os.replace(log, str(log) + ".1")
    assert log.exists()
    assert rotado.stat().st_size == LIMITE_LOG_BYTES + 1


def test_rotacion_vigilar_rama_sh_ambos_repos(tmp_path):
    for script in (RAIZ_GEMMA / "vigilar_rama.sh", RAIZ_AVATAR / "vigilar_rama.sh"):
        contenido = script.read_text(encoding="utf-8")
        assert "2097152" in contenido
        assert 'mv -f "$LOG_FILE" "${LOG_FILE}.1"' in contenido

        # Extrae el bloque `if [ -f "$LOG_FILE" ] ... fi` real del script y lo ejecuta en tmp_path
        m = re.search(r'(if \[ -f "\$LOG_FILE" \].*?fi)', contenido, re.DOTALL)
        assert m, f"No se encontró bloque de rotación en {script}"
        bloque = m.group(1)

        log_file = tmp_path / f"{script.parent.name}_vigilancia_rama.log"
        log_rot = tmp_path / f"{script.parent.name}_vigilancia_rama.log.1"
        log_rot.write_bytes(b"viejo")
        log_file.write_bytes(b"z" * (LIMITE_LOG_BYTES + 10))

        subprocess.run(
            ["bash", "-c", f'LOG_FILE="$1"\n{bloque}', "test", str(log_file)],
            check=True,
        )
        assert not log_file.exists()
        assert log_rot.stat().st_size == LIMITE_LOG_BYTES + 10

        # No rota si no supera 2 MB
        log_file.write_bytes(b"ok")
        subprocess.run(
            ["bash", "-c", f'LOG_FILE="$1"\n{bloque}', "test", str(log_file)],
            check=True,
        )
        assert log_file.exists()
        assert log_rot.stat().st_size == LIMITE_LOG_BYTES + 10
