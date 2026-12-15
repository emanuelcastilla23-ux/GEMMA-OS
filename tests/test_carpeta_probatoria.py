import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import carpeta_probatoria
import casos


class CarpetaProbatoriaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.carpeta_casos = os.path.join(self.tmp.name, "Casos")
        self.rad = "13001311000720250000100"
        self.p_casos = mock.patch.object(casos, "CARPETA_CASOS", self.carpeta_casos)
        self.p_casos.start()
        self.addCleanup(self.p_casos.stop)

    def test_estructura_organizada_y_radicado_atipico(self):
        r1 = carpeta_probatoria.registrar_documento(
            self.rad,
            b"%PDF-1.4\nAuto admisorio de la demanda",
            nombre="Auto_Admisorio_2026.pdf",
            actuacion_id="ACT-101",
            fecha_actuacion="2026-08-01",
            fuente="portal_rama",
        )
        r2 = carpeta_probatoria.registrar_documento(
            self.rad,
            b"Anexo de prueba documental: contrato de arrendamiento",
            nombre="Contrato_Arrendamiento.pdf",
            actuacion_id="ACT-102",
            fuente="manual",
        )
        r3 = carpeta_probatoria.registrar_documento(
            self.rad,
            b"Archivo adjunto generico de actuacion",
            nombre="Documento_001.pdf",
            actuacion_id="ACT-103",
            fuente="adjunto_actuacion",
        )

        self.assertFalse(r1["duplicado"])
        self.assertEqual(r1["categoria"], "autos")
        self.assertEqual(r1["subcarpeta"], "Autos")
        self.assertEqual(r2["categoria"], "pruebas")
        self.assertEqual(r2["subcarpeta"], "Pruebas")
        self.assertEqual(r3["categoria"], "adjuntos")
        self.assertEqual(r3["subcarpeta"], "Adjuntos")

        idx = carpeta_probatoria.obtener_indice(self.rad)
        self.assertEqual(idx["total_documentos"], 3)
        self.assertEqual(idx["por_categoria"]["autos"], 1)
        self.assertEqual(idx["por_categoria"]["pruebas"], 1)
        self.assertEqual(idx["por_categoria"]["adjuntos"], 1)
        self.assertTrue(os.path.isfile(idx["ruta_indice"]))

        # Radicado atípico Corte Constitucional
        r_tut = carpeta_probatoria.registrar_documento(
            "T-9876543",
            b"Fallo de revision tutela",
            nombre="Sentencia_T9876543.pdf",
        )
        self.assertTrue(os.path.isfile(r_tut["ruta"]))
        self.assertIn("T-9876543", r_tut["carpeta_probatoria"])

    def test_deduplicacion_sha256_sin_duplicar_archivo_y_con_trazabilidad(self):
        contenido = b"%PDF-1.4\nContenido identico de auto interlocutorio 045"
        primero = carpeta_probatoria.registrar_documento(
            self.rad,
            contenido,
            nombre="Auto_045.pdf",
            actuacion_id="ACT-01",
            fecha_actuacion="2026-08-05",
            fuente="cpnu",
        )
        segundo = carpeta_probatoria.registrar_documento(
            self.rad,
            contenido,
            nombre="Copia_Renombrada_Auto_045.pdf",
            actuacion_id="ACT-02",
            fecha_actuacion="2026-08-06",
            fuente="descargar_rama",
            descripcion="Referencia desde publicación en estado",
        )

        self.assertFalse(primero["duplicado"])
        self.assertTrue(segundo["duplicado"])
        self.assertEqual(primero["ruta"], segundo["ruta"])
        self.assertEqual(primero["sha256"], segundo["sha256"])

        # Solo 1 archivo físico en Autos
        archivos_autos = os.listdir(os.path.join(primero["carpeta_probatoria"], "Autos"))
        self.assertEqual(len(archivos_autos), 1)

        # Trazabilidad acumulada con ambas actuaciones
        reg = segundo["registro"]
        self.assertEqual(reg["actuaciones_vinculadas"], ["ACT-01", "ACT-02"])
        self.assertEqual(len(reg["trazabilidad"]), 2)
        self.assertEqual(reg["trazabilidad"][0]["evento"], "registro_inicial")
        self.assertEqual(reg["trazabilidad"][1]["evento"], "referencia_vinculada")

        # Mismo nombre pero contenido distinto -> se guardan ambos con sufijo hash
        tercero = carpeta_probatoria.registrar_documento(
            self.rad,
            b"%PDF-1.4\nVersion corregida con nuevo contenido",
            nombre="Auto_045.pdf",
            actuacion_id="ACT-03",
        )
        self.assertFalse(tercero["duplicado"])
        self.assertNotEqual(tercero["ruta"], primero["ruta"])
        self.assertEqual(len(os.listdir(os.path.join(primero["carpeta_probatoria"], "Autos"))), 2)

    def test_busqueda_movimiento_integridad_e_integracion_casos(self):
        r = carpeta_probatoria.registrar_documento(
            self.rad,
            b"Dictamen pericial contable 2026",
            nombre="Dictamen_Contable.pdf",
            actuacion_id="ACT-PER-1",
            descripcion="Prueba pericial de parte",
        )
        hallados = carpeta_probatoria.buscar_documentos(self.rad, categoria="pruebas", texto="contable")
        self.assertEqual(len(hallados), 1)
        self.assertEqual(hallados[0]["sha256"], r["sha256"])

        movido = carpeta_probatoria.mover_documento(self.rad, r["sha256"], "adjuntos")
        self.assertEqual(movido["subcarpeta"], "Adjuntos")
        self.assertTrue(os.path.isfile(movido["ruta"]))
        self.assertEqual(movido["trazabilidad"][-1]["evento"], "reclasificado")

        integ_ok = carpeta_probatoria.verificar_integridad(self.rad)
        self.assertTrue(integ_ok["ok"])
        self.assertEqual(integ_ok["integros"], 1)

        # Alterar archivo físico debe ser detectado
        with open(movido["ruta"], "ab") as f:
            f.write(b"ALTERADO")
        integ_bad = carpeta_probatoria.verificar_integridad(self.rad)
        self.assertFalse(integ_bad["ok"])
        self.assertEqual(len(integ_bad["alterados"]), 1)

        # Integración con casos.importar_carpeta sin duplicar contenido
        origen_dir = os.path.join(self.tmp.name, "externo")
        os.makedirs(origen_dir, exist_ok=True)
        p1 = os.path.join(origen_dir, "Memorial_Impulso.pdf")
        p2 = os.path.join(origen_dir, "Memorial_Impulso_Copia.pdf")
        with open(p1, "wb") as f:
            f.write(b"Memorial identico para deduplicar")
        with open(p2, "wb") as f:
            f.write(b"Memorial identico para deduplicar")

        imp = casos.importar_carpeta(self.rad, origen_dir)
        self.assertEqual(imp["copiados"], 1)
        self.assertEqual(imp["omitidos"], 1)
        self.assertTrue(any(a["subcarpeta"] == "Memoriales" for a in casos.listar_archivos(self.rad)))


if __name__ == "__main__":
    unittest.main()
