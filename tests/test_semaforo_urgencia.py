import json
import os
import sys
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import calendario_judicial
import casos
import gestion_radicados
import terminos_rama
import vigilancia_rama


class SemaforoUrgenciaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ruta_rad = os.path.join(self.tmp.name, "radicados.json")
        self.ruta_term = os.path.join(self.tmp.name, "terminos.json")
        self.ruta_xlsx = os.path.join(self.tmp.name, "Control_Terminos_Procesales_USB.xlsx")
        self.ruta_estado = os.path.join(self.tmp.name, "estado_vigilancia.json")
        self.ruta_tareas = os.path.join(self.tmp.name, "tareas.json")
        self.ruta_eventos = os.path.join(self.tmp.name, "eventos.json")
        self.ruta_meta = os.path.join(self.tmp.name, "casos_meta.json")
        self.carpeta_casos = os.path.join(self.tmp.name, "Casos")

        self.rad = "13001311000720250000100"
        with open(self.ruta_rad, "w", encoding="utf-8") as f:
            json.dump({
                "procesos": [{
                    "nombre": "PEREZ VS GOMEZ",
                    "radicado": self.rad,
                    "despacho": "JUZGADO 07 DE FAMILIA CARTAGENA",
                    "activo": True,
                    "estado_consulta": "ok_con_resultados",
                }]
            }, f, ensure_ascii=False)

        for patcher in (
            mock.patch.object(terminos_rama, "RUTA_JSON", self.ruta_rad),
            mock.patch.object(terminos_rama, "RUTA_TERMINOS", self.ruta_term),
            mock.patch.object(terminos_rama, "CARPETA_SALIDA", self.tmp.name),
            mock.patch.object(terminos_rama, "RUTA_XLSX", self.ruta_xlsx),
            mock.patch.object(vigilancia_rama, "RUTA_JSON", self.ruta_rad),
            mock.patch.object(vigilancia_rama, "RUTA_ESTADO", self.ruta_estado),
            mock.patch.object(vigilancia_rama, "CARPETA_INFORMES", self.tmp.name),
            mock.patch.object(gestion_radicados, "RUTA_JSON", self.ruta_rad),
            mock.patch.object(casos, "RAIZ", self.tmp.name),
            mock.patch.object(casos, "CARPETA_CASOS", self.carpeta_casos),
            mock.patch.object(casos, "RUTA_TAREAS", self.ruta_tareas),
            mock.patch.object(casos, "RUTA_EVENTOS", self.ruta_eventos),
            mock.patch.object(casos, "RUTA_META", self.ruta_meta),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_clasificacion_cuatro_niveles_con_dias_habiles_colombia(self):
        # Jueves 2026-08-06 (2026-08-07 es festivo Batalla de Boyacá; 8 y 9 fin de semana)
        hoy = date(2026, 8, 6)
        s_venc = calendario_judicial.calcular_semaforo_urgencia(
            fecha_vencimiento_iso="2026-08-05", hoy=hoy
        )
        s_hoy = calendario_judicial.calcular_semaforo_urgencia(
            fecha_vencimiento_iso="2026-08-06", hoy=hoy
        )
        # 2 días hábiles después de 2026-08-06 -> lunes 10 (1) y martes 11 (2) => ROJO
        s_rojo = calendario_judicial.calcular_semaforo_urgencia(
            fecha_vencimiento_iso="2026-08-11", hoy=hoy
        )
        # 3 días hábiles -> miércoles 12 => AMARILLO
        s_amarillo = calendario_judicial.calcular_semaforo_urgencia(
            fecha_vencimiento_iso="2026-08-12", hoy=hoy
        )
        # 6 días hábiles (salta festivo Emiliani 2026-08-17 Asunción) -> martes 18 => VERDE
        s_verde = calendario_judicial.calcular_semaforo_urgencia(
            fecha_vencimiento_iso="2026-08-18", hoy=hoy
        )

        self.assertEqual(s_venc["nivel"], "vencido")
        self.assertEqual(s_venc["dias_restantes"], -1)
        self.assertTrue(s_venc["es_urgente"])

        self.assertEqual(s_hoy["nivel"], "rojo")
        self.assertTrue(s_hoy["vence_hoy"])
        self.assertIn("VENCE HOY", s_hoy["etiqueta"])

        self.assertEqual(s_rojo["nivel"], "rojo")
        self.assertEqual(s_rojo["dias_restantes"], 2)
        self.assertTrue(s_rojo["es_urgente"])

        self.assertEqual(s_amarillo["nivel"], "amarillo")
        self.assertEqual(s_amarillo["dias_restantes"], 3)
        self.assertTrue(s_amarillo["es_alerta"])
        self.assertFalse(s_amarillo["es_urgente"])

        self.assertEqual(s_verde["nivel"], "verde")
        self.assertEqual(s_verde["dias_restantes"], 6)
        self.assertFalse(s_verde["es_alerta"])

    def test_reportes_excel_y_vigilancia_exponen_cuatro_estados(self):
        hoy = date(2026, 8, 6)
        datos = {
            "terminos": [
                {
                    "id": "t_venc", "proceso": "PEREZ VS GOMEZ", "radicado": self.rad,
                    "despacho": "JUZGADO 07", "fecha_notificacion": "2026-07-30",
                    "inicio_computo": "2026-07-31", "dias_habiles": 3,
                    "fecha_vencimiento": "2026-08-04", "concepto": "Subsanar demanda",
                    "estado": "activo", "incluir_vacancia": True,
                },
                {
                    "id": "t_rojo", "proceso": "PEREZ VS GOMEZ", "radicado": self.rad,
                    "despacho": "JUZGADO 07", "fecha_notificacion": "2026-08-05",
                    "inicio_computo": "2026-08-06", "dias_habiles": 1,
                    "fecha_vencimiento": "2026-08-06", "concepto": "Recurso reposición",
                    "estado": "activo", "incluir_vacancia": True,
                },
                {
                    "id": "t_amar", "proceso": "PEREZ VS GOMEZ", "radicado": self.rad,
                    "despacho": "JUZGADO 07", "fecha_notificacion": "2026-08-06",
                    "inicio_computo": "2026-08-10", "dias_habiles": 4,
                    "fecha_vencimiento": "2026-08-13", "concepto": "Traslado excepciones",
                    "estado": "activo", "incluir_vacancia": True,
                },
                {
                    "id": "t_verd", "proceso": "PEREZ VS GOMEZ", "radicado": self.rad,
                    "despacho": "JUZGADO 07", "fecha_notificacion": "2026-08-06",
                    "inicio_computo": "2026-08-10", "dias_habiles": 10,
                    "fecha_vencimiento": "2026-08-24", "concepto": "Contestación demanda",
                    "estado": "activo", "incluir_vacancia": True,
                },
            ]
        }
        with open(self.ruta_term, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False)

        ruta = terminos_rama.exportar_excel_terminos(datos, hoy=hoy)
        self.assertTrue(os.path.isfile(ruta))
        with zipfile.ZipFile(ruta, "r") as z:
            s1 = z.read("xl/worksheets/sheet1.xml").decode("utf-8")
            s2 = z.read("xl/worksheets/sheet2.xml").decode("utf-8")
        self.assertIn("VENCIDO", s1)
        self.assertIn("ROJO · ¡VENCE HOY!", s1)
        self.assertIn("AMARILLO · Próximo", s1)
        self.assertIn("VERDE · En término", s1)
        self.assertIn("Semáforo VENCIDO", s2)
        self.assertIn("Semáforo ROJO", s2)
        self.assertIn("Semáforo AMARILLO", s2)
        self.assertIn("Semáforo VERDE", s2)

        por_rad, conteos = vigilancia_rama._mapa_terminos_por_radicado(hoy=hoy)
        self.assertEqual(conteos["vencido"], 1)
        self.assertEqual(conteos["rojo"], 1)
        self.assertEqual(conteos["amarillo"], 1)
        self.assertEqual(conteos["verde"], 1)
        self.assertEqual(por_rad[self.rad]["nivel"], "vencido")

        ruta_pub, total_pub, _nov, meta = vigilancia_rama.exportar_excel_publicaciones([], retornar_meta=True)
        self.assertEqual(total_pub, 1)
        self.assertTrue(os.path.isfile(ruta_pub))
        chat_txt = vigilancia_rama._formatear_respuesta_chat(ruta_pub, total_pub, 0, {"terminos": conteos}, 0.2)
        self.assertIn("Semáforo de términos: 1 vencido(s), 1 rojo(s), 1 amarillo(s), 1 verde(s)", chat_txt)

    def test_casos_agenda_y_ui_exponen_semaforo_consistente(self):
        hoy = date(2026, 8, 6)
        datos = {
            "terminos": [
                {
                    "id": "t_amar", "proceso": "PEREZ VS GOMEZ", "radicado": self.rad,
                    "despacho": "JUZGADO 07", "fecha_notificacion": "2026-08-06",
                    "inicio_computo": "2026-08-10", "dias_habiles": 4,
                    "fecha_vencimiento": "2026-08-13", "concepto": "Traslado de liquidación",
                    "estado": "activo", "incluir_vacancia": True,
                },
                {
                    "id": "t_verd", "proceso": "PEREZ VS GOMEZ", "radicado": self.rad,
                    "despacho": "JUZGADO 07", "fecha_notificacion": "2026-08-06",
                    "inicio_computo": "2026-08-10", "dias_habiles": 10,
                    "fecha_vencimiento": "2026-08-24", "concepto": "Contestación",
                    "estado": "activo", "incluir_vacancia": True,
                },
            ]
        }
        with open(self.ruta_term, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False)

        items = casos._terminos(hoy=hoy)
        self.assertEqual(len(items), 2)
        por_id = {x["id"]: x for x in items}
        self.assertEqual(por_id["t_amar"]["semaforo"], "amarillo")
        self.assertEqual(por_id["t_verd"]["semaforo"], "verde")

        res_proc = casos.semaforo_proceso(self.rad, hoy=hoy)
        self.assertEqual(res_proc["amarillo"], 1)
        self.assertEqual(res_proc["verde"], 1)
        self.assertEqual(res_proc["peor_nivel"], "amarillo")

        html = (ROOT / "gemma_ui.html").read_text(encoding="utf-8")
        self.assertIn("function badgeSemaforo", html)
        self.assertIn("badgeSemaforo(p.semaforo)", html)


if __name__ == "__main__":
    unittest.main()
