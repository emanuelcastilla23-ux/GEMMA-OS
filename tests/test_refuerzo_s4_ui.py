import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

import ui_html


def _hacer_proc(payload):
    proc = MagicMock()
    salida = ("__VIGILANCIA__" + json.dumps(payload) + "\n").encode("utf-8")
    proc.readAllStandardOutput.return_value = salida
    proc.readAllStandardError.return_value = b""
    proc.exitStatus.return_value = ui_html.QProcess.ExitStatus.NormalExit
    proc.exitCode.return_value = 0
    return proc


def _hacer_ventana(es_manual):
    ventana = ui_html.HtmlAvatarWindow.__new__(ui_html.HtmlAvatarWindow)
    ventana._vig_manual = es_manual
    ventana._vig_proc = None
    ventana._js = MagicMock()
    ventana._lista_procesos = MagicMock(return_value=[])
    ventana._sincronizar_aviso_vigilancia = MagicMock(return_value=None)
    ventana._notificar_sonido_revision = MagicMock()
    return ventana


def test_en_curso_manual_muestra_toast():
    ventana = _hacer_ventana(es_manual=True)
    proc = _hacer_proc({"en_curso": True, "aviso": "Otra copia ya está vigilando"})
    ventana._vig_proc = proc

    ventana._vigilancia_fin(proc)

    toasts = [c.args for c in ventana._js.call_args_list if c.args and c.args[0] == "toast"]
    assert toasts == [("toast", "Otra copia ya está vigilando", "accent")]
    assert ventana._vig_manual is False


def test_en_curso_automatica_no_muestra_toast():
    ventana = _hacer_ventana(es_manual=False)
    proc = _hacer_proc({"en_curso": True, "aviso": "Otra copia ya está vigilando"})
    ventana._vig_proc = proc

    ventana._vigilancia_fin(proc)

    toasts = [c.args for c in ventana._js.call_args_list if c.args and c.args[0] == "toast"]
    assert toasts == []
    assert ventana._vig_manual is False
    ventana._sincronizar_aviso_vigilancia.assert_not_called()
    ventana._js.assert_any_call("procesos", [])


def test_en_curso_manual_sin_aviso_usa_mensaje_por_defecto_y_no_sincroniza():
    ventana = _hacer_ventana(es_manual=True)
    proc = _hacer_proc({"en_curso": True})
    ventana._vig_proc = proc

    ventana._vigilancia_fin(proc)

    toasts = [c.args for c in ventana._js.call_args_list if c.args and c.args[0] == "toast"]
    assert toasts == [("toast", "Otra copia ya está vigilando", "accent")]
    assert ventana._vig_manual is False
    ventana._sincronizar_aviso_vigilancia.assert_not_called()
    ventana._js.assert_any_call("procesos", [])


def test_no_en_curso_manual_ok_sincroniza_y_avisa_sin_novedades():
    ventana = _hacer_ventana(es_manual=True)
    proc = _hacer_proc({"en_curso": False, "ok": True, "errores_portal": 0})
    ventana._vig_proc = proc

    ventana._vigilancia_fin(proc)

    ventana._sincronizar_aviso_vigilancia.assert_called_once()
    toasts = [c.args for c in ventana._js.call_args_list if c.args and c.args[0] == "toast"]
    assert toasts == [("toast", "Revisión terminada: portal verificado sin novedades nuevas", "active")]
    assert ventana._vig_manual is False


def test_sincronizar_aviso_expone_ocr_pendientes_al_frontend():
    ventana = ui_html.HtmlAvatarWindow.__new__(ui_html.HtmlAvatarWindow)
    ventana._js = MagicMock()
    ventana._ultimo_ciclo_no_confirmadas = ""
    ventana._ocr_en_proceso = False

    ventana._sincronizar_aviso_vigilancia({"pdfs_ocr_pendientes": ["/tmp/a.pdf", "/tmp/b.pdf"]})

    llamadas_ocr = [c.args for c in ventana._js.call_args_list if c.args and c.args[0] == "ocrPendientesAviso"]
    assert llamadas_ocr == [
        ("ocrPendientesAviso", {
            "mostrar": True,
            "cantidad": 2,
            "mensaje": "2 PDFs pendientes de OCR manual.",
            "enProceso": False,
        })
    ]


