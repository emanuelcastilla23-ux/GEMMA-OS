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

import descargar_rama
import revisar_rama


RAD_23 = "13001311000720230041100"


def _aislar_qt(entorno, directorio):
    runtime = Path(directorio) / "runtime"
    runtime.mkdir()
    runtime.chmod(stat.S_IRWXU)
    entorno.update(
        {
            "QT_QPA_PLATFORM": "offscreen",
            "QTWEBENGINE_DISABLE_SANDBOX": "1",
            "XDG_RUNTIME_DIR": str(runtime),
            "AGENTMEMORY_NO_AUTOSTART": "1",
            "PYTHONPATH": str(ROOT),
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


class _MockPortalHandler(BaseHTTPRequestHandler):
    modo = "normal"

    def log_message(self, format, *args):
        return

    def do_GET(self):
        if self.modo == "error503":
            body = "<html><head><title>503 Service Unavailable</title></head><body>503 Service Unavailable</body></html>"
            self.send_response(503)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))
            return

        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        q = (qs.get("q") or [""])[0]
        cur = int((qs.get("cur") or ["1"])[0])
        base = f"http://127.0.0.1:{self.server.server_port}/search"

        if RAD_23 in q:
            items = (
                f'<li class="list-group-item"><a href="{base}#old">AUTO ADMISORIO</a>'
                f' Radicado {RAD_23} JORGE LUIS QUINTANA IZQUIERDO el día 10 Feb 2026</li>'
            )
            html = _pagina_html("Publicaciones", items, 1)
        elif "2023-00411" in q:
            if cur == 1:
                items = (
                    f'<li class="list-group-item"><a href="{base}#fp1">ESTADO 015 BOGOTA</a>'
                    f' Radicado 11001310300120230041100 2023-00411 PEDRO PEREZ BOGOTA el día 09 Dic 2026</li>'
                    f'<li class="list-group-item"><a href="{base}#fp2">ESTADO 016 CALI</a>'
                    f' Proceso 2023-00411 JORGE MARTINEZ JUZGADO 02 LABORAL DE CALI el día 09 Dic 2026</li>'
                )
                html = _pagina_html("Publicaciones", items, 45, next_href=f"{base}?q=%222023-00411%22&cur=2")
            elif cur == 2:
                items = (
                    f'<li class="list-group-item"><a href="{base}#fp3">ESTADO 017 MEDELLIN</a>'
                    f' Proceso 2023-00411 CARLOS GOMEZ JUZGADO 04 CIVIL DE MEDELLIN el día 08 Dic 2026</li>'
                )
                html = _pagina_html("Publicaciones", items, 45, next_href=f"{base}?q=%222023-00411%22&cur=3")
            else:
                items = (
                    f'<li class="list-group-item"><a href="{base}#real_p3">ESTADO 091 CARTAGENA</a>'
                    f' Proceso 2023-00411 JORGE QUINTANA JUZGADO 07 DE FAMILIA DE CARTAGENA el día 09 Dic 2026</li>'
                )
                html = _pagina_html("Publicaciones", items, 45)
        elif "quintana" in q.lower():
            items = (
                f'<li class="list-group-item"><a href="{base}#nom_ok">AUTO FIJA FECHA AUDIENCIA</a>'
                f' QUINTANA IZQUIERDO JORGE LUIS 2023-00411 JUZGADO 07 DE FAMILIA DE CARTAGENA el día 10 Dic 2026</li>'
            )
            html = _pagina_html("Publicaciones", items, 1)
        else:
            html = _pagina_html("Publicaciones", "", 0)

        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(html.encode("utf-8"))


