import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import acciones_ia
import bitacora_consultorio
import bitacora_ejecucion


class BitacoraEjecucionSeguraR3Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ruta_bitacora = os.path.join(self.tmp.name, "runtime", "bitacora_ejecucion.jsonl")
        self.ruta_gestion = os.path.join(self.tmp.name, "Bitacora", "bitacora_gestion.json")
        self.env_patch = mock.patch.dict(
            os.environ,
            {
                "GEMMA_BITACORA_EJECUCION": self.ruta_bitacora,
            },
            clear=False,
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    def test_niveles_claros_info_warn_error_y_rechazo_invalido(self):
        bitacora_ejecucion.info("revisar_rama", "Inicio de consulta", evento="inicio")
        bitacora_ejecucion.warn("cpnu", "Reintentando petición", evento="retry")
        bitacora_ejecucion.error("descargar_rama", "Portal devolvió 503", evento="fallo")

        with self.assertRaises(ValueError):
            bitacora_ejecucion.registrar("DESCONOCIDO", "mod", "mensaje")

        todas = bitacora_ejecucion.leer_entradas(ruta=self.ruta_bitacora)
        self.assertEqual([e["nivel"] for e in todas], ["INFO", "WARN", "ERROR"])
        solo_err = bitacora_ejecucion.leer_entradas(ruta=self.ruta_bitacora, nivel="ERROR")
        self.assertEqual(len(solo_err), 1)
        self.assertEqual(solo_err[0]["modulo"], "descargar_rama")

    def test_redaccion_estricta_de_secretos_y_prompts_internos(self):
        prompt_fuga = (
            "Consulta falló con ANTHROPIC_API_KEY=sk-ant-api03-SecretoRealMuyLargo123456 "
            "y Authorization: Bearer ghp_TokenPrivadoGitHub9876543210 "
            "y https://user:ClaveSuperSecreta99@api.ejemplo.co/v1\n"
            "[ACCIONES INTERNAS DEL EXPEDIENTE]\n"
            "Carpetas válidas: Providencias, Memoriales, Correos, Otros.\n"
            "<gemma_actions>[{\"accion\":\"crear_tarea\",\"texto\":\"secreto\"}]</gemma_actions>\n"
            "[AUTOCONOCIMIENTO DEL SISTEMA] arquitectura interna privada [FIN AUTOCONOCIMIENTO]\n"
            "[CONOCIMIENTO INTEGRAL Y APRENDIZAJE ACUMULADO] reglas [FIN CONOCIMIENTO INTEGRAL]"
        )
        bitacora_ejecucion.error(
            "motor_ia",
            prompt_fuga,
            evento="llamada_api",
            contexto={
                "api_key": "sk-proj-ClaveOpenAiPrivada1234567890",
                "x-api-key": "clave_header_12345",
                "system_prompt": "ERES GEMMA OS Y ESTAS SON TUS INSTRUCCIONES SECRETAS",
                "radicado": "13001311000720240012300",
            },
            ruta=self.ruta_bitacora,
        )

        crudo = Path(self.ruta_bitacora).read_text(encoding="utf-8")
        for prohibido in (
            "sk-ant-api03-SecretoRealMuyLargo123456",
            "ghp_TokenPrivadoGitHub9876543210",
            "ClaveSuperSecreta99",
            "sk-proj-ClaveOpenAiPrivada1234567890",
            "clave_header_12345",
            "INSTRUCCIONES SECRETAS",
            "<gemma_actions>",
            "ACCIONES INTERNAS DEL EXPEDIENTE",
            "AUTOCONOCIMIENTO DEL SISTEMA",
            "CONOCIMIENTO INTEGRAL Y APRENDIZAJE ACUMULADO",
            "Carpetas válidas: Providencias",
        ):
            self.assertNotIn(prohibido, crudo)

        entradas = bitacora_ejecucion.leer_entradas(ruta=self.ruta_bitacora)
        self.assertEqual(len(entradas), 1)
        ctx = entradas[0]["contexto"]
        self.assertEqual(ctx["api_key"], "[SECRETO_REDACTADO]")
        self.assertEqual(ctx["x-api-key"], "[SECRETO_REDACTADO]")
        self.assertEqual(ctx["system_prompt"], "[PROMPT_INTERNO_OMITIDO]")
        self.assertEqual(ctx["radicado"], "13001311000720240012300")

        # También verificar integración con acciones_ia sin volcar bloques <gemma_actions>
        acciones_ia.extraer_con_errores("Texto visible <gemma_actions>{json_roto</gemma_actions>")
        crudo_post = Path(self.ruta_bitacora).read_text(encoding="utf-8")
        self.assertNotIn("<gemma_actions>", crudo_post)

    def test_redaccion_de_credenciales_de_correo_oauth(self):
        texto = (
            "Fallo Gmail: refresh_token=1//0gRefreshTokenGmailPrivado "
            "access_token=ya29.a0AfH6SMBtokenDeGmailPrivado "
            "client_secret=GOCSPX-SecretoDeClienteGoogle "
            "id_token=eyJhbGciOiJSUzI1NiIsImtpZCI6IjEyMyJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.firmaPrivadaJWT"
        )
        bitacora_ejecucion.error(
            "correo_gmail",
            texto,
            evento="oauth",
            contexto={
                "refresh_token": "1//0gRefreshTokenGmailPrivado",
                "access_token": "ya29.a0AfH6SMBtokenDeGmailPrivado",
                "client_secret": "GOCSPX-SecretoDeClienteGoogle",
                "proveedor": "gmail",
            },
            ruta=self.ruta_bitacora,
        )
        crudo = Path(self.ruta_bitacora).read_text(encoding="utf-8")
        for prohibido in (
            "1//0gRefreshTokenGmailPrivado",
            "ya29.a0AfH6SMBtokenDeGmailPrivado",
            "GOCSPX-SecretoDeClienteGoogle",
            "firmaPrivadaJWT",
        ):
            self.assertNotIn(prohibido, crudo)
        ctx = bitacora_ejecucion.leer_entradas(ruta=self.ruta_bitacora)[0]["contexto"]
        self.assertEqual(ctx["refresh_token"], "[SECRETO_REDACTADO]")
        self.assertEqual(ctx["access_token"], "[SECRETO_REDACTADO]")
        self.assertEqual(ctx["client_secret"], "[SECRETO_REDACTADO]")
        self.assertEqual(ctx["proveedor"], "gmail")

    def test_rotacion_basica_por_tamano_y_retencion_max_archivos(self):
        for i in range(25):
            bitacora_ejecucion.registrar(
                "INFO",
                "rotador",
                f"Evento numerado {i:03d} " + ("X" * 90),
                ruta=self.ruta_bitacora,
                max_bytes=700,
                max_archivos=2,
            )

        self.assertTrue(os.path.isfile(self.ruta_bitacora))
        self.assertTrue(os.path.isfile(self.ruta_bitacora + ".1"))
        self.assertTrue(os.path.isfile(self.ruta_bitacora + ".2"))
        self.assertFalse(os.path.exists(self.ruta_bitacora + ".3"))
        self.assertLessEqual(os.path.getsize(self.ruta_bitacora), 700)

        recientes = bitacora_ejecucion.leer_entradas(ruta=self.ruta_bitacora, incluir_rotados=True)
        self.assertGreater(len(recientes), 2)
        self.assertIn("Evento numerado 024", recientes[-1]["mensaje"])

    def test_concurrencia_multihilo_y_multiproceso_sin_corrupcion_ni_perdida(self):
        # 1. Multihilo sobre bitacora_ejecucion y bitacora_consultorio aislada
        barrera = threading.Barrier(8)

        def _worker_hilo(tid):
            barrera.wait(timeout=5)
            for j in range(10):
                bitacora_ejecucion.info(
                    "hilo_test",
                    f"hilo={tid} paso={j}",
                    ruta=self.ruta_bitacora,
                    contexto={"tid": tid, "j": j},
                )
                bitacora_consultorio.registrar_evento(
                    modulo="Test Concurrencia",
                    accion="Registro paralelo",
                    detalle=f"hilo={tid} paso={j} GITHUB_TOKEN=ghp_SecretoNoPersistir12345678",
                    radicado="13001311000720240012300",
                    nivel="INFO",
                    ruta_log=self.ruta_gestion,
                )

        hilos = [threading.Thread(target=_worker_hilo, args=(i,)) for i in range(8)]
        for h in hilos:
            h.start()
        for h in hilos:
            h.join(timeout=15)

        eventos_gestion = bitacora_consultorio.cargar_eventos(ruta_log=self.ruta_gestion)
        self.assertEqual(len(eventos_gestion), 80)
        raw_gestion = Path(self.ruta_gestion).read_text(encoding="utf-8")
        self.assertNotIn("ghp_SecretoNoPersistir12345678", raw_gestion)

        # 2. Multiproceso real sobre otro archivo JSONL aislado
        ruta_mp = os.path.join(self.tmp.name, "mp_bitacora.jsonl")
        codigo = (
            "import os, sys; "
            f"sys.path.insert(0, {str(ROOT)!r}); "
            "import bitacora_ejecucion; "
            "w = int(sys.argv[1]); "
            "[bitacora_ejecucion.registrar('WARN', 'mp_worker', f'proc={w} idx={k}', ruta=sys.argv[2], max_bytes=500000) for k in range(15)]"
        )
        env = os.environ.copy()
        env["GEMMA_BITACORA_EJECUCION"] = ruta_mp
        procs = [
            subprocess.Popen([sys.executable, "-c", codigo, str(w), ruta_mp], env=env)
            for w in range(4)
        ]
        for p in procs:
            self.assertEqual(p.wait(timeout=20), 0)

        entradas_mp = bitacora_ejecucion.leer_entradas(ruta=ruta_mp)
        self.assertEqual(len(entradas_mp), 60)
        mensajes = {e["mensaje"] for e in entradas_mp}
        self.assertEqual(len(mensajes), 60)


if __name__ == "__main__":
    unittest.main()
