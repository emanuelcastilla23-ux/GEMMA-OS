"""Pruebas de estabilización Windows P0-P4, mensajes OCR honestos y parches por SHA en 1.3.4."""

import errno
import io
import json
import os
import sys
import types
from pathlib import Path
from unittest import mock

import pytest

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

import actualizacion
import auditor_memorial
import generar_memorial
import modo_estudio
import motores_api
import persistencia_json
import plataforma
import revisar_rama
import temporizadores
import terminos_rama
import ui_html
import vigilancia_fondo
import vigilancia_rama


def _crear_pdf_minimo(ruta: Path, texto: str) -> None:
    """Crea un PDF válido con texto usando PyMuPDF (sin red ni archivos reales)."""
    fitz = pytest.importorskip("fitz")
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), texto)
    doc.save(str(ruta))
    doc.close()


# --- A) reemplazar_atomico ---

def test_reemplazar_atomico_reintenta_permission_error_transitorio(tmp_path):
    src = tmp_path / "src.tmp"
    dst = tmp_path / "dst.json"
    src.write_text('{"ok": true}', encoding="utf-8")
    real_replace = os.replace
    llamadas = {"n": 0}

    def fake_replace(a, b):
        llamadas["n"] += 1
        if llamadas["n"] < 3:
            raise PermissionError(errno.EACCES, "Archivo temporalmente bloqueado")
        return real_replace(a, b)

    with mock.patch("plataforma.os.replace", side_effect=fake_replace), mock.patch("plataforma.time.sleep"):
        plataforma.reemplazar_atomico(src, dst, reintentos=5, espera_base=0.01)

    assert llamadas["n"] == 3
    assert dst.read_text(encoding="utf-8") == '{"ok": true}'


def test_reemplazar_atomico_propaga_si_agota_reintentos(tmp_path):
    src = tmp_path / "src.tmp"
    dst = tmp_path / "dst.json"
    src.write_text("x", encoding="utf-8")
    llamadas = {"n": 0}

    def always_locked(a, b):
        llamadas["n"] += 1
        raise PermissionError(errno.EACCES, "Bloqueo persistente")

    with mock.patch("plataforma.os.replace", side_effect=always_locked), mock.patch("plataforma.time.sleep"):
        with pytest.raises(PermissionError):
            plataforma.reemplazar_atomico(src, dst, reintentos=4, espera_base=0.001)

    assert llamadas["n"] == 4


def test_reemplazar_atomico_no_reintenta_error_no_transitorio(tmp_path):
    llamadas = {"n": 0}

    def fail_enoent(a, b):
        llamadas["n"] += 1
        raise FileNotFoundError(errno.ENOENT, "No existe")

    with mock.patch("plataforma.os.replace", side_effect=fail_enoent), mock.patch("plataforma.time.sleep"):
        with pytest.raises(FileNotFoundError):
            plataforma.reemplazar_atomico(tmp_path / "no", tmp_path / "dst", reintentos=5, espera_base=0.001)

    assert llamadas["n"] == 1


def test_modulos_usan_reemplazar_atomico(tmp_path, monkeypatch):
    usos = []
    real_reemplazar = plataforma.reemplazar_atomico

    def spy_reemplazar(src, dst, *args, **kwargs):
        usos.append(str(dst))
        return real_reemplazar(src, dst, *args, **kwargs)

    monkeypatch.setattr(plataforma, "reemplazar_atomico", spy_reemplazar)

    # persistencia_json
    p_json = tmp_path / "dato.json"
    assert persistencia_json.escribir_json_atomico(p_json, {"a": 1}, usar_lock=False)
    assert str(p_json) in usos

    # vigilancia_rama
    p_lock = tmp_path / "ciclo.lock"
    assert vigilancia_rama._lock_reciente(str(p_lock), 60) is False
    assert str(p_lock) in usos

    # motores_api
    monkeypatch.setattr(motores_api, "BASE", str(tmp_path))
    motores_api.guardar_clave("sk-test-inventada-123")
    assert str(tmp_path / ".env") in usos

    # terminos_rama
    ruta_rad = tmp_path / "radicados.json"
    ruta_rad.write_text('{"procesos": []}', encoding="utf-8")
    ruta_term = tmp_path / "terminos.json"
    monkeypatch.setattr(terminos_rama, "CARPETA_SALIDA", str(tmp_path))
    monkeypatch.setattr(terminos_rama, "RUTA_TERMINOS", str(ruta_term))
    monkeypatch.setattr(terminos_rama, "exportar_excel_terminos", lambda data: None)
    import gestion_radicados
    monkeypatch.setattr(gestion_radicados, "RUTA_JSON", str(ruta_rad))
    monkeypatch.setattr(gestion_radicados, "radicados_activos", lambda: set())
    terminos_rama.guardar_terminos({"terminos": []})
    assert str(ruta_term) in usos


