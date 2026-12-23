import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
import pytest

from ui_editorial.historial_drop import HistorialEditorialHUD, _validar_sesion_id
from ui_editorial.ventana import (
    EditorialAvatarWindow,
    _LEGADO_MARCADOR,
    _LEGADO_SESION_ID,
    _generar_titulo_sesion,
)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _crear_ventana(tmp_path: Path, legacy_entries=None):
    hist_path = tmp_path / "historial_chat.json"
    hist_dir = tmp_path / "historial"
    theme_path = tmp_path / "tema.json"
    if legacy_entries is not None:
        hist_path.write_text(json.dumps(legacy_entries, ensure_ascii=False), encoding="utf-8")
    win = EditorialAvatarWindow(
        history_path=str(hist_path),
        engines=[("auto", "Auto"), ("codex", "Codex")],
        history_dir=str(hist_dir),
        theme_path=str(theme_path),
    )
    return win, hist_path, hist_dir


def test_generar_titulo_sesion_limpio_y_truncado():
    assert _generar_titulo_sesion("   ") == "Consulta"
    assert _generar_titulo_sesion("  Hola\n\tmundo   jurídico! ") == "Hola mundo jurídico!"
    largo = "Elaborar memorial de impulso procesal urgente para revisión del despacho judicial"
    titulo = _generar_titulo_sesion(largo, max_len=48)
    assert titulo.endswith("…")
    assert len(titulo) <= 49
    assert not titulo[:-1].endswith(" ")


def test_validar_sesion_id_bloquea_path_traversal():
    assert _validar_sesion_id("abc_123-XYZ") == "abc_123-XYZ"
    for invalido in ("", "../secret", "a/b", "a\\b", "..", "id con espacios", "a.json"):
        assert _validar_sesion_id(invalido) is None


def test_inicio_vacio_y_migracion_unica_sin_duplicados(qapp, tmp_path):
    legacy = [
        {"role": "user", "text": "Consulta previa de prueba", "source": "auto"},
        {"role": "assistant", "text": "Respuesta previa de prueba", "source": "auto"},
    ]
    win, hist_path, hist_dir = _crear_ventana(tmp_path, legacy_entries=legacy)
    try:
        # Arranque siempre vacío
        assert win._messages == []
        assert win._session_title == "Nueva sesión"
        # historial_chat.json intacto
        assert hist_path.exists()
        assert json.loads(hist_path.read_text(encoding="utf-8")) == legacy
        # Migrada una sola vez como "Historial anterior"
        sesiones = win.history.listar_sesiones(100)
        assert len(sesiones) == 1
        assert sesiones[0]["id"] == _LEGADO_SESION_ID
        assert sesiones[0]["titulo"] == "Historial anterior"
        assert len(sesiones[0]["mensajes"]) == 2
        assert (hist_dir / _LEGADO_MARCADOR).exists()

        # Re-ejecutar migración no duplica
        assert win._restore_legacy_history() is False
        assert len(win.history.listar_sesiones(100)) == 1

        # Incluso si se elimina la sesión migrada, no se vuelve a importar
        assert win._delete_session(_LEGADO_SESION_ID) is True
        assert win.history.listar_sesiones(100) == []
        assert win._restore_legacy_history() is False
        assert win.history.listar_sesiones(100) == []
    finally:
        win.close()


def test_auto_titulo_y_ciclo_crear_cargar_eliminar(qapp, tmp_path):
    win, _hist_path, hist_dir = _crear_ventana(tmp_path)
    try:
        hud: HistorialEditorialHUD = win.history
        # Primera sesión con título automático al enviar primer mensaje
        sid1 = win._session_id
        win.append_user("Redactar petición de copias del expediente ficticio")
        assert win._session_title.startswith("Redactar petición de copias")
        assert len(win._session_title) <= 49

        # Nueva sesión vacía
        win._new_session()
        sid2 = win._session_id
        assert sid2 != sid1
        assert win._messages == []
        assert win._session_title == "Nueva sesión"

        # Segunda sesión
        win.append_user("Resumen ejecutivo de términos inventados")
        assert win._session_title == "Resumen ejecutivo de términos inventados"
        assert len(hud.listar_sesiones(100)) == 2

        # Cargar primera sesión
        win._load_session(sid1)
        assert win._session_id == sid1
        assert len(win._messages) == 1
        assert "copias del expediente ficticio" in win._messages[0]["texto"]

        # Intento de path traversal no elimina nada fuera de historial/
        externo = tmp_path / "externo.json"
        externo.write_text("{}", encoding="utf-8")
        assert hud.eliminar_sesion("../externo") is False
        assert externo.exists()

        # Eliminar sesión activa pasa a una nueva sesión vacía
        assert win._delete_session(sid1) is True
        assert win._session_id != sid1
        assert win._messages == []
        assert win._session_title == "Nueva sesión"
        assert not (hist_dir / f"{sid1}.json").exists()
        assert len(hud.listar_sesiones(100)) == 1
    finally:
        win.close()


def test_gemma_ui_y_ui_html_incluyen_barra_lateral():
    raiz = Path(__file__).resolve().parent.parent
    html = (raiz / "gemma_ui.html").read_text(encoding="utf-8")
    py = (raiz / "ui_html.py").read_text(encoding="utf-8")
    for token in (
        'id="chatSidebar"',
        'id="sidebarNewChatBtn"',
        'id="sidebarSearchInput"',
        'id="sidebarChatList"',
        "toggleSidebarHistorial",
        "eliminar_sesion",
    ):
        assert token in html
    assert 'elif accion == "eliminar_sesion":' in py
    assert "def _push_historial(self):" in py
