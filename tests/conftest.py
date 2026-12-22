import os
import pytest


@pytest.fixture(autouse=True)
def _aislar_runtime_bitacora(tmp_path_factory, monkeypatch):
    """Aísla runtime/bitacora_ejecucion.jsonl para que pytest no escriba ni rote la bitácora real."""
    rt_dir = tmp_path_factory.mktemp("runtime_aislado")
    ruta_bit = rt_dir / "bitacora_ejecucion.jsonl"
    monkeypatch.setenv("GEMMA_RUNTIME_DIR", str(rt_dir))
    monkeypatch.setenv("GEMMA_BITACORA_EJECUCION", str(ruta_bit))
    try:
        import bitacora_ejecucion

        monkeypatch.setattr(bitacora_ejecucion, "RUTA_DEFECTO", str(ruta_bit))
        if hasattr(bitacora_ejecucion, "RUTA_BITACORA"):
            monkeypatch.setattr(bitacora_ejecucion, "RUTA_BITACORA", str(ruta_bit))
    except Exception:
        pass
    try:
        import vigilancia_rama

        if hasattr(vigilancia_rama, "RUTA_BITACORA"):
            monkeypatch.setattr(vigilancia_rama, "RUTA_BITACORA", str(ruta_bit))
    except Exception:
        pass
    yield rt_dir