# --- B) plataforma.bloquear Windows sin bucle infinito ---

def test_bloquear_windows_relanza_ebadf_sin_bucle(tmp_path, monkeypatch):
    f = tmp_path / "test.lock"
    f.write_bytes(b"0")
    llamadas = {"n": 0}

    class FakeMsvcrt:
        LK_LOCK = 1
        LK_NBLCK = 2

        @staticmethod
        def locking(fd, mode, nbytes):
            llamadas["n"] += 1
            raise OSError(errno.EBADF, "Descriptor inválido")

    monkeypatch.setattr(plataforma, "fcntl", None)
    monkeypatch.setattr(plataforma, "msvcrt", FakeMsvcrt, raising=False)

    with open(f, "r+b") as fh:
        with pytest.raises(OSError) as exc:
            plataforma.bloquear(fh, timeout=1.0)
    assert exc.value.errno == errno.EBADF
    assert llamadas["n"] == 1


def test_bloquear_windows_respeta_timeout_en_eacces(tmp_path, monkeypatch):
    f = tmp_path / "test.lock"
    f.write_bytes(b"0")
    llamadas = {"n": 0}

    class FakeMsvcrt:
        LK_LOCK = 1
        LK_NBLCK = 2

        @staticmethod
        def locking(fd, mode, nbytes):
            llamadas["n"] += 1
            raise OSError(errno.EACCES, "Archivo bloqueado")

    monkeypatch.setattr(plataforma, "fcntl", None)
    monkeypatch.setattr(plataforma, "msvcrt", FakeMsvcrt, raising=False)

    with open(f, "r+b") as fh:
        with pytest.raises(TimeoutError):
            plataforma.bloquear(fh, timeout=0.05)
    assert llamadas["n"] >= 1


def test_bloquear_windows_reintenta_eacces_transitorio(tmp_path, monkeypatch):
    f = tmp_path / "test.lock"
    f.write_bytes(b"0")
    llamadas = {"n": 0}

    class FakeMsvcrt:
        LK_LOCK = 1
        LK_NBLCK = 2

        @staticmethod
        def locking(fd, mode, nbytes):
            llamadas["n"] += 1
            if llamadas["n"] < 2:
                raise OSError(errno.EACCES, "Temporal")

    monkeypatch.setattr(plataforma, "fcntl", None)
    monkeypatch.setattr(plataforma, "msvcrt", FakeMsvcrt, raising=False)

    with open(f, "r+b") as fh:
        plataforma.bloquear(fh, timeout=1.0)
    assert llamadas["n"] == 2


# --- C) temporizadores.py en Windows simulado + fallback PyMuPDF ---

def test_temporizadores_windows_sin_systemctl_ni_notify_send(monkeypatch, tmp_path):
    monkeypatch.setattr(plataforma, "ES_LINUX", False)
    monkeypatch.setattr(plataforma, "ES_WIN", True)
    monkeypatch.setattr(temporizadores, "RUTA_UNIDADES", str(tmp_path / "systemd"))
    comandos = []

    def fail_subprocess(cmd, *args, **kwargs):
        comandos.append(cmd)
        raise AssertionError(f"No debe invocar {cmd} en Windows")

    monkeypatch.setattr(temporizadores.subprocess, "run", fail_subprocess)
    monkeypatch.setattr(temporizadores.subprocess, "Popen", fail_subprocess)
    monkeypatch.setattr(plataforma, "notificar", lambda *a, **kw: True)
    monkeypatch.setattr(plataforma, "reproducir", lambda *a, **kw: None)

    assert temporizadores._systemctl("daemon-reload") is False
    assert temporizadores._crear_unidades({"id": "tm_1"}) == ""
    temporizadores._eliminar_unidad("avatar-recordatorio-tm_1")
    temporizadores._notificar("Prueba recordatorio")
    assert comandos == []


