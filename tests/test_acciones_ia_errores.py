import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import acciones_ia
import casos


class _RespuestaFake:
    def __init__(self, stdout):
        self.stdout = stdout


class _VentanaFake:
    def __init__(self, rad):
        self._caso_activo = rad


class _PuenteFake:
    def __init__(self):
        self.eventos = []
        self.actividad = types.SimpleNamespace(emit=lambda *a: self.eventos.append(a))


class AccionesIAErroresTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.rad = "13001311000720250000100"
        self.ruta_tareas = os.path.join(self.tmp.name, "tareas.json")
        self.ruta_eventos = os.path.join(self.tmp.name, "eventos.json")
        self.carpeta_casos = os.path.join(self.tmp.name, "Casos")
        for patcher in (
            mock.patch.object(casos, "RAIZ", self.tmp.name),
            mock.patch.object(casos, "RUTA_TAREAS", self.ruta_tareas),
            mock.patch.object(casos, "RUTA_EVENTOS", self.ruta_eventos),
            mock.patch.object(casos, "CARPETA_CASOS", self.carpeta_casos),
            mock.patch.object(acciones_ia, "_info_proceso", side_effect=lambda r: ("CLIENTE PRUEBA", "JUZGADO 07") if r == self.rad else None),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_error_real_en_crear_tarea_anula_exito_falso(self):
        with open(self.ruta_tareas, "w", encoding="utf-8") as f:
            f.write("{corrupto")

        resp = _RespuestaFake(
            "¡Listo! Ya creé la tarea para presentar el memorial.\n"
            '<gemma_actions>[{"accion":"crear_tarea","texto":"Presentar memorial","fecha":"2026-12-20"}]</gemma_actions>'
        )
        puente = _PuenteFake()
        out = acciones_ia.aplicar(resp, _VentanaFake(self.rad), puente).stdout

        self.assertNotIn("Ya creé la tarea", out)
        self.assertNotIn("✔", out)
        self.assertNotIn("<gemma_actions>", out)
        self.assertIn("✖ crear_tarea falló:", out)
        self.assertIn("está corrupto", out)
        self.assertEqual(puente.eventos, [])

    def test_error_de_accion_redacta_credenciales_y_codigos_oauth(self):
        error = (
            "request failed https://example.invalid/callback?code=oauth-code "
            "Authorization: Bearer access-value refresh_token=refresh-value "
            "client_secret=GOCSPX-secret"
        )

        texto = acciones_ia._texto_error(error)

        for secreto in ("oauth-code", "access-value", "refresh-value", "GOCSPX-secret"):
            self.assertNotIn(secreto, texto)
        self.assertIn("[redactado]", texto)

    def test_json_malformado_o_truncado_reporta_error_y_no_exito_falso(self):
        resp_roto = _RespuestaFake(
            "Perfecto, he agendado la audiencia inicial.\n"
            '<gemma_actions>[{"accion":"agendar_evento","titulo":"Audiencia",}]</gemma_actions>'
        )
        out_roto = acciones_ia.aplicar(resp_roto, _VentanaFake(self.rad), _PuenteFake()).stdout
        self.assertNotIn("he agendado", out_roto)
        self.assertNotIn("<gemma_actions>", out_roto)
        self.assertIn("JSON inválido", out_roto)

        resp_trunc = _RespuestaFake(
            "¡Listo! Tarea creada correctamente.\n"
            '<gemma_actions>[{"accion":"crear_tarea","texto":"Memorial"'
        )
        out_trunc = acciones_ia.aplicar(resp_trunc, _VentanaFake(self.rad), _PuenteFake()).stdout
        self.assertNotIn("Tarea creada correctamente", out_trunc)
        self.assertNotIn("<gemma_actions>", out_trunc)
        self.assertIn("incompleto", out_trunc)

    def test_no_filtra_instrucciones_internas_del_prompt(self):
        resp = _RespuestaFake(
            "[ACCIONES INTERNAS DEL EXPEDIENTE]\n"
            "Carpetas válidas: Providencias, Memoriales, Correos, Otros.\n"
            "[Comprensión integral: lee todo el mensaje del usuario sin omitir matices]\n"
            "Aquí tienes el resumen solicitado.\n"
            "</gemma_actions>"
        )
        out = acciones_ia.aplicar(resp, _VentanaFake(self.rad), _PuenteFake()).stdout
        self.assertEqual(out, "Aquí tienes el resumen solicitado.")
        self.assertNotIn("ACCIONES INTERNAS", out)
        self.assertNotIn("Comprensión integral", out)
        self.assertNotIn("gemma_actions", out)

    def test_fallos_clasificar_agendar_y_rama_sin_puente(self):
        acciones = [
            {"accion": "clasificar_archivos", "movimientos": [{"archivo": "no_existe.pdf", "carpeta": "Memoriales"}]},
            {"accion": "agendar_evento", "titulo": "Audiencia", "inicio": "2026-12-20 09:00", "fin": "fecha-mala"},
            {"accion": "consultar_rama"},
        ]
        lineas, tocados = acciones_ia.ejecutar_acciones(acciones, self.rad, puente=None)
        self.assertEqual(tocados, set())
        self.assertTrue(all(ln.startswith("✖") for ln in lineas), lineas)
        self.assertTrue(any("archivo no encontrado" in ln for ln in lineas))
        self.assertTrue(any("fecha de fin inválida" in ln for ln in lineas))
        self.assertTrue(any("canal de consulta no disponible" in ln for ln in lineas))

    def test_exito_real_crear_tarea_y_agendar_evento(self):
        resp = _RespuestaFake(
            "Procesando tu solicitud.\n"
            '<gemma_actions>['
            '{"accion":"crear_tarea","texto":"Radicar impulso","fecha":"2026-12-22"},'
            '{"accion":"agendar_evento","titulo":"Audiencia inicial","inicio":"2027-01-15 09:00","tipo":"audiencia"}'
            ']</gemma_actions>'
        )
        puente = _PuenteFake()
        out = acciones_ia.aplicar(resp, _VentanaFake(self.rad), puente).stdout
        self.assertIn("✔ Tarea creada: Radicar impulso (2026-12-22)", out)
        self.assertIn("✔ Evento agendado: Audiencia inicial (2027-01-15 09:00)", out)
        self.assertEqual(len(casos.tareas(self.rad)), 1)
        self.assertEqual(len(casos.eventos(self.rad)), 1)
        self.assertEqual(puente.eventos, [("casos", self.rad)])


if __name__ == "__main__":
    unittest.main()
