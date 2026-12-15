import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import gestion_radicados as g
import revisar_rama


class ConcurrenciaRadicadosTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ruta = os.path.join(self.tmp.name, "radicados.json")
        self.bitacora = mock.MagicMock()
        for patcher in (
            mock.patch.object(g, "RUTA_JSON", self.ruta),
            mock.patch.object(revisar_rama, "RUTA_JSON", self.ruta),
            mock.patch.dict(sys.modules, {"bitacora_consultorio": self.bitacora}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.assertTrue(g.RUTA_JSON.startswith(self.tmp.name))

    def _leer_procesos(self):
        with open(self.ruta, encoding="utf-8") as f:
            return json.load(f)["procesos"]

    def test_archivo_temporal_unico_en_mismo_directorio_y_sin_residuos(self):
        tmps_creados = []
        mkstemp_orig = tempfile.mkstemp

        def _spy_mkstemp(*args, **kwargs):
            fd, path = mkstemp_orig(*args, **kwargs)
            tmps_creados.append(path)
            return fd, path

        with mock.patch.object(g.tempfile, "mkstemp", side_effect=_spy_mkstemp):
            g.registrar_datos("Cliente Uno", "202412345", "Juzgado 1 Civil")
            g.registrar_datos("Cliente Dos", "202412346", "Juzgado 2 Civil")

        self.assertEqual(len(tmps_creados), 2)
        self.assertNotEqual(tmps_creados[0], tmps_creados[1])
        for p in tmps_creados:
            self.assertEqual(os.path.dirname(os.path.abspath(p)), os.path.abspath(self.tmp.name))
            self.assertFalse(os.path.exists(p))
        sobrantes = [n for n in os.listdir(self.tmp.name) if n.endswith(".tmp")]
        self.assertEqual(sobrantes, [])

    def test_escrituras_concurrentes_registro_formatos_y_rama(self):
        rad_base = "13001311000720250000100"
        g.registrar_datos("Proceso Base", rad_base, "Juzgado 07 Familia")

        errores = []
        barrera = threading.Barrier(12)

        def _hilo_registro(idx):
            try:
                barrera.wait(timeout=5)
                rad = f"1300131100072025{idx:05d}00"
                g.registrar_datos(f"Cliente {idx}", rad, "Juzgado 07 Familia")
            except Exception as e:
                errores.append(e)

        def _hilo_formato(fmt):
            try:
                barrera.wait(timeout=5)
                ok = g.guardar_formatos_procesos({rad_base: fmt}, ruta=self.ruta)
                if not ok:
                    errores.append(AssertionError("guardar_formatos_procesos devolvió False"))
            except Exception as e:
                errores.append(e)

        def _hilo_rama(idx):
            try:
                barrera.wait(timeout=5)
                revisar_rama.aplicar_resultados_a_radicados(
                    {
                        rad_base: {
                            "estado": "ok_con_resultados",
                            "detalle": f"OK hilo {idx}",
                            "items": [{"titulo": f"AUTO {idx}", "fecha_iso": "2026-12-10"}],
                            "fases_verificadas": ["largo"],
                            "fases_truncadas": [],
                        }
                    },
                    hoy="2026-12-10",
                    hora="2026-12-10 10:00",
                    ruta=self.ruta,
                    radicados_consultados=[rad_base],
                )
            except Exception as e:
                errores.append(e)

        hilos = [threading.Thread(target=_hilo_registro, args=(i,)) for i in range(10, 18)]
        hilos += [threading.Thread(target=_hilo_formato, args=(fmt,)) for fmt in ("corto", "todo")]
        hilos += [threading.Thread(target=_hilo_rama, args=(i,)) for i in range(2)]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join(timeout=15)

        self.assertEqual(errores, [])
        procesos = self._leer_procesos()
        rads = {p["radicado"] for p in procesos}
        self.assertEqual(len(procesos), 9)  # 1 base + 8 nuevos
        for i in range(10, 18):
            self.assertIn(f"1300131100072025{i:05d}00", rads)
        sobrantes = [n for n in os.listdir(self.tmp.name) if n.endswith(".tmp")]
        self.assertEqual(sobrantes, [])

    def test_revision_rama_no_sobrescribe_alta_ni_formato_concurrente(self):
        rad1 = "13001311000720250011100"
        rad2 = "13001311000720250022200"
        g.registrar_datos("Proceso Uno", rad1, "Juzgado 07 Familia")

        # Mientras Rama consulta rad1, se registra rad2 y se cambia el formato de rad1 desde la UI
        g.registrar_datos("Proceso Dos Nuevo", rad2, "Juzgado 04 Civil")
        self.assertTrue(g.guardar_formatos_procesos({rad1: "corto"}, ruta=self.ruta))

        revisar_rama.aplicar_resultados_a_radicados(
            {
                rad1: {
                    "estado": "ok_con_resultados",
                    "detalle": "Verificado",
                    "items": [{"titulo": "AUTO ADMISORIO", "fecha_iso": "2026-12-10"}],
                    "fases_verificadas": ["corto"],
                    "fases_truncadas": [],
                }
            },
            hoy="2026-12-10",
            hora="2026-12-10 12:00",
            ruta=self.ruta,
            radicados_consultados=[rad1],
        )

        por_rad = {p["radicado"]: p for p in self._leer_procesos()}
        self.assertIn(rad1, por_rad)
        self.assertIn(rad2, por_rad)
        self.assertEqual(por_rad[rad1].get("formato"), "corto")
        self.assertEqual(por_rad[rad1].get("estado_consulta"), "ok_con_resultados")
        self.assertEqual(por_rad[rad2].get("nombre"), "Proceso Dos Nuevo")


if __name__ == "__main__":
    unittest.main()
