import io
import json
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import terminos_rama
import ui_html
import vigilancia_fondo
import vigilancia_rama


def test_cargar_terminos_corrupto_respalda_y_no_sobrescribe(tmp_path, monkeypatch):
    ruta = tmp_path / "terminos.json"
    contenido = "{corrupto_json"
    ruta.write_text(contenido, encoding="utf-8")

    monkeypatch.setattr(terminos_rama, "RUTA_TERMINOS", str(ruta))
    monkeypatch.setattr(terminos_rama, "CARPETA_SALIDA", str(tmp_path / "out"))

    data = terminos_rama.cargar_terminos()
    assert isinstance(data, dict)
    assert data.get("terminos") == []
    assert terminos_rama.ultima_lectura_fallida() is True

    respaldos = list(tmp_path.glob("terminos.json.corrupt.*.bak"))
    assert len(respaldos) == 1
    assert respaldos[0].read_text(encoding="utf-8") == contenido

    import gestion_radicados
    monkeypatch.setattr(gestion_radicados, "radicados_activos", lambda: {"13001310300120260000100"})
    with patch.object(terminos_rama, "guardar_terminos") as mock_guardar:
        prox, todos = terminos_rama.evaluar_alertas(umbral_dias=2, persistir=True)
        assert prox == []
        assert todos == []
        mock_guardar.assert_not_called()

    # El archivo corrupto original sigue intacto (no sobrescrito con {"terminos": []})
    assert ruta.read_text(encoding="utf-8") == contenido


def test_cargar_terminos_no_dict_y_terminos_no_lista(tmp_path, monkeypatch):
    ruta = tmp_path / "terminos.json"
    monkeypatch.setattr(terminos_rama, "RUTA_TERMINOS", str(ruta))

    # Caso 1: JSON es lista, no dict
    ruta.write_text(json.dumps([{"id": "1"}]), encoding="utf-8")
    res = terminos_rama.cargar_terminos()
    assert isinstance(res, dict) and res.get("terminos") == []
    assert terminos_rama.ultima_lectura_fallida() is True

    # Caso 2: JSON es dict pero "terminos" no es lista
    ruta.write_text(json.dumps({"terminos": "invalido"}), encoding="utf-8")
    res2 = terminos_rama.cargar_terminos()
    assert isinstance(res2, dict) and res2.get("terminos") == []
    assert terminos_rama.ultima_lectura_fallida() is True

    respaldos = list(tmp_path.glob("terminos.json.corrupt.*.bak"))
    assert len(respaldos) == 2


def test_cargar_terminos_vacio_sin_respaldo_inutil(tmp_path, monkeypatch):
    ruta = tmp_path / "terminos.json"
    ruta.write_text("", encoding="utf-8")
    monkeypatch.setattr(terminos_rama, "RUTA_TERMINOS", str(ruta))

    res = terminos_rama.cargar_terminos()
    assert res.get("terminos") == []
    assert terminos_rama.ultima_lectura_fallida() is True
    assert list(tmp_path.glob("terminos.json.corrupt.*.bak")) == []


def test_recopilar_alertas_incluye_vencidos_y_proximos(monkeypatch):
    proximos = [
        {
            "id": "t-prox",
            "radicado": "13001310300120260000100",
            "proceso": "Proceso Próximo",
            "fecha_vencimiento": "2026-12-24",
            "dias_restantes": 1,
            "estado": "activo",
            "semaforo": "rojo",
        }
    ]
    todos = proximos + [
        {
            "id": "t-venc",
            "radicado": "13001310300120260000200",
            "proceso": "Proceso Vencido",
            "fecha_vencimiento": "2026-12-20",
            "dias_restantes": -2,
            "estado": "activo",
            "semaforo": "vencido",
        },
        {
            "id": "t-verde",
            "radicado": "13001310300120260000300",
            "proceso": "Proceso Lejano",
            "fecha_vencimiento": "2027-02-01",
            "dias_restantes": 20,
            "estado": "activo",
            "semaforo": "verde",
        },
    ]
    monkeypatch.setattr(
        vigilancia_rama.terminos_rama,
        "evaluar_alertas",
        lambda umbral_dias=2, persistir=True: (proximos, todos),
    )

    ok, alertas, devueltos = vigilancia_rama._recopilar_alertas_terminos(persistir=False)
    assert ok is True
    assert len(devueltos) == 3
    joined = "\n".join(alertas)
    assert "Proceso Vencido" in joined
    assert "Proceso Próximo" in joined
    assert "Proceso Lejano" not in joined
    assert "Proceso Vencido" in alertas[0]


