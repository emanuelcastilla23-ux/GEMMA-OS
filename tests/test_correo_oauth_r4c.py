import errno
import os
import importlib
import importlib.util
from urllib.parse import parse_qs, urlparse
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import correo_credenciales as cc
import correo_gmail


def test_guardado_atomico_usa_permisos_privados(tmp_path, monkeypatch):
    ruta = tmp_path / "privado" / "profundo" / "correo_cuentas.json"
    almacen = cc.AlmacenCuentas(str(ruta))
    reemplazos = []
    reemplazar = os.replace

    def registrar_reemplazo(origen, destino):
        reemplazos.append((Path(origen), Path(destino)))
        reemplazar(origen, destino)

    monkeypatch.setattr(cc.os, "replace", registrar_reemplazo)
    almacen.guardar_cuenta("gmail", client_id="cid-sintetico", refresh_token="rt-sintetico")

    assert ruta.is_file()
    assert ruta.stat().st_mode & 0o777 == 0o600
    assert ruta.parent.stat().st_mode & 0o777 == 0o700
    assert len(reemplazos) == 1
    assert reemplazos[0][0].parent == ruta.parent
    assert reemplazos[0][1] == ruta
    assert not list(ruta.parent.glob("*.tmp"))


def test_resumen_cuentas_refleja_recarga_sin_secretos(tmp_path):
    ruta = tmp_path / "cuentas.json"
    almacen = cc.AlmacenCuentas(str(ruta))
    almacen.guardar_cuenta(
        "gmail",
        client_id="cid-sintetico",
        client_secret="secret-sintetico",
        refresh_token="refresh-sintetico",
        access_token="access-sintetico",
        email="persona@example.test",
        apps_script_url="https://script.example.test/exec",
        apps_script_token="script-sintetico",
    )

    resumen = cc.AlmacenCuentas(str(ruta)).resumen_cuentas()

    assert resumen["gmail"] == {
        "conectada": True,
        "email": "persona@example.test",
        "apps_script_configurado": True,
    }
    assert resumen["outlook"] == {
        "conectada": False,
        "email": "",
        "apps_script_configurado": False,
    }
    assert "secret-sintetico" not in repr(resumen)
    assert "refresh-sintetico" not in repr(resumen)
    assert "access-sintetico" not in repr(resumen)
    assert "script-sintetico" not in repr(resumen)


def test_resumen_sin_email_muestra_fallback(tmp_path):
    almacen = cc.AlmacenCuentas(str(tmp_path / "cuentas.json"))
    almacen.guardar_cuenta("outlook", client_id="cid-sintetico", refresh_token="refresh-sintetico")

    resumen = almacen.resumen_cuentas()

    assert resumen["outlook"]["conectada"] is True
    assert resumen["outlook"]["email"] == "correo no disponible"


def test_outlook_acepta_tenant_id_y_common(tmp_path):
    llamadas = []

    def transporte(metodo, url, headers, body):
        llamadas.append(url)
        return 200, {"access_token": "access-sintetico", "expires_in": 3600}

    ruta = tmp_path / "cuentas.json"
    almacen = cc.AlmacenCuentas(str(ruta), transporte=transporte, reloj=lambda: 1000)
    almacen.guardar_cuenta(
        "outlook", client_id="cid-sintetico", refresh_token="refresh-sintetico", tenant_id="12345678-1234-1234-1234-123456789012"
    )
    almacen.token_acceso("outlook")
    almacen.guardar_cuenta("outlook", access_token="", tenant_id="common")
    almacen.token_acceso("outlook")

    assert "login.microsoftonline.com/12345678-1234-1234-1234-123456789012/" in llamadas[0]
    assert "login.microsoftonline.com/common/" in llamadas[1]


def test_gitignore_excluye_archivo_de_cuentas():
    base = Path(__file__).resolve().parents[1]
    avatar = Path.home() / "avatar"
    raices = [base] + ([avatar] if avatar.is_dir() else [])

    for raiz in raices:
        reglas = (raiz / ".gitignore").read_text(encoding="utf-8").splitlines()
        assert "correo_cuentas.json" in reglas


def _oauth():
    assert importlib.util.find_spec("vincular_correo") is not None, "falta vincular_correo.py"
    return importlib.import_module("vincular_correo")


