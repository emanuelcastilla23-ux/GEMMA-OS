import threading

import email_schema
import vincular_correo
import webbrowser

def _payload(**changes):
    payload = {
        "provider": "outlook",
        "to": ["person@example.test"],
        "subject": "Synthetic subject",
        "body": "Synthetic body",
        "attachments": [],
        "send_mode": "now",
    }
    payload.update(changes)
    return payload


def test_attachment_rejects_directory_symlink_and_unreadable_file(tmp_path):
    folder = tmp_path / "folder"
    folder.mkdir()
    target = tmp_path / "readable.txt"
    target.write_text("synthetic", encoding="utf-8")
    link = tmp_path / "link.txt"
    link.symlink_to(target)
    unreadable = tmp_path / "private.txt"
    unreadable.write_text("synthetic", encoding="utf-8")
    unreadable.chmod(0)

    for path in (folder, link, unreadable):
        assert not email_schema.validar_adjuntos([str(path)])["ok"], path


def test_attachment_rejects_known_credentials_files(tmp_path):
    for name in ("correo_cuentas.json", ".env", "credentials.json", "client_secret.json"):
        path = tmp_path / name
        path.write_text("synthetic", encoding="utf-8")
        assert not email_schema.validar_adjuntos([str(path)])["ok"], name


def test_recipients_and_subject_reject_crlf_injection():
    for recipients in (["person@example.test\r\nBcc: other@example.test"], "person@example.test\nother@example.test"):
        result = email_schema.validar_borrador_correo(_payload(to=recipients))
        assert not result["ok"]
        assert "to" in result["errores"]

    result = email_schema.validar_borrador_correo(_payload(subject="Subject\r\nBcc: other@example.test"))
    assert not result["ok"]
    assert "subject" in result["errores"]


def test_scheduled_timestamp_requires_explicit_timezone():
    result = email_schema.validar_borrador_correo(
        _payload(send_mode="scheduled", scheduled_at="2030-01-01T10:00:00")
    )
    assert not result["ok"]
    assert "scheduled_at" in result["errores"]


def test_oauth_configuration_trims_fields_and_rejects_bad_formats():
    config = {
        "client_id": " test-id.apps.googleusercontent.com ",
        "client_secret": " GOCSPX-test-secret ",
        "client_type": "desktop",
        "apps_script_url": " https://script.example.test/exec ",
        "apps_script_token": " script-token ",
    }
    vincular_correo._validar_configuracion("gmail", config)
    assert config["client_id"] == "test-id.apps.googleusercontent.com"
    assert config["client_secret"] == "GOCSPX-test-secret"
    assert config["apps_script_url"] == "https://script.example.test/exec"
    assert config["apps_script_token"] == "script-token"

    for key, value in (
        ("client_id", "not-an-oauth-client"),
        ("client_secret", "not-a-google-secret"),
        ("apps_script_url", "http://script.example.test/exec"),
    ):
        invalid = dict(config, **{key: value})
        try:
            vincular_correo._validar_configuracion("gmail", invalid)
        except vincular_correo.ErrorOAuth:
            pass
        else:
            raise AssertionError(f"invalid {key} accepted")


def test_oauth_callback_claim_is_single_use_without_network():
    server = object.__new__(vincular_correo._Servidor)
    server._callback_lock = threading.Lock()
    server._callback_consumido = False

    assert server.tomar_callback() is True
    assert server.tomar_callback() is False


def test_oauth_server_timeout_closes_local_listener(monkeypatch):
    class Server:
        closed = False

        def serve_forever(self):
            pass

        def shutdown(self):
            pass

        def server_close(self):
            self.closed = True

    class Timer:
        def __init__(self, seconds, callback):
            self.seconds = seconds
            self.callback = callback

        def start(self):
            self.callback()

        def cancel(self):
            pass

    server = Server()
    timers = []

    def timer_factory(seconds, callback):
        timer = Timer(seconds, callback)
        timers.append(timer)
        return timer

    monkeypatch.setattr(vincular_correo, "crear_servidor", lambda: server)
    monkeypatch.setattr(vincular_correo.threading, "Timer", timer_factory)
    monkeypatch.setattr(webbrowser, "open", lambda _url: True)

    assert vincular_correo.main() == 0
    assert timers[0].seconds == 300
    assert server.closed