def test_pdf_fallback_pymupdf_sin_pdftotext(tmp_path, monkeypatch):
    pdf = tmp_path / "ejemplo_prueba.pdf"
    _crear_pdf_minimo(pdf, "DEMANDANTE: PARTE ALFA\nDEMANDADO: PARTE BETA\nTexto de estudio.")

    monkeypatch.setattr(auditor_memorial.shutil, "which", lambda name: None)
    txt_aud = auditor_memorial._extraer_texto_pdf(str(pdf))
    assert "PARTE ALFA" in txt_aud

    monkeypatch.setattr(generar_memorial.shutil, "which", lambda name: None)
    monkeypatch.setattr(generar_memorial, "CARPETA_DESCARGAS", str(tmp_path))
    info = generar_memorial.enriquecer_desde_pdfs({"nombre": "ejemplo prueba", "historial_portal": [], "novedades": []})
    assert "PARTE ALFA" in info["demandante"]
    assert "PARTE BETA" in info["demandado"]

    monkeypatch.setattr(modo_estudio.shutil, "which", lambda name: None)
    nombre_arch, contenido = modo_estudio._extraer_material_archivo(f"estudia {pdf}")
    assert nombre_arch == "ejemplo_prueba.pdf"
    assert "Texto de estudio" in contenido


# --- D) Mensajes honestos en revisión parcial por OCR ---

def test_explicar_error_externo_ocr_parcial_honesto():
    msg_tess = vigilancia_fondo.explicar_error_externo(
        "Revisión parcial: PDF escaneado sin motor OCR (falta Tesseract)", estado="parcial"
    )
    assert "Fallo al consultar el portal" not in msg_tess
    assert "Tesseract" in msg_tess
    assert "portal respondió" in msg_tess.lower()

    msg_pend = vigilancia_fondo.explicar_error_externo("OCR pendiente en 2 PDF(s)", estado="parcial")
    assert "Fallo al consultar el portal" not in msg_pend
    assert "OCR" in msg_pend


def test_limpiar_jerga_detalle_rama_sin_texto_falso_vacio():
    res = vigilancia_rama.limpiar_jerga_detalle_rama("")
    assert "muchas publicaciones recientes" not in res.lower()


def test_ui_html_bitacora_no_degrada_ocr_parcial_a_error_externo(tmp_path):
    log_path = tmp_path / "bitacora.jsonl"
    entrada = {
        "ts": "2026-12-27T10:00:00",
        "nivel": "ERROR",
        "modulo": "vigilancia_rama",
        "mensaje": "Ciclo vigilancia completado",
        "contexto": {
            "activos": 3,
            "novedades": 0,
            "no_confirmadas": 0,
            "revisiones_parciales": 1,
            "estado_revision": "error_externo",
            "causa_real": "PDF escaneado sin motor OCR (falta Tesseract)",
        },
    }
    log_path.write_text(json.dumps(entrada, ensure_ascii=False) + "\n", encoding="utf-8")
    filas = ui_html.obtener_revisiones_recientes(ruta_bitacora=str(log_path), limite=5)
    assert filas
    assert filas[0]["estado"] == "parcial"
    assert "Fallo al consultar el portal" not in filas[0]["explicacion"]


