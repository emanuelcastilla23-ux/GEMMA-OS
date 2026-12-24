"""Blindaje de paridad SHA-256 de módulos críticos entre ~/GEMMA-OS y ~/avatar."""
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
AVATAR_ROOT = Path.home() / "avatar"

MODULOS_CRITICOS = (
    "plataforma.py",
    "persistencia_json.py",
    "telemetria_motores.py",
    "temperatura.py",
    "gestion_radicados.py",
    "vigilancia_rama.py",
    "vigilancia_fondo.py",
    "terminos_rama.py",
    "ocr_pdf_rama.py",
    "cpnu_cache.py",
    "casos.py",
    "memoria.py",
    "reglas_permanentes.py",
    "resiliencia.py",
    "degradacion_servicios.py",
    "actualizacion.py",
    "adjuntos_actuaciones.py",
    "calendario_judicial.py",
    "carpeta_probatoria.py",
    "descargar_rama.py",
    "revisar_rama.py",
    "bitacora_ejecucion.py",
    "formato_radicado.py",
    "radicado_flexible.py",
    "themis.py",
    "themis_base.py",
    "themis_calculos.py",
    "correo_cola.py",
    "correo_credenciales.py",
    "correo_gmail.py",
    "correo_outlook.py",
    "correo_asistente.py",
    "correo_intencion.py",
    "email_schema.py",
    "subprocess_compat.py",
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _cargar_modulo(nombre: str, ruta: Path):
    spec = importlib.util.spec_from_file_location(nombre, str(ruta))
    modulo = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(modulo)
    return modulo


class ParidadCriticosTests(unittest.TestCase):
    @unittest.skipIf(not AVATAR_ROOT.is_dir(), "Repositorio ~/avatar no disponible")
    def test_paridad_sha256_modulos_criticos(self):
        for nombre in MODULOS_CRITICOS:
            with self.subTest(modulo=nombre):
                gemma = ROOT / nombre
                avatar = AVATAR_ROOT / nombre
                self.assertTrue(gemma.is_file(), f"Falta {gemma}")
                self.assertTrue(avatar.is_file(), f"Falta {avatar}")
                self.assertEqual(
                    _sha256(gemma),
                    _sha256(avatar),
                    f"Desviación SHA-256 en {nombre} entre {ROOT} y {AVATAR_ROOT}",
                )

    def _verificar_telemetria_themis(self, modulo):
        self.assertIn("Themis", modulo.MOTORES)
        self.assertEqual(modulo.normalizar_motor("themis"), "Themis")
        self.assertEqual(modulo.normalizar_motor("Themis jurídico"), "Themis")
        with tempfile.TemporaryDirectory() as tmp:
            ruta = str(Path(tmp) / "estado_motores.json")
            with mock.patch.object(modulo, "RUTA", ruta):
                res = modulo.registrar_consumo("Themis", "consulta prueba", "respuesta ok")
                self.assertEqual(res["peticiones_hoy"], 1)
                self.assertEqual(res["peticiones_sesion"], 1)
                self.assertGreater(res["tokens_totales"], 0)
                guardado = json.loads(Path(ruta).read_text(encoding="utf-8"))
                self.assertIn("Themis", guardado)
                self.assertEqual(guardado["Themis"]["peticiones_hoy"], 1)

    def _verificar_temperatura_segura(self, modulo):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            ruta_temp = str(base / "config_temperatura.json")
            ruta_ui = base / "config_ui_editorial.json"
            with mock.patch.object(modulo, "BASE", str(base)), mock.patch.object(modulo, "RUTA", ruta_temp):
                # Sin archivos: usa POR_DEFECTO
                self.assertEqual(modulo._valores()["equilibrada"], modulo.POR_DEFECTO["equilibrada"])
                # config_ui_editorial.json corrupto: no rompe y cae en default
                ruta_ui.write_text("{json invalido", encoding="utf-8")
                self.assertEqual(modulo._valores()["equilibrada"], modulo.POR_DEFECTO["equilibrada"])
                # config_ui_editorial.json válido fuera de rango: clamp a [0.0, 1.0]
                ruta_ui.write_text(json.dumps({"temperatura": 1.8}), encoding="utf-8")
                self.assertEqual(modulo._valores()["equilibrada"], 1.0)
                # fijar_equilibrada persiste atómicamente y prioriza config_temperatura.json
                self.assertEqual(modulo.fijar_equilibrada(0.556), 0.56)
                guardado = json.loads(Path(ruta_temp).read_text(encoding="utf-8"))
                self.assertEqual(guardado["equilibrada"], 0.56)
                self.assertEqual(modulo._valores()["equilibrada"], 0.56)

    def test_telemetria_themis_en_gemma(self):
        self._verificar_telemetria_themis(_cargar_modulo("telemetria_gemma", ROOT / "telemetria_motores.py"))

    @unittest.skipIf(not AVATAR_ROOT.is_dir(), "Repositorio ~/avatar no disponible")
    def test_telemetria_themis_en_avatar(self):
        self._verificar_telemetria_themis(_cargar_modulo("telemetria_avatar", AVATAR_ROOT / "telemetria_motores.py"))

    def test_temperatura_en_gemma(self):
        self._verificar_temperatura_segura(_cargar_modulo("temperatura_gemma", ROOT / "temperatura.py"))

    @unittest.skipIf(not AVATAR_ROOT.is_dir(), "Repositorio ~/avatar no disponible")
    def test_temperatura_en_avatar(self):
        self._verificar_temperatura_segura(_cargar_modulo("temperatura_avatar", AVATAR_ROOT / "temperatura.py"))


if __name__ == "__main__":
    unittest.main()
