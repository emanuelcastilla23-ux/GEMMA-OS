import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import autoconocimiento
import memoria
import memoria_agente


class MemoriaPersistenteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "memoria_agente.db")
        self._env_patch = mock.patch.dict(
            os.environ,
            {
                "GEMMA_MEMORIA_DB": self.db_path,
                "GEMMA_MEMORIA_NO_MIGRAR": "1",
            },
        )
        self._env_patch.start()
        memoria_agente._DB_LISTAS.clear()

    def tearDown(self):
        self._env_patch.stop()
        memoria_agente._DB_LISTAS.clear()
        self.tmp.cleanup()

    def test_guardado_deduplicacion_y_fusion_etiquetas(self):
        ok1, msg1 = memoria_agente.guardar_memoria(
            "El Juzgado 007 de Familia exige memoriales en PDF firmado.",
            ["juzgado_007", "memorial"],
        )
        self.assertTrue(ok1, msg1)

        # Misma frase con distintas mayúsculas, tildes y espacios -> no debe duplicar
        ok2, msg2 = memoria_agente.guardar_memoria(
            "  el juzgado 007 de familia exige memoriales en pdf firmado.  ",
            ["familia", "memorial"],
        )
        self.assertTrue(ok2, msg2)
        self.assertIn("deduplicada", msg2.lower())

        est = memoria_agente.estado_memoria()
        self.assertTrue(est["activo"])
        self.assertEqual("sqlite3+fts5", est["motor"])
        self.assertEqual(1, est["total_recuerdos"])

        # Debe recuperarse tanto por etiqueta original como por la fusionada
        res = memoria_agente.consultar_memoria("familia juzgado 007")
        self.assertEqual(1, len(res))
        self.assertIn("Juzgado 007 de Familia", res[0])

    def test_recuperacion_por_relevancia_entre_reinicios_y_presupuesto_tokens(self):
        env = dict(
            os.environ,
            GEMMA_MEMORIA_DB=self.db_path,
            GEMMA_MEMORIA_NO_MIGRAR="1",
            PYTHONPATH=str(ROOT),
        )
        # Proceso 1: guarda recuerdos y termina
        script_guardar = (
            "import memoria, memoria_agente; "
            "assert memoria_agente.guardar_memoria('Radicado 13001311000720250099900 corresponde a audiencia de alimentos en Cartagena', ['rama', 'alimentos'])[0]; "
            "assert memoria_agente.guardar_memoria('Preferencia de café colombiano sin azúcar en la mañana', ['personal'])[0]; "
            "assert memoria.agentmemory_guardar_si_solicitado('Recuerda que el correo alterno de pruebas es notificaciones.test@ejemplo.com') is True"
        )
        r1 = subprocess.run([sys.executable, "-c", script_guardar], env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(0, r1.returncode, r1.stderr)

        # Proceso 2 (reinicio limpio): consulta y verifica persistencia + filtrado + presupuesto
        script_leer = (
            "import json, memoria_agente; "
            "r_rama = memoria_agente.consultar_memoria('audiencia alimentos radicado 13001311000720250099900', limite=5); "
            "r_mail = memoria_agente.consultar_memoria('correo alterno notificaciones', limite=5); "
            "r_vacio = memoria_agente.consultar_memoria('hola', limite=5); "
            "bloque = memoria_agente.como_texto('audiencia alimentos Cartagena', limite=5, max_chars=260); "
            "print(json.dumps({'rama': r_rama, 'mail': r_mail, 'vacio': r_vacio, 'bloque': bloque}, ensure_ascii=False))"
        )
        r2 = subprocess.run([sys.executable, "-c", script_leer], env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(0, r2.returncode, r2.stderr)
        data = json.loads(r2.stdout)

        self.assertEqual(1, len(data["rama"]))
        self.assertIn("13001311000720250099900", data["rama"][0])
        self.assertTrue(any("notificaciones.test@ejemplo.com" in x for x in data["mail"]))
        self.assertEqual([], data["vacio"])
        self.assertIn("[MEMORIA PREVIA relevante", data["bloque"])
        self.assertLessEqual(len(data["bloque"]), 260)

    def test_arranque_instantaneo_sin_npx_ni_node(self):
        with mock.patch("subprocess.Popen", side_effect=AssertionError("No debe lanzar subprocesos")), \
             mock.patch("subprocess.run", side_effect=AssertionError("No debe lanzar subprocesos")), \
             mock.patch.dict(os.environ, {"PATH": ""}):
            t0 = time.monotonic()
            self.assertTrue(memoria_agente.asegurar_servidor())
            self.assertTrue(memoria_agente.disponible())
            ok, _ = memoria_agente.guardar_memoria("Dato guardado sin Node ni npx", ["offline"])
            self.assertTrue(ok)
            res = memoria_agente.consultar_memoria("sin Node npx")
            elapsed = time.monotonic() - t0
            self.assertEqual(1, len(res))
            self.assertLess(elapsed, 2.0)

    def test_migracion_unica_de_legado_agentmemory_con_footer_binario(self):
        legado_bin = os.path.join(self.tmp.name, "mem%3Amemories.bin")
        payload = {
            "mem_1": {
                "id": "mem_1",
                "content": "El despacho requiere anexar poder escaneado en PDF.",
                "concepts": ["despacho", "poder"],
                "type": "fact",
                "isLatest": True,
                "createdAt": "2026-11-15T10:00:00.000Z",
                "updatedAt": "2026-11-15T10:00:00.000Z",
                "strength": 3,
            },
            "mem_old": {
                "id": "mem_old",
                "content": "Versión obsoleta descartada.",
                "concepts": ["viejo"],
                "isLatest": False,
                "createdAt": "2026-11-10T10:00:00.000Z",
            },
        }
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\xb4\xc2\x15\x00L\x8f\xfa\xff"
        Path(legado_bin).write_bytes(raw)

        n1 = memoria_agente.importar_legado_agentmemory(rutas_origen=[legado_bin], ruta_db=self.db_path)
        self.assertEqual(1, n1)
        n2 = memoria_agente.importar_legado_agentmemory(rutas_origen=[legado_bin], ruta_db=self.db_path)
        self.assertEqual(0, n2)

        est = memoria_agente.estado_memoria(ruta_db=self.db_path)
        self.assertEqual(1, est["total_recuerdos"])
        self.assertTrue(est["migrado_legado"])
        hallados = memoria_agente.consultar_memoria("poder escaneado despacho", ruta_db=self.db_path)
        self.assertEqual(1, len(hallados))
        self.assertIn("poder escaneado", hallados[0])

    def test_sistema_y_manifiesto_reportan_estado_real_de_memoria(self):
        memoria_agente.guardar_memoria("Acuerdo de reparto en juzgados de familia Cartagena", ["reparto"])
        memoria_agente.guardar_memoria("Plazo de 5 días hábiles para subsanación CGP art 90", ["cgp"])

        estado_sintetico = {
            "motor_actual": "fixture",
            "razonamiento": "fixture",
            "procesos_activos": 0,
            "terminos_registrados": 0,
            "ultima_vigilancia": "fixture",
            "errores_portal_ultima": 0,
            "reglas_activas": 0,
            "docs_themis_base": 0,
            "memoria_activa": True,
            "memoria_motor": "sqlite3+fts5",
            "memoria_recuerdos": 2,
        }
        with mock.patch.object(autoconocimiento, "RUTA_MANIFIESTO", os.path.join(self.tmp.name, "manifiesto.json")), \
             mock.patch.object(autoconocimiento, "estado_vivo", return_value=estado_sintetico):
            manifiesto = autoconocimiento.obtener_manifiesto(forzar=True)
            self.assertIn("memoria", manifiesto)
            self.assertTrue(manifiesto["memoria"]["activa"])
            self.assertEqual("sqlite3+fts5", manifiesto["memoria"]["motor"])
            self.assertEqual(2, manifiesto["memoria"]["total_recuerdos"])

            resp = autoconocimiento.interceptar_chat("/sistema")
            self.assertIsNotNone(resp)
            self.assertIn("Memoria persistente", resp)
            self.assertIn("sqlite3+fts5", resp)
            self.assertIn("2 recuerdo(s)", resp)

    @unittest.skipUnless((ROOT / "actualizacion.py").is_file(), "Solo aplica en GEMMA-OS")
    def test_blindaje_en_actualizacion_y_empaquetador_windows(self):
        import actualizacion
        import preparar_paquete_windows

        for nombre in ("memoria_agente.db", "memoria_agente.db-wal", "memoria_agente.db-shm", "memoria_agente.db-journal"):
            self.assertTrue(actualizacion.es_ruta_blindada(nombre), nombre)
            self.assertFalse(preparar_paquete_windows.incluir_en_paquete(Path(nombre), {nombre}), nombre)

        # Verificar preservación real de memoria_agente.db tras aplicar_actualizacion_en_sitio (ZIP)
        app_dir = Path(self.tmp.name) / "app_upd"
        app_dir.mkdir()
        (app_dir / "VERSION").write_text("1.2.8\n", encoding="utf-8")
        (app_dir / "avatar.py").write_text("# v1.2.8\n", encoding="utf-8")
        db_app = app_dir / "memoria_agente.db"
        ok, _ = memoria_agente.guardar_memoria("Recuerdo crítico protegido en actualización", ["proteccion"], ruta_db=str(db_app))
        self.assertTrue(ok)

        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("GEMMA-OS-main/VERSION", "1.2.9\n")
            zf.writestr("GEMMA-OS-main/avatar.py", "# v1.2.9\n")
            zf.writestr("GEMMA-OS-main/memoria_agente.db", "BASURA_NO_SOBRESCRIBIR")
        zip_path = Path(self.tmp.name) / "release.zip"
        zip_path.write_bytes(zip_buf.getvalue())

        # Evita consultar GITHUB_TOKEN en el .env real del repositorio durante la prueba.
        import urllib.request as _ur
        with mock.patch.object(actualizacion, "_token", return_value=""), \
             mock.patch.object(actualizacion, "_validar_url_actualizacion", side_effect=lambda u: u), \
             mock.patch.object(actualizacion, "_pedir", side_effect=lambda u, aceptar="application/vnd.github+json", timeout=25: _ur.urlopen(u, timeout=timeout)):
            res = actualizacion.aplicar_actualizacion_en_sitio(
                raiz=str(app_dir),
                url_zip_override=zip_path.as_uri(),
            )
        self.assertTrue(res["ok"], res)
        self.assertEqual("1.2.9", (app_dir / "VERSION").read_text(encoding="utf-8").strip())
        rec = memoria_agente.consultar_memoria("recuerdo critico proteccion", ruta_db=str(db_app))
        self.assertEqual(1, len(rec))
        self.assertIn("protegido en actualización", rec[0])


if __name__ == "__main__":
    unittest.main()
