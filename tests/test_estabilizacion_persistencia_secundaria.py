import json
import os
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import casos
import generar_memorial
import memoria
import modo_estudio
import modo_interrogatorio
import reglas_permanentes


CORRUPTOS = [
    ("0b", ""),
    ("truncado", '{"a": '),
    ("null", "null"),
]


def _baks(ruta):
    carpeta = os.path.dirname(ruta) or "."
    nombre = os.path.basename(ruta)
    return sorted(
        f for f in os.listdir(carpeta)
        if f.startswith(nombre + ".corrupt.") and f.endswith(".bak")
    )


# 1) casos.py: casos_meta.json (dict) y eventos.json (list) sin romper tareas.json
def test_casos_meta_inexistente_y_escritura_atomica(tmp_path, monkeypatch):
    ruta_meta = tmp_path / "casos_meta.json"
    monkeypatch.setattr(casos, "RUTA_META", str(ruta_meta))
    assert casos.get_meta("12345")["prioridad"] == "media"
    assert _baks(str(ruta_meta)) == []
    res = casos.set_meta("12345", etapa="Admisión", prioridad="alta")
    assert res["etapa"] == "Admisión"
    assert res["prioridad"] == "alta"
    assert json.loads(ruta_meta.read_text(encoding="utf-8"))["12345"]["etapa"] == "Admisión"


@pytest.mark.parametrize("caso,contenido", CORRUPTOS + [("tipo_erroneo", "[]")])
def test_casos_meta_corrupto_sin_sobrescritura(tmp_path, monkeypatch, caso, contenido):
    ruta_meta = tmp_path / "casos_meta.json"
    ruta_meta.write_text(contenido, encoding="utf-8")
    monkeypatch.setattr(casos, "RUTA_META", str(ruta_meta))

    assert casos.get_meta("12345")["prioridad"] == "media"
    assert len(_baks(str(ruta_meta))) == 1
    assert ruta_meta.read_text(encoding="utf-8") == contenido

    casos.set_meta("12345", etapa="Prueba")
    assert ruta_meta.read_text(encoding="utf-8") == contenido


def test_casos_eventos_inexistente_y_escritura_atomica(tmp_path, monkeypatch):
    ruta_ev = tmp_path / "eventos.json"
    monkeypatch.setattr(casos, "RUTA_EVENTOS", str(ruta_ev))
    assert casos.eventos() == []
    assert _baks(str(ruta_ev)) == []
    ev = casos.evento_add("999", "Audiencia", "2026-12-30")
    assert len(casos.eventos("999")) == 1
    casos.evento_del(ev["id"])
    assert casos.eventos("999") == []


@pytest.mark.parametrize("caso,contenido", CORRUPTOS + [("tipo_erroneo", "{}")])
def test_casos_eventos_corrupto_sin_sobrescritura(tmp_path, monkeypatch, caso, contenido):
    ruta_ev = tmp_path / "eventos.json"
    ruta_ev.write_text(contenido, encoding="utf-8")
    monkeypatch.setattr(casos, "RUTA_EVENTOS", str(ruta_ev))

    assert casos.eventos() == []
    assert len(_baks(str(ruta_ev))) == 1
    assert ruta_ev.read_text(encoding="utf-8") == contenido

    casos.evento_add("999", "NoGuardar", "2026-12-30")
    casos.evento_del("x")
    assert ruta_ev.read_text(encoding="utf-8") == contenido


def test_casos_tareas_no_roto(tmp_path, monkeypatch):
    ruta_t = tmp_path / "tareas.json"
    monkeypatch.setattr(casos, "RUTA_TAREAS", str(ruta_t))
    t = casos.tarea_add("111", "Revisar expediente", "2026-12-28")
    assert len(casos.tareas("111")) == 1
    casos.tarea_toggle(t["id"])
    assert casos.tareas("111")[0]["hecha"] is True
    casos.tarea_del(t["id"])
    assert casos.tareas("111") == []


# 2) reglas_permanentes.py (list) y memoria.py (list)
def test_reglas_inexistente_y_escritura_atomica(tmp_path, monkeypatch):
    ruta = tmp_path / "reglas_permanentes.json"
    monkeypatch.setattr(reglas_permanentes, "RUTA_REGLAS", str(ruta))
    reglas = reglas_permanentes._cargar()
    assert isinstance(reglas, list) and reglas
    assert _baks(str(ruta)) == []
    resp = reglas_permanentes.interceptar_chat("Regla permanente: Responder siempre con precisión")
    assert "Guardé la regla permanente" in resp
    cargadas = json.loads(ruta.read_text(encoding="utf-8"))
    assert len(cargadas) == 2


