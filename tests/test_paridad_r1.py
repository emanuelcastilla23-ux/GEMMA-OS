import hashlib
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

GEMMA_ROOT = Path(__file__).resolve().parents[1]
AVATAR_ROOT = Path.home() / "avatar"

MODULOS_PARIDAD_EXACTA = (
    "gestion_radicados.py",
    "revisar_rama.py",
    "descargar_rama.py",
    "vigilancia_rama.py",
    "radicado_flexible.py",
    "cpnu_cache.py",
    "adjuntos_actuaciones.py",
    "ocr_pdf_rama.py",
    "casos.py",
    "acciones_ia.py",
    "actualizacion.py",
    "aviso_actualizacion.py",
    "hud_prompt.py",
    "formato_radicado.py",
)

TESTS_PARIDAD_EXACTA = (
    "tests/test_registro_radicado.py",
    "tests/test_concurrencia_radicados.py",
    "tests/test_tareas_corruptas.py",
    "tests/test_acciones_ia_errores.py",
    "tests/test_interceptor_revision_rama.py",
    "tests/test_actualizacion_y_agenda_ics.py",
    "tests/test_reintentos_rama.py",
    "tests/test_cpnu_cache_sqlite.py",
    "tests/test_adjuntos_actuaciones.py",
    "tests/test_ocr_pdf_rama.py",
    "tests/test_categorias_y_radicados_atipicos.py",
    "tests/test_paridad_r1.py",
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ParidadR1Tests(unittest.TestCase):
    @unittest.skipIf(not AVATAR_ROOT.is_dir(), "Se requiere ~/avatar")
    def test_paridad_binaria_modulos_core_0b_y_r1(self):
        if not (GEMMA_ROOT.is_dir() and AVATAR_ROOT.is_dir()):
            self.skipTest("Se requieren ambos repositorios GEMMA-OS y avatar")
        for rel in MODULOS_PARIDAD_EXACTA:
            p_g = GEMMA_ROOT / rel
            p_a = AVATAR_ROOT / rel
            self.assertTrue(p_g.is_file(), f"Falta en GEMMA-OS: {rel}")
            self.assertTrue(p_a.is_file(), f"Falta en avatar: {rel}")
            self.assertEqual(_sha256(p_g), _sha256(p_a), f"Desincronizado: {rel}")

    @unittest.skipIf(not AVATAR_ROOT.is_dir(), "Se requiere ~/avatar")
    def test_paridad_binaria_tests_nuevos_0b_y_r1(self):
        if not (GEMMA_ROOT.is_dir() and AVATAR_ROOT.is_dir()):
            self.skipTest("Se requieren ambos repositorios GEMMA-OS y avatar")
        for rel in TESTS_PARIDAD_EXACTA:
            p_g = GEMMA_ROOT / rel
            p_a = AVATAR_ROOT / rel
            self.assertTrue(p_g.is_file(), f"Falta test en GEMMA-OS: {rel}")
            self.assertTrue(p_a.is_file(), f"Falta test en avatar: {rel}")
            self.assertEqual(_sha256(p_g), _sha256(p_a), f"Test desincronizado: {rel}")

    def test_simbolos_r1_y_0b_presentes_en_repo_actual(self):
        import acciones_ia
        import actualizacion
        import adjuntos_actuaciones
        import aprendizaje_autonomo
        import casos
        import cpnu_cache
        import enrutador_intenciones
        import gestion_radicados
        import ocr_pdf_rama
        import radicado_flexible
        import revisar_rama

        self.assertEqual(revisar_rama.MAX_PAGINAS_SEGURIDAD_CORTO, 60)
        self.assertTrue(callable(revisar_rama.limite_paginas_fase))
        self.assertTrue(callable(revisar_rama.paginas_totales))
        self.assertTrue(callable(revisar_rama.reiniciar_estado_consulta_query))
        self.assertTrue(callable(cpnu_cache.consultar_cpnu_incremental))
        self.assertTrue(callable(adjuntos_actuaciones.procesar_adjuntos_actuacion))
        self.assertTrue(callable(ocr_pdf_rama.extraer_texto_pdf))
        self.assertTrue(callable(radicado_flexible.analizar_radicado))
        self.assertTrue(callable(gestion_radicados.bloqueo_radicados))
        self.assertTrue(hasattr(casos, "ArchivoTareasCorruptoError"))
        self.assertTrue(callable(acciones_ia.limpiar_fugas_prompt))
        self.assertTrue(callable(enrutador_intenciones.es_orden_revision_rama))
        # Objetos de memorial compartidos: tutela y derecho de petición también
        # pertenecen al generador de memoriales (paridad 0B/R1).
        for frase in (
            "Redacta una tutela contra la EPS",
            "Redacta un derecho de petición a la DIAN",
            "Redacta una acción de tutela",
        ):
            self.assertEqual(
                "generar_memorial",
                enrutador_intenciones.clasificar_intencion(frase),
                frase,
            )
        # Las preguntas conceptuales siguen yendo al motor general.
        for frase in ("¿Qué es una tutela?", "¿Qué es un derecho de petición?"):
            self.assertIsNone(enrutador_intenciones.clasificar_intencion(frase), frase)
        self.assertIn("vigilancia_rama", aprendizaje_autonomo.MODULOS_SIN_VIA_RAPIDA)
        self.assertTrue(callable(actualizacion.busqueda_en_curso))


if __name__ == "__main__":
    unittest.main()
