import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import enrutador_intenciones
import gestion_radicados
import motor


RADICADO_1 = "13001400300920230041100"
RADICADO_2 = "13001400300920230041200"
RADICADO_3 = "13001400300920230041300"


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


class EstabilidadOficialTests(unittest.TestCase):
    def ejecutar_aislado(self, codigo):
        with tempfile.TemporaryDirectory() as directorio:
            entorno = _aislar_qt(os.environ.copy(), directorio)
            proceso = subprocess.run(
                [sys.executable, "-c", codigo],
                cwd=ROOT,
                env=entorno,
                capture_output=True,
                text=True,
                timeout=60,
            )
        self.assertEqual(
            0,
            proceso.returncode,
            f"stdout:\n{proceso.stdout}\nstderr:\n{proceso.stderr}",
        )

    def test_importaciones_de_arranque_sin_error(self):
        self.ejecutar_aislado(
            "import avatar, enrutador_intenciones, motor, ui_html; "
            "import ui_editorial.ventana, ui_editorial.command_deck; "
            "assert avatar.app is None and avatar.view is None"
        )

    def test_json_oficial_tiene_estructura_y_registros_validos(self):
        data = json.loads((ROOT / "radicados.json").read_text(encoding="utf-8"))
        self.assertIsInstance(data, dict)
        self.assertIsInstance(data.get("fecha_inicio_global"), str)
        self.assertTrue(data["fecha_inicio_global"].strip())
        self.assertIsInstance(data.get("procesos"), list)

        radicados = set()
        verbos_comando = re.compile(
            r"^(?:agrega|agregar|registra|registrar|guarda|guardar|actualiza|"
            r"actualizar|cambia|cambiar|modifica|modificar|pon|poner|pausa|"
            r"pausar|reactiva|reactivar|vigila|vigilar|elimina|eliminar|"
            r"borra|borrar)\b",
            re.I,
        )
        for proceso in data["procesos"]:
            self.assertIsInstance(proceso, dict)
            radicado = re.sub(r"\D", "", str(proceso.get("radicado", "")))
            self.assertEqual(23, len(radicado))
            self.assertNotIn(radicado, radicados)
            radicados.add(radicado)
            nombre = proceso.get("nombre")
            self.assertIsInstance(nombre, str)
            self.assertTrue(nombre.strip())
            self.assertIsNone(verbos_comando.search(nombre.strip()))
            despacho = proceso.get("despacho")
            self.assertIsInstance(despacho, str)
            self.assertTrue(despacho.strip())
            for campo in ("novedades", "historial_portal"):
                if campo in proceso:
                    self.assertIsInstance(proceso[campo], list)
            if "activo" in proceso:
                self.assertIsInstance(proceso["activo"], bool)
            alias = proceso.get("alias")
            if alias is not None:
                self.assertIsInstance(alias, str)
                self.assertIsNone(verbos_comando.search(alias.strip()))

    def test_niveles_de_razonamiento_en_motores_y_comando_local(self):
        self.ejecutar_aislado(
            r'''
import os, tempfile
from unittest import mock
from PySide6.QtWidgets import QApplication
import avatar
import motor
from ui_editorial.ventana import EditorialAvatarWindow

app = QApplication.instance() or QApplication([])
with tempfile.TemporaryDirectory() as d:
    motor.ARCHIVO_RAZONAMIENTO = os.path.join(d, "razonamiento_motores.json")
    engines = [(mode, motor.ETIQUETAS[mode]) for mode in motor.MODOS]
    window = EditorialAvatarWindow(
        os.path.join(d, "historial.json"),
        engines,
        callbacks={"reasoning_effort": avatar._ui_razonamiento},
        history_dir=os.path.join(d, "sesiones"),
        theme_path=os.path.join(d, "tema.json"),
    )
    enviados = []
    window.submit_requested.connect(lambda *args: enviados.append(args))
    with mock.patch("ui_editorial.ventana.QMessageBox.information"):
        for mode, _label in engines:
            window.set_engine(mode)
            for level in ("low", "medium", "high"):
                window._submit_text("/razonamiento " + level)
                assert motor.obtener_razonamiento(mode) == level
        anterior = window.current_engine_mode()
        window._submit_text("/motor")
        assert window.current_engine_mode() != anterior
    assert enviados == []
    window.close()
'''
        )

    def test_seis_comandos_locales_y_busqueda_por_nombre(self):
        self.ejecutar_aislado(
            f'''
import contextlib, json, os, tempfile
from unittest import mock
import gestion_radicados

with tempfile.TemporaryDirectory() as d:
    ruta = os.path.join(d, "radicados.json")
    gestion_radicados.RUTA_JSON = ruta
    inicial = {{
        "fecha_inicio_global": "2026-01-01",
        "procesos": [{{
            "nombre": "ANA MARIA CLIENTE",
            "alias": "ANA CLIENTE",
            "radicado": "{RADICADO_1}",
            "despacho": "JUZGADO CIVIL MUNICIPAL",
            "activo": False,
            "anio": 2023,
            "desde": "2026-01-01",
            "ultima_revision": "",
            "agregado_en": "2026-01-01 10:00",
            "novedades": [],
            "historial_portal": [],
        }}],
    }}
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(inicial, f)
    import avatar
    avatar.parar_voz = lambda: None
    def ejecutar(texto):
        fn = getattr(avatar, "_trabajar_impl", avatar.trabajar)
        res = fn(texto, _ui_origen=True)
        return res[0] if isinstance(res, tuple) else res
    ctx_ui = mock.patch.object(gestion_radicados, "_en_hilo_ui", return_value=False) if hasattr(gestion_radicados, "_en_hilo_ui") else contextlib.nullcontext()
    with mock.patch.object(avatar.motor, "ejecutar", side_effect=AssertionError("motor CLI")), ctx_ui:
        assert avatar.enrutador_intenciones.clasificar_intencion(
            "agrega el radicado {RADICADO_1} con alias CLIENTE NUEVO"
        ) == "gestion_radicados"
        respuesta = ejecutar("agrega el radicado {RADICADO_1} con alias CLIENTE NUEVO")
        assert "CLIENTE NUEVO" in respuesta, respuesta
        assert ejecutar("vigila el proceso {RADICADO_1}")
        activo = gestion_radicados.cargar_db()["procesos"][0]["activo"]
        assert activo is True
        listado = ejecutar("muestra mis radicados")
        assert "{RADICADO_1}" in listado and "JUZGADO CIVIL MUNICIPAL" in listado

        assert "ALIAS UNO" in ejecutar("cambia el alias del radicado {RADICADO_1} a ALIAS UNO")
        assert "pausado" in ejecutar("pausa el radicado {RADICADO_1}").casefold()
        assert "reactivado" in ejecutar("reactiva el radicado ALIAS UNO").casefold()
        assert "pausado" in ejecutar("pausa el radicado CLIENTE NUEVO").casefold()
        assert "reactivado" in ejecutar("reactiva el radicado {RADICADO_1}").casefold()
        assert "ALIAS DOS" in ejecutar("cambia el alias del radicado ALIAS UNO a ALIAS DOS")
        assert "eliminé" in ejecutar("elimina el radicado ALIAS DOS").casefold()

        assert ejecutar("agrega el radicado {RADICADO_2} con alias CASO DOS")
        assert "eliminé" in ejecutar("elimina el radicado {RADICADO_2}").casefold()
        db = gestion_radicados.cargar_db()
        assert all(p["radicado"] not in ("{RADICADO_1}", "{RADICADO_2}") for p in db["procesos"])

        assert avatar.enrutador_intenciones.clasificar_intencion(
            "agrega el radicado {RADICADO_3} con alias CASO TRES"
        ) == "gestion_radicados"
        assert ejecutar("agrega el radicado {RADICADO_3} con alias CASO TRES")
    db = gestion_radicados.cargar_db()
    creado = next(p for p in db["procesos"] if p["radicado"] == "{RADICADO_3}")
    assert creado["activo"] is True
    assert creado["nombre"] == "CASO TRES"
'''
        )

    def test_modulos_locales_no_llegan_al_motor(self):
        self.ejecutar_aislado(
            f'''
import contextlib, json, os, tempfile
from unittest import mock
import gestion_radicados

with tempfile.TemporaryDirectory() as d:
    ruta = os.path.join(d, "radicados.json")
    gestion_radicados.RUTA_JSON = ruta
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump({{
            "fecha_inicio_global": "2026-01-01",
            "procesos": [{{
                "nombre": "JORGE LUIS QUINTANA IZQUIERDO",
                "alias": "JORGE QUINTANA",
                "radicado": "{RADICADO_1}",
                "despacho": "JUZGADO CIVIL MUNICIPAL",
                "activo": True,
            }}],
        }}, f)
    import avatar
    import enrutador_intenciones as router
    avatar.parar_voz = lambda: None
    def ejecutar(texto):
        fn = getattr(avatar, "_trabajar_impl", avatar.trabajar)
        res = fn(texto, _ui_origen=True)
        return res[0] if isinstance(res, tuple) else res

    for frase, modulo, atributo in (
        ("Genera acta de conciliación entre Ana Pérez y Luis Díaz", "conciliacion", "conciliacion"),
        ("Revisa el vencimiento de términos procesales", "terminos_rama", "terminos_rama"),
        ("Redacta un memorial de impulso procesal", "generar_memorial", "generar_memorial"),
        ("Consulta el estado de los procesos en rama judicial", "vigilancia_rama", "vigilancia_rama"),
        ("Mis reglas", "reglas_permanentes", "reglas_permanentes"),
    ):
        assert router.clasificar_intencion(frase) == modulo, (frase, router.clasificar_intencion(frase))
        objeto = getattr(avatar, atributo)
        with mock.patch.object(avatar.motor, "ejecutar", side_effect=AssertionError("motor CLI")), \
             mock.patch.object(objeto, "interceptar_chat", return_value="local"):
            assert ejecutar(frase) == "local"
'''
        )

    def test_clasificacion_de_intenciones_y_prioridades(self):
        self.assertEqual(
            "reglas_permanentes",
            enrutador_intenciones.clasificar_intencion("Regla permanente: responde breve"),
        )
        self.assertEqual(
            "modo_interrogatorio",
            enrutador_intenciones.clasificar_intencion("/grill-me demanda ejecutiva"),
        )
        self.assertEqual(
            "generar_memorial",
            enrutador_intenciones.clasificar_intencion("Redacta un memorial de impulso procesal"),
        )
        self.assertEqual(
            "terminos_rama",
            enrutador_intenciones.clasificar_intencion("Calcula 5 días hábiles desde ayer"),
        )
        self.assertEqual(
            "vigilancia_rama",
            enrutador_intenciones.clasificar_intencion("Verifica publicaciones procesales"),
        )
        self.assertIsNone(
            enrutador_intenciones.clasificar_intencion("¿Qué es un recurso de reposición?")
        )

    def test_adjuntos_locales_txt_md_py_docx_y_pdf(self):
        self.ejecutar_aislado(
            r'''
import os, tempfile
from PySide6.QtGui import QPdfWriter, QTextDocument
from PySide6.QtWidgets import QApplication
from docx import Document
import adjuntos

app = QApplication.instance() or QApplication([])
with tempfile.TemporaryDirectory() as d:
    rutas = []
    txt = os.path.join(d, "largo.txt")
    with open(txt, "w", encoding="utf-8") as f:
        f.write("TXT_MARKER contenido de prueba")
    rutas.append(txt)

    md = os.path.join(d, "nota.md")
    with open(md, "w", encoding="utf-8") as f:
        f.write("# MD_MARKER\nTexto de prueba.")
    rutas.append(md)

    py = os.path.join(d, "codigo.py")
    with open(py, "w", encoding="utf-8") as f:
        f.write("CODE_MARKER = True\n")
    rutas.append(py)

    docx = os.path.join(d, "texto.docx")
    documento = Document()
    documento.add_paragraph("DOCX_MARKER")
    documento.save(docx)
    rutas.append(docx)

    pdf = os.path.join(d, "texto.pdf")
    escritor = QPdfWriter(pdf)
    documento_pdf = QTextDocument()
    documento_pdf.setPlainText(
        "PDF_MARKER texto local de prueba suficientemente largo para extraer."
    )
    documento_pdf.print_(escritor)
    del escritor
    rutas.append(pdf)

    texto_prep, args_f = adjuntos.preparar("Analiza los adjuntos", rutas)
    for marcador in ("TXT_MARKER", "MD_MARKER", "CODE_MARKER", "DOCX_MARKER"):
        assert marcador in texto_prep, marcador
    assert ("PDF_MARKER" in texto_prep) or (pdf in args_f)

    partes = adjuntos.construir_partes("Analiza los adjuntos", rutas)
    assert partes and partes[0]["type"] == "text"
    for marcador in ("TXT_MARKER", "MD_MARKER", "CODE_MARKER", "DOCX_MARKER"):
        assert marcador in partes[0]["text"], marcador
'''
        )

    def test_politica_documental_usb_en_documentos(self):
        self.ejecutar_aislado(
            r'''
import subprocess
import documentos

assert documentos.pide_documento("Analiza este párrafo") is False
assert documentos.pide_documento("Redacta el memorial en Word") is True
assert "POLÍTICA DOCUMENTAL USB" in documentos.instruccion("Redacta un memorial en DOCX")
assert documentos.instruccion("Hola, cómo vas") == ""
r = subprocess.CompletedProcess(args=["m"], returncode=0, stdout="ok", stderr="")
assert documentos.procesar("Hola", r, "/tmp") is r
'''
        )

    def test_respuesta_del_motor_se_entrega_desde_avatar(self):
        self.ejecutar_aislado(
            r'''
import subprocess
from unittest import mock
import avatar

with mock.patch.object(avatar, "parar_voz"), \
     mock.patch.object(avatar.mira, "preparar", return_value=("", [], None)), \
     mock.patch.object(avatar.mira, "borrar"), \
     mock.patch.object(avatar, "_interceptar_temporizador_antes_de_grill", return_value=None), \
     mock.patch.object(avatar.aprendizaje_autonomo, "ejecutar_pipeline", return_value=None), \
     mock.patch.object(avatar.aprendizaje_autonomo, "contexto_integral", return_value=""), \
     mock.patch.object(avatar.aprendizaje_autonomo, "registrar_interaccion"), \
     mock.patch.object(avatar.especialidad, "prefijo", return_value="prefijo"), \
     mock.patch.object(avatar.hud_prompt, "contexto_rama", return_value=""), \
     mock.patch.object(avatar.hud_prompt, "leer_prompt", return_value=""), \
     mock.patch.object(avatar.memoria, "como_texto", return_value=""), \
     mock.patch.object(avatar.memoria, "agregar"), \
     mock.patch.object(avatar.memoria_agente, "como_texto", return_value=""), \
     mock.patch.object(avatar.auditor_memorial, "contexto_auditoria", return_value=""), \
     mock.patch.object(avatar.reglas_permanentes, "como_texto", return_value=""), \
     mock.patch.object(avatar.ajedrez, "contexto", return_value=""), \
     mock.patch.object(avatar.documentos, "instruccion", return_value=""), \
     mock.patch.object(avatar.documentos, "procesar", side_effect=lambda _t, r, _c: r), \
     mock.patch.object(avatar.motor, "ejecutar", return_value=subprocess.CompletedProcess(
         args=["motor"], returncode=0, stdout="Respuesta del motor", stderr=""
     )), \
     mock.patch.object(avatar.voz, "activa", return_value=False):
    fn = getattr(avatar, "_trabajar_impl", avatar.trabajar)
    res = fn("Explica brevemente el artículo 82 del CGP", _ui_origen=True)
    pantalla = res[0] if isinstance(res, tuple) else res
assert pantalla == "Respuesta del motor", pantalla
'''
        )

    def test_fallos_de_motor_hacen_cascada_y_retornan_aviso_limpio(self):
        self.ejecutar_aislado(
            r'''
import subprocess
from unittest import mock
import motor

intentos = []
def fallo_codex(*args, **kwargs):
    intentos.append("codex")
    return subprocess.CompletedProcess(args=["codex"], returncode=7, stdout="", stderr="fallo codex")

def fallo_opencode(*args, **kwargs):
    intentos.append("opencode")
    return subprocess.CompletedProcess(args=["opencode"], returncode=7, stdout="", stderr="fallo opencode")

with mock.patch.object(motor, "_con_codex", side_effect=fallo_codex), \
     mock.patch.object(motor, "_con_opencode", side_effect=fallo_opencode), \
     mock.patch.object(motor.telemetria_motores, "marcar_procesando"), \
     mock.patch.object(motor.telemetria_motores, "registrar_resultado"):
    respuesta = motor.ejecutar("Solicitud de prueba", modo_forzado="codex")

assert respuesta.returncode != 0
assert intentos == ["codex", "opencode"], intentos
assert "No pude obtener una respuesta" in respuesta.stdout
'''
        )


if __name__ == "__main__":
    unittest.main()
