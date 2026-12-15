import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import gestion_radicados as g


class RegistroRadicadoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ruta = os.path.join(self.tmp.name, "radicados.json")
        p1 = mock.patch.object(g, "RUTA_JSON", self.ruta)
        self.bitacora = mock.MagicMock()
        p2 = mock.patch.dict(sys.modules, {"bitacora_consultorio": self.bitacora})
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)
        self.assertTrue(g.RUTA_JSON.startswith(self.tmp.name))

    def _procesos(self):
        with open(self.ruta, encoding="utf-8") as f:
            return json.load(f)["procesos"]

    def test_normalizar_validos(self):
        n = g.normalizar_radicado
        self.assertEqual(n("13001310300420250012300"), "13001310300420250012300")
        self.assertEqual(n("13001-31-03-004-2025-00123-00"), "13001310300420250012300")
        self.assertEqual(n("202412345"), "2024-12345")
        self.assertEqual(n("2024-123"), "2024-00123")
        self.assertEqual(n("2024/12345-00"), "2024-12345")

    def test_normalizar_invalidos(self):
        for v in ("", "hola mundo", "radicado 202412345", "12345", "20241234",
                  "1300131030042025001230", None):
            self.assertEqual(g.normalizar_radicado(v), "", v)

    def test_registrar_nueve_digitos(self):
        res = g.registrar_datos("Juan Perez", "202412345", "Juzgado 1 Civil")
        self.assertIn("registrado", res)
        ps = self._procesos()
        self.assertEqual(len(ps), 1)
        self.assertEqual(ps[0]["radicado"], "2024-12345")
        self.assertEqual(ps[0]["formato"], "corto")
        self.bitacora.registrar_evento.assert_called_once()

    def test_alias_y_actualizacion(self):
        rad = "13001310300420250012300"
        g.registrar_datos("Ana", rad, "J1", alias="juan")
        self.assertEqual(self._procesos()[0]["alias"], "JUAN")
        res = g.registrar_datos("Ana Maria", rad, "J1")
        self.assertIn("Actualic", res)
        ps = self._procesos()
        self.assertEqual(len(ps), 1)
        self.assertEqual(ps[0]["nombre"], "Ana Maria")

    def test_texto_libre_rechazado(self):
        res = g.registrar_datos("X", "texto libre", "J")
        self.assertEqual(res, g.MENSAJE_RADICADO_INVALIDO)
        self.assertFalse(os.path.exists(self.ruta))


if __name__ == "__main__":
    unittest.main()
