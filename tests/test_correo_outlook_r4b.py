import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import correo_credenciales as cc
import correo_outlook as co


class TestOutlook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.calls = []
        self.fallar_en = None
        alm = cc.AlmacenCuentas(os.path.join(self.tmp.name, "c.json"), transporte=self._tr, reloj=lambda: 0)
        alm.guardar_cuenta("outlook", client_id="c", refresh_token="r", access_token="AT", expires_at=10**9)
        self.d = co.OutlookGraphDispatcher(alm, transporte=self._tr)

    def _tr(self, m, url, h, b):
        self.calls.append((m, url, h, b))
        if self.fallar_en and self.fallar_en in url:
            return 503, {"error": {"message": "caído"}}
        if url.endswith("/me/messages") and m == "POST":
            return 201, {"id": "MSG1"}
        if url.endswith("createUploadSession"):
            return 200, {"uploadUrl": "https://upload.example/u1"}
        if m == "PUT":
            return 200, {}
        return 202, {}

    def _payload(self, **kw):
        p = {"provider": "outlook", "to": ["a@x.co"], "cc": [], "bcc": [], "subject": "S", "body": "B",
             "attachments": [], "send_mode": "now", "scheduled_at": None}
        p.update(kw)
        return p

    def test_inmediato(self):
        r = self.d.enviar(self._payload())
        self.assertTrue(r["ok"])
        self.assertFalse(r["programado"])
        msg = json.loads(self.calls[0][3])
        self.assertNotIn("singleValueExtendedProperties", msg)
        self.assertTrue(self.calls[-1][1].endswith("/MSG1/send"))
        self.assertEqual(self.calls[0][2]["Authorization"], "Bearer AT")

    def test_programado_usa_pidtag_en_utc(self):
        r = self.d.enviar(self._payload(send_mode="scheduled", scheduled_at="2026-12-16T08:00:00-05:00"))
        self.assertTrue(r["programado"])
        msg = json.loads(self.calls[0][3])
        self.assertEqual(
            msg["singleValueExtendedProperties"], [{"id": "SystemTime 0x3FEF", "value": "2026-12-16T13:00:00Z"}]
        )

    def test_adjunto_pequeno_y_grande(self):
        chico = os.path.join(self.tmp.name, "a.txt")
        grande = os.path.join(self.tmp.name, "b.bin")
        Path(chico).write_bytes(b"hola")
        with open(grande, "wb") as f:
            f.truncate(co.UMBRAL_ADJUNTO_PEQUENO + 5)
        self.d.enviar(self._payload(attachments=[chico, grande]))
        urls = [c[1] for c in self.calls]
        self.assertTrue(any(u.endswith("/MSG1/attachments") for u in urls))
        self.assertTrue(any(u.endswith("createUploadSession") for u in urls))
        puts = [c for c in self.calls if c[0] == "PUT"]
        self.assertEqual(len(puts), 1)
        self.assertNotIn("Authorization", puts[0][2])
        self.assertTrue(puts[0][2]["Content-Range"].endswith(f"/{co.UMBRAL_ADJUNTO_PEQUENO + 5}"))

    def test_fallo_ambiguo_conserva_borrador_para_revision(self):
        self.fallar_en = "/send"
        with self.assertRaises(cc.EntregaIncierta):
            self.d.enviar(self._payload())
        self.assertEqual(self.calls[-1][0], "POST")
        self.assertFalse(any(c[0] == "DELETE" for c in self.calls))

    def test_cancelar(self):
        self.assertTrue(self.d.cancelar("MSG1")["ok"])
        self.assertEqual(self.calls[-1][0], "DELETE")

    def test_sin_cuenta(self):
        alm = cc.AlmacenCuentas(os.path.join(self.tmp.name, "vacio.json"))
        with self.assertRaises(cc.CuentaNoVinculada):
            co.OutlookGraphDispatcher(alm, transporte=self._tr).enviar(self._payload())


if __name__ == "__main__":
    unittest.main()
