import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import aprendizaje_autonomo
import enrutador_intenciones
import vigilancia_rama


class InterceptorRevisionRamaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_preguntas_sobre_errores_no_disparan_rama_ni_repiten_informe(self):
        frases_error = (
            "¿Por qué salió error al revisar mis procesos en Rama Judicial?",
            "¿Qué error tiene la consulta del proceso de Rita?",
            "Explícame qué significa revisión parcial en publicaciones procesales",
            "Hubo un fallo en el estado de los procesos, ¿qué pasó?",
            "¿Por qué dice consulta no confirmada en el proceso de Jorge?",
            "¿Cuál fue el problema con las novedades de la Rama?",
            "No cargó la consulta de mis procesos, ¿cómo soluciono el error?",
        )
        with mock.patch.object(vigilancia_rama, "ciclo_vigilancia") as m_ciclo, \
             mock.patch.object(vigilancia_rama, "exportar_excel_publicaciones") as m_excel, \
             mock.patch.object(vigilancia_rama, "cargar_procesos") as m_cargar:
            for frase in frases_error:
                self.assertIsNone(enrutador_intenciones.clasificar_intencion(frase), frase)
                self.assertIsNone(vigilancia_rama.interceptar_chat(frase), frase)
            m_ciclo.assert_not_called()
            m_excel.assert_not_called()
            m_cargar.assert_not_called()

    def test_explicaciones_de_procesos_no_disparan_rama_ni_repiten_informe(self):
        frases_explicacion = (
            "Explícame el proceso de Ejemplo Demandante",
            "¿De qué trata el proceso de alimentos de Ana?",
            "Analiza el estado del proceso y dime qué sigue",
            "Háblame de mis procesos de familia",
            "Resume el expediente de Ana Milena",
            "¿Qué debo hacer ahora en el proceso de Rita?",
            "Cuéntame sobre los procesos registrados",
        )
        with mock.patch.object(vigilancia_rama, "ciclo_vigilancia") as m_ciclo, \
             mock.patch.object(vigilancia_rama, "exportar_excel_publicaciones") as m_excel:
            for frase in frases_explicacion:
                self.assertIsNone(enrutador_intenciones.clasificar_intencion(frase), frase)
                self.assertIsNone(vigilancia_rama.interceptar_chat(frase), frase)
            m_ciclo.assert_not_called()
            m_excel.assert_not_called()

        self.assertEqual(
            enrutador_intenciones.clasificar_intencion("¿Cómo va el proceso de Jorge?"),
            "vigilancia_rama",
        )

    def test_ordenes_explicitas_de_revision_si_disparan_vigilancia_rama(self):
        ordenes = (
            "Consulta el estado de mis procesos en Rama Judicial",
            "Consulta el estado de los procesos en rama judicial",
            "Busca novedades de Rama Judicial para Ejemplo Demandante",
            "Revisa publicaciones procesales de mis expedientes",
            "Verifica publicaciones procesales",
            "Verifica publicaciones en vivo",
            "Revisar el proceso de Ana (radicado 13001311000720240012300) en Rama Judicial y sus últimas actuaciones.",
            "Genera el Excel de publicaciones procesales",
            "Revisa mis procesos",
        )
        for orden in ordenes:
            self.assertEqual(enrutador_intenciones.clasificar_intencion(orden), "vigilancia_rama", orden)

        ruta_xlsx = os.path.join(self.tmp.name, "informe.xlsx")
        fake_est = {
            "excel_generado": ruta_xlsx,
            "total_excel": 1,
            "con_novedad_excel": 0,
            "resumen_excel": {"verificados_completos": 1, "revisiones_parciales": 0, "errores_portal": 0},
        }
        with mock.patch.object(vigilancia_rama, "cargar_procesos", return_value=[{"nombre": "ANA", "radicado": "13001311000720240012300"}]), \
             mock.patch.object(vigilancia_rama, "ciclo_vigilancia", return_value=fake_est) as m_ciclo, \
             mock.patch.object(vigilancia_rama, "_abrir_excel_si_escritorio"), \
             mock.patch.object(vigilancia_rama, "_formatear_respuesta_chat", return_value="INFORME OK"):
            res = vigilancia_rama.interceptar_chat("Verifica publicaciones en vivo")
            self.assertEqual(res, "INFORME OK")
            m_ciclo.assert_called_once()

    def test_otras_intenciones_y_sin_via_rapida_para_vigilancia(self):
        self.assertIn("vigilancia_rama", aprendizaje_autonomo.MODULOS_SIN_VIA_RAPIDA)
        self.assertEqual(enrutador_intenciones.clasificar_intencion("Redacta un impulso procesal para Rita"), "generar_memorial")
        self.assertEqual(enrutador_intenciones.clasificar_intencion("Calcula 15 días hábiles desde el 10 de junio"), "terminos_rama")
        self.assertEqual(enrutador_intenciones.clasificar_intencion("Mis reglas"), "reglas_permanentes")
        self.assertEqual(enrutador_intenciones.clasificar_intencion("/grill-me audiencia inicial"), "modo_interrogatorio")


if __name__ == "__main__":
    unittest.main()
