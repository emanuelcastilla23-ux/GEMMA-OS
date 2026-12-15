import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import casos


class TareasCorruptasTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ruta_tareas = os.path.join(self.tmp.name, "tareas.json")
        self.ruta_eventos = os.path.join(self.tmp.name, "eventos.json")
        self.ruta_meta = os.path.join(self.tmp.name, "casos_meta.json")
        for patcher in (
            mock.patch.object(casos, "RAIZ", self.tmp.name),
            mock.patch.object(casos, "RUTA_TAREAS", self.ruta_tareas),
            mock.patch.object(casos, "RUTA_EVENTOS", self.ruta_eventos),
            mock.patch.object(casos, "RUTA_META", self.ruta_meta),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.assertTrue(casos.RUTA_TAREAS.startswith(self.tmp.name))

    def test_archivo_inexistente_inicia_limpio_y_guarda(self):
        self.assertEqual(casos.tareas(), [])
        t = casos.tarea_add("13001311000720250000100", "Presentar memorial", "2026-12-20")
        self.assertEqual(t["texto"], "Presentar memorial")
        self.assertEqual(len(casos.tareas()), 1)

    def test_json_corrupto_no_devuelve_vacio_crea_respaldo_y_no_sobrescribe(self):
        contenido_corrupto = '[{"id": "abc", "texto": "Tarea importante"}, {ROTO'
        with open(self.ruta_tareas, "w", encoding="utf-8") as f:
            f.write(contenido_corrupto)

        with self.assertRaises(casos.ArchivoTareasCorruptoError) as ctx:
            casos.tareas()

        err = ctx.exception
        self.assertTrue(err.respaldo)
        self.assertTrue(os.path.isfile(err.respaldo))
        with open(err.respaldo, encoding="utf-8") as f:
            self.assertEqual(f.read(), contenido_corrupto)
        # El archivo original no fue sobrescrito ni borrado
        with open(self.ruta_tareas, encoding="utf-8") as f:
            self.assertEqual(f.read(), contenido_corrupto)

    def test_json_raiz_no_lista_tambien_se_blinda(self):
        contenido_malo = json.dumps({"tareas": [{"id": "1"}]})
        with open(self.ruta_tareas, "w", encoding="utf-8") as f:
            f.write(contenido_malo)

        with self.assertRaises(casos.ArchivoTareasCorruptoError) as ctx:
            casos.tareas()
        self.assertTrue(os.path.isfile(ctx.exception.respaldo))
        with open(self.ruta_tareas, encoding="utf-8") as f:
            self.assertEqual(f.read(), contenido_malo)

    def test_mutaciones_nunca_sobrescriben_tareas_corruptas(self):
        contenido_corrupto = '{"corrupto": true'
        with open(self.ruta_tareas, "w", encoding="utf-8") as f:
            f.write(contenido_corrupto)

        for fn in (
            lambda: casos.tarea_add("13001311000720250000100", "Nueva tarea"),
            lambda: casos.tarea_toggle("abc"),
            lambda: casos.tarea_del("abc"),
            lambda: casos._escribir_tareas_seguro([{"id": "x", "texto": "y"}]),
        ):
            with self.assertRaises(casos.ArchivoTareasCorruptoError):
                fn()
            with open(self.ruta_tareas, encoding="utf-8") as f:
                self.assertEqual(f.read(), contenido_corrupto)

    def test_lecturas_repetidas_reutilizan_respaldo_sin_duplicar(self):
        with open(self.ruta_tareas, "w", encoding="utf-8") as f:
            f.write("[corrupto")

        respaldos = []
        for _ in range(3):
            with self.assertRaises(casos.ArchivoTareasCorruptoError) as ctx:
                casos.tareas()
            respaldos.append(ctx.exception.respaldo)

        self.assertEqual(len(set(respaldos)), 1)
        archivos_corr = [n for n in os.listdir(self.tmp.name) if n.endswith(".corrupto.json")]
        self.assertEqual(len(archivos_corr), 1)


if __name__ == "__main__":
    unittest.main()
