import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import email_schema


class EmailSchemaR4ATests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ahora_fijo = datetime(2026, 12, 15, 9, 0, 0, tzinfo=email_schema.TZ_BOGOTA)

    def _crear_archivo(self, nombre: str, tam_bytes: int) -> str:
        ruta = os.path.join(self.tmp.name, nombre)
        with open(ruta, "wb") as f:
            if tam_bytes > 0:
                f.seek(tam_bytes - 1)
                f.write(b"\x00")
        return ruta

    def test_payload_valido_now_y_scheduled_en_bogota(self):
        pdf = self._crear_archivo("memorial.pdf", 120 * 1024)
        payload_now = email_schema.construir_payload_correo(
            {
                "provider": "GMAIL",
                "to": ["juzgado04civil@cendoj.ramajudicial.gov.co", "notificaciones@despacho.gov.co"],
                "cc": "copia1@estudio.co, copia2@estudio.co",
                "bcc": [],
                "subject": "  Memorial de impulso procesal - Rad. 202412345  ",
                "body": "  Adjunto memorial para su trámite respectivo.  ",
                "attachments": [pdf],
                "send_mode": "now",
                "scheduled_at": "2026-12-20T08:00:00-05:00",
            },
            ahora=self.ahora_fijo,
        )
        d_now = payload_now.to_dict()
        self.assertEqual(d_now["provider"], "gmail")
        self.assertEqual(len(d_now["to"]), 2)
        self.assertEqual(d_now["cc"], ["copia1@estudio.co", "copia2@estudio.co"])
        self.assertEqual(d_now["bcc"], [])
        self.assertEqual(d_now["subject"], "Memorial de impulso procesal - Rad. 202412345")
        self.assertEqual(d_now["attachments"], [os.path.abspath(pdf)])
        self.assertEqual(d_now["send_mode"], "now")
        self.assertIsNone(d_now["scheduled_at"])

        # Fecha UTC equivalente a 2026-12-16 08:00:00 en America/Bogota (-05:00)
        payload_sched = email_schema.construir_payload_correo(
            {
                "provider": "outlook",
                "to": ["despacho@ramajudicial.gov.co"],
                "cc": [],
                "bcc": ["archivo@firma.co"],
                "subject": "Remisión de anexo probatorio",
                "body": "Remito documento adjunto.",
                "attachments": [],
                "send_mode": "scheduled",
                "scheduled_at": "2026-12-16T13:00:00Z",
            },
            ahora=self.ahora_fijo,
        )
        d_sched = payload_sched.to_dict()
        self.assertEqual(d_sched["provider"], "outlook")
        self.assertEqual(d_sched["send_mode"], "scheduled")
        self.assertEqual(d_sched["scheduled_at"], "2026-12-16T08:00:00-05:00")

    def test_rechaza_proveedor_invalido_chips_invalidos_y_campos_vacios(self):
        res = email_schema.validar_borrador_correo(
            {
                "provider": "yahoo",
                "to": ["valido@dominio.co", "correo-invalido", "otro..mal@dom.co"],
                "cc": ["mal_cc@dominio"],
                "bcc": ["sin_arroba.com"],
                "subject": "   ",
                "body": "",
                "attachments": [],
                "send_mode": "now",
            },
            ahora=self.ahora_fijo,
        )
        self.assertFalse(res["ok"])
        for campo in ("provider", "to", "cc", "bcc", "subject", "body"):
            self.assertIn(campo, res["errores"])

        res_sin_to = email_schema.validar_borrador_correo(
            {
                "provider": "gmail",
                "to": [],
                "subject": "Asunto",
                "body": "Cuerpo",
                "send_mode": "now",
            },
            ahora=self.ahora_fijo,
        )
        self.assertFalse(res_sin_to["ok"])
        self.assertIn("to", res_sin_to["errores"])

    def test_valida_existencia_de_adjuntos_y_limite_estricto_20mb(self):
        faltante = os.path.join(self.tmp.name, "no_existe.pdf")
        with self.assertRaises(email_schema.EmailValidationError) as ctx_miss:
            email_schema.construir_payload_correo(
                {
                    "provider": "gmail",
                    "to": ["juez@ramajudicial.gov.co"],
                    "subject": "Asunto válido",
                    "body": "Cuerpo válido",
                    "attachments": [faltante],
                    "send_mode": "now",
                },
                ahora=self.ahora_fijo,
            )
        self.assertIn("attachments", ctx_miss.exception.errores)

        # Exactamente 20 MB pasa
        exacto_20mb = self._crear_archivo("exacto_20mb.pdf", email_schema.MAX_PESO_TOTAL_BYTES)
        ok_payload = email_schema.construir_payload_correo(
            {
                "provider": "gmail",
                "to": ["juez@ramajudicial.gov.co"],
                "subject": "Asunto 20 MB",
                "body": "Cuerpo 20 MB",
                "attachments": [exacto_20mb],
                "send_mode": "now",
            },
            ahora=self.ahora_fijo,
        )
        self.assertEqual(len(ok_payload.attachments), 1)

        # 20 MB + 1 byte falla
        extra_1b = self._crear_archivo("extra_1b.txt", 1)
        with self.assertRaises(email_schema.EmailValidationError) as ctx_over:
            email_schema.construir_payload_correo(
                {
                    "provider": "gmail",
                    "to": ["juez@ramajudicial.gov.co"],
                    "subject": "Asunto exceso",
                    "body": "Cuerpo exceso",
                    "attachments": [exacto_20mb, extra_1b],
                    "send_mode": "now",
                },
                ahora=self.ahora_fijo,
            )
        self.assertIn("attachments", ctx_over.exception.errores)
        self.assertIn("20 MB", ctx_over.exception.errores["attachments"])

    def test_scheduled_exige_fecha_iso_futura_en_america_bogota_y_atajos(self):
        # Pasada e igual a 'ahora' fallan
        for invalida in (
            "",
            "2026-12-16",  # sin hora
            "2026-12-15T08:59:59-05:00",  # pasada
            "2026-12-15T09:00:00-05:00",  # igual al instante actual
            "2026-12-15T13:30:00Z",  # 08:30 en Bogotá -> pasada frente a 09:00-05:00
        ):
            res = email_schema.validar_borrador_correo(
                {
                    "provider": "outlook",
                    "to": ["destino@firma.co"],
                    "subject": "Programado",
                    "body": "Texto",
                    "send_mode": "scheduled",
                    "scheduled_at": invalida,
                },
                ahora=self.ahora_fijo,
            )
            self.assertFalse(res["ok"], f"Debió rechazar scheduled_at={invalida!r}")
            self.assertIn("scheduled_at", res["errores"])

        # Atajos rápidos (2026-12-15 es martes)
        self.assertEqual(
            email_schema.calcular_atajo_programacion("1h", ahora=self.ahora_fijo),
            "2026-12-15T10:00:00-05:00",
        )
        self.assertEqual(
            email_schema.calcular_atajo_programacion("tomorrow8", ahora=self.ahora_fijo),
            "2026-12-16T08:00:00-05:00",
        )
        self.assertEqual(
            email_schema.calcular_atajo_programacion("nextMonday8", ahora=self.ahora_fijo),
            "2026-12-21T08:00:00-05:00",
        )


if __name__ == "__main__":
    unittest.main()
