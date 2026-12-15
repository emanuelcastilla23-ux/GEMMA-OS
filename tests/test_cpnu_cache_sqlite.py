import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cpnu_cache
import gestion_radicados


class CpnuCacheSqliteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = os.path.join(self.tmp.name, "cpnu_test.db")
        self.registry_path = os.path.join(self.tmp.name, "radicados.json")
        self.rad = "13001311000720240012300"
        self.id_proc = 987654
        Path(self.registry_path).write_text(
            '{"procesos":[{"radicado":"%s","activo":true}]}' % self.rad,
            encoding="utf-8",
        )
        parche = mock.patch.object(gestion_radicados, "RUTA_JSON", self.registry_path)
        parche.start()
        self.addCleanup(parche.stop)

    def _crear_fetcher(self, fecha_ult, paginas_dict):
        llamadas = []

        def _fetch(url):
            llamadas.append(url)
            parsed = urlparse(url)
            if "/Procesos/Consulta/NumeroRadicacion" in parsed.path:
                return {
                    "procesos": [{
                        "idProceso": self.id_proc,
                        "llaveProceso": self.rad,
                        "despacho": "JUZGADO 007 DE FAMILIA DE CARTAGENA",
                        "departamento": "BOLIVAR",
                        "sujetosProcesales": "DEMANDANTE: ANA | DEMANDADO: LUIS",
                        "fechaUltimaActuacion": fecha_ult,
                    }]
                }
            if f"/Proceso/Actuaciones/{self.id_proc}" in parsed.path:
                pag = int((parse_qs(parsed.query).get("pagina") or ["1"])[0])
                return {
                    "actuaciones": paginas_dict.get(pag, []),
                    "paginacion": {"pagina": pag, "cantidadPaginas": len(paginas_dict)},
                }
            return {}

        return _fetch, llamadas

    def test_consulta_incremental_sin_duplicados_y_corte_temprano(self):
        p1 = [
            {"idRegActuacion": "A6", "consActuacion": 6, "fechaActuacion": "2026-12-06T00:00:00", "actuacion": "AUTO FIJA FECHA", "anotacion": "Audiencia inicial"},
            {"idRegActuacion": "A5", "consActuacion": 5, "fechaActuacion": "2026-12-05T00:00:00", "actuacion": "CONSTANCIA SECRETARIAL", "anotacion": "Al despacho"},
        ]
        p2 = [
            {"idRegActuacion": "A4", "consActuacion": 4, "fechaActuacion": "2026-12-04T00:00:00", "actuacion": "CONTESTACION DEMANDA", "anotacion": "Recibida"},
            {"idRegActuacion": "A3", "consActuacion": 3, "fechaActuacion": "2026-12-03T00:00:00", "actuacion": "NOTIFICACION PERSONAL", "anotacion": "Ley 2213"},
        ]
        p3 = [
            {"idRegActuacion": "A2", "consActuacion": 2, "fechaActuacion": "2026-12-02T00:00:00", "actuacion": "AUTO ADMISORIO", "anotacion": "Admite demanda"},
            {"idRegActuacion": "A1", "consActuacion": 1, "fechaActuacion": "2026-12-01T00:00:00", "actuacion": "RADICACION PROCESO", "anotacion": "Reparto"},
        ]

        # 1. Primera consulta: recorre las 3 páginas e inserta 6 actuaciones
        fetch1, _ = self._crear_fetcher("2026-12-06", {1: p1, 2: p2, 3: p3})
        res1 = cpnu_cache.consultar_cpnu_incremental(self.rad, fetcher_json=fetch1, ruta_db=self.db_path)
        self.assertTrue(res1["ok"])
        self.assertFalse(res1["desde_cache"])
        self.assertEqual(res1["paginas_consultadas"], 3)
        self.assertEqual(len(res1["nuevas"]), 6)
        self.assertEqual(res1["total_cache"], 6)

        # 2. Segunda consulta sin cambios de fechaUltimaActuacion: atajo incremental (0 páginas de actuaciones)
        fetch2, _ = self._crear_fetcher("2026-12-06", {1: p1, 2: p2, 3: p3})
        res2 = cpnu_cache.consultar_cpnu_incremental(self.rad, fetcher_json=fetch2, ruta_db=self.db_path)
        self.assertTrue(res2["ok"])
        self.assertTrue(res2["desde_cache"])
        self.assertEqual(res2["paginas_consultadas"], 0)
        self.assertEqual(res2["nuevas"], [])
        self.assertEqual(res2["total_cache"], 6)

        # 3. Tercera consulta con 2 actuaciones nuevas en pág 1 y antiguas en pág 2 y 3:
        #    inserta SOLO las 2 nuevas y corta en pág 2 sin consultar pág 3
        p1_nueva = [
            {"idRegActuacion": "A8", "consActuacion": 8, "fechaActuacion": "2026-12-10T00:00:00", "actuacion": "SENTENCIA", "anotacion": "Fallo favorable", "conDocumentos": True},
            {"idRegActuacion": "A7", "consActuacion": 7, "fechaActuacion": "2026-12-09T00:00:00", "actuacion": "ALEGATOS", "anotacion": "Traslado"},
            p1[0],
        ]
        fetch3, calls3 = self._crear_fetcher("2026-12-10", {1: p1_nueva, 2: p2, 3: p3})
        res3 = cpnu_cache.consultar_cpnu_incremental(self.rad, fetcher_json=fetch3, ruta_db=self.db_path)
        self.assertTrue(res3["ok"])
        self.assertEqual(len(res3["nuevas"]), 2)
        self.assertEqual({a["id_reg_actuacion"] for a in res3["nuevas"]}, {"A8", "A7"})
        self.assertEqual(res3["total_cache"], 8)
        self.assertEqual(res3["paginas_consultadas"], 2)
        self.assertFalse(any("pagina=3" in u for u in calls3))

    def test_deduplicacion_por_huella_sin_id_reg(self):
        act_orig = {
            "consActuacion": 10,
            "fechaActuacion": "2026-12-11",
            "actuacion": "Auto   Admisorio",
            "anotacion": "Demanda admitida",
        }
        act_var = {
            "consActuacion": 10,
            "fechaActuacion": "2026-12-11T14:00:00",
            "actuacion": "AUTO ADMISORIO",
            "anotacion": "demanda   admitida",
        }
        r1 = cpnu_cache.guardar_actuaciones_incremental(self.rad, [act_orig], ruta_db=self.db_path)
        r2 = cpnu_cache.guardar_actuaciones_incremental(self.rad, [act_var], ruta_db=self.db_path)
        self.assertEqual(len(r1["nuevas"]), 1)
        self.assertEqual(len(r2["nuevas"]), 0)
        self.assertEqual(r2["duplicadas_omitidas"], 1)
        self.assertEqual(r2["total_cache"], 1)


if __name__ == "__main__":
    unittest.main()
