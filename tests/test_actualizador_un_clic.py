import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from unittest import mock
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import actualizacion
import plataforma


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
        }
    )
    return entorno


def _crear_zip_release(version_nueva="1.2.9", extra_files=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        pref = "GEMMA-OS-main/"
        zf.writestr(pref + "VERSION", version_nueva + "\n")
        zf.writestr(pref + "avatar.py", f'# GEMMA OS {version_nueva}\nVERSION_TEST = "{version_nueva}"\n')
        zf.writestr(pref + "nuevo_modulo.py", "ACTIVO = True\n")
        # Archivos trampa que jamás deben sobrescribir los datos vivos del usuario
        zf.writestr(pref + ".env", "API_KEY=SOBRESCRITO_MAL\n")
        zf.writestr(pref + "radicados.json", '{"procesos": []}\n')
        zf.writestr(pref + "terminos.json", '{"terminos": []}\n')
        zf.writestr(pref + "reglas_permanentes.json", "[]\n")
        zf.writestr(pref + "perfil_abogado.json", "{}\n")
        zf.writestr(pref + "historial/sesion1.json", '{"mensajes": []}\n')
        for rel, contenido in (extra_files or {}).items():
            zf.writestr(pref + rel, contenido)
    return buf.getvalue()


def _sembrar_app_sin_git(base: Path, version="1.2.8"):
    (base / "VERSION").write_text(version + "\n", encoding="utf-8")
    (base / "avatar.py").write_text(f'# vieja {version}\nVERSION_TEST = "{version}"\n', encoding="utf-8")
    for mod in ("autoconocimiento.py", "persistencia_json.py", "plataforma.py", "subprocess_compat.py"):
        shutil.copy2(ROOT / mod, base / mod)
    # Datos vivos privados del usuario
    (base / ".env").write_text("ANTHROPIC_API_KEY=secreto_real_123\n", encoding="utf-8")
    (base / "radicados.json").write_text(
        json.dumps({"fecha_inicio_global": "2026-11-23", "procesos": [{"radicado": "11001310300120260000100"}]}, ensure_ascii=False),
        encoding="utf-8",
    )
    (base / "terminos.json").write_text('{"terminos": [{"id": "t1"}]}\n', encoding="utf-8")
    (base / "reglas_permanentes.json").write_text('[{"regla": "usar formato USB", "activa": true}]\n', encoding="utf-8")
    (base / "perfil_abogado.json").write_text('{"nombre": "Emanuel"}\n', encoding="utf-8")
    (base / "historial").mkdir(parents=True, exist_ok=True)
    (base / "historial" / "sesion1.json").write_text('{"mensajes": [{"rol": "user", "texto": "hola"}]}\n', encoding="utf-8")
    (base / "nota_privada_usuario.txt").write_text("NO BORRAR", encoding="utf-8")


class _MockUpdateServer:
    def __init__(self, version_txt="1.2.9", zip_bytes=b"", fail_zip=False):
        self.version_txt = version_txt
        self.zip_bytes = zip_bytes
        self.fail_zip = fail_zip
        self.hits_zip = 0
        self.hits_ver = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                if self.path.startswith("/VERSION"):
                    outer.hits_ver += 1
                    body = (outer.version_txt + "\n").encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path.startswith("/release.zip"):
                    outer.hits_zip += 1
                    if outer.fail_zip:
                        self.send_response(500)
                        self.end_headers()
                        self.wfile.write(b"Internal Server Error")
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Length", str(len(outer.zip_bytes)))
                    self.end_headers()
                    self.wfile.write(outer.zip_bytes)
                    return
                self.send_response(404)
                self.end_headers()

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def url_version(self):
        return f"http://127.0.0.1:{self._server.server_port}/VERSION"

    @property
    def url_zip(self):
        return f"http://127.0.0.1:{self._server.server_port}/release.zip"

    def close(self):
        self._server.shutdown()
        self._server.server_close()


class ActualizadorUnClicTests(unittest.TestCase):
    def _correr_qt_aislado(self, codigo, env_extra=None):
        with tempfile.TemporaryDirectory() as d:
            entorno = _aislar_qt(os.environ.copy(), d)
            if env_extra:
                entorno.update(env_extra)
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

    def test_camino_mas_tarde_cierra_aviso_no_descarga_y_no_repite_en_sesion(self):
        srv = _MockUpdateServer(version_txt="1.2.9", zip_bytes=_crear_zip_release("1.2.9"))
        try:
            codigo = f"""
import json, tempfile
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
import actualizacion
from ui_html import HtmlAvatarWindow

app = QApplication.instance() or QApplication([])
with tempfile.TemporaryDirectory() as d:
    win = HtmlAvatarWindow(
        d + "/hist.json",
        [("auto", "Auto")],
        history_dir=d + "/ses",
        theme_path=d + "/tema.json",
    )
    reinicios = []
    win.reiniciar_app = lambda pend=None: reinicios.append(pend)

    def esperar(ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    for _ in range(30):
        esperar(150)
        if win._web_listo:
            break
    assert win._web_listo, "gemma_ui.html no terminó de cargar"

    actualizacion.reiniciar_estado_sesion()
    win.mostrar_aviso_actualizacion("1.2.8", "1.2.9", ["Mejora en vigilancia"])
    esperar(300)

    estado_modal = {{}}
    def leer_js(expr):
        res = []
        loop = QEventLoop()
        win._pagina.runJavaScript(expr, lambda v: (res.append(v), loop.quit()))
        QTimer.singleShot(3000, loop.quit)
        loop.exec()
        return res[0] if res else None

    estado_modal["abierto"] = leer_js("!!document.getElementById('updateModal')")
    estado_modal["local"] = leer_js("(document.getElementById('updModalLocal')||{{}}).textContent")
    estado_modal["remota"] = leer_js("(document.getElementById('updModalRemote')||{{}}).textContent")
    estado_modal["btn_inst"] = leer_js("(document.getElementById('updBtnInstall')||{{}}).textContent")
    estado_modal["btn_later"] = leer_js("(document.getElementById('updBtnLater')||{{}}).textContent")

    # Clic en 'Más tarde'
    leer_js("document.getElementById('updBtnLater').click(); true")
    esperar(300)

    estado_modal["cerrado_tras_mas_tarde"] = not leer_js("!!document.getElementById('updateModal')")
    estado_modal["pospuesta_en_python"] = actualizacion.fue_pospuesta_en_sesion()

    # Nuevo chequeo automático en la misma sesión NO debe abrir nada ni consultar
    r_auto = actualizacion.verificar(win)
    esperar(300)
    estado_modal["revisor_auto_nulo"] = (r_auto is None)
    estado_modal["sigue_cerrado"] = not leer_js("!!document.getElementById('updateModal')")
    estado_modal["reinicios"] = len(reinicios)

    win.cerrar_recursos_web()
    win.close()
    print(json.dumps(estado_modal, ensure_ascii=False))
"""
            salida = self._correr_qt_aislado(
                codigo,
                env_extra={
                    "GEMMA_UPDATE_VERSION_URL": srv.url_version,
                    "GEMMA_UPDATE_ZIP_URL": srv.url_zip,
                },
            )
            res = json.loads(salida.splitlines()[-1])
            self.assertTrue(res["abierto"])
            self.assertEqual("v1.2.8", res["local"])
            self.assertEqual("v1.2.9", res["remota"])
            self.assertEqual("Instalar ahora", res["btn_inst"])
            self.assertEqual("Más tarde", res["btn_later"])
            self.assertTrue(res["cerrado_tras_mas_tarde"])
            self.assertTrue(res["pospuesta_en_python"])
            self.assertTrue(res["revisor_auto_nulo"])
            self.assertTrue(res["sigue_cerrado"])
            self.assertEqual(0, res["reinicios"])
            self.assertEqual(0, srv.hits_zip)
        finally:
            srv.close()

    def test_camino_instalar_ahora_sin_git_preserva_datos_vivos_y_dispara_reinicio(self):
        zip_bytes = _crear_zip_release("1.2.9")
        srv = _MockUpdateServer(version_txt="1.2.9", zip_bytes=zip_bytes)
        try:
            with tempfile.TemporaryDirectory() as tmp_app:
                app_dir = Path(tmp_app)
                _sembrar_app_sin_git(app_dir, version="1.2.8")

                codigo = f"""
import json, tempfile
from pathlib import Path
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication
import actualizacion
from ui_html import HtmlAvatarWindow

app = QApplication.instance() or QApplication([])
import urllib.request as _ur
actualizacion.RAIZ = Path({json.dumps(str(app_dir))})
actualizacion._validar_url_actualizacion = lambda u: u
actualizacion._pedir = lambda url, aceptar="application/vnd.github+json", timeout=25: _ur.urlopen(url, timeout=timeout)
actualizacion.reiniciar_estado_sesion()

with tempfile.TemporaryDirectory() as d:
    win = HtmlAvatarWindow(
        d + "/hist.json",
        [("auto", "Auto")],
        history_dir=d + "/ses",
        theme_path=d + "/tema.json",
    )
    eventos_prog = []
    reinicios = []
    cerrar_web_llamado = []

    orig_prog = win.progreso_actualizacion
    def _wrap_prog(pct, est, fase=""):
        eventos_prog.append((pct, est, fase))
        orig_prog(pct, est, fase)
    win.progreso_actualizacion = _wrap_prog

    orig_cerrar = win.cerrar_recursos_web
    def _wrap_cerrar():
        cerrar_web_llamado.append(True)
        orig_cerrar()
    win.cerrar_recursos_web = _wrap_cerrar

    def _fake_restart(pend=None):
        win.cerrar_recursos_web()
        reinicios.append(pend)
    win.reiniciar_app = _fake_restart

    def esperar(ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    for _ in range(30):
        esperar(150)
        if win._web_listo:
            break
    assert win._web_listo

    def leer_js(expr):
        res = []
        loop = QEventLoop()
        win._pagina.runJavaScript(expr, lambda v: (res.append(v), loop.quit()))
        QTimer.singleShot(3000, loop.quit)
        loop.exec()
        return res[0] if res else None

    win.mostrar_aviso_actualizacion("1.2.8", "1.2.9", ["Instalación en un clic"])
    esperar(250)
    # Clic en 'Instalar ahora' y doble clic inmediato (debe quedar bloqueado)
    deshab_raw = leer_js(
        "var b=document.getElementById('updBtnInstall'); b.click(); "
        "var r={{inst:!!b.disabled, later:!!document.getElementById('updBtnLater').disabled}}; "
        "b.click(); JSON.stringify(r)"
    )
    deshab = json.loads(deshab_raw or "{{}}")
    for _ in range(40):
        esperar(200)
        if reinicios:
            break

    # Verificar que al volver a revisar sobre 1.2.9 no pide actualizar de nuevo
    sin_nov = []
    rev_loop = QEventLoop()
    actualizacion.commit_local = lambda _raiz=None: "abc1234567"
    actualizacion._consultar_commit_remoto = lambda _url: ("abc1234567", [])
    r2 = actualizacion.Revisor(raiz=actualizacion.RAIZ)
    r2.sin_novedad.connect(lambda: (sin_nov.append(True), rev_loop.quit()))
    r2.hay_nueva.connect(lambda *_: rev_loop.quit())
    r2.fallo.connect(lambda *_: rev_loop.quit())
    r2.start()
    QTimer.singleShot(5000, rev_loop.quit)
    rev_loop.exec()

    win.close()
    print(json.dumps({{
        "deshab": deshab,
        "fases": [f for _, _, f in eventos_prog],
        "textos": [t for _, t, _ in eventos_prog],
        "reinicios": len(reinicios),
        "cerrar_web": len(cerrar_web_llamado),
        "sin_novedad_post": bool(sin_nov),
    }}, ensure_ascii=False))
"""
                salida = self._correr_qt_aislado(
                    codigo,
                    env_extra={
                        "GEMMA_UPDATE_VERSION_URL": srv.url_version,
                        "GEMMA_UPDATE_ZIP_URL": srv.url_zip,
                    },
                )
                res = json.loads(salida.splitlines()[-1])
                self.assertTrue(res["deshab"]["inst"])
                self.assertTrue(res["deshab"]["later"])
                self.assertIn("descargando", res["fases"])
                self.assertIn("instalando", res["fases"])
                self.assertIn("reiniciando", res["fases"])
                self.assertIn("Descargando actualización...", res["textos"])
                self.assertIn("Instalando...", res["textos"])
                self.assertIn("Reiniciando...", res["textos"])
                self.assertEqual(1, res["reinicios"])
                self.assertGreaterEqual(res["cerrar_web"], 1)
                self.assertEqual(1, srv.hits_zip)
                self.assertTrue(res["sin_novedad_post"])

                # Verificar actualización real y blindaje total de datos del usuario
                self.assertEqual("1.2.9", (app_dir / "VERSION").read_text(encoding="utf-8").strip())
                self.assertTrue((app_dir / "nuevo_modulo.py").is_file())
                manif = json.loads((app_dir / "sistema_manifiesto.json").read_text(encoding="utf-8"))
                self.assertEqual("1.2.9", manif["identidad"]["version"])

                self.assertEqual("ANTHROPIC_API_KEY=secreto_real_123\n", (app_dir / ".env").read_text(encoding="utf-8"))
                self.assertIn("11001310300120260000100", (app_dir / "radicados.json").read_text(encoding="utf-8"))
                self.assertIn('"t1"', (app_dir / "terminos.json").read_text(encoding="utf-8"))
                self.assertIn("usar formato USB", (app_dir / "reglas_permanentes.json").read_text(encoding="utf-8"))
                self.assertIn("Emanuel", (app_dir / "perfil_abogado.json").read_text(encoding="utf-8"))
                self.assertIn("hola", (app_dir / "historial" / "sesion1.json").read_text(encoding="utf-8"))
                self.assertEqual("NO BORRAR", (app_dir / "nota_privada_usuario.txt").read_text(encoding="utf-8"))
        finally:
            srv.close()

    def test_actualizacion_con_repo_git_preserva_datos_y_preferencias(self):
        with tempfile.TemporaryDirectory() as d:
            remoto = Path(d) / "remoto.git"
            trabajo = Path(d) / "trabajo"
            local_app = Path(d) / "local_app"

            def git(cwd, *args):
                r = subprocess.run(
                    ["git", "-C", str(cwd)] + list(args),
                    capture_output=True,
                    text=True,
                    check=True,
                )
                return r.stdout.strip()

            remoto.mkdir()
            git(remoto, "init", "--bare", "-b", "main")
            trabajo.mkdir()
            git(trabajo, "init", "-b", "main")
            git(trabajo, "config", "user.email", "test@example.com")
            git(trabajo, "config", "user.name", "Test")
            (trabajo / "VERSION").write_text("1.2.8\n", encoding="utf-8")
            (trabajo / "avatar.py").write_text("# v1.2.8\n", encoding="utf-8")
            (trabajo / "fuente_audio.json").write_text('{"fuente": "mic"}\n', encoding="utf-8")
            for mod in ("autoconocimiento.py", "persistencia_json.py", "plataforma.py", "subprocess_compat.py"):
                shutil.copy2(ROOT / mod, trabajo / mod)
            git(trabajo, "add", ".")
            git(trabajo, "commit", "-m", "v1.2.8")
            git(trabajo, "remote", "add", "origin", str(remoto))
            git(trabajo, "push", "-u", "origin", "main")

            subprocess.run(["git", "clone", str(remoto), str(local_app)], check=True, capture_output=True)

            # Simular datos privados y preferencia personalizada en el clon local
            (local_app / ".env").write_text("TOKEN=privado\n", encoding="utf-8")
            (local_app / "radicados.json").write_text('{"procesos": [{"radicado": "123"}]}\n', encoding="utf-8")
            (local_app / "terminos.json").write_text('{"terminos": [1]}\n', encoding="utf-8")
            (local_app / "reglas_permanentes.json").write_text('[{"regla": "r1"}]\n', encoding="utf-8")
            (local_app / "perfil_abogado.json").write_text('{"abogado": "Ana"}\n', encoding="utf-8")
            (local_app / "historial").mkdir()
            (local_app / "historial" / "s1.json").write_text('{"ok": true}\n', encoding="utf-8")
            (local_app / "fuente_audio.json").write_text('{"fuente": "ambos"}\n', encoding="utf-8")

            # Publicar 1.2.9 en el remoto
            (trabajo / "VERSION").write_text("1.2.9\n", encoding="utf-8")
            (trabajo / "avatar.py").write_text("# v1.2.9\n", encoding="utf-8")
            (trabajo / "fuente_audio.json").write_text('{"fuente": "sistema"}\n', encoding="utf-8")
            git(trabajo, "add", ".")
            git(trabajo, "commit", "-m", "v1.2.9")
            git(trabajo, "push", "origin", "main")

            res = actualizacion.aplicar_actualizacion_en_sitio(raiz=local_app)
            self.assertTrue(res["ok"], res)
            self.assertEqual("git", res["modo"])
            self.assertEqual("1.2.9", (local_app / "VERSION").read_text(encoding="utf-8").strip())
            self.assertIn("v1.2.9", (local_app / "avatar.py").read_text(encoding="utf-8"))
            self.assertEqual('{"fuente": "ambos"}\n', (local_app / "fuente_audio.json").read_text(encoding="utf-8"))
            self.assertEqual("TOKEN=privado\n", (local_app / ".env").read_text(encoding="utf-8"))
            self.assertIn('"123"', (local_app / "radicados.json").read_text(encoding="utf-8"))
            self.assertIn("Ana", (local_app / "perfil_abogado.json").read_text(encoding="utf-8"))
            self.assertTrue((local_app / "historial" / "s1.json").is_file())
            manif = json.loads((local_app / "sistema_manifiesto.json").read_text(encoding="utf-8"))
            self.assertEqual("1.2.9", manif["identidad"]["version"])

    def test_manejo_seguro_ante_error_red_zip_corrupto_y_conflicto_git(self):
        # 1. Error HTTP 500 + UI muestra error y rehabilita botones sin romper la instalación
        import urllib.request as _ur
        _pedir_local = lambda url, aceptar="application/vnd.github+json", timeout=25: _ur.urlopen(url, timeout=timeout)
        srv_err = _MockUpdateServer(version_txt="1.2.9", fail_zip=True)
        try:
            with tempfile.TemporaryDirectory() as tmp_app:
                app_dir = Path(tmp_app)
                _sembrar_app_sin_git(app_dir, version="1.2.8")
                with mock.patch.object(actualizacion, "_validar_url_actualizacion", side_effect=lambda u: u), \
                     mock.patch.object(actualizacion, "_pedir", side_effect=_pedir_local):
                    res_err = actualizacion.aplicar_actualizacion_en_sitio(raiz=app_dir, url_zip_override=srv_err.url_zip)
                self.assertFalse(res_err["ok"])
                self.assertTrue(res_err["error"])
                self.assertEqual("1.2.8", (app_dir / "VERSION").read_text(encoding="utf-8").strip())
                self.assertIn("secreto_real_123", (app_dir / ".env").read_text(encoding="utf-8"))
        finally:
            srv_err.close()

        # 2. ZIP corrupto cancela sin alterar archivos
        srv_bad = _MockUpdateServer(version_txt="1.2.9", zip_bytes=b"ESTO_NO_ES_UN_ZIP")
        try:
            with tempfile.TemporaryDirectory() as tmp_app:
                app_dir = Path(tmp_app)
                _sembrar_app_sin_git(app_dir, version="1.2.8")
                with mock.patch.object(actualizacion, "_validar_url_actualizacion", side_effect=lambda u: u), \
                     mock.patch.object(actualizacion, "_pedir", side_effect=_pedir_local):
                    res_bad = actualizacion.aplicar_actualizacion_en_sitio(raiz=app_dir, url_zip_override=srv_bad.url_zip)
                self.assertFalse(res_bad["ok"])
                self.assertIn("ZIP", res_bad["error"])
                self.assertEqual("1.2.8", (app_dir / "VERSION").read_text(encoding="utf-8").strip())
        finally:
            srv_bad.close()

        # 3. Conflicto de cambios locales en .git cancela sin destruir el cambio local
        with tempfile.TemporaryDirectory() as d:
            remoto = Path(d) / "remoto.git"
            trabajo = Path(d) / "trabajo"
            local_app = Path(d) / "local_app"

            def git(cwd, *args):
                subprocess.run(["git", "-C", str(cwd)] + list(args), capture_output=True, text=True, check=True)

            remoto.mkdir()
            git(remoto, "init", "--bare", "-b", "main")
            trabajo.mkdir()
            git(trabajo, "init", "-b", "main")
            git(trabajo, "config", "user.email", "t@e.com")
            git(trabajo, "config", "user.name", "T")
            (trabajo / "VERSION").write_text("1.2.8\n", encoding="utf-8")
            (trabajo / "avatar.py").write_text("# base\n", encoding="utf-8")
            git(trabajo, "add", ".")
            git(trabajo, "commit", "-m", "base")
            git(trabajo, "remote", "add", "origin", str(remoto))
            git(trabajo, "push", "-u", "origin", "main")

            subprocess.run(["git", "clone", str(remoto), str(local_app)], check=True, capture_output=True)
            (local_app / "avatar.py").write_text("# edicion_local_sin_commit\n", encoding="utf-8")

            (trabajo / "VERSION").write_text("1.2.9\n", encoding="utf-8")
            (trabajo / "avatar.py").write_text("# remoto_nuevo\n", encoding="utf-8")
            git(trabajo, "add", ".")
            git(trabajo, "commit", "-m", "v1.2.9")
            git(trabajo, "push", "origin", "main")

            res_conf = actualizacion.aplicar_actualizacion_en_sitio(raiz=local_app)
            self.assertFalse(res_conf["ok"])
            self.assertIn("cambios locales", res_conf["error"].lower())
            self.assertEqual("# edicion_local_sin_commit\n", (local_app / "avatar.py").read_text(encoding="utf-8"))
            self.assertEqual("1.2.8", (local_app / "VERSION").read_text(encoding="utf-8").strip())

    def test_trampolin_reinicio_sin_bin_sh_y_reemplazo_pendientes(self):
        with tempfile.TemporaryDirectory() as d:
            raiz = Path(d)
            pend = raiz / ".modulo.py.gemma_pend"
            dest = raiz / "modulo.py"
            dest.write_text("VERSION = 'vieja'\n", encoding="utf-8")
            pend.write_text("VERSION = 'nueva'\n", encoding="utf-8")
            marcador = raiz / "arranque_ok.txt"
            entrada = raiz / "arranque_demo.py"
            entrada.write_text(
                f"from pathlib import Path\n"
                f"txt = Path({json.dumps(str(dest))}).read_text(encoding='utf-8').strip()\n"
                f"Path({json.dumps(str(marcador))}).write_text(txt, encoding='utf-8')\n",
                encoding="utf-8",
            )
            # Proceso padre efímero que sale en 0.2s para validar espera por PID sin /bin/sh
            padre_aux = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.2)"])
            tramp = plataforma.programar_reinicio_app(
                pendientes_reemplazo=[[str(pend), str(dest)]],
                pid_espera=padre_aux.pid,
                raiz=raiz,
                entrada_override=entrada,
            )
            padre_aux.wait(timeout=5)
            tramp.wait(timeout=10)
            for _ in range(30):
                if marcador.is_file():
                    break
                time.sleep(0.1)
            self.assertTrue(marcador.is_file(), "El trampolín no relanzó el script objetivo")
            self.assertEqual("VERSION = 'nueva'", marcador.read_text(encoding="utf-8").strip())
            self.assertFalse(pend.exists())


if __name__ == "__main__":
    unittest.main()
