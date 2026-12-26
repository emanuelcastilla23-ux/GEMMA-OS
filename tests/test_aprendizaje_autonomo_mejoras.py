import json
import sys
import types
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import aprendizaje_autonomo as aa
import subprocess_compat as subprocess


def _aislar_rutas(monkeypatch, tmp_path):
    ruta_mem = tmp_path / "memoria_aprendizaje.json"
    ruta_cache = tmp_path / "cache_redaccion_ia.json"
    ruta_con = tmp_path / "conocimiento_integral.json"
    ruta_rad = tmp_path / "radicados.json"
    ruta_term = tmp_path / "terminos.json"
    ruta_bit = tmp_path / "bitacora_gestion.json"
    monkeypatch.setattr(aa, "RUTA_MEMORIA", str(ruta_mem))
    monkeypatch.setattr(aa, "RUTA_CACHE_IA", str(ruta_cache))
    monkeypatch.setattr(aa, "RUTA_CONOCIMIENTO", str(ruta_con))
    monkeypatch.setattr(aa, "RUTA_RADICADOS", str(ruta_rad))
    monkeypatch.setattr(aa, "RUTA_TERMINOS", str(ruta_term))
    monkeypatch.setattr(aa, "RUTA_BITACORA", str(ruta_bit))
    monkeypatch.setattr(aa, "_sync_agentmemory_async", lambda *a, **kw: None)
    return ruta_mem, ruta_cache, ruta_con


def _motor_falso(modo_actual="auto"):
    llamadas = []
    mod = types.SimpleNamespace()
    mod._cache_aprendizaje_instalado = False
    mod.modo = lambda: modo_actual

    def ejecutar(prompt, rutas=None, previo="", *, modo_forzado=None, solo_lectura=False):
        llamadas.append({"prompt": prompt, "rutas": rutas, "previo": previo})
        return subprocess.CompletedProcess(
            args=["motor_falso"],
            returncode=0,
            stdout=f"Respuesta sintética válida número {len(llamadas)} para la consulta solicitada.",
            stderr="",
        )

    mod.ejecutar = ejecutar
    return mod, llamadas


@pytest.mark.parametrize(
    "frase",
    [
        "no uses ese formato",
        "sin ese formato",
        "sin el formato habitual por favor",
        "usa formato minimalista",
        "prefiero formato libre para esto",
        "solo esta vez responde en una lista",
        "por esta vez no uses ese formato",
    ],
)
def test_excepcion_puntual_no_se_graba_como_correccion(monkeypatch, tmp_path, frase):
    _, _, ruta_con = _aislar_rutas(monkeypatch, tmp_path)
    assert aa._es_correccion_explicita(frase) is False
    assert aa._extraer_reglas_usuario(frase) == []
    aa.registrar_interaccion(frase, "Entendido, respondo de forma puntual.", modulo="motor_general")
    if ruta_con.exists():
        datos = json.loads(ruta_con.read_text(encoding="utf-8"))
        assert datos.get("preferencias_reglas", []) == []


def test_correccion_real_si_se_graba(monkeypatch, tmp_path):
    _, _, ruta_con = _aislar_rutas(monkeypatch, tmp_path)
    frase = "Te equivocaste, en realidad el plazo vence el viernes próximo."
    assert aa._es_correccion_explicita(frase) is True
    extraidas = aa._extraer_reglas_usuario(frase)
    assert extraidas and extraidas[0][0] == "correccion"
    aa.registrar_interaccion(frase, "Gracias por la aclaración, tomo nota.", modulo="motor_general")
    datos = json.loads(ruta_con.read_text(encoding="utf-8"))
    reglas = datos.get("preferencias_reglas", [])
    assert len(reglas) == 1
    assert reglas[0]["tipo"] == "correccion"


def test_cache_acierta_con_historial_cambiante_y_sube_usos(monkeypatch, tmp_path):
    _aislar_rutas(monkeypatch, tmp_path)
    _, ruta_cache, _ = _aislar_rutas(monkeypatch, tmp_path)
    motor_fake, llamadas = _motor_falso("auto")
    with mock.patch.dict(sys.modules, {"motor": motor_fake}):
        aa.instalar_cache_motor()
        ctx_1 = (
            "REGLAS BASE: responde claro.\n"
            "[Contexto: conversación reciente. Úsala para ser coherente; no la repitas.]\n"
            "Usuario: hola\nAsistente: buen día\n\n[Mensaje actual]\n"
        )
        ctx_2 = (
            "REGLAS BASE: responde claro.\n"
            "[Contexto: conversación reciente. Úsala para ser coherente; no la repitas.]\n"
            "Usuario: dime otra cosa\nAsistente: claro, te ayudo\n\n[Mensaje actual]\n"
        )
        r1 = motor_fake.ejecutar("Que es un derecho de peticion?", None, ctx_1)
        r2 = motor_fake.ejecutar("Que es un derecho de peticion?", None, ctx_2)
        r3 = motor_fake.ejecutar("  qué es un derecho de petición?  ", None, ctx_2)

    assert len(llamadas) == 1
    assert r1.stdout == r2.stdout == r3.stdout
    cache = json.loads(ruta_cache.read_text(encoding="utf-8"))
    assert len(cache) == 1
    entrada = next(iter(cache.values()))
    assert entrada["usos"] == 3
    assert isinstance(entrada["ultimo_uso"], float) and entrada["ultimo_uso"] > 0


def test_cache_no_colisiona_con_distinto_modo_o_reglas(monkeypatch, tmp_path):
    _, ruta_cache, _ = _aislar_rutas(monkeypatch, tmp_path)
    estado = {"modo": "auto"}
    motor_fake, llamadas = _motor_falso("auto")
    motor_fake.modo = lambda: estado["modo"]
    with mock.patch.dict(sys.modules, {"motor": motor_fake}):
        aa.instalar_cache_motor()
        motor_fake.ejecutar("Define prescripcion civil", None, "MODO: general")
        motor_fake.ejecutar("Define prescripcion civil", None, "MODO: juridico estricto")
        estado["modo"] = "codex"
        motor_fake.ejecutar("Define prescripcion civil", None, "MODO: juridico estricto")

    assert len(llamadas) == 3
    cache = json.loads(ruta_cache.read_text(encoding="utf-8"))
    assert len(cache) == 3


def test_desalojo_lfu_lru_conserva_mas_usados(monkeypatch, tmp_path):
    _, ruta_cache, _ = _aislar_rutas(monkeypatch, tmp_path)
    base_cache = {}
    for i in range(120):
        base_cache[f"legacy_{i:03d}"] = {
            "stdout": f"Respuesta previa número {i:03d} suficientemente larga.",
            "usos": 10 if i == 5 else (1 if i == 0 else 3),
            "guardado_en": "2026-01-01 00:00",
            **({} if i == 0 else {"ultimo_uso": 100.0 + i}),
        }
    ruta_cache.write_text(json.dumps(base_cache), encoding="utf-8")

    motor_fake, llamadas = _motor_falso("auto")
    with mock.patch.dict(sys.modules, {"motor": motor_fake}):
        aa.instalar_cache_motor()
        motor_fake.ejecutar("Consulta nueva para disparar desalojo", None, "REGLAS BASE")

    assert len(llamadas) == 1
    cache = json.loads(ruta_cache.read_text(encoding="utf-8"))
    assert len(cache) == 120
    assert "legacy_000" not in cache
    assert "legacy_005" in cache
    assert cache["legacy_005"]["usos"] == 10