class VigilanciaEstadosPaginacionTests(unittest.TestCase):
    def _correr_con_portal(self, modo, codigo):
        class Handler(_MockPortalHandler):
            pass

        Handler.modo = modo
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

    def test_tres_niveles_largo_corto_nombre_y_paginacion_multipagina(self):
        codigo = f"""
import json, revisar_rama
proc = {{
    "radicado": "{RAD_23}",
    "nombre": "JORGE LUIS QUINTANA IZQUIERDO",
    "despacho": "JUZGADO 07 DE FAMILIA DE CARTAGENA",
    "formato": "auto",
}}
res = revisar_rama.consultar_todos([proc])
print(json.dumps(res["{RAD_23}"], ensure_ascii=False))
"""
        salida = self._correr_con_portal("normal", codigo)
        datos = json.loads(salida.splitlines()[-1])
        self.assertEqual("ok_con_resultados", datos["estado"])
        self.assertEqual(["largo", "corto", "nombre"], datos["fases_verificadas"])
        titulos = [it["titulo"] for it in datos["items"]]
        self.assertIn("AUTO ADMISORIO", titulos)
        self.assertIn("ESTADO 091 CARTAGENA", titulos)
        self.assertIn("AUTO FIJA FECHA AUDIENCIA", titulos)
        # Falsos positivos de otros juzgados/ciudades descartados
        self.assertNotIn("ESTADO 015 BOGOTA", titulos)
        self.assertNotIn("ESTADO 016 CALI", titulos)
        self.assertNotIn("ESTADO 017 MEDELLIN", titulos)

    def test_error_portal_no_se_oculta(self):
        codigo = f"""
import json, revisar_rama
proc = {{
    "radicado": "{RAD_23}",
    "nombre": "JORGE LUIS QUINTANA IZQUIERDO",
    "despacho": "JUZGADO 07 DE FAMILIA DE CARTAGENA",
    "formato": "auto",
}}
res = revisar_rama.consultar_todos([proc])
print(json.dumps(res["{RAD_23}"], ensure_ascii=False))
"""
        salida = self._correr_con_portal("error503", codigo)
        datos = json.loads(salida.splitlines()[-1])
        self.assertEqual("error_portal", datos["estado"])
        self.assertEqual([], datos["fases_verificadas"])

    def test_filtrado_inteligente_corto_y_descargar_rama(self):
        proc = {
            "radicado": RAD_23,
            "nombre": "JORGE LUIS QUINTANA IZQUIERDO",
            "despacho": "JUZGADO 07 DE FAMILIA DE CARTAGENA",
            "formato": "corto",
        }
        candidatos = [
            {"titulo": "ESTADO CALI", "texto": "2023-00411 JORGE MARTINEZ JUZGADO 02 LABORAL DE CALI", "largo": False, "hits": 1},
            {"titulo": "ESTADO BOGOTA", "texto": "11001310300120230041100 2023-00411 JORGE QUINTANA BOGOTA", "largo": False, "hits": 2},
            {"titulo": "ESTADO CARTAGENA", "texto": "2023-00411 JORGE QUINTANA JUZGADO 07 DE FAMILIA DE CARTAGENA", "largo": False, "hits": 2},
        ]
        elegidos = revisar_rama.elegir_por_corto(candidatos, 4, "corto", proc=proc)
        self.assertEqual(["ESTADO CARTAGENA"], [e["titulo"] for e in elegidos])

        f_largo = descargar_rama.derivar_filtros(proc)
        self.assertEqual("2023", f_largo["anio"])
        self.assertEqual("00411", f_largo["consecutivo"])
        self.assertEqual("130013110007", f_largo["cod_despacho"])

        f_corto = descargar_rama.derivar_filtros({
            "radicado": "2023-00411",
            "nombre": "JORGE QUINTANA",
            "despacho": "JUZGADO 07 DE FAMILIA DE CARTAGENA",
        })
        self.assertEqual("2023", f_corto["anio"])
        self.assertEqual("00411", f_corto["consecutivo"])
        self.assertEqual("", f_corto["cod_despacho"])
        self.assertEqual("CARTAGENA", f_corto["muni"])
        self.assertEqual("FAMILIA", f_corto["esp"])

        texto_estado = (
            "2023-00411 PEDRO PEREZ AUTO RECHAZA\n"
            "2023-00411 JORGE LUIS QUINTANA IZQUIERDO AUTO FIJA FECHA\n"
        )
        anot, fila = descargar_rama.extraer_pista_desde_estado(texto_estado, "2023-00411", "JORGE LUIS QUINTANA IZQUIERDO")
        self.assertIn("AUTO FIJA FECHA", anot)
        self.assertIn("QUINTANA", fila)

    def test_empaquetado_windows_incluye_modulos_nuevos_y_excluye_datos_vivos(self):
        ruta_prep = ROOT / "preparar_paquete_windows.py"
        if not ruta_prep.is_file():
            self.skipTest("Solo aplica en GEMMA-OS")
        import preparar_paquete_windows as pw

        self.assertTrue(pw.incluir_en_paquete(Path("acciones_ia.py"), set()))
        self.assertTrue(pw.incluir_en_paquete(Path("radicado_flexible.py"), set()))
        self.assertTrue(pw.incluir_en_paquete(Path("assets/web/tailwind.js"), set()))
        self.assertFalse(pw.incluir_en_paquete(Path(".env"), {".env"}))
        self.assertFalse(pw.incluir_en_paquete(Path("historial_chat.json"), {"historial_chat.json"}))
        self.assertFalse(pw.incluir_en_paquete(Path("perfil_abogado.json"), {"perfil_abogado.json"}))
        self.assertFalse(pw.incluir_en_paquete(Path("radicados.json"), {"radicados.json"}))


if __name__ == "__main__":
    unittest.main()
