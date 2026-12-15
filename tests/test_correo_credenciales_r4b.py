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


class TestCredenciales(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ruta = os.path.join(self.tmp.name, "sub", "cuentas.json")
        self.t = 1000.0
        self.llamadas = []
        self.respuesta = (200, {"access_token": "AT2", "expires_in": 3600, "refresh_token": "RT2"})

    def _tr(self, m, url, h, b):
        self.llamadas.append((m, url, b.decode()))
        return self.respuesta

    def _alm(self):
        return cc.AlmacenCuentas(self.ruta, transporte=self._tr, reloj=lambda: self.t)

    def test_no_vinculada(self):
        with self.assertRaises(cc.CuentaNoVinculada):
            self._alm().token_acceso("outlook")
        self.assertFalse(self._alm().vinculada("gmail"))

    def test_permisos_y_renovacion(self):
        a = self._alm()
        a.guardar_cuenta("outlook", client_id="cid", refresh_token="RT1")
        self.assertEqual(oct(os.stat(self.ruta).st_mode & 0o777), "0o600")
        self.assertEqual(a.token_acceso("outlook"), "AT2")
        self.assertIn("refresh_token=RT1", self.llamadas[0][2])
        self.assertEqual(a.cuenta("outlook")["refresh_token"], "RT2")
        a.token_acceso("outlook")  # vigente: sin nueva llamada
        self.assertEqual(len(self.llamadas), 1)
        self.t += 3600
        a.token_acceso("outlook")
        self.assertEqual(len(self.llamadas), 2)

    def test_invalid_grant_pide_revincular(self):
        a = self._alm()
        a.guardar_cuenta("gmail", client_id="c", client_secret="s", refresh_token="R")
        self.respuesta = (400, {"error": "invalid_grant"})
        with self.assertRaises(cc.CuentaNoVinculada):
            a.token_acceso("gmail")

    def test_error_http_es_error_proveedor(self):
        a = self._alm()
        a.guardar_cuenta("gmail", client_id="c", refresh_token="R")
        self.respuesta = (500, {})
        with self.assertRaises(cc.ErrorProveedor):
            a.token_acceso("gmail")

    def test_archivo_corrupto(self):
        os.makedirs(os.path.dirname(self.ruta))
        Path(self.ruta).write_text("{no json")
        with self.assertRaises(cc.CuentaNoVinculada):
            self._alm().cuenta("gmail")


if __name__ == "__main__":
    unittest.main()
