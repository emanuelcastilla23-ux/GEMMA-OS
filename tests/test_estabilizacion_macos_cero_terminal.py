from pathlib import Path
import json
import os
import subprocess
import sys

import pytest


RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

import actualizacion  # noqa: E402


MACOS_SCRIPTS = [
    RAIZ / "docs" / "Instalar_GEMMA_OS_macOS.command",
    RAIZ / "instalador" / "instalar_macos.sh",
    RAIZ / "instalador" / "crear_app_macos.sh",
]


@pytest.mark.parametrize("script", MACOS_SCRIPTS, ids=lambda p: p.name)
def test_scripts_macos_existen_son_ejecutables_y_pasan_bash_n(script):
    assert script.is_file(), f"Falta {script}"
    assert os.access(script, os.X_OK), f"No es ejecutable: {script}"
    res = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, timeout=15)
    assert res.returncode == 0, f"Error de sintaxis en {script.name}: {res.stderr}"


def test_scripts_macos_entrecomillan_rutas_y_siembran_commit():
    crear = (RAIZ / "instalador" / "crear_app_macos.sh").read_text(encoding="utf-8")
    instalar = (RAIZ / "instalador" / "instalar_macos.sh").read_text(encoding="utf-8")
    cmd = (RAIZ / "docs" / "Instalar_GEMMA_OS_macOS.command").read_text(encoding="utf-8")

    # Tolerancia a espacios en HOME y rutas de instalación
    assert '"$HOME/Applications"' in crear or 'APP_DIR="$HOME/Applications"' in crear
    assert 'exec "\\$PY_BIN" -X utf8 "\\$RAIZ/lanzar.pyw"' in crear
    assert "assets/gemma_os.icns" in crear
    assert "Contents/Info.plist" in crear or 'INFO_PLIST="$CONTENTS_DIR/Info.plist"' in crear
    assert '"$DEST"' in instalar
    assert '"$TMP_SCRIPT"' in cmd

    # Siembra de .gemma_commit y HTTPS sin git obligatorio
    assert ".gemma_commit" in instalar
    assert "commits/${RAMA}" in instalar or "commits/main" in instalar
    assert 'encoding="utf-8"' in instalar
    assert "crear_app_macos.sh" in instalar
    assert "https://raw.githubusercontent.com/emanuelcastilla23-ux/GEMMA-OS/main/instalador/instalar_macos.sh" in cmd


def test_crear_app_macos_genera_bundle_en_rutas_con_espacios(tmp_path):
    fake_home = tmp_path / "Mi Usuario Mac"
    fake_repo = tmp_path / "GEMMA OS Instalado"
    (fake_repo / "assets").mkdir(parents=True)
    (fake_repo / "assets" / "gemma_os.icns").write_bytes(b"icns-dummy")
    (fake_repo / "lanzar.pyw").write_text("# dummy\n", encoding="utf-8")

    env = os.environ.copy()
    env["HOME"] = str(fake_home)
    script = RAIZ / "instalador" / "crear_app_macos.sh"
    res = subprocess.run(
        ["bash", str(script), str(fake_repo)],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert res.returncode == 0, res.stderr

    bundle = fake_home / "Applications" / "GEMMA OS.app"
    plist = bundle / "Contents" / "Info.plist"
    launcher = bundle / "Contents" / "MacOS" / "GEMMA_OS"
    icon = bundle / "Contents" / "Resources" / "gemma_os.icns"

    assert plist.is_file()
    assert launcher.is_file()
    assert os.access(launcher, os.X_OK)
    assert icon.is_file()
    assert icon.read_bytes() == b"icns-dummy"

    plist_text = plist.read_text(encoding="utf-8")
    assert "<string>GEMMA_OS</string>" in plist_text
    assert "<string>gemma_os</string>" in plist_text

    launcher_text = launcher.read_text(encoding="utf-8")
    assert str(fake_repo) in launcher_text
    assert 'exec "$PY_BIN" -X utf8 "$RAIZ/lanzar.pyw"' in launcher_text
    assert subprocess.run(["bash", "-n", str(launcher)], capture_output=True, timeout=15).returncode == 0


def test_actualizacion_repara_app_macos_en_darwin(tmp_path, monkeypatch):
    script = tmp_path / "instalador" / "crear_app_macos.sh"
    script.parent.mkdir(parents=True)
    script.write_text("#!/usr/bin/env bash\n", encoding="utf-8")

    monkeypatch.setattr(sys, "platform", "darwin")
    llamadas = []

    def fake_popen(cmd, **kwargs):
        llamadas.append((cmd, kwargs))

    monkeypatch.setattr(actualizacion.subprocess, "Popen", fake_popen)
    assert actualizacion.reparar_app_macos(tmp_path) is True
    assert len(llamadas) == 1
    assert llamadas[0][0] == ["bash", str(script.resolve()), str(tmp_path.resolve())]


def test_actualizacion_no_repara_app_macos_fuera_de_darwin(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert actualizacion.reparar_app_macos(tmp_path) is False


def test_limpieza_windows_sin_vbs_ni_choice():
    assert not (RAIZ / "instalador" / "lanzar_gemma.vbs").exists()
    bat = (RAIZ / "instalar_windows.bat").read_text(encoding="utf-8", errors="ignore")
    assert "choice " not in bat.lower()
    assert "lanzar.pyw" in bat


def test_docs_cero_terminal_windows_y_macos():
    html = (RAIZ / "docs" / "index.html").read_text(encoding="utf-8")
    js = (RAIZ / "docs" / "app.js").read_text(encoding="utf-8")
    ver = json.loads((RAIZ / "docs" / "version.json").read_text(encoding="utf-8"))

    assert ver["version"] == "1.3.5"

    # Pestaña inicial Windows, macOS al lado, sin terminal como principal
    assert 'class="os-tab is-active" role="tab" aria-selected="true" data-os="windows"' in html
    assert 'data-os="macos"' in html
    assert 'id="win-download-btn" href="Instalar_GEMMA_OS.bat" download="Instalar_GEMMA_OS.bat"' in html
    assert 'id="mac-download-btn" href="Instalar_GEMMA_OS_macOS.command" download="Instalar_GEMMA_OS_macOS.command"' in html
    assert "Descargar instalador para macOS" in html
    assert "Gatekeeper" in html
    assert "clic derecho → Abrir" in html

    # Cero comandos de terminal prohibidos en docs/ para Windows y macOS
    for prohibido in ("git clone", "curl ", "pythonw.exe -X utf8", "./instalar_mac.command"):
        assert prohibido not in html, f"Comando prohibido en docs/index.html: {prohibido}"
        assert prohibido not in js, f"Comando prohibido en docs/app.js: {prohibido}"
