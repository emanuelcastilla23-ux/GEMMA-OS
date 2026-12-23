from datetime import datetime, timedelta
import json
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import descargar_rama
import ui_html
import vigilancia_fondo


def test_rechaza_html_mayor_500b_disfrazado_de_pdf(tmp_path):
    html_fake = b"<!DOCTYPE html><html><head><title>Error</title></head><body>" + (b"x" * 700) + b"</body></html>"
    assert len(html_fake) > 500

    ok_bytes, motivo_bytes = descargar_rama.validar_bytes_pdf(html_fake)
    assert ok_bytes is False
    assert "HTML" in motivo_bytes

    ruta = tmp_path / "falso.pdf"
    ruta.write_bytes(html_fake)
    ok_file, motivo_file = descargar_rama.validar_archivo_pdf(str(ruta))
    assert ok_file is False
    assert "HTML" in motivo_file


def test_rechaza_binario_sin_encabezado_pdf_y_acepta_pdf_con_whitespace(tmp_path):
    basura = b"NOT_A_PDF_" + (b"0" * 700)
    ok_bad, motivo_bad = descargar_rama.validar_bytes_pdf(basura)
    assert ok_bad is False
    assert "%PDF-" in motivo_bad

    pdf_ws = b"  \r\n\t%PDF-1.7\n" + (b"a" * 700)
    ok_ws, motivo_ws = descargar_rama.validar_bytes_pdf(pdf_ws)
    assert ok_ws is True
    assert motivo_ws == ""

    ruta_ok = tmp_path / "valido.pdf"
    ruta_ok.write_bytes(pdf_ws)
    assert descargar_rama.validar_archivo_pdf(str(ruta_ok)) == (True, "")


def test_acepta_pdf_con_bom_y_encabezado_desplazado_en_primeros_1024_bytes(tmp_path):
    pdf_bom = b"\xef\xbb\xbf" + (b"\x00" * 120) + b"%PDF-1.7\n" + (b"a" * 700)
    assert descargar_rama.validar_bytes_pdf(pdf_bom) == (True, "")

    ruta_bom = tmp_path / "bom.pdf"
    ruta_bom.write_bytes(pdf_bom)
    assert descargar_rama.validar_archivo_pdf(str(ruta_bom)) == (True, "")

    pdf_tarde = (b"\x00" * 1100) + b"%PDF-1.7\n" + (b"a" * 700)
    ok_tarde, motivo_tarde = descargar_rama.validar_bytes_pdf(pdf_tarde)
    assert ok_tarde is False
    assert "%PDF-" in motivo_tarde

    html_con_marca = b"<!DOCTYPE html><html><body>Error %PDF-1.7" + (b"x" * 700) + b"</body></html>"
    ok_html, motivo_html = descargar_rama.validar_bytes_pdf(html_con_marca)
    assert ok_html is False
    assert "HTML" in motivo_html


def test_al_bajar_auto_no_borra_pdf_previo_valido_cuando_ok_false(tmp_path):
    pdf_previo = b"%PDF-1.4\n" + (b"previo" * 120)
    ruta_final = tmp_path / "cliente_prueba_2026-12-20_auto_2026-00012.pdf"
    ruta_final.write_bytes(pdf_previo)

    # Ejecuta el cierre real `al_bajar_auto(False)` extraído desde `descargar_rama.navegar_y_descargar_auto`
    ns = {
        "os": descargar_rama.os,
        "validar_archivo_pdf": descargar_rama.validar_archivo_pdf,
        "ruta_final": str(ruta_final),
        "mejor_doc": {"nombre": "AUTO_2026-00012.pdf"},
        "errores": [],
        "terminar": lambda msg: ns["errores"].append(msg),
    }
    fuente = Path(descargar_rama.__file__).read_text(encoding="utf-8")
    ini = fuente.index("        def al_bajar_auto(ok):")
    fin = fuente.index("\n        bajar_archivo(mejor_doc", ini)
    bloque = "\n".join(ln[8:] for ln in fuente[ini:fin].splitlines())
    exec(bloque, ns)
    ns["al_bajar_auto"](False)

    assert ruta_final.exists()
    assert ruta_final.read_bytes() == pdf_previo
    assert ns["errores"] and "no entregó un PDF válido" in ns["errores"][0]