def test_sincronizar_aviso_oculta_ocr_cuando_lista_vacia():
    ventana = ui_html.HtmlAvatarWindow.__new__(ui_html.HtmlAvatarWindow)
    ventana._js = MagicMock()
    ventana._ultimo_ciclo_no_confirmadas = ""
    ventana._ocr_en_proceso = False

    ventana._sincronizar_aviso_vigilancia({"pdfs_ocr_pendientes": []})

    llamadas_ocr = [c.args for c in ventana._js.call_args_list if c.args and c.args[0] == "ocrPendientesAviso"]
    assert llamadas_ocr == [
        ("ocrPendientesAviso", {
            "mostrar": False,
            "cantidad": 0,
            "mensaje": "",
            "enProceso": False,
        })
    ]


def test_reprocesar_ocr_pendientes_con_lista_vacia(tmp_path):
    ruta_est = tmp_path / "estado_vigilancia.json"
    ruta_est.write_text(json.dumps({"pdfs_ocr_pendientes": []}), encoding="utf-8")
    extractor = MagicMock()

    res = ui_html.reprocesar_pdfs_ocr_pendientes(str(ruta_est), extractor=extractor)

    assert res == {"ok": True, "procesados": 0, "restantes": 0, "omitidos": 0}
    extractor.assert_not_called()


def test_reprocesar_ocr_pendientes_actualiza_estado(tmp_path):
    pdf_ok = tmp_path / "ok.pdf"
    pdf_pend = tmp_path / "pend.pdf"
    pdf_ok.write_bytes(b"%PDF-1.4")
    pdf_pend.write_bytes(b"%PDF-1.4")
    ruta_est = tmp_path / "estado_vigilancia.json"
    ruta_est.write_text(
        json.dumps({"pdfs_ocr_pendientes": [str(pdf_ok), str(pdf_pend), str(tmp_path / "no_existe.pdf")]}),
        encoding="utf-8",
    )

    def extractor(ruta):
        return {"ocr_pendiente": ruta == str(pdf_pend)}

    res = ui_html.reprocesar_pdfs_ocr_pendientes(str(ruta_est), extractor=extractor)

    assert res == {
        "ok": True,
        "procesados": 1,
        "restantes": 2,
        "omitidos": 1,
        "motivos_fallo": ["ocr_pendiente", "archivo_no_encontrado"],
    }
    estado = json.loads(ruta_est.read_text(encoding="utf-8"))
    assert estado["pdfs_ocr_pendientes"] == [str(pdf_pend), str(tmp_path / "no_existe.pdf")]


def test_evento_js_ocr_reprocesar_y_fin_emiten_feedback():
    ventana = ui_html.HtmlAvatarWindow.__new__(ui_html.HtmlAvatarWindow)
    ventana._js = MagicMock()
    ventana._sincronizar_aviso_vigilancia = MagicMock()
    ventana._iniciar_reproceso_ocr = MagicMock()
    ventana._lista_procesos = MagicMock(return_value=[])
    ventana._ocr_en_proceso = True

    ventana._al_evento_js({"a": "ocr_reprocesar"})
    ventana._iniciar_reproceso_ocr.assert_called_once()

    ventana._ocr_reproceso_fin({"ok": True, "procesados": 1, "restantes": 0})
    assert ventana._ocr_en_proceso is False
    ventana._sincronizar_aviso_vigilancia.assert_called_once()
    ventana._js.assert_any_call("toast", "OCR completado: 1 procesado(s), 0 pendiente(s).", "accent")

    ventana._ocr_reproceso_fin({"ok": False})
    ventana._js.assert_any_call("toast", "No se pudo completar el reproceso OCR.", "danger")
