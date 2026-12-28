import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import revisar_rama

RAD_23 = "11001311000120230000300"


def _aislar_qt(entorno, directorio):
    runtime = Path(directorio) / "runtime"
    runtime.mkdir(exist_ok=True)
    runtime.chmod(stat.S_IRWXU)
    entorno.update(
        {
            "QT_QPA_PLATFORM": "offscreen",
            "QTWEBENGINE_DISABLE_SANDBOX": "1",
            "XDG_RUNTIME_DIR": str(runtime),
            "AGENTMEMORY_NO_AUTOSTART": "1",
            "PYTHONPATH": str(ROOT),
            "GEMMA_RAMA_RETRY_MS": "40",
        }
    )
    return entorno


def _pagina_html(titulo, items_html, total, next_href=""):
    nav = ""
    if next_href:
        nav = f'<ul class="pagination"><li><a class="page-link" href="{next_href}">Siguiente</a></li></ul>'
    return f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8"><title>{titulo}</title></head>
<body>
  <h1>Publicaciones Procesales</h1>
  <input type="search" />
  <p>{total} resultados</p>
  <ul class="search-results-list">{items_html}</ul>
  {nav}
</body></html>"""


class _MockRetryHandler(BaseHTTPRequestHandler):
    modo = "fallo_mitad_luego_ok"
    cur2_hits = 0

    def log_message(self, format, *args):
        return

    def do_GET(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        q = (qs.get("q") or [""])[0]
        cur = int((qs.get("cur") or ["1"])[0])
        base = f"http://127.0.0.1:{self.server.server_port}/search"

        if self.modo == "nombre_falla_despues_radicado":
            if "Ejemplo" in q or "Ejemplo" in q:
                self.send_response(503)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"<html><head><title>503 Service Unavailable</title></head><body>503 Service Unavailable</body></html>")
                return
            items = ""
            if RAD_23 in q:
                items = f'<li class="list-group-item"><a href="{base}#rad">AUTO RADICADO</a> Radicado {RAD_23} CARLOS EJEMPLO el día 09 Dic 2026</li>'
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(_pagina_html("Publicaciones", items, 1 if items else 0).encode("utf-8"))
            return

        if self.modo == "fallo_mitad_luego_ok":
            if "2023-00003" in q:
                if cur == 2:
                    self.__class__.cur2_hits += 1
                    if self.__class__.cur2_hits == 1:
                        self.send_response(503)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.end_headers()
                        self.wfile.write(b"<html><head><title>503 Service Unavailable</title></head><body>503 Service Unavailable</body></html>")
                        return
                if cur == 1:
                    items = (
                        f'<li class="list-group-item"><a href="{base}#r1">ESTADO 001 BOGOTA</a>'
                        f' Proceso 2023-00003 PEDRO PEREZ JUZGADO 01 CIVIL DE BOGOTA el día 09 Dic 2026</li>'
                    )
                    html = _pagina_html("Publicaciones", items, 3, next_href=f"{base}?q=%222023-00003%22&cur=2")
                elif cur == 2:
                    items = (
                        f'<li class="list-group-item"><a href="{base}#r2">ESTADO 002 CALI</a>'
                        f' Proceso 2023-00003 MARIA LOPEZ JUZGADO 02 LABORAL DE CALI el día 09 Dic 2026</li>'
                    )
                    html = _pagina_html("Publicaciones", items, 3, next_href=f"{base}?q=%222023-00003%22&cur=3")
                else:
                    items = (
                        f'<li class="list-group-item"><a href="{base}#r3">ESTADO 903 CARTAGENA</a>'
                        f' Proceso 2023-00003 CARLOS EJEMPLO JUZGADO 07 DE FAMILIA DE CARTAGENA el día 09 Dic 2026</li>'
                    )
                    html = _pagina_html("Publicaciones", items, 3)
            else:
                html = _pagina_html("Publicaciones", "", 0)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode("utf-8"))
            return

        if self.modo == "fase_parcial_falla_3_veces":
            if RAD_23 in q:
                items = (
                    f'<li class="list-group-item"><a href="{base}#l1">AUTO ADMISORIO LARGO</a>'
                    f' Radicado {RAD_23} CARLOS EJEMPLO el día 09 Dic 2026</li>'
                )
                html = _pagina_html("Publicaciones", items, 1)
            elif "2023-00003" in q:
                if cur == 2:
                    self.send_response(503)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(b"<html><head><title>503 Service Unavailable</title></head><body>503 Service Unavailable</body></html>")
                    return
                items = (
                    f'<li class="list-group-item"><a href="{base}#c1">ESTADO 001 BOGOTA</a>'
                    f' Proceso 2023-00003 PEDRO PEREZ BOGOTA el día 09 Dic 2026</li>'
                )
                html = _pagina_html("Publicaciones", items, 2, next_href=f"{base}?q=%222023-00003%22&cur=2")
            else:
                html = _pagina_html("Publicaciones", "", 0)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode("utf-8"))
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(_pagina_html("Publicaciones", "", 0).encode("utf-8"))


class ReintentosRamaTests(unittest.TestCase):
    def _correr_con_portal(self, modo, codigo):
        class Handler(_MockRetryHandler):
            pass

        Handler.modo = modo
        Handler.cur2_hits = 0
        server = HTTPServer(("127.0.0.1", 0), Handler)
        hilo = threading.Thread(target=server.serve_forever, daemon=True)
        hilo.start()
        try:
            url_test = f"http://127.0.0.1:{server.server_port}/search?q="
            with tempfile.TemporaryDirectory() as d:
                entorno = _aislar_qt(os.environ.copy(), d)
                entorno["RAMA_URL_TEST"] = url_test
                proc = subprocess.run(
                    [sys.executable, "-c", codigo],
                    cwd=ROOT,
                    env=entorno,
                    capture_output=True,
                    text=True,
                    timeout=90,
                )
            self.assertEqual(0, proc.returncode, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}")
            return proc.stdout.strip()
        finally:
            server.shutdown()
            server.server_close()

    def test_reiniciar_estado_consulta_query_unitario(self):
        st = {
            "pagina": 4,
            "chequeos": 5,
            "url_pagina_actual": "http://x/p4",
            "urls_fase": {"http://x/p1", "http://x/p2"},
            "urls_contadas_query": {"http://x/p1"},
            "raw_leidos_query": 12,
            "fechas_stream_query": ["2026-12-09"],
            "todas_pags_con_fecha": False,
            "corte_fecha_query": True,
            "total_query": 50,
            "tam_pagina_query": 10,
            "items_query_actual": [{"titulo": "PARCIAL"}],
        }
        revisar_rama.reiniciar_estado_consulta_query(st)
        self.assertEqual(st["pagina"], 1)
        self.assertEqual(st["chequeos"], 0)
        self.assertEqual(st["urls_fase"], set())
        self.assertEqual(st["urls_contadas_query"], set())
        self.assertEqual(st["raw_leidos_query"], 0)
        self.assertEqual(st["fechas_stream_query"], [])
        self.assertTrue(st["todas_pags_con_fecha"])
        self.assertFalse(st["corte_fecha_query"])
        self.assertIsNone(st["total_query"])
        self.assertEqual(st["tam_pagina_query"], 0)
        self.assertEqual(st["items_query_actual"], [])

    def test_reintento_tras_fallo_en_pagina_intermedia_completa_sin_duplicar_conteo(self):
        codigo = f"""
