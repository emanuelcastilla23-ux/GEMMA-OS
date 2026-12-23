import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ui_html


def test_evaluar_aviso_ocr_pendientes_vacio():
    res = ui_html.evaluar_aviso_ocr_pendientes({})
    assert res["mostrar"] is False
    assert res["cantidad"] == 0
    assert res["mensaje"] == ""

    res_cero = ui_html.evaluar_aviso_ocr_pendientes({"pdfs_ocr_pendientes": []})
    assert res_cero["mostrar"] is False
    assert res_cero["cantidad"] == 0


def test_evaluar_aviso_ocr_pendientes_singular_y_plural():
    res1 = ui_html.evaluar_aviso_ocr_pendientes({"pdfs_ocr_pendientes": ["a.pdf"]})
    assert res1["mostrar"] is True
    assert res1["cantidad"] == 1
    assert "1 PDF" in res1["mensaje"]

    res2 = ui_html.evaluar_aviso_ocr_pendientes(
        {"pdfs_ocr_pendientes": ["a.pdf", {"ruta": "b.pdf"}]}
    )
    assert res2["mostrar"] is True
    assert res2["cantidad"] == 2
    assert "2 PDFs" in res2["mensaje"]


def test_reprocesar_pdfs_ocr_pendientes_limpia_completados(tmp_path: Path):
    pdf_ok = tmp_path / "ok.pdf"
    pdf_pend = tmp_path / "pend.pdf"
    pdf_ok.write_bytes(b"%PDF-1.4 ok")
    pdf_pend.write_bytes(b"%PDF-1.4 pend")
    ruta_missing = str(tmp_path / "inexistente.pdf")

    estado_path = tmp_path / "estado_vigilancia.json"
    estado_path.write_text(
        json.dumps(
            {
                "errores_portal": 0,
                "pdfs_ocr_pendientes": [
                    str(pdf_ok),
                    {"ruta": str(pdf_pend)},
                    ruta_missing,
                ],
            }
        ),
        encoding="utf-8",
    )

    llamadas = []

    def fake_extractor(ruta):
        llamadas.append(ruta)
        if ruta == str(pdf_ok):
            return {"texto": "contenido extraido", "ocr_pendiente": False}
        return {"texto": "", "ocr_pendiente": True}

    res = ui_html.reprocesar_pdfs_ocr_pendientes(str(estado_path), extractor=fake_extractor)

    assert res["ok"] is True
    assert res["procesados"] == 1
    assert res["restantes"] == 2
    assert res["omitidos"] == 1
    assert llamadas == [str(pdf_ok), str(pdf_pend)]

    actualizado = json.loads(estado_path.read_text(encoding="utf-8"))
    assert actualizado["pdfs_ocr_pendientes"] == [{"ruta": str(pdf_pend)}, ruta_missing]


def test_reprocesar_pdfs_ocr_pendientes_conserva_en_excepcion(tmp_path: Path):
    pdf_err = tmp_path / "err.pdf"
    pdf_err.write_bytes(b"%PDF-1.4 err")

    estado_path = tmp_path / "estado_vigilancia.json"
    estado_path.write_text(
        json.dumps({"pdfs_ocr_pendientes": [str(pdf_err)]}),
        encoding="utf-8",
    )

    def failing_extractor(_ruta):
        raise RuntimeError("fallo simulado")

    res = ui_html.reprocesar_pdfs_ocr_pendientes(str(estado_path), extractor=failing_extractor)
    assert res["ok"] is True
    assert res["procesados"] == 0
    assert res["restantes"] == 1

    actualizado = json.loads(estado_path.read_text(encoding="utf-8"))
    assert actualizado["pdfs_ocr_pendientes"] == [str(pdf_err)]