@pytest.mark.parametrize("caso,contenido", CORRUPTOS + [("tipo_erroneo", "{}")])
def test_reglas_corrupto_sin_sobrescritura(tmp_path, monkeypatch, caso, contenido):
    ruta = tmp_path / "reglas_permanentes.json"
    ruta.write_text(contenido, encoding="utf-8")
    monkeypatch.setattr(reglas_permanentes, "RUTA_REGLAS", str(ruta))

    reglas = reglas_permanentes._cargar()
    assert isinstance(reglas, list) and reglas
    assert len(_baks(str(ruta))) == 1
    assert ruta.read_text(encoding="utf-8") == contenido

    msg_add = reglas_permanentes.interceptar_chat("Regla permanente: No sobrescribir")
    assert "corrupto" in msg_add.lower()
    assert ruta.read_text(encoding="utf-8") == contenido

    msg_del = reglas_permanentes.interceptar_chat("eliminar regla 1")
    assert "corrupto" in msg_del.lower()
    assert ruta.read_text(encoding="utf-8") == contenido


def test_memoria_inexistente_y_escritura_atomica(tmp_path, monkeypatch):
    ruta = tmp_path / "memoria.json"
    monkeypatch.setattr(memoria, "ARCHIVO", str(ruta))
    assert memoria.historial() == []
    assert _baks(str(ruta)) == []
    assert not ruta.exists()
    assert memoria.agregar("user", "hola prueba") is True
    hist = memoria.historial()
    assert len(hist) == 1 and hist[0]["content"] == "hola prueba"
    assert isinstance(json.loads(ruta.read_text(encoding="utf-8")), list)


@pytest.mark.parametrize("caso,contenido", CORRUPTOS + [("tipo_erroneo", "{}")])
def test_memoria_corrupto_sin_sobrescritura(tmp_path, monkeypatch, caso, contenido):
    ruta = tmp_path / "memoria.json"
    ruta.write_text(contenido, encoding="utf-8")
    monkeypatch.setattr(memoria, "ARCHIVO", str(ruta))

    assert memoria.historial() == []
    assert len(_baks(str(ruta))) == 1
    assert ruta.read_text(encoding="utf-8") == contenido

    assert memoria.agregar("user", "no debe pisar") is False
    assert ruta.read_text(encoding="utf-8") == contenido


# 3) generar_memorial.py (dict), modo_estudio.py (dict), modo_interrogatorio.py (dict)
def test_perfil_abogado_inexistente_y_escritura_atomica(tmp_path, monkeypatch):
    ruta = tmp_path / "perfil_abogado.json"
    monkeypatch.setattr(generar_memorial, "RUTA_PERFIL", str(ruta))
    perfil = generar_memorial.cargar_perfil()
    assert perfil["nombre"] == "[NOMBRE SIN REGISTRAR]"
    assert _baks(str(ruta)) == []
    assert isinstance(json.loads(ruta.read_text(encoding="utf-8")), dict)


@pytest.mark.parametrize("caso,contenido", CORRUPTOS + [("tipo_erroneo", "[]")])
def test_perfil_abogado_corrupto_sin_sobrescritura(tmp_path, monkeypatch, caso, contenido):
    ruta = tmp_path / "perfil_abogado.json"
    ruta.write_text(contenido, encoding="utf-8")
    monkeypatch.setattr(generar_memorial, "RUTA_PERFIL", str(ruta))

    perfil = generar_memorial.cargar_perfil()
    assert perfil["nombre"] == "[NOMBRE SIN REGISTRAR]"
    assert len(_baks(str(ruta))) == 1
    assert ruta.read_text(encoding="utf-8") == contenido


def test_modo_estudio_inexistente_y_escritura_atomica(tmp_path, monkeypatch):
    ruta = tmp_path / "estado_estudio.json"
    monkeypatch.setattr(modo_estudio, "RUTA_SESION", str(ruta))
    assert modo_estudio._cargar_sesion() == {"activo": False}
    assert _baks(str(ruta)) == []
    modo_estudio._guardar_sesion({"activo": True, "tema": "Civil"})
    assert modo_estudio._cargar_sesion()["tema"] == "Civil"


