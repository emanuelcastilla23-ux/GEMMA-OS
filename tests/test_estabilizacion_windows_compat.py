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


# ---------------------------------------------------------------------------
# 6) Lote 2: compatibilidad completa Windows (win32) + macOS (darwin)
# ---------------------------------------------------------------------------


def _eval_qt_guard(ruta_script, plataforma_sim, env_extra=None):
    """Ejecuta solo la guarda de QT_QPA_PLATFORM de un script en un entorno simulado."""
    import ast
    from pathlib import Path

    src = Path(ruta_script).read_text(encoding="utf-8")
    tree = ast.parse(src, filename=ruta_script)
    guard_node = None
    for node in tree.body:
        if isinstance(node, ast.If) and "QT_QPA_PLATFORM" in ast.unparse(node):
            guard_node = node
            break
    assert guard_node is not None, f"No se encontró guarda QT_QPA_PLATFORM en {ruta_script}"
    env_sim = dict(env_extra or {})
    ns = {
        "os": SimpleNamespace(environ=env_sim),
        "sys": SimpleNamespace(platform=plataforma_sim),
    }
    exec(compile(ast.Module(body=[guard_node], type_ignores=[]), ruta_script, "exec"), ns)
    return env_sim


def test_qt_offscreen_solo_linux_headless():
    raiz = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for fn in ("descargar_rama.py", "revisar_rama.py"):
        ruta = os.path.join(raiz, fn)
        for plat in ("win32", "darwin"):
            env_res = _eval_qt_guard(ruta, plat)
            assert "QT_QPA_PLATFORM" not in env_res, f"{fn} no debe fijar offscreen en {plat}"
        assert _eval_qt_guard(ruta, "linux").get("QT_QPA_PLATFORM") == "offscreen"
        assert "QT_QPA_PLATFORM" not in _eval_qt_guard(ruta, "linux", {"DISPLAY": ":0"})
        assert "QT_QPA_PLATFORM" not in _eval_qt_guard(ruta, "linux", {"WAYLAND_DISPLAY": "wayland-0"})


def test_resolver_tesseract_y_tessdata_darwin_homebrew_y_usr_local(monkeypatch):
    for cand in ("/opt/homebrew/bin/tesseract", "/usr/local/bin/tesseract"):
        encontrado = subprocess_compat.resolver_tesseract(
            plataforma="darwin",
            env={"PATH": ""},
            which_fn=lambda _cmd: None,
            es_archivo_fn=lambda p, target=cand: p == target,
        )
        assert encontrado == cand

    for td in ("/opt/homebrew/share/tessdata", "/usr/local/share/tessdata"):
        monkeypatch.setattr(subprocess_compat.os, "listdir", lambda _d: ["spa.traineddata"])
        info = subprocess_compat.resolver_tessdata(
            bin_tesseract="/otro/bin/tesseract",
            plataforma="darwin",
            env={},
            es_dir_fn=lambda d, target=td: d == target,
            es_archivo_fn=lambda p, target=td: p == os.path.join(target, "spa.traineddata"),
        )
        assert info == {"dir": td, "tiene_spa": True}


def test_debate_documento_usa_plataforma_abrir_sin_xdg_open(monkeypatch):
    import debate_documento
    import plataforma

    src = inspect.getsource(debate_documento._abrir)
    assert "xdg-open" not in src
    assert "plataforma.abrir" in src

    abiertos = []
    monkeypatch.delenv("DEBATE_DOC_NO_ABRIR", raising=False)
    monkeypatch.setattr(plataforma, "abrir", lambda ruta: abiertos.append(ruta) or True)
    debate_documento._abrir("/tmp/debate_sintetico.docx")
    assert abiertos == ["/tmp/debate_sintetico.docx"]


