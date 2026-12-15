import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import correo_intencion
import email_schema
import enrutador_intenciones


class CorreoIntencionR4ATests(unittest.TestCase):
    def setUp(self):
        self.ahora = datetime(2026, 12, 15, 9, 0, 0, tzinfo=email_schema.TZ_BOGOTA)
        self.addCleanup(correo_intencion.registrar_abridor_modal, None)

    def test_clasifica_frases(self):
        for frase in ("envía un correo a ana@x.com", "Manda un correo", "programa un correo para mañana"):
            self.assertEqual(enrutador_intenciones.clasificar_intencion(frase), "correo_asistido", frase)
        for frase in ("¿cómo envío un correo?", "explica qué es un correo", "revisa la rama judicial"):
            self.assertNotEqual(enrutador_intenciones.clasificar_intencion(frase), "correo_asistido", frase)

    def test_extrae_datos(self):
        d = correo_intencion.extraer_datos_correo(
            "programa un correo a juan@ejemplo.com asunto: Reunión de lunes para mañana a las 3 pm",
            ahora=self.ahora,
        )
        self.assertEqual(d["to"], ["juan@ejemplo.com"])
        self.assertEqual(d["subject"], "Reunión de lunes")
        self.assertEqual(d["send_mode"], "scheduled")
        self.assertEqual(d["scheduled_at"], "2026-12-16T15:00:00-05:00")

    def test_sin_datos_envio_inmediato_y_vacio(self):
        d = correo_intencion.extraer_datos_correo("envía un correo", ahora=self.ahora)
        self.assertEqual(d, {"send_mode": "now"})

    def test_abre_modal_sin_enviar(self):
        recibidos = []
        correo_intencion.registrar_abridor_modal(recibidos.append)
        resp = enrutador_intenciones.interceptar_chat(
            "manda un correo a a@b.co", {"correo_asistido": correo_intencion.interceptar_chat}
        )
        self.assertIn("no se enviará nada", resp)
        self.assertEqual(recibidos[0]["to"], ["a@b.co"])

    def test_no_dispara_rama(self):
        self.assertFalse(enrutador_intenciones.es_orden_revision_rama("envía un correo"))
        self.assertNotEqual(enrutador_intenciones.clasificar_intencion("envía un correo"), "vigilancia_rama")


if __name__ == "__main__":
    unittest.main()
