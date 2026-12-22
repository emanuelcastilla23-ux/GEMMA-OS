import io
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import ocr_pdf_rama
import revisar_rama


class _FakePixmap:
    def save(self, path):
        Path(path).write_bytes(b"PNG")


class _FakePage:
    def __init__(self, texto=""):
        self._texto = texto

    def get_text(self, mode="text"):
        return self._texto

    def get_pixmap(self, dpi=200):
        return _FakePixmap()


class _FakeDoc:
    def __init__(self, textos):
        self._pages = [_FakePage(t) for t in textos]
        self.closed = False

    def __len__(self):
        return len(self._pages)

    def __getitem__(self, idx):
        return self._pages[idx]

    def close(self):
        self.closed = True


class _FakePyMuPDF:
    def __init__(self, textos):
        self._textos = textos
        self.doc = None

    def open(self, stream=None, filetype=None):
        self.doc = _FakeDoc(self._textos)
        return self.doc


def test_ocr_documento_corto_aplica_ocr(monkeypatch):
    fake = _FakePyMuPDF(["", "", ""])
    llamadas = []

    monkeypatch.setattr(ocr_pdf_rama, "_importar_pymupdf", lambda: fake)
    monkeypatch.setattr(ocr_pdf_rama.shutil, "which", lambda cmd: "/usr/bin/tesseract" if cmd == "tesseract" else None)
    monkeypatch.setattr(ocr_pdf_rama, "_idioma_tesseract", lambda bin_t: "spa")

    def fake_ocr(img_path, bin_t, idioma, timeout=30):
        llamadas.append((Path(img_path).name, timeout))
        return f"texto ocr {len(llamadas)}"

    monkeypatch.setattr(ocr_pdf_rama, "_ocr_imagen", fake_ocr)

    res = ocr_pdf_rama.extraer_texto_pdf(
        b"%PDF-fake-corto",
        max_paginas_ocr=ocr_pdf_rama.MAX_PAGINAS_OCR_CICLO,
        max_segundos_ocr=ocr_pdf_rama.MAX_SEGUNDOS_OCR_CICLO,
        saltar_si_excede_paginas=True,
    )

    assert len(llamadas) == 3
    assert res["ocr_aplicado"] is True
    assert res["paginas_ocr"] == 3
    assert res["ocr_pendiente"] is False
    assert res["ocr_omitido_motivo"] == ""
    assert res["metodo"] == "ocr"
    assert "texto ocr 3" in res["texto"]


def test_ocr_documento_grande_salta_sin_tesseract(monkeypatch):
    fake = _FakePyMuPDF([""] * 56)
    llamadas = []

    monkeypatch.setattr(ocr_pdf_rama, "_importar_pymupdf", lambda: fake)
    monkeypatch.setattr(ocr_pdf_rama.shutil, "which", lambda cmd: "/usr/bin/tesseract" if cmd == "tesseract" else None)
    monkeypatch.setattr(ocr_pdf_rama, "_idioma_tesseract", lambda bin_t: "spa")
    monkeypatch.setattr(ocr_pdf_rama, "_ocr_imagen", lambda *a, **k: llamadas.append(a) or "no debe correr")

    res = ocr_pdf_rama.extraer_texto_pdf(
        b"%PDF-fake-56-paginas",
        max_paginas_ocr=ocr_pdf_rama.MAX_PAGINAS_OCR_CICLO,
        max_segundos_ocr=ocr_pdf_rama.MAX_SEGUNDOS_OCR_CICLO,
        saltar_si_excede_paginas=True,
    )

    assert llamadas == []
    assert res["paginas"] == 56
    assert res["ocr_aplicado"] is False
    assert res["ocr_pendiente"] is True
    assert res["ocr_omitido_motivo"] == "tamano"
    assert res["es_escaneado"] is True


