import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import casos
import carpeta_probatoria
import cpnu_cache
import gestion_radicados
import terminos_rama
import ui_html
import vigilancia_rama


RADICADO_OBJETIVO = "11111111111111111111111"
RADICADO_OTRO = "22222222222222222222222"


class BorradoDefinitivoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.ruta_rad = self.base / "radicados.json"
        self.ruta_terminos = self.base / "terminos.json"
        self.ruta_xlsx = self.base / "terminos.xlsx"
        self.ruta_db = self.base / "cpnu_cache.db"
        self.ruta_novedades = self.base / "novedades_ui.json"
        self.ruta_estado = self.base / "estado_vigilancia.json"
        self.raiz_casos = self.base / "Casos"
        self.raiz_probatoria = self.base / "Probatoria"

        env_patch = mock.patch.dict(os.environ, {
            "GEMMA_CPNU_DB": str(self.ruta_db),
            "GEMMA_CASOS_DIR": str(self.base),
            "GEMMA_PROBATORIA_DIR": str(self.raiz_probatoria),
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)

        parches = (
            mock.patch.object(gestion_radicados, "RUTA_JSON", str(self.ruta_rad)),
            mock.patch.object(gestion_radicados, "BASE", str(self.base)),
            mock.patch.object(terminos_rama, "RUTA_JSON", str(self.ruta_rad)),
            mock.patch.object(terminos_rama, "RUTA_TERMINOS", str(self.ruta_terminos)),
            mock.patch.object(terminos_rama, "RUTA_XLSX", str(self.ruta_xlsx)),
            mock.patch.object(terminos_rama, "CARPETA_SALIDA", str(self.base)),
            mock.patch.object(cpnu_cache, "RUTA_CPNU_DB", str(self.ruta_db)),
            mock.patch.object(casos, "RAIZ", str(self.base)),
            mock.patch.object(casos, "CARPETA_CASOS", str(self.raiz_casos)),
            mock.patch.object(casos, "RUTA_META", str(self.base / "casos_meta.json")),
            mock.patch.object(casos, "RUTA_TAREAS", str(self.base / "tareas.json")),
            mock.patch.object(casos, "RUTA_EVENTOS", str(self.base / "eventos.json")),
            mock.patch.object(casos, "RUTA_ICS", str(self.base / "Agenda_Casos.ics")),
            mock.patch.object(vigilancia_rama, "RUTA_JSON", str(self.ruta_rad)),
            mock.patch.object(vigilancia_rama, "RUTA_ESTADO", str(self.ruta_estado)),
            mock.patch.object(ui_html, "BASE", str(self.base)),
        )
        for parche in parches:
            parche.start()
            self.addCleanup(parche.stop)

        self._sembrar()

    def _json(self, ruta):
        return json.loads(Path(ruta).read_text(encoding="utf-8"))

    @staticmethod
    def _escribir_json(ruta, contenido):
        Path(ruta).write_text(json.dumps(contenido, ensure_ascii=False), encoding="utf-8")

    def _reiniciar_datos_sinteticos(self):
        for carpeta in (self.raiz_casos, self.raiz_probatoria):
            if carpeta.exists():
                shutil.rmtree(carpeta)
        for ruta in (
            self.ruta_db,
            Path(str(self.ruta_db) + "-wal"),
            Path(str(self.ruta_db) + "-shm"),
        ):
            if ruta.exists():
                ruta.unlink()
        self._sembrar()

    def _sembrar(self):
        hoy = date.today()
        venc_objetivo = (hoy + timedelta(days=1)).isoformat()
        venc_otro = (hoy + timedelta(days=1)).isoformat()
        evento = (hoy + timedelta(days=2)).isoformat() + "T09:00"
        self._escribir_json(self.ruta_rad, {
            "procesos": [
                {"radicado": RADICADO_OBJETIVO, "nombre": "PROCESO SINTETICO UNO", "activo": True,
                 "novedades": [{"radicado": RADICADO_OBJETIVO}], "historial_portal": [{"radicado": RADICADO_OBJETIVO}]},
                {"radicado": RADICADO_OTRO, "nombre": "PROCESO SINTETICO DOS", "activo": True,
                 "novedades": [], "historial_portal": []},
            ]
        })
        self._escribir_json(self.ruta_terminos, {"terminos": [
            {"id": "term-uno", "radicado": RADICADO_OBJETIVO, "proceso": "PROCESO SINTETICO UNO",
             "fecha_vencimiento": venc_objetivo, "fecha_notificacion": hoy.isoformat(),
             "dias_habiles": 1, "concepto": "Prueba sintetica", "estado": "activo"},
            {"id": "term-dos", "radicado": RADICADO_OTRO, "proceso": "PROCESO SINTETICO DOS",
             "fecha_vencimiento": venc_otro, "fecha_notificacion": hoy.isoformat(),
             "dias_habiles": 1, "concepto": "Otra prueba sintetica", "estado": "activo"},
        ]})
        self._escribir_json(casos.RUTA_META, {
            RADICADO_OBJETIVO: {"cliente": "SINTETICO UNO"},
            RADICADO_OTRO: {"cliente": "SINTETICO DOS"},
        })
        self._escribir_json(casos.RUTA_TAREAS, [
            {"id": "task-uno", "radicado": RADICADO_OBJETIVO, "texto": "Tarea sintetica", "fecha": evento, "hecha": False},
            {"id": "task-dos", "radicado": RADICADO_OTRO, "texto": "Otra tarea", "fecha": evento, "hecha": False},
        ])
        self._escribir_json(casos.RUTA_EVENTOS, [
            {"id": "event-uno", "radicado": RADICADO_OBJETIVO, "titulo": "Evento sintetico",
             "inicio": evento, "fin": "", "lugar": "", "tipo": "audiencia"},
            {"id": "event-dos", "radicado": RADICADO_OTRO, "titulo": "Otro evento",
             "inicio": evento, "fin": "", "lugar": "", "tipo": "audiencia"},
        ])
        self._escribir_json(self.ruta_novedades, {
            RADICADO_OBJETIVO: "2026-01-01 10:00:00",
            RADICADO_OTRO: "2026-01-02 10:00:00",
        })
        self._escribir_json(self.ruta_estado, {
            "procesos_activos": 2,
            "hallazgos_nuevos": [{"radicado": RADICADO_OBJETIVO}, {"radicado": RADICADO_OTRO}],
            "alertas_terminos": [
                "PROCESO SINTETICO UNO: alerta sintetica",
                "PROCESO SINTETICO DOS: alerta sintetica",
            ],
            "radicados_pendientes": [RADICADO_OBJETIVO, RADICADO_OTRO],
            "descargas_pendientes": [RADICADO_OBJETIVO + "|2026-01-01", RADICADO_OTRO + "|2026-01-02"],
        })

        for raiz, radicado in (
            (self.raiz_casos, RADICADO_OBJETIVO),
            (self.raiz_casos, RADICADO_OTRO),
            (self.raiz_probatoria, RADICADO_OBJETIVO),
            (self.raiz_probatoria, RADICADO_OTRO),
        ):
            carpeta = raiz / radicado
            carpeta.mkdir(parents=True, exist_ok=True)
            (carpeta / "synthetic.pdf").write_bytes(b"%PDF-1.4\nsynthetic test document\n")

        conn = cpnu_cache._conectar()
        try:
            for radicado in (RADICADO_OBJETIVO, RADICADO_OTRO):
                conn.execute("INSERT INTO procesos_cpnu (radicado) VALUES (?)", (radicado,))
                conn.execute(
                    "INSERT INTO actuaciones_cpnu (radicado, clave_actuacion, huella_contenido, hallada_en) "
                    "VALUES (?, ?, ?, ?)",
                    (radicado, "act-" + radicado[-2:], "hash-" + radicado[-2:], "test"),
                )
                conn.execute(
                    "INSERT INTO adjuntos_cpnu (radicado, clave_actuacion, clave_adjunto, extraido_en) "
                    "VALUES (?, ?, ?, ?)",
                    (radicado, "act-" + radicado[-2:], "adj-" + radicado[-2:], "test"),
                )
            conn.commit()
        finally:
            conn.close()

    def _eliminar(self, radicado):
        eliminar = getattr(gestion_radicados, "eliminar_proceso_definitivo", None)
        self.assertTrue(callable(eliminar), "falta gestion_radicados.eliminar_proceso_definitivo")
        return eliminar(radicado)

    def _filas_sqlite(self, tabla):
        conn = sqlite3.connect(self.ruta_db)
        try:
            return {fila[0] for fila in conn.execute(f"SELECT radicado FROM {tabla}")}
        finally:
            conn.close()

    def test_eliminar_proceso_definitivo_borra_capas_y_preserva_otros(self):
        resultado = self._eliminar(RADICADO_OBJETIVO)

        self.assertTrue(resultado["ok"], resultado)
        self.assertEqual(
            [p["radicado"] for p in self._json(self.ruta_rad)["procesos"]],
            [RADICADO_OTRO],
        )
        self.assertEqual(
            [t["radicado"] for t in self._json(self.ruta_terminos)["terminos"]],
            [RADICADO_OTRO],
        )
        self.assertEqual(set(self._json(casos.RUTA_META)), {RADICADO_OTRO})
        self.assertEqual([t["radicado"] for t in self._json(casos.RUTA_TAREAS)], [RADICADO_OTRO])
        self.assertEqual([e["radicado"] for e in self._json(casos.RUTA_EVENTOS)], [RADICADO_OTRO])
        self.assertEqual(set(self._json(self.ruta_novedades)), {RADICADO_OTRO})
        estado = self._json(self.ruta_estado)
        self.assertEqual(estado["procesos_activos"], 1)
        self.assertEqual([h["radicado"] for h in estado["hallazgos_nuevos"]], [RADICADO_OTRO])
        self.assertEqual(len(estado["alertas_terminos"]), 1)
        self.assertTrue(estado["alertas_terminos"][0].startswith("PROCESO SINTETICO DOS:"))
        self.assertEqual(estado["radicados_pendientes"], [RADICADO_OTRO])
        self.assertEqual(estado["descargas_pendientes"], [RADICADO_OTRO + "|2026-01-02"])
        for tabla in ("procesos_cpnu", "actuaciones_cpnu", "adjuntos_cpnu"):
            self.assertEqual(self._filas_sqlite(tabla), {RADICADO_OTRO})
        self.assertFalse((self.raiz_casos / RADICADO_OBJETIVO).exists())
        self.assertFalse((self.raiz_probatoria / RADICADO_OBJETIVO).exists())
        self.assertTrue((self.raiz_casos / RADICADO_OTRO / "synthetic.pdf").is_file())
        self.assertTrue((self.raiz_probatoria / RADICADO_OTRO / "synthetic.pdf").is_file())
        self.assertEqual([t["radicado"] for t in casos.agenda(dias=90)], [RADICADO_OTRO, RADICADO_OTRO, RADICADO_OTRO])

    def test_eliminar_proceso_definitivo_es_idempotente_y_normaliza(self):
        formato = RADICADO_OBJETIVO[:5] + "-" + RADICADO_OBJETIVO[5:12] + " " + RADICADO_OBJETIVO[12:]
        primero = self._eliminar(formato)
        segundo = self._eliminar(RADICADO_OBJETIVO)

        self.assertTrue(primero["ok"], primero)
        self.assertTrue(segundo["ok"], segundo)
        self.assertEqual([p["radicado"] for p in self._json(self.ruta_rad)["procesos"]], [RADICADO_OTRO])
        self.assertEqual(self._filas_sqlite("procesos_cpnu"), {RADICADO_OTRO})

    def test_eliminar_proceso_rechaza_entradas_invalidas_y_symlinks(self):
        for entrada in ("/" + RADICADO_OBJETIVO, RADICADO_OBJETIVO + "/..", RADICADO_OBJETIVO + "\\..", "no-es-radicado"):
            with self.subTest(entrada=entrada):
                resultado = self._eliminar(entrada)
                self.assertFalse(resultado["ok"])
                self.assertFalse(resultado["parcial"])
                self.assertEqual(len(self._json(self.ruta_rad)["procesos"]), 2)

        carpeta = self.raiz_casos / RADICADO_OBJETIVO
        shutil.rmtree(carpeta)
        externa = self.base / "outside"
        externa.mkdir()
        marcador = externa / "preserve.txt"
        marcador.write_text("synthetic", encoding="utf-8")
        carpeta.symlink_to(externa, target_is_directory=True)

        resultado = self._eliminar(RADICADO_OBJETIVO)
        self.assertFalse(resultado["ok"])
        self.assertFalse(resultado["carpeta_ok"])
        self.assertTrue(marcador.is_file())
        self.assertTrue(carpeta.is_symlink())

    def test_eliminacion_parcial_se_reporta_y_no_borra_carpeta(self):
        with mock.patch.object(gestion_radicados, "_escribir_atomico", side_effect=OSError("synthetic JSON failure")):
            error_json = self._eliminar(RADICADO_OBJETIVO)
        self.assertTrue(error_json["parcial"])
        self.assertFalse(error_json["json_ok"])
        self.assertTrue((self.raiz_casos / RADICADO_OBJETIVO).is_dir())
        self.assertEqual(self._filas_sqlite("procesos_cpnu"), {RADICADO_OBJETIVO, RADICADO_OTRO})

        self._reiniciar_datos_sinteticos()
        with mock.patch.object(cpnu_cache, "eliminar_radicado", side_effect=OSError("synthetic SQLite failure")):
            error_sqlite = self._eliminar(RADICADO_OBJETIVO)
        self.assertTrue(error_sqlite["parcial"])
        self.assertTrue(error_sqlite["json_ok"])
        self.assertFalse(error_sqlite["sqlite_ok"])
        self.assertTrue((self.raiz_casos / RADICADO_OBJETIVO).is_dir())

        self._reiniciar_datos_sinteticos()
        with mock.patch.object(shutil, "rmtree", side_effect=OSError("synthetic folder failure")):
            error_carpeta = self._eliminar(RADICADO_OBJETIVO)
        self.assertTrue(error_carpeta["parcial"])
        self.assertTrue(error_carpeta["json_ok"])
        self.assertTrue(error_carpeta["sqlite_ok"])
        self.assertFalse(error_carpeta["carpeta_ok"])
        self.assertEqual(self._filas_sqlite("procesos_cpnu"), {RADICADO_OTRO})
        self.assertTrue((self.raiz_casos / RADICADO_OBJETIVO).is_dir())

    def test_reintento_de_borrado_parcial_completa_sqlite_y_carpeta(self):
        eliminar_real = cpnu_cache.eliminar_radicado
        llamadas = 0

        def fallar_una_vez(radicado):
            nonlocal llamadas
            llamadas += 1
            if llamadas == 1:
                raise OSError("synthetic SQLite failure")
            return eliminar_real(radicado)

        with mock.patch.object(
            cpnu_cache,
            "eliminar_radicado",
            side_effect=fallar_una_vez,
        ):
            primero = self._eliminar(RADICADO_OBJETIVO)
            self.assertIn(RADICADO_OBJETIVO, self._json(self.ruta_rad)["_eliminaciones_pendientes"])
            segundo = self._eliminar(RADICADO_OBJETIVO)

        self.assertTrue(primero["parcial"], primero)
        self.assertFalse(primero["sqlite_ok"])
        self.assertTrue(primero["json_ok"], primero)
        self.assertTrue(segundo["ok"], segundo)
        self.assertEqual(self._filas_sqlite("procesos_cpnu"), {RADICADO_OTRO})
        self.assertFalse((self.raiz_casos / RADICADO_OBJETIVO).exists())
        self.assertFalse((self.raiz_probatoria / RADICADO_OBJETIVO).exists())

    def test_alertas_y_agenda_filtran_huerfanos_con_cero_activos(self):
        self._escribir_json(self.ruta_rad, {"procesos": [
            {"radicado": RADICADO_OBJETIVO, "activo": False},
            {"radicado": RADICADO_OTRO, "activo": False},
        ]})

        proximos, todos = terminos_rama.evaluar_alertas(persistir=False)
        self.assertEqual(proximos, [])
        self.assertEqual(todos, [])
        self.assertEqual(terminos_rama.alertas_terminos_radicado(), [])
        self.assertEqual(casos._terminos(), [])
        self.assertEqual(casos.agenda(dias=90), [])

    def test_termino_vencido_subsanado_deja_de_generar_alerta_activa(self):
        self._escribir_json(self.ruta_rad, {"procesos": [
            {"radicado": RADICADO_OBJETIVO, "activo": True, "nombre": "Proceso sintético"},
        ]})
        self._escribir_json(self.ruta_terminos, {"terminos": [{
            "id": "termino-vencido", "radicado": RADICADO_OBJETIVO,
            "proceso": "Proceso sintético", "fecha_vencimiento": "2020-01-01",
            "dias_habiles": 5, "concepto": "Subsanar", "estado": "activo",
        }]})

        self.assertTrue(terminos_rama.alertas_terminos_radicado())
        terminos_rama.cambiar_estado_termino("termino-vencido", "subsanado")

        self.assertEqual(terminos_rama.alertas_terminos_radicado(), [])
        self.assertEqual(casos._terminos(), [])

    def test_reconciliacion_no_borra_carpetas_huerfanas(self):
        self._escribir_json(self.ruta_rad, {"procesos": [
            {"radicado": RADICADO_OTRO, "activo": True},
        ]})
        reconciliar = getattr(gestion_radicados, "reconciliar_procesos_activos", None)
        self.assertTrue(callable(reconciliar), "falta la reconciliacion de procesos activos")

        resultado = reconciliar()

        self.assertEqual(resultado["procesos_cpnu"], 1)
        self.assertEqual(resultado["actuaciones_cpnu"], 1)
        self.assertEqual(resultado["adjuntos_cpnu"], 1)
        self.assertEqual(self._filas_sqlite("procesos_cpnu"), {RADICADO_OTRO})
        self.assertTrue((self.raiz_casos / RADICADO_OBJETIVO / "synthetic.pdf").is_file())
        self.assertTrue((self.raiz_probatoria / RADICADO_OBJETIVO / "synthetic.pdf").is_file())

    def test_chat_eliminacion_exige_confirmacion_definitiva(self):
        resultado = {
            "ok": True, "parcial": False, "radicado": RADICADO_OBJETIVO,
            "json_ok": True, "sqlite_ok": True, "carpeta_ok": True, "errores": [],
        }
        with mock.patch.object(gestion_radicados, "_PENDIENTE_ELIMINACION", None, create=True), \
                mock.patch.object(gestion_radicados, "eliminar_proceso_definitivo", return_value=resultado) as eliminar:
            solicitud = gestion_radicados.interceptar_chat(
                f"elimina el radicado {RADICADO_OBJETIVO}"
            )
            self.assertIn("definitiva", solicitud.casefold())
            eliminar.assert_not_called()
            self.assertEqual(len(self._json(self.ruta_rad)["procesos"]), 2)

            cancelacion = gestion_radicados.interceptar_chat("cancela la eliminación")
            self.assertIn("cancel", cancelacion.casefold())
            eliminar.assert_not_called()

            gestion_radicados.interceptar_chat(f"elimina el radicado {RADICADO_OBJETIVO}")
            confirmacion = gestion_radicados.interceptar_chat(
                f"confirmo eliminar definitivamente el radicado {RADICADO_OBJETIVO}"
            )
            self.assertIn("elimin", confirmacion.casefold())
            eliminar.assert_called_once_with(RADICADO_OBJETIVO)

    def test_ui_eliminacion_refresca_procesos_resumen_y_agenda(self):
        from types import SimpleNamespace

        import casos

        exitoso = {
            "ok": True, "parcial": False, "radicado": RADICADO_OBJETIVO,
            "json_ok": True, "sqlite_ok": True, "carpeta_ok": True, "errores": [],
        }
        parcial = {
            "ok": False, "parcial": True, "radicado": RADICADO_OBJETIVO,
            "json_ok": True, "sqlite_ok": False, "carpeta_ok": False,
            "errores": ["SQLite CPNU: fallo sintético"],
        }
        llamadas = []
        ventana = SimpleNamespace(
            _rad_original={RADICADO_OBJETIVO: RADICADO_OBJETIVO},
            _js=lambda *args: llamadas.append(args),
            _lista_procesos=lambda: [{"radicado": RADICADO_OTRO}],
        )
        ventana._resumen = lambda: ventana._js("resumen", {"portal_total": 1})
        ventana._refrescar_procesos_agenda = lambda: ui_html.HtmlAvatarWindow._refrescar_procesos_agenda(ventana)
        with mock.patch.object(gestion_radicados, "eliminar_proceso_definitivo", side_effect=[exitoso, parcial]), \
                mock.patch.object(casos, "agenda", return_value=[{"radicado": RADICADO_OTRO}]):
            ui_html.HtmlAvatarWindow._eliminar_proceso(ventana, RADICADO_OBJETIVO)
            funciones = [llamada[0] for llamada in llamadas]
            self.assertTrue({"procesos", "resumen", "agenda"}.issubset(funciones))

            llamadas.clear()
            ui_html.HtmlAvatarWindow._eliminar_proceso(ventana, RADICADO_OBJETIVO)
            funciones = [llamada[0] for llamada in llamadas]
            self.assertTrue({"procesos", "resumen", "agenda"}.issubset(funciones))
            self.assertTrue(any("parcial" in str(llamada).casefold() for llamada in llamadas))


if __name__ == "__main__":
    unittest.main()
