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
    "calendario_judicial.py",
    "carpeta_probatoria.py",
    "terminos_rama.py",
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
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class ParidadR2Tests(unittest.TestCase):
    @unittest.skipIf(not AVATAR_ROOT.is_dir(), "Se requiere ~/avatar")
    def test_paridad_binaria_modulos_core_0b_r1_y_r2(self):
        if not (GEMMA_ROOT.is_dir() and AVATAR_ROOT.is_dir()):
            self.skipTest("Se requieren ambos repositorios GEMMA-OS y avatar")
        for rel in MODULOS_PARIDAD_EXACTA + CONTROLES_PARIDAD_EXACTA:
            p_g = GEMMA_ROOT / rel
            p_a = AVATAR_ROOT / rel
            self.assertTrue(p_g.is_file(), f"Falta en GEMMA-OS: {rel}")
            self.assertTrue(p_a.is_file(), f"Falta en avatar: {rel}")
            self.assertEqual(_sha256(p_g), _sha256(p_a), f"Desincronizado: {rel}")

    @unittest.skipIf(not AVATAR_ROOT.is_dir(), "Se requiere ~/avatar")
    def test_paridad_binaria_todos_los_tests_0b_r1_y_r2(self):
        if not (GEMMA_ROOT.is_dir() and AVATAR_ROOT.is_dir()):
            self.skipTest("Se requieren ambos repositorios GEMMA-OS y avatar")
        for rel in TESTS_PARIDAD_EXACTA:
            p_g = GEMMA_ROOT / rel
            p_a = AVATAR_ROOT / rel
            self.assertTrue(p_g.is_file(), f"Falta test en GEMMA-OS: {rel}")
            self.assertTrue(p_a.is_file(), f"Falta test en avatar: {rel}")
            self.assertEqual(_sha256(p_g), _sha256(p_a), f"Test desincronizado: {rel}")

    def test_simbolos_y_hooks_ui_r2_presentes_en_repo_actual(self):
        import calendario_judicial
        import carpeta_probatoria
        import casos
        import descargar_rama
        import terminos_rama

        self.assertTrue(callable(calendario_judicial.calcular_semaforo_urgencia))
        self.assertTrue(callable(calendario_judicial.resumir_semaforos))
        self.assertTrue(callable(carpeta_probatoria.registrar_documento))
        self.assertTrue(callable(carpeta_probatoria.obtener_indice))
        self.assertTrue(callable(carpeta_probatoria.verificar_integridad))
        self.assertTrue(callable(carpeta_probatoria.resumen_carpeta_probatoria))
        self.assertTrue(callable(terminos_rama.alertas_terminos_radicado))
        self.assertTrue(callable(terminos_rama.estado_alerta_y_carpeta_proceso))
        self.assertTrue(callable(descargar_rama.registrar_descarga_probatoria))
        self.assertTrue(callable(casos.semaforo_proceso))

        ui_py = (ROOT / "ui_html.py").read_text(encoding="utf-8")
        ui_html = (ROOT / "gemma_ui.html").read_text(encoding="utf-8")
        self.assertIn("carpeta_probatoria_abrir", ui_py)
        self.assertIn("badgeSemaforo", ui_html)
        self.assertIn("abrirCarpetaProbatoria", ui_html)


if __name__ == "__main__":
    unittest.main()
