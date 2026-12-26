"""Pruebas unitarias de estabilización para Descarga de Providencias, HTTP seguro, QProcess UI y OCR."""

import io
import os
import urllib.request
from types import SimpleNamespace

import pytest

import adjuntos_actuaciones
import descargar_rama
import ocr_pdf_rama
import resiliencia
import revisar_rama
import ui_html


def _pdf_minimo_bytes(tam_extra=600):
    cuerpo = (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] >> endobj\n"
        b"trailer << /Root 1 0 R >>\n%%EOF\n"
    )
    if len(cuerpo) < tam_extra:
        cuerpo = cuerpo + (b"%" + b"A" * (tam_extra - len(cuerpo)) + b"\n")
    return cuerpo


# ---------------------------------------------------------------------------
# 1) descargar_rama.py: escritura atómica, preservación de PDF previo, AbortController y sin estado_rama_tmp.pdf
# ---------------------------------------------------------------------------


def test_descargar_rama_preserva_pdf_previo_ante_html_invalido_y_sin_tmp(tmp_path):
    pdf_previo = _pdf_minimo_bytes(700)
    destino = tmp_path / "auto_vigente.pdf"
    destino.write_bytes(pdf_previo)

    html_error = b"<!DOCTYPE html><html><body>Error 503 portal no disponible</body></html>" * 20
    ok, motivo = descargar_rama.guardar_pdf_atomico(str(destino), html_error)

    assert ok is False
    assert "HTML" in motivo or "PDF" in motivo
    assert destino.read_bytes() == pdf_previo
    sobrantes = [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")]
    assert sobrantes == []


def test_descargar_rama_promover_tmp_invalido_borra_tmp_y_conserva_destino(tmp_path):
    pdf_previo = _pdf_minimo_bytes(750)
    destino = tmp_path / "providencia.pdf"
    destino.write_bytes(pdf_previo)

    tmp_invalido = tmp_path / ".dl_prueba.tmp"
    tmp_invalido.write_bytes(b"<html><body>sesion expirada</body></html>" * 25)

    ok, motivo = descargar_rama.promover_tmp_pdf_atomico(str(tmp_invalido), str(destino))
    assert ok is False
    assert motivo
    assert not tmp_invalido.exists()
    assert destino.read_bytes() == pdf_previo

    tmp_valido = tmp_path / ".dl_valido.tmp"
    pdf_nuevo = _pdf_minimo_bytes(850)
    tmp_valido.write_bytes(pdf_nuevo)
    ok2, motivo2 = descargar_rama.promover_tmp_pdf_atomico(str(tmp_valido), str(destino))
    assert ok2 is True
    assert motivo2 == ""
    assert not tmp_valido.exists()
    assert destino.read_bytes() == pdf_nuevo


def test_descargar_rama_js_fetch_con_abort_controller_y_sin_estado_fijo():
    js = descargar_rama._construir_js_fetch("https://portal.ejemplo/doc.pdf", timeout_ms=30000)
    assert "AbortController" in js
    assert "signal:ctrl.signal" in js
    assert "setTimeout" in js
    assert "clearTimeout" in js
    assert "30000" in js

    fuente = open(descargar_rama.__file__, "r", encoding="utf-8").read()
    assert "estado_rama_tmp.pdf" not in fuente
    assert "TemporaryDirectory" in fuente


# ---------------------------------------------------------------------------
# 2) resiliencia.http_get_bytes + revisar_rama + adjuntos_actuaciones: max_bytes y bloqueo downgrade HTTPS
# ---------------------------------------------------------------------------


class _RespStreamingFalsa:
    def __init__(self, chunks, url="https://portal.ejemplo/doc.pdf", status=200, headers=None):
        self._chunks = list(chunks)
        self._idx = 0
        self.url = url
        self.status = status
        self.headers = headers or {}
        self.lecturas = 0

    def geturl(self):
        return self.url

    def read(self, _n=-1):
        self.lecturas += 1
        if self._idx >= len(self._chunks):
            return b""
        c = self._chunks[self._idx]
        self._idx += 1
        return c

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _OpenerFalso:
    def __init__(self, resp):
        self.resp = resp
        self.llamadas = 0

    def open(self, _req, timeout=None):
        self.llamadas += 1
        return self.resp


def test_http_get_bytes_rechaza_exceso_max_bytes_en_streaming_y_content_length():
    # Streaming: corta al superar 100 bytes sin consumir todos los chunks
    resp = _RespStreamingFalsa([b"A" * 60, b"B" * 60, b"C" * 1000])
    opener = _OpenerFalso(resp)
    with pytest.raises(resiliencia.ErrorResiliencia) as ctx:
        resiliencia.http_get_bytes(
            "https://portal.ejemplo/grande.pdf",
            opener=opener,
            timeout=5.0,
            max_intentos=1,
            max_bytes=100,
        )
    assert "tamaño máximo" in str(ctx.value).lower()
    assert ctx.value.transitorio is False
    assert resp.lecturas == 2

    # Content-Length: rechaza antes de leer el cuerpo
    resp_cl = _RespStreamingFalsa([b"X" * 500], headers={"Content-Length": "500"})
    opener_cl = _OpenerFalso(resp_cl)
    with pytest.raises(resiliencia.ErrorResiliencia):
        resiliencia.http_get_bytes(
            "https://portal.ejemplo/cl.pdf",
            opener=opener_cl,
            timeout=5.0,
            max_intentos=1,
            max_bytes=100,
        )
    assert resp_cl.lecturas == 0


def test_http_get_bytes_bloquea_downgrade_https_inicial_y_redireccion():
    # 1) URL inicial http:// con bloquear_downgrade_https=True
    with pytest.raises(resiliencia.ErrorResiliencia) as ctx_ini:
        resiliencia.http_get_bytes(
            "http://portal.ejemplo/doc.pdf",
            timeout=5.0,
            max_intentos=1,
            bloquear_downgrade_https=True,
        )
    assert "https://" in str(ctx_ini.value).lower()

    # 2) Handler de redirección bloquea https:// -> http://
    handler = resiliencia._RedirectSinDowngradeHTTPS()
    req_orig = urllib.request.Request("https://portal.ejemplo/inicio")
    with pytest.raises(resiliencia.ErrorResiliencia) as ctx_red:
        handler.redirect_request(req_orig, None, 302, "Found", {}, "http://portal.ejemplo/plano.pdf")
    assert "degradación" in str(ctx_red.value).lower() or "insegura" in str(ctx_red.value).lower()

    # 3) Opener simulado que devuelve url final http:// tras pedir https://
    resp_down = _RespStreamingFalsa([b"%PDF-1.4\n"], url="http://portal.ejemplo/downgraded.pdf")
    opener_down = _OpenerFalso(resp_down)
    with pytest.raises(resiliencia.ErrorResiliencia) as ctx_fin:
        resiliencia.http_get_bytes(
            "https://portal.ejemplo/doc.pdf",
            opener=opener_down,
            timeout=5.0,
            max_intentos=1,
            bloquear_downgrade_https=True,
        )
    assert "degradación" in str(ctx_fin.value).lower() or "insegura" in str(ctx_fin.value).lower()


def test_revisar_rama_y_adjuntos_aplican_max_bytes_y_bloqueo_downgrade(monkeypatch):
    # revisar_rama._http_get_bytes rechaza http:// inicial
    with pytest.raises(resiliencia.ErrorResiliencia):
        revisar_rama._http_get_bytes(
            _OpenerFalso(_RespStreamingFalsa([b"ok"])),
            "http://portal.ejemplo/inseguro",
            timeout=5.0,
            reintentos=0,
            sleep_fn=lambda _: None,
        )

    # revisar_rama._http_get_bytes respeta max_bytes
    resp_big = _RespStreamingFalsa([b"Z" * 120, b"Z" * 120])
    with pytest.raises(resiliencia.ErrorResiliencia):
        revisar_rama._http_get_bytes(
            _OpenerFalso(resp_big),
            "https://portal.ejemplo/grande.pdf",
            timeout=5.0,
            reintentos=0,
            sleep_fn=lambda _: None,
            max_bytes=100,
        )

    # adjuntos_actuaciones._http_get_bytes pasa max_bytes y bloquear_downgrade_https=True
    capturado = {}

    def fake_get(url, **kwargs):
        capturado["url"] = url
        capturado["kwargs"] = kwargs
        return b"%PDF-1.4"

    monkeypatch.setattr(adjuntos_actuaciones.resiliencia, "http_get_bytes", fake_get)
    out = adjuntos_actuaciones._http_get_bytes("https://portal.ejemplo/adjunto.pdf", timeout=10)
    assert out == b"%PDF-1.4"
    assert capturado["kwargs"]["max_bytes"] == adjuntos_actuaciones.MAX_BYTES_ADJUNTO
    assert capturado["kwargs"]["bloquear_downgrade_https"] is True


# ---------------------------------------------------------------------------
# 3) ui_html.py: guardia anti-reentrada, errorOccurred y timeout en _descargar_providencia
# ---------------------------------------------------------------------------


class _SignalFalsa:
    def __init__(self):
        self._cbs = []

    def connect(self, cb):
        self._cbs.append(cb)

    def emit(self, *args):
        for cb in list(self._cbs):
            cb(*args)


class _QProcessFalso:
    ProcessState = ui_html.QProcess.ProcessState
    ProcessError = ui_html.QProcess.ProcessError

    def __init__(self, _parent=None):
        self.finished = _SignalFalsa()
        self.errorOccurred = _SignalFalsa()
        self._state = self.ProcessState.NotRunning
        self.started_args = None
        self.terminated = False
        self.killed = False
        self._err_str = "Fallo simulado de arranque"

    def setProcessEnvironment(self, _env):
        pass

    def setWorkingDirectory(self, _wd):
        pass

    def state(self):
        return self._state

    def start(self, exe, args):
        self.started_args = (exe, args)
        self._state = self.ProcessState.Running

    def terminate(self):
        self.terminated = True

    def waitForFinished(self, _ms=0):
        return False

    def kill(self):
        self.killed = True
        self._state = self.ProcessState.NotRunning

    def errorString(self):
        return self._err_str

    def readAllStandardOutput(self):
        return b""


class _QTimerFalso:
    def __init__(self, _parent=None):
        self.timeout = _SignalFalsa()
        self.single_shot = False
        self.interval_ms = None
        self.activo = False

    def setSingleShot(self, val):
        self.single_shot = bool(val)

    def start(self, ms):
        self.interval_ms = ms
        self.activo = True

    def stop(self):
        self.activo = False


class _VentanaStub:
    def __init__(self):
        self._rad_original = {"11001310300120240000100": "11001-31-03-001-2024-00001-00"}
        self._proc_descarga = None
        self._timer_descarga = None
        self.mensajes = []

    def append_assistant(self, msg, source=""):
        self.mensajes.append((source, msg))


def test_ui_html_descargar_providencia_antireentrada_error_y_timeout(monkeypatch):
    procs = []
    timers = []

    class _ProcRegistrado(_QProcessFalso):
        def __init__(self, parent=None):
            super().__init__(parent)
            procs.append(self)

    class _TimerRegistrado(_QTimerFalso):
        def __init__(self, parent=None):
            super().__init__(parent)
            timers.append(self)

    monkeypatch.setattr(ui_html, "QProcess", _ProcRegistrado)
    monkeypatch.setattr(ui_html, "QTimer", _TimerRegistrado)
    monkeypatch.setattr(ui_html, "_TIMEOUT_DESCARGA_PROVIDENCIA_MS", 5000)

    win = _VentanaStub()
    fn = ui_html.HtmlAvatarWindow._descargar_providencia

    # 1) Primera llamada inicia proceso + timer
    fn(win, "11001310300120240000100")
    assert len(procs) == 1
    assert win._proc_descarga is procs[0]
    assert timers[0].activo is True and timers[0].interval_ms == 5000

    # 2) Guardia anti-reentrada mientras sigue Running
    fn(win, "11001310300120240000100")
    assert len(procs) == 1
    assert win._proc_descarga is procs[0]
    assert any("en curso" in m.lower() for _, m in win.mensajes)

    # 3) errorOccurred informa error claro en español y limpia estado
    procs[0].errorOccurred.emit(ui_html.QProcess.ProcessError.FailedToStart)
    assert win._proc_descarga is None
    assert win._timer_descarga is None
    assert timers[0].activo is False
    assert any("no se pudo iniciar" in m.lower() for _, m in win.mensajes)

    # 4) Nueva descarga tras limpiar estado -> dispara timeout y mata proceso colgado
    fn(win, "11001310300120240000100")
    assert len(procs) == 2
    assert win._proc_descarga is procs[1]
    timers[1].timeout.emit()
    assert procs[1].terminated is True
    assert procs[1].killed is True
    assert win._proc_descarga is None
    assert win._timer_descarga is None
    assert any("tiempo máximo" in m.lower() for _, m in win.mensajes)


# ---------------------------------------------------------------------------
# 4) ocr_pdf_rama.py: propagación de ocr_omitido_motivo y traza sanitizada en stderr
# ---------------------------------------------------------------------------


def test_ocr_pdf_rama_propaga_falta_tesseract_en_pymupdf(monkeypatch, capsys):
    pdf_raw = _pdf_minimo_bytes(600)
    monkeypatch.setattr(ocr_pdf_rama.shutil, "which", lambda _cmd: None)

    res = ocr_pdf_rama.extraer_texto_pdf(pdf_raw, habilitar_ocr=True)
    err_txt = capsys.readouterr().err

    assert res["ocr_omitido_motivo"] == "falta_tesseract"
    assert res["ocr_pendiente"] is True
    assert "falta_tesseract" in err_txt
    for clave in ("texto", "paginas", "paginas_embebido", "paginas_ocr", "ocr_aplicado", "es_escaneado", "metodo", "ocr_pendiente", "ocr_omitido_motivo"):
        assert clave in res


def test_ocr_pdf_rama_propaga_falta_pdftoppm_y_error_paginas_en_cli(monkeypatch, capsys):
    pdf_raw = _pdf_minimo_bytes(600)
    monkeypatch.setattr(ocr_pdf_rama, "_extraer_con_pymupdf", lambda *a, **k: None)
    monkeypatch.setattr(ocr_pdf_rama, "_contar_paginas_cli", lambda *a, **k: 1)

    # Sin pdftoppm pero con tesseract presente
    monkeypatch.setattr(
        ocr_pdf_rama.shutil,
        "which",
        lambda cmd: "/usr/bin/tesseract" if cmd == "tesseract" else None,
    )
    res_ppm = ocr_pdf_rama.extraer_texto_pdf(pdf_raw, habilitar_ocr=True)
    err_ppm = capsys.readouterr().err
    assert res_ppm["ocr_omitido_motivo"] == "falta_pdftoppm"
    assert res_ppm["ocr_pendiente"] is True
    assert "falta_pdftoppm" in err_ppm

    # Fallo en ejecución de páginas OCR
    monkeypatch.setattr(ocr_pdf_rama.shutil, "which", lambda cmd: f"/usr/bin/{cmd}")
    monkeypatch.setattr(ocr_pdf_rama, "_idioma_tesseract", lambda _b: "spa")
    monkeypatch.setattr(
        ocr_pdf_rama.resiliencia,
        "ejecutar_proceso_auxiliar",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("fallo simulado pdftoppm")),
    )
    res_err = ocr_pdf_rama.extraer_texto_pdf(pdf_raw, habilitar_ocr=True)
    err_pg = capsys.readouterr().err
    assert res_err["ocr_omitido_motivo"] == "error_ocr_paginas"
    assert res_err["ocr_pendiente"] is True
    assert "error_ocr_paginas" in err_pg