def test_callback_exitoso_guarda_email_y_tokens(tmp_path):
    vc = _oauth()
    llamadas = []
    respuestas = [
        (200, {"access_token": "access-sintetico", "expires_in": 3600, "refresh_token": "refresh-sintetico"}),
        (200, {"email": "persona@example.test"}),
    ]

    def transporte(metodo, url, headers, body):
        llamadas.append((metodo, url, headers, body))
        return respuestas.pop(0)

    config = {
        "client_id": "cid-sintetico.apps.googleusercontent.com",
        "client_secret": "GOCSPX-secret-sintetico",
        "client_type": "desktop",
    }
    almacen = cc.AlmacenCuentas(str(tmp_path / "cuentas.json"))
    resultado = vc.procesar_callback(
        "gmail", {"state": "estado-valido", "code": "codigo-sintetico"}, "estado-valido", config, almacen, transporte
    )

    assert resultado == {"ok": True, "email": "persona@example.test"}
    cuenta = almacen.cuenta("gmail")
    assert cuenta["email"] == "persona@example.test"
    assert cuenta["refresh_token"] == "refresh-sintetico"
    assert cuenta["client_secret"] == "GOCSPX-secret-sintetico"
    assert "Bearer access-sintetico" in llamadas[1][2]["Authorization"]
    assert len(llamadas) == 2


def test_callback_rechaza_access_denied(tmp_path):
    vc = _oauth()
    llamadas = []
    almacen = cc.AlmacenCuentas(str(tmp_path / "cuentas.json"))

    with pytest.raises(vc.ErrorOAuth, match="denegó el acceso"):
        vc.procesar_callback(
            "gmail",
            {"state": "estado-valido", "error": "access_denied"},
            "estado-valido",
            {"client_id": "cid-sintetico", "client_secret": "secret-sintetico"},
            almacen,
            lambda *args: llamadas.append(args),
        )

    assert llamadas == []


def test_callback_rechaza_state_invalido(tmp_path):
    vc = _oauth()
    llamadas = []

    with pytest.raises(vc.ErrorOAuth, match="state de autorización es inválido"):
        vc.procesar_callback(
            "gmail",
            {"state": "estado-ajeno", "code": "codigo-sintetico"},
            "estado-valido",
            {"client_id": "cid-sintetico", "client_secret": "secret-sintetico"},
            cc.AlmacenCuentas(str(tmp_path / "cuentas.json")),
            lambda *args: llamadas.append(args),
        )

    assert llamadas == []


def test_callback_rechaza_code_ausente(tmp_path):
    vc = _oauth()
    llamadas = []

    with pytest.raises(vc.ErrorOAuth, match="Falta el código"):
        vc.procesar_callback(
            "gmail",
            {"state": "estado-valido"},
            "estado-valido",
            {"client_id": "cid-sintetico", "client_secret": "secret-sintetico"},
            cc.AlmacenCuentas(str(tmp_path / "cuentas.json")),
            lambda *args: llamadas.append(args),
        )

    assert llamadas == []


def test_gmail_acepta_clientes_escritorio_y_web():
    vc = _oauth()

    for tipo in ("desktop", "web"):
        url = vc.crear_url_autorizacion(
            "gmail",
            {
                "client_id": "cid-sintetico.apps.googleusercontent.com",
                "client_secret": "GOCSPX-secret-sintetico",
                "client_type": tipo,
            },
            "estado-valido",
        )
        query = parse_qs(urlparse(url).query)
        assert query["client_id"] == ["cid-sintetico.apps.googleusercontent.com"]
        assert query["state"] == ["estado-valido"]
        assert "openid" in query["scope"][0]
        assert "email" in query["scope"][0]


def test_outlook_acepta_common_y_guid_sin_secret(tmp_path):
    vc = _oauth()
    guid = "12345678-1234-1234-1234-123456789012"

    for tenant in ("common", guid):
        llamadas = []

        def transporte(metodo, url, headers, body):
            llamadas.append((metodo, url, headers, body))
            if url.endswith("/token"):
                return 200, {
                    "access_token": "access-sintetico",
                    "expires_in": 3600,
                    "refresh_token": "refresh-sintetico",
                }
            return 200, {"email": "persona@example.test"}

        config = {
            "client_id": "cid-sintetico",
            "tenant": tenant,
            "code_verifier": "verificador-sintetico",
        }
        url = vc.crear_url_autorizacion(
            "outlook", config, "estado-valido", "verificador-sintetico"
        )
        query = parse_qs(urlparse(url).query)
        assert urlparse(url).path.startswith(f"/{tenant}/")
        assert query["code_challenge_method"] == ["S256"]
        assert "client_secret" not in query
        vc.procesar_callback(
            "outlook",
            {"state": "estado-valido", "code": "codigo-sintetico"},
            "estado-valido",
            config,
            cc.AlmacenCuentas(str(tmp_path / f"{tenant}-cuentas.json")),
            transporte,
        )
        token_form = parse_qs(llamadas[0][3].decode())
        assert token_form["code_verifier"] == ["verificador-sintetico"]
        assert "client_secret" not in token_form
        assert f"/{tenant}/oauth2/v2.0/token" in llamadas[0][1]


def test_outlook_rechaza_tenant_que_no_es_common_ni_guid():
    vc = _oauth()

    with pytest.raises(vc.ErrorOAuth, match="tenant de Outlook es inválido"):
        vc.crear_url_autorizacion(
            "outlook", {"client_id": "cid-sintetico", "tenant": "no-es-guid"}, "estado-valido", "verificador-sintetico"
        )