def test_revisar_rama_resumen_conserva_motivo_ocr_real(tmp_path, monkeypatch):
    rad_path = tmp_path / "radicados.json"
    rad_path.write_text(
        json.dumps({"procesos": [{"radicado": "00000000000000000000001", "nombre": "Caso Prueba", "activo": True}]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(revisar_rama, "RUTA_JSON", str(rad_path))
    monkeypatch.setattr(
        revisar_rama,
        "consultar_todos",
        lambda procesos, fecha_inicio_global="": {
            "00000000000000000000001": {
                "estado": "revision_parcial",
                "detalle": "PDF escaneado sin motor OCR (falta Tesseract)",
                "items": [],
                "fases_verificadas": ["estados"],
                "fases_truncadas": [],
                "pdfs_ocr_pendientes": [{"titulo": "doc.pdf"}],
            }
        },
    )
    monkeypatch.setattr(revisar_rama.degradacion_servicios, "guardar_checkpoint", lambda *a, **kw: None)
    monkeypatch.setattr(revisar_rama.degradacion_servicios, "limpiar_checkpoint", lambda *a, **kw: None)
    monkeypatch.setattr(revisar_rama.memoria_agente, "guardar_memoria", lambda *a, **kw: None)
    monkeypatch.setattr(revisar_rama.terminos_rama, "evaluar_alertas", lambda umbral_dias=2: ([], []))
    avisos = []
    monkeypatch.delenv("AVATAR_SIN_AVISO", raising=False)
    monkeypatch.setattr(revisar_rama, "notificar_avatar", lambda msg: avisos.append(msg))

    revisar_rama._ejecutar_main_bloqueado([])
    assert avisos
    assert "muchas publicaciones recientes" not in avisos[0].lower()
    assert "tesseract" in avisos[0].lower() or "ocr" in avisos[0].lower()


# --- E) actualizacion.py detección de parches por SHA en misma versión ---

class _FakeResp:
    def __init__(self, payload: bytes):
        self._buf = io.BytesIO(payload)

    def read(self, n=-1):
        return self._buf.read(n)

    def close(self):
        self._buf.close()


def test_revisor_detecta_parche_misma_version_sha_distinto(tmp_path, monkeypatch):
    (tmp_path / "VERSION").write_text("1.3.4\n", encoding="utf-8")
    (tmp_path / ".gemma_commit").write_text("1111111111111111111111111111111111111111\n", encoding="utf-8")
    monkeypatch.setattr(actualizacion, "actualizacion_remota_bloqueada", lambda raiz: False)

    def fake_pedir(url, accept="*/*"):
        if url.endswith("/VERSION"):
            return _FakeResp(b"1.3.4\n")
        return _FakeResp(
            json.dumps({
                "sha": "2222222222222222222222222222222222222222",
                "commit": {"message": "fix(estabilizacion): parche de prueba"},
            }).encode("utf-8")
        )

    monkeypatch.setattr(actualizacion, "_pedir", fake_pedir)
    rev = actualizacion.Revisor(raiz=tmp_path)
    nuevas = []
    sin_nov = []
    fallos = []
    rev.hay_nueva.connect(lambda v, nov: nuevas.append((v, nov)))
    rev.sin_novedad.connect(lambda: sin_nov.append(True))
    rev.fallo.connect(lambda e: fallos.append(e))
    rev.run()

    assert not fallos
    assert not sin_nov
    assert len(nuevas) == 1
    assert nuevas[0][0] == "1.3.4"
    assert any("parche de prueba" in x for x in nuevas[0][1])


def test_revisor_sin_novedad_misma_version_mismo_sha_o_fallo_red(tmp_path, monkeypatch):
    sha_igual = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    (tmp_path / "VERSION").write_text("1.3.4\n", encoding="utf-8")
    (tmp_path / ".gemma_commit").write_text(sha_igual + "\n", encoding="utf-8")
    monkeypatch.setattr(actualizacion, "actualizacion_remota_bloqueada", lambda raiz: False)

    def fake_pedir_igual(url, accept="*/*"):
        if url.endswith("/VERSION"):
            return _FakeResp(b"1.3.4\n")
        return _FakeResp(json.dumps({"sha": sha_igual, "commit": {"message": "igual"}}).encode("utf-8"))

    monkeypatch.setattr(actualizacion, "_pedir", fake_pedir_igual)
    rev1 = actualizacion.Revisor(raiz=tmp_path)
    sin_nov1, nuevas1 = [], []
    rev1.hay_nueva.connect(lambda v, nov: nuevas1.append((v, nov)))
    rev1.sin_novedad.connect(lambda: sin_nov1.append(True))
    rev1.run()
    assert sin_nov1 == [True] and nuevas1 == []

    def fake_pedir_rate_limit(url, accept="*/*"):
        if url.endswith("/VERSION"):
            return _FakeResp(b"1.3.4\n")
        raise RuntimeError("HTTP 403 rate limit")

    monkeypatch.setattr(actualizacion, "_pedir", fake_pedir_rate_limit)
    rev2 = actualizacion.Revisor(raiz=tmp_path)
    sin_nov2, nuevas2, fallos2 = [], [], []
    rev2.hay_nueva.connect(lambda v, nov: nuevas2.append((v, nov)))
    rev2.sin_novedad.connect(lambda: sin_nov2.append(True))
    rev2.fallo.connect(lambda e: fallos2.append(e))
    rev2.run()
    assert sin_nov2 == [] and nuevas2 == [] and len(fallos2) == 1
    assert "No se pudo verificar" in fallos2[0]
