import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import adjuntos_actuaciones
import carpeta_probatoria
import ocr_pdf_rama
import plataforma
import resiliencia
import revisar_rama


class _FakePage:
    def __init__(self, texto=""):
        self._texto = texto

    def get_text(self, _fmt="text"):
        return self._texto

    def get_pixmap(self, dpi=200):
        class _Pix:
            def save(self, ruta):
                Path(ruta).write_bytes(b"png")

        return _Pix()


class _FakeDoc:
    def __init__(self, pages=None, needs_pass=False, is_encrypted=False):
        self._pages = pages or []
        self.needs_pass = needs_pass
        self.is_encrypted = is_encrypted

    def __len__(self):
        return len(self._pages)

    def __getitem__(self, idx):
        return self._pages[idx]

    def close(self):
        pass


class _FakeFitz:
    def __init__(self, doc):
        self._doc = doc

    def open(self, *args, **kwargs):
        return self._doc


@pytest.mark.parametrize(
    "payload,esperado",
    [
        (b"", "sin_texto"),
        (b"<html><body>502 Bad Gateway</body></html>", "invalido"),
        (b"<!DOCTYPE html><html>%PDF-1.4 falso en body</html>", "invalido"),
        (b"%PD", "invalido"),
    ],
)
def test_ocr_rechaza_html_vacio_y_truncado_sin_fallback_cli(tmp_path, monkeypatch, payload, esperado):
    llamado_cli = mock.MagicMock(side_effect=AssertionError("No debe caer al fallback CLI"))
    monkeypatch.setattr(ocr_pdf_rama, "_extraer_con_herramientas_cli", llamado_cli)

    res_bytes = ocr_pdf_rama.extraer_texto_pdf(payload)
    assert res_bytes["metodo"] == esperado
    assert res_bytes["es_escaneado"] is False
    assert res_bytes["texto"] == ""
    llamado_cli.assert_not_called()

    ruta = tmp_path / "falso.pdf"
    ruta.write_bytes(payload)
    res_ruta = ocr_pdf_rama.extraer_texto_pdf(str(ruta))
    assert res_ruta["metodo"] == "invalido"
    assert res_ruta["es_escaneado"] is False
    assert res_ruta["texto"] == ""
    llamado_cli.assert_not_called()


def test_leer_estado_pdf_cacheado_no_cachea_html_ni_cifrado(tmp_path, monkeypatch):
    ruta_cache = tmp_path / "cache_estados.json"
    html_error = b"<html><body>Error 503 del portal judicial con bastante texto basura</body></html>"
    llamado_lector = mock.MagicMock(side_effect=AssertionError("No debe leer bytes no-PDF"))

    parsed, hit = revisar_rama.leer_estado_pdf_cacheado(
        html_error,
        nombre_doc="estado_001.pdf",
        ruta_cache=str(ruta_cache),
        lector_pdf=llamado_lector,
    )
    assert hit is False
    assert parsed.get("error_lectura") is True
    assert not ruta_cache.exists()
    llamado_lector.assert_not_called()

    pdf_cifrado_bytes = b"%PDF-1.4\n%fake encrypted\n"
    parsed_c, hit_c = revisar_rama.leer_estado_pdf_cacheado(
        pdf_cifrado_bytes,
        nombre_doc="estado_002.pdf",
        ruta_cache=str(ruta_cache),
        lector_pdf=lambda _raw: {"texto": "basura cifrada suficientemente larga", "metodo": "cifrado", "es_escaneado": False},
    )
    assert hit_c is False
    assert parsed_c.get("error_lectura") is True
    assert parsed_c.get("error_detalle") == "cifrado"
    if ruta_cache.exists():
        data = json.loads(ruta_cache.read_text(encoding="utf-8"))
        assert data == {}


@pytest.mark.parametrize("flags", [{"needs_pass": True}, {"is_encrypted": True}])
def test_ocr_pdf_cifrado_sin_fallback_cli(monkeypatch, flags):
    doc = _FakeDoc(pages=[_FakePage("texto")], **flags)
    monkeypatch.setattr(ocr_pdf_rama, "_importar_pymupdf", lambda: _FakeFitz(doc))
    llamado_cli = mock.MagicMock(side_effect=AssertionError("No debe caer al fallback CLI"))
    monkeypatch.setattr(ocr_pdf_rama, "_extraer_con_herramientas_cli", llamado_cli)

    res = ocr_pdf_rama.extraer_texto_pdf(b"%PDF-1.4\n%encrypted\n")
    assert res["metodo"] == "cifrado"
    assert res["es_escaneado"] is False
    assert res["texto"] == ""
    llamado_cli.assert_not_called()


