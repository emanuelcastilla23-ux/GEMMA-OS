import json
import os
import socket
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cpnu_cache
import degradacion_servicios
import enrutador_intenciones
import aprendizaje_autonomo
import gestion_radicados
import resiliencia
import revisar_rama
import terminos_rama
import vigilancia_rama


def _http_err(url, code, msg):
    err = urllib.error.HTTPError(url, code, msg, {}, None)
    err.close()
    return err


class ManejoDegradadoYReanudacionR3Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ruta_bitacora = os.path.join(self.tmp.name, "runtime", "bitacora.jsonl")
        self.ruta_chk = os.path.join(self.tmp.name, "runtime", "estado_degradado.json")
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "GEMMA_BITACORA_EJECUCION": self.ruta_bitacora,
                "GEMMA_ESTADO_DEGRADADO": self.ruta_chk,
                "GEMMA_RESILIENCIA_BASE_DELAY": "0.01",
                "GEMMA_RESILIENCIA_MAX_DELAY": "0.03",
                "GEMMA_RESILIENCIA_JITTER": "0.0",
            },
            clear=False,
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    def test_diagnostico_causa_real_al_usuario_sin_exponer_secretos(self):
        d_to = degradacion_servicios.diagnosticar_fallo_externo(
            resiliencia.ErrorServicioTimeout("timeout tras 3 intentos", servicio="cpnu", intentos=3),
            servicio="cpnu",
        )
        self.assertEqual(d_to["categoria"], "timeout")
        self.assertIn("Tiempo de espera agotado", d_to["causa_real"])
        self.assertIn("CPNU", d_to["mensaje_usuario"])

        d_503 = degradacion_servicios.diagnosticar_fallo_externo(
            _http_err("https://portal.test", 503, "Service Unavailable"),
            servicio="rama_portal",
        )
        self.assertEqual(d_503["categoria"], "servidor_caido")
        self.assertEqual(d_503["codigo_http"], 503)
        self.assertIn("HTTP 503", d_503["causa_real"])

        d_dns = degradacion_servicios.diagnosticar_fallo_externo(
            socket.gaierror(-2, "Name or service not known"),
            servicio="rama_portal",
        )
        self.assertEqual(d_dns["categoria"], "sin_red_dns")
        self.assertIn("Internet o fallo DNS", d_dns["causa_real"])

        d_sec = degradacion_servicios.diagnosticar_fallo_externo(
            "Connection refused con ANTHROPIC_API_KEY=sk-ant-SecretoNoFiltrar12345678",
            servicio="http",
        )
        self.assertNotIn("sk-ant-SecretoNoFiltrar12345678", d_sec["mensaje_usuario"])
        self.assertNotIn("sk-ant-SecretoNoFiltrar12345678", d_sec["detalle_tecnico"])

    def test_lote_resiliente_conserva_estado_parcial_y_reanuda_solo_pendientes(self):
        procesados_llamadas = []
        fallar_b = {"activo": True}

        def _worker(rad):
            procesados_llamadas.append(rad)
            if rad == "RAD_B" and fallar_b["activo"]:
                raise _http_err("https://portal.test", 502, "Bad Gateway")
            return {"ok": True, "radicado": rad, "publicaciones": 2}

        r1 = degradacion_servicios.ejecutar_lote_resiliente(
            "lote_rama_test",
            ["RAD_A", "RAD_B", "RAD_C"],
            _worker,
            servicio="rama_portal",
            ruta_checkpoints=self.ruta_chk,
        )
        self.assertFalse(r1["ok"])
        self.assertTrue(r1["degradado"])
        self.assertTrue(r1["reanudable"])
        self.assertEqual(r1["completados"], ["RAD_A", "RAD_C"])
        self.assertEqual(r1["pendientes"], ["RAD_B"])
        self.assertIn("HTTP 502", r1["causa_real"])
        self.assertIn("RAD_A", r1["resultados"])
        self.assertIn("RAD_C", r1["resultados"])

        # El checkpoint quedó persistido en disco
        pendientes_disco = degradacion_servicios.listar_pendientes(servicio="rama_portal", ruta=self.ruta_chk)
        self.assertEqual(len(pendientes_disco), 1)
        self.assertEqual(pendientes_disco[0]["pendientes"], ["RAD_B"])

        # Al reanudar cuando el servicio externo se recupera, NO vuelve a consultar RAD_A ni RAD_C
        procesados_llamadas.clear()
        fallar_b["activo"] = False
        r2 = degradacion_servicios.reanudar_operacion(
            "lote_rama_test",
            _worker,
            ruta_checkpoints=self.ruta_chk,
        )
        self.assertTrue(r2["ok"])
        self.assertFalse(r2["degradado"])
        self.assertEqual(procesados_llamadas, ["RAD_B"])
        self.assertEqual(sorted(r2["completados"]), ["RAD_A", "RAD_B", "RAD_C"])
        self.assertEqual(set(r2["resultados"].keys()), {"RAD_A", "RAD_B", "RAD_C"})
        self.assertIsNone(degradacion_servicios.obtener_checkpoint("lote_rama_test", ruta=self.ruta_chk))

    def test_cpnu_falla_en_pagina_2_conserva_pagina_1_y_reanuda_desde_pagina_2(self):
        db_path = os.path.join(self.tmp.name, "cpnu_deg.db")
        rad = "13001311000720240055500"
        ruta_registro = os.path.join(self.tmp.name, "radicados_cpnu.json")
        Path(ruta_registro).write_text(
            json.dumps({"procesos": [{"radicado": rad, "activo": True}]}),
            encoding="utf-8",
        )
        parche_registro = mock.patch.object(gestion_radicados, "RUTA_JSON", ruta_registro)
        parche_registro.start()
        self.addCleanup(parche_registro.stop)
        caido_pag2 = {"activo": True}
        paginas_pedidas = []

        def _fetcher(url):
            parsed = urlparse(url)
            if "/Procesos/Consulta/NumeroRadicacion" in parsed.path:
                return {
                    "procesos": [{
                        "idProceso": 321,
                        "llaveProceso": rad,
                        "despacho": "JUZGADO 01 CIVIL CIRCUITO",
                        "fechaUltimaActuacion": "2026-12-14",
                    }]
                }
            if "/Proceso/Actuaciones/321" in parsed.path:
                pag = int((parse_qs(parsed.query).get("pagina") or ["1"])[0])
                paginas_pedidas.append(pag)
                if pag == 1:
                    return {
                        "actuaciones": [
                            {"idRegActuacion": "P1_A", "consActuacion": 2, "fechaActuacion": "2026-12-14T00:00:00", "actuacion": "AUTO P1", "anotacion": "ok"}
                        ],
                        "paginacion": {"pagina": 1, "cantidadPaginas": 2},
                    }
                if pag == 2 and caido_pag2["activo"]:
                    raise _http_err(url, 503, "Service Unavailable")
                return {
                    "actuaciones": [
                        {"idRegActuacion": "P2_B", "consActuacion": 1, "fechaActuacion": "2026-12-10T00:00:00", "actuacion": "AUTO P2", "anotacion": "ok"}
                    ],
                    "paginacion": {"pagina": 2, "cantidadPaginas": 2},
                }
            return {}

        # 1. Falla en pág 2: pág 1 queda guardada en SQLite y se genera checkpoint en pág 2
        res_deg = cpnu_cache.consultar_cpnu_incremental(
            rad,
            fetcher_json=_fetcher,
            ruta_db=db_path,
            max_intentos=2,
            ruta_checkpoints=self.ruta_chk,
        )
        self.assertFalse(res_deg["ok"])
        self.assertTrue(res_deg["degradado"])
        self.assertTrue(res_deg["reanudable"])
        self.assertEqual(res_deg["pagina_pendiente"], 2)
        self.assertEqual(res_deg["total_cache"], 1)
        self.assertIn("HTTP 503", res_deg["causa_real"])

        # 2. Reanudar pendientes: retoma directamente en página 2 sin perder P1_A ni releer página 1
        paginas_pedidas.clear()
        caido_pag2["activo"] = False
        res_rean = cpnu_cache.reanudar_cpnu_pendientes(
            fetcher_json=_fetcher,
            ruta_db=db_path,
            ruta_checkpoints=self.ruta_chk,
            max_intentos=2,
        )
        self.assertTrue(res_rean["ok"])
        self.assertEqual(res_rean["reanudados"], [rad])
        self.assertEqual(paginas_pedidas, [2])
        todas = cpnu_cache.obtener_actuaciones_cache(rad, ruta_db=db_path)
        self.assertEqual({a["id_reg_actuacion"] for a in todas}, {"P1_A", "P2_B"})
        self.assertEqual(degradacion_servicios.listar_pendientes(servicio="cpnu", ruta=self.ruta_chk), [])

    def test_revisar_y_vigilancia_conservan_historial_informan_causa_y_permiten_reanudar(self):
        ruta_rad = os.path.join(self.tmp.name, "radicados.json")
        rad_ok = "13001311000720240011100"
        rad_err = "13001311000720240022200"
        inicial = {
            "fecha_inicio_global": "2026-12-01",
            "procesos": [
                {
                    "radicado": rad_ok,
                    "nombre": "CLIENTE VERIFICADO",
                    "despacho": "JUZGADO 01 FAMILIA",
                    "activo": True,
                    "historial_portal": [],
                    "novedades": [],
                },
                {
                    "radicado": rad_err,
                    "nombre": "CLIENTE PORTAL CAIDO",
                    "despacho": "JUZGADO 02 CIVIL",
                    "activo": True,
                    "historial_portal": [{"titulo": "AUTO PREVIO CONSERVADO", "fecha_iso": "2026-12-05", "texto": "previo"}],
                    "novedades": [{"titulo": "AUTO PREVIO CONSERVADO", "fecha_iso": "2026-12-05", "texto": "previo"}],
                },
            ],
        }
        Path(ruta_rad).write_text(json.dumps(inicial, ensure_ascii=False, indent=2), encoding="utf-8")

        resultados_parcial = {
            rad_ok: {
                "estado": "ok_con_resultados",
                "detalle": "Verificado",
                "items": [{"titulo": "AUTO NUEVO OK", "fecha_iso": "2026-12-14", "texto": "nuevo"}],
                "fases_verificadas": ["largo"],
                "fases_truncadas": [],
            },
            rad_err: {
                "estado": "error_portal",
                "detalle": "El portal presenta una falla del servidor (HTTP 503).",
                "items": [],
                "fases_verificadas": [],
                "fases_truncadas": [],
            },
        }
        revisar_rama.aplicar_resultados_a_radicados(
            resultados_parcial, "2026-12-14", "2026-12-14 10:00", ruta=ruta_rad
        )
        guardado = json.loads(Path(ruta_rad).read_text(encoding="utf-8"))
        p_err = next(p for p in guardado["procesos"] if p["radicado"] == rad_err)
        # El historial y novedades previas NO se pierden al fallar el portal
        self.assertEqual(len(p_err["historial_portal"]), 1)
        self.assertEqual(p_err["historial_portal"][0]["titulo"], "AUTO PREVIO CONSERVADO")
        self.assertTrue(p_err["degradado"])
        self.assertIn("HTTP 503", p_err["causa_degradacion"])

        # Enrutador e interceptor reconocen la orden de reanudar pendientes de la Rama
        frase_reanudar = "Reanuda pendientes de la rama"
        self.assertEqual(enrutador_intenciones.clasificar_intencion(frase_reanudar), "vigilancia_rama")
        self.assertTrue(enrutador_intenciones.es_orden_revision_rama(frase_reanudar))

        ruta_estado = os.path.join(self.tmp.name, "estado_vigilancia.json")
        ruta_lock = os.path.join(self.tmp.name, ".vigilancia.lock")
        ruta_alerta = os.path.join(self.tmp.name, "alerta.txt")
        ruta_informes = os.path.join(self.tmp.name, "Informes")
        ruta_terminos = os.path.join(self.tmp.name, "terminos.json")
        ruta_memoria_aprendizaje = os.path.join(self.tmp.name, "memoria_aprendizaje.json")
        ruta_conocimiento = os.path.join(self.tmp.name, "conocimiento_integral.json")
        os.makedirs(ruta_informes, exist_ok=True)

        with mock.patch.object(gestion_radicados, "RUTA_JSON", ruta_rad), \
             mock.patch.object(vigilancia_rama, "RUTA_JSON", ruta_rad), \
             mock.patch.object(vigilancia_rama, "RUTA_ESTADO", ruta_estado), \
             mock.patch.object(vigilancia_rama, "RUTA_LOCK", ruta_lock), \
             mock.patch.object(vigilancia_rama, "RUTA_ALERTA", ruta_alerta), \
             mock.patch.object(vigilancia_rama, "CARPETA_INFORMES", ruta_informes), \
             mock.patch.object(terminos_rama, "RUTA_JSON", ruta_rad), \
             mock.patch.object(terminos_rama, "RUTA_TERMINOS", ruta_terminos), \
             mock.patch.object(terminos_rama, "RUTA_XLSX", os.path.join(self.tmp.name, "terminos.xlsx")), \
             mock.patch.object(aprendizaje_autonomo, "RUTA_MEMORIA", ruta_memoria_aprendizaje), \
             mock.patch.object(aprendizaje_autonomo, "RUTA_CACHE_IA", os.path.join(self.tmp.name, "cache_ia.json")), \
             mock.patch.object(aprendizaje_autonomo, "RUTA_CONOCIMIENTO", ruta_conocimiento), \
             mock.patch.object(aprendizaje_autonomo, "RUTA_RADICADOS", ruta_rad), \
             mock.patch.object(aprendizaje_autonomo, "RUTA_TERMINOS", ruta_terminos), \
             mock.patch.object(aprendizaje_autonomo, "RUTA_BITACORA", os.path.join(self.tmp.name, "bitacora.json")), \
             mock.patch.object(vigilancia_rama, "_ejecutar_script", return_value=(True, "ok")) as m_exec, \
             mock.patch.object(vigilancia_rama, "_recopilar_alertas_terminos", return_value=(True, [], [])), \
             mock.patch.object(vigilancia_rama, "_abrir_excel_si_escritorio"), \
             mock.patch("bitacora_consultorio.registrar_evento"):
            est = vigilancia_rama.reanudar_pendientes(notificar=False)
            m_exec.assert_called_once()
            self.assertEqual(m_exec.call_args.args, ("revisar_rama.py",))
            self.assertEqual(m_exec.call_args.kwargs.get("args"), ["--solo-pendientes"])
            self.assertEqual(m_exec.call_args.kwargs.get("timeout"), 720.0)
            self.assertIn("deadline_pared", m_exec.call_args.kwargs)
            self.assertTrue(est["degradado"])
            self.assertTrue(est["reanudable"])
            self.assertEqual(est["radicados_pendientes"], [rad_err])
            self.assertIn("HTTP 503", est["causa_real"])

            resp_chat = vigilancia_rama._formatear_respuesta_chat(
                est["excel_generado"], est["total_excel"], est["con_novedad_excel"], est["resumen_excel"], 0.5
            )
            self.assertIn("HTTP 503", resp_chat)
            self.assertIn("reanuda pendientes de la rama", resp_chat)


if __name__ == "__main__":
    unittest.main()
