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

import autoconocimiento
import hud_prompt
import motor
import themis


class ThemisYAutoconocimientoTests(unittest.TestCase):
    def test_themis_sin_mordaza_con_boost_articulo_y_expediente(self):
        ctx = themis.contexto("Analiza el artículo 118 del CGP sobre cómputo de términos procesales", forzar=True)
        self.assertIn("[THEMIS]", ctx)
        self.assertNotIn("Cita únicamente normas y sentencias que aparezcan en los FRAGMENTOS", ctx)
        self.assertFalse(motor._es_contexto_debate("Analiza argumentos del recurso de reposición", modo_forzado="themis"))

        with tempfile.TemporaryDirectory() as d:
            rad_path = os.path.join(d, "radicados.json")
            with open(rad_path, "w", encoding="utf-8") as f:
                json.dump({
                    "procesos": [{
                        "nombre": "MARIA CAMILA LOPEZ",
                        "radicado": "13001311000720240012300",
                        "despacho": "JUZGADO 07 DE FAMILIA DE CARTAGENA",
                        "estado_consulta": "ok_con_resultados",
                        "ultima_revision": "2026-12-10 04:00",
                        "novedades": [{"fecha_iso": "2026-12-09", "titulo": "AUTO FIJA FECHA"}],
                    }]
                }, f)
            exp = themis.contexto_expediente("¿Qué término corre en el proceso de María Camila López?", base_app=d)
            self.assertIn("[EXPEDIENTE VINCULADO]", exp)
            self.assertIn("13001311000720240012300", exp)
            self.assertIn("AUTO FIJA FECHA", exp)

    def test_hud_prompt_no_trunca_auto_descargado_con_radicados_grande(self):
        with tempfile.TemporaryDirectory() as d:
            rad_big = {
                "fecha_inicio_global": "2026-01-01",
                "procesos": [{
                    "nombre": "CLIENTE PRUEBA GRANDE",
                    "radicado": "13001311000720240099900",
                    "despacho": "JUZGADO 07 DE FAMILIA DE CARTAGENA",
                    "estado_consulta": "ok_con_resultados",
                    "ultima_revision": "2026-12-10 04:00",
                    "novedades": [
                        {"fecha_iso": "2026-12-09", "titulo": f"ACTUACION {i}", "texto": "X" * 600}
                        for i in range(40)
                    ],
                }],
            }
            with open(os.path.join(d, "radicados.json"), "w", encoding="utf-8") as f:
                json.dump(rad_big, f)
            fake_pdf_out = json.dumps({"ok": True, "contenido_completo_pdf": "RESUELVE: ADMITIR LA DEMANDA MARCADOR_AUTO_OK"})
            with mock.patch.object(hud_prompt.os.path, "dirname", return_value=d), \
                 mock.patch("subprocess_compat.check_output", return_value=fake_pdf_out), \
                 mock.patch.object(hud_prompt, "_bloque_excels_rama", return_value="[EXCEL OK]"):
                res = hud_prompt.contexto_rama("Descarga y resume el último auto de CLIENTE PRUEBA GRANDE", permitir_memorial=False)
            self.assertIn("MARCADOR_AUTO_OK", res)
            self.assertIn("CLIENTE PRUEBA GRANDE", res)
            self.assertIn("[EXCEL OK]", res)

    def test_autoconocimiento_cero_tokens_normal_y_compacto_bajo_demanda(self):
        # 0 tokens en consultas normales o jurídicas
        self.assertEqual("", autoconocimiento.contexto_si_aplica("Calcula el término de ejecutoria del auto admisorio"))
        self.assertEqual("", autoconocimiento.contexto_si_aplica("Hola, ayúdame con una demanda ejecutiva"))

        # Inyección compacta bajo demanda
        ctx = autoconocimiento.contexto_si_aplica("¿Qué módulos, motores y botones tienes y cómo funciona tu vigilancia?")
        self.assertIn("[AUTOCONOCIMIENTO DEL SISTEMA]", ctx)
        self.assertIn("15 minutos", ctx)
        self.assertIn("largo (23 dígitos)", ctx)
        self.assertLess(len(ctx), 2200)

        # Comando local /sistema (0 tokens LLM)
        resp = autoconocimiento.interceptar_chat("/sistema")
        self.assertIsNotNone(resp)
        self.assertIn("Vigilancia Rama (15 min)", resp)
        self.assertTrue(os.path.isfile(autoconocimiento.RUTA_MANIFIESTO))
        data = json.loads(Path(autoconocimiento.RUTA_MANIFIESTO).read_text(encoding="utf-8"))
        self.assertIn("modulos", data)
        self.assertIn("themis.py", data["modulos"])


if __name__ == "__main__":
    unittest.main()