def test_ciclo_vigilancia_no_descarta_terminos_con_parciales_ni_no_confirmados(tmp_path, monkeypatch):
    ruta_estado = tmp_path / "estado_vigilancia.json"
    ruta_alerta = tmp_path / "alerta_vigilancia.txt"
    ruta_lock = tmp_path / "vigilancia.lock"
    monkeypatch.setattr(vigilancia_rama, "RUTA_ESTADO", str(ruta_estado))
    monkeypatch.setattr(vigilancia_rama, "RUTA_ALERTA", str(ruta_alerta))
    monkeypatch.setattr(vigilancia_rama, "RUTA_LOCK", str(ruta_lock))
    monkeypatch.setattr(vigilancia_rama, "_ejecutar_script", lambda *a, **k: (True, ""))
    monkeypatch.setattr(
        vigilancia_rama,
        "cargar_procesos",
        lambda: [
            {
                "radicado": "13001310300120260000100",
                "nombre": "Proceso Parcial",
                "activo": True,
                "estado_consulta": "revision_parcial",
                "detalle_estado": "Consulta parcial",
            }
        ],
    )
    monkeypatch.setattr(
        vigilancia_rama,
        "construir_procesos_no_confirmados",
        lambda procs: [{"radicado": "13001310300120260000100", "nombre": "Proceso Parcial", "sin_verificar_desde": "ayer"}],
    )
    items_term = [
        {
            "id": "t-venc-1",
            "radicado": "13001310300120260000100",
            "proceso": "Proceso Parcial",
            "fecha_vencimiento": "2026-12-20",
            "dias_restantes": -1,
            "estado": "activo",
            "semaforo": "vencido",
        }
    ]
    monkeypatch.setattr(
        vigilancia_rama,
        "_recopilar_alertas_terminos",
        lambda persistir=True: (True, ["Proceso Parcial: término vencido hace 1 día(s) hábil(es) (2026-12-20)"], items_term),
    )
    monkeypatch.setattr(
        vigilancia_rama,
        "_persistir_estado_vigilancia",
        lambda est: {
            **est,
            "alertas_terminos": ["Proceso Parcial: término vencido hace 1 día(s) hábil(es) (2026-12-20)"],
            "alertas_terminos_items": [vigilancia_rama._serializar_item_alerta_termino(items_term[0])],
            "excel_generado": "",
            "total_excel": 1,
            "con_novedad_excel": 0,
            "resumen_excel": {"errores_portal": 0, "revisiones_parciales": 1},
        },
    )

    notifs = []
    monkeypatch.setattr(
        vigilancia_rama,
        "_notificar_escritorio",
        lambda titulo, cuerpo: notifs.append((titulo, cuerpo)) or True,
    )

    vigilancia_rama.ciclo_vigilancia(notificar=True, esperas_reintento_ciclo=())
    assert any("Pendientes de revisar" in t for t, _ in notifs)
    assert any("Términos Procesales" in t for t, _ in notifs)