def test_cero_os_replace_directo_en_18_archivos():
    from pathlib import Path

    raiz = Path(__file__).resolve().parent.parent
    archivos = (
        "adjuntos_actuaciones.py",
        "bitacora_ejecucion.py",
        "calendario_judicial.py",
        "carpeta_probatoria.py",
        "casos.py",
        "correo_credenciales.py",
        "descargar_rama.py",
        "hud_prompt.py",
        "motor.py",
        "revisar_rama.py",
        "terminos_rama.py",
        "vigilancia_rama.py",
        "avatar.py",
        "companero_pantalla.py",
        "copiloto_audiencia.py",
        "temporizadores.py",
        "ajedrez_cli.py",
        "vigia_ajedrez.py",
    )
    for fn in archivos:
        texto = (raiz / fn).read_text(encoding="utf-8")
        assert "os.replace(" not in texto, f"{fn} aún contiene os.replace("


def test_correo_cola_usa_timeout_y_busy_timeout(tmp_path):
    import correo_cola

    src = inspect.getsource(correo_cola.ColaCorreos._conn)
    assert "timeout=15.0" in src
    assert "PRAGMA busy_timeout = 15000" in src

    cola = correo_cola.ColaCorreos(db_path=str(tmp_path / "cola_test.db"))
    with cola._conn() as c:
        row = c.execute("PRAGMA busy_timeout").fetchone()
        assert int(row[0]) == 15000


def test_escape_osascript_plataforma_y_lanzar():
    import ast
    from pathlib import Path
    import plataforma

    crudo = 'ruta con espacios C:\\dir\\a "comilla"\nsegunda\rlinea'
    esperado = 'ruta con espacios C:\\\\dir\\\\a \\"comilla\\" segunda linea'
    assert plataforma._escapar_osascript(crudo) == esperado

    lanzar_src = (Path(__file__).resolve().parent.parent / "lanzar.pyw").read_text(encoding="utf-8")
    tree = ast.parse(lanzar_src)
    fn_node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_escapar_osascript")
    ns = {}
    exec(compile(ast.Module(body=[fn_node], type_ignores=[]), "lanzar.pyw", "exec"), ns)
    assert ns["_escapar_osascript"](crudo) == esperado


def test_kwargs_subproceso_oculto():
    kw_win = subprocess_compat.kwargs_subproceso_oculto("win32")
    assert "creationflags" in kw_win and kw_win["creationflags"]
    assert subprocess_compat.kwargs_subproceso_oculto("darwin") == {}
    assert subprocess_compat.kwargs_subproceso_oculto("linux") == {}


def test_proceso_activo_y_terminar_proceso_multiplataforma(monkeypatch):
    import plataforma

    assert plataforma.proceso_activo(0) is False
    assert plataforma.proceso_activo(-5) is False
    assert plataforma.proceso_activo("no_pid") is False

    # Linux/darwin: os.kill(pid, 0)
    llamadas_kill = []
    monkeypatch.setattr(plataforma.os, "kill", lambda pid, sig: llamadas_kill.append((pid, sig)))
    assert plataforma.proceso_activo(1234, plataforma="linux") is True
    assert plataforma.proceso_activo(1234, plataforma="darwin") is True
    assert plataforma.terminar_proceso(1234, plataforma="darwin") is True
    assert (1234, 0) in llamadas_kill

    # win32: usa taskkill (nunca os.kill con SIGTERM)
    cmds_win = []
    monkeypatch.setattr(
        plataforma.subprocess,
        "run",
        lambda cmd, **kw: (cmds_win.append((cmd, kw)) or SimpleNamespace(returncode=0, stdout="")),
    )
    assert plataforma.terminar_proceso(5678, forzar=True, plataforma="win32") is True
    assert cmds_win and cmds_win[0][0] == ["taskkill", "/PID", "5678", "/T", "/F"]
    assert "creationflags" in cmds_win[0][1]

    class _ProcFalso:
        pid = 4321

        def __init__(self):
            self.senales = []

        def send_signal(self, sig):
            self.senales.append(sig)

        def terminate(self):
            self.senales.append("terminate")

        def kill(self):
            self.senales.append("kill")

    pf = _ProcFalso()
    assert plataforma.terminar_proceso(pf, plataforma="linux") is True
    assert len(pf.senales) == 1
