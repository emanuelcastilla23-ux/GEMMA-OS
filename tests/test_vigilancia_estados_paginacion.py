import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import descargar_rama
import revisar_rama
import vigilancia_rama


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
    inicio_curs_vistos = []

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
        base_ini = f"http://127.0.0.1:{self.server.server_port}/inicio"
        ns = "_co_com_avanti_efectosProcesales_PublicacionesEfectosProcesalesPortletV2_INSTANCE_BIyXQFHVaYaq_"

        if self.modo == "inicio_acotado" and parsed.path == "/inicio":
            jsp = (qs.get(f"{ns}jspPage") or [""])[0]
            if "detail.jsp" in jsp:
                art = (qs.get(f"{ns}articleId") or [""])[0]
                if art == "1001":
                    html = (
                        "<html><body>"
                        f'<a href="{base_ini}/documents/0411-2023AUTOFIJAFECHA.pdf">0411-2023AUTOFIJAFECHA.pdf</a>'
                        "</body></html>"
                    )
                else:
                    html = "<html><body>Sin adjuntos</body></html>"
            else:
                cur_ini = int((qs.get(f"{ns}cur") or ["1"])[0])
                self.__class__.inicio_curs_vistos.append(cur_ini)
                if cur_ini == 1:
                    html = f"""<!DOCTYPE html><html><body>
                    <div id="PublicacionesEfectosProcesalesPortletV2_INSTANCE_BIyXQFHVaYaq">
                      <div>Despacho: 130013110007 - JUZGADO 007 DE FAMILIA DEL CIRCUITO DE CARTAGENA
                        <span>Fecha de Publicación:</span> 2026-12-10
                        <a href="{base_ini}?{ns}jspPage=%2FMETA-INF%2Fresources%2Fdetail.jsp&amp;{ns}articleId=1001" title="Ver ESTADO 214 DE DICIEMBRE 11 DE 2026">Ver detalle</a>
                      </div>
                      <a href="{base_ini}?{ns}action=busqueda&amp;{ns}cur=2">2</a>
                    </div></body></html>"""
                else:
                    html = f"""<!DOCTYPE html><html><body>
                    <div id="PublicacionesEfectosProcesalesPortletV2_INSTANCE_BIyXQFHVaYaq">
                      <div>Despacho: 130013110007 - JUZGADO 007 DE FAMILIA DEL CIRCUITO DE CARTAGENA
                        <span>Fecha de Publicación:</span> 2026-11-20
                        <a href="{base_ini}?{ns}jspPage=%2FMETA-INF%2Fresources%2Fdetail.jsp&amp;{ns}articleId=1002" title="Ver ESTADO 200 DE NOVIEMBRE 20 DE 2026">Ver detalle</a>
                      </div>
                      <a href="{base_ini}?{ns}action=busqueda&amp;{ns}cur=3">3</a>
                    </div></body></html>"""
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode("utf-8"))
            return

        if self.modo == "truncado":
            if "2026-00570" in q and "130013110007" not in q:
                items = (
                    f'<li class="list-group-item"><a href="{base}#t{cur}a">ESTADO {cur}A BOGOTA</a>'
                    f' Radicado 11001310300120260057000 2026-00570 PEDRO PEREZ BOGOTA el día 04 Dic 2026</li>'
                    f'<li class="list-group-item"><a href="{base}#t{cur}b">ESTADO {cur}B CALI</a>'
                    f' Proceso 2026-00570 MARIA LOPEZ JUZGADO 02 CIVIL DE CALI el día 10 May 2026</li>'
                    f'<li class="list-group-item"><a href="{base}#t{cur}c">ESTADO {cur}C MEDELLIN</a>'
                    f' Proceso 2026-00570 CARLOS RUIZ JUZGADO 04 LABORAL DE MEDELLIN el día 23 Oct 2026</li>'
                )
                html = _pagina_html("Publicaciones", items, 1028, next_href=f"{base}?q=%222026-00570%22&cur={cur + 1}")
            else:
                html = _pagina_html("Publicaciones", "", 0)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode("utf-8"))
            return

        if self.modo == "search_corte_fecha":
            if "2026-00570" in q:
                if cur == 1:
                    items = (
                        f'<li class="list-group-item"><a href="{base}#sf1">ESTADO 01 BOGOTA</a>'
                        f' Proceso 2026-00570 OTRO JUZGADO BOGOTA el día 08 Dic 2026</li>'
                        f'<li class="list-group-item"><a href="{base}#sf2">ESTADO 02 CALI</a>'
                        f' Proceso 2026-00570 OTRO JUZGADO CALI el día 02 Dic 2026</li>'
                    )
                    html = _pagina_html("Publicaciones", items, 500, next_href=f"{base}?q=%222026-00570%22&cur=2")
                else:
                    items = (
                        f'<li class="list-group-item"><a href="{base}#sf3">ESTADO 03 MEDELLIN</a>'
                        f' Proceso 2026-00570 OTRO JUZGADO MEDELLIN el día 25 Nov 2026</li>'
                        f'<li class="list-group-item"><a href="{base}#sf4">ESTADO 04 BOGOTA</a>'
                        f' Proceso 2026-00570 OTRO JUZGADO BOGOTA el día 20 Nov 2026</li>'
                    )
                    html = _pagina_html("Publicaciones", items, 500, next_href=f"{base}?q=%222026-00570%22&cur=3")
            else:
                html = _pagina_html("Publicaciones", "", 0)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode("utf-8"))
            return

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
                html = _pagina_html("Publicaciones", items, 4, next_href=f"{base}?q=%222023-00411%22&cur=2")
            elif cur == 2:
                items = (
                    f'<li class="list-group-item"><a href="{base}#fp3">ESTADO 017 MEDELLIN</a>'
                    f' Proceso 2023-00411 CARLOS GOMEZ JUZGADO 04 CIVIL DE MEDELLIN el día 08 Dic 2026</li>'
                )
                html = _pagina_html("Publicaciones", items, 4, next_href=f"{base}?q=%222023-00411%22&cur=3")
            else:
                items = (
                    f'<li class="list-group-item"><a href="{base}#real_p3">ESTADO 091 CARTAGENA</a>'
                    f' Proceso 2023-00411 JORGE QUINTANA JUZGADO 07 DE FAMILIA DE CARTAGENA el día 09 Dic 2026</li>'
                )
                html = _pagina_html("Publicaciones", items, 4)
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
    def _correr_con_portal(self, modo, codigo, devolver_handler=False):
        class Handler(_MockPortalHandler):
            pass

        Handler.modo = modo
        Handler.inicio_curs_vistos = []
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
            if devolver_handler:
                return proc.stdout.strip(), Handler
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

    def test_truncamiento_parcial_nunca_reporta_sin_novedades_silencioso(self):
        rad_prob = "13001311000720260057000"
        codigo = f"""
import json, revisar_rama
proc = {{
    "radicado": "{rad_prob}",
    "nombre": "RITA PETRONA PUERTA PUELLO",
    "despacho": "Juzgado 007 de Familia del Circuito de Cartagena",
    "desde": "2026-11-23",
    "formato": "corto",
}}
res = revisar_rama.consultar_todos([proc], fecha_inicio_global="2026-11-23")
print(json.dumps(res["{rad_prob}"], ensure_ascii=False))
"""
        salida = self._correr_con_portal("truncado", codigo)
        datos = json.loads(salida.splitlines()[-1])
        self.assertEqual("revision_parcial", datos["estado"])
        self.assertNotEqual("ok_sin_resultados", datos["estado"])
        self.assertTrue(datos["fases_truncadas"])
        trunc = datos["fases_truncadas"][0]
        self.assertEqual("corto", trunc["fase"])
        self.assertEqual(1028, trunc["total"])
        self.assertLess(trunc["leidos"], 1028)
        self.assertIn("parcial", datos["detalle"].lower())

        # Verifica visibilidad en el reporte Excel de vigilancia_rama sin tocar archivos vivos
        with tempfile.TemporaryDirectory() as d:
            tmp_json = os.path.join(d, "radicados.json")
            tmp_inf = os.path.join(d, "Informes")
            with open(tmp_json, "w", encoding="utf-8") as f:
                json.dump({
                    "fecha_inicio_global": "2026-11-23",
                    "procesos": [{
                        "nombre": "RITA PETRONA PUERTA PUELLO",
                        "radicado": rad_prob,
                        "despacho": "Juzgado 007 de Familia del Circuito de Cartagena",
                        "desde": "2026-11-23",
                        "estado_consulta": "revision_parcial",
                        "detalle_estado": datos["detalle"],
                        "ultima_revision": "2026-12-11 02:25",
                        "novedades": [],
                        "historial_portal": [],
                    }],
                }, f, ensure_ascii=False)
            orig_json = vigilancia_rama.RUTA_JSON
            orig_inf = vigilancia_rama.CARPETA_INFORMES
            orig_est = vigilancia_rama.RUTA_ESTADO
            try:
                vigilancia_rama.RUTA_JSON = tmp_json
                vigilancia_rama.CARPETA_INFORMES = tmp_inf
                vigilancia_rama.RUTA_ESTADO = os.path.join(d, "estado_vigilancia.json")
                ruta_xlsx, total, _, meta = vigilancia_rama.exportar_excel_publicaciones([], retornar_meta=True)
                self.assertEqual(1, total)
                self.assertEqual(1, meta["revisiones_parciales"])
                with zipfile.ZipFile(ruta_xlsx, "r") as zf:
                    sheet1 = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
                self.assertIn("REVISIÓN PARCIAL / INCOMPLETA", sheet1)
            finally:
                vigilancia_rama.RUTA_JSON = orig_json
                vigilancia_rama.CARPETA_INFORMES = orig_inf
                vigilancia_rama.RUTA_ESTADO = orig_est

    def test_acotacion_nativa_despacho_fecha_y_corte_seguro_por_fecha(self):
        # Subcaso A: /inicio filtrado por idDespacho + desde corta en cur=2 al bajar de 2026-11-23
        codigo_ini = f"""
import json, revisar_rama
proc = {{
    "radicado": "{RAD_23}",
    "nombre": "JORGE LUIS QUINTANA IZQUIERDO",
    "despacho": "Juzgado 007 de Familia del Circuito de Cartagena",
    "desde": "2026-11-23",
    "formato": "corto",
    "_fecha_fin_test": "2026-12-11",
}}
res = revisar_rama.consultar_todos([proc], fecha_inicio_global="2026-11-23")
print(json.dumps(res["{RAD_23}"], ensure_ascii=False))
"""
        salida_ini, handler_ini = self._correr_con_portal("inicio_acotado", codigo_ini, devolver_handler=True)
        datos_ini = json.loads(salida_ini.splitlines()[-1])
        self.assertEqual("ok_con_resultados", datos_ini["estado"])
        self.assertEqual([], datos_ini["fases_truncadas"])
        self.assertTrue(datos_ini["metricas_fases"]["corto"]["corte_fecha_seguro"])
        self.assertNotIn(3, handler_ini.inicio_curs_vistos)
        titulos_ini = [it["titulo"] for it in datos_ini["items"]]
        self.assertIn("0411-2023AUTOFIJAFECHA.pdf", titulos_ini)

        # Subcaso B: /search ordenado descendentemente por fecha aplica corte seguro en pág. 2
        rad_prob = "13001311000720260057000"
        codigo_s = f"""
import json, revisar_rama
proc = {{
    "radicado": "{rad_prob}",
    "nombre": "RITA PETRONA PUERTA PUELLO",
    "despacho": "Juzgado 007 de Familia del Circuito de Cartagena",
    "desde": "2026-11-23",
    "formato": "corto",
}}
res = revisar_rama.consultar_todos([proc], fecha_inicio_global="2026-11-23")
print(json.dumps(res["{rad_prob}"], ensure_ascii=False))
"""
        salida_s = self._correr_con_portal("search_corte_fecha", codigo_s)
        datos_s = json.loads(salida_s.splitlines()[-1])
        self.assertEqual("ok_sin_resultados", datos_s["estado"])
        self.assertEqual([], datos_s["fases_truncadas"])
        self.assertTrue(datos_s["metricas_fases"]["corto"]["corte_fecha_seguro"])
        self.assertEqual(2, datos_s["metricas_fases"]["corto"]["paginas"])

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
