import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OTHER_ROOT = ROOT.parent / ("avatar" if ROOT.name == "GEMMA-OS" else "GEMMA-OS")


def _function_ast(path, name):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    node = next(
        (item for item in tree.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == name),
        None,
    )
    return ast.dump(node, include_attributes=False) if node else None


class ParidadBorradoDefinitivoTests(unittest.TestCase):
    def test_paridad_servicio_y_reconciliacion_entre_repos(self):
        funciones = {
            "gestion_radicados.py": (
                "radicados_activos",
                "eliminar_proceso_definitivo",
                "reconciliar_procesos_activos",
            ),
            "cpnu_cache.py": ("eliminar_radicado",),
            "terminos_rama.py": ("alertas_terminos_radicado",),
            "casos.py": ("_terminos", "agenda"),
        }
        for archivo, nombres in funciones.items():
            with self.subTest(archivo=archivo):
                izquierda = ROOT / archivo
                derecha = OTHER_ROOT / archivo
                for nombre in nombres:
                    self.assertIsNotNone(_function_ast(izquierda, nombre), f"falta {nombre} en {izquierda}")
                    self.assertEqual(_function_ast(izquierda, nombre), _function_ast(derecha, nombre), nombre)

    def test_paridad_confirmacion_ui_entre_repos(self):
        aviso = "Eliminación definitiva: borra también alertas de términos, agenda y carpeta local."
        html_gemma = (ROOT / "gemma_ui.html").read_text(encoding="utf-8")
        html_avatar = (OTHER_ROOT / "gemma_ui.html").read_text(encoding="utf-8")

        self.assertIn(aviso, html_gemma)
        self.assertIn(aviso, html_avatar)
        self.assertEqual(
            (ROOT / "tests" / "test_borrado_definitivo.py").read_bytes(),
            (OTHER_ROOT / "tests" / "test_borrado_definitivo.py").read_bytes(),
        )


if __name__ == "__main__":
    unittest.main()