@pytest.mark.parametrize("caso,contenido", CORRUPTOS + [("tipo_erroneo", "[]")])
def test_modo_estudio_corrupto_sin_sobrescritura(tmp_path, monkeypatch, caso, contenido):
    ruta = tmp_path / "estado_estudio.json"
    ruta.write_text(contenido, encoding="utf-8")
    monkeypatch.setattr(modo_estudio, "RUTA_SESION", str(ruta))

    assert modo_estudio._cargar_sesion() == {"activo": False}
    assert len(_baks(str(ruta))) == 1
    assert ruta.read_text(encoding="utf-8") == contenido


def test_modo_interrogatorio_inexistente_y_escritura_atomica(tmp_path, monkeypatch):
    ruta = tmp_path / "estado_interrogatorio.json"
    monkeypatch.setattr(modo_interrogatorio, "RUTA_ESTADO", str(ruta))
    est = modo_interrogatorio._cargar_estado()
    assert est["activo"] is False
    assert _baks(str(ruta)) == []
    modo_interrogatorio._guardar_estado({"activo": True, "tema": "Penal", "ronda": 1})
    assert modo_interrogatorio._cargar_estado()["tema"] == "Penal"


@pytest.mark.parametrize("caso,contenido", CORRUPTOS + [("tipo_erroneo", "[]")])
def test_modo_interrogatorio_corrupto_sin_sobrescritura(tmp_path, monkeypatch, caso, contenido):
    ruta = tmp_path / "estado_interrogatorio.json"
    ruta.write_text(contenido, encoding="utf-8")
    monkeypatch.setattr(modo_interrogatorio, "RUTA_ESTADO", str(ruta))

    est = modo_interrogatorio._cargar_estado()
    assert est["activo"] is False
    assert len(_baks(str(ruta))) == 1
    assert ruta.read_text(encoding="utf-8") == contenido


# 4) ui_editorial/temas_ui.py (dict) y ui_editorial/historial_drop.py (dict)
def _asegurar_qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_temas_ui_inexistente_y_escritura_atomica(tmp_path):
    _asegurar_qapp()
    from ui_editorial.temas_ui import GestorTemasHUD

    ruta = tmp_path / "config_ui.json"
    gestor = GestorTemasHUD(ruta_config=str(ruta))
    assert gestor.modo == "nordic"
    assert _baks(str(ruta)) == []
    gestor.set_modo("obsidian")
    assert json.loads(ruta.read_text(encoding="utf-8"))["modo"] == "obsidian"


@pytest.mark.parametrize("caso,contenido", CORRUPTOS + [("tipo_erroneo", "[]")])
def test_temas_ui_corrupto_sin_sobrescritura(tmp_path, caso, contenido):
    _asegurar_qapp()
    from ui_editorial.temas_ui import GestorTemasHUD

    ruta = tmp_path / "config_ui.json"
    ruta.write_text(contenido, encoding="utf-8")
    gestor = GestorTemasHUD(ruta_config=str(ruta))
    assert gestor.modo == "nordic"
    assert len(_baks(str(ruta))) == 1
    assert ruta.read_text(encoding="utf-8") == contenido


def test_historial_drop_inexistente_y_escritura_atomica(tmp_path):
    _asegurar_qapp()
    from ui_editorial.historial_drop import HistorialEditorialHUD

    carpeta = tmp_path / "historial"
    hud = HistorialEditorialHUD(carpeta_historial=str(carpeta))
    assert hud.listar_sesiones() == []
    ruta = hud.guardar_sesion("ses_01", "Prueba", "Auto", [{"texto": "hola"}])
    assert os.path.exists(ruta)
    assert _baks(ruta) == []
    sesiones = hud.listar_sesiones()
    assert len(sesiones) == 1 and sesiones[0]["id"] == "ses_01"


@pytest.mark.parametrize("caso,contenido", CORRUPTOS + [("tipo_erroneo", "[]")])
def test_historial_drop_corrupto_sin_sobrescritura(tmp_path, caso, contenido):
    _asegurar_qapp()
    from ui_editorial.historial_drop import HistorialEditorialHUD

    carpeta = tmp_path / "historial"
    carpeta.mkdir()
    ruta = carpeta / "bad_01.json"
    ruta.write_text(contenido, encoding="utf-8")
    hud = HistorialEditorialHUD(carpeta_historial=str(carpeta))
    assert hud.listar_sesiones() == []
    assert len(_baks(str(ruta))) >= 1
    assert ruta.read_text(encoding="utf-8") == contenido
