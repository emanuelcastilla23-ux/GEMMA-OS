import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import vigilancia_fondo
import vigilancia_rama


def _resultado_ok():
    return {
        "revisar_ok": True,
        "en_curso": False,
        "hallazgos_nuevos": [],
        "resumen_excel": {"errores_portal": 0},
        "procesos_activos": 0,
        "ultima_revision": "2026-12-22T03:00:00",
    }


def test_una_instancia_usa_ruta_compartida_y_ejecuta_ciclo(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    ruta_esperada = os.path.join(str(tmp_path / "cache"), "gemma", "vigilancia.lock")
    assert vigilancia_rama._ruta_lock_global() == ruta_esperada

    monkeypatch.setattr(vigilancia_rama, "RUTA_LOCK", ruta_esperada)
    monkeypatch.setattr(vigilancia_rama, "RUTA_ESTADO", str(tmp_path / "estado_vigilancia.json"))

    llamadas = []

    def falso_ciclo(**kwargs):
        llamadas.append(kwargs)
        assert os.path.exists(ruta_esperada)
        with open(ruta_esperada, encoding="utf-8") as f:
            info = json.load(f)
        assert info["pid"] == os.getpid()
        return _resultado_ok()

    monkeypatch.setattr(vigilancia_rama, "_ciclo_vigilancia_bloqueado", falso_ciclo)

    res = vigilancia_rama.ciclo_vigilancia(notificar=False)
    assert len(llamadas) == 1
    assert res["revisar_ok"] is True
    assert not res.get("en_curso")


def test_dos_instancias_no_arranca_segunda_y_avisa(tmp_path, monkeypatch, capsys):
    ruta_lock = tmp_path / "cache" / "gemma" / "vigilancia.lock"
    estado_path = tmp_path / "estado_vigilancia.json"
    estado_path.write_text(json.dumps({"revisar_ok": True, "hallazgos_nuevos": []}), encoding="utf-8")

    codigo_holder = f"""
import json, os, sys, time
sys.path.insert(0, {json.dumps(str(Path(__file__).resolve().parent.parent))})
import plataforma
ruta = {json.dumps(str(ruta_lock))}
os.makedirs(os.path.dirname(ruta), exist_ok=True)
f = open(ruta, "a+", encoding="utf-8")
plataforma.bloquear(f, no_bloquear=True)
f.seek(0); f.truncate()
f.write(json.dumps({{"pid": os.getpid(), "inicio": "2026-12-22T03:00:00"}}))
f.flush()
print("LISTO", flush=True)
time.sleep(10)
"""
    holder = subprocess.Popen(
        [sys.executable, "-c", codigo_holder],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "LISTO"

        monkeypatch.setattr(vigilancia_rama, "RUTA_LOCK", str(ruta_lock))
        monkeypatch.setattr(vigilancia_rama, "RUTA_ESTADO", str(estado_path))

        llamadas = []
        monkeypatch.setattr(
            vigilancia_rama,
            "_ciclo_vigilancia_bloqueado",
            lambda **kw: llamadas.append(kw) or _resultado_ok(),
        )

        rc = vigilancia_fondo.main()
        salida = capsys.readouterr().out
        assert rc == 0
        assert llamadas == []
        assert "Otra copia ya está vigilando" in salida

        linea_vig = next(ln for ln in salida.splitlines() if ln.startswith("__VIGILANCIA__"))
        payload = json.loads(linea_vig[len("__VIGILANCIA__"):])
        assert payload["en_curso"] is True
        assert payload["aviso"] == "Otra copia ya está vigilando"
    finally:
        holder.terminate()
        try:
            holder.wait(timeout=5)
        except subprocess.TimeoutExpired:
            holder.kill()
            holder.wait(timeout=5)


def test_proceso_muerto_libera_candado(tmp_path, monkeypatch):
    ruta_lock = tmp_path / "cache" / "gemma" / "vigilancia.lock"
    estado_path = tmp_path / "estado_vigilancia.json"

    codigo_holder = f"""
import json, os, sys, time
sys.path.insert(0, {json.dumps(str(Path(__file__).resolve().parent.parent))})
import plataforma
ruta = {json.dumps(str(ruta_lock))}
os.makedirs(os.path.dirname(ruta), exist_ok=True)
f = open(ruta, "a+", encoding="utf-8")
plataforma.bloquear(f, no_bloquear=True)
f.seek(0); f.truncate()
f.write(json.dumps({{"pid": os.getpid(), "inicio": "2026-12-22T03:00:00"}}))
f.flush()
print("LISTO", flush=True)
time.sleep(30)
"""
    holder = subprocess.Popen(
        [sys.executable, "-c", codigo_holder],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert holder.stdout.readline().strip() == "LISTO"
    pid_muerto = holder.pid
    os.kill(pid_muerto, signal.SIGKILL)
    holder.wait(timeout=5)
    # El archivo conserva el PID muerto, pero el kernel ya liberó el flock.
    assert json.loads(ruta_lock.read_text(encoding="utf-8"))["pid"] == pid_muerto

    monkeypatch.setattr(vigilancia_rama, "RUTA_LOCK", str(ruta_lock))
    monkeypatch.setattr(vigilancia_rama, "RUTA_ESTADO", str(estado_path))

    llamadas = []
    monkeypatch.setattr(
        vigilancia_rama,
        "_ciclo_vigilancia_bloqueado",
        lambda **kw: llamadas.append(kw) or _resultado_ok(),
    )

    res = vigilancia_rama.ciclo_vigilancia(notificar=False)
    assert len(llamadas) == 1
    assert res["revisar_ok"] is True
    assert not res.get("en_curso")
    assert json.loads(ruta_lock.read_text(encoding="utf-8"))["pid"] == os.getpid()
