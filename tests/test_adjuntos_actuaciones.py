import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from email.message import EmailMessage
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import adjuntos_actuaciones
import cpnu_cache
import gestion_radicados


def _crear_pdf_bytes(texto):
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), texto)
    raw = doc.tobytes()
    doc.close()
    return raw


def _crear_docx_bytes(texto):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "word/document.xml",
            f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>{texto}</w:t></w:r></w:p></w:body></w:document>',
        )
    return buf.getvalue()


class AdjuntosActuacionesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = os.path.join(self.tmp.name, "cpnu_adj.db")
        self.rad = "13001311000720240012300"
        self.registry_path = os.path.join(self.tmp.name, "radicados.json")
        Path(self.registry_path).write_text(
            json.dumps({"procesos": [{"radicado": self.rad, "activo": True}]}),
            encoding="utf-8",
        )
        patcher = mock.patch.object(gestion_radicados, "RUTA_JSON", self.registry_path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_descubrimiento_html_captura_descargar_title_docx_zip_y_filtra_banners(self):
        html = """
        <html><body>
          <a href="/documents/101/infografia+publicaciones.pdf">Ver instructivo</a>
          <a href="/documents/101/0123-2024AUTOADMISORIO.pdf?download=true">Descargar</a>
          <a href="/c/document_library/get_file?uuid=abc" title="Memorial_Impulso.docx">Ver documento</a>
          <a href="/documents/101/Anexos_Pruebas.zip">Anexos_Pruebas.zip</a>
        </body></html>
        """
        adjs = adjuntos_actuaciones.extraer_adjuntos_html(html, "https://portal.test/inicio")
        nombres = [a["nombre"] for a in adjs]
        self.assertEqual(len(adjs), 3)
        self.assertIn("0123-2024AUTOADMISORIO.pdf", nombres)
        self.assertIn("Memorial_Impulso.docx", nombres)
        self.assertIn("Anexos_Pruebas.zip", nombres)

    def test_extraccion_multiformato_por_magic_bytes_zip_eml_y_terminos(self):
        pdf_raw = _crear_pdf_bytes("RESUELVE: Concede termino de cinco (5) dias habiles para subsanar.")
        docx_raw = _crear_docx_bytes("MEMORIAL DE SUBSANACION DEL PROCESO 2024-00123")

        # PDF servido sin extensión en URL/nombre
        r_pdf = adjuntos_actuaciones.extraer_contenido_adjunto(pdf_raw, nombre="documento_991")
        self.assertTrue(r_pdf["ok"])
        self.assertEqual(r_pdf["formato"], "pdf")
        self.assertIn("subsanar", r_pdf["texto"].lower())
        self.assertTrue(any(t["dias_habiles"] == 5 for t in r_pdf["terminos_detectados"]))

        # ZIP con PDF + TXT interno
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("auto_admite.pdf", pdf_raw)
            zf.writestr("constancia.txt", "Se fija en lista el traslado de 3 dias habiles.")
        r_zip = adjuntos_actuaciones.extraer_contenido_adjunto(zbuf.getvalue(), nombre="paquete_auto")
        self.assertEqual(r_zip["formato"], "zip")
        self.assertEqual(len(r_zip["archivos_internos"]), 2)
        self.assertIn("subsanar", r_zip["texto"].lower())
        self.assertIn("traslado", r_zip["texto"].lower())

        # EML con DOCX adjunto
        em = EmailMessage()
        em["Subject"] = "Notificacion Auto 2024-00123"
        em["From"] = "juzgado@ramajudicial.gov.co"
        em.set_content("Se remite providencia adjunta.")
        em.add_attachment(docx_raw, maintype="application", subtype="octet-stream", filename="Escrito.docx")
        r_eml = adjuntos_actuaciones.extraer_contenido_adjunto(em.as_bytes(), nombre="notificacion.eml")
        self.assertEqual(r_eml["formato"], "eml")
        self.assertIn("Notificacion Auto", r_eml["texto"])
        self.assertIn("MEMORIAL DE SUBSANACION", r_eml["texto"])

    def test_cpnu_con_descarga_y_cache_de_adjuntos_sin_reconsulta(self):
        pdf_raw = _crear_pdf_bytes("AUTO FIJA FECHA DE AUDIENCIA PARA EL 20 DE ENERO")
        descargas_bin = []

        def _fetch_json(url):
            if "/Procesos/Consulta/NumeroRadicacion" in url:
                return {"procesos": [{"idProceso": 555, "llaveProceso": self.rad, "fechaUltimaActuacion": "2026-12-10"}]}
            if "/Proceso/Actuaciones/555" in url:
                return {
                    "actuaciones": [{
                        "idRegActuacion": "REG99",
                        "consActuacion": 9,
                        "fechaActuacion": "2026-12-10",
                        "actuacion": "AUTO FIJA FECHA",
                        "anotacion": "Ver providencia adjunta",
                        "conDocumentos": True,
                    }],
                    "paginacion": {"pagina": 1, "cantidadPaginas": 1},
                }
            if "/Proceso/DocumentosActuacion/REG99" in url:
                return [{"idRegDocumento": "DOC77", "nombre": "AutoFijaFecha.pdf", "descripcion": "Providencia"}]
            return {}

        def _fetch_bytes(url):
            descargas_bin.append(url)
            return pdf_raw

        carpeta_adj = os.path.join(self.tmp.name, "adjuntos")
        res = cpnu_cache.consultar_cpnu_incremental(
            self.rad,
            fetcher_json=_fetch_json,
            fetcher_bytes=_fetch_bytes,
            ruta_db=self.db_path,
            descargar_adjuntos=True,
            guardar_adjuntos_dir=carpeta_adj,
        )
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["adjuntos"]), 1)
        adj = res["adjuntos"][0]
        self.assertEqual(adj["formato"], "pdf")
        self.assertIn("AUTO FIJA FECHA", adj["texto"])
        self.assertTrue(os.path.isfile(adj["ruta_local"]))
        self.assertEqual(len(descargas_bin), 1)
        self.assertEqual([n for n in os.listdir(carpeta_adj) if n.endswith(".tmp")], [])

        # Reprocesar los mismos adjuntos usa caché SQLite sin volver a descargar bytes
        descs = adjuntos_actuaciones.normalizar_documentos_cpnu(
            [{"idRegDocumento": "DOC77", "nombre": "AutoFijaFecha.pdf"}]
        )
        re_ext = adjuntos_actuaciones.procesar_adjuntos_actuacion(
            self.rad, "reg:REG99", descs, fetcher_bytes=_fetch_bytes, ruta_db=self.db_path
        )
        self.assertTrue(re_ext[0]["desde_cache"])
        self.assertEqual(len(descargas_bin), 1)


if __name__ == "__main__":
    unittest.main()
