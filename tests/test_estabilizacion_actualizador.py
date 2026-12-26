"""Pruebas unitarias de estabilización del Auto-actualizador (sin red ni datos reales)."""

from __future__ import annotations

import hashlib
import io
import json
import stat
import sys
import urllib.error
import zipfile
from pathlib import Path
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import actualizacion
import resiliencia


class _FakeResp:
    def __init__(self, data: bytes, headers: dict | None = None, url: str = ""):
        self._buf = io.BytesIO(data)
        self.headers = headers or {}
        self.url = url
        self.status = 200
        self.code = 200
        self.closed = False

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def geturl(self) -> str:
        return self.url

    def close(self) -> None:
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def _crear_zip_bytes(entradas: dict[str, bytes | tuple[str, int]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for nombre, contenido in entradas.items():
            if isinstance(contenido, tuple):
                target, mode = contenido
                zi = zipfile.ZipInfo(nombre)
                zi.external_attr = (mode & 0xFFFF) << 16
                zf.writestr(zi, target.encode("utf-8"))
            else:
                zf.writestr(nombre, contenido)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# a) HTTPS estricto, allowlist, downgrade y max_bytes
# ---------------------------------------------------------------------------

def test_rechaza_http_y_host_no_autorizado(monkeypatch):
    monkeypatch.delenv("GEMMA_BLOQUEAR_ACTUALIZACION", raising=False)
    for bad_url in (
        "http://github.com/org/repo/archive/main.zip",
        "ftp://github.com/org/repo/archive/main.zip",
        "https://evil.example.com/update.zip",
        "https://github.com.evil.test/VERSION",
    ):
        with pytest.raises(ValueError):
            actualizacion._pedir(bad_url)

    # Override GEMMA_UPDATE_VERSION_URL inseguro en Revisor
    errores = []
    r = actualizacion.Revisor(url_version_override="http://evil.example.com/VERSION")
    r.fallo.connect(errores.append)
    r.run()
    assert errores and "https://" in errores[0]


def test_http_abrir_bloquea_downgrade_https_a_http():
    with pytest.raises(resiliencia.ErrorResiliencia, match="https://"):
        resiliencia.http_abrir("http://github.com/test", max_intentos=1, sleep_fn=lambda *_: None)

    fake_opener = mock.MagicMock()
    fake_opener.open.return_value = _FakeResp(b"ok", url="http://github.com/downgraded")
    with mock.patch.object(resiliencia, "_opener_sin_downgrade", return_value=fake_opener):
        with pytest.raises(resiliencia.ErrorResiliencia, match="Redirección insegura"):
            resiliencia.http_abrir("https://github.com/test", max_intentos=1, sleep_fn=lambda *_: None)


def test_max_bytes_corta_metadata_y_zip(tmp_path, monkeypatch):
    # Metadata > limite
    resp_grande = _FakeResp(b"A" * 1024, url="https://raw.githubusercontent.com/org/repo/main/VERSION")
    with pytest.raises(ValueError, match="tamaño máximo"):
        actualizacion._leer_stream_con_limite(resp_grande, max_bytes=128, etiqueta="respuesta de VERSION")

    # ZIP > MAX_BYTES_ZIP (vía Content-Length)
    monkeypatch.setattr(actualizacion, "MAX_BYTES_ZIP", 1024)
    resp_zip = _FakeResp(
        b"X" * 2048,
        headers={"Content-Length": "2048"},
        url="https://github.com/org/repo/archive/refs/heads/main.zip",
    )
    with mock.patch.object(actualizacion, "_pedir", return_value=resp_zip):
        res = actualizacion._actualizar_por_zip(tmp_path, "main", lambda *_: None)
    assert res["ok"] is False
    assert "tamaño máximo" in res["error"].lower()


# ---------------------------------------------------------------------------
# b) Verificación SHA-256 e integridad testzip
# ---------------------------------------------------------------------------

def test_sha256_valida_y_rechaza_hash_alterado(tmp_path):
    (tmp_path / "VERSION").write_text("1.0.0\n", encoding="utf-8")
    (tmp_path / "avatar.py").write_text("# v1\n", encoding="utf-8")

    zip_bytes = _crear_zip_bytes({
        "pkg-main/VERSION": b"1.1.0\n",
        "pkg-main/avatar.py": b"# v2\n",
    })
    sha_ok = hashlib.sha256(zip_bytes).hexdigest()
    sha_mal = "0" * 64

    # Hash alterado -> aborta sin tocar archivos locales
    with mock.patch.object(
        actualizacion,
        "_pedir",
        return_value=_FakeResp(zip_bytes, url="https://github.com/org/repo/archive/refs/heads/main.zip"),
    ):
        res_mal = actualizacion._actualizar_por_zip(
            tmp_path, "main", lambda *_: None, sha256_esperado=sha_mal
        )
    assert res_mal["ok"] is False
    assert "SHA-256" in res_mal["error"]
    assert (tmp_path / "VERSION").read_text(encoding="utf-8").strip() == "1.0.0"

    # Hash válido -> actualiza correctamente
    with mock.patch.object(
        actualizacion,
        "_pedir",
        return_value=_FakeResp(zip_bytes, url="https://github.com/org/repo/archive/refs/heads/main.zip"),
    ):
        res_ok = actualizacion._actualizar_por_zip(
            tmp_path, "main", lambda *_: None, sha256_esperado=sha_ok
        )
    assert res_ok["ok"] is True
    assert (tmp_path / "VERSION").read_text(encoding="utf-8").strip() == "1.1.0"
    assert (tmp_path / "avatar.py").read_text(encoding="utf-8").strip() == "# v2"


# ---------------------------------------------------------------------------
# c) _extraer_zip_seguro: traversal, symlinks y zip-bomb
# ---------------------------------------------------------------------------

def test_extraer_zip_seguro_bloquea_traversal_symlink_y_zipbomb(tmp_path):
    # Traversal ../
    zip_trav = tmp_path / "trav.zip"
    zip_trav.write_bytes(_crear_zip_bytes({"../escape.txt": b"boom"}))
    dest1 = tmp_path / "d1"
    dest1.mkdir()
    with pytest.raises(ValueError, match="Ruta insegura"):
        actualizacion._extraer_zip_seguro(zip_trav, dest1)
    assert not (tmp_path / "escape.txt").exists()

    # Symlink dentro del ZIP
    zip_sym = tmp_path / "sym.zip"
    zip_sym.write_bytes(_crear_zip_bytes({"evil_link": ("/etc/passwd", stat.S_IFLNK | 0o777)}))
    dest2 = tmp_path / "d2"
    dest2.mkdir()
    with pytest.raises(ValueError, match="Enlace simbólico"):
        actualizacion._extraer_zip_seguro(zip_sym, dest2)
    assert list(dest2.iterdir()) == []

    # Zip-bomb por exceso real de bytes descomprimidos
    zip_bomb = tmp_path / "bomb.zip"
    zip_bomb.write_bytes(_crear_zip_bytes({"big.bin": b"Z" * 50_000}))
    dest3 = tmp_path / "d3"
    dest3.mkdir()
    with pytest.raises(ValueError, match="tamaño máximo descomprimido"):
        actualizacion._extraer_zip_seguro(zip_bomb, dest3, max_bytes=10_000)
    assert not (dest3 / "big.bin").exists()

    # Exceso de número de archivos
    zip_many = tmp_path / "many.zip"
    zip_many.write_bytes(_crear_zip_bytes({f"f{i}.txt": b"x" for i in range(6)}))
    dest4 = tmp_path / "d4"
    dest4.mkdir()
    with pytest.raises(ValueError, match="número máximo de archivos"):
        actualizacion._extraer_zip_seguro(zip_many, dest4, max_archivos=3)


# ---------------------------------------------------------------------------
# d) _ARCHIVOS_BLINDADOS protege los 3 JSON nuevos
# ---------------------------------------------------------------------------

def test_archivos_blindados_protege_configs_nuevas(tmp_path):
    blindados = {
        "config_ui.json": '{"tema":"oscuro"}',
        "ajedrez_config.json": '{"nivel":3}',
        "themis_parametros.json": '{"rigor":"alto"}',
    }
    for nombre in blindados:
        assert actualizacion.es_ruta_blindada(nombre) is True
        (tmp_path / nombre).write_text(blindados[nombre], encoding="utf-8")

    (tmp_path / "VERSION").write_text("1.0.0\n", encoding="utf-8")
    (tmp_path / "avatar.py").write_text("# v1\n", encoding="utf-8")

    zip_bytes = _crear_zip_bytes({
        "pkg-main/VERSION": b"1.2.0\n",
        "pkg-main/avatar.py": b"# v2\n",
        "pkg-main/config_ui.json": b'{"tema":"sobreescrito"}',
        "pkg-main/ajedrez_config.json": b'{"nivel":99}',
        "pkg-main/themis_parametros.json": b'{"rigor":"bajo"}',
    })
    with mock.patch.object(
        actualizacion,
        "_pedir",
        return_value=_FakeResp(zip_bytes, url="https://github.com/org/repo/archive/refs/heads/main.zip"),
    ):
        res = actualizacion.aplicar_actualizacion_en_sitio(raiz=tmp_path)

    assert res["ok"] is True
    assert (tmp_path / "VERSION").read_text(encoding="utf-8").strip() == "1.2.0"
    for nombre, esperado in blindados.items():
        assert (tmp_path / nombre).read_text(encoding="utf-8") == esperado


# ---------------------------------------------------------------------------
# e) Guardia de bloqueo remoto (.bloquear_actualizacion_remota / env)
# ---------------------------------------------------------------------------

def test_guardia_bloqueo_remoto(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMMA_BLOQUEAR_ACTUALIZACION", raising=False)
    assert actualizacion.actualizacion_remota_bloqueada(tmp_path) is False

    # Por archivo marcador
    (tmp_path / actualizacion.ARCHIVO_BLOQUEO_ACTUALIZACION).write_text("1", encoding="utf-8")
    assert actualizacion.actualizacion_remota_bloqueada(tmp_path) is True

    with mock.patch.object(actualizacion, "_pedir") as m_pedir:
        res_app = actualizacion.aplicar_actualizacion_en_sitio(raiz=tmp_path)
        assert res_app["ok"] is False
        assert res_app["modo"] == "bloqueado"
        assert actualizacion.buscar_manual(padre=None, raiz=tmp_path) is None
        m_pedir.assert_not_called()

    # Por variable de entorno
    (tmp_path / actualizacion.ARCHIVO_BLOQUEO_ACTUALIZACION).unlink()
    monkeypatch.setenv("GEMMA_BLOQUEAR_ACTUALIZACION", "1")
    assert actualizacion.actualizacion_remota_bloqueada(tmp_path) is True
    with mock.patch.object(actualizacion, "_pedir") as m_pedir:
        res_env = actualizacion.aplicar_actualizacion_en_sitio(raiz=tmp_path)
        assert res_env["ok"] is False
        assert res_env["modo"] == "bloqueado"
        m_pedir.assert_not_called()


# ---------------------------------------------------------------------------
# f) Fallos mudos eliminados y texto obsoleto reemplazado
# ---------------------------------------------------------------------------

def test_fallos_pip_y_manifiesto_emiten_advertencias(tmp_path, capsys):
    (tmp_path / ".venv").mkdir()
    req = tmp_path / "requirements.txt"
    req.write_text("pkg-nuevo==1.0\n", encoding="utf-8")

    with mock.patch.object(actualizacion.subprocess, "run", side_effect=RuntimeError("pip roto")):
        adv_pip = actualizacion._sincronizar_dependencias_si_cambio(tmp_path, b"pkg-viejo==0.9\n")
    assert adv_pip
    err_pip = capsys.readouterr().err
    assert "ADVERTENCIA" in err_pip

    (tmp_path / "sistema_manifiesto.json").write_text("{json invalido", encoding="utf-8")
    with mock.patch.object(actualizacion.subprocess, "run", side_effect=RuntimeError("manifiesto roto")):
        adv_man = actualizacion._actualizar_manifiesto_post_install(tmp_path, "1.3.4")
    assert len(adv_man) >= 2
    err_man = capsys.readouterr().err
    assert "ADVERTENCIA" in err_man


def test_aviso_actualizacion_sin_texto_obsoleto():
    contenido = (ROOT / "aviso_actualizacion.py").read_text(encoding="utf-8").lower()
    assert "carpeta de descarga aislada" not in contenido