def test_detecta_ultima_revision_atrasada_y_fallos_repetidos():
    ahora = datetime(2026, 12, 23, 12, 0, 0)
    hace_25h = (ahora - timedelta(hours=25)).strftime("%Y-%m-%d %H:%M:%S")
    hace_2h = (ahora - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")

    res_atraso = vigilancia_fondo.evaluar_atraso_vigilancia(
        {"ultima_revision": hace_25h}, umbral_horas=24, ahora=ahora
    )
    assert res_atraso["atrasada"] is True
    assert res_atraso["horas_atraso"] >= 25.0
    assert "Vigilancia atrasada" in res_atraso["mensaje"]

    res_ok = vigilancia_fondo.evaluar_atraso_vigilancia(
        {"ultima_revision": hace_2h}, umbral_horas=24, ahora=ahora
    )
    assert res_ok["atrasada"] is False
    assert res_ok["mensaje"] == ""

    res_fallos = vigilancia_fondo.evaluar_atraso_vigilancia(
        {"ultima_revision": hace_2h, "fallos_consecutivos_fondo": 3},
        umbral_horas=24,
        ahora=ahora,
    )
    assert res_fallos["atrasada"] is True
    assert "3 fallos consecutivos" in res_fallos["mensaje"]

    aviso_ui = ui_html.evaluar_aviso_atraso_vigilancia(
        {"ultima_revision": hace_25h}, "", umbral_horas=24, ahora=ahora
    )
    assert aviso_ui["mostrar"] is True
    assert aviso_ui["atrasada"] is True
    assert aviso_ui["emitir_toast"] is True

    aviso_ui_rep = ui_html.evaluar_aviso_atraso_vigilancia(
        {"ultima_revision": hace_25h}, aviso_ui["ciclo_id"], umbral_horas=24, ahora=ahora
    )
    assert aviso_ui_rep["emitir_toast"] is False


def test_vigilancia_fondo_main_emite_aviso_atraso_sin_romper_notificar_false(tmp_path, capsys):
    ruta_est = tmp_path / "estado_vigilancia.json"
    hace_30h = (datetime.now() - timedelta(hours=30)).strftime("%Y-%m-%d %H:%M:%S")
    estado_fake = {
        "revisar_ok": True,
        "ultima_revision": hace_30h,
        "en_curso": False,
        "hallazgos_nuevos": [],
        "resumen_excel": {"errores_portal": 0},
        "procesos_activos": 1,
    }
    with mock.patch.object(vigilancia_fondo.vr, "RUTA_ESTADO", str(ruta_est)), \
         mock.patch.object(vigilancia_fondo.vr, "ciclo_vigilancia", return_value=estado_fake) as m_ciclo, \
         mock.patch.object(vigilancia_fondo.vr, "_notificar_escritorio") as m_notif:
        rc = vigilancia_fondo.main()

    assert rc == 0
    m_ciclo.assert_called_once_with(notificar=False)
    m_notif.assert_called_once()
    out = capsys.readouterr().out
    linea_vig = next(ln for ln in out.splitlines() if ln.startswith("__VIGILANCIA__"))
    payload = json.loads(linea_vig[len("__VIGILANCIA__"):])
    assert payload["atrasada"] is True
    assert payload["fallos_consecutivos_fondo"] == 0
    assert "Vigilancia atrasada" in payload["aviso_atraso"]


def test_persiste_fallos_consecutivos_fondo_y_resetea_tras_exito(tmp_path, capsys):
    ruta_est = tmp_path / "estado_vigilancia.json"
    ahora_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ruta_est.write_text(json.dumps({"ultima_revision": ahora_str}), encoding="utf-8")

    with mock.patch.object(vigilancia_fondo.vr, "RUTA_ESTADO", str(ruta_est)), \
         mock.patch.object(vigilancia_fondo.vr, "ciclo_vigilancia", side_effect=RuntimeError("sin red")), \
         mock.patch.object(vigilancia_fondo.vr, "_notificar_escritorio") as m_notif:
        for esperado in (1, 2, 3):
            rc = vigilancia_fondo.main()
            assert rc == 1
            out = capsys.readouterr().out
            linea = next(ln for ln in out.splitlines() if ln.startswith("__VIGILANCIA__"))
            payload = json.loads(linea[len("__VIGILANCIA__"):])
            assert payload["fallos_consecutivos_fondo"] == esperado
            persistido = json.loads(ruta_est.read_text(encoding="utf-8"))
            assert persistido["fallos_consecutivos_fondo"] == esperado
        assert m_notif.call_count == 1

    estado_ok = {
        "revisar_ok": True,
        "ultima_revision": ahora_str,
        "en_curso": False,
        "hallazgos_nuevos": [],
        "resumen_excel": {"errores_portal": 0},
        "procesos_activos": 1,
    }
    with mock.patch.object(vigilancia_fondo.vr, "RUTA_ESTADO", str(ruta_est)), \
         mock.patch.object(vigilancia_fondo.vr, "ciclo_vigilancia", return_value=estado_ok), \
         mock.patch.object(vigilancia_fondo.vr, "_notificar_escritorio"):
        rc_ok = vigilancia_fondo.main()

    assert rc_ok == 0
    out_ok = capsys.readouterr().out
    linea_ok = next(ln for ln in out_ok.splitlines() if ln.startswith("__VIGILANCIA__"))
    payload_ok = json.loads(linea_ok[len("__VIGILANCIA__"):])
    assert payload_ok["fallos_consecutivos_fondo"] == 0
    assert json.loads(ruta_est.read_text(encoding="utf-8"))["fallos_consecutivos_fondo"] == 0


def test_cooldown_notificacion_atraso_evita_spam_sin_red(tmp_path):
    ruta_est = tmp_path / "estado_vigilancia.json"
    t0 = datetime(2026, 12, 23, 10, 0, 0)
    with mock.patch.object(vigilancia_fondo.vr, "RUTA_ESTADO", str(ruta_est)), \
         mock.patch.object(vigilancia_fondo.vr, "_notificar_escritorio") as m_notif:
        assert vigilancia_fondo._notificar_atraso("Vigilancia atrasada", ahora=t0) is True
        assert vigilancia_fondo._notificar_atraso("Vigilancia atrasada", ahora=t0 + timedelta(minutes=30)) is False
        assert vigilancia_fondo._notificar_atraso("Vigilancia atrasada", ahora=t0 + timedelta(hours=5)) is False
        assert vigilancia_fondo._notificar_atraso("Vigilancia atrasada", ahora=t0 + timedelta(hours=6, minutes=1)) is True
        assert m_notif.call_count == 2
