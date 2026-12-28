"""Pruebas unitarias de compatibilidad Windows (Bloque A: OCR sin Poppler + Runtime limpio).

100% mocks / tmp_path, sin red ni datos personales.
"""

import inspect
import os
from types import SimpleNamespace

import adjuntos
import ocr_pdf_rama
import resiliencia
import subprocess_compat
import themis_base
import vigilancia_rama


def _crear_pdf_texto(ruta, texto):
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.insert_text((36, 72), texto, fontsize=14)
    doc.save(str(ruta))
    doc.close()


def _crear_pdf_sin_texto(ruta):
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.draw_rect((20, 20, 380, 280), color=(0, 0, 0), fill=(0.95, 0.95, 0.95))
    doc.save(str(ruta))
    doc.close()


# ---------------------------------------------------------------------------
# 1) subprocess_compat.resolver_tesseract() y resolver_tessdata()
# ---------------------------------------------------------------------------


def test_resolver_tesseract_windows_rutas_estandar_y_env(tmp_path):
    # Program Files
    pf_exe = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    encontrado_pf = subprocess_compat.resolver_tesseract(
        plataforma="win32",
        env={"PATH": ""},
        which_fn=lambda _cmd: None,
        es_archivo_fn=lambda p: p == pf_exe,
    )
    assert encontrado_pf == pf_exe

    # LOCALAPPDATA
    local = str(tmp_path / "Local")
    local_exe = os.path.join(local, "Programs", "Tesseract-OCR", "tesseract.exe")
    encontrado_local = subprocess_compat.resolver_tesseract(
        plataforma="win32",
        env={"PATH": "", "LOCALAPPDATA": local},
        which_fn=lambda _cmd: None,
        es_archivo_fn=lambda p: p == local_exe,
    )
    assert encontrado_local == local_exe

    # TESSERACT_CMD tiene prioridad sobre PATH y rutas estándar
    custom_exe = str(tmp_path / "custom_tesseract.exe")
    with open(custom_exe, "wb") as f:
        f.write(b"fake")
    encontrado_env = subprocess_compat.resolver_tesseract(
        plataforma="win32",
        env={"PATH": "", "TESSERACT_CMD": custom_exe},
        which_fn=lambda _cmd: "/usr/bin/tesseract",
    )
    assert encontrado_env == custom_exe


def test_resolver_tesseract_linux_no_usa_rutas_windows():
    assert (
        subprocess_compat.resolver_tesseract(
            plataforma="linux",
            env={"PATH": ""},
            which_fn=lambda _cmd: None,
            es_archivo_fn=lambda _p: True,
        )
        is None
    )
    assert (
        subprocess_compat.resolver_tesseract(
            plataforma="linux",
            env={"PATH": "/usr/bin"},
            which_fn=lambda cmd: "/usr/bin/tesseract" if cmd == "tesseract" else None,
        )
        == "/usr/bin/tesseract"
    )


def test_resolver_tessdata_prefiere_spa_local_en_windows(tmp_path):
    bin_fake = tmp_path / "Program Files" / "Tesseract-OCR" / "tesseract.exe"
    sys_td = tmp_path / "Program Files" / "Tesseract-OCR" / "tessdata"
    usr_td = tmp_path / "Local" / "Tesseract-OCR" / "tessdata"
    sys_td.mkdir(parents=True)
    usr_td.mkdir(parents=True)
    (sys_td / "eng.traineddata").write_bytes(b"eng")
    (usr_td / "spa.traineddata").write_bytes(b"spa")

    info = subprocess_compat.resolver_tessdata(
        bin_tesseract=str(bin_fake),
        plataforma="win32",
        env={"LOCALAPPDATA": str(tmp_path / "Local")},
    )
    assert info == {"dir": str(usr_td), "tiene_spa": True}

    env_tess = subprocess_compat.entorno_tesseract(
        bin_tesseract=str(bin_fake),
        plataforma="win32",
        env={"LOCALAPPDATA": str(tmp_path / "Local")},
    )
    assert env_tess is not None
    assert env_tess["TESSDATA_PREFIX"] == str(usr_td)


# ---------------------------------------------------------------------------
# 2) ocr_pdf_rama.py: render PyMuPDF cuando falta pdftoppm + binario resuelto
# ---------------------------------------------------------------------------


def test_ocr_pdf_rama_cli_renderiza_con_pymupdf_sin_pdftoppm(tmp_path, monkeypatch):
    pdf_path = tmp_path / "escaneado.pdf"
    _crear_pdf_sin_texto(pdf_path)

    bin_resuelto = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    llamadas = []

    monkeypatch.setattr(ocr_pdf_rama.shutil, "which", lambda _cmd: None)
    monkeypatch.setattr(ocr_pdf_rama, "_resolver_tesseract", lambda: bin_resuelto)
    monkeypatch.setattr(ocr_pdf_rama, "_idioma_tesseract", lambda _b: "spa")

    def fake_exec(cmd, **kwargs):
        llamadas.append(cmd)
        if cmd[0] == bin_resuelto:
            assert os.path.isfile(cmd[1]) and cmd[1].endswith(".png")
            return SimpleNamespace(returncode=0, stdout="Texto reconocido por OCR sintetico", stderr="")
        raise AssertionError(f"Comando inesperado: {cmd}")

    monkeypatch.setattr(ocr_pdf_rama.resiliencia, "ejecutar_proceso_auxiliar", fake_exec)

    res = ocr_pdf_rama._extraer_con_herramientas_cli(
        str(pdf_path),
        es_bytes=False,
        max_paginas_ocr=3,
        dpi=100,
        min_chars_pagina=25,
        habilitar_ocr=True,
    )
    assert res["ocr_aplicado"] is True
    assert res["paginas_ocr"] == 1
    assert "Texto reconocido por OCR sintetico" in res["texto"]
    assert res["ocr_omitido_motivo"] == ""
    assert llamadas and llamadas[0][0] == bin_resuelto


