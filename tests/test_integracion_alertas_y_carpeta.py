import json
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import adjuntos_actuaciones
import calendario_judicial
import carpeta_probatoria
import casos
import descargar_rama
import gestion_radicados
import hud_prompt
import terminos_rama
import themis
import vigilancia_rama


class IntegracionAlertasYCarpetaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.rad = "13001311000720250000100"
        self.ruta_rad = os.path.join(self.tmp.name, "radicados.json")
        self.ruta_term = os.path.join(self.tmp.name, "terminos.json")
        self.ruta_xlsx = os.path.join(self.tmp.name, "Control_Terminos_Procesales_USB.xlsx")
        self.ruta_estado = os.path.join(self.tmp.name, "estado_vigilancia.json")
        self.carpeta_casos = os.path.join(self.tmp.name, "Casos")
        self.ruta_meta = os.path.join(self.tmp.name, "casos_meta.json")
        self.ruta_db = os.path.join(self.tmp.name, "cpnu_cache.db")

        # Construir vencimientos futuros reales relativos a hoy para que cualquier flujo con date.today() los vea próximos
        hoy = date.today()
        self.fecha_rojo = calendario_judicial.sumar_dias_habiles(hoy, 1).isoformat()
        self.fecha_amarillo = calendario_judicial.sumar_dias_habiles(hoy, 4).isoformat()

        with open(self.ruta_rad, "w", encoding="utf-8") as f:
            json.dump({
                "procesos": [{
                    "nombre": "LOPEZ VS RODRIGUEZ",
                    "radicado": self.rad,
                    "despacho": "JUZGADO 07 DE FAMILIA CARTAGENA",
                    "activo": True,
                    "estado_consulta": "ok_con_resultados",
                    "ultima_revision": hoy.isoformat(),
                    "historial_portal": [{
                        "fecha_iso": hoy.isoformat(),
                        "titulo": "Auto corre traslado excepciones",
                        "descripcion": "Se concede traslado de 3 días hábiles",
                    }],
                }]
            }, f, ensure_ascii=False)

        with open(self.ruta_term, "w", encoding="utf-8") as f:
            json.dump({
                "terminos": [
                    {
                        "id": "t_rojo_1",
                        "proceso": "LOPEZ VS RODRIGUEZ",
                        "radicado": self.rad,
                        "despacho": "JUZGADO 07 DE FAMILIA CARTAGENA",
                        "fecha_notificacion": hoy.isoformat(),
                        "inicio_computo": self.fecha_rojo,
                        "dias_habiles": 1,
                        "fecha_vencimiento": self.fecha_rojo,
                        "concepto": "Subsanar demanda",
                        "estado": "activo",
                        "incluir_vacancia": True,
                    },
                    {
                        "id": "t_amar_1",
                        "proceso": "LOPEZ VS RODRIGUEZ",
                        "radicado": self.rad,
                        "despacho": "JUZGADO 07 DE FAMILIA CARTAGENA",
                        "fecha_notificacion": hoy.isoformat(),
                        "inicio_computo": self.fecha_rojo,
                        "dias_habiles": 4,
                        "fecha_vencimiento": self.fecha_amarillo,
                        "concepto": "Traslado de excepciones",
                        "estado": "activo",
                        "incluir_vacancia": True,
                    },
                ]
            }, f, ensure_ascii=False)

        for patcher in (
            mock.patch.object(terminos_rama, "RUTA_JSON", self.ruta_rad),
            mock.patch.object(terminos_rama, "RUTA_TERMINOS", self.ruta_term),
            mock.patch.object(terminos_rama, "CARPETA_SALIDA", self.tmp.name),
            mock.patch.object(terminos_rama, "RUTA_XLSX", self.ruta_xlsx),
            mock.patch.object(vigilancia_rama, "RUTA_JSON", self.ruta_rad),
            mock.patch.object(vigilancia_rama, "RUTA_ESTADO", self.ruta_estado),
            mock.patch.object(vigilancia_rama, "CARPETA_INFORMES", self.tmp.name),
            mock.patch.object(gestion_radicados, "RUTA_JSON", self.ruta_rad),
            mock.patch.object(casos, "RAIZ", self.tmp.name),
            mock.patch.object(casos, "CARPETA_CASOS", self.carpeta_casos),
            mock.patch.object(casos, "RUTA_META", self.ruta_meta),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_alertas_y_carpeta_en_terminos_y_vigilancia(self):
        carpeta_probatoria.registrar_documento(
            self.rad,
            b"Auto de traslado prueba",
            nombre="Auto_Traslado.pdf",
            actuacion_id="ACT-1",
            raiz_casos=self.carpeta_casos,
        )

        estado = terminos_rama.estado_alerta_y_carpeta_proceso(self.rad, raiz_casos=self.carpeta_casos)
        self.assertEqual(estado["semaforo"]["nivel"], "rojo")
        self.assertEqual(len(estado["alertas_terminos"]), 2)
        self.assertEqual(estado["carpeta_probatoria"]["total_documentos"], 1)
        self.assertTrue(estado["carpeta_probatoria"]["ruta"].startswith(self.carpeta_casos))

        with mock.patch.dict(os.environ, {"AVATAR_SIN_GUI": "1"}):
            resp_chat = terminos_rama.interceptar_chat("cómo van mis términos procesales")
        self.assertIsNotNone(resp_chat)
        self.assertIn("[ROJO]", resp_chat)
        self.assertIn("Carpeta probatoria:", resp_chat)
        self.assertIn(self.rad, resp_chat)

        ruta_pub, total_pub, _nov, meta = vigilancia_rama.exportar_excel_publicaciones([], retornar_meta=True)
        self.assertEqual(total_pub, 1)
        self.assertEqual(len(meta["alertas_proximas"]), 1)
        self.assertEqual(meta["alertas_proximas"][0]["carpeta_probatoria"]["total_documentos"], 1)

        msg_vig = vigilancia_rama._formatear_respuesta_chat(ruta_pub, total_pub, 0, meta, 0.3)
        self.assertIn("Alertas de términos próximos y carpeta probatoria", msg_vig)
        self.assertIn("Carpeta probatoria (1 doc(s))", msg_vig)

    def test_descarga_y_adjuntos_indexan_carpeta_sin_duplicar(self):
        pdf_auto = os.path.join(self.tmp.name, "Auto_01_Descargado.pdf")
        with open(pdf_auto, "wb") as f:
            f.write(b"%PDF-1.4\nProvidencia descargada de prueba")

        info1 = descargar_rama.registrar_descarga_probatoria(
            self.rad,
            pdf_auto,
            nombre_doc="Auto_01_Descargado.pdf",
            fecha_publicacion="2026-08-06",
            descripcion="Auto admisorio",
            raiz_casos=self.carpeta_casos,
        )
        self.assertFalse(info1["registro_probatorio"]["duplicado"])
        self.assertEqual(info1["carpeta_probatoria"]["por_categoria"]["autos"], 1)
        self.assertEqual(len(info1["alertas_terminos"]), 2)

        # Repetir misma descarga no duplica archivo físico
        info2 = descargar_rama.registrar_descarga_probatoria(
            self.rad,
            pdf_auto,
            nombre_doc="Auto_01_Copia.pdf",
            fecha_publicacion="2026-08-06",
            raiz_casos=self.carpeta_casos,
        )
        self.assertTrue(info2["registro_probatorio"]["duplicado"])
        self.assertEqual(info2["carpeta_probatoria"]["total_documentos"], 1)

        # Adjuntos de actuación con indexación a carpeta probatoria
        adj_bytes = b"Anexo probatorio adjunto a la actuacion judicial"
        res_adj = adjuntos_actuaciones.procesar_adjuntos_actuacion(
            self.rad,
            "ACT-900",
            [{"nombre": "Anexo_Contrato.txt", "url": "https://rama.local/anexo.txt"}],
            fetcher_bytes=lambda _u: adj_bytes,
            ruta_db=self.ruta_db,
            indexar_carpeta_probatoria=True,
            raiz_casos=self.carpeta_casos,
            fecha_actuacion="2026-08-06",
        )
        self.assertEqual(len(res_adj), 1)
        self.assertTrue(res_adj[0]["ok"])
        self.assertIn("registro_probatorio", res_adj[0])
        self.assertTrue(os.path.isfile(res_adj[0]["ruta_local"]))
        self.assertIn(self.carpeta_casos, res_adj[0]["carpeta_probatoria"])

    def test_contexto_themis_hud_y_vistas_ui(self):
        carpeta_probatoria.registrar_documento(
            self.rad,
            b"Prueba documental 1",
            nombre="Prueba_Factura.pdf",
            raiz_casos=self.carpeta_casos,
        )

        ctx_th = themis.contexto_expediente(f"Cómo va el radicado {self.rad}?", base_app=self.tmp.name)
        self.assertIn("[ROJO]", ctx_th)
        self.assertIn("Carpeta probatoria:", ctx_th)
        self.assertIn(self.carpeta_casos, ctx_th)

        fake_file = os.path.join(self.tmp.name, "hud_fake.py")
        with mock.patch.object(hud_prompt, "__file__", fake_file), \
             mock.patch.object(hud_prompt, "_bloque_excels_rama", return_value=""):
            ctx_hud = hud_prompt.contexto_rama(f"Estado del proceso {self.rad}", permitir_memorial=False)
        self.assertIn("alerta=[ROJO]", ctx_hud)
        self.assertIn(f"carpeta={os.path.join(self.carpeta_casos, self.rad)}", ctx_hud)

        ui_py = (ROOT / "ui_html.py").read_text(encoding="utf-8")
        ui_html = (ROOT / "gemma_ui.html").read_text(encoding="utf-8")
        self.assertIn("carpeta_probatoria_abrir", ui_py)
        self.assertIn("carpetaProbatoria", ui_py)
        self.assertIn("alertas_terminos", ui_py)
        self.assertIn("abrirCarpetaProbatoria", ui_html)
        self.assertIn("Alertas de términos próximos", ui_html)


if __name__ == "__main__":
    unittest.main()