def test_reprocesar_pdfs_ocr_merge_concurrente_y_sin_datos_sensibles(tmp_path: Path):
    import revisar_rama
    import vigilancia_rama

    san = revisar_rama._sanitizar_pdfs_ocr_pendientes([
        {
            "radicado": "13001400300120260000100",
            "titulo": "Auto de tramite confidencial",
            "enlace": "https://portal.ejemplo/doc/123",
            "paginas": 12,
            "motivo": "tamano",
            "ruta": "/tmp/cache/doc1.pdf",
        }
    ])
    assert san == [
        {
            "radicado": "13001400300120260000100",
            "paginas": 12,
            "motivo": "tamano",
            "ruta": "/tmp/cache/doc1.pdf",
        }
    ]
    assert "titulo" not in san[0]
    assert "enlace" not in san[0]

    cons = vigilancia_rama.construir_pdfs_ocr_pendientes([
        {
            "radicado": "13001400300120260000100",
            "activo": True,
            "pdfs_ocr_pendientes": [
                {
                    "titulo": "Auto de tramite confidencial",
                    "enlace": "https://portal.ejemplo/doc/123",
                    "paginas": 12,
                    "motivo": "tamano",
                    "ruta": "/tmp/cache/doc1.pdf",
                }
            ],
        }
    ])
    assert cons == [
        {
            "radicado": "13001400300120260000100",
            "paginas": 12,
            "motivo": "tamano",
            "ruta": "/tmp/cache/doc1.pdf",
        }
    ]
    assert "titulo" not in cons[0]
    assert "enlace" not in cons[0]

    pdf_ok = tmp_path / "ok.pdf"
    pdf_nuevo = tmp_path / "nuevo.pdf"
    pdf_ok.write_bytes(b"%PDF-1.4 ok")
    pdf_nuevo.write_bytes(b"%PDF-1.4 nuevo")
    sin_ruta = {"radicado": "13001400300120260000100", "paginas": 3, "motivo": "tamano"}

    estado_path = tmp_path / "estado_vigilancia.json"
    estado_path.write_text(
        json.dumps({"errores_portal": 0, "pdfs_ocr_pendientes": [str(pdf_ok), sin_ruta]}),
        encoding="utf-8",
    )

    def extractor_con_cambio_concurrente(_ruta):
        estado_path.write_text(
            json.dumps(
                {
                    "errores_portal": 0,
                    "campo_nuevo": "ok",
                    "pdfs_ocr_pendientes": [str(pdf_ok), sin_ruta, str(pdf_nuevo)],
                }
            ),
            encoding="utf-8",
        )
        return {"texto": "ok", "ocr_pendiente": False}

    res = ui_html.reprocesar_pdfs_ocr_pendientes(str(estado_path), extractor=extractor_con_cambio_concurrente)
    assert res == {
        "ok": True,
        "procesados": 1,
        "restantes": 1,
        "omitidos": 1,
        "motivos_fallo": [],
    }

    final = json.loads(estado_path.read_text(encoding="utf-8"))
    assert final["campo_nuevo"] == "ok"
    assert final["pdfs_ocr_pendientes"] == [str(pdf_nuevo)]
    assert final["pdfs_ocr_pendientes_count"] == 1
    assert pdf_ok.exists()


def test_reprocesar_pdf_pendiente_real_de_1_a_0_y_borra_temporal(tmp_path: Path):
    import hashlib

    carpeta_ocr = Path(ui_html.__file__).resolve().parent / "runtime" / "ocr_pendientes"
    carpeta_ocr.mkdir(parents=True, exist_ok=True)
    nombre_seguro = hashlib.sha256(b"pendiente_real_test").hexdigest() + ".pdf"
    pdf_pend = carpeta_ocr / nombre_seguro
    pdf_pend.write_bytes(b"%PDF-1.4 contenido simulado")

    estado_path = tmp_path / "estado_vigilancia.json"
    estado_path.write_text(
        json.dumps(
            {
                "errores_portal": 0,
                "pdfs_ocr_pendientes": [
                    {
                        "radicado": "13001400300120260000100",
                        "paginas": 5,
                        "motivo": "tamano",
                        "ruta": str(pdf_pend),
                    }
                ],
                "pdfs_ocr_pendientes_count": 1,
            }
        ),
        encoding="utf-8",
    )

    def extractor_ok(ruta):
        assert ruta == str(pdf_pend)
        return {"texto": "texto ocr extraido", "ocr_pendiente": False}

    res = ui_html.reprocesar_pdfs_ocr_pendientes(str(estado_path), extractor=extractor_ok)
    assert res["ok"] is True
    assert res["procesados"] == 1
    assert res["restantes"] == 0
    assert not pdf_pend.exists()

    final = json.loads(estado_path.read_text(encoding="utf-8"))
    assert final["pdfs_ocr_pendientes"] == []
    assert final["pdfs_ocr_pendientes_count"] == 0


