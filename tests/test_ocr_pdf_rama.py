import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pymupdf
from PIL import Image, ImageDraw, ImageFont

import adjuntos_actuaciones
import descargar_rama
import ocr_pdf_rama
import revisar_rama


def _imagen_texto_png(lineas):
    img = Image.new("RGB", (1400, 420), "white")
    draw = ImageDraw.Draw(img)
    font = None
    for cand in (
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/noto/NotoSans-Bold.ttf",
    ):
        if os.path.isfile(cand):
            font = ImageFont.truetype(cand, 38)
            break
    if font is None:
        font = ImageFont.load_default()
    y = 60
    for ln in lineas:
        draw.text((60, y), ln, fill="black", font=font)
        y += 85
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _pdf_solo_escaneado_bytes(lineas):
    png = _imagen_texto_png(lineas)
    doc = pymupdf.open()
    pg = doc.new_page(width=700, height=260)
    pg.insert_image(pymupdf.Rect(20, 20, 680, 240), stream=png)
    raw = doc.tobytes()
    doc.close()
    return raw


def _pdf_digital_bytes(texto):
    doc = pymupdf.open()
    pg = doc.new_page()
    pg.insert_text((72, 72), texto)
    raw = doc.tobytes()
    doc.close()
    return raw


def _pdf_hibrido_bytes(texto_p1, lineas_p2):
    png = _imagen_texto_png(lineas_p2)
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 72), texto_p1)
    p2 = doc.new_page(width=700, height=260)
    p2.insert_image(pymupdf.Rect(20, 20, 680, 240), stream=png)
    raw = doc.tobytes()
    doc.close()
    return raw


class OcrPdfRamaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_pdf_digital_no_ejecuta_ocr(self):
        raw = _pdf_digital_bytes("AUTO ADMISORIO RADICADO 13001311000720250041100 JUZGADO SEPTIMO FAMILIA")
        with mock.patch.object(ocr_pdf_rama, "_ocr_imagen") as m_ocr:
            res = ocr_pdf_rama.extraer_texto_pdf(raw)
        self.assertEqual(res["metodo"], "embebido")
        self.assertFalse(res["ocr_aplicado"])
        self.assertFalse(res["es_escaneado"])
        self.assertIn("13001311000720250041100", res["texto"])
        m_ocr.assert_not_called()

    def test_pdf_escaneado_recupera_texto_con_ocr_en_todos_los_flujos(self):
        raw = _pdf_solo_escaneado_bytes([
            "RADICADO 13001311000720250041100",
            "AUTO ADMISORIO DE DEMANDA",
        ])
        ruta_pdf = os.path.join(self.tmp.name, "estado_escaneado.pdf")
        with open(ruta_pdf, "wb") as f:
            f.write(raw)

        res = ocr_pdf_rama.extraer_texto_pdf(raw)
        self.assertEqual(res["metodo"], "ocr")
        self.assertTrue(res["ocr_aplicado"])
        self.assertTrue(res["es_escaneado"])
        self.assertIn("13001311000720250041100", res["texto"].replace(" ", ""))
        self.assertIn("AUTO", res["texto"].upper())

        # Integración con adjuntos_actuaciones, revisar_rama y descargar_rama sin archivos PNG residuales
        res_adj = adjuntos_actuaciones.extraer_contenido_adjunto(raw, nombre="estado_escaneado.pdf")
        self.assertTrue(res_adj["ocr_aplicado"])
        self.assertIn("AUTO", res_adj["texto"].upper())

        txt_rr = revisar_rama._extraer_texto_pdf_bytes(raw)
        self.assertIn("AUTO", txt_rr.upper())

        txt_dr = descargar_rama.leer_pdf_completo(ruta_pdf)
        self.assertIn("AUTO", txt_dr.upper())
        self.assertEqual([n for n in os.listdir(self.tmp.name) if n.endswith(".png")], [])

    def test_pdf_hibrido_combina_texto_embebido_y_ocr_por_pagina(self):
        raw = _pdf_hibrido_bytes(
            "JUZGADO SEPTIMO DE FAMILIA DE CARTAGENA FOLIO DIGITAL",
            ["RESUELVE CONCEDER TERMINO DE 5 DIAS"],
        )
        res = ocr_pdf_rama.extraer_texto_pdf(raw)
        self.assertEqual(res["metodo"], "hibrido")
        self.assertEqual(res["paginas"], 2)
        self.assertEqual(res["paginas_ocr"], 1)
        self.assertTrue(res["ocr_aplicado"])
        self.assertIn("FOLIO DIGITAL", res["texto"].upper())
        self.assertIn("RESUELVE", res["texto"].upper())

    def test_sin_tesseract_degrada_sin_excepcion(self):
        raw = _pdf_solo_escaneado_bytes(["AUTO ADMISORIO"])
        with mock.patch.object(ocr_pdf_rama.shutil, "which", return_value=None):
            res = ocr_pdf_rama.extraer_texto_pdf(raw)
        self.assertFalse(res["ocr_aplicado"])
        self.assertEqual(res["metodo"], "sin_texto")
        self.assertEqual(res["texto"], "")


if __name__ == "__main__":
    unittest.main()
