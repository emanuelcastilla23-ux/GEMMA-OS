import json
import urllib.error
from collections import defaultdict

import pytest

import correo_credenciales as cred
import correo_gmail
import correo_outlook


def _account(tmp_path, provider, transporte):
    store = cred.AlmacenCuentas(
        str(tmp_path / f"{provider}.json"),
        transporte=transporte,
        reloj=lambda: 1000,
    )
    store.guardar_cuenta(
        provider,
        client_id=f"{provider}-client",
        refresh_token=f"{provider}-refresh",
        access_token=f"{provider}-old-access",
        expires_at=10000,
        tenant="common",
        apps_script_url="https://script.example.test/exec",
        apps_script_token="synthetic-script-token",
    )
    return store


def _payload(provider, **changes):
    payload = {
        "provider": provider,
        "to": ["person@example.test"],
        "cc": [],
        "bcc": [],
        "subject": "Synthetic subject",
        "body": "Synthetic body",
        "attachments": [],
        "send_mode": "now",
        "scheduled_at": None,
    }
    payload.update(changes)
    return payload


@pytest.mark.parametrize(
    ("status", "body", "accepted"),
    [(202, {}, True), (200, {}, False), (204, {}, False), (202, {"unexpected": True}, True)],
)
def test_outlook_send_requires_exact_202(tmp_path, status, body, accepted):
    calls = []

    def transport(method, url, headers, request_body):
        calls.append((method, url, headers, request_body))
        if url.endswith("/me/messages"):
            return 201, {"id": "draft-1"}
        if url.endswith("/draft-1/send"):
            return status, body
        return 204, {}

    dispatcher = correo_outlook.OutlookGraphDispatcher(_account(tmp_path, "outlook", transport))

    if accepted:
        assert dispatcher.enviar(_payload("outlook"))["ok"] is True
    else:
        with pytest.raises(cred.ErrorProveedor):
            dispatcher.enviar(_payload("outlook"))
    assert len([call for call in calls if call[1].endswith("/draft-1/send")]) == 1


def test_gmail_empty_send_response_is_not_success(tmp_path):
    def transport(method, url, headers, request_body):
        if url.endswith("/drafts"):
            return 200, {"id": "draft-1"}
        if url.endswith("/drafts/send"):
            return 200, {}
        return 200, {}

    dispatcher = correo_gmail.GmailAppsScriptDispatcher(_account(tmp_path, "gmail", transport))

    with pytest.raises(cred.ErrorProveedor):
        dispatcher.enviar(_payload("gmail"))


def test_gmail_schedule_without_trigger_reference_is_not_success(tmp_path):
    def transport(method, url, headers, request_body):
        if url.endswith("/drafts"):
            return 200, {"id": "draft-1"}
        if url.startswith("https://script.example.test"):
            return 200, {"ok": True}
        return 200, {}

    dispatcher = correo_gmail.GmailAppsScriptDispatcher(_account(tmp_path, "gmail", transport))

    with pytest.raises(cred.ErrorProveedor):
        dispatcher.enviar(
            _payload(
                "gmail",
                send_mode="scheduled",
                scheduled_at="2027-01-01T10:00:00-05:00",
            )
        )


def test_gmail_schedule_rejects_truthy_non_boolean_ok(tmp_path):
    def transport(method, url, headers, request_body):
        if url.endswith("/drafts"):
            return 200, {"id": "draft-1"}
        if url.startswith("https://script.example.test"):
            return 200, {"ok": "false", "triggerId": "trigger-1"}
        return 200, {}

    dispatcher = correo_gmail.GmailAppsScriptDispatcher(_account(tmp_path, "gmail", transport))

    with pytest.raises(cred.ErrorProveedor):
        dispatcher.enviar(
            _payload(
                "gmail",
                send_mode="scheduled",
                scheduled_at="2027-01-01T10:00:00-05:00",
            )
        )


def test_outlook_401_refreshes_once_and_retries_with_new_token(tmp_path):
    calls = []
    draft_attempts = 0

    def transport(method, url, headers, request_body):
        nonlocal draft_attempts
        calls.append((method, url, headers))
        if url.endswith("/oauth2/v2.0/token"):
            return 200, {"access_token": "outlook-new-access", "expires_in": 3600}
        if url.endswith("/me/messages"):
            draft_attempts += 1
            if draft_attempts == 1:
                return 401, {"error": {"message": "expired"}}
            return 201, {"id": "draft-1"}
        if url.endswith("/draft-1/send"):
            return 202, {}
        return 204, {}

    store = _account(tmp_path, "outlook", transport)
    dispatcher = correo_outlook.OutlookGraphDispatcher(store)

    assert dispatcher.enviar(_payload("outlook"))["ok"] is True
    drafts = [call for call in calls if call[1].endswith("/me/messages")]
    assert [call[2]["Authorization"] for call in drafts] == [
        "Bearer outlook-old-access",
        "Bearer outlook-new-access",
    ]
    assert len([call for call in calls if call[1].endswith("/oauth2/v2.0/token")]) == 1


def test_gmail_401_refreshes_once_and_requires_message_id(tmp_path):
    calls = []
    draft_attempts = 0

    def transport(method, url, headers, request_body):
        nonlocal draft_attempts
        calls.append((method, url, headers))
        if url.endswith("/token"):
            return 200, {"access_token": "gmail-new-access", "expires_in": 3600}
        if url.endswith("/drafts"):
            draft_attempts += 1
            if draft_attempts == 1:
                return 401, {"error": {"message": "expired"}}
            return 200, {"id": "draft-1"}
        if url.endswith("/drafts/send"):
            return 200, {"id": "message-1"}
        return 204, {}

    store = _account(tmp_path, "gmail", transport)
    dispatcher = correo_gmail.GmailAppsScriptDispatcher(store)

    assert dispatcher.enviar(_payload("gmail"))["ok"] is True
    drafts = [call for call in calls if call[1].endswith("/drafts")]
    assert [call[2]["Authorization"] for call in drafts] == [
        "Bearer gmail-old-access",
        "Bearer gmail-new-access",
    ]
    assert len([call for call in calls if call[1].endswith("/token")]) == 1


