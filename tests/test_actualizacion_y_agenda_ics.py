import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import actualizacion
import casos
import gestion_radicados


class _SignalFake:
    def __init__(self):
        self._cbs = []

    def connect(self, cb):
        self._cbs.append(cb)

    def emit(self, *args):
        for cb in list(self._cbs):
            cb(*args)


class _RevisorFake:
    instancias = []

    def __init__(self, parent=None):
        self.parent = parent
        self.hay_nueva = _SignalFake()
        self.sin_novedad = _SignalFake()
        self.fallo = _SignalFake()
        self.finished = _SignalFake()
        self.iniciado = False
        self.__class__.instancias.append(self)

    def start(self):
        self.iniciado = True


class _VentanaHtmlFake:
    def __init__(self):
        self._web_ok = True
        self.js_calls = []

    def _js(self, *args):
        self.js_calls.append(args)


class ActualizacionYAgendaIcsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        _RevisorFake.instancias = []
        actualizacion._liberar_busqueda()
        self._orig_posp = actualizacion._pospuesta_sesion
        self._orig_inst = actualizacion._instalando
        actualizacion._pospuesta_sesion = False
        actualizacion._instalando = False
        self.addCleanup(self._restaurar_estado)

    def _restaurar_estado(self):
        actualizacion._liberar_busqueda()
        actualizacion._pospuesta_sesion = self._orig_posp
        actualizacion._instalando = self._orig_inst

    def test_automatica_en_curso_bloquea_manual_y_libera_al_terminar(self):
        win = _VentanaHtmlFake()
        with mock.patch.object(actualizacion, "Revisor", _RevisorFake):
            r_auto = actualizacion.verificar(padre=win)
            self.assertIsNotNone(r_auto)
            self.assertTrue(actualizacion.busqueda_en_curso())

            # Ni manual ni otra automática pueden iniciar simultáneamente
            self.assertIsNone(actualizacion.buscar_manual(padre=win))
            self.assertIsNone(actualizacion.verificar(padre=win))
            self.assertEqual(len(_RevisorFake.instancias), 1)
            self.assertTrue(any("en curso" in str(c) for c in win.js_calls))

            # Al terminar la búsqueda automática, se libera el bloqueo
            r_auto.sin_novedad.emit()
            self.assertFalse(actualizacion.busqueda_en_curso())

            r_man = actualizacion.buscar_manual(padre=win)
            self.assertIsNotNone(r_man)
            self.assertEqual(len(_RevisorFake.instancias), 2)
            r_man.fallo.emit("sin red")
            self.assertFalse(actualizacion.busqueda_en_curso())

    def test_carrera_multihilo_manual_y_automatica_solo_lanza_una_busqueda(self):
        win = _VentanaHtmlFake()
        barrera = threading.Barrier(10)
        resultados = []
        lock_res = threading.Lock()

        def _worker(i):
            barrera.wait(timeout=5)
            r = actualizacion.buscar_manual(padre=win) if i % 2 == 0 else actualizacion.verificar(padre=win)
            with lock_res:
                resultados.append(r)

        with mock.patch.object(actualizacion, "Revisor", _RevisorFake):
            hilos = [threading.Thread(target=_worker, args=(i,)) for i in range(10)]
            for h in hilos:
                h.start()
            for h in hilos:
                h.join(timeout=10)

            activos = [r for r in resultados if r is not None]
            self.assertEqual(len(activos), 1)
            self.assertEqual(len(_RevisorFake.instancias), 1)
            activos[0].finished.emit()
            self.assertFalse(actualizacion.busqueda_en_curso())

    def test_exportar_ics_atomico_con_temporal_unico_y_os_replace(self):
        ruta_tareas = os.path.join(self.tmp.name, "tareas.json")
        ruta_eventos = os.path.join(self.tmp.name, "eventos.json")
        ruta_ics = os.path.join(self.tmp.name, "Agenda_Casos.ics")
        ruta_rad = os.path.join(self.tmp.name, "radicados.json")
        with open(ruta_rad, "w", encoding="utf-8") as archivo:
            json.dump({"procesos": [
                {"radicado": "13001311000720250000100", "activo": True},
            ]}, archivo)

        tmps_creados = []
        reemplazos = []
        mkstemp_orig = tempfile.mkstemp
        replace_orig = os.replace

        def _spy_mkstemp(*args, **kwargs):
            fd, path = mkstemp_orig(*args, **kwargs)
            tmps_creados.append(path)
            return fd, path

        def _spy_replace(src, dst):
            reemplazos.append((src, dst))
            return replace_orig(src, dst)

        with mock.patch.object(casos, "RAIZ", self.tmp.name), \
             mock.patch.object(gestion_radicados, "RUTA_JSON", ruta_rad), \
             mock.patch.object(casos, "RUTA_TAREAS", ruta_tareas), \
             mock.patch.object(casos, "RUTA_EVENTOS", ruta_eventos), \
             mock.patch.object(casos, "RUTA_ICS", ruta_ics), \
             mock.patch.object(casos, "_terminos", return_value=[]):
            casos.evento_add("13001311000720250000100", "Audiencia inicial", "2027-01-15 09:00")
            tmps_creados.clear()
            reemplazos.clear()

            with mock.patch.object(casos.tempfile, "mkstemp", side_effect=_spy_mkstemp), \
                 mock.patch.object(casos.os, "replace", side_effect=_spy_replace):
                salida1 = casos.exportar_ics(ruta=ruta_ics)
                salida2 = casos.exportar_ics(ruta=ruta_ics)

            self.assertEqual(salida1, ruta_ics)
            self.assertEqual(salida2, ruta_ics)
            self.assertEqual(len(tmps_creados), 2)
            self.assertNotEqual(tmps_creados[0], tmps_creados[1])
            for tmp in tmps_creados:
                self.assertEqual(os.path.dirname(os.path.abspath(tmp)), os.path.abspath(self.tmp.name))
                self.assertFalse(os.path.exists(tmp))
            self.assertEqual(len(reemplazos), 2)
            self.assertEqual(reemplazos[0][1], os.path.abspath(ruta_ics))

            with open(ruta_ics, "rb") as f:
                contenido = f.read().decode("utf-8")
            self.assertIn("BEGIN:VCALENDAR\r\n", contenido)
            self.assertIn("Audiencia inicial", contenido)
            self.assertTrue(contenido.endswith("END:VCALENDAR\r\n"))

            # Si os.replace falla, se limpia el temporal y se conserva el archivo anterior intacto
            with mock.patch.object(casos.os, "replace", side_effect=OSError("fallo simulado")):
                with self.assertRaises(OSError):
                    casos.exportar_ics(ruta=ruta_ics)
            with open(ruta_ics, "rb") as f:
                self.assertEqual(f.read().decode("utf-8"), contenido)
            sobrantes = [n for n in os.listdir(self.tmp.name) if n.endswith(".tmp")]
            self.assertEqual(sobrantes, [])


if __name__ == "__main__":
    unittest.main()