def test_vigilancia_fondo_notifica_terminos_con_cooldown_y_emite_json(tmp_path, monkeypatch):
    ruta_estado = tmp_path / "estado_vigilancia.json"
    monkeypatch.setattr(vigilancia_rama, "RUTA_ESTADO", str(ruta_estado))

    llamadas_ciclo = []
    item = {
        "id": "term-99",
        "radicado": "13001310300120260000100",
        "proceso": "Caso Demo",
        "fecha_vencimiento": "2026-12-22",
        "dias_restantes": -1,
        "estado": "activo",
        "semaforo": "vencido",
        "clave": "term-99|2026-12-22|activo",
        "texto": "Caso Demo: término vencido hace 1 día(s) hábil(es) (2026-12-22)",
    }
    estado_fake = {
        "revisar_ok": True,
        "ultima_revision": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "en_curso": False,
        "procesos_activos": 1,
        "hallazgos_nuevos": [],
        "resumen_excel": {"errores_portal": 0},
        "alertas_terminos": [item["texto"]],
        "alertas_terminos_items": [item],
    }

    def fake_ciclo(notificar=True):
        llamadas_ciclo.append(notificar)
        return dict(estado_fake)

    notifs = []
    monkeypatch.setattr(vigilancia_rama, "ciclo_vigilancia", fake_ciclo)
    monkeypatch.setattr(
        vigilancia_rama,
        "_notificar_escritorio",
        lambda titulo, cuerpo: notifs.append((titulo, cuerpo)) or True,
    )

    # Primera ejecución: debe notificar términos 1 vez y emitir alertas_terminos en __VIGILANCIA__
    buf1 = io.StringIO()
    with redirect_stdout(buf1):
        rc1 = vigilancia_fondo.main()
    assert rc1 == 0
    assert llamadas_ciclo == [False]
    assert len([t for t, _ in notifs if "Términos" in t]) == 1

    linea_vig = next(ln for ln in buf1.getvalue().splitlines() if ln.startswith("__VIGILANCIA__"))
    payload = json.loads(linea_vig[len("__VIGILANCIA__"):])
    assert payload["alertas_terminos"] == [item["texto"]]
    assert payload["alertas_terminos_items"][0]["clave"] == item["clave"]

    # Segunda ejecución inmediata: cooldown persistido evita segunda notificación de escritorio
    buf2 = io.StringIO()
    with redirect_stdout(buf2):
        rc2 = vigilancia_fondo.main()
    assert rc2 == 0
    assert llamadas_ciclo == [False, False]
    assert len([t for t, _ in notifs if "Términos" in t]) == 1

    # Verificar que cooldown de 6h de atraso sigue intacto
    ahora = datetime.now()
    ruta_estado.write_text(json.dumps({"alertas_terminos_notificadas": {item["clave"]: ahora.strftime("%Y-%m-%d %H:%M:%S")}}), encoding="utf-8")
    assert vigilancia_fondo._notificar_atraso("Atrasada prueba", ahora=ahora, cooldown_horas=6) is True
    assert vigilancia_fondo._notificar_atraso("Atrasada prueba", ahora=ahora + timedelta(hours=2), cooldown_horas=6) is False
    assert vigilancia_fondo._notificar_atraso("Atrasada prueba", ahora=ahora + timedelta(hours=7), cooldown_horas=6) is True

    # Verificar deduplicación en UI
    av1 = ui_html.evaluar_aviso_terminos(payload, set())
    assert av1["mostrar"] is True
    assert av1["emitir_toast"] is True
    av2 = ui_html.evaluar_aviso_terminos(payload, set(av1["claves"]))
    assert av2["mostrar"] is True
    assert av2["emitir_toast"] is False


def test_gemma_ui_sin_sesgo_utc_en_render_terminos():
    gemma_ui_path = Path(__file__).resolve().parents[1] / "gemma_ui.html"
    avatar_ui_path = Path.home() / "avatar" / "gemma_ui.html"
    rutas = [gemma_ui_path]
    if avatar_ui_path.is_file():
        rutas.append(avatar_ui_path)
    for ruta in rutas:
        contenido = ruta.read_text(encoding="utf-8")
        inicio = contenido.index("function renderTerminos()")
        bloque = contenido[inicio:inicio + 1800]
        assert "toISOString()" not in bloque, f"Sesgo UTC detectado en {ruta}"
        assert "t.semaforo==='vencido'" in bloque
    if avatar_ui_path.is_file():
        avatar_ui = avatar_ui_path.read_text(encoding="utf-8")
        assert "OFICIAL" in avatar_ui
