import hashlib
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

GEMMA_ROOT = Path(__file__).resolve().parents[1]
AVATAR_ROOT = Path.home() / "avatar"

MODULOS_PARIDAD_EXACTA = (
    # R3
    "resiliencia.py",
    "bitacora_ejecucion.py",
    "degradacion_servicios.py",
    "vigilancia_fondo.py",
    # R2
    "calendario_judicial.py",
    "carpeta_probatoria.py",
    "terminos_rama.py",
    # 0B + R1
    "vigilancia_rama.py",
    "revisar_rama.py",
    "descargar_rama.py",
    "gestion_radicados.py",
    "radicado_flexible.py",
    "cpnu_cache.py",
    "adjuntos_actuaciones.py",
    "ocr_pdf_rama.py",
    "casos.py",
    "acciones_ia.py",
    "actualizacion.py",
    "aviso_actualizacion.py",
    "hud_prompt.py",
    "themis.py",
    "formato_radicado.py",
)

CONTROLES_PARIDAD_EXACTA = (
    ".loop_rama_0b.md",
    ".loop_rama_r1.md",
    ".loop_rama_r2.md",
    ".loop_rama_r3.md",
)

TESTS_PARIDAD_EXACTA = (
    # 0B
    "tests/test_registro_radicado.py",
    "tests/test_concurrencia_radicados.py",
    "tests/test_tareas_corruptas.py",
    "tests/test_acciones_ia_errores.py",
    "tests/test_interceptor_revision_rama.py",
    "tests/test_actualizacion_y_agenda_ics.py",
    # R1
    "tests/test_reintentos_rama.py",
    "tests/test_cpnu_cache_sqlite.py",
    "tests/test_adjuntos_actuaciones.py",
    "tests/test_ocr_pdf_rama.py",
    "tests/test_categorias_y_radicados_atipicos.py",
    "tests/test_paridad_r1.py",
    # R2
    "tests/test_calendario_judicial.py",
    "tests/test_semaforo_urgencia.py",
    "tests/test_carpeta_probatoria.py",
    "tests/test_integracion_alertas_y_carpeta.py",
    "tests/test_paridad_r2.py",
    # R3
    "tests/test_resiliencia_r3.py",
    "tests/test_bitacora_ejecucion_r3.py",
    "tests/test_degradacion_r3.py",
    "tests/test_paridad_r3.py",
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ParidadR3Tests(unittest.TestCase):
    @unittest.skipIf(not AVATAR_ROOT.is_dir(), "Se requiere ~/avatar")
    def test_paridad_binaria_modulos_core_0b_r1_r2_y_r3(self):
        if not (GEMMA_ROOT.is_dir() and AVATAR_ROOT.is_dir()):
            self.skipTest("Se requieren ambos repositorios GEMMA-OS y avatar")
        for rel in MODULOS_PARIDAD_EXACTA + CONTROLES_PARIDAD_EXACTA:
            p_g = GEMMA_ROOT / rel
            p_a = AVATAR_ROOT / rel
            self.assertTrue(p_g.is_file(), f"Falta en GEMMA-OS: {rel}")
            self.assertTrue(p_a.is_file(), f"Falta en avatar: {rel}")
            self.assertEqual(_sha256(p_g), _sha256(p_a), f"Desincronizado: {rel}")

    @unittest.skipIf(not AVATAR_ROOT.is_dir(), "Se requiere ~/avatar")
    def test_paridad_binaria_todos_los_tests_nuevos_0b_r1_r2_y_r3(self):
        if not (GEMMA_ROOT.is_dir() and AVATAR_ROOT.is_dir()):
            self.skipTest("Se requieren ambos repositorios GEMMA-OS y avatar")
        for rel in TESTS_PARIDAD_EXACTA:
            p_g = GEMMA_ROOT / rel
            p_a = AVATAR_ROOT / rel
            self.assertTrue(p_g.is_file(), f"Falta test en GEMMA-OS: {rel}")
            self.assertTrue(p_a.is_file(), f"Falta test en avatar: {rel}")
            self.assertEqual(_sha256(p_g), _sha256(p_a), f"Test desincronizado: {rel}")

    def test_simbolos_e_integraciones_r3_presentes_en_repo_actual(self):
        import bitacora_consultorio
        import bitacora_ejecucion
        import cpnu_cache
        import degradacion_servicios
        import enrutador_intenciones
        import resiliencia
        import vigilancia_rama

        self.assertTrue(callable(resiliencia.validar_timeout))
        self.assertTrue(callable(resiliencia.calcular_backoff))
        self.assertTrue(callable(resiliencia.ejecutar_con_reintentos))
        self.assertTrue(callable(resiliencia.http_get_json))
        self.assertTrue(callable(resiliencia.http_get_bytes))
        self.assertTrue(callable(resiliencia.ejecutar_proceso_auxiliar))

        self.assertEqual(bitacora_ejecucion.NIVELES_VALIDOS, ("INFO", "WARN", "ERROR"))
        self.assertTrue(callable(bitacora_ejecucion.registrar))
        self.assertTrue(callable(bitacora_ejecucion.sanitizar_texto))
        self.assertTrue(callable(bitacora_ejecucion.escribir_bytes_atomico))
        self.assertTrue(callable(bitacora_consultorio.registrar_evento))

        self.assertTrue(callable(degradacion_servicios.diagnosticar_fallo_externo))
        self.assertTrue(callable(degradacion_servicios.ejecutar_lote_resiliente))
        self.assertTrue(callable(degradacion_servicios.reanudar_operacion))
        self.assertTrue(callable(cpnu_cache.reanudar_cpnu_pendientes))
        self.assertTrue(callable(vigilancia_rama.reanudar_pendientes))
        self.assertTrue(enrutador_intenciones.es_orden_revision_rama("Reanuda pendientes de la rama"))

        ui_py = (ROOT / "ui_html.py").read_text(encoding="utf-8")
        self.assertIn("causa_real", ui_py)
        self.assertIn("mensaje_usuario", ui_py)


if __name__ == "__main__":
    unittest.main()
