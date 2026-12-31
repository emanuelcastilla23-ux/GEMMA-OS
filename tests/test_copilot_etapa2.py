"""Pruebas de Etapa 2: evaluación en vivo, memoria efímera y barra flotante offscreen."""

from __future__ import annotations

import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
import pytest

from copilot import engine as _copilot_engine
from copilot.engine import evaluar_intervencion_en_vivo
from copilot.reglas_procesales import crear_guion_desde_plantilla
from copilot.ui_flotante import BarraFlotanteCopilot


@pytest.fixture(autouse=True)
def _mock_motor_offline(request, monkeypatch) -> None:
    """Evita llamadas reales a motor.responder en pruebas offline."""
    if request.node.name == "test_gemma_os_prioridad_y_fallback_404":
        return
    import motor

    def _sin_ia(*_args, **_kwargs):
        raise RuntimeError("offline test mock")

    monkeypatch.setattr(motor, "responder", _sin_ia)
    monkeypatch.setattr(_copilot_engine, "_llamar_gemma_os", _sin_ia)


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_evaluar_objecion_sugestiva_local(monkeypatch) -> None:
    from copilot import engine

    monkeypatch.setattr(engine, "_llamar_gemma_os", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("offline test mock")))
    guion = crear_guion_desde_plantilla(
        titulo="Audiencia Civil Demo",
        jurisdiccion="civil",
        rol_procesal="Apoderado demandante",
    )
    res = evaluar_intervencion_en_vivo(
        guion=guion,
        etapa_actual="Interrogatorio de testigos",
        texto_evento="¿No es cierto que usted firmó el contrato el martes sin leerlo?",
        jurisdiccion="civil",
        api_key="",
    )
    assert res["hay_objecion"] is True
    assert res["tipo"] == "objecion"
    assert res["causal"]
    assert res["fundamento"]
    assert res["frase_juez"]
    assert res["origen"] == "offline"
    assert res["detalle_error"]


def test_evaluar_contradiccion_reajuste_local(monkeypatch) -> None:
    from copilot import engine

    monkeypatch.setattr(engine, "_llamar_gemma_os", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("offline test mock")))
    guion = crear_guion_desde_plantilla(
        titulo="Audiencia Penal Demo",
        jurisdiccion="penal",
        rol_procesal="Defensa",
        hechos_resumen="El testigo cambió la hora del encuentro.",
    )
    res = evaluar_intervencion_en_vivo(
        guion=guion,
        etapa_actual="Contrainterrogatorio",
        texto_evento="No recuerdo la hora exacta, antes dije una cosa distinta pero creo que fue de noche.",
        jurisdiccion="penal",
        api_key="",
    )
    assert res["hay_reajuste"] is True
    assert res["tipo"] == "contradiccion"
    assert res["pregunta_sugerida"]
    assert res["origen"] == "offline"
    assert res["detalle_error"]


def test_transparencia_offline_json_y_plantilla_testigo(monkeypatch) -> None:
    from copilot import engine

    monkeypatch.setattr(engine, "_llamar_gemma_os", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("offline test mock")))

    crudo = "Aquí tienes:\n```json\n{\"respuesta\": \"ok\", \"fundamento_normativo\": \"Art. 220 CGP\"}\n```"
    assert json.loads(engine._limpiar_json_texto(crudo))["respuesta"] == "ok"

    # Plantilla offline de objeción no mezcla último turno del [TESTIGO] con "objeta antes de que responda"
    res = engine.consultar_copiloto_en_vivo(
        guion=None,
        etapa_actual="Interrogatorio",
        pregunta_usuario="¿cómo hago una objeción?",
        jurisdiccion="civil",
        historial_sala=[{"rol": "Testigo", "etapa": "Interrogatorio", "texto": "Estuve en Cartagena el lunes."}],
        api_key="",
    )
    assert res["origen"] == "offline"
    assert res["detalle_error"]
    assert "objeta de inmediato antes de que el testigo responda" not in res["respuesta"].lower()
    assert "[TESTIGO]" not in res["respuesta"]

    # Error de red/API nunca filtra la API key en detalle_error
    def _fallar(*args, **kwargs):
        raise RuntimeError("HTTP 403 key=AIzaFakeSecretKey1234567890")

    monkeypatch.setattr(engine, "_llamar_gemini_rest", _fallar)
    res_err = engine.evaluar_intervencion_en_vivo(
        guion=None,
        etapa_actual="Interrogatorio",
        texto_evento="¿Verdad que usted estuvo allí?",
        jurisdiccion="civil",
        api_key="AIzaFakeSecretKey1234567890",
    )
    assert res_err["origen"] == "offline"
    assert "AIzaFakeSecretKey1234567890" not in res_err["detalle_error"]