def test_reprocesar_pdfs_ocr_pendientes_timeout_conserva_pendiente(tmp_path: Path):
    import threading
    import ui_html

    pdf_lento = tmp_path / "lento.pdf"
    pdf_ok = tmp_path / "ok.pdf"
    pdf_lento.write_bytes(b"%PDF-1.4\n1 0 obj<<>>endobj\n")
    pdf_ok.write_bytes(b"%PDF-1.4\n1 0 obj<<>>endobj\n")
    estado_path = tmp_path / "estado_vigilancia.json"
    estado_path.write_text(
        json.dumps(
            {
                "pdfs_ocr_pendientes": [
                    {"radicado": "111", "ruta": str(pdf_lento), "motivo": "ocr"},
                    {"radicado": "222", "ruta": str(pdf_ok), "motivo": "ocr"},
                ],
                "pdfs_ocr_pendientes_count": 2,
            }
        ),
        encoding="utf-8",
    )

    ev = threading.Event()

    def extractor_lento(ruta):
        if ruta == str(pdf_lento):
            ev.wait(2)
            return {"texto": "tarde", "ocr_pendiente": False}
        return {"texto": "ok", "ocr_pendiente": False}

    try:
        res = ui_html.reprocesar_pdfs_ocr_pendientes(
            str(estado_path),
            extractor=extractor_lento,
            timeout_segundos=0.2,
        )
    finally:
        ev.set()

    assert res["ok"] is True
    assert res["procesados"] == 1
    assert res["restantes"] == 1
    assert "timeout_ocr" in res["motivos_fallo"]

    final = json.loads(estado_path.read_text(encoding="utf-8"))
    assert len(final["pdfs_ocr_pendientes"]) == 1
    assert final["pdfs_ocr_pendientes"][0]["ruta"] == str(pdf_lento)
    assert final["pdfs_ocr_pendientes_count"] == 1


def test_reproceso_ocr_candado_evita_ejecuciones_solapadas(tmp_path: Path):
    import threading

    pdf = tmp_path / "doc_lock.pdf"
    pdf.write_bytes(b"%PDF-1.4 lock")
    estado_path = tmp_path / "estado_vigilancia.json"
    estado_path.write_text(
        json.dumps({"pdfs_ocr_pendientes": [str(pdf)], "pdfs_ocr_pendientes_count": 1}),
        encoding="utf-8",
    )

    candado = threading.Lock()
    en_extractor = threading.Event()
    liberar = threading.Event()
    resultados = {}

    def extractor_bloqueante(_ruta):
        en_extractor.set()
        liberar.wait(2)
        return {"texto": "ok", "ocr_pendiente": False}

    def run_primero():
        resultados["auto"] = ui_html.reprocesar_pdfs_ocr_pendientes(
            str(estado_path),
            extractor=extractor_bloqueante,
            modo="auto",
            lock=candado,
            fallidos_auto=set(),
        )

    t = threading.Thread(target=run_primero)
    t.start()
    assert en_extractor.wait(2)

    res_solapado = ui_html.reprocesar_pdfs_ocr_pendientes(
        str(estado_path),
        extractor=lambda _r: {"texto": "no_debe_correr", "ocr_pendiente": False},
        modo="manual",
        lock=candado,
        fallidos_auto=set(),
    )
    assert res_solapado["ok"] is False
    assert res_solapado["error"] == "en_proceso"

    liberar.set()
    t.join(timeout=2)
    assert resultados["auto"]["ok"] is True
    assert resultados["auto"]["procesados"] == 1


def test_reproceso_ocr_antibucle_auto_permite_manual(tmp_path: Path):
    import threading

    pdf_fail = tmp_path / "fallido_auto.pdf"
    pdf_fail.write_bytes(b"%PDF-1.4 fail")
    estado_path = tmp_path / "estado_vigilancia.json"
    estado_path.write_text(
        json.dumps({"pdfs_ocr_pendientes": [str(pdf_fail)], "pdfs_ocr_pendientes_count": 1}),
        encoding="utf-8",
    )

    fallidos = set()
    candado = threading.Lock()
    llamadas = []

    def extractor_falla_una_vez(_ruta):
        llamadas.append(len(llamadas) + 1)
        if len(llamadas) == 1:
            raise RuntimeError("error_simulado")
        return {"texto": "ok_manual", "ocr_pendiente": False}

    # 1er intento automático: falla y queda registrado en anti-bucle
    res1 = ui_html.reprocesar_pdfs_ocr_pendientes(
        str(estado_path),
        extractor=extractor_falla_una_vez,
        modo="auto",
        fallidos_auto=fallidos,
        lock=candado,
    )
    assert res1["ok"] is True
    assert res1["procesados"] == 0
    assert res1["restantes"] == 1
    assert "fallido_auto.pdf" in fallidos
    assert len(llamadas) == 1

    # 2do intento automático: debe omitirse sin volver a llamar al extractor
    res2 = ui_html.reprocesar_pdfs_ocr_pendientes(
        str(estado_path),
        extractor=extractor_falla_una_vez,
        modo="auto",
        fallidos_auto=fallidos,
        lock=candado,
    )
    assert res2["ok"] is True
    assert res2["procesados"] == 0
    assert res2["omitidos"] == 1
    assert res2["restantes"] == 1
    assert len(llamadas) == 1

    # Intento manual: sí reintenta y limpia el registro anti-bucle
    res3 = ui_html.reprocesar_pdfs_ocr_pendientes(
        str(estado_path),
        extractor=extractor_falla_una_vez,
        modo="manual",
        fallidos_auto=fallidos,
        lock=candado,
    )
    assert res3["ok"] is True
    assert res3["procesados"] == 1
    assert res3["restantes"] == 0
    assert len(llamadas) == 2
    assert "fallido_auto.pdf" not in fallidos


