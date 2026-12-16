"""Pruebas de terminos_rama.analizar_documento_juzgado con motor de IA simulado."""
import json
from datetime import date
from types import SimpleNamespace

import pytest

import calendario_judicial
import terminos_rama

RADICADO = "13001311000720260000100"
TEXTO = (
    "República de Colombia\nRama Judicial\nJuzgado 05 Civil del Circuito de Cartagena\n"
    "Radicado 13001-31-10-007-2026-00001-00\n"
    "AUTO INADMISORIO\nSe concede término de cinco (5) días hábiles para subsanar la demanda."
)


def _motor_simulado(salida):
    llamadas = []

    def ejecutar(usr_prompt, rutas, sys_prompt):
        llamadas.append((usr_prompt, rutas, sys_prompt))
        return SimpleNamespace(stdout=salida)

    ejecutar.llamadas = llamadas
    return ejecutar


@pytest.fixture
def aislar_archivos(tmp_path, monkeypatch):
    """Evita leer o escribir radicados.json y terminos.json reales."""
    monkeypatch.setattr(terminos_rama, "RUTA_JSON", str(tmp_path / "radicados.json"))
    monkeypatch.setattr(terminos_rama, "RUTA_TERMINOS", str(tmp_path / "terminos.json"))
    return tmp_path


def test_json_valido_calcula_vencimiento_y_restantes(aislar_archivos):
    salida = json.dumps({
        "concepto": "República de Colombia\nRama Judicial\nSe requiere subsanar la demanda.",
        "fecha_notificacion": "2026-12-16",
        "dias_habiles": 5,
        "radicado": "13001-31-10-007-2026-00001-00",
        "tipo": "subsanación de demanda",
        "confianza": "alta",
    }, ensure_ascii=False)
    motor = _motor_simulado(salida)

    r = terminos_rama.analizar_documento_juzgado(
        TEXTO, ejecutar=motor, hoy=date(2026, 12, 16), archivo="auto.txt"
    )

    assert r["ok"] is True
    assert r["archivo"] == "auto.txt"
    assert r["concepto"] == "Se requiere subsanar la demanda."
    assert r["fecha_notificacion"] == "2026-12-16"
    assert r["dias_habiles"] == 5
    assert r["radicado"] == RADICADO
    assert r["tipo"] == "subsanación de demanda"
    assert r["confianza"] == "alta"
    esperado = calendario_judicial.calcular_vencimiento("2026-12-16", 5)[1]
    assert esperado == "2027-01-14"
    assert r["vencimiento"] == esperado
    assert r["dias_restantes"] == 5
    assert r["aviso"] == ""
    # El documento completo llega al modelo y las reglas exigen JSON sin encabezados.
    usr_prompt, rutas, sys_prompt = motor.llamadas[0]
    assert TEXTO in usr_prompt
    assert rutas == []
    assert "SOLO" in sys_prompt and "JSON" in sys_prompt
    assert "República de Colombia" in sys_prompt
    # No se tocaron archivos reales de radicados/términos.
    assert not (aislar_archivos / "radicados.json").exists()
    assert not (aislar_archivos / "terminos.json").exists()


def test_json_con_fences_se_acepta(aislar_archivos):
    salida = (
        "```json\n"
        '{"concepto": "Traslado de la demanda por 10 días hábiles", '
        '"fecha_notificacion": "2026-12-16", "dias_habiles": 10, '
        f'"radicado": "{RADICADO}", "tipo": "traslado", "confianza": "media"}}\n'
        "```"
    )
    r = terminos_rama.analizar_documento_juzgado(TEXTO, ejecutar=_motor_simulado(salida))

    assert r["ok"] is True
    assert r["concepto"] == "Traslado de la demanda por 10 días hábiles"
    assert r["dias_habiles"] == 10
    assert r["fecha_notificacion"] == "2026-12-16"
    assert r["radicado"] == RADICADO
    assert r["vencimiento"]


def test_json_invalido_no_inventa_y_devuelve_texto(aislar_archivos):
    r = terminos_rama.analizar_documento_juzgado(
        TEXTO, ejecutar=_motor_simulado("Lo siento, no puedo responder en JSON"), archivo="auto.pdf"
    )

    assert r["ok"] is False
    assert r["texto"] == TEXTO
    assert r["archivo"] == "auto.pdf"
    assert r["concepto"] == ""
    assert r["fecha_notificacion"] == ""
    assert r["dias_habiles"] is None
    assert r["radicado"] == ""
    assert r["vencimiento"] == ""
    assert r["dias_restantes"] is None
    assert r["confianza"] == "baja"
    assert "JSON válido" in r["aviso"]


def test_fecha_null_no_calcula_vencimiento_y_avisa(aislar_archivos):
    salida = json.dumps({
        "concepto": "Se requiere aportar poder",
        "fecha_notificacion": None,
        "dias_habiles": 3,
        "radicado": RADICADO,
        "tipo": "requerimiento",
        "confianza": "media",
    }, ensure_ascii=False)
    r = terminos_rama.analizar_documento_juzgado(
        TEXTO, ejecutar=_motor_simulado(salida), hoy=date(2026, 12, 16)
    )

    assert r["ok"] is True
    assert r["fecha_notificacion"] == ""
    assert r["dias_habiles"] == 3
    assert r["vencimiento"] == ""
    assert r["dias_restantes"] is None
    assert "fecha de notificación" in r["aviso"]
    assert "Confianza baja" not in r["aviso"]


def test_dias_null_no_calcula_vencimiento_y_avisa(aislar_archivos):
    salida = json.dumps({
        "concepto": "Se ordena contestar la demanda",
        "fecha_notificacion": "2026-12-16",
        "dias_habiles": None,
        "radicado": "123",
        "tipo": "traslado",
        "confianza": "baja",
    }, ensure_ascii=False)
    r = terminos_rama.analizar_documento_juzgado(
        TEXTO, ejecutar=_motor_simulado(salida), hoy=date(2026, 12, 16)
    )

    assert r["ok"] is True
    assert r["fecha_notificacion"] == "2026-12-16"
    assert r["dias_habiles"] is None
    assert r["radicado"] == ""
    assert r["vencimiento"] == ""
    assert r["dias_restantes"] is None
    assert "días hábiles" in r["aviso"]
    assert "Confianza baja" in r["aviso"]


def test_motor_falla_devuelve_texto_y_aviso(aislar_archivos):
    def ejecutar_falla(usr_prompt, rutas, sys_prompt):
        raise RuntimeError("sin conexión")

    r = terminos_rama.analizar_documento_juzgado(TEXTO, ejecutar=ejecutar_falla)

    assert r["ok"] is False
    assert r["texto"] == TEXTO
    assert r["concepto"] == ""
    assert r["fecha_notificacion"] == ""
    assert r["dias_habiles"] is None
    assert r["vencimiento"] == ""
    assert "RuntimeError" in r["aviso"]