def test_barra_flotante_smoke_expansion_y_efimero(tmp_path: Path) -> None:
    _app()
    guion = crear_guion_desde_plantilla(
        titulo="Audiencia Laboral",
        jurisdiccion="laboral",
        rol_procesal="Apoderado",
    )
    barra = BarraFlotanteCopilot(guion=guion)

    # Flags de ventana sin bordes y always-on-top
    flags = barra.windowFlags()
    assert flags & Qt.WindowType.FramelessWindowHint
    assert flags & Qt.WindowType.WindowStaysOnTopHint

    # Compacta por defecto
    assert barra.esta_expandida is False
    assert barra._shortcut_toggle.key().toString() == "Ctrl+Shift+H"

    # Al llegar objeción se despliega hacia abajo
    barra.procesar_evento("¿Verdad que usted nunca recibió ese pago?")
    assert barra.esta_expandida is True
    assert len(barra.historial_alertas) == 1

    # Guardar resumen explícito genera JSON y MD
    barra.txt_nota.setText("Verificar fecha de notificación.")
    barra._enviar_nota_rapida()
    assert len(barra.historial_notas) == 1

    ruta_json = barra.guardar_resumen(directorio=tmp_path)
    assert ruta_json.is_file()
    ruta_md = ruta_json.with_suffix(".md")
    assert ruta_md.is_file()
    data = json.loads(ruta_json.read_text(encoding="utf-8"))
    assert len(data["alertas"]) == 1
    assert len(data["notas"]) == 1

    # Alternar visibilidad con la acción del atajo
    barra.show()
    barra.alternar_visibilidad()
    assert barra.isVisible() is False
    barra.alternar_visibilidad()
    assert barra.isVisible() is True

    # Al cerrar se borra todo el historial efímero en RAM
    barra.close()
    assert barra.historial_notas == []
    assert barra.historial_alertas == []
    assert barra.esta_expandida is False


def test_gemma_os_prioridad_y_fallback_404(monkeypatch) -> None:
    import types
    from urllib import error, request
    from copilot import engine

    class _FakeMotor:
        @staticmethod
        def modo() -> str:
            return "codex"

        @staticmethod
        def responder(prompt: str, modo_forzado=None, solo_lectura: bool = False):
            if "CONSULTA DIRECTA" in prompt:
                out = json.dumps({
                    "respuesta": "Interponer reposición oral inmediata.",
                    "fundamento_normativo": "Art. 318 CGP",
                    "frase_sugerida": "Señoría, interpongo recurso de reposición.",
                })
            elif "INTERVENCIÓN ACTUAL A EVALUAR" in prompt:
                out = json.dumps({
                    "tipo": "objecion",
                    "hay_objecion": True,
                    "hay_reajuste": False,
                    "severidad": "alta",
                    "causal": "Pregunta sugestiva",
                    "fundamento": "Art. 220 CGP",
                    "frase_juez": "Objeción, señoría.",
                    "pregunta_sugerida": "",
                    "explicacion": "Induce la respuesta.",
                })
            else:
                out = json.dumps({
                    "titulo": "Guion GEMMA-OS",
                    "hechos_resumen": "Resumen mock",
                    "observaciones": "Ok",
                    "etapas": [
                        {
                            "orden": 1,
                            "nombre": "Instalación",
                            "objetivo": "Verificar partes",
                            "turno_principal": "Juez",
                            "fundamento": "Art. 372 CGP",
                            "duracion_min": 5,
                            "intervencion_sugerida": "Presentarse.",
                            "preguntas": [],
                        }
                    ],
                })
            return types.SimpleNamespace(returncode=0, stdout=out, stderr="")

    monkeypatch.setattr(engine, "_importar_motor_gemma_os", lambda: _FakeMotor)

    guion = engine.generar_guion(
        titulo="Demo",
        jurisdiccion="civil",
        rol_procesal="Apoderado",
    )
    assert guion.origen == "gemma-os:codex"
    assert guion.modelo_ia == "gemma-os:codex"

    ev = engine.evaluar_intervencion_en_vivo(
        guion=guion,
        etapa_actual="Interrogatorio",
        texto_evento="¿Verdad que usted firmó?",
        jurisdiccion="civil",
        rol_interviniente="Contraparte",
    )
    assert ev["origen"] == "gemma-os:codex"
    assert ev["hay_objecion"] is True

    cons = engine.consultar_copiloto_en_vivo(
        guion=guion,
        etapa_actual="Interrogatorio",
        pregunta_usuario="¿Cómo repongo?",
        jurisdiccion="civil",
    )
    assert cons["origen"] == "gemma-os:codex"
    assert "318" in cons["fundamento_normativo"]

    # Verifica normalización de modelo y fallback automático ante HTTP 404 en Gemini REST
    urls_vistas: list[str] = []

    class _FakeResp:
        def __init__(self, body: dict) -> None:
            self._body = json.dumps(body).encode("utf-8")

        def read(self) -> bytes:
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_urlopen(req, timeout=15):
        urls_vistas.append(req.full_url)
        if len(urls_vistas) == 1:
            raise error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        return _FakeResp({"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]})

    monkeypatch.setattr(request, "urlopen", _fake_urlopen)
    data = engine._llamar_gemini_rest("hola", "AIzaTestKey", "google/gemini-2.5-flash")
    assert data == {"ok": True}
    assert "/v1beta/models/gemini-2.5-flash:generateContent" in urls_vistas[0]
    assert "key=" not in urls_vistas[0]
    assert "/v1beta/models/gemini-2.0-flash:generateContent" in urls_vistas[1]