def test_iniciar_reproceso_ocr_lock_ocupado_emite_feedback():
    class _FakeWin:
        def __init__(self):
            self._ocr_en_proceso = False
            self.llamadas = []

        def _js(self, fn, *args):
            self.llamadas.append((fn, args))

    win = _FakeWin()
    assert ui_html._OCR_REPROCESO_LOCK.acquire(blocking=False)
    try:
        ui_html.HtmlAvatarWindow._iniciar_reproceso_ocr(win, modo="manual")
    finally:
        ui_html._OCR_REPROCESO_LOCK.release()

    assert any(fn == "toast" and "en curso" in args[0].lower() for fn, args in win.llamadas)
    banners = [args[0] for fn, args in win.llamadas if fn == "ocrPendientesAviso"]
    assert banners and banners[-1]["enProceso"] is True
    assert banners[-1]["mostrar"] is True


def test_iniciar_reproceso_ocr_auto_refleja_en_proceso(monkeypatch):
    class _FakeWin:
        def __init__(self):
            self._ocr_en_proceso = False
            self.llamadas = []

        def _js(self, fn, *args):
            self.llamadas.append((fn, args))

    class _NoopThread:
        def __init__(self, target=None, daemon=None, name=None):
            self.name = name

        def start(self):
            pass

    monkeypatch.setattr("threading.Thread", _NoopThread)
    win = _FakeWin()
    ui_html.HtmlAvatarWindow._iniciar_reproceso_ocr(win, modo="auto")
    banners = [args[0] for fn, args in win.llamadas if fn == "ocrPendientesAviso"]
    assert banners and banners[-1]["enProceso"] is True
    assert banners[-1]["mostrar"] is True


def test_ocr_reproceso_fin_refresca_procesos_y_persiste_motivo():
    class _FakeWin:
        def __init__(self):
            self._ocr_en_proceso = True
            self._ultimo_motivo_ocr = ""
            self.llamadas = []

        def _js(self, fn, *args):
            self.llamadas.append((fn, args))

        def _lista_procesos(self):
            return [{"radicado": "123"}]

        def _sincronizar_aviso_vigilancia(self):
            return ui_html.HtmlAvatarWindow._sincronizar_aviso_vigilancia(
                self, {"pdfs_ocr_pendientes": ["pendiente.pdf"]}
            )

    win = _FakeWin()
    ui_html.HtmlAvatarWindow._ocr_reproceso_fin(
        win,
        {
            "ok": True,
            "procesados": 0,
            "restantes": 1,
            "omitidos": 0,
            "motivos_fallo": ["timeout_ocr"],
        },
        modo="manual",
    )

    assert win._ocr_en_proceso is False
    assert win._ultimo_motivo_ocr == "timeout_ocr"
    assert any(fn == "procesos" and args[0] == [{"radicado": "123"}] for fn, args in win.llamadas)
    banners = [args[0] for fn, args in win.llamadas if fn == "ocrPendientesAviso"]
    assert banners and "timeout_ocr" in banners[-1]["mensaje"]
    assert banners[-1]["enProceso"] is False


def test_reprocesar_pdfs_ocr_pasa_max_segundos_ocr(tmp_path: Path, monkeypatch):
    import ocr_pdf_rama

    pdf = tmp_path / "doc_timeout.pdf"
    pdf.write_bytes(b"%PDF-1.4 dummy")
    estado_path = tmp_path / "estado_vigilancia.json"
    estado_path.write_text(
        json.dumps({"pdfs_ocr_pendientes": [str(pdf)], "pdfs_ocr_pendientes_count": 1}),
        encoding="utf-8",
    )

    capturado = {}

    def fake_extraer(ruta, habilitar_ocr=True, saltar_si_excede_paginas=False, max_segundos_ocr=None):
        capturado["ruta"] = ruta
        capturado["habilitar_ocr"] = habilitar_ocr
        capturado["saltar_si_excede_paginas"] = saltar_si_excede_paginas
        capturado["max_segundos_ocr"] = max_segundos_ocr
        return {"texto": "ok", "ocr_pendiente": False}

    monkeypatch.setattr(ocr_pdf_rama, "extraer_texto_pdf", fake_extraer)
    res = ui_html.reprocesar_pdfs_ocr_pendientes(str(estado_path), timeout_segundos=37)
    assert res["ok"] is True
    assert res["procesados"] == 1
    assert capturado["max_segundos_ocr"] == 37
    assert capturado["habilitar_ocr"] is True
    assert capturado["saltar_si_excede_paginas"] is False