def test_ocr_documento_grande_digital_no_se_salta(monkeypatch):
    texto_digital = "Auto admisorio de prueba con texto embebido suficiente."
    fake = _FakePyMuPDF([texto_digital] * 56)
    llamadas = []

    monkeypatch.setattr(ocr_pdf_rama, "_importar_pymupdf", lambda: fake)
    monkeypatch.setattr(ocr_pdf_rama, "_ocr_imagen", lambda *a, **k: llamadas.append(a) or "")

    res = ocr_pdf_rama.extraer_texto_pdf(
        b"%PDF-fake-56-digital",
        max_paginas_ocr=ocr_pdf_rama.MAX_PAGINAS_OCR_CICLO,
        max_segundos_ocr=ocr_pdf_rama.MAX_SEGUNDOS_OCR_CICLO,
        saltar_si_excede_paginas=True,
    )

    assert llamadas == []
    assert res["paginas"] == 56
    assert res["ocr_pendiente"] is False
    assert res["ocr_omitido_motivo"] == ""
    assert res["metodo"] == "embebido"


def test_ocr_tiempo_agotado_detiene_y_marca_pendiente(monkeypatch):
    fake = _FakePyMuPDF(["", "", "", ""])
    llamadas = []
    reloj = {"t": 100.0}

    monkeypatch.setattr(ocr_pdf_rama, "_importar_pymupdf", lambda: fake)
    monkeypatch.setattr(ocr_pdf_rama.shutil, "which", lambda cmd: "/usr/bin/tesseract" if cmd == "tesseract" else None)
    monkeypatch.setattr(ocr_pdf_rama, "_idioma_tesseract", lambda bin_t: "spa")
    monkeypatch.setattr(ocr_pdf_rama.time, "monotonic", lambda: reloj["t"])

    def fake_ocr(img_path, bin_t, idioma, timeout=30):
        llamadas.append((Path(img_path).name, timeout))
        if len(llamadas) == 1:
            reloj["t"] += 20.0
            return "pagina 1 ok"
        raise subprocess.TimeoutExpired(cmd="tesseract", timeout=timeout)

    monkeypatch.setattr(ocr_pdf_rama, "_ocr_imagen", fake_ocr)

    res = ocr_pdf_rama.extraer_texto_pdf(
        b"%PDF-fake-timeout",
        max_paginas_ocr=10,
        max_segundos_ocr=60,
        saltar_si_excede_paginas=True,
    )

    assert len(llamadas) == 2
    assert res["paginas_ocr"] == 1
    assert res["ocr_pendiente"] is True
    assert res["ocr_omitido_motivo"] == "tiempo"


def test_bitacora_registra_ocr_pendiente_y_no_cachea_en_estado(tmp_path, monkeypatch):
    ruta_bitacora = tmp_path / "bitacora.jsonl"
    ruta_cache = tmp_path / "cache_estados.json"
    fake = _FakePyMuPDF([""] * 56)

    monkeypatch.setattr(ocr_pdf_rama, "_importar_pymupdf", lambda: fake)
    monkeypatch.setattr(ocr_pdf_rama.shutil, "which", lambda cmd: "/usr/bin/tesseract" if cmd == "tesseract" else None)
    monkeypatch.setattr(ocr_pdf_rama, "_idioma_tesseract", lambda bin_t: "spa")
    monkeypatch.setattr(ocr_pdf_rama, "_ocr_imagen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no OCR")))

    orig_reg = revisar_rama.bitacora_ejecucion.registrar

    def reg_tmp(nivel, origen, mensaje, **kwargs):
        kwargs["ruta"] = str(ruta_bitacora)
        return orig_reg(nivel, origen, mensaje, **kwargs)

    monkeypatch.setattr(revisar_rama.bitacora_ejecucion, "registrar", reg_tmp)

    parsed, desde_cache = revisar_rama.leer_estado_pdf_cacheado(
        b"%PDF-fake-estado-56",
        nombre_doc="estado_001.pdf",
        ruta_cache=str(ruta_cache),
    )

    assert desde_cache is False
    assert parsed["ocr_pendiente"] is True
    assert parsed["ocr_omitido_motivo"] == "tamano"
    assert not ruta_cache.exists()

    lineas = [json.loads(ln) for ln in ruta_bitacora.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert any(
        ev.get("evento") == "ocr_pendiente"
        and ev.get("contexto", {}).get("paginas") == 56
        and ev.get("contexto", {}).get("motivo") == "tamano"
        for ev in lineas
    )
