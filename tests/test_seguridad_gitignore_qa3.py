"""QA.3: guardas de seguridad del repositorio.

Verifica que `.gitignore` cubra secretos, bases SQLite locales y datos vivos del
consultorio, y que ninguno de esos archivos esté rastreado por Git.
Solo lee el `.gitignore` y el índice de Git: nunca abre archivos de datos vivos.
"""

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


REGLAS_OBLIGATORIAS = (
    ".env",
    "web_clave.txt",
    "correo_cuentas.json",
    "cpnu_cache.db",
    "correos_cola.sqlite",
    "perfil_abogado.json",
    "radicados.json",
    "terminos.json",
    "memoria_agente.db",
)

ARCHIVOS_NUNCA_RASTREADOS = (
    ".env",
    "web_clave.txt",
    "correo_cuentas.json",
    "perfil_abogado.json",
    "cpnu_cache.db",
    "correos_cola.sqlite",
    "memoria_agente.db",
)


def _lineas_gitignore():
    ruta = ROOT / ".gitignore"
    return [linea.strip() for linea in ruta.read_text(encoding="utf-8").splitlines()]


class SeguridadGitignoreTests(unittest.TestCase):
    def test_gitignore_cubre_secretos_bases_y_datos_vivos(self):
        lineas = set(_lineas_gitignore())
        faltantes = [regla for regla in REGLAS_OBLIGATORIAS if regla not in lineas]
        self.assertEqual([], faltantes, f"Faltan reglas en .gitignore: {faltantes}")

    def test_ningun_archivo_sensible_esta_rastreado(self):
        try:
            salida = subprocess.run(
                ["git", "ls-files"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            self.skipTest(f"Git no disponible: {exc}")
        if salida.returncode != 0:
            self.skipTest("El proyecto no está dentro de un repositorio Git")
        rastreados = {linea.strip() for linea in salida.stdout.splitlines() if linea.strip()}
        infractores = sorted(rastreados & set(ARCHIVOS_NUNCA_RASTREADOS))
        self.assertEqual([], infractores, f"Datos vivos/secretos rastreados: {infractores}")
        respaldos = sorted(n for n in rastreados if ".bak" in Path(n).name)
        self.assertEqual([], respaldos, f"Respaldos .bak rastreados: {respaldos[:5]}")

    def test_plantilla_env_de_ejemplo_sin_valores_reales(self):
        ejemplo = ROOT / ".env.example"
        if not ejemplo.is_file():
            self.skipTest("No hay .env.example en este repositorio")
        for linea in ejemplo.read_text(encoding="utf-8").splitlines():
            linea = linea.strip()
            if not linea or linea.startswith("#") or "=" not in linea:
                continue
            nombre, valor = linea.split("=", 1)
            self.assertEqual("", valor.strip(), f"{nombre} trae un valor real en .env.example")


if __name__ == "__main__":
    unittest.main()
