import ast
import contextlib
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from unittest import mock
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import descargar_rama
import revisar_rama
import terminos_rama
import vigilancia_rama


RAD_23 = "11001311000120230000300"

# Archivos con datos vivos del consultorio: ningún test debe leerlos ni escribirlos.
ARCHIVOS_VIVOS = (
    "radicados.json",
    "terminos.json",
    "perfil_abogado.json",
    "memoria.json",
    "memoria_aprendizaje.json",
    "estado_vigilancia.json",
    "correo_cuentas.json",
    "alerta_rama_pendiente.txt",
)

# Fixtures mínimos para el sandbox: nunca se copian los datos vivos.
_FIXTURES = {
    "radicados.json": '{"fecha_inicio_global": "", "procesos": []}',
    "terminos.json": '{"terminos": []}',
    "perfil_abogado.json": "{}",
}

_ATRIBUTOS_RUTA = ("RUTA_", "CARPETA_", "RAIZ_")

# Preludio que se ejecuta dentro de cada subproceso del test: importa los
# módulos de Rama, redirige todas sus rutas a un sandbox temporal y siembra
# fixtures mínimos (ningún archivo vivo del proyecto se abre).
_PRELUDE_AISLAMIENTO = """
import json, os, pathlib, sys
import descargar_rama, revisar_rama, terminos_rama, vigilancia_rama  # noqa: F401
_arena = pathlib.Path(os.environ["GEMMA_TEST_SANDBOX"])
_arena.mkdir(parents=True, exist_ok=True)
for _nombre, _contenido in json.loads(os.environ["GEMMA_TEST_FIXTURES"]).items():
    (_arena / _nombre).write_text(_contenido, encoding="utf-8")
_raiz = pathlib.Path(os.environ["GEMMA_TEST_RAIZ"]).resolve()
for _mod in list(sys.modules.values()):
    _archivo = getattr(_mod, "__file__", None)
    if not _archivo:
        continue
    try:
        _ruta_mod = pathlib.Path(_archivo).resolve()
    except OSError:
        continue
    if _raiz not in _ruta_mod.parents:
        continue
    for _attr, _valor in list(vars(_mod).items()):
        if not _attr.startswith(("RUTA_", "CARPETA_", "RAIZ_")):
            continue
        if isinstance(_valor, str) and os.path.isabs(_valor):
            setattr(_mod, _attr, str(_arena / os.path.basename(_valor)))
"""


