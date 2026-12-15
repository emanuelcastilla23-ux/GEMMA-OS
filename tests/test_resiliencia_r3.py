import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import adjuntos_actuaciones
import cpnu_cache
import gestion_radicados
import resiliencia
import revisar_rama


class _FlakyHttpHandler(BaseHTTPRequestHandler):
    fallos_restantes = 0
    codigo_fallo = 503
    demora_s = 0.0
    payload = b'{"ok": true}'
    content_type = "application/json; charset=utf-8"
    intentos = 0

    def log_message(self, format, *args):
        return

    def do_GET(self):
        self.__class__.intentos += 1
        if self.__class__.demora_s > 0:
            time.sleep(self.__class__.demora_s)
        if self.__class__.fallos_restantes > 0:
            self.__class__.fallos_restantes -= 1
            self.send_response(self.__class__.codigo_fallo)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"fallo simulado")
            return
        self.send_response(200)
        self.send_header("Content-Type", self.__class__.content_type)
        self.end_headers()
        try:
            self.wfile.write(self.__class__.payload)
        except (BrokenPipeError, ConnectionResetError):
            pass


class ResilienciaYReintentosR3Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "GEMMA_RESILIENCIA_BASE_DELAY": "0.01",
                "GEMMA_RESILIENCIA_MAX_DELAY": "0.05",
                "GEMMA_RESILIENCIA_JITTER": "0.0",
            },
            clear=False,
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    def test_validar_timeout_rechaza_bloqueos_silenciosos(self):
        for invalido in (None, 0, -5, False, True, float("nan"), float("inf"), "abc"):
            with self.assertRaises(ValueError):
                resiliencia.validar_timeout(invalido, defecto=None)
        self.assertEqual(resiliencia.validar_timeout(12.5, defecto=None), 12.5)
        self.assertEqual(resiliencia.validar_timeout(None, defecto=8.0), 8.0)

    def test_backoff_exponencial_crece_respeta_tope_y_retry_after(self):
        d1 = resiliencia.calcular_backoff(1, base_delay=0.5, factor_backoff=2.0, max_delay=5.0, jitter=0.0)
        d2 = resiliencia.calcular_backoff(2, base_delay=0.5, factor_backoff=2.0, max_delay=5.0, jitter=0.0)
        d3 = resiliencia.calcular_backoff(3, base_delay=0.5, factor_backoff=2.0, max_delay=5.0, jitter=0.0)
        d5 = resiliencia.calcular_backoff(5, base_delay=0.5, factor_backoff=2.0, max_delay=5.0, jitter=0.0)
        self.assertEqual((d1, d2, d3, d5), (0.5, 1.0, 2.0, 5.0))

        con_ra = resiliencia.calcular_backoff(
            1, base_delay=0.2, factor_backoff=2.0, max_delay=10.0, jitter=0.0, retry_after=3.5
        )
        self.assertEqual(con_ra, 3.5)

        # revisar_rama usa backoff exponencial por intento
        with mock.patch.dict(os.environ, {"GEMMA_RAMA_RETRY_MS": "100"}, clear=False):
            self.assertEqual(revisar_rama._espera_reintento_ms(1), 100)
            self.assertEqual(revisar_rama._espera_reintento_ms(2), 200)
            self.assertEqual(revisar_rama._espera_reintento_ms(3), 400)

    def test_http_reintenta_5xx_recupera_y_no_reintenta_4xx_definitivo(self):
        class Handler(_FlakyHttpHandler):
            pass

        Handler.fallos_restantes = 2
        Handler.codigo_fallo = 503
        Handler.demora_s = 0.0
        Handler.intentos = 0
        Handler.payload = json.dumps({"procesos": [{"idProceso": 42}]}).encode("utf-8")

        server = HTTPServer(("127.0.0.1", 0), Handler)
        hilo = threading.Thread(target=server.serve_forever, daemon=True)
        hilo.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        url = f"http://127.0.0.1:{server.server_port}/cpnu"
        esperas = []
        datos = resiliencia.http_get_json(
            url,
            timeout=2.0,
            servicio="cpnu",
            max_intentos=3,
            base_delay=0.02,
            max_delay=0.2,
            jitter=0.0,
            sleep_fn=esperas.append,
        )
        self.assertEqual(datos["procesos"][0]["idProceso"], 42)
        self.assertEqual(Handler.intentos, 3)
        self.assertEqual(esperas, [0.02, 0.04])

        # 404 definitivo: falla de inmediato sin reintentos inútiles
        Handler.fallos_restantes = 5
        Handler.codigo_fallo = 404
        Handler.intentos = 0
        with self.assertRaises(resiliencia.ErrorResiliencia) as ctx:
            resiliencia.http_get_json(
                url,
                timeout=2.0,
                servicio="cpnu",
                max_intentos=3,
                base_delay=0.02,
                jitter=0.0,
                sleep_fn=lambda _: None,
            )
        self.assertEqual(Handler.intentos, 1)
        self.assertEqual(ctx.exception.codigo_http, 404)
        self.assertFalse(ctx.exception.transitorio)

    def test_timeout_explicito_corta_servidor_colgado_y_proceso_auxiliar(self):
        class Handler(_FlakyHttpHandler):
            pass

        Handler.fallos_restantes = 0
        Handler.demora_s = 0.35
        Handler.intentos = 0

        server = HTTPServer(("127.0.0.1", 0), Handler)
        hilo = threading.Thread(target=server.serve_forever, daemon=True)
        hilo.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        url = f"http://127.0.0.1:{server.server_port}/lento"
        t0 = time.monotonic()
        with self.assertRaises(resiliencia.ErrorServicioTimeout) as ctx:
            resiliencia.http_get_bytes(
                url,
                timeout=0.08,
                max_intentos=2,
                base_delay=0.01,
                jitter=0.0,
                sleep_fn=lambda _: None,
            )
        dur = time.monotonic() - t0
        self.assertTrue(ctx.exception.es_timeout)
        self.assertEqual(ctx.exception.intentos, 2)
        self.assertLess(dur, 1.5)

        # Proceso auxiliar colgado: termina por timeout explícito sin bloqueo silencioso
        with self.assertRaises(resiliencia.ErrorServicioTimeout) as ctx_proc:
            resiliencia.ejecutar_proceso_auxiliar(
                [sys.executable, "-c", "import time; time.sleep(5)"],
                timeout=0.1,
                servicio="aux_test",
                operacion="sleep_colgado",
            )
        self.assertTrue(ctx_proc.exception.es_timeout)

    def test_cpnu_y_adjuntos_se_recuperan_ante_fallos_transitorios_con_cache_aislada(self):
        db_path = os.path.join(self.tmp.name, "cpnu_r3.db")
        rad = "13001311000720240012300"
        registry_path = os.path.join(self.tmp.name, "radicados.json")
        Path(registry_path).write_text(
            json.dumps({"procesos": [{"radicado": rad, "activo": True}]}),
            encoding="utf-8",
        )
        registry_patcher = mock.patch.object(gestion_radicados, "RUTA_JSON", registry_path)
        registry_patcher.start()
        self.addCleanup(registry_patcher.stop)
        conteos = {"rad": 0, "act": 0, "bin": 0}

        def _fetcher_inestable(url):
            if "NumeroRadicacion" in url:
                conteos["rad"] += 1
                if conteos["rad"] == 1:
                    raise socket.timeout("CPNU lento en intento 1")
                return {
                    "procesos": [{
                        "idProceso": 777,
                        "llaveProceso": rad,
                        "despacho": "JUZGADO 07 FAMILIA CARTAGENA",
                        "fechaUltimaActuacion": "2026-12-14",
                    }]
                }
            if "/Proceso/Actuaciones/777" in url:
                conteos["act"] += 1
                if conteos["act"] < 3:
                    raise urllib.error.URLError(ConnectionResetError("conexión reiniciada"))
                return {
                    "actuaciones": [{
                        "idRegActuacion": "REG900",
                        "consActuacion": 1,
                        "fechaActuacion": "2026-12-14T00:00:00",
                        "actuacion": "AUTO ADMITE",
                        "anotacion": "Concede traslado",
                        "conDocumentos": True,
                    }],
                    "paginacion": {"pagina": 1, "cantidadPaginas": 1},
                }
            return []

        res = cpnu_cache.consultar_cpnu_incremental(
            rad,
            fetcher_json=_fetcher_inestable,
            ruta_db=db_path,
            timeout=2.0,
            max_intentos=3,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(conteos["rad"], 2)
        self.assertEqual(conteos["act"], 3)
        self.assertEqual(len(res["nuevas"]), 1)

        def _bytes_inestable(_url):
            conteos["bin"] += 1
            if conteos["bin"] == 1:
                raise ConnectionResetError("corte descargando adjunto")
            return b"AUTO JUDICIAL DE PRUEBA: termino de tres (3) dias habiles."

        adjs = adjuntos_actuaciones.procesar_adjuntos_actuacion(
            rad,
            "reg:REG900",
            [{"url": "https://portal.test/doc.txt", "nombre": "auto.txt"}],
            fetcher_bytes=_bytes_inestable,
            ruta_db=db_path,
        )
        self.assertEqual(len(adjs), 1)
        self.assertTrue(adjs[0]["ok"])
        self.assertEqual(conteos["bin"], 2)


if __name__ == "__main__":
    unittest.main()
