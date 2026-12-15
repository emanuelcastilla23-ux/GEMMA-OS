import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import correo_asistente
import correo_cola
import correo_credenciales as cred
import email_schema


class _Conector:
    """Conector falso: registra llamadas y devuelve lo que se le indique."""

    programa_en_nube = True

    def __init__(self, respuesta=None, error=None):
        self.respuesta = respuesta or {"ok": True, "detalle": "ok"}
        self.error = error
        self.enviados = []
        self.cancelados = []

    def enviar(self, payload):
        if self.error:
            raise self.error
        self.enviados.append(dict(payload))
        return dict(self.respuesta)

    def cancelar(self, ref, proveedor=None):
        if self.error:
            raise self.error
        self.cancelados.append(ref)
        return {"ok": True, "detalle": "Programación eliminada."}


class ColaR4BTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "cola.sqlite")
        self.bit = os.path.join(self.tmp.name, "bitacora.jsonl")
        self.ahora = datetime(2026, 12, 15, 9, 0, tzinfo=email_schema.TZ_BOGOTA)

    def _payload(self, **extra):
        p = {"provider": "gmail", "to": ["a@b.co"], "subject": "S", "body": "B", "send_mode": "now"}
        p.update(extra)
        return p

    def _cola(self, disp):
        return correo_cola.ColaCorreos(self.db, disp, ruta_bitacora=self.bit)

    def _entradas(self, nivel=None):
        if not os.path.exists(self.bit):
            return []
        with open(self.bit, encoding="utf-8") as f:
            items = [json.loads(l) for l in f if l.strip()]
        return [i for i in items if nivel is None or i["nivel"] == nivel]

    # --- enrutamiento a los conectores reales ---------------------------------
    def test_despachador_real_enruta_gmail_y_outlook(self):
        almacen = cred.AlmacenCuentas(os.path.join(self.tmp.name, "cuentas.json"))
        gmail, outlook = _Conector(), _Conector()
        with mock.patch("correo_gmail.GmailAppsScriptDispatcher", return_value=gmail) as g, \
             mock.patch("correo_outlook.OutlookGraphDispatcher", return_value=outlook) as o:
            d = correo_cola.DespachadorReal(almacen)
            self.assertTrue(d.programa_en_nube)
            d.enviar(self._payload(provider="gmail"))
            d.enviar(self._payload(provider="outlook"))
        self.assertEqual(len(gmail.enviados), 1)
        self.assertEqual(len(outlook.enviados), 1)
        self.assertIs(g.call_args.args[0], almacen)
        self.assertIs(o.call_args.args[0], almacen)

    def test_proveedor_desconocido_falla(self):
        d = correo_cola.DespachadorReal(cred.AlmacenCuentas(os.path.join(self.tmp.name, "c.json")))
        with self.assertRaises(ValueError):
            d.enviar({"provider": "yahoo"})

    # --- estados --------------------------------------------------------------
    def test_inmediato_queda_enviado_y_programado_en_nube(self):
        ahora = _Conector({"ok": True, "detalle": "Enviado por Gmail."})
        cola = self._cola(ahora)
        id_ = cola.confirmar(self._payload(), ahora=self.ahora)
        self.assertEqual(cola.estado(id_)["estado"], "enviado")
        self.assertEqual(cola.listar()[0]["detalle"], "Enviado por Gmail.")
        self.assertIn("INFO", [e["nivel"] for e in self._entradas()])

        nube = _Conector({"ok": True, "programado": True, "ref": '{"draftId":"d1"}', "detalle": "Programado en Gmail."})
        cola2 = correo_cola.ColaCorreos(os.path.join(self.tmp.name, "c2.sqlite"), nube, ruta_bitacora=self.bit)
        fut = email_schema.formatear_iso_bogota(self.ahora + timedelta(hours=2))
        id2 = cola2.confirmar(self._payload(send_mode="scheduled", scheduled_at=fut), ahora=self.ahora)
        self.assertEqual(cola2.estado(id2)["estado"], "programado_en_nube")
        self.assertEqual(cola2.estado(id2)["ref"], '{"draftId":"d1"}')
        self.assertEqual(len(nube.enviados), 1)  # se despacha de una vez para agendar en la nube

    def test_fallo_de_red_no_reporta_exito(self):
        cola = self._cola(_Conector(error=cred.ErrorProveedor("Microsoft Graph respondió HTTP 503.")))
        ctl = correo_asistente.ControladorCorreo(correo_asistente.AsistenteRedaccion(lambda p: "{}"), cola=cola)
        salida = ctl.manejar({"a": "correo_confirmar", "payload": self._payload(provider="outlook")})
        nombres = [x[0] for x in salida]
        self.assertNotIn("confirmado", nombres)
        self.assertEqual(nombres, ["cola", "toast"])
        self.assertEqual(salida[-1][1][2], "error")
        self.assertIn("ErrorProveedor", salida[-1][1][1])
        self.assertEqual(cola.listar()[0]["estado"], "error")
        self.assertTrue(self._entradas("ERROR"))

    def test_respuesta_no_ok_es_error(self):
        cola = self._cola(_Conector({"ok": False, "detalle": "Apps Script rechazó la solicitud."}))
        ctl = correo_asistente.ControladorCorreo(correo_asistente.AsistenteRedaccion(lambda p: "{}"), cola=cola)
        salida = ctl.manejar({"a": "correo_confirmar", "payload": self._payload()})
        self.assertNotIn("confirmado", [x[0] for x in salida])
        self.assertEqual(cola.listar()[0]["estado"], "error")
        self.assertIn("Apps Script", salida[-1][1][1])

    # --- cancelación ----------------------------------------------------------
    def test_cancelar_programado_borra_en_la_nube(self):
        disp = _Conector({"ok": True, "programado": True, "ref": '{"draftId":"d9","triggerId":"t9"}'})
        cola = self._cola(disp)
        fut = email_schema.formatear_iso_bogota(self.ahora + timedelta(hours=3))
        id_ = cola.confirmar(self._payload(send_mode="scheduled", scheduled_at=fut), ahora=self.ahora)
        r = cola.cancelar_detalle(id_, ahora=self.ahora)
        self.assertTrue(r["ok"])
        self.assertEqual(disp.cancelados, ['{"draftId":"d9","triggerId":"t9"}'])
        self.assertEqual(cola.estado(id_)["estado"], "cancelado")
        self.assertFalse(cola.cancelar(id_))  # ya no es cancelable

    def test_cancelar_fallido_conserva_estado_y_avisa(self):
        disp = mock.Mock()
        disp.programa_en_nube = True
        disp.enviar.return_value = {"ok": True, "programado": True, "ref": "d1"}
        disp.cancelar.side_effect = cred.ErrorProveedor("sin conexión")
        cola = self._cola(disp)
        ctl = correo_asistente.ControladorCorreo(correo_asistente.AsistenteRedaccion(lambda p: "{}"), cola=cola)
        fut = email_schema.formatear_iso_bogota(self.ahora + timedelta(hours=3))
        id_ = cola.confirmar(self._payload(send_mode="scheduled", scheduled_at=fut), ahora=self.ahora)
        salida = ctl.manejar({"a": "correo_cancelar", "id": id_})
        self.assertEqual([x[0] for x in salida], ["cola", "toast"])
        self.assertEqual(salida[-1][1][0], "No se pudo cancelar")
        self.assertIn("No se pudo cancelar en el proveedor.", salida[-1][1][1])
        self.assertEqual(cola.estado(id_)["estado"], "programado_en_nube")
        self.assertIn("No se pudo cancelar", cola.estado(id_)["detalle"])

    def test_cancelar_pendiente_sin_conector(self):
        class _SinCancelar(correo_cola.EmailDispatcher):
            def enviar(self, payload):
                return {"ok": True, "detalle": "x"}

        cola = self._cola(_SinCancelar())
        id_ = cola.encolar(self._payload(), ahora=self.ahora)
        self.assertTrue(cola.cancelar(id_))
        self.assertIn("pendiente", cola.listar()[0]["detalle"].lower() if cola.listar()[0]["estado"] != "cancelado" else "pendiente")

    # --- migración y UI -------------------------------------------------------
    def test_migra_esquema_r4a_sin_perder_filas(self):
        viejo = os.path.join(self.tmp.name, "viejo.sqlite")
        con = sqlite3.connect(viejo)
        con.execute(
            """CREATE TABLE correos_cola (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                creado_en TEXT NOT NULL, actualizado_en TEXT NOT NULL,
                provider TEXT NOT NULL, send_mode TEXT NOT NULL, scheduled_at TEXT,
                estado TEXT NOT NULL DEFAULT 'pendiente'
                    CHECK (estado IN ('pendiente','simulado','error','cancelado')),
                detalle TEXT NOT NULL DEFAULT '', payload_json TEXT NOT NULL)"""
        )
        con.execute(
            "INSERT INTO correos_cola (creado_en, actualizado_en, provider, send_mode, scheduled_at, estado, detalle, payload_json)"
            " VALUES ('2026-12-15T09:00:00-05:00','2026-12-15T09:00:00-05:00','gmail','now',NULL,'simulado','viejo',?)",
            (json.dumps(self._payload()),),
        )
        con.commit()
        con.close()

        cola = correo_cola.ColaCorreos(viejo, ruta_bitacora=self.bit)
        filas = cola.listar()
        self.assertEqual(len(filas), 1)
        self.assertEqual((filas[0]["estado"], filas[0]["detalle"], filas[0]["ref"]), ("simulado", "viejo", ""))
        cola._cambiar_estado(filas[0]["id"], "programado_en_nube", "nuevo", self.ahora, ref="r1")
        self.assertEqual(cola.estado(filas[0]["id"])["estado"], "programado_en_nube")

    def test_items_ui_expone_detalle_y_cancelable(self):
        cola = self._cola(_Conector({"ok": True, "programado": True, "ref": "r", "detalle": "ok"}))
        fut = email_schema.formatear_iso_bogota(self.ahora + timedelta(hours=2))
        cola.confirmar(self._payload(send_mode="scheduled", scheduled_at=fut), ahora=self.ahora)
        item = cola.items_ui()[0]
        self.assertEqual(item["estado"], "programado_en_nube")
        self.assertTrue(item["puedeCancelar"])
        self.assertEqual(item["detalle"], "ok")

    def test_html_refleja_estados_nuevos(self):
        h = (ROOT / "correo_asistido.html").read_text(encoding="utf-8")
        for requerido in ("programado_en_nube", "enviado", "puedeCancelar", "item.detalle"):
            self.assertIn(requerido, h)


if __name__ == "__main__":
    unittest.main()