@contextlib.contextmanager
def _rutas_aisladas(directorio):
    """Redirige en proceso todas las rutas de datos a un directorio temporal."""
    arena = Path(directorio)
    arena.mkdir(parents=True, exist_ok=True)
    for nombre, contenido in _FIXTURES.items():
        ruta = arena / nombre
        if not ruta.exists():
            ruta.write_text(contenido, encoding="utf-8")
    parches = []
    for modulo in (descargar_rama, revisar_rama, terminos_rama, vigilancia_rama):
        for atributo, valor in list(vars(modulo).items()):
            if not atributo.startswith(_ATRIBUTOS_RUTA):
                continue
            if not isinstance(valor, str) or not os.path.isabs(valor):
                continue
            parche = mock.patch.object(modulo, atributo, str(arena / os.path.basename(valor)))
            parche.start()
            parches.append(parche)
    try:
        yield arena
    finally:
        for parche in reversed(parches):
            parche.stop()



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
                        f'<a href="{base_ini}/documents/0003-2023AUTOFIJAFECHA.pdf">0003-2023AUTOFIJAFECHA.pdf</a>'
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
                      <div>Despacho: 110013110001 - JUZGADO 007 DE FAMILIA DEL CIRCUITO DE CARTAGENA
                        <span>Fecha de Publicación:</span> 2026-12-10
                        <a href="{base_ini}?{ns}jspPage=%2FMETA-INF%2Fresources%2Fdetail.jsp&amp;{ns}articleId=1001" title="Ver ESTADO 214 DE DICIEMBRE 11 DE 2026">Ver detalle</a>
                      </div>
                      <a href="{base_ini}?{ns}action=busqueda&amp;{ns}cur=2">2</a>
                    </div></body></html>"""
                else:
                    html = f"""<!DOCTYPE html><html><body>
                    <div id="PublicacionesEfectosProcesalesPortletV2_INSTANCE_BIyXQFHVaYaq">
                      <div>Despacho: 110013110001 - JUZGADO 007 DE FAMILIA DEL CIRCUITO DE CARTAGENA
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
            if "2026-00001" in q and "110013103001" not in q:
                items = (
                    f'<li class="list-group-item"><a href="{base}#t{cur}a">ESTADO {cur}A BOGOTA</a>'
                    f' Radicado 11001310300120260000100 2026-00001 PEDRO PEREZ BOGOTA el día 04 Dic 2026</li>'
                    f'<li class="list-group-item"><a href="{base}#t{cur}b">ESTADO {cur}B CALI</a>'
                    f' Proceso 2026-00001 MARIA LOPEZ JUZGADO 02 CIVIL DE CALI el día 10 May 2026</li>'
                    f'<li class="list-group-item"><a href="{base}#t{cur}c">ESTADO {cur}C MEDELLIN</a>'
                    f' Proceso 2026-00001 CARLOS RUIZ JUZGADO 04 LABORAL DE MEDELLIN el día 23 Oct 2026</li>'
                )
                html = _pagina_html("Publicaciones", items, 1028, next_href=f"{base}?q=%222026-00001%22&cur={cur + 1}")
            else:
                html = _pagina_html("Publicaciones", "", 0)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode("utf-8"))
            return

        if self.modo == "search_corte_fecha":
            if "2026-00001" in q:
                if cur == 1:
                    items = (
                        f'<li class="list-group-item"><a href="{base}#sf1">ESTADO 01 BOGOTA</a>'
                        f' Proceso 2026-00001 OTRO JUZGADO BOGOTA el día 08 Dic 2026</li>'
                        f'<li class="list-group-item"><a href="{base}#sf2">ESTADO 02 CALI</a>'
                        f' Proceso 2026-00001 OTRO JUZGADO CALI el día 02 Dic 2026</li>'
                    )
                    html = _pagina_html("Publicaciones", items, 500, next_href=f"{base}?q=%222026-00001%22&cur=2")
                else:
                    items = (
                        f'<li class="list-group-item"><a href="{base}#sf3">ESTADO 03 MEDELLIN</a>'
                        f' Proceso 2026-00001 OTRO JUZGADO MEDELLIN el día 25 Nov 2026</li>'
                        f'<li class="list-group-item"><a href="{base}#sf4">ESTADO 04 BOGOTA</a>'
                        f' Proceso 2026-00001 OTRO JUZGADO BOGOTA el día 20 Nov 2026</li>'
                    )
                    html = _pagina_html("Publicaciones", items, 500, next_href=f"{base}?q=%222026-00001%22&cur=3")
            else:
                html = _pagina_html("Publicaciones", "", 0)
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode("utf-8"))
            return

        if self.modo == "corto_paginas":
            if "2023-00003" in q:
                nxt = f"{base}?q=%222023-00003%22&cur={cur + 1}"
                if cur <= 11:
                    items = (
                        f'<li class="list-group-item"><a href="{base}#cp{cur}">ESTADO {cur:03d} BOGOTA</a>'
                        f' Proceso 2023-00003 PEDRO PEREZ JUZGADO 01 CIVIL DE BOGOTA el día 09 Dic 2026</li>'
                    )
                    html = _pagina_html("Publicaciones", items, 12, next_href=nxt)
                elif cur == 12:
                    items = (
                        f'<li class="list-group-item"><a href="{base}#cp{cur}">ESTADO 912 CARTAGENA</a>'
                        f' Proceso 2023-00003 CARLOS EJEMPLO JUZGADO 07 DE FAMILIA DE CARTAGENA el día 09 Dic 2026</li>'
                    )
                    html = _pagina_html("Publicaciones", items, 12, next_href=nxt)
                else:
                    html = _pagina_html("Publicaciones", "", 12)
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
                f' Radicado {RAD_23} CARLOS EJEMPLO el día 10 Feb 2026</li>'
            )
            html = _pagina_html("Publicaciones", items, 1)
        elif "2023-00003" in q:
            if cur == 1:
                items = (
                    f'<li class="list-group-item"><a href="{base}#fp1">ESTADO 015 BOGOTA</a>'
                    f' Radicado 11001310300120230000300 2023-00003 PEDRO PEREZ BOGOTA el día 09 Dic 2026</li>'
                    f'<li class="list-group-item"><a href="{base}#fp2">ESTADO 016 CALI</a>'
                    f' Proceso 2023-00003 JORGE MARTINEZ JUZGADO 02 LABORAL DE CALI el día 09 Dic 2026</li>'
                )
                html = _pagina_html("Publicaciones", items, 4, next_href=f"{base}?q=%222023-00003%22&cur=2")
            elif cur == 2:
                items = (
                    f'<li class="list-group-item"><a href="{base}#fp3">ESTADO 017 MEDELLIN</a>'
                    f' Proceso 2023-00003 CARLOS GOMEZ JUZGADO 04 CIVIL DE MEDELLIN el día 08 Dic 2026</li>'
                )
                html = _pagina_html("Publicaciones", items, 4, next_href=f"{base}?q=%222023-00003%22&cur=3")
            else:
                items = (
                    f'<li class="list-group-item"><a href="{base}#real_p3">ESTADO 091 CARTAGENA</a>'
                    f' Proceso 2023-00003 CARLOS EJEMPLO JUZGADO 07 DE FAMILIA DE CARTAGENA el día 09 Dic 2026</li>'
                )
                html = _pagina_html("Publicaciones", items, 4)
        elif "ejemplo" in q.lower():
            items = (
                f'<li class="list-group-item"><a href="{base}#nom_ok">AUTO FIJA FECHA AUDIENCIA</a>'
                f' EJEMPLO CARLOS 2023-00003 JUZGADO 07 DE FAMILIA DE CARTAGENA el día 10 Dic 2026</li>'
            )
            html = _pagina_html("Publicaciones", items, 1)
        else:
            html = _pagina_html("Publicaciones", "", 0)

        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(html.encode("utf-8"))


