import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import enrutador_intenciones
import gestion_radicados
import motor


ROOT = Path(__file__).resolve().parents[1]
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
            "import avatar, enrutador_intenciones, motor; "
            "import ui_editorial.ventana, ui_editorial.command_deck"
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

    def test_niveles_de_razonamiento_en_siete_motores_y_comando_local(self):
        self.ejecutar_aislado(
            r'''
import os, tempfile
from unittest import mock
import avatar
import motor
from ui_editorial.ventana import EditorialAvatarWindow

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
import json, os, tempfile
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
        return avatar._trabajar_impl(texto, _ui_origen=True)
    with mock.patch.object(avatar.motor, "ejecutar", side_effect=AssertionError("motor CLI")):
        assert avatar.enrutador_intenciones.clasificar_intencion(
            "agrega el radicado {RADICADO_1} con alias CLIENTE NUEVO"
        ) == "gestion_radicados"
        respuesta = ejecutar("agrega el radicado {RADICADO_1} con alias CLIENTE NUEVO")
        assert "CLIENTE NUEVO" in respuesta
        assert ejecutar("vigila el proceso {RADICADO_1}")
        activo = gestion_radicados.cargar_db()["procesos"][0]["activo"]
        assert activo is True
        listado = ejecutar("muestra mis radicados")
        assert "{RADICADO_1}" in listado and "JUZGADO CIVIL MUNICIPAL" in listado

        assert ejecutar(
            "cambia el alias del radicado {RADICADO_1} a ALIAS UNO"
        ).endswith("ALIAS UNO.")
        assert ejecutar("pausa el radicado {RADICADO_1}").endswith("pausado correctamente.")
        assert ejecutar("reactiva el radicado ALIAS UNO").endswith("reactivado correctamente.")
        assert ejecutar("pausa el radicado CLIENTE NUEVO").endswith("pausado correctamente.")
        assert ejecutar("reactiva el radicado {RADICADO_1}").endswith("reactivado correctamente.")
        assert ejecutar(
            "cambia el alias del radicado ALIAS UNO a ALIAS DOS"
        ).endswith("ALIAS DOS.")
        assert "eliminé" in ejecutar("elimina el radicado ALIAS DOS").casefold()

        assert ejecutar(
            "agrega el radicado {RADICADO_2} con alias CASO DOS"
        )
        assert "eliminé" in ejecutar(
            "elimina el radicado {RADICADO_2}"
        ).casefold()
        db = gestion_radicados.cargar_db()
        assert all(p["radicado"] not in ("{RADICADO_1}", "{RADICADO_2}") for p in db["procesos"])

    assert avatar.enrutador_intenciones.clasificar_intencion(
        "vigila el proceso {RADICADO_3}"
    ) == "gestion_radicados"
    assert ejecutar("vigila el proceso {RADICADO_3}")
    db = gestion_radicados.cargar_db()
    creado = next(p for p in db["procesos"] if p["radicado"] == "{RADICADO_3}")
    assert creado["activo"] is True
    assert creado["nombre"] == "SIN NOMBRE"
'''
        )

    def test_rama_url_y_modulos_locales_no_llegan_al_motor(self):
        self.ejecutar_aislado(
            f'''
import json, os, tempfile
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
    with mock.patch.object(avatar.motor, "modo", return_value="deepseek"), \
         mock.patch.object(avatar.motor, "ARCHIVO_RAZONAMIENTO", os.path.join(d, "razonamiento.json")):
        respuesta = router.interceptar_chat(
            "/razonamiento high",
            {{"comando_interno": avatar._interceptar_comando_interno}},
        )
        assert "high" in respuesta
    with mock.patch.object(avatar.motor, "siguiente", return_value="codex"), \
         mock.patch.object(avatar.motor, "ejecutar", side_effect=AssertionError("motor CLI")):
        respuesta = router.interceptar_chat(
            "/motor",
            {{"comando_interno": avatar._interceptar_comando_interno}},
        )
        assert respuesta == avatar.motor.NOMBRES["codex"]
    phrase_auto = "descarga el último auto de jorge luis quintana izquierdo"
    phrase_estado = "descarga el estado de jorge luis quintana izquierdo del 26 de noviembre del 2026"
    assert router.clasificar_intencion(phrase_auto) == "vigilancia_rama"
    assert router.clasificar_intencion(phrase_estado) == "vigilancia_rama"

    llamadas = []
    with mock.patch.object(avatar.motor, "ejecutar", side_effect=AssertionError("motor CLI")), \
         mock.patch.object(avatar.vigilancia_rama, "descargar_documento_solicitado",
                           side_effect=lambda texto, radicado: llamadas.append((texto, radicado)) or "Rama local"):
        assert avatar._trabajar_impl(phrase_auto, _ui_origen=True) == "Rama local"
        assert avatar._trabajar_impl(phrase_estado, _ui_origen=True) == "Rama local"
    assert [rad for _texto, rad in llamadas] == ["{RADICADO_1}", "{RADICADO_1}"]
    with mock.patch.object(avatar.motor, "ejecutar", side_effect=AssertionError("motor CLI")), \
         mock.patch.object(avatar.vigilancia_rama, "descargar_documento_solicitado", return_value=None):
        assert avatar._trabajar_impl(phrase_auto, _ui_origen=True)

    consulta_estado = "consulta el estado de jorge quintana"
    consulta_recibida = []
    with mock.patch.object(avatar.motor, "ejecutar", side_effect=AssertionError("motor CLI")), \
         mock.patch.object(avatar.vigilancia_rama, "interceptar_chat",
                           side_effect=lambda texto: consulta_recibida.append(texto) or "Consulta local"):
        assert avatar._trabajar_impl(consulta_estado, _ui_origen=True) == "Consulta local"
        assert router.clasificar_intencion(
            "mira el auto admisorio de jorge quintana"
        ) == "vigilancia_rama"
        assert avatar._trabajar_impl(
            "mira el auto admisorio de jorge quintana",
            _ui_origen=True,
        ) == "Consulta local"
    assert "{RADICADO_1}" in consulta_recibida[0]
    assert "{RADICADO_1}" in consulta_recibida[1]

    url = "descarga este documento https://example.org/documento.pdf"
    with mock.patch.object(avatar.motor, "ejecutar", side_effect=AssertionError("motor CLI")), \
         mock.patch.object(avatar, "_descargar_documento_local", return_value="URL local") as descarga:
        assert router.clasificar_intencion(url) == "descarga_documentos"
        assert avatar._trabajar_impl(url, _ui_origen=True) == "URL local"
        descarga.assert_called_once_with(url)

    for frase, modulo, atributo in (
        ("Genera acta de conciliación entre Ana Pérez y Luis Díaz", "conciliacion", "conciliacion"),
        ("Revisa los vencimientos del proceso", "terminos_rama", "terminos_rama"),
        ("Redacta un memorial de impulso procesal", "generar_memorial", "generar_memorial"),
        ("Audita el memorial adjunto", "auditor_memorial", "auditor_memorial"),
    ):
        assert router.clasificar_intencion(frase) == modulo, frase
        objeto = getattr(avatar, atributo)
        with mock.patch.object(avatar.motor, "ejecutar", side_effect=AssertionError("motor CLI")), \
             mock.patch.object(objeto, "interceptar_chat", return_value="local"):
            assert avatar._trabajar_impl(frase, _ui_origen=True) == "local"
'''
        )

    def test_clasificacion_de_comandos_internos_y_prioridades(self):
        with tempfile.TemporaryDirectory() as directorio:
            ruta = Path(directorio) / "radicados.json"
            original = gestion_radicados.RUTA_JSON
            gestion_radicados.RUTA_JSON = str(ruta)
            try:
                ruta.write_text(
                    json.dumps(
                        {
                            "fecha_inicio_global": "2026-01-01",
                            "procesos": [
                                {
                                    "nombre": "JORGE LUIS QUINTANA IZQUIERDO",
                                    "alias": "JORGE QUINTANA",
                                    "radicado": RADICADO_1,
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                self.assertEqual(
                    "comando_interno",
                    enrutador_intenciones.clasificar_intencion("/razonamiento high"),
                )
                self.assertEqual(
                    "comando_interno",
                    enrutador_intenciones.clasificar_intencion("/motor"),
                )
                self.assertEqual(
                    "vigilancia_rama",
                    enrutador_intenciones.clasificar_intencion(
                        "descarga el estado de jorge luis quintana izquierdo del 26 de noviembre del 2026"
                    ),
                )
                self.assertEqual(
                    "terminos_rama",
                    enrutador_intenciones.clasificar_intencion(
                        "Revisa los vencimientos del proceso"
                    ),
                )
                self.assertEqual(
                    "descarga_documentos",
                    enrutador_intenciones.clasificar_intencion(
                        "descarga este documento https://example.org/doc.pdf"
                    ),
                )
            finally:
                gestion_radicados.RUTA_JSON = original

    def test_adjuntos_locales_y_stdin_en_los_siete_motores(self):
        self.ejecutar_aislado(
            r'''
import json, os, subprocess, tempfile
from unittest import mock
import avatar
import adjuntos
import motor
from docx import Document
from openpyxl import Workbook
from PySide6.QtGui import QPdfWriter, QTextDocument

with tempfile.TemporaryDirectory() as d:
    rutas = []
    txt = os.path.join(d, "largo.txt")
    with open(txt, "w", encoding="utf-8") as f:
        f.write("TXT_MARKER " + "contenido " * 4000)
    rutas.append(txt)

    md = os.path.join(d, "nota.md")
    with open(md, "w", encoding="utf-8") as f:
        f.write("# MD_MARKER\nTexto de prueba.")
    rutas.append(md)

    py = os.path.join(d, "codigo.py")
    with open(py, "w", encoding="utf-8") as f:
        f.write("CODE_MARKER = True\n")
    rutas.append(py)

    xlsx = os.path.join(d, "datos.xlsx")
    libro = Workbook()
    libro.active["A1"] = "XLSX_MARKER"
    libro.active["A2"] = "dato de prueba"
    libro.save(xlsx)
    rutas.append(xlsx)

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

    contexto, rutas_restantes = adjuntos.preparar_contexto(
        "Analiza los adjuntos", rutas, nivel="medium"
    )
    for marcador in (
        "TXT_MARKER", "MD_MARKER", "CODE_MARKER",
        "XLSX_MARKER", "DOCX_MARKER", "PDF_MARKER",
    ):
        assert marcador in contexto, marcador
    assert rutas_restantes == []
    assert len(contexto) < len("Analiza los adjuntos") + 17000
    limites = []
    for nivel in ("low", "medium", "high"):
        limitado, _ = adjuntos.preparar_contexto(
            "Consulta", [txt], nivel=nivel
        )
        limites.append(len(limitado))
        assert len(limitado) <= len("Consulta") + adjuntos.LIMITES_CONTEXTO[nivel] + 2
    assert limites[0] < limites[1] < limites[2]

    llamadas = []
    ejecutar_real = subprocess.run
    def ejecutar_simulado(comando, **kwargs):
        if os.path.basename(str(comando[0])) == "pdftotext":
            return ejecutar_real(comando, **kwargs)
        llamadas.append((list(comando), kwargs))
        binario = os.path.basename(str(comando[0]))
        if binario == "agy":
            salida = json.dumps({
                "event": "result",
                "result": {"status": "SUCCESS", "response": "Respuesta simulada"},
            })
        elif binario == "opencode":
            salida = json.dumps({
                "type": "text",
                "part": {"text": "Respuesta simulada"},
            })
        else:
            salida = "Respuesta simulada"
        return subprocess.CompletedProcess(
            args=comando, returncode=0, stdout=salida, stderr=""
        )

    with tempfile.TemporaryDirectory() as salida:
        motor.RUTA_DEBUG = os.path.join(salida, "motor_debug.log")
        with mock.patch.object(motor, "_verificar_cli"), \
             mock.patch.object(motor, "_pausado", return_value=False), \
             mock.patch.object(motor, "instruccion_razonamiento",
                               return_value="[RAZONAMIENTO_MEDIUM]\n"), \
             mock.patch.object(motor.subprocess, "run", side_effect=ejecutar_simulado), \
             mock.patch.object(motor.telemetria_motores, "marcar_procesando"), \
             mock.patch.object(motor.telemetria_motores, "registrar_resultado"), \
             mock.patch.object(motor.telemetria_motores, "registrar_consumo"):
            respuestas = []
            for modo in motor.MODOS:
                respuesta = motor.ejecutar(
                    "Analiza los adjuntos y entrega la respuesta en MD",
                    rutas,
                    modo_forzado=modo,
                )
                assert respuesta.returncode == 0, (modo, respuesta.stderr, respuesta.stdout)
                assert "Respuesta simulada" in respuesta.stdout
                respuestas.append(respuesta.stdout)
            for respuesta in respuestas:
                pantalla = avatar._entregar_respuesta_en_documento(
                    "Entrega la respuesta en MD", respuesta, salida
                )
                assert "Resumen:" in pantalla and "Archivo creado:" in pantalla
                assert os.path.isfile(
                    pantalla.split("Archivo creado: ", 1)[1]
                )
        assert len(llamadas) == len(motor.MODOS)
        for comando, opciones in llamadas:
            prompt = opciones.get("input", "")
            assert "TXT_MARKER" in prompt
            assert "MD_MARKER" in prompt
            assert "CODE_MARKER" in prompt
            assert "XLSX_MARKER" in prompt
            assert "DOCX_MARKER" in prompt
            assert "PDF_MARKER" in prompt
            assert "[RAZONAMIENTO_MEDIUM]" in prompt
            assert all(marcador not in " ".join(map(str, comando)) for marcador in (
                "TXT_MARKER", "MD_MARKER", "CODE_MARKER",
                "XLSX_MARKER", "DOCX_MARKER", "PDF_MARKER",
            ))
            assert max((len(str(argumento)) for argumento in comando), default=0) < 1000
            binario = os.path.basename(str(comando[0]))
            if binario == "agy":
                evento = json.loads(prompt)
                assert evento["event"] == "user"
                assert evento["message"]["content"].startswith(
                    "[RAZONAMIENTO_MEDIUM]"
                )
            elif binario == "copilot":
                assert "--prompt" not in comando
'''
        )

    def test_entrega_local_docx_pdf_txt_y_md(self):
        self.ejecutar_aislado(
            r'''
import os, tempfile
import avatar
from docx import Document
from pypdf import PdfReader

respuesta = "Respuesta de prueba\nContenido local en español."
solicitudes = {
    "docx": "Dame la respuesta en un documento",
    "pdf": "Entrega la respuesta en PDF",
    "txt": "Guarda el análisis en TXT",
    "md": "Entrega la respuesta en Markdown",
}
with tempfile.TemporaryDirectory() as d:
    for formato, solicitud in solicitudes.items():
        pantalla = avatar._entregar_respuesta_en_documento(
            solicitud, respuesta, d
        )
        assert "Resumen:" in pantalla
        assert "Archivo creado:" in pantalla
        ruta = pantalla.split("Archivo creado: ", 1)[1]
        assert os.path.isfile(ruta)
        assert ruta.startswith(os.path.join(d, "Respuestas"))
        assert ruta.endswith("." + formato)
        if formato in ("txt", "md"):
            with open(ruta, encoding="utf-8") as archivo:
                contenido = archivo.read()
        elif formato == "docx":
            contenido = "\n".join(p.text for p in Document(ruta).paragraphs)
        else:
            contenido = "\n".join(p.extract_text() or "" for p in PdfReader(ruta).pages)
        assert "Respuesta de prueba" in contenido

assert avatar._formato_documento_solicitado(
    "Analiza el archivo .pdf adjunto"
) is None
assert avatar._formato_documento_solicitado(
    "Entrega el análisis en un documento PDF"
) == "pdf"
'''
        )

    def test_respuesta_del_motor_se_entrega_desde_avatar(self):
        self.ejecutar_aislado(
            r'''
import os, subprocess, tempfile
from unittest import mock
import avatar

with tempfile.TemporaryDirectory() as d:
    avatar.CARPETA_DOCUMENTOS = d
    with mock.patch.object(avatar, "parar_voz"), \
         mock.patch.object(avatar.mira, "preparar", return_value=("", [], None)), \
         mock.patch.object(avatar.mira, "borrar"), \
         mock.patch.object(avatar, "_interceptar_temporizador_antes_de_grill",
                           return_value=None), \
         mock.patch.object(avatar.aprendizaje_autonomo, "ejecutar_pipeline",
                           return_value=None), \
         mock.patch.object(avatar.aprendizaje_autonomo, "contexto_integral",
                           return_value=""), \
         mock.patch.object(avatar.aprendizaje_autonomo, "registrar_interaccion"), \
         mock.patch.object(avatar.especialidad, "prefijo", return_value="prefijo"), \
         mock.patch.object(avatar.hud_prompt, "contexto_rama", return_value=""), \
         mock.patch.object(avatar.hud_prompt, "leer_prompt", return_value=""), \
         mock.patch.object(avatar.memoria, "como_texto", return_value=""), \
         mock.patch.object(avatar.memoria, "agregar"), \
         mock.patch.object(avatar.memoria_agente, "como_texto", return_value=""), \
         mock.patch.object(avatar.auditor_memorial, "contexto_auditoria",
                           return_value=""), \
         mock.patch.object(avatar.reglas_permanentes, "como_texto", return_value=""), \
         mock.patch.object(avatar.ajedrez, "contexto", return_value=""), \
         mock.patch.object(avatar.documentos, "instruccion", return_value=""), \
         mock.patch.object(avatar.documentos, "procesar",
                           side_effect=lambda _texto, respuesta, _carpeta: respuesta), \
         mock.patch.object(avatar.motor, "ejecutar", return_value=subprocess.CompletedProcess(
             args=["motor"], returncode=0, stdout="Respuesta del motor", stderr=""
         )), \
         mock.patch.object(avatar.voz, "activa", return_value=False):
        pantalla = avatar._trabajar_impl(
            "Responde y entrégalo en TXT", _ui_origen=True
        )
    assert "Resumen: Respuesta del motor" in pantalla
    assert "Archivo creado:" in pantalla
    ruta = pantalla.split("Archivo creado: ", 1)[1]
    assert os.path.isfile(ruta)
    assert ruta.endswith(".txt")
'''
        )

    def test_fallos_de_motor_se_registran_y_se_explican(self):
        self.ejecutar_aislado(
            r'''
import json, os, subprocess, tempfile
from unittest import mock
import motor

with tempfile.TemporaryDirectory() as d:
    motor.RUTA_DEBUG = os.path.join(d, "motor_debug.log")
    def fallo(comando, **kwargs):
        return subprocess.CompletedProcess(
            args=comando, returncode=7, stdout="", stderr="fallo simulado del CLI"
        )
    with mock.patch.object(motor, "_verificar_cli"), \
         mock.patch.object(motor, "instruccion_razonamiento", return_value=""), \
         mock.patch.object(motor.subprocess, "run", side_effect=fallo), \
         mock.patch.object(motor.telemetria_motores, "marcar_procesando"), \
         mock.patch.object(motor.telemetria_motores, "registrar_resultado"):
        respuesta = motor.ejecutar(
            "Solicitud de prueba larga", modo_forzado="codex"
        )
    assert respuesta.returncode != 0
    assert "Codex" in respuesta.stdout
    assert "OpenCode" in respuesta.stdout
    assert respuesta.stdout.count("fallo simulado del CLI") == 2
    registros = [
        json.loads(linea)
        for linea in open(motor.RUTA_DEBUG, encoding="utf-8")
        if linea.strip()
    ]
    assert [registro["motor"] for registro in registros] == ["Codex", "OpenCode"]
    assert all(registro["stderr"] == "fallo simulado del CLI" for registro in registros)
    assert all(registro["longitud_prompt"] > 0 for registro in registros)
    assert all(registro["comando"] for registro in registros)
'''
        )


if __name__ == "__main__":
    unittest.main()