import json, revisar_rama
proc = {{
    "radicado": "{RAD_23}",
    "nombre": "CARLOS EJEMPLO",
    "despacho": "JUZGADO 07 DE FAMILIA DE CARTAGENA",
    "formato": "corto",
}}
res = revisar_rama.consultar_todos([proc], incluir_revision_despacho=False)
print(json.dumps(res["{RAD_23}"], ensure_ascii=False))
"""
        salida = self._correr_con_portal("fallo_mitad_luego_ok", codigo)
        datos = json.loads(salida.splitlines()[-1])
        self.assertEqual(datos["estado"], "ok_con_resultados")
        self.assertEqual(datos["fases_truncadas"], [])
        m = datos["metricas_fases"]["corto"]
        self.assertEqual(m["paginas"], 3)
        self.assertEqual(m["revisados"], 3)
        self.assertFalse(m["truncada"])
        titulos = [it["titulo"] for it in datos["items"]]
        self.assertIn("ESTADO 903 CARTAGENA", titulos)

    def test_fallo_persistente_en_una_fase_no_devuelve_parcial_como_completo(self):
        codigo = f"""
import json, revisar_rama
proc = {{
    "radicado": "{RAD_23}",
    "nombre": "CARLOS EJEMPLO",
    "despacho": "JUZGADO 07 DE FAMILIA DE CARTAGENA",
    "formato": "auto",
}}
res = revisar_rama.consultar_todos([proc])
print(json.dumps(res["{RAD_23}"], ensure_ascii=False))
"""
        salida = self._correr_con_portal("fase_parcial_falla_3_veces", codigo)
        datos = json.loads(salida.splitlines()[-1])
        self.assertEqual(datos["estado"], "revision_parcial")
        self.assertNotEqual(datos["estado"], "ok_con_resultados")
        self.assertTrue(datos["fases_truncadas"])
        self.assertTrue(any(f["fase"] == "corto" for f in datos["fases_error"]))
        self.assertTrue(any(t["fase"] == "corto" for t in datos["fases_truncadas"]))

    def test_timeout_aislado_nombre_no_invalida_fases_de_radicado_en_auto(self):
        codigo = f"""
