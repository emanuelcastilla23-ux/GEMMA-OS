"""Pruebas del acceso directo unificado en Windows y experiencia 100% cero-terminal."""

from pathlib import Path
from unittest.mock import patch

import actualizacion

RAIZ = Path(__file__).resolve().parent.parent


def test_crear_accesos_ps1_usa_pythonw_sin_wscript_y_borra_previo():
    ps1 = (RAIZ / "instalador" / "crear_accesos.ps1").read_text(encoding="utf-8")
    assert "wscript.exe" not in ps1.lower()
    assert "lanzar_gemma.vbs" not in ps1.lower()
    assert "Remove-Item" in ps1
    assert "GEMMA OS.lnk" in ps1
    assert ".venv\\Scripts\\pythonw.exe" in ps1
    assert "venv\\Scripts\\pythonw.exe" in ps1
    assert "-X utf8" in ps1
    assert """'-X utf8 "' + $Lanzador + '"'""" in ps1
    assert "$s.WorkingDirectory = $Raiz" in ps1


def test_install_ps1_e_instalar_windows_bat_delegan_sin_wscript():
    install_ps1 = (RAIZ / "install.ps1").read_text(encoding="utf-8")
    instalar_bat = (RAIZ / "instalar_windows.bat").read_text(encoding="utf-8", errors="ignore")

    assert "crear_accesos.ps1" in install_ps1
    assert "wscript.exe" not in install_ps1.lower()
    assert "Arguments = '-X utf8 lanzar.pyw'" not in install_ps1

    assert "crear_accesos.ps1" in instalar_bat
    assert "wscript.exe" not in instalar_bat.lower()
    assert "lanzar_gemma.vbs" not in instalar_bat.lower()


def test_actualizacion_repara_accesos_solo_en_win32(tmp_path):
    script_dir = tmp_path / "instalador"
    script_dir.mkdir(parents=True)
    script = script_dir / "crear_accesos.ps1"
    script.write_text("# stub\n", encoding="utf-8")

    # En Linux es no-op y no invoca Popen
    with patch.object(actualizacion.sys, "platform", "linux"):
        with patch.object(actualizacion.subprocess, "Popen") as mock_popen:
            assert actualizacion.reparar_accesos_windows(tmp_path) is False
            mock_popen.assert_not_called()

    # En Windows invoca powershell de forma no bloqueante con CREATE_NO_WINDOW
    with patch.object(actualizacion.sys, "platform", "win32"):
        with patch.object(actualizacion.subprocess, "Popen") as mock_popen:
            assert actualizacion.reparar_accesos_windows(tmp_path) is True
            mock_popen.assert_called_once()
            cmd, kwargs = mock_popen.call_args.args[0], mock_popen.call_args.kwargs
            assert cmd[0] == "powershell"
            assert "-ExecutionPolicy" in cmd and "Bypass" in cmd
            assert str(script.resolve()) in cmd
            assert kwargs.get("creationflags") == getattr(
                actualizacion.subprocess, "CREATE_NO_WINDOW", 0x08000000
            )


def test_actualizacion_comando_seguro_con_espacios(tmp_path):
    raiz_esp = tmp_path / "Users" / "Nombre Apellido" / "GEMMA-OS"
    script = raiz_esp / "instalador" / "crear_accesos.ps1"
    script.parent.mkdir(parents=True)
    script.write_text("# stub\n", encoding="utf-8")

    cmd = actualizacion._construir_comando_reparar_accesos(raiz_esp)
    assert cmd is not None
    assert cmd == [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script.resolve()),
    ]


def test_docs_cero_terminal_windows():
    bat_path = RAIZ / "docs" / "Instalar_GEMMA_OS.bat"
    assert bat_path.is_file()
    bat_txt = bat_path.read_text(encoding="utf-8")
    assert "https://github.com/emanuelcastilla23-ux/GEMMA-OS" in bat_txt
    assert "https://raw.githubusercontent.com/emanuelcastilla23-ux/GEMMA-OS" in bat_txt
    assert "ExecutionPolicy Bypass" in bat_txt
    assert "crear_accesos.ps1" in bat_txt

    index_html = (RAIZ / "docs" / "index.html").read_text(encoding="utf-8")
    app_js = (RAIZ / "docs" / "app.js").read_text(encoding="utf-8")

    assert 'href="Instalar_GEMMA_OS.bat"' in index_html
    assert 'download="Instalar_GEMMA_OS.bat"' in index_html
    assert "Descargar instalador para Windows" in index_html
    assert "SmartScreen" in index_html

    # En la sección Windows de app.js no deben aparecer comandos de terminal
    win_start = app_js.index("windows: {")
    win_end = app_js.index("};", win_start)
    win_block = app_js[win_start:win_end]
    assert "git clone" not in win_block
    assert "pythonw.exe -X utf8" not in win_block
    assert "cmd3" not in win_block
    assert "directDownload: true" in win_block
