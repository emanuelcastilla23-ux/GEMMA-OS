import json
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import calendario_judicial as cj
import gestion_radicados
import terminos_rama


class CalendarioJudicialTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg_path = os.path.join(self.tmp.name, "vacancia_judicial.json")
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                cj.ENV_VACANCIA_CONFIG: self.cfg_path,
                cj.ENV_VACANCIA_JSON: "",
                cj.ENV_VACANCIA_ACTIVA: "",
                cj.ENV_VACANCIA_SEMANA_SANTA: "",
            },
        )
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)

    def test_festivos_ley_emiliani_2024_2025_2026(self):
        f2024 = cj.festivos_colombia(2024)
        self.assertIn(date(2024, 3, 28), f2024)  # Jueves Santo
        self.assertIn(date(2024, 3, 29), f2024)  # Viernes Santo
        self.assertIn(date(2024, 5, 13), f2024)  # Ascensión (Emiliani)
        self.assertIn(date(2024, 6, 3), f2024)   # Corpus Christi (Emiliani)
        self.assertIn(date(2024, 6, 10), f2024)  # Sagrado Corazón (Emiliani)

        # 2025: San Pedro y San Pablo (jun 29 dom -> jun 30 lun) coincide con Sagrado Corazón
        f2025_det = cj.festivos_colombia_detallados(2025)
        self.assertEqual(len(f2025_det), 17)
        self.assertIn("San Pedro y San Pablo", f2025_det[date(2025, 6, 30)])
        self.assertIn("Sagrado Corazón", f2025_det[date(2025, 6, 30)])
        self.assertIn(date(2025, 4, 17), f2025_det)
        self.assertIn(date(2025, 4, 18), f2025_det)
        self.assertIn(date(2025, 6, 2), f2025_det)
        self.assertIn(date(2025, 6, 23), f2025_det)

        # 2026: fijos, Emiliani trasladados y Emiliani que ya caen en lunes
        f2026 = cj.festivos_colombia(2026)
        self.assertEqual(len(f2026), 18)
        esperados_2026 = {
            date(2026, 1, 1),   # Año Nuevo
            date(2026, 1, 12),  # Reyes Magos (ene 6 mar -> ene 12 lun)
            date(2026, 3, 23),  # San José (mar 19 jue -> mar 23 lun)
            date(2026, 4, 2),   # Jueves Santo
            date(2026, 4, 3),   # Viernes Santo
            date(2026, 5, 1),   # Día del Trabajo (fijo)
            date(2026, 5, 18),  # Ascensión
            date(2026, 6, 8),   # Corpus Christi
            date(2026, 6, 15),  # Sagrado Corazón
            date(2026, 6, 29),  # San Pedro y San Pablo (ya es lunes)
            date(2026, 7, 20),  # Independencia (fijo)
            date(2026, 8, 7),   # Batalla de Boyacá (fijo)
            date(2026, 8, 17),  # Asunción (ago 15 sáb -> ago 17 lun)
            date(2026, 10, 12), # Día de la Raza (ya es lunes)
            date(2026, 11, 2),  # Todos los Santos (nov 1 dom -> nov 2 lun)
            date(2026, 11, 16), # Independencia de Cartagena (nov 11 mié -> nov 16 lun)
            date(2026, 12, 8),  # Inmaculada Concepción (fijo)
            date(2026, 12, 25), # Navidad (fijo)
        }
        self.assertEqual(f2026, esperados_2026)

    def test_vacancia_judicial_por_defecto_fin_anio_y_semana_santa(self):
        # Fin de año 2025-2026: 19 dic hábil, 20 dic - 10 ene vacancia, 11 ene dom, 12 ene Reyes -> 13 ene
        self.assertTrue(cj.es_dia_habil("2025-12-19"))
        self.assertFalse(cj.es_dia_habil("2025-12-20"))
        self.assertFalse(cj.es_dia_habil("2025-12-22"))
        self.assertIn("vacancia_judicial", cj.motivo_inhabil("2025-12-22"))
        self.assertFalse(cj.es_dia_habil("2026-01-09"))
        self.assertEqual(cj.siguiente_dia_habil("2025-12-19"), date(2026, 1, 13))

        # Semana Santa 2026 (Pascua 5 abr): lunes-miércoles 30 mar - 1 abr inhábiles por vacancia
        self.assertTrue(cj.es_dia_habil("2026-03-27"))
        for iso in ("2026-03-30", "2026-03-31", "2026-04-01"):
            self.assertFalse(cj.es_dia_habil(iso), iso)
            self.assertIn("Semana Santa", cj.motivo_inhabil(iso))
        self.assertEqual(cj.siguiente_dia_habil("2026-03-27"), date(2026, 4, 6))

    def test_vacancia_configurable_dict_archivo_y_entorno(self):
        # incluir_vacancia=False (ej. tutela o juzgado sin vacancia colectiva)
        self.assertTrue(cj.es_dia_habil("2026-03-30", incluir_vacancia=False))
        self.assertTrue(cj.es_dia_habil("2026-12-22", incluir_vacancia=False))
        # Festivos y fines de semana siguen siendo inhábiles
        self.assertFalse(cj.es_dia_habil("2026-04-02", incluir_vacancia=False))
        self.assertFalse(cj.es_dia_habil("2026-12-25", incluir_vacancia=False))
        self.assertFalse(cj.es_dia_habil("2026-12-26", incluir_vacancia=False))

        # Solo Semana Santa desactivada, fin de año activo
        cfg_sin_ss = {"semana_santa": False, "fin_de_anio": True}
        cal = cj.CalendarioJudicial(config=cfg_sin_ss)
        self.assertTrue(cal.es_dia_habil("2026-03-30"))
        self.assertFalse(cal.es_dia_habil("2026-12-22"))

        # Rango de fin de año personalizado + suspensión extraordinaria + persistencia en temp
        cfg_custom = {
            "activa": True,
            "fin_de_anio": True,
            "inicio_fin_anio": [12, 18],
            "fin_fin_anio": [1, 12],
            "semana_santa": True,
            "rangos_adicionales": [
                {"inicio": "2026-07-06", "fin": "2026-07-08", "motivo": "Vacancia especial"}
            ],
            "suspensiones": [
                {"inicio": "2026-09-14", "fin": "2026-09-16", "motivo": "Cierre extraordinario CSJ"}
            ],
            "fechas_habilitadas": ["2026-12-21"],
        }
        guardado = cj.guardar_config_vacancia(cfg_custom, ruta=self.cfg_path)
        self.assertEqual(os.path.abspath(guardado), os.path.abspath(self.cfg_path))
        self.assertTrue(os.path.isfile(self.cfg_path))

        # Al cargar vía ENV_VACANCIA_CONFIG respeta todo lo configurado
        self.assertFalse(cj.es_dia_habil("2026-12-18"))
        self.assertTrue(cj.es_dia_habil("2026-12-21"))  # fechas_habilitadas
        self.assertFalse(cj.es_dia_habil("2026-07-07"))
        self.assertIn("Vacancia especial", cj.motivo_inhabil("2026-07-07"))
        # Suspensión extraordinaria aplica incluso con incluir_vacancia=False
        self.assertFalse(cj.es_dia_habil("2026-09-15", incluir_vacancia=False))
        self.assertIn("Cierre extraordinario CSJ", cj.motivo_inhabil("2026-09-15", incluir_vacancia=False))

        # Override rápido por variable de entorno GEMMA_VACANCIA_ACTIVA=0
        with mock.patch.dict(os.environ, {cj.ENV_VACANCIA_ACTIVA: "0"}):
            self.assertTrue(cj.es_dia_habil("2026-12-18"))
            self.assertTrue(cj.es_dia_habil("2026-07-07"))

    def test_calculo_vencimiento_exacto_cgp_y_ley_2213(self):
        # 3 días hábiles desde miércoles 2026-06-10: jue 11 (1), vie 12 (2), lun 15 festivo -> mar 16 (3)
        ini, venc = cj.calcular_vencimiento("2026-06-10", 3)
        self.assertEqual((ini, venc), ("2026-06-11", "2026-06-16"))

        # 5 días hábiles desde viernes 2026-12-18 cruzando vacancia + Reyes 2027-01-11 -> mar 12 a lun 18 ene 2027
        ini2, venc2 = cj.calcular_vencimiento("2026-12-18", 5)
        self.assertEqual((ini2, venc2), ("2027-01-12", "2027-01-18"))

        # 3 días hábiles cruzando Semana Santa 2026: jue 26 mar -> vie 27 (1), lun 6 abr (2), mar 7 abr (3)
        ini3, venc3 = cj.calcular_vencimiento("2026-03-26", 3)
        self.assertEqual((ini3, venc3), ("2026-03-27", "2026-04-07"))

        # Ley 2213 art. 8 (notificación personal electrónica: 2 días hábiles de gracia + término)
        # Mensaje recibido mié 2026-06-03 -> gracia: jue 4, vie 5 -> lun 8 Corpus Christi -> inicia mar 9 jun
        det = cj.calcular_vencimiento_detallado(
            "2026-06-03",
            dias_habiles=3,
            tipo_notificacion="personal_electronica",
            hoy="2026-06-03",
        )
        self.assertEqual(det["dias_gracia_notificacion"], 2)
        self.assertEqual(det["fecha_notificacion_efectiva"], "2026-06-05")
        self.assertEqual(det["inicio_computo"], "2026-06-09")
        self.assertEqual(det["fecha_vencimiento"], "2026-06-11")
        self.assertTrue(any("Corpus Christi" in x["motivo"] for x in det["dias_inhabiles_intermedios"]))

        # Art. 118 inc. 4-5 CGP: término de 1 mes desde 2026-01-29 (inicio 2026-01-30) -> 28 feb 2026 es sáb -> lun 2 mar
        ini_m, venc_m = cj.calcular_vencimiento_meses_anios("2026-01-29", meses=1)
        self.assertEqual(ini_m, "2026-01-30")
        self.assertEqual(venc_m, "2026-03-02")

    def test_dias_habiles_restantes_incluye_fin_de_semana_post_vencimiento(self):
        # Vence viernes 2026-06-12 (lun 2026-06-15 es Sagrado Corazón)
        self.assertEqual(cj.dias_habiles_restantes("2026-06-12", hoy="2026-06-10"), 2)
        self.assertEqual(cj.dias_habiles_restantes("2026-06-12", hoy="2026-06-12"), 0)
        # Sábado, domingo y lunes festivo posteriores a un vencimiento del viernes son VENCIDOS (< 0), nunca 0
        self.assertLess(cj.dias_habiles_restantes("2026-06-12", hoy="2026-06-13"), 0)
        self.assertLess(cj.dias_habiles_restantes("2026-06-12", hoy="2026-06-14"), 0)
        self.assertLess(cj.dias_habiles_restantes("2026-06-12", hoy="2026-06-15"), 0)
        self.assertEqual(cj.dias_habiles_restantes("2026-06-12", hoy="2026-06-16"), -1)
        self.assertEqual(cj.dias_habiles_restantes("2026-06-12", hoy="2026-06-17"), -2)

    def test_integracion_terminos_rama_aislada(self):
        ruta_term = os.path.join(self.tmp.name, "terminos.json")
        ruta_rad = os.path.join(self.tmp.name, "radicados.json")
        ruta_xlsx = os.path.join(self.tmp.name, "Control_Terminos.xlsx")
        with open(ruta_rad, "w", encoding="utf-8") as f:
            json.dump({"procesos": [
                {"radicado": "13001311000720260010000", "activo": True},
                {"radicado": "13001311000720260020000", "activo": True},
            ]}, f)

        with mock.patch.object(terminos_rama, "RUTA_TERMINOS", ruta_term), \
             mock.patch.object(terminos_rama, "RUTA_JSON", ruta_rad), \
             mock.patch.object(gestion_radicados, "RUTA_JSON", ruta_rad), \
             mock.patch.object(terminos_rama, "CARPETA_SALIDA", self.tmp.name), \
             mock.patch.object(terminos_rama, "RUTA_XLSX", ruta_xlsx):
            self.assertTrue(terminos_rama.RUTA_TERMINOS.startswith(self.tmp.name))

            reg_vac = terminos_rama.registrar_termino(
                "PROCESO PRUEBA VACANCIA",
                "13001311000720260010000",
                "JUZGADO 07 FAMILIA CARTAGENA",
                "2026-03-26",
                3,
                "Ejecutoria con vacancia",
                incluir_vacancia=True,
            )
            self.assertEqual(reg_vac["inicio_computo"], "2026-03-27")
            self.assertEqual(reg_vac["fecha_vencimiento"], "2026-04-07")
            self.assertTrue(reg_vac["incluir_vacancia"])

            reg_sin_vac = terminos_rama.registrar_termino(
                "TUTELA PRUEBA",
                "13001311000720260020000",
                "JUZGADO 01 PENAL MUNICIPAL",
                "2026-03-26",
                3,
                "Impugnación tutela sin vacancia",
                incluir_vacancia=False,
            )
            self.assertEqual(reg_sin_vac["inicio_computo"], "2026-03-27")
            self.assertEqual(reg_sin_vac["fecha_vencimiento"], "2026-03-31")
            self.assertFalse(reg_sin_vac["incluir_vacancia"])

            self.assertTrue(os.path.isfile(ruta_term))
            self.assertTrue(os.path.isfile(ruta_xlsx))

            proximos, todos = terminos_rama.evaluar_alertas(umbral_dias=2)
            self.assertEqual(len(todos), 2)
            self.assertIsInstance(proximos, list)


if __name__ == "__main__":
    unittest.main()
