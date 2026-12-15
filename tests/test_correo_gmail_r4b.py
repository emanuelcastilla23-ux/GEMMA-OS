import base64
import email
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
import correo_gmail as cg


class TestGmail(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.calls = []
        self.script_resp = (200, {"ok": True, "triggerId": "TR1"})
        self.fallar_en = None
        alm = cc.AlmacenCuentas(os.path.join(self.tmp.name, "c.json"), reloj=lambda: 0)
        alm.guardar_cuenta("gmail", client_id="c", refresh_token="r", access_token="AT", expires_at=10**9,
                           apps_script_url="https://script.example/exec", apps_script_token="TK")
        self.alm = alm
        self.d = cg.GmailAppsScriptDispatcher(alm, transporte=self._tr)

    def _tr(self, m, url, h, b):
        self.calls.append((m, url, h, b))
        if self.fallar_en and self.fallar_en in url:
            return 500, {}
        if url.startswith("https://script.example"):
            return self.script_resp
        if url.endswith("/drafts") and m == "POST":
            return 200, {"id": "D1"}
        if url.endswith("/drafts/send") and m == "POST":
            return 200, {"id": "SENT1"}
        return 200, {}

    def _p(self, **kw):
        p = {"provider": "gmail", "to": ["a@x.co"], "cc": [], "bcc": [], "subject": "Asunto", "body": "Cuerpo",
             "attachments": [], "send_mode": "now", "scheduled_at": None}
        p.update(kw)
        return p

    def test_inmediato_con_adjunto_mime(self):
        adj = os.path.join(self.tmp.name, "n.pdf")
        Path(adj).write_bytes(b"%PDF-1")
        r = self.d.enviar(self._p(attachments=[adj]))
        self.assertTrue(r["ok"] and not r["programado"])
        raw = json.loads(self.calls[0][3])["message"]["raw"]
        msg = email.message_from_bytes(base64.urlsafe_b64decode(raw))
        self.assertEqual(msg["Subject"], "Asunto")
        self.assertEqual([p.get_filename() for p in msg.walk() if p.get_filename()], ["n.pdf"])
        self.assertTrue(self.calls[-1][1].endswith("/drafts/send"))

    def test_programado_llama_apps_script(self):
        r = self.d.enviar(self._p(send_mode="scheduled", scheduled_at="2026-12-16T08:00:00-05:00"))
        self.assertTrue(r["programado"])
        self.assertEqual(json.loads(r["ref"]), {"draftId": "D1", "triggerId": "TR1"})
        cuerpo = json.loads(self.calls[-1][3])
        self.assertEqual((cuerpo["action"], cuerpo["sendAt"], cuerpo["token"]), ("schedule", "2026-12-16T13:00:00Z", "TK"))
        self.assertFalse(any(c[1].endswith("/drafts/send") for c in self.calls))

    def test_apps_script_rechaza_borra_borrador(self):
        self.script_resp = (200, {"ok": False, "error": "no autorizado"})
        with self.assertRaises(cc.ErrorProveedor):
            self.d.enviar(self._p(send_mode="scheduled", scheduled_at="2026-12-16T08:00:00-05:00"))
        self.assertEqual(self.calls[-1][0], "DELETE")

    def test_sin_script_configurado_no_crea_borrador(self):
        self.alm.guardar_cuenta("gmail", apps_script_url="")
        with self.assertRaises(cc.CuentaNoVinculada):
            self.d.enviar(self._p(send_mode="scheduled", scheduled_at="2026-12-16T08:00:00-05:00"))
        self.assertEqual(self.calls, [])

    def test_fallo_gmail_api(self):
        self.fallar_en = "/drafts/send"
        with self.assertRaises(cc.ErrorProveedor):
            self.d.enviar(self._p())

    def test_cancelar(self):
        r = self.d.cancelar(json.dumps({"draftId": "D1", "triggerId": "TR1"}))
        self.assertTrue(r["ok"])
        self.assertEqual(json.loads(self.calls[0][3])["action"], "cancel")
        self.assertEqual(self.calls[-1][0], "DELETE")

    def test_gs_existe(self):
        gs = (ROOT / "docs" / "gmail_scheduler.gs").read_text(encoding="utf-8")
        for k in ("doPost", "enviarVencidos", "timeBased().at"):
            self.assertIn(k, gs)


if __name__ == "__main__":
    unittest.main()