class VigilanciaEstadosPaginacionTests(unittest.TestCase):
    def _correr_con_portal(self, modo, codigo, devolver_handler=False, env_extra=None):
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
                sandbox = Path(d) / "sandbox"
                entorno = _aislar_qt(os.environ.copy(), d)
                entorno["RAMA_URL_TEST"] = url_test
                entorno["GEMMA_TEST_SANDBOX"] = str(sandbox)
                entorno["GEMMA_TEST_RAIZ"] = str(ROOT)
                entorno["GEMMA_TEST_FIXTURES"] = json.dumps(_FIXTURES)
                entorno.update(env_extra or {})
                proc = subprocess.run(
                    [sys.executable, "-c", _PRELUDE_AISLAMIENTO + codigo],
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
    "nombre": "CARLOS EJEMPLO",
    "despacho": "JUZGADO 07 DE FAMILIA DE CARTAGENA",
    "formato": "auto",
}}
res = revisar_rama.consultar_todos([proc], incluir_revision_despacho=False)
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

    _CODIGO_CORTO_PAGINAS = f"""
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

    def test_corto_pagina_mas_alla_de_8_hasta_agotar_total(self):
        salida = self._correr_con_portal("corto_paginas", self._CODIGO_CORTO_PAGINAS)
        datos = json.loads(salida.splitlines()[-1])
        m = datos["metricas_fases"]["corto"]
        self.assertEqual(12, m["paginas"])
        self.assertEqual(12, m["paginas_portal"])
        self.assertFalse(m["truncada"])
        self.assertNotEqual("revision_parcial", datos["estado"])
        self.assertEqual([], datos["fases_truncadas"])
        titulos = [it["titulo"] for it in datos.get("items", [])]
        self.assertIn("ESTADO 912 CARTAGENA", titulos)

    def test_corto_limite_seguridad_configurable(self):
        salida = self._correr_con_portal(
            "corto_paginas", self._CODIGO_CORTO_PAGINAS,
            env_extra={"GEMMA_RAMA_MAX_PAGINAS_CORTO": "5"},
        )
        datos = json.loads(salida.splitlines()[-1])
        self.assertEqual("revision_parcial", datos["estado"])
        self.assertTrue(datos["fases_truncadas"])
        self.assertEqual("corto", datos["fases_truncadas"][0]["fase"])
        self.assertEqual(12, datos["fases_truncadas"][0]["total"])
        m = datos["metricas_fases"]["corto"]
        self.assertEqual(5, m["limite_paginas"])
        self.assertEqual(5, m["paginas"])
        self.assertTrue(m["truncada"])

    def test_limite_y_paginas_totales(self):
        self.assertEqual(12, revisar_rama.paginas_totales(12, 1))
        self.assertEqual(343, revisar_rama.paginas_totales(1028, 3))
        self.assertEqual(1, revisar_rama.paginas_totales(0, 3))
        self.assertIsNone(revisar_rama.paginas_totales(None, 3))
        self.assertIsNone(revisar_rama.paginas_totales(10, 0))
        var = revisar_rama.ENV_MAX_PAGINAS_CORTO
        with mock.patch.dict(os.environ, {var: "7"}):
            self.assertEqual(7, revisar_rama.limite_paginas_fase("corto"))
        with mock.patch.dict(os.environ, {var: "abc"}):
            self.assertEqual(60, revisar_rama.limite_paginas_fase("corto"))
        with mock.patch.dict(os.environ):
            os.environ.pop(var, None)
            self.assertEqual(60, revisar_rama.limite_paginas_fase("corto"))
        self.assertEqual(3, revisar_rama.limite_paginas_fase("largo"))

    def test_error_portal_no_se_oculta(self):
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
        salida = self._correr_con_portal("error503", codigo)
        datos = json.loads(salida.splitlines()[-1])
        self.assertEqual("error_portal", datos["estado"])
        self.assertEqual([], datos["fases_verificadas"])

    def test_filtrado_inteligente_corto_y_descargar_rama(self):
        proc = {
            "radicado": RAD_23,
            "nombre": "CARLOS EJEMPLO",
            "despacho": "JUZGADO 07 DE FAMILIA DE CARTAGENA",
            "formato": "corto",
        }
        candidatos = [
            {"titulo": "ESTADO CALI", "texto": "2023-00003 JORGE MARTINEZ JUZGADO 02 LABORAL DE CALI", "largo": False, "hits": 1},
            {"titulo": "ESTADO BOGOTA", "texto": "11001310300120230000300 2023-00003 CARLOS EJEMPLO BOGOTA", "largo": False, "hits": 2},
            {"titulo": "ESTADO CARTAGENA", "texto": "2023-00003 CARLOS EJEMPLO JUZGADO 07 DE FAMILIA DE CARTAGENA", "largo": False, "hits": 2},
        ]
        elegidos = revisar_rama.elegir_por_corto(candidatos, 4, "corto", proc=proc)
        self.assertEqual(["ESTADO CARTAGENA"], [e["titulo"] for e in elegidos])

        f_largo = descargar_rama.derivar_filtros(proc)
        self.assertEqual("2023", f_largo["anio"])
        self.assertEqual("00003", f_largo["consecutivo"])
        self.assertEqual("110013110001", f_largo["cod_despacho"])

        f_corto = descargar_rama.derivar_filtros({
            "radicado": "2023-00003",
            "nombre": "CARLOS EJEMPLO",
            "despacho": "JUZGADO 07 DE FAMILIA DE CARTAGENA",
        })
        self.assertEqual("2023", f_corto["anio"])
        self.assertEqual("00003", f_corto["consecutivo"])
        self.assertEqual("", f_corto["cod_despacho"])
        self.assertEqual("CARTAGENA", f_corto["muni"])
        self.assertEqual("FAMILIA", f_corto["esp"])

        texto_estado = (
            "2023-00003 PEDRO PEREZ AUTO RECHAZA\n"
            "2023-00003 CARLOS EJEMPLO AUTO FIJA FECHA\n"
        )
        anot, fila = descargar_rama.extraer_pista_desde_estado(texto_estado, "2023-00003", "CARLOS EJEMPLO")
        self.assertIn("AUTO FIJA FECHA", anot)
        self.assertIn("EJEMPLO", fila)

    def test_truncamiento_parcial_nunca_reporta_sin_novedades_silencioso(self):
        rad_prob = "11001310300120260000100"
        codigo = f"""