def test_forbidden_response_does_not_refresh_or_retry(tmp_path):
    calls = []

    def transport(method, url, headers, request_body):
        calls.append(url)
        if url.endswith("/me/messages"):
            return 403, {"error": {"message": "synthetic bearer secret"}}
        return 200, {"id": "unexpected"}

    dispatcher = correo_outlook.OutlookGraphDispatcher(_account(tmp_path, "outlook", transport))

    with pytest.raises(cred.ErrorProveedor, match="HTTP 403") as error:
        dispatcher.enviar(_payload("outlook"))
    assert "synthetic bearer secret" not in str(error.value)
    assert calls == ["https://graph.microsoft.com/v1.0/me/messages"]


def test_429_uses_bounded_backoff(tmp_path, monkeypatch):
    calls = []
    delays = []
    draft_attempts = 0
    monkeypatch.setattr(cred.time, "sleep", delays.append)

    def transport(method, url, headers, request_body):
        nonlocal draft_attempts
        calls.append(url)
        if url.endswith("/me/messages"):
            draft_attempts += 1
            if draft_attempts == 1:
                return 429, {}
            return 201, {"id": "draft-1"}
        if url.endswith("/draft-1/send"):
            return 202, {}
        return 204, {}

    dispatcher = correo_outlook.OutlookGraphDispatcher(_account(tmp_path, "outlook", transport))

    assert dispatcher.enviar(_payload("outlook"))["ok"] is True
    assert draft_attempts == 2
    assert delays == [0.1]


def test_repeated_429_stops_after_three_attempts(tmp_path, monkeypatch):
    calls = []
    delays = []
    monkeypatch.setattr(cred.time, "sleep", delays.append)

    def transport(method, url, headers, request_body):
        calls.append(url)
        return 429, {}

    dispatcher = correo_outlook.OutlookGraphDispatcher(_account(tmp_path, "outlook", transport))

    with pytest.raises(cred.ErrorProveedor, match="HTTP 429"):
        dispatcher.enviar(_payload("outlook"))

    assert len(calls) == 3
    assert delays == [0.1, 0.2]


def test_outlook_5xx_on_send_is_uncertain_and_keeps_reference(tmp_path):
    calls = []

    def transport(method, url, headers, request_body):
        calls.append((method, url))
        if url.endswith("/me/messages"):
            return 201, {"id": "draft-1"}
        if url.endswith("/draft-1/send"):
            return 503, {}
        return 204, {}

    dispatcher = correo_outlook.OutlookGraphDispatcher(_account(tmp_path, "outlook", transport))

    with pytest.raises(Exception) as error:
        dispatcher.enviar(_payload("outlook"))

    assert type(error.value).__name__ == "EntregaIncierta"
    assert error.value.ref == "draft-1"
    assert len([call for call in calls if call[1].endswith("/draft-1/send")]) == 1


def test_gmail_timeout_on_send_is_uncertain_and_keeps_reference(tmp_path):
    calls = []

    def transport(method, url, headers, request_body):
        calls.append(url)
        if url.endswith("/drafts"):
            return 200, {"id": "draft-1"}
        if url.endswith("/drafts/send"):
            raise TimeoutError("synthetic transport timeout")
        return 204, {}

    dispatcher = correo_gmail.GmailAppsScriptDispatcher(_account(tmp_path, "gmail", transport))

    with pytest.raises(Exception) as error:
        dispatcher.enviar(_payload("gmail"))

    assert type(error.value).__name__ == "EntregaIncierta"
    assert error.value.ref == "draft-1"
    assert len([url for url in calls if url.endswith("/drafts/send")]) == 1


def test_malformed_http_json_does_not_return_body(tmp_path, monkeypatch):
    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self):
            return b'{"access_token":"synthetic-secret"'

    monkeypatch.setattr(cred.urllib.request, "urlopen", lambda *_args, **_kwargs: Response())

    status, response = cred.transporte_urllib("GET", "https://example.test", {}, None)

    assert status == 200
    assert response is None


def test_transport_error_does_not_expose_url_or_error_body(monkeypatch):
    def fail(_request, timeout):
        raise urllib.error.URLError("https://example.test/?access_token=synthetic-secret")

    monkeypatch.setattr(cred.urllib.request, "urlopen", fail)

    with pytest.raises(cred.ErrorProveedor) as error:
        cred.transporte_urllib("GET", "https://example.test/?client_secret=synthetic-secret", {}, None)

    assert "synthetic-secret" not in str(error.value)
    assert "example.test" not in str(error.value)


def test_apps_script_error_body_does_not_reach_provider_error(tmp_path):
    def transport(method, url, headers, request_body):
        if url.endswith("/drafts"):
            return 200, {"id": "draft-1"}
        if url.startswith("https://script.example.test"):
            return 200, {"ok": False, "error": "synthetic secret"}
        return 204, {}

    dispatcher = correo_gmail.GmailAppsScriptDispatcher(_account(tmp_path, "gmail", transport))

    with pytest.raises(cred.ErrorProveedor) as error:
        dispatcher.enviar(
            _payload(
                "gmail",
                send_mode="scheduled",
                scheduled_at="2027-01-01T10:00:00-05:00",
            )
        )

    assert "synthetic secret" not in str(error.value)
