import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import correo_asistente as ca


def _ia(asunto, cuerpo):
    return lambda prompt: json.dumps({"asunto": asunto, "cuerpo": cuerpo})


class AsistenteR4ATests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _f(self, nombre, contenido="x"):
        p = os.path.join(self.tmp.name, nombre)
        with open(p, "w", encoding="utf-8") as f:
            f.write(contenido)
        return p

    def test_contexto_tope_8000_y_tipos(self):
        txt = self._f("a.txt", "a" * 20000)
        docx = os.path.join(self.tmp.name, "b.docx")
        with zipfile.ZipFile(docx, "w") as z:
            z.writestr("word/document.xml", "<w:p><w:t>Hola &amp; mundo</w:t></w:p>")
        r = ca.leer_contexto_adjuntos([txt, docx, self._f("c.png")])
        self.assertTrue(r["truncado"])
        self.assertLessEqual(len(r["texto"].replace("[a.txt]\n", "")), 8000)
        self.assertEqual(r["archivos"][2]["error"], "tipo no soportado como contexto")
        solo = ca.leer_contexto_adjuntos([docx])
        self.assertIn("Hola & mundo", solo["texto"])

    def test_pdf_usa_lector_con_tope_de_5_paginas(self):
        vistos = []
        def lector(ruta, pags):
            vistos.append(pags)
            return "Texto PDF"
        r = ca.leer_contexto_adjuntos([self._f("d.pdf")], lector_pdf=lector)
        self.assertEqual(vistos, [5])
        self.assertIn("Texto PDF", r["texto"])

    def test_pulir_y_deshacer_restaura(self):
        a = ca.AsistenteRedaccion(_ia("Nuevo", "Cuerpo pulido"))
        r = a.pulir({"subject": "Original", "body": "borrador"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["subject"], "Original")  # no cambia un asunto existente
        self.assertEqual(r["body"], "Cuerpo pulido")
        d = a.deshacer()
        self.assertEqual((d["subject"], d["body"]), ("Original", "borrador"))
        self.assertFalse(a.deshacer()["ok"])

    def test_sugiere_asunto_si_vacio_y_lee_adjuntos(self):
        prompts = []
        def ej(p):
            prompts.append(p)
            return json.dumps({"asunto": "Impulso", "cuerpo": "Texto"})
        a = ca.AsistenteRedaccion(ej)
        r = a.pulir({"subject": "", "body": "algo"}, leer_adjuntos=True, adjuntos=[self._f("e.txt", "contexto del caso")])
        self.assertEqual(r["subject"], "Impulso")
        self.assertTrue(r["asunto_sugerido"])
        self.assertIn("contexto del caso", prompts[0])
        self.assertIn("no inventes", prompts[0])

    def test_rechaza_datos_inventados_sin_modificar(self):
        a = ca.AsistenteRedaccion(_ia("S", "Radicado 99887766 el 12 de mayo"))
        r = a.pulir({"subject": "S", "body": "memorial del radicado 123"})
        self.assertFalse(r["ok"])
        self.assertFalse(a.puede_deshacer)

    def test_controlador_no_envia_y_valida(self):
        recibidos = []
        c = ca.ControladorCorreo(ca.AsistenteRedaccion(_ia("a", "b")), al_confirmar=recibidos.append)
        mal = c.manejar({"a": "correo_confirmar", "payload": {"provider": "gmail", "to": [], "subject": "", "body": "", "send_mode": "now"}})
        self.assertEqual(mal[0][0], "errores")
        self.assertEqual(recibidos, [])
        ok = c.manejar({"a": "correo_confirmar", "payload": {"provider": "gmail", "to": ["a@b.co"], "subject": "s", "body": "b", "send_mode": "now"}})
        self.assertEqual(ok, [])
        self.assertEqual(recibidos[0]["to"], ["a@b.co"])

    def test_html_sin_cdn_y_con_controles(self):
        h = (ROOT / "correo_asistido.html").read_text(encoding="utf-8")
        for requerido in ("btnPolishAI", "btnUndoPolish", "chkReadAttachments", "step2Container", "jsonPayloadPreview", "queueList", "assets/web/tailwind.js"):
            self.assertIn(requerido, h)
        self.assertNotIn("cdn.tailwindcss.com", h)
        self.assertNotIn("googleapis", h)


if __name__ == "__main__":
    unittest.main()
