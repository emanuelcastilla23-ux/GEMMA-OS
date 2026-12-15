import json
import os
import sqlite3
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
import email_schema


class _Falla(correo_cola.EmailDispatcher):
    def enviar(self, payload):
        raise RuntimeError("boom")


class ColaCorreosR4ATests(unittest.TestCase):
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

    def _cola(self, disp=None):
        return correo_cola.ColaCorreos(self.db, disp, ruta_bitacora=self.bit)

    def test_tabla_y_envio_inmediato_simulado(self):
        d = correo_cola.DryRunEmailDispatcher()
        c = self._cola(d)
        id_ = c.confirmar(self._payload(), ahora=self.ahora)
        self.assertEqual(c.listar()[0]["estado"], "simulado")
        self.assertEqual(len(d.simulados), 1)
        con = sqlite3.connect(self.db)
        self.assertEqual(con.execute("SELECT count(*) FROM correos_cola").fetchone()[0], 1)
        con.close()
        self.assertEqual(id_, 1)

    def test_programado_queda_pendiente_hasta_vencer(self):
        c = self._cola()
        fut = email_schema.formatear_iso_bogota(self.ahora + timedelta(hours=2))
        c.confirmar(self._payload(send_mode="scheduled", scheduled_at=fut), ahora=self.ahora)
        self.assertEqual(c.listar()[0]["estado"], "pendiente")
        self.assertEqual(c.procesar_vencidos(ahora=self.ahora + timedelta(hours=1)), [])
        self.assertEqual(c.procesar_vencidos(ahora=self.ahora + timedelta(hours=3)), [1])
        self.assertEqual(c.listar()[0]["estado"], "simulado")

    def test_cancelar_solo_pendientes_y_error(self):
        c = self._cola(_Falla())
        fut = email_schema.formatear_iso_bogota(self.ahora + timedelta(hours=2))
        a = c.confirmar(self._payload(send_mode="scheduled", scheduled_at=fut), ahora=self.ahora)
        self.assertTrue(c.cancelar(a, ahora=self.ahora))
        self.assertFalse(c.cancelar(a))
        b = c.confirmar(self._payload(), ahora=self.ahora)
        estados = {f["id"]: f["estado"] for f in c.listar()}
        self.assertEqual(estados, {a: "cancelado", b: "error"})

    def test_rechaza_payload_invalido_y_bitacora_temporal(self):
        c = self._cola()
        with self.assertRaises(email_schema.EmailValidationError):
            c.encolar(self._payload(to=[]))
        c.confirmar(self._payload(), ahora=self.ahora)
        with open(self.bit, encoding="utf-8") as f:
            modulos = [json.loads(l)["modulo"] for l in f if l.strip()]
        self.assertIn("correo_cola", modulos)

    def test_controlador_integra_cola(self):
        c = self._cola()
        ctl = correo_asistente.ControladorCorreo(correo_asistente.AsistenteRedaccion(lambda p: "{}"), cola=c)
        r = ctl.manejar({"a": "correo_confirmar", "payload": self._payload()})
        self.assertEqual([x[0] for x in r], ["confirmado", "cola", "toast"])
        self.assertEqual(r[1][1][0][0]["estado"], "simulado")
        self.assertEqual(ctl.manejar({"a": "correo_listo"})[0][0], "cola")


if __name__ == "__main__":
    unittest.main()