def test_puerto_ocupado_mensaje_claro(monkeypatch):
    vc = _oauth()

    def ocupado(*args, **kwargs):
        raise OSError(errno.EADDRINUSE, "address already in use")

    monkeypatch.setattr(vc, "ThreadingHTTPServer", ocupado)
    with pytest.raises(vc.PuertoOcupadoError, match="puerto 8765 ocupado"):
        vc.crear_servidor(port=8765)


def test_errores_oauth_no_exponen_secretos(tmp_path, caplog, capsys):
    vc = _oauth()
    secretos = ("secret-sintetico", "refresh-sintetico", "access-sintetico")

    def transporte(metodo, url, headers, body):
        return 400, {
            "error": "invalid_grant",
            "error_description": "secret-sintetico refresh-sintetico access-sintetico",
        }

    with pytest.raises(vc.ErrorOAuth) as error:
        vc.procesar_callback(
            "gmail",
            {"state": "estado-valido", "code": "codigo-sintetico"},
            "estado-valido",
            {
                "client_id": "cid-sintetico.apps.googleusercontent.com",
                "client_secret": "GOCSPX-secret-sintetico",
            },
            cc.AlmacenCuentas(str(tmp_path / "cuentas.json")),
            transporte,
        )

    capturado = capsys.readouterr()
    expuesto = f"{error.value} {capturado.out} {capturado.err} {caplog.text}"
    assert all(secreto not in expuesto for secreto in secretos)


def test_resumen_refleja_recarga_y_no_secretos(tmp_path):
    ruta = tmp_path / "cuentas.json"
    almacen = cc.AlmacenCuentas(str(ruta))
    almacen.guardar_cuenta(
        "gmail",
        client_id="cid-sintetico",
        refresh_token="refresh-sintetico",
        access_token="access-sintetico",
        email="antes@example.test",
    )
    primero = cc.AlmacenCuentas(str(ruta)).resumen_cuentas()
    almacen.guardar_cuenta("gmail", email="despues@example.test")
    actualizado = cc.AlmacenCuentas(str(ruta)).resumen_cuentas()

    assert primero["gmail"]["email"] == "antes@example.test"
    assert actualizado["gmail"]["email"] == "despues@example.test"
    assert "refresh-sintetico" not in repr(actualizado)
    assert "access-sintetico" not in repr(actualizado)


def test_gmail_inmediato_sin_apps_script(tmp_path):
    llamadas = []

    def transporte(metodo, url, headers, body):
        llamadas.append((metodo, url))
        if url.endswith("/drafts"):
            return 200, {"id": "borrador-sintetico"}
        if url.endswith("/drafts/send"):
            return 200, {"id": "mensaje-sintetico"}
        return 200, {}

    almacen = cc.AlmacenCuentas(str(tmp_path / "cuentas.json"), transporte=transporte, reloj=lambda: 0)
    almacen.guardar_cuenta(
        "gmail",
        client_id="cid-sintetico",
        refresh_token="refresh-sintetico",
        access_token="access-sintetico",
        expires_at=10**9,
    )
    dispatcher = correo_gmail.GmailAppsScriptDispatcher(almacen, transporte=transporte)
    resultado = dispatcher.enviar(
        {
            "provider": "gmail",
            "to": ["persona@example.test"],
            "cc": [],
            "bcc": [],
            "subject": "Asunto sintético",
            "body": "Cuerpo sintético",
            "attachments": [],
            "send_mode": "now",
            "scheduled_at": None,
        }
    )

    assert resultado["ok"] is True
    assert resultado["programado"] is False
    assert llamadas[-1][1].endswith("/drafts/send")
    assert not any("script" in url for _, url in llamadas)


def test_gmail_programado_sin_apps_script_bloquea_ui(tmp_path):
    import ui_correo

    almacen = cc.AlmacenCuentas(str(tmp_path / "cuentas.json"))
    almacen.guardar_cuenta("gmail", client_id="cid-sintetico", refresh_token="refresh-sintetico")

    error = ui_correo._error_programacion_gmail(almacen)

    assert error
    assert "URL" in error
    assert "token" in error


def test_ui_expone_acciones_y_aviso_programacion():
    html = (ROOT / "correo_asistido.html").read_text(encoding="utf-8")
    python = (ROOT / "ui_correo.py").read_text(encoding="utf-8")
    for requerido in (
        "statusGmail",
        "statusOutlook",
        "btnRefreshAccounts",
        "btnLinkAccounts",
        "gmailScheduleNotice",
        "btnScheduleImmediate",
        "btnScheduleLink",
        "setAccountStatus",
        "correo_actualizar_cuentas",
        "correo_vincular",
    ):
        assert requerido in html
    assert "QProcess" in python
    assert "sys.executable" in python
    assert "resumen_cuentas()" in python
    assert "access_token" not in html
    assert "client_secret" not in html
