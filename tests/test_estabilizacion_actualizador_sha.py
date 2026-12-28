"""Pruebas de detección confiable de parches por SHA en actualizacion.py e install.ps1."""

from pathlib import Path
from unittest.mock import patch

import actualizacion


class _FakeResp:
    def __init__(self, body: bytes):
        self._body = body
        self._leido = False

    def read(self, _n: int = -1) -> bytes:
        if self._leido:
            return b""
        self._leido = True
        return self._body

    def close(self) -> None:
        return None


def _ejecutar_revisor(raiz: Path):
    revisor = actualizacion.Revisor(raiz=raiz)
    eventos = {"hay_nueva": [], "sin_novedad": 0, "fallo": []}
    revisor.hay_nueva.connect(lambda ver, nov: eventos["hay_nueva"].append((ver, list(nov))))
    revisor.sin_novedad.connect(lambda: eventos.__setitem__("sin_novedad", eventos["sin_novedad"] + 1))
    revisor.fallo.connect(lambda msg: eventos["fallo"].append(msg))
    revisor.run()
    return eventos


def test_zip_virgen_misma_version_consulta_sha_y_emite_hay_nueva(tmp_path):
    (tmp_path / "VERSION").write_text("1.3.4\n", encoding="utf-8")
    sha_rem = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"

    with (
        patch.object(actualizacion, "_pedir", return_value=_FakeResp(b"1.3.4\n")),
        patch.object(actualizacion, "_consultar_commit_remoto", return_value=(sha_rem, ["Parche de prueba"])) as m_sha,
    ):
        ev = _ejecutar_revisor(tmp_path)

    m_sha.assert_called_once()
    assert ev["hay_nueva"] == [("1.3.4", ["Parche de prueba"])]
    assert ev["sin_novedad"] == 0
    assert ev["fallo"] == []


def test_error_en_consulta_commit_remoto_emite_fallo_explicito(tmp_path):
    (tmp_path / "VERSION").write_text("1.3.4\n", encoding="utf-8")

    with (
        patch.object(actualizacion, "_pedir", return_value=_FakeResp(b"1.3.4\n")),
        patch.object(actualizacion, "_consultar_commit_remoto", side_effect=RuntimeError("HTTP 403 rate limit")),
    ):
        ev = _ejecutar_revisor(tmp_path)

    assert ev["hay_nueva"] == []
    assert ev["sin_novedad"] == 0
    assert len(ev["fallo"]) == 1
    assert "No se pudo verificar" in ev["fallo"][0]


def test_gemma_commit_con_bom_utf8_se_lee_limpio_y_coincide(tmp_path):
    (tmp_path / "VERSION").write_text("1.3.4\n", encoding="utf-8")
    sha = "0123456789abcdef0123456789abcdef01234567"
    (tmp_path / ".gemma_commit").write_bytes(("\ufeff" + sha + "\r\n").encode("utf-8"))

    assert actualizacion.commit_local(tmp_path) == sha

    with (
        patch.object(actualizacion, "_pedir", return_value=_FakeResp(b"1.3.4\n")),
        patch.object(actualizacion, "_consultar_commit_remoto", return_value=(sha, ["Sin cambios"])),
    ):
        ev = _ejecutar_revisor(tmp_path)

    assert ev["sin_novedad"] == 1
    assert ev["hay_nueva"] == []
    assert ev["fallo"] == []


def test_install_ps1_siembra_gemma_commit_utf8_sin_bom():
    contenido = (Path(__file__).resolve().parent.parent / "install.ps1").read_text(encoding="utf-8")
    assert "commits/main" in contenido
    assert ".gemma_commit" in contenido
    assert "UTF8Encoding]::new($false)" in contenido
    assert "WriteAllText" in contenido
    assert "TimeoutSec" in contenido
