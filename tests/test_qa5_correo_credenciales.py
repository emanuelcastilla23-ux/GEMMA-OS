import json
import os
import threading

import pytest

import correo_credenciales as cred


def test_missing_or_empty_accounts_recover_without_overwrite(tmp_path):
    missing = cred.AlmacenCuentas(str(tmp_path / "missing.json"))
    assert missing.resumen_cuentas()["gmail"]["conectada"] is False

    empty_path = tmp_path / "empty.json"
    empty_path.write_text("", encoding="utf-8")
    empty = cred.AlmacenCuentas(str(empty_path))

    with pytest.raises(cred.CuentaNoVinculada):
        empty.resumen_cuentas()

    assert empty_path.read_bytes() == b""
    assert list(tmp_path.glob("empty.json.corrupt*"))


def test_corrupt_accounts_saved_private_copy_and_actionable_error(tmp_path):
    path = tmp_path / "accounts.json"
    corrupt = b'{"gmail":'
    path.write_bytes(corrupt)
    store = cred.AlmacenCuentas(str(path))

    with pytest.raises(cred.CuentaNoVinculada, match="dañado"):
        store.resumen_cuentas()

    backup = tmp_path / "accounts.json.corrupt"
    assert backup.read_bytes() == corrupt
    assert backup.stat().st_mode & 0o777 == 0o600
    assert path.read_bytes() == corrupt


def test_existing_corrupt_backup_not_overwritten(tmp_path):
    path = tmp_path / "accounts.json"
    path.write_text("{bad", encoding="utf-8")
    backup = tmp_path / "accounts.json.corrupt"
    backup.write_text("first backup", encoding="utf-8")

    with pytest.raises(cred.CuentaNoVinculada):
        cred.AlmacenCuentas(str(path)).resumen_cuentas()

    assert backup.read_text(encoding="utf-8") == "first backup"
    assert sorted(p.name for p in tmp_path.glob("accounts.json.corrupt*")) == [
        "accounts.json.corrupt",
        "accounts.json.corrupt.1",
    ]


def test_concurrent_account_updates_do_not_drop_provider(tmp_path, monkeypatch):
    path = tmp_path / "accounts.json"
    first = cred.AlmacenCuentas(str(path))
    second = cred.AlmacenCuentas(str(path))
    first.guardar_cuenta("gmail", client_id="gmail-client", refresh_token="gmail-refresh")

    original_replace = os.replace
    first_paused = threading.Event()
    release_first = threading.Event()
    second_finished = threading.Event()
    errors = []

    def delayed_replace(source, destination):
        if threading.current_thread().name == "account-writer-first" and os.fspath(destination) == str(path):
            first_paused.set()
            assert release_first.wait(5)
        return original_replace(source, destination)

    monkeypatch.setattr(cred.os, "replace", delayed_replace)

    def save_first():
        try:
            first.guardar_cuenta("outlook", client_id="outlook-client", refresh_token="outlook-refresh")
        except Exception as exc:
            errors.append(exc)

    def save_second():
        try:
            second.guardar_cuenta("gmail", email="person@example.test")
        except Exception as exc:
            errors.append(exc)
        finally:
            second_finished.set()

    thread_first = threading.Thread(target=save_first, name="account-writer-first")
    thread_first.start()
    assert first_paused.wait(5)
    thread_second = threading.Thread(target=save_second, name="account-writer-second")
    thread_second.start()
    second_finished.wait(0.2)
    release_first.set()
    thread_first.join(5)
    thread_second.join(5)

    assert not thread_first.is_alive()
    assert not thread_second.is_alive()
    assert errors == []
    accounts = json.loads(path.read_text(encoding="utf-8"))
    assert accounts["gmail"]["email"] == "person@example.test"
    assert accounts["outlook"]["refresh_token"] == "outlook-refresh"


def test_missing_refresh_token_fails_actionably(tmp_path):
    store = cred.AlmacenCuentas(str(tmp_path / "accounts.json"))
    store.guardar_cuenta("outlook", client_id="outlook-client")

    with pytest.raises(cred.CuentaNoVinculada, match="vincul"):
        store.token_acceso("outlook")


def test_invalid_provider_record_fails_without_attribute_error_or_overwrite(tmp_path):
    path = tmp_path / "accounts.json"
    original = b'{"gmail":"not-an-account"}'
    path.write_bytes(original)
    store = cred.AlmacenCuentas(str(path))

    with pytest.raises(cred.CuentaNoVinculada, match="datos guardados"):
        store.cuenta("gmail")

    assert path.read_bytes() == original


def test_invalid_expiration_forces_refresh_instead_of_crashing(tmp_path):
    store = cred.AlmacenCuentas(
        str(tmp_path / "accounts.json"),
        transporte=lambda *_args: (200, {"access_token": "synthetic-new-access", "expires_in": 3600}),
        reloj=lambda: 1000,
    )
    store.guardar_cuenta(
        "gmail",
        client_id="synthetic-client",
        refresh_token="synthetic-refresh",
        access_token="synthetic-old-access",
        expires_at="invalid",
    )

    assert store.token_acceso("gmail") == "synthetic-new-access"


def test_invalid_grant_preserves_refresh_token(tmp_path):
    path = tmp_path / "accounts.json"
    store = cred.AlmacenCuentas(
        str(path),
        transporte=lambda *_args: (400, {"error": "invalid_grant"}),
        reloj=lambda: 1000,
    )
    store.guardar_cuenta(
        "outlook",
        client_id="outlook-client",
        refresh_token="synthetic-refresh",
        access_token="synthetic-access",
        expires_at=0,
    )

    with pytest.raises(cred.CuentaNoVinculada, match="Re-vincula la cuenta en la encuesta"):
        store.token_acceso("outlook")

    assert json.loads(path.read_text(encoding="utf-8"))["outlook"]["refresh_token"] == "synthetic-refresh"


def test_failed_rotation_write_keeps_previous_refresh_token(tmp_path, monkeypatch):
    path = tmp_path / "accounts.json"
    store = cred.AlmacenCuentas(
        str(path),
        transporte=lambda *_args: (
            200,
            {"access_token": "synthetic-new-access", "refresh_token": "synthetic-new-refresh", "expires_in": 3600},
        ),
        reloj=lambda: 1000,
    )
    store.guardar_cuenta(
        "outlook",
        client_id="outlook-client",
        refresh_token="synthetic-old-refresh",
        expires_at=0,
    )
    original = path.read_bytes()

    def fail_replace(_source, _destination):
        raise OSError("synthetic replace failure")

    monkeypatch.setattr(cred.os, "replace", fail_replace)
    with pytest.raises(OSError, match="synthetic replace failure"):
        store.token_acceso("outlook")

    assert path.read_bytes() == original