import json, revisar_rama
proc = {{"radicado":"{RAD_23}", "nombre":"CARLOS EJEMPLO", "despacho":"JUZGADO 07 DE FAMILIA DE CARTAGENA", "formato":"auto"}}
res = revisar_rama.consultar_todos([proc], incluir_revision_despacho=False)
print(json.dumps(res["{RAD_23}"], ensure_ascii=False))
"""
        salida = self._correr_con_portal("nombre_falla_despues_radicado", codigo)
        datos = json.loads(salida.splitlines()[-1])
        self.assertEqual(datos["estado"], "ok_con_resultados")
        self.assertEqual(datos["fases_error"], [])
        self.assertIn("largo", datos["fases_verificadas"])
        self.assertTrue(datos["metricas_fases"]["nombre"]["degradada"])

    def test_http_get_json_reintenta_503_y_timeout_con_sleep_mock(self):
        import io
        import urllib.error
        from unittest import mock
        import resiliencia

        llamadas = {"n": 0}
        sleeps = []

        class _RespOK:
            status = 200
            headers = {}

            def __init__(self):
                self._buf = io.BytesIO(b'{"ok": true}')

            def read(self, n=-1):
                return self._buf.read(n)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def _fake_open(_req, timeout=None):
            llamadas["n"] += 1
            if llamadas["n"] == 1:
                raise urllib.error.HTTPError("https://ejemplo.test/api", 503, "Service Unavailable", {"Retry-After": "2"}, io.BytesIO(b""))
            if llamadas["n"] == 2:
                raise TimeoutError("timed out")
            return _RespOK()

        fake_opener = mock.Mock()
        fake_opener.open.side_effect = _fake_open
        res = resiliencia.http_get_json(
            "https://ejemplo.test/api",
            opener=fake_opener,
            timeout=5.0,
            max_intentos=3,
            base_delay=0.1,
            max_delay=5.0,
            jitter=0.0,
            sleep_fn=sleeps.append,
        )
        self.assertEqual(res, {"ok": True})
        self.assertEqual(llamadas["n"], 3)
        self.assertEqual(len(sleeps), 2)
        self.assertGreaterEqual(sleeps[0], 2.0)

    def test_http_get_json_no_reintenta_404(self):
        import io
        import urllib.error
        from unittest import mock
        import resiliencia

        llamadas = {"n": 0}
        sleeps = []

        def _fake_open(_req, timeout=None):
            llamadas["n"] += 1
            raise urllib.error.HTTPError("https://ejemplo.test/missing", 404, "Not Found", {}, io.BytesIO(b""))

        fake_opener = mock.Mock()
        fake_opener.open.side_effect = _fake_open
        with self.assertRaises(resiliencia.ErrorResiliencia) as ctx:
            resiliencia.http_get_json(
                "https://ejemplo.test/missing",
                opener=fake_opener,
                timeout=5.0,
                max_intentos=3,
                base_delay=0.1,
                jitter=0.0,
                sleep_fn=sleeps.append,
            )
        self.assertEqual(ctx.exception.codigo_http, 404)
        self.assertEqual(llamadas["n"], 1)
        self.assertEqual(sleeps, [])

    def test_portal_publicaciones_get_respeta_retry_after_con_sleep_mock(self):
        import io
        import urllib.error
        from unittest import mock

        llamadas = {"n": 0}
        sleeps = []

        class _RespOK:
            status = 200
            headers = {}

            def __init__(self):
                self._buf = io.BytesIO(b"<html>ok</html>")

            def read(self, n=-1):
                return self._buf.read(n)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def _fake_open(_req, timeout=None):
            llamadas["n"] += 1
            if llamadas["n"] == 1:
                raise urllib.error.HTTPError("https://portal.test", 503, "Service Unavailable", {"Retry-After": "1"}, io.BytesIO(b""))
            return _RespOK()

        fake_opener = mock.Mock()
        fake_opener.open.side_effect = _fake_open
        data = revisar_rama._http_get_bytes(
            fake_opener,
            "https://portal.test",
            timeout=5.0,
            reintentos=2,
            esperas_reintento=(0.1, 2.0),
            sleep_fn=sleeps.append,
        )
        self.assertEqual(data, b"<html>ok</html>")
        self.assertEqual(llamadas["n"], 2)
        self.assertEqual(sleeps, [1.0])

    def test_vigilancia_registra_conteo_ciclo_degradado_sin_nombres(self):
        from unittest import mock
        import vigilancia_rama

        with tempfile.TemporaryDirectory() as d:
            ruta_rad = os.path.join(d, "radicados.json")
            ruta_est = os.path.join(d, "estado_vigilancia.json")
            ruta_lock = os.path.join(d, ".vig.lock")
            ruta_inf = os.path.join(d, "informes")
            os.makedirs(ruta_inf, exist_ok=True)
            rad_err = "13001311000720240099900"
            Path(ruta_rad).write_text(
                json.dumps({
                    "procesos": [{
                        "radicado": rad_err,
                        "nombre": "PARTE_PRUEBA_NO_IMPRIMIR",
                        "activo": True,
                        "estado_consulta": "error_portal",
                        "causa_degradacion": "HTTP 503 Service Unavailable",
                        "detalle_estado": "HTTP 503",
                    }]
                }),
                encoding="utf-8",
            )
            with mock.patch.object(vigilancia_rama, "RUTA_JSON", ruta_rad), \
                 mock.patch.object(vigilancia_rama, "RUTA_ESTADO", ruta_est), \
                 mock.patch.object(vigilancia_rama, "RUTA_LOCK", ruta_lock), \
                 mock.patch.object(vigilancia_rama, "CARPETA_INFORMES", ruta_inf), \
                 mock.patch.object(vigilancia_rama, "_ejecutar_script", return_value=(True, "ok")), \
                 mock.patch.object(vigilancia_rama, "_recopilar_alertas_terminos", return_value=(True, [], [])), \
                 mock.patch.object(vigilancia_rama, "_abrir_excel_si_escritorio"), \
                 mock.patch("bitacora_consultorio.registrar_evento"):
                est = vigilancia_rama.reanudar_pendientes(notificar=False)
            self.assertTrue(est["degradado"])
            self.assertEqual(est["procesos_con_fallo_count"], 1)
            self.assertEqual(est["procesos_no_confirmados_count"], 1)
            guardado = json.loads(Path(ruta_est).read_text(encoding="utf-8"))
            self.assertTrue(guardado["degradado"])
            self.assertEqual(guardado["procesos_con_fallo_count"], 1)


if __name__ == "__main__":
    unittest.main()