import json, revisar_rama
proc = {{
    "radicado": "{rad_prob}",
    "nombre": "EJEMPLO DEMANDANTE",
    "despacho": "Juzgado 007 de Familia del Circuito de Cartagena",
    "desde": "2026-11-23",
    "ultima_verificacion": "2026-12-01 08:00",
    "historial_portal": [{{"titulo": "prev", "fecha_iso": "2026-12-01", "despacho_confirmado": True, "fase": "corto", "radicado_completo": False, "verificado_en": "2026-12-01 08:00"}}],
    "formato": "corto",
    "_fecha_fin_test": "2026-12-11",
}}
res = revisar_rama.consultar_todos([proc], fecha_inicio_global="2026-11-23", incluir_revision_despacho=False)
print(json.dumps(res["{rad_prob}"], ensure_ascii=False))
"""
        salida = self._correr_con_portal("truncado", codigo, env_extra={"GEMMA_RAMA_MAX_PAGINAS_CORTO": "8"})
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
        with tempfile.TemporaryDirectory() as d, _rutas_aisladas(d):
            tmp_json = os.path.join(d, "radicados.json")
            with open(tmp_json, "w", encoding="utf-8") as f:
                json.dump({
                    "fecha_inicio_global": "2026-11-23",
                    "procesos": [{
                        "nombre": "EJEMPLO DEMANDANTE",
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
            ruta_xlsx, total, _, meta = vigilancia_rama.exportar_excel_publicaciones([], retornar_meta=True)
            self.assertEqual(1, total)
            self.assertEqual(1, meta["revisiones_parciales"])
            self.assertTrue(str(ruta_xlsx).startswith(d))
            with zipfile.ZipFile(ruta_xlsx, "r") as zf:
                sheet1 = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
            self.assertIn("REVISIÓN PARCIAL / INCOMPLETA", sheet1)

    def test_acotacion_nativa_despacho_fecha_y_corte_seguro_por_fecha(self):
        # Subcaso A: /inicio filtrado por idDespacho + desde corta en cur=2 al bajar de 2026-11-23
        codigo_ini = f"""
