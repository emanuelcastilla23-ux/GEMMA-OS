import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import descargar_rama
import gestion_radicados
import radicado_flexible as rf
import revisar_rama


class CategoriasYRadicadosAtipicosTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ruta = os.path.join(self.tmp.name, "radicados.json")
        self.bitacora = mock.MagicMock()
        for p in (
            mock.patch.object(gestion_radicados, "RUTA_JSON", self.ruta),
            mock.patch.dict(sys.modules, {"bitacora_consultorio": self.bitacora}),
        ):
            p.start()
            self.addCleanup(p.stop)

    def test_catalogo_completo_33_departamentos_y_categorias_judiciales(self):
        self.assertEqual(len(rf.DEPTOS_COLOMBIA), 33)
        self.assertEqual(rf.DEPTOS_COLOMBIA["54"], "norte de santander")
        self.assertEqual(rf.DEPTOS_COLOMBIA["68"], "santander")
        self.assertEqual(rf.DEPTOS_COLOMBIA["91"], "amazonas")

        for categoria in (
            "pequenas causas",
            "ejecucion de penas",
            "ejecucion civil",
            "restitucion de tierras",
            "penal especializado",
            "constitucional",
            "disciplinaria",
            "adolescentes",
            "agrario",
            "justicia y paz",
        ):
            self.assertIn(categoria, revisar_rama.ESPECIALIDADES_CONOCIDAS)

        # Perfil de despacho para Altas Cortes y categorías especializadas
        p_ce = revisar_rama.perfil_despacho({
            "radicado": "11001-03-33-000-2023-00123-00 (69874)",
            "despacho": "CONSEJO DE ESTADO SECCION TERCERA BOGOTA",
        })
        self.assertIn("consejo de estado", p_ce["corporaciones"])
        self.assertIn("administrativo", p_ce["especialidades"])

        p_pc = descargar_rama.derivar_filtros({
            "radicado": "13001418900220250045600",
            "despacho": "JUZGADO 02 DE PEQUENAS CAUSAS Y COMPETENCIA MULTIPLE DE CARTAGENA",
        })
        self.assertEqual(p_pc["entidad"], "JUZGADO DE PEQUENAS CAUSAS")
        self.assertEqual(p_pc["muni"], "CARTAGENA")
        self.assertEqual(p_pc["esp"], "PROMISCUO")

        # Barrera de conflictos: Cúcuta (54) no se confunde con Bucaramanga (68)
        p_cuc = revisar_rama.perfil_despacho({
            "radicado": "54001310300120250010000",
            "despacho": "JUZGADO 01 CIVIL DEL CIRCUITO DE CUCUTA",
        })
        self.assertTrue(revisar_rama._tiene_conflicto_despacho("juzgado 01 civil bucaramanga", "", p_cuc))
        self.assertFalse(revisar_rama._tiene_conflicto_despacho("juzgado 01 civil cucuta", "", p_cuc))

    def test_radicados_complejos_y_atipicos_normalizacion_coincidencia_y_fases(self):
        casos_validos = [
            ("11001-03-24-000-2023-00123-00 (69874)", "11001032400020230012300", "cunr_23"),
            ("13001-31-10-007-2024-00123-01 C2", "13001311000720240012301", "cunr_23"),
            ("130016001128202401234", "130016001128202401234", "spoa_21"),
            ("T-9.876.543", "T-9876543", "constitucional"),
            ("SU-120/25", "SU-120-2025", "constitucional"),
            ("D-15432", "D-15432", "constitucional"),
            ("CJC-0045", "CJC-0045", "constitucional"),
            ("STC12345-2025", "STC12345-2025", "alta_corte"),
            ("2024-123456", "2024-123456", "corto"),
            ("00411-2023", "2023-00411", "corto"),
            ("2024-00123-BIS", "2024-00123-BIS", "corto"),
        ]
        for crudo, esperado, tipo in casos_validos:
            info = rf.analizar_radicado(crudo)
            self.assertIsNotNone(info, crudo)
            self.assertEqual(info["normalizado"], esperado, crudo)
            self.assertEqual(info["tipo"], tipo, crudo)
            self.assertEqual(gestion_radicados.normalizar_radicado(crudo), esperado, crudo)

        # Coincidencia entre instancias (00 vs 01 del mismo expediente raíz de 21 dígitos)
        self.assertEqual(
            rf.coincide("Auto Tribunal 13001-31-10-007-2024-00123-01", "13001311000720240012300"),
            "completo",
        )
        # Coincidencia Corte Constitucional con y sin puntos de miles
        self.assertEqual(rf.coincide("Sentencia expediente T-9876543 tutela", "T-9.876.543"), "completo")
        self.assertEqual(rf.coincide("Auto STC 12345-2025 Sala Civil", "STC12345-2025"), "completo")
        self.assertEqual(rf.coincide("Audiencia CUI 13001-60-01128-2024-01234", "130016001128202401234"), "completo")

        # Planificación de fases para radicados atípicos y registro en gestion_radicados
        self.assertIn("largo", revisar_rama.planificar_fases({"radicado": "T-9.876.543", "nombre": "ANA PEREZ"}))
        self.assertIn("largo", revisar_rama.planificar_fases({"radicado": "130016001128202401234", "nombre": "LUIS DIAZ"}))
        res_reg = gestion_radicados.registrar_datos("Ana Perez", "T-9.876.543", "Corte Constitucional")
        self.assertIn("registrado", res_reg)

    def test_rechaza_texto_libre_y_radicados_invalidos_compatibilidad_0b1(self):
        for invalido in ("", "hola mundo", "radicado 202412345", "12345", "20241234", "1300131030042025001230", None):
            self.assertEqual(gestion_radicados.normalizar_radicado(invalido), "", repr(invalido))


if __name__ == "__main__":
    unittest.main()