# ---------------------------------------------------------------------------
# 3) vigilancia_rama.py: sin xdg-open directo (usa plataforma.abrir)
# ---------------------------------------------------------------------------


def test_vigilancia_rama_usa_plataforma_abrir_sin_xdg_open(monkeypatch):
    src = inspect.getsource(vigilancia_rama._abrir_excel_si_escritorio)
    assert "xdg-open" not in src
    assert "plataforma.abrir" in src

    abiertos = []
    monkeypatch.delenv("AVATAR_SIN_GUI", raising=False)
    monkeypatch.setattr(vigilancia_rama.plataforma, "abrir", lambda ruta: abiertos.append(ruta) or True)
    vigilancia_rama._abrir_excel_si_escritorio("/tmp/reporte_sintetico.xlsx")
    assert abiertos == ["/tmp/reporte_sintetico.xlsx"]


# ---------------------------------------------------------------------------
# 4) resiliencia.py: taskkill /F /T /PID en Windows
# ---------------------------------------------------------------------------


def test_resiliencia_terminar_proceso_windows_usa_taskkill(monkeypatch):
    comandos = []

    class _ProcFalso:
        pid = 4321

        def __init__(self):
            self.killed = False

        def kill(self):
            self.killed = True

        def communicate(self, timeout=None):
            return ("", "")

    proc = _ProcFalso()
    monkeypatch.setattr(resiliencia.os, "name", "nt")
    monkeypatch.setattr(resiliencia.sys, "platform", "win32")

    def fake_run(cmd, **kwargs):
        comandos.append((cmd, kwargs))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(resiliencia.subprocess, "run", fake_run)
    resiliencia._terminar_grupo_proceso(proc)

    assert len(comandos) == 1
    cmd, kwargs = comandos[0]
    assert cmd == ["taskkill", "/F", "/T", "/PID", "4321"]
    assert kwargs.get("timeout", 0) > 0
    assert "creationflags" in kwargs
    assert proc.killed is False


def test_resiliencia_terminar_proceso_windows_fallback_kill(monkeypatch):
    class _ProcFalso:
        pid = 9876

        def __init__(self):
            self.killed = False

        def kill(self):
            self.killed = True

        def communicate(self, timeout=None):
            return ("", "")

    proc = _ProcFalso()
    monkeypatch.setattr(resiliencia.os, "name", "nt")
    monkeypatch.setattr(resiliencia.sys, "platform", "win32")
    monkeypatch.setattr(
        resiliencia.subprocess,
        "run",
        lambda *a, **k: (_ for _ in ()).throw(FileNotFoundError("taskkill no existe")),
    )
    resiliencia._terminar_grupo_proceso(proc)
    assert proc.killed is True


# ---------------------------------------------------------------------------
# 5) themis_base.py y adjuntos.py: fallback PyMuPDF sin pdftotext / pdftoppm
# ---------------------------------------------------------------------------


def test_themis_base_extrae_pdf_con_pymupdf_sin_pdftotext(tmp_path, monkeypatch):
    pdf_path = tmp_path / "norma.pdf"
    _crear_pdf_texto(pdf_path, "Articulo 1 prueba de extraccion PyMuPDF en themis_base.")
    datos = pdf_path.read_bytes()

    monkeypatch.setattr(themis_base.shutil, "which", lambda _cmd: None)
    texto = themis_base._pdf_a_texto(datos)
    assert "Articulo 1 prueba de extraccion PyMuPDF" in texto


def test_adjuntos_extrae_texto_y_imagenes_con_pymupdf_sin_poppler(tmp_path, monkeypatch):
    pdf_path = tmp_path / "doc.pdf"
    _crear_pdf_texto(pdf_path, "Contenido sintetico de prueba suficientemente largo para umbral de adjuntos.")

    monkeypatch.setattr(adjuntos.shutil, "which", lambda _cmd: None)

    texto = adjuntos.texto_pdf(str(pdf_path))
    assert texto is not None
    assert "Contenido sintetico de prueba" in texto

    out_dir = tmp_path / "imgs"
    out_dir.mkdir()
    imagenes, nota = adjuntos.pdf_a_imagenes(str(pdf_path), str(out_dir), max_paginas=3)
    assert len(imagenes) == 1
    assert os.path.isfile(imagenes[0])
    assert nota == ""

    data_url = adjuntos._pdf_a_data_url(str(pdf_path))
    assert data_url.startswith("data:image/png;base64,")
