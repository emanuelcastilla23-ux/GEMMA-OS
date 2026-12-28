import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import revisar_rama


class CacheYErroresRamaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ruta_cache = os.path.join(self.tmp.name, "cache_estados_despacho.json")
        self.ruta_bitacora = os.path.join(self.tmp.name, "bitacora.jsonl")
        self.env_patch = mock.patch.dict(
            os.environ,
            {"GEMMA_BITACORA_EJECUCION": self.ruta_bitacora},
            clear=False,
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    def test_fallo_lectura_y_ocr_pendiente_no_se_cachean_y_se_reintentan(self):
        pdf_bytes = b"%PDF-1.4 estado prueba 001"
        llamadas = {"n": 0}

        def lector_fallo_luego_ok(_raw):
            llamadas["n"] += 1
            if llamadas["n"] == 1:
                raise RuntimeError("fallo temporal de lectura pdf")
            if llamadas["n"] == 2:
                return {"texto": "texto parcial", "ocr_pendiente": True, "ocr_omitido_motivo": "tamano"}
            return {
                "texto": (
                    "JUZGADO 01 CIVIL DE PRUEBA\n"
                    "ESTADO No. 010\n"
                    "2026-12-10\n"
                    "11001311000120230000300 AUTO ADMITE DEMANDA"
                ),
                "ocr_pendiente": False,
            }

        r1, c1 = revisar_rama.leer_estado_pdf_cacheado(
            pdf_bytes, nombre_doc="ESTADO_010.pdf", ruta_cache=self.ruta_cache, lector_pdf=lector_fallo_luego_ok
        )
        self.assertFalse(c1)
        self.assertTrue(r1.get("error_lectura"))
        self.assertEqual(revisar_rama._cargar_cache_estados_hash(self.ruta_cache), {})

        r2, c2 = revisar_rama.leer_estado_pdf_cacheado(
            pdf_bytes, nombre_doc="ESTADO_010.pdf", ruta_cache=self.ruta_cache, lector_pdf=lector_fallo_luego_ok
        )
        self.assertFalse(c2)
        self.assertTrue(r2.get("ocr_pendiente"))
        self.assertEqual(revisar_rama._cargar_cache_estados_hash(self.ruta_cache), {})

        r3, c3 = revisar_rama.leer_estado_pdf_cacheado(
            pdf_bytes, nombre_doc="ESTADO_010.pdf", ruta_cache=self.ruta_cache, lector_pdf=lector_fallo_luego_ok
        )
        self.assertFalse(c3)
        self.assertFalse(r3.get("ocr_pendiente"))
        self.assertFalse(r3.get("error_lectura"))

        _r4, c4 = revisar_rama.leer_estado_pdf_cacheado(
            pdf_bytes, nombre_doc="ESTADO_010.pdf", ruta_cache=self.ruta_cache, lector_pdf=lector_fallo_luego_ok
        )
        self.assertTrue(c4)
        self.assertEqual(llamadas["n"], 3)

    def test_entrada_cache_legacy_con_ocr_pendiente_o_error_no_se_reutiliza(self):
        import hashlib

        pdf_bytes = b"%PDF-1.4 estado legacy"
        digest = hashlib.sha256(pdf_bytes).hexdigest()
        revisar_rama._guardar_cache_estados_hash(
            {digest: {"sha256": digest, "filas": [], "ocr_pendiente": True}},
            ruta=self.ruta_cache,
        )
        r, hit = revisar_rama.leer_estado_pdf_cacheado(
            pdf_bytes,
            nombre_doc="ESTADO_011.pdf",
            ruta_cache=self.ruta_cache,
            lector_pdf=lambda _raw: "JUZGADO 01 CIVIL DE PRUEBA\nESTADO No. 011\n2026-12-11\n11001311000120230000300 AUTO",
        )
        self.assertFalse(hit)
        self.assertFalse(r.get("ocr_pendiente"))

    def test_cambio_de_contenido_o_url_no_reutiliza_cache_previo(self):
        pdf_v1 = b"%PDF-1.4 estado version 1"
        pdf_v2 = b"%PDF-1.4 estado version 2 con actuacion nueva"
        r1, c1 = revisar_rama.leer_estado_pdf_cacheado(
            pdf_v1,
            nombre_doc="ESTADO_012.pdf",
            ruta_cache=self.ruta_cache,
            url="https://portal.test/estado_v1.pdf",
            fecha_publicacion="2026-12-10",
            lector_pdf=lambda _raw: "JUZGADO 01 CIVIL DE PRUEBA\nESTADO No. 012\n2026-12-10\nPRIMERA VERSION",
        )
        self.assertFalse(c1)
        r2, c2 = revisar_rama.leer_estado_pdf_cacheado(
            pdf_v2,
            nombre_doc="ESTADO_012.pdf",
            ruta_cache=self.ruta_cache,
            url="https://portal.test/estado_v2.pdf",
            fecha_publicacion="2026-12-11",
            lector_pdf=lambda _raw: "JUZGADO 01 CIVIL DE PRUEBA\nESTADO No. 012\n2026-12-11\nSEGUNDA VERSION NUEVA",
        )
        self.assertFalse(c2)
        self.assertNotEqual(r1["sha256"], r2["sha256"])

        _r3, c3 = revisar_rama.leer_estado_pdf_cacheado(
            pdf_v1,
            nombre_doc="ESTADO_012.pdf",
            ruta_cache=self.ruta_cache,
            url="https://portal.test/estado_otro.pdf",
            lector_pdf=lambda _raw: "JUZGADO 01 CIVIL DE PRUEBA\nESTADO No. 012\n2026-12-12\nREFRESCADO",
        )
        self.assertFalse(c3)

    def test_error_descarga_pdf_en_corto_no_se_silencia_ni_cachea_vacio(self):
        url_inicio = "https://portal.test/inicio"
        url_det = "https://portal.test/detalle/1"
        url_pdf = "https://portal.test/estado_020.pdf"
        html_inicio = (
            "<html><body>PublicacionesEfectosProcesalesPortletV2"
            f'<div class="card"><a href="{url_det}">ESTADO 020</a>'
            "<p>JUZGADO 01 CIVIL DE PRUEBA</p><p>2026-12-15</p></div></body></html>"
        )
        html_det = f'<html><body><a href="{url_pdf}">ESTADO_020.pdf</a></body></html>'

        def fake_get(_opener, url, timeout=None, reintentos=None, esperas_reintento=None, **_kw):
            if url == url_pdf:
                raise RuntimeError("502 Bad Gateway al bajar PDF")
            if url == url_det:
                return html_det.encode("utf-8")
            return html_inicio.encode("utf-8")

        cache_portal = {"pdfs": {}}
        proc = {
            "radicado": "11001311000120230000300",
            "nombre": "Proceso prueba",
            "despacho": "JUZGADO 01 CIVIL DE PRUEBA",
        }
        with mock.patch.object(revisar_rama, "_http_get_bytes", side_effect=fake_get), mock.patch.object(
            revisar_rama,
            "_parsear_tarjetas_inicio",
            return_value=[
                {
                    "titulo": "ESTADO 020",
                    "despacho": "JUZGADO 01 CIVIL DE PRUEBA",
                    "fecha": "2026-12-15",
                    "detail_url": url_det,
                }
            ],
        ):
            res = revisar_rama.consultar_corto_portal_acotado(
                proc, "2026-12-01", url_inicio, cache_portal
            )

        self.assertTrue(res["ok"])
        self.assertTrue(res["truncado"])
        self.assertEqual(res.get("errores_lectura_pdf"), 1)
        self.assertIn("error(es) de descarga/lectura", res.get("motivo_truncado", ""))
        self.assertNotIn(url_pdf, cache_portal["pdfs"])
        self.assertTrue(os.path.isfile(self.ruta_bitacora))
        contenido_bit = Path(self.ruta_bitacora).read_text(encoding="utf-8")
        self.assertIn("error_lectura_pdf_estado", contenido_bit)


if __name__ == "__main__":
    unittest.main()
