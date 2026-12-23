import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import avatar
import resiliencia
import revisar_rama


def _pid_vivo(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    stat_path = Path(f"/proc/{pid}/stat")
    if stat_path.exists():
        try:
            campos = stat_path.read_text(encoding="utf-8").split()
            if len(campos) >= 3 and campos[2] == "Z":
                return False
        except OSError:
            return False
    return True


def test_ejecutar_proceso_auxiliar_mata_grupo_hijos_en_timeout(tmp_path):
    """Al vencer timeout, Popen(start_new_session=True)+os.killpg elimina padre e hijo."""
    pid_file = tmp_path / "child.pid"
    script_padre = (
        "import subprocess, sys, time; "
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
        f"open({str(pid_file)!r}, 'w').write(str(p.pid)); "
        "time.sleep(30)"
    )

    with pytest.raises(resiliencia.ErrorServicioTimeout):
        resiliencia.ejecutar_proceso_auxiliar(
            [sys.executable, "-c", script_padre],
            timeout=0.35,
            servicio="test_killpg",
            operacion="padre_con_hijo",
        )

    assert pid_file.exists(), "El proceso hijo debió escribir su PID antes del timeout"
    child_pid = int(pid_file.read_text(encoding="utf-8").strip())

    # Dar breve margen para que el kernel recoja el grupo eliminado
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and _pid_vivo(child_pid):
        time.sleep(0.05)

    assert not _pid_vivo(child_pid), f"Proceso hijo huérfano sigue vivo (PID {child_pid})"


def test_avatar_singleton_flock_atomico_y_lock_huerfano(tmp_path):
    """adquirir_lock_instancia bloquea duplicados y no se traba con archivo huérfano."""
    ruta_lock = tmp_path / "cache" / "gemma" / "avatar_test.lock"
    ruta_lock.parent.mkdir(parents=True, exist_ok=True)
    # Simula un lock huérfano dejado por un proceso muerto (sin flock activo)
    ruta_lock.write_text("pid-muerto\n", encoding="utf-8")

    lock1 = avatar.adquirir_lock_instancia(str(ruta_lock))
    assert lock1 is not None
    try:
        lock2 = avatar.adquirir_lock_instancia(str(ruta_lock))
        assert lock2 is None
    finally:
        avatar.liberar_lock_instancia(lock1)

    lock3 = avatar.adquirir_lock_instancia(str(ruta_lock))
    assert lock3 is not None
    avatar.liberar_lock_instancia(lock3)


def test_revisar_rama_lock_en_cache_y_no_bloquea_huerfano(tmp_path, monkeypatch):
    """revisar_rama usa ~/.cache/gemma/ y flock no bloqueante ignora archivos huérfanos."""
    assert ".cache" in revisar_rama.RUTA_LOCK_REVISION
    assert "gemma" in revisar_rama.RUTA_LOCK_REVISION

    lock_test = tmp_path / "gemma" / "revisar_rama.lock"
    lock_test.parent.mkdir(parents=True, exist_ok=True)
    lock_test.write_text("huerfano", encoding="utf-8")

    ejecutado = []
    monkeypatch.setattr(revisar_rama, "RUTA_LOCK_REVISION", str(lock_test))
    monkeypatch.setattr(
        revisar_rama, "_ejecutar_main_bloqueado", lambda argv=None: ejecutado.append(argv)
    )

    revisar_rama.main([])
    assert len(ejecutado) == 1

    # Si otro proceso mantiene flock exclusivo, revisar_rama.main sale sin bloquearse
    fh = open(lock_test, "a+", encoding="utf-8")
    try:
        revisar_rama.plataforma.bloquear(fh, no_bloquear=True)
        revisar_rama.main([])
        assert len(ejecutado) == 1
    finally:
        revisar_rama.plataforma.desbloquear(fh)
        fh.close()


def test_scripts_vigilancia_sin_raiz_hardcodeada_y_con_pyside6():
    act = (ROOT / "activar_vigilancia_sistema.sh").read_text(encoding="utf-8")
    vig = (ROOT / "vigilar_rama.sh").read_text(encoding="utf-8")

    assert "%h/GEMMA-OS" not in act
    assert "WorkingDirectory=${RAIZ}" in act
    assert "ExecStart=${PY} ${RAIZ}/vigilancia_fondo.py" in act
    assert "TimeoutStartSec=900" in act
    assert "KillMode=control-group" in act
    assert "import PySide6" in act

    assert "import PySide6" in vig
