import contextlib
import threading

import correo_cola
import correo_credenciales as cred
import correo_asistente
import sqlite3


def _payload():
    return {
        "provider": "outlook",
        "to": ["person@example.test"],
        "subject": "Synthetic subject",
        "body": "Synthetic body",
        "send_mode": "now",
    }


def test_concurrent_process_claim_sends_once(tmp_path):
    entered = threading.Event()
    release = threading.Event()

    class Dispatcher(correo_cola.EmailDispatcher):
        def __init__(self):
            self.calls = 0

        def enviar(self, payload):
            self.calls += 1
            entered.set()
            assert release.wait(5)
            return {"ok": True, "detalle": "sent", "ref": "msg-1"}

    dispatcher = Dispatcher()
    queue = correo_cola.ColaCorreos(str(tmp_path / "queue.sqlite"), dispatcher, ruta_bitacora=str(tmp_path / "log"))
    mail_id = queue.encolar(_payload())
    outcomes = []
    first = threading.Thread(target=lambda: outcomes.append(queue.procesar(mail_id)))
    second = threading.Thread(target=lambda: outcomes.append(queue.procesar(mail_id)))

    first.start()
    assert entered.wait(5)
    second.start()
    second.join(0.1)
    release.set()
    first.join(5)
    second.join(5)

    assert not first.is_alive()
    assert not second.is_alive()
    assert dispatcher.calls == 1
    assert sorted(outcomes) == ["enviado", "enviando"]
    assert queue.estado(mail_id)["estado"] == "enviado"


def test_process_death_leaves_reviewable_state_and_never_resends(tmp_path):
    class CrashingDispatcher(correo_cola.EmailDispatcher):
        calls = 0

        def enviar(self, payload):
            self.calls += 1
            raise KeyboardInterrupt

    dispatcher = CrashingDispatcher()
    path = str(tmp_path / "queue.sqlite")
    queue = correo_cola.ColaCorreos(path, dispatcher, ruta_bitacora=str(tmp_path / "log"))
    mail_id = queue.encolar(_payload())

    try:
        queue.procesar(mail_id)
    except KeyboardInterrupt:
        pass
    else:
        raise AssertionError("simulated process death must escape the dispatcher")

    recovered = correo_cola.ColaCorreos(path, dispatcher, ruta_bitacora=str(tmp_path / "log"))
    assert recovered.estado(mail_id)["estado"] == "revision"
    assert recovered.procesar(mail_id) == "revision"
    assert dispatcher.calls == 1


def test_uncertain_delivery_keeps_reference_for_manual_review(tmp_path):
    class Dispatcher(correo_cola.EmailDispatcher):
        def enviar(self, payload):
            raise cred.EntregaIncierta("draft-7", "Outlook")

    queue = correo_cola.ColaCorreos(
        str(tmp_path / "queue.sqlite"),
        Dispatcher(),
        ruta_bitacora=str(tmp_path / "log"),
    )
    mail_id = queue.encolar(_payload())

    assert queue.procesar(mail_id) == "revision"
    assert queue.estado(mail_id)["ref"] == "draft-7"


def test_non_boolean_dispatch_success_is_not_treated_as_sent(tmp_path):
    class Dispatcher(correo_cola.EmailDispatcher):
        def enviar(self, payload):
            return {"ok": "false", "detalle": "invalid provider response"}

    queue = correo_cola.ColaCorreos(
        str(tmp_path / "queue.sqlite"),
        Dispatcher(),
        ruta_bitacora=str(tmp_path / "log"),
    )
    mail_id = queue.encolar(_payload())

    assert queue.procesar(mail_id) == "error"


def test_same_confirmation_key_is_atomic_and_new_confirmations_get_new_rows(tmp_path):
    class Dispatcher(correo_cola.EmailDispatcher):
        programa_en_nube = False

        def __init__(self):
            self.calls = 0
            self.lock = threading.Lock()

        def enviar(self, payload):
            with self.lock:
                self.calls += 1
            return {"ok": True, "detalle": "Envío sintético."}

    dispatcher = Dispatcher()
    queue = correo_cola.ColaCorreos(
        str(tmp_path / "idempotency.sqlite"), dispatcher, ruta_bitacora=str(tmp_path / "log")
    )
    barrier = threading.Barrier(2)
    results = []
    errors = []

    def confirm():
        try:
            barrier.wait()
            results.append(queue.confirmar(_payload(), clave_idempotencia="b7e2e634-f62b-4a44-a3d3-e6022b8ec706"))
        except Exception as exc:
            errors.append(exc)

    workers = [threading.Thread(target=confirm) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()

    assert not errors
    assert len(results) == 2
    assert results[0] == results[1]
    assert len(queue.listar()) == 1
    assert dispatcher.calls == 1

    deliberate = queue.confirmar(_payload(), clave_idempotencia="378f2b07-30a5-49d8-aea4-eaf44e036d74")
    legacy_one = queue.confirmar(_payload())
    legacy_two = queue.confirmar(_payload())
    assert len({results[0], deliberate, legacy_one, legacy_two}) == 4


def test_controller_forwards_confirmation_key_to_queue():
    class Queue:
        def __init__(self):
            self.key = None

        def confirmar(self, payload, *, clave_idempotencia=None):
            self.key = clave_idempotencia
            return 7

        def estado(self, _id):
            return {"estado": "pendiente", "detalle": "En cola."}

        def listar(self):
            return []

        def items_ui(self):
            return []

    queue = Queue()
    controller = correo_asistente.ControladorCorreo(
        correo_asistente.AsistenteRedaccion(lambda _prompt: "{}"), cola=queue
    )
    key = "8a83bd54-c351-48ed-8028-c555226af168"
    controller.manejar({"a": "correo_confirmar", "payload": _payload(), "clave_idempotencia": key})
    assert queue.key == key


def test_idempotency_migration_preserves_existing_queue_rows(tmp_path):
    path = tmp_path / "existing-r4b.sqlite"
    with contextlib.closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            """CREATE TABLE correos_cola (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                creado_en TEXT NOT NULL,
                actualizado_en TEXT NOT NULL,
                provider TEXT NOT NULL,
                send_mode TEXT NOT NULL,
                scheduled_at TEXT,
                estado TEXT NOT NULL DEFAULT 'pendiente'
                    CHECK (estado IN ('pendiente','enviando','simulado','enviado','programado_en_nube','error','revision','cancelado')),
                detalle TEXT NOT NULL DEFAULT '',
                ref TEXT NOT NULL DEFAULT '',
                payload_json TEXT NOT NULL
            )"""
        )
        connection.execute(
            "INSERT INTO correos_cola (id,creado_en,actualizado_en,provider,send_mode,payload_json) "
            "VALUES (42,'2026-12-01','2026-12-01','outlook','scheduled','{}')"
        )

    queue = correo_cola.ColaCorreos(str(path), ruta_bitacora=str(tmp_path / "log"))
    row = queue.listar()[0]
    with contextlib.closing(sqlite3.connect(path)) as connection, connection:
        columns = {item[1] for item in connection.execute("PRAGMA table_info(correos_cola)")}

    assert "clave_idempotencia" in columns
    assert row["id"] == 42
    assert row["payload_json"] == "{}"