import json, revisar_rama
_orig_http_get = revisar_rama._http_get_bytes
revisar_rama._http_get_bytes = lambda opener, url, *a, **kw: _orig_http_get(
    opener, url, *a, **{{**kw, "bloquear_downgrade_https": False}}
)
proc = {{
    "radicado": "{RAD_23}",
    "nombre": "CARLOS EJEMPLO",
    "despacho": "Juzgado 007 de Familia del Circuito de Cartagena",
    "desde": "2026-11-23",
    "ultima_verificacion": "2026-12-01 08:00",
    "historial_portal": [{{"titulo": "prev", "fecha_iso": "2026-12-01", "despacho_confirmado": True, "fase": "corto", "radicado_completo": False, "verificado_en": "2026-12-01 08:00"}}],
    "formato": "corto",
    "_fecha_fin_test": "2026-12-11",
}}
res = revisar_rama.consultar_todos([proc], fecha_inicio_global="2026-11-23", incluir_revision_despacho=False)
print(json.dumps(res["{RAD_23}"], ensure_ascii=False))
"""
        salida_ini, handler_ini = self._correr_con_portal("inicio_acotado", codigo_ini, devolver_handler=True)
        datos_ini = json.loads(salida_ini.splitlines()[-1])
        self.assertEqual("ok_con_resultados", datos_ini["estado"])
        self.assertEqual([], datos_ini["fases_truncadas"])
        self.assertTrue(datos_ini["metricas_fases"]["corto"]["corte_fecha_seguro"])
        self.assertNotIn(3, handler_ini.inicio_curs_vistos)
        titulos_ini = [it["titulo"] for it in datos_ini["items"]]
        self.assertIn("0003-2023AUTOFIJAFECHA.pdf", titulos_ini)

        # Subcaso B: /search ordenado descendentemente por fecha aplica corte seguro en pág. 2
        rad_prob = "11001310300120260000100"
        codigo_s = f"""