@pytest.mark.parametrize(
    "exc",
    [
        TimeoutError("timeout base"),
        subprocess.TimeoutExpired(cmd=["tesseract"], timeout=1),
        resiliencia.ErrorServicioTimeout("timeout resiliencia", servicio="ocr_tesseract"),
    ],
)
def test_ocr_imagen_propaga_timeouts_y_pymupdf_marca_pendiente(tmp_path, monkeypatch, exc):
    img = tmp_path / "pag_1.png"
    img.write_bytes(b"png")

    monkeypatch.setattr(
        ocr_pdf_rama.resiliencia,
        "ejecutar_proceso_auxiliar",
        mock.MagicMock(side_effect=exc),
    )
    with pytest.raises(type(exc)):
        ocr_pdf_rama._ocr_imagen(str(img), "/usr/bin/tesseract", "spa", timeout=1)

    doc = _FakeDoc(pages=[_FakePage("")])
    monkeypatch.setattr(ocr_pdf_rama, "_importar_pymupdf", lambda: _FakeFitz(doc))
    monkeypatch.setattr(ocr_pdf_rama.shutil, "which", lambda _cmd: "/usr/bin/tesseract")
    monkeypatch.setattr(ocr_pdf_rama, "_idioma_tesseract", lambda _bin: "spa")

    res = ocr_pdf_rama.extraer_texto_pdf(b"%PDF-1.4\n%scan\n", max_segundos_ocr=5)
    assert res["ocr_pendiente"] is True
    assert res["ocr_omitido_motivo"] == "tiempo"


@pytest.mark.parametrize("modulo", [adjuntos_actuaciones, carpeta_probatoria])
def test_nombre_seguro_limita_200_bytes_utf8_sin_partir_tildes(modulo):
    nombre = "acción_de_tutela_resolución_" * 15 + "áéíóúñ"
    seguro = modulo._nombre_seguro(nombre)
    codificado = seguro.encode("utf-8")
    assert len(codificado) <= 200
    assert codificado.decode("utf-8") == seguro
    assert seguro != ""


def test_plataforma_notificar_headless_y_errores(monkeypatch):
    monkeypatch.setattr(plataforma, "ES_MAC", False)
    monkeypatch.setattr(plataforma, "ES_WIN", False)
    monkeypatch.setattr(plataforma.shutil, "which", lambda _cmd: "/usr/bin/notify-send")

    # Sin DISPLAY ni WAYLAND_DISPLAY
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/tmp/bus")
    m_run = mock.MagicMock()
    monkeypatch.setattr(plataforma.subprocess, "run", m_run)
    assert plataforma.notificar("T", "C") is False
    m_run.assert_not_called()

    # Con DISPLAY pero sin DBUS_SESSION_BUS_ADDRESS
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    assert plataforma.notificar("T", "C") is False
    m_run.assert_not_called()

    # Entorno gráfico completo: returncode != 0
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/tmp/bus")
    monkeypatch.setattr(plataforma.subprocess, "run", mock.MagicMock(return_value=mock.Mock(returncode=1)))
    assert plataforma.notificar("T", "C") is False

    # TimeoutExpired / FileNotFoundError / OSError
    for exc in (
        subprocess.TimeoutExpired(cmd=["notify-send"], timeout=3),
        FileNotFoundError("notify-send"),
        OSError("dbus error"),
    ):
        monkeypatch.setattr(plataforma.subprocess, "run", mock.MagicMock(side_effect=exc))
        assert plataforma.notificar("T", "C") is False

    # Éxito: returncode == 0
    m_ok = mock.MagicMock(return_value=mock.Mock(returncode=0))
    monkeypatch.setattr(plataforma.subprocess, "run", m_ok)
    assert plataforma.notificar("T", "C") is True
    _, kwargs = m_ok.call_args
    assert kwargs["timeout"] == 3
    assert kwargs["stdout"] == subprocess.DEVNULL
    assert kwargs["stderr"] == subprocess.DEVNULL
