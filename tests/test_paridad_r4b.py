"""R4B.5: paridad GEMMA-OS/avatar e integración de los conectores con HTTP simulado.

Ningún test contacta la red real: el transporte HTTP de cada proveedor es un mock que solo
registra las llamadas y devuelve respuestas preparadas. Todo ocurre en un directorio temporal.
"""

import hashlib
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import correo_asistente
import correo_cola
import correo_credenciales as cred
import email_schema

GEMMA_ROOT = Path(__file__).resolve().parents[1]
AVATAR_ROOT = Path.home() / "avatar"

MODULOS_R4B = (
    "correo_credenciales.py",
    "correo_outlook.py",
    "correo_gmail.py",
    "correo_cola.py",
    "correo_asistente.py",
    "ui_correo.py",
    "correo_asistido.html",
    "vincular_correo.py",
    "requirements-test.txt",
    "email_schema.py",
    "bitacora_ejecucion.py",
    "docs/gmail_scheduler.gs",
    ".loop_rama_r4b.md",
)

TESTS_NUEVOS = (
    # 0B
    "tests/test_registro_radicado.py",
    "tests/test_concurrencia_radicados.py",
    "tests/test_tareas_corruptas.py",
    "tests/test_acciones_ia_errores.py",
    "tests/test_interceptor_revision_rama.py",
    "tests/test_actualizacion_y_agenda_ics.py",
    # R1
    "tests/test_reintentos_rama.py",
    "tests/test_cpnu_cache_sqlite.py",
    "tests/test_adjuntos_actuaciones.py",
    "tests/test_ocr_pdf_rama.py",
    "tests/test_categorias_y_radicados_atipicos.py",
    "tests/test_paridad_r1.py",
    # R2
    "tests/test_calendario_judicial.py",
    "tests/test_semaforo_urgencia.py",
    "tests/test_carpeta_probatoria.py",
    "tests/test_integracion_alertas_y_carpeta.py",
    "tests/test_paridad_r2.py",
    # R3
    "tests/test_resiliencia_r3.py",
    "tests/test_bitacora_ejecucion_r3.py",
    "tests/test_degradacion_r3.py",
    "tests/test_paridad_r3.py",
    # R4A
    "tests/test_email_schema_r4a.py",
    "tests/test_correo_intencion_r4a.py",
    "tests/test_correo_asistente_r4a.py",
    "tests/test_correo_cola_r4a.py",
    # R4B
    "tests/test_correo_credenciales_r4b.py",
    "tests/test_correo_outlook_r4b.py",
    "tests/test_correo_gmail_r4b.py",
    "tests/test_correo_cola_r4b.py",
    "tests/test_paridad_r4b.py",
    "tests/test_correo_oauth_r4c.py",
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class _HTTP:
    """Transporte HTTP simulado: (metodo, url, headers, body) -> (status, dict)."""

    def __init__(self, respuestas):
        self.respuestas = list(respuestas)
        self.llamadas = []

    def __call__(self, metodo, url, headers=None, body=None):
        self.llamadas.append((metodo, url, dict(headers or {}), body))
        if not self.respuestas:
            return 200, {}
        return self.respuestas.pop(0)

    def urls(self):
        return [c[1] for c in self.llamadas]


class IntegracionConectoresR4BTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ahora = datetime(2026, 12, 15, 9, 0, tzinfo=email_schema.TZ_BOGOTA)
        self.futuro = email_schema.formatear_iso_bogota(self.ahora + timedelta(hours=4))
        self.cuentas = os.path.join(self.tmp.name, "cuentas.json")
        self.bit = os.path.join(self.tmp.name, "bitacora.jsonl")
        self._cuentas()

    def _cuentas(self):
        datos = {
            "gmail": {
                "client_id": "cid-gmail",
                "refresh_token": "rt-gmail",
                "access_token": "at-gmail",
                "expires_at": 10**9,
                "apps_script_url": "https://script.google.com/macros/s/XYZ/exec",
                "apps_script_token": "tok-script",
            },
            "outlook": {
                "client_id": "cid-outlook",
                "refresh_token": "rt-outlook",
                "access_token": "at-outlook",
                "expires_at": 10**9,
            },
        }
        with open(self.cuentas, "w", encoding="utf-8") as f:
            json.dump(datos, f)

    def _almacen(self, http):
        return cred.AlmacenCuentas(self.cuentas, transporte=http, reloj=lambda: 1000.0)

    def _cola(self, http):
        disp = correo_cola.DespachadorReal(self._almacen(http))
        return correo_cola.ColaCorreos(os.path.join(self.tmp.name, "cola.sqlite"), disp, ruta_bitacora=self.bit)

    def _payload(self, **extra):
        p = {"provider": "gmail", "to": ["a@b.co"], "subject": "S", "body": "B", "send_mode": "now"}
        p.update(extra)
        return p

    # --- Gmail + Apps Script ------------------------------------------------
    def test_gmail_inmediato_crea_y_envia_borrador(self):
        http = _HTTP([(200, {"id": "d1"}), (200, {"id": "m1"})])
        cola = self._cola(http)
        id_ = cola.confirmar(self._payload(provider="gmail"), ahora=self.ahora)
        self.assertEqual(cola.estado(id_)["estado"], "enviado")
        self.assertEqual(
            [u.split("/gmail/v1/users/me")[1] for u in http.urls()], ["/drafts", "/drafts/send"]
        )
        self.assertEqual(http.llamadas[0][2]["Authorization"], "Bearer at-gmail")

    def test_gmail_programado_usa_apps_script_y_cancela(self):
        http = _HTTP([(200, {"id": "d1"}), (200, {"ok": True, "triggerId": "t1"})])
        cola = self._cola(http)
        id_ = cola.confirmar(
            self._payload(provider="gmail", send_mode="scheduled", scheduled_at=self.futuro), ahora=self.ahora
        )
        self.assertEqual(cola.estado(id_)["estado"], "programado_en_nube")
        ref = json.loads(cola.estado(id_)["ref"])
        self.assertEqual(ref["draftId"], "d1")
        self.assertEqual(ref["triggerId"], "t1")

        cuerpo = json.loads(http.llamadas[-1][3].decode())
        self.assertEqual(cuerpo["action"], "schedule")
        self.assertEqual(cuerpo["draftId"], "d1")
        self.assertEqual(cuerpo["token"], "tok-script")
        self.assertTrue(cuerpo["sendAt"].endswith("Z"))

        cancel_http = _HTTP([(200, {"ok": True}), (204, {})])
        cola.dispatcher = correo_cola.DespachadorReal(self._almacen(cancel_http))
        self.assertTrue(cola.cancelar(id_, ahora=self.ahora))
        self.assertEqual(cola.estado(id_)["estado"], "cancelado")
        self.assertEqual(json.loads(cancel_http.llamadas[0][3].decode())["action"], "cancel")
        self.assertEqual(cancel_http.llamadas[1][0], "DELETE")
        self.assertIn("/drafts/d1", cancel_http.llamadas[1][1])

    def test_gmail_error_500_no_finge_envio(self):
        http = _HTTP([(500, {"error": "backendError"})])
        cola = self._cola(http)
        id_ = cola.confirmar(self._payload(provider="gmail"), ahora=self.ahora)
        self.assertEqual(cola.estado(id_)["estado"], "error")
        self.assertIn("HTTP 500", cola.estado(id_)["detalle"])

    def test_gmail_sin_apps_script_no_programa(self):
        datos = json.loads(Path(self.cuentas).read_text(encoding="utf-8"))
        datos["gmail"].pop("apps_script_url")
        Path(self.cuentas).write_text(json.dumps(datos), encoding="utf-8")
        http = _HTTP([(200, {"id": "d1"})])
        cola = self._cola(http)
        id_ = cola.confirmar(
            self._payload(provider="gmail", send_mode="scheduled", scheduled_at=self.futuro), ahora=self.ahora
        )
        self.assertEqual(cola.estado(id_)["estado"], "error")
        self.assertIn("Apps Script", cola.estado(id_)["detalle"])
        self.assertEqual(http.llamadas, [])  # no se creó nada en la nube

    # --- Outlook / Microsoft Graph ------------------------------------------
    def test_outlook_programado_usa_pidtag_y_cancela(self):
        http = _HTTP([(201, {"id": "m1"}), (202, {}), (204, {})])
        cola = self._cola(http)
        id_ = cola.confirmar(
            self._payload(provider="outlook", send_mode="scheduled", scheduled_at=self.futuro), ahora=self.ahora
        )
        self.assertEqual(cola.estado(id_)["estado"], "programado_en_nube")
        self.assertEqual(cola.estado(id_)["ref"], "m1")

        mensaje = json.loads(http.llamadas[0][3].decode())
        pid = mensaje["singleValueExtendedProperties"][0]
        self.assertEqual(pid["id"], "SystemTime 0x3FEF")
        self.assertTrue(pid["value"].endswith("Z"))
        self.assertIn("/me/messages/m1/send", http.urls()[1])

        cancel_http = _HTTP([(204, {})])
        cola.dispatcher = correo_cola.DespachadorReal(self._almacen(cancel_http))
        self.assertTrue(cola.cancelar(id_, ahora=self.ahora))
        self.assertEqual(cancel_http.llamadas[0][0], "DELETE")
        self.assertEqual(cola.estado(id_)["estado"], "cancelado")

    def test_outlook_inmediato_envia_y_adjunto_grande_usa_sesion(self):
        ruta = os.path.join(self.tmp.name, "grande.bin")
        with open(ruta, "wb") as f:
            f.write(b"x" * (3 * 1024 * 1024 + 10))
        http = _HTTP([
            (201, {"id": "m1"}),
            (200, {"uploadUrl": "https://upload.example/session"}),
            (200, {}),  # tramo 1
            (202, {}),
        ])
        cola = self._cola(http)
        id_ = cola.confirmar(self._payload(provider="outlook", attachments=[ruta]), ahora=self.ahora)
        self.assertEqual(cola.estado(id_)["estado"], "enviado")
        self.assertIn("createUploadSession", http.urls()[1])
        self.assertEqual(http.llamadas[2][2].get("Authorization"), None)  # URL firmada
        self.assertIn("/me/messages/m1/send", http.urls()[-1])

    def test_outlook_cuenta_no_vinculada_es_error_con_instruccion(self):
        datos = json.loads(Path(self.cuentas).read_text(encoding="utf-8"))
        datos.pop("outlook")
        Path(self.cuentas).write_text(json.dumps(datos), encoding="utf-8")
        http = _HTTP([])
        cola = self._cola(http)
        ctl = correo_asistente.ControladorCorreo(correo_asistente.AsistenteRedaccion(lambda p: "{}"), cola=cola)
        salida = ctl.manejar({"a": "correo_confirmar", "payload": self._payload(provider="outlook")})
        self.assertNotIn("confirmado", [x[0] for x in salida])
        self.assertEqual(salida[-1][1][2], "error")
        self.assertIn("no está vinculada", cola.listar()[0]["detalle"])
        self.assertEqual(http.llamadas, [])

    def test_bitacora_registra_cada_evento_sin_secretos(self):
        http = _HTTP([(200, {"id": "d1"}), (200, {"ok": True, "triggerId": "t1"})])
        cola = self._cola(http)
        id_ = cola.confirmar(
            self._payload(provider="gmail", send_mode="scheduled", scheduled_at=self.futuro), ahora=self.ahora
        )
        cola.cancelar(id_, ahora=self.ahora)  # cancela en la nube con el mismo transporte (sin respuesta)
        with open(self.bit, encoding="utf-8") as f:
            crudo = f.read()
        entradas = [json.loads(l) for l in crudo.splitlines() if l.strip()]
        modulos = {e["modulo"] for e in entradas}
        self.assertIn("correo_cola", modulos)
        self.assertNotIn("tok-script", crudo)
        self.assertNotIn("at-gmail", crudo)
        eventos = {e["evento"] for e in entradas}
        self.assertIn("correo_cola", eventos)


class ParidadR4BTests(unittest.TestCase):
    def _par(self, rel):
        return GEMMA_ROOT / rel, AVATAR_ROOT / rel

    @unittest.skipIf(not AVATAR_ROOT.is_dir(), "Se requiere ~/avatar")
    def test_ambos_repositorios_presentes(self):
        if not (GEMMA_ROOT.is_dir() and AVATAR_ROOT.is_dir()):
            self.skipTest("Se requieren ambos repositorios GEMMA-OS y avatar")
        self.assertTrue(GEMMA_ROOT.is_dir())
        self.assertTrue(AVATAR_ROOT.is_dir())

    @unittest.skipIf(not AVATAR_ROOT.is_dir(), "Se requiere ~/avatar")
    def test_paridad_binaria_modulos_r4b(self):
        if not (GEMMA_ROOT.is_dir() and AVATAR_ROOT.is_dir()):
            self.skipTest("Se requieren ambos repositorios GEMMA-OS y avatar")
        for rel in MODULOS_R4B:
            p_g, p_a = self._par(rel)
            self.assertTrue(p_g.is_file(), f"Falta en GEMMA-OS: {rel}")
            self.assertTrue(p_a.is_file(), f"Falta en avatar: {rel}")
            self.assertEqual(_sha256(p_g), _sha256(p_a), f"Desincronizado: {rel}")

    @unittest.skipIf(not AVATAR_ROOT.is_dir(), "Se requiere ~/avatar")
    def test_paridad_binaria_tests_nuevos_0b_a_r4b(self):
        if not (GEMMA_ROOT.is_dir() and AVATAR_ROOT.is_dir()):
            self.skipTest("Se requieren ambos repositorios GEMMA-OS y avatar")
        for rel in TESTS_NUEVOS:
            p_g, p_a = self._par(rel)
            self.assertTrue(p_g.is_file(), f"Falta test en GEMMA-OS: {rel}")
            self.assertTrue(p_a.is_file(), f"Falta test en avatar: {rel}")
            self.assertEqual(_sha256(p_g), _sha256(p_a), f"Test desincronizado: {rel}")

    def test_simbolos_r4b_presentes(self):
        import bitacora_ejecucion
        import correo_gmail
        import correo_outlook

        self.assertTrue(callable(correo_gmail.GmailAppsScriptDispatcher))
        self.assertTrue(callable(correo_outlook.OutlookGraphDispatcher))
        self.assertEqual(correo_outlook.PID_DEFERRED_SEND_TIME, "SystemTime 0x3FEF")
        self.assertTrue(correo_outlook.UMBRAL_ADJUNTO_PEQUENO, 3 * 1024 * 1024)
        self.assertIn("programado_en_nube", correo_cola.ESTADOS)
        self.assertIn("enviado", correo_cola.ESTADOS)
        self.assertTrue(callable(correo_cola.DespachadorReal))
        self.assertTrue(callable(cred.AlmacenCuentas))
        self.assertTrue(callable(bitacora_ejecucion.registrar))

    def test_scripts_y_docs_presentes(self):
        gs = (ROOT / "docs" / "gmail_scheduler.gs").read_text(encoding="utf-8")
        for requerido in ("doPost", "schedule", "cancel", "ScriptApp"):
            self.assertIn(requerido, gs)
        html = (ROOT / "correo_asistido.html").read_text(encoding="utf-8")
        self.assertNotIn("googleapis", html)
        self.assertIn("programado_en_nube", html)


if __name__ == "__main__":
    unittest.main()