import json, revisar_rama
proc = {{
    "radicado": "{rad_prob}",
    "nombre": "EJEMPLO DEMANDANTE",
    "despacho": "Juzgado 007 de Familia del Circuito de Cartagena",
    "desde": "2026-11-23",
    "ultima_verificacion": "2026-12-01 08:00",
    "historial_portal": [{{"titulo": "prev", "fecha_iso": "2026-12-01", "despacho_confirmado": True, "fase": "corto", "radicado_completo": False, "verificado_en": "2026-12-01 08:00"}}],
    "formato": "corto",
    "_fecha_fin_test": "2026-12-11",
}}
res = revisar_rama.consultar_todos([proc], fecha_inicio_global="2026-11-23", incluir_revision_despacho=False)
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

    def test_subproceso_usa_rutas_aisladas_y_no_archivos_vivos(self):
        codigo = """
import os, terminos_rama, vigilancia_rama
print(terminos_rama.RUTA_TERMINOS)
print(terminos_rama.RUTA_JSON)
print(vigilancia_rama.RUTA_ESTADO)
print(vigilancia_rama.CARPETA_INFORMES)
"""
        salida = self._correr_con_portal("normal", codigo)
        rutas = [linea.strip() for linea in salida.splitlines() if linea.strip()]
        self.assertEqual(4, len(rutas), salida)
        for ruta in rutas:
            self.assertNotEqual(os.path.abspath(str(ROOT)), os.path.dirname(ruta))
            self.assertFalse(ruta.startswith(str(ROOT) + os.sep), f"ruta viva usada: {ruta}")
            self.assertIn(os.sep + "sandbox", ruta)

    def test_ningun_test_abre_archivos_vivos_por_nombre_relativo(self):
        infracciones = []
        for archivo in sorted((ROOT / "tests").glob("test_*.py")):
            arbol = ast.parse(archivo.read_text(encoding="utf-8"))
            for nodo in ast.walk(arbol):
                if isinstance(nodo, ast.Call) and isinstance(nodo.func, ast.Name) and nodo.func.id == "open":
                    for arg in nodo.args[:1]:
                        if isinstance(arg, ast.Constant) and arg.value in ARCHIVOS_VIVOS:
                            infracciones.append(f"{archivo.name}:{nodo.lineno} open({arg.value!r})")
                if isinstance(nodo, ast.BinOp) and isinstance(nodo.op, ast.Div):
                    if isinstance(nodo.left, ast.Name) and nodo.left.id == "ROOT":
                        ruta_viva_literal = (
                            isinstance(nodo.right, ast.Constant)
                            and nodo.right.value in ARCHIVOS_VIVOS
                        )
                        ruta_viva_dinamica = (
                            archivo.name == "test_vigilancia_estados_paginacion.py"
                            and isinstance(nodo.right, ast.Name)
                        )
                        if ruta_viva_literal or ruta_viva_dinamica:
                            infracciones.append(
                                f"{archivo.name}:{nodo.lineno} ROOT / {ast.unparse(nodo.right)!r}"
                            )
        self.assertEqual([], infracciones)

    def test_datos_vivos_intactos_tras_operaciones_del_modulo(self):
        def _huellas(arena):
            salida = {}
            for nombre in ARCHIVOS_VIVOS:
                ruta = arena / nombre
                datos = ruta.read_bytes()
                salida[nombre] = (len(datos), hashlib.sha256(datos).hexdigest())
            return salida

        with tempfile.TemporaryDirectory() as d:
            arena = Path(d) / "sandbox"
            arena.mkdir()
            for nombre in ARCHIVOS_VIVOS:
                ruta = arena / nombre
                ruta.write_text(
                    _FIXTURES.get(nombre, '{"synthetic": true}\n'),
                    encoding="utf-8",
                )
            antes = _huellas(arena)
            self._correr_con_portal("normal", """
import json, revisar_rama
proc = {"radicado": "11001311000120230000300", "nombre": "CARLOS EJEMPLO",
        "despacho": "JUZGADO 07 DE FAMILIA DE CARTAGENA", "formato": "auto"}
res = revisar_rama.consultar_todos([proc])
print(json.dumps(res["11001311000120230000300"], ensure_ascii=False))
""", env_extra={"GEMMA_TEST_SANDBOX": str(arena)})
            self.assertEqual(antes, _huellas(arena))


if __name__ == "__main__":
    unittest.main()
