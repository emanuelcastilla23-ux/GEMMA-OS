import io
import json
import os
import socket
import stat
import subprocess
import sys
import threading
import time
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import aprendizaje_autonomo
import bitacora_consultorio
import bitacora_ejecucion
import degradacion_servicios
import descargar_rama
import gestion_radicados
import resiliencia
import revisar_rama
import terminos_rama
import ui_html
import vigilancia_rama


RAD_EXITO = "13001311000720260010100"
RAD_LENTO = "13001311000720260010200"
RAD_TIMEOUT = "13001311000720260010300"
RAD_FALLOS = "13001311000720260010400"


def _aislar_entorno_qt(tmp_path):
    runtime = tmp_path / "runtime_qt"
    runtime.mkdir(exist_ok=True)
    runtime.chmod(stat.S_IRWXU)
    env = os.environ.copy()
    env.update(
        {
            "QT_QPA_PLATFORM": "offscreen",
            "QTWEBENGINE_DISABLE_SANDBOX": "1",
            "XDG_RUNTIME_DIR": str(runtime),
            "AGENTMEMORY_NO_AUTOSTART": "1",
            "PYTHONPATH": str(ROOT),
        }
    )
    return env


def _preparar_sandbox_vigilancia(tmp_path, monkeypatch, procesos_iniciales):
    ruta_rad = tmp_path / "radicados.json"
    ruta_rad.write_text(
        json.dumps(
            {
                "fecha_inicio_global": "2026-12-01",
                "procesos": procesos_iniciales,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    ruta_term = tmp_path / "terminos.json"
    ruta_term.write_text(json.dumps({"terminos": []}), encoding="utf-8")
    ruta_estado = tmp_path / "estado_vigilancia.json"
    ruta_alerta = tmp_path / "alerta_rama_pendiente.txt"
    ruta_lock = tmp_path / ".vigilancia.lock"
    ruta_bitacora = tmp_path / "bitacora_ejecucion.jsonl"
    carpeta_inf = tmp_path / "Informes_Rama"

    monkeypatch.setattr(vigilancia_rama, "RUTA_JSON", str(ruta_rad))
    monkeypatch.setattr(vigilancia_rama, "RUTA_ESTADO", str(ruta_estado))
    monkeypatch.setattr(vigilancia_rama, "RUTA_ALERTA", str(ruta_alerta))
    monkeypatch.setattr(vigilancia_rama, "RUTA_LOCK", str(ruta_lock))
    monkeypatch.setattr(vigilancia_rama, "CARPETA_INFORMES", str(carpeta_inf))
    monkeypatch.setattr(revisar_rama, "RUTA_JSON", str(ruta_rad))
    monkeypatch.setattr(revisar_rama, "RUTA_LOCK_REVISION", str(tmp_path / ".revisar_rama.lock"))
    monkeypatch.setattr(gestion_radicados, "RUTA_JSON", str(ruta_rad))
    monkeypatch.setattr(terminos_rama, "RUTA_JSON", str(ruta_rad))
    monkeypatch.setattr(terminos_rama, "RUTA_TERMINOS", str(ruta_term))
    monkeypatch.setattr(terminos_rama, "CARPETA_SALIDA", str(tmp_path))
    monkeypatch.setattr(terminos_rama, "RUTA_XLSX", str(tmp_path / "Control_Terminos.xlsx"))
    monkeypatch.setattr(bitacora_consultorio, "CARPETA_BITACORA", str(tmp_path / "Bitacora"))
    monkeypatch.setattr(bitacora_consultorio, "RUTA_LOG", str(tmp_path / "Bitacora" / "bitacora_gestion.json"))
    monkeypatch.setattr(aprendizaje_autonomo, "registrar_resultado_procesos", lambda **kw: None)
    monkeypatch.setattr(vigilancia_rama, "_abrir_excel_si_escritorio", lambda *a, **kw: None)
    monkeypatch.setenv(degradacion_servicios.ENV_RUTA_CHECKPOINTS, str(tmp_path / "estado_degradado.json"))
    monkeypatch.setenv(bitacora_ejecucion.ENV_BITACORA_RUTA, str(ruta_bitacora))
    return {
        "radicados": ruta_rad,
        "estado": ruta_estado,
        "alerta": ruta_alerta,
        "lock": ruta_lock,
        "bitacora": ruta_bitacora,
    }


class _RespSimulada(io.BytesIO):
    def __init__(self, body: bytes, status: int = 200):
        super().__init__(body)
        self.status = status
        self.code = status
        self.headers = {}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


def test_http_get_bytes_timeout_90s_y_esperas_crecientes_2_5_10(monkeypatch):
    monkeypatch.delenv(revisar_rama.ENV_RETRY_MS, raising=False)
    monkeypatch.delenv(revisar_rama.ENV_TIMEOUT_BUSQUEDA_MS, raising=False)

    assert revisar_rama.TIMEOUT_MAX_PORTAL_S == 90
    assert revisar_rama._timeout_busqueda_ms() == 90000
    assert revisar_rama._espera_reintento_ms(1) == 2000
    assert revisar_rama._espera_reintento_ms(2) == 5000
    assert revisar_rama._espera_reintento_ms(3) == 10000

    # 1) Éxito inmediato con timeout=90s por defecto
    timeouts_vistos = []

    class OpenerExito:
        def open(self, req, timeout=None):
            timeouts_vistos.append(timeout)
            return _RespSimulada(b"<html>ok</html>", status=200)

    raw_ok = revisar_rama._http_get_bytes(OpenerExito(), "https://portal.simulado/inicio")
    assert raw_ok == b"<html>ok</html>"
    assert timeouts_vistos == [90.0]

    # 2) Respuesta lenta tras 3 fallos transitorios: reintenta con esperas exactas 2, 5, 10 s y logra éxito
    esperas_lento = []
    intentos_lento = {"n": 0}

    class OpenerLentoRecupera:
        def open(self, req, timeout=None):
            intentos_lento["n"] += 1
            assert timeout == 90.0
            if intentos_lento["n"] <= 3:
                err = urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", {}, None)
                err.close()
                raise err
            return _RespSimulada(b"<html>lento_ok</html>", status=200)

    raw_lento = revisar_rama._http_get_bytes(
        OpenerLentoRecupera(),
        "https://portal.simulado/lento",
        sleep_fn=esperas_lento.append,
    )
    assert raw_lento == b"<html>lento_ok</html>"
    assert intentos_lento["n"] == 4
    assert esperas_lento == [2.0, 5.0, 10.0]

    # 3) Timeout persistente: agota intento inicial + 3 reintentos (2, 5, 10 s) y lanza ErrorServicioTimeout
    esperas_to = []
    intentos_to = {"n": 0}

    class OpenerTimeout:
        def open(self, req, timeout=None):
            intentos_to["n"] += 1
            raise socket.timeout("portal excedio 90s")

    with pytest.raises(resiliencia.ErrorServicioTimeout) as exc_info:
        revisar_rama._http_get_bytes(
            OpenerTimeout(),
            "https://portal.simulado/timeout",
            sleep_fn=esperas_to.append,
        )
    assert exc_info.value.es_timeout is True
    assert intentos_to["n"] == 4
    assert esperas_to == [2.0, 5.0, 10.0]


def test_maximo_2_consultas_simultaneas_contra_rama_en_http():
    lock_m = threading.Lock()
    estado_conc = {"activas": 0, "pico": 0}

    class OpenerConcurrente:
        def open(self, req, timeout=None):
            with lock_m:
                estado_conc["activas"] += 1
                if estado_conc["activas"] > estado_conc["pico"]:
                    estado_conc["pico"] = estado_conc["activas"]
            try:
                time.sleep(0.12)
                return _RespSimulada(b"ok", status=200)
            finally:
                with lock_m:
                    estado_conc["activas"] -= 1

    opener = OpenerConcurrente()
    errores = []

    def _trabajador(i):
        try:
            res = revisar_rama._http_get_bytes(opener, f"https://portal.simulado/q/{i}")
            assert res == b"ok"
        except Exception as exc:
            errores.append(exc)

    hilos = [threading.Thread(target=_trabajador, args=(i,)) for i in range(6)]
    for h in hilos:
        h.start()
    for h in hilos:
        h.join(timeout=5)

    assert errores == []
    assert estado_conc["pico"] == 2


def test_busquedas_simuladas_exito_lento_timeout_concurrencia_max_2_y_bitacora(tmp_path):
    lock_srv = threading.Lock()
    metricas_srv = {"activas": 0, "pico": 0}

    def _html_resultados(items_html, total):
        return (
            "<!DOCTYPE html><html lang='es'><head><meta charset='utf-8'><title>Publicaciones</title></head>"
            f"<body><h1>Publicaciones Procesales</h1><input type='search'/><p>{total} resultados</p>"
            f"<ul class='search-results-list'>{items_html}</ul></body></html>"
        ).encode("utf-8")

    class HandlerSimulado(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_GET(self):
            with lock_srv:
                metricas_srv["activas"] += 1
                if metricas_srv["activas"] > metricas_srv["pico"]:
                    metricas_srv["pico"] = metricas_srv["activas"]
            try:
                if RAD_LENTO in self.path:
                    time.sleep(0.45)
                    cuerpo = _html_resultados(
                        f"<li class='list-group-item'><a href='http://127.0.0.1/doc2'>AUTO LENTO</a>"
                        f" Radicado {RAD_LENTO} CASO DOS el día 15 Dic 2026</li>",
                        1,
                    )
                elif RAD_TIMEOUT in self.path or "2026-00103" in self.path:
                    time.sleep(1.90)
                    cuerpo = _html_resultados("", 0)
                elif RAD_EXITO in self.path:
                    time.sleep(0.12)
                    cuerpo = _html_resultados(
                        f"<li class='list-group-item'><a href='http://127.0.0.1/doc1'>AUTO EXITO</a>"
                        f" Radicado {RAD_EXITO} CASO UNO el día 16 Dic 2026</li>",
                        1,
                    )
                else:
                    time.sleep(0.12)
                    cuerpo = _html_resultados("", 0)

                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                try:
                    self.wfile.write(cuerpo)
                except BrokenPipeError:
                    pass
            finally:
                with lock_srv:
                    metricas_srv["activas"] -= 1

    server = ThreadingHTTPServer(("127.0.0.1", 0), HandlerSimulado)
    hilo_srv = threading.Thread(target=server.serve_forever, daemon=True)
    hilo_srv.start()
    ruta_bitacora = tmp_path / "bitacora_test.jsonl"
    try:
        env = _aislar_entorno_qt(tmp_path)
        env["RAMA_URL_TEST"] = f"http://127.0.0.1:{server.server_port}/search?q="
        env["GEMMA_RAMA_RETRY_MS"] = "30"
        env["GEMMA_RAMA_TIMEOUT_BUSQUEDA_MS"] = "1350"
        env["GEMMA_BITACORA_EJECUCION"] = str(ruta_bitacora)

        codigo = f"""
import json, revisar_rama
revisar_rama.consultar_corto_portal_acotado = lambda *a, **kw: {{"soportado": False}}
procesos = [
    {{"radicado": "{RAD_EXITO}", "nombre": "CASO SINTETICO UNO", "despacho": "JUZGADO 07 DE FAMILIA DE CARTAGENA", "formato": "largo"}},
    {{"radicado": "{RAD_LENTO}", "nombre": "CASO SINTETICO DOS", "despacho": "JUZGADO 07 DE FAMILIA DE CARTAGENA", "formato": "largo"}},
    {{"radicado": "{RAD_TIMEOUT}", "nombre": "CASO SINTETICO TIMEOUT", "despacho": "JUZGADO 07 DE FAMILIA DE CARTAGENA", "formato": "largo"}},
    {{"radicado": "{RAD_FALLOS}", "nombre": "CASO SINTETICO CERO", "despacho": "JUZGADO 07 DE FAMILIA DE CARTAGENA", "formato": "largo"}},
]
res = revisar_rama.consultar_todos(procesos, incluir_revision_despacho=False)
print(json.dumps(res, ensure_ascii=False))
"""
        proc = subprocess.run(
            [sys.executable, "-c", codigo],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert proc.returncode == 0, f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
        res = json.loads(proc.stdout.strip().splitlines()[-1])
    finally:
        server.shutdown()
        server.server_close()

    assert res[RAD_EXITO]["estado"] == "ok_con_resultados"
    assert res[RAD_LENTO]["estado"] == "ok_con_resultados"
    assert res[RAD_TIMEOUT]["estado"] == "error_portal"
    assert res[RAD_FALLOS]["estado"] == "ok_sin_resultados"
    assert 1 <= metricas_srv["pico"] <= 2

    entradas = [
        e for e in bitacora_ejecucion.leer_entradas(ruta=str(ruta_bitacora))
        if e.get("modulo") == "revisar_rama" and e.get("evento") == "consulta_rama"
    ]
    assert len(entradas) == 8
    por_proc_fase = {(e["contexto"]["proceso"], e["contexto"]["fase"]): e["contexto"] for e in entradas}
    nombres_esperados = {
        "CASO SINTETICO UNO",
        "CASO SINTETICO DOS",
        "CASO SINTETICO TIMEOUT",
        "CASO SINTETICO CERO",
    }
    assert set(por_proc_fase.keys()) == {(n, f) for n in nombres_esperados for f in ("largo", "corto")}
    for (nombre_p, fase_p), ctx in por_proc_fase.items():
        for campo in ("inicio", "fin", "segundos", "proceso", "fase", "resultado"):
            assert campo in ctx, f"Falta {campo} en bitácora de {nombre_p}/{fase_p}"
        assert ctx["inicio"]
        assert ctx["fin"]
        assert isinstance(ctx["segundos"], (int, float)) and ctx["segundos"] >= 0.0
        assert ctx["fase"] == fase_p
    assert por_proc_fase[("CASO SINTETICO UNO", "largo")]["resultado"] == "ok_con_resultados"
    assert por_proc_fase[("CASO SINTETICO DOS", "largo")]["resultado"] == "ok_con_resultados"
    assert por_proc_fase[("CASO SINTETICO TIMEOUT", "largo")]["resultado"] == "timeout"
    assert por_proc_fase[("CASO SINTETICO TIMEOUT", "corto")]["resultado"] == "timeout"
    assert por_proc_fase[("CASO SINTETICO CERO", "largo")]["resultado"] == "ok_sin_resultados"


def test_tres_fallos_para_sin_confirmar_reintentos_2_y_5_min_y_alerta_con_desde(tmp_path, monkeypatch):
    rutas = _preparar_sandbox_vigilancia(
        tmp_path,
        monkeypatch,
        [
            {
                "radicado": RAD_EXITO,
                "nombre": "EXPEDIENTE SINTETICO ALFA",
                "despacho": "JUZGADO 01 CIVIL DE PRUEBA",
                "activo": True,
                "ultima_verificacion": "2026-12-20 16:30",
                "novedades": [],
                "historial_portal": [],
            },
            {
                "radicado": RAD_FALLOS,
                "nombre": "EXPEDIENTE SINTETICO BETA",
                "despacho": "JUZGADO 02 CIVIL DE PRUEBA",
                "activo": True,
                "ultima_verificacion": "2026-12-19 11:15",
                "novedades": [],
                "historial_portal": [],
            },
        ],
    )
    notificaciones = []
    monkeypatch.setattr(vigilancia_rama, "_notificar_escritorio", lambda t, c: notificaciones.append((t, c)))

    esperas_ciclo_1 = []
    intentos_por_rad = {RAD_EXITO: 0, RAD_FALLOS: 0}
    horas_simuladas = iter(["2026-12-21 09:00", "2026-12-21 09:02", "2026-12-21 09:07"])

    def fake_script_ciclo(nombre_script, args=None, timeout=240, deadline_pared=None):
        assert nombre_script == "revisar_rama.py"
        hora_actual = next(horas_simuladas)
        args = list(args or [])
        if "--radicados" in args:
            rads_consulta = [r.strip() for r in args[args.index("--radicados") + 1].split(",") if r.strip()]
        else:
            rads_consulta = [RAD_EXITO, RAD_FALLOS]

        resultados = {}
        for rad in rads_consulta:
            intentos_por_rad[rad] += 1
            # ALFA falla 2 veces y se recupera al 3er intento (a los 5 min) -> nunca queda sin confirmar
            if rad == RAD_EXITO and intentos_por_rad[rad] == 3:
                resultados[rad] = {
                    "estado": "ok_sin_resultados",
                    "detalle": "Verificado en tercer intento",
                    "items": [],
                    "fases_verificadas": ["largo"],
                    "fases_truncadas": [],
                }
            else:
                # BETA falla los 3 intentos (inicial + 2 min + 5 min) -> queda sin confirmar
                resultados[rad] = {
                    "estado": "error_portal",
                    "detalle": "Tiempo de espera agotado (90s)",
                    "items": [],
                    "fases_verificadas": [],
                    "fases_truncadas": [],
                }

        revisar_rama.aplicar_resultados_a_radicados(
            resultados,
            "2026-12-21",
            hora_actual,
            ruta=str(rutas["radicados"]),
            radicados_consultados=rads_consulta,
        )
        # Antes del 3er intento fallido, ninguno debe estar marcado como error_portal ("sin confirmar")
        if intentos_por_rad[RAD_FALLOS] < 3:
            snap = json.loads(rutas["radicados"].read_text(encoding="utf-8"))["procesos"]
            for p_s in snap:
                assert p_s.get("sin_confirmar") is False
                assert p_s.get("estado_consulta") != "error_portal"
        return True, "ok"

    monkeypatch.setattr(vigilancia_rama, "_ejecutar_script", fake_script_ciclo)

    est = vigilancia_rama.ciclo_vigilancia(notificar=True, sleep_fn=esperas_ciclo_1.append)

    assert esperas_ciclo_1 == [120.0, 300.0]
    assert intentos_por_rad == {RAD_EXITO: 3, RAD_FALLOS: 3}

    guardados = {
        p["radicado"]: p
        for p in json.loads(rutas["radicados"].read_text(encoding="utf-8"))["procesos"]
    }
    assert guardados[RAD_EXITO]["sin_confirmar"] is False
    assert guardados[RAD_EXITO]["fallos_consecutivos"] == 0
    assert guardados[RAD_EXITO]["estado_consulta"] == "ok_sin_resultados"

    assert guardados[RAD_FALLOS]["sin_confirmar"] is True
    assert guardados[RAD_FALLOS]["fallos_consecutivos"] == 3
    assert guardados[RAD_FALLOS]["estado_consulta"] == "error_portal"
    assert guardados[RAD_FALLOS]["sin_verificar_desde"] == "2026-12-19 11:15"

    assert est["resumen_excel"]["errores_portal"] == 1
    assert est["procesos_no_confirmados"] == [
        {
            "radicado": RAD_FALLOS,
            "nombre": "EXPEDIENTE SINTETICO BETA",
            "sin_verificar_desde": "2026-12-19 11:15",
        }
    ]

    # Alerta en disco, notificación de escritorio y banner UI nombran el proceso y desde cuándo no se verifica
    txt_alerta = rutas["alerta"].read_text(encoding="utf-8")
    assert "EXPEDIENTE SINTETICO BETA" in txt_alerta
    assert "2026-12-19 11:15" in txt_alerta
    assert "EXPEDIENTE SINTETICO ALFA" not in txt_alerta

    assert notificaciones
    assert "EXPEDIENTE SINTETICO BETA" in notificaciones[-1][1]
    assert "2026-12-19 11:15" in notificaciones[-1][1]

    aviso_ui = ui_html.evaluar_aviso_no_confirmadas(est, "")
    assert aviso_ui["mostrar"] is True
    assert "EXPEDIENTE SINTETICO BETA" in aviso_ui["mensaje"]
    assert "2026-12-19 11:15" in aviso_ui["mensaje"]


def test_ciclo_no_empieza_si_el_anterior_sigue_corriendo(tmp_path, monkeypatch):
    rutas = _preparar_sandbox_vigilancia(
        tmp_path,
        monkeypatch,
        [
            {
                "radicado": RAD_EXITO,
                "nombre": "EXPEDIENTE BLOQUEO CICLO",
                "despacho": "JUZGADO 01 CIVIL DE PRUEBA",
                "activo": True,
                "novedades": [],
                "historial_portal": [],
            }
        ],
    )
    en_ejecucion = threading.Event()
    liberar_ciclo = threading.Event()
    ejecuciones = {"n": 0}

    def fake_script_lento(nombre_script, args=None, timeout=240, deadline_pared=None):
        ejecuciones["n"] += 1
        en_ejecucion.set()
        liberar_ciclo.wait(timeout=5)
        return True, "ok"

    monkeypatch.setattr(vigilancia_rama, "_ejecutar_script", fake_script_lento)
    monkeypatch.setattr(
        vigilancia_rama,
        "_consultar_cpnu_procesos",
        lambda *a, **kw: {"ok": True, "degradado": False, "consultados": 0, "con_error": 0, "por_radicado": {}, "errores": []},
    )

    resultados_hilo1 = []
    hilo1 = threading.Thread(
        target=lambda: resultados_hilo1.append(
            vigilancia_rama.ciclo_vigilancia(notificar=False, esperas_reintento_ciclo=())
        )
    )
    hilo1.start()
    assert en_ejecucion.wait(timeout=3)

    # 1) Mismo proceso / otro hilo: no inicia un segundo ciclo
    est_solapado_hilo = vigilancia_rama.ciclo_vigilancia(notificar=False, esperas_reintento_ciclo=())
    assert est_solapado_hilo["en_curso"] is True
    assert est_solapado_hilo.get("omitido_por_ciclo_activo") is True
    assert ejecuciones["n"] == 1

    # 2) Otro proceso del SO contra el mismo archivo lock: tampoco inicia
    codigo_sub = f"""
import json, vigilancia_rama
vigilancia_rama.RUTA_LOCK = {json.dumps(str(rutas["lock"]))}
vigilancia_rama.RUTA_ESTADO = {json.dumps(str(rutas["estado"]))}
res = vigilancia_rama.ciclo_vigilancia(notificar=False, esperas_reintento_ciclo=())
print(json.dumps(res))
"""
    sub = subprocess.run(
        [sys.executable, "-c", codigo_sub],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert sub.returncode == 0
    est_solapado_proc = json.loads(sub.stdout.strip().splitlines()[-1])
    assert est_solapado_proc["en_curso"] is True
    assert est_solapado_proc.get("omitido_por_ciclo_activo") is True
    assert ejecuciones["n"] == 1

    liberar_ciclo.set()
    hilo1.join(timeout=5)
    assert resultados_hilo1 and resultados_hilo1[0]["revisar_ok"] is True


def test_descargar_rama_no_busca_auto_individual_sin_providencia_suelta(tmp_path, monkeypatch):
    ruta_rad = tmp_path / "radicados.json"
    ruta_rad.write_text(
        json.dumps(
            {
                "procesos": [
                    {
                        "radicado": RAD_EXITO,
                        "nombre": "CASO SIN PROVIDENCIA SUELTA",
                        "despacho": "JUZGADO 007 DE FAMILIA DE CARTAGENA",
                        "historial_portal": [
                            {
                                "titulo": "ESTADO_215.pdf",
                                "fecha_iso": "2026-12-16",
                                "fecha_publicacion_conocida": True,
                                "tiene_providencia_suelta": False,
                                "fase": "corto",
                                "despacho_confirmado": True,
                                "radicado_completo": False,
                                "verificado_en": "2026-12-16 08:00",
                            }
                        ],
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(descargar_rama, "RUTA_JSON", str(ruta_rad))
    monkeypatch.setattr(descargar_rama, "RUTA_LOG", str(tmp_path / "descargar_rama.log"))
    monkeypatch.setenv(degradacion_servicios.ENV_RUTA_CHECKPOINTS, str(tmp_path / "estado_degradado.json"))
    monkeypatch.setenv(bitacora_ejecucion.ENV_BITACORA_RUTA, str(tmp_path / "bitacora.jsonl"))

    res = descargar_rama.ejecutar_solicitud(f"Descarga el auto del radicado {RAD_EXITO}")
    assert res["ok"] is False
    assert res["sin_providencia_suelta"] is True
    assert res["degradado"] is False
    assert res["reanudable"] is False
    assert "no tiene providencia suelta" in res["mensaje"].lower()
    assert "ESTADO_215.pdf" in res["mensaje"]
    assert "auto individual" not in res["mensaje"].lower()
    assert res["mensaje_usuario"] == res["mensaje"]
    assert degradacion_servicios.obtener_checkpoint(f"descargar_rama:{RAD_EXITO}") is None

    # También cuando se descubre en vivo en detail.jsp que la tabla solo tiene el estado general
    busquedas_internas = []

    class HandlerDetalleSoloEstado(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_GET(self):
            base_u = f"http://127.0.0.1:{self.server.server_port}"
            if self.path.startswith("/detalle"):
                html = (
                    "<!DOCTYPE html><html><body>"
                    "<input type='search' oninput='fetch(\"/filtro?q=\"+this.value)'/>"
                    f"<table><tr><td><a href='{base_u}/docs/ESTADO_215.pdf'>ESTADO_215.pdf</a></td></tr></table>"
                    "</body></html>"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(html)
                return
            if self.path.startswith("/filtro"):
                busquedas_internas.append(self.path)
                self.send_response(204)
                self.end_headers()
                return
            if self.path.endswith(".pdf"):
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.end_headers()
                self.wfile.write(b"%PDF-1.4\n" + (b"0" * 600))
                return
            html_ini = (
                "<!DOCTYPE html><html><body>"
                "<label>DEPARTAMENTO <select><option value='13'>BOLIVAR</option></select></label>"
                "<label>MUNICIPIO <select><option value='13001'>CARTAGENA</option></select></label>"
                "<label>ENTIDAD <select><option value='31'>JUZGADO DE CIRCUITO</option></select></label>"
                "<label>ESPECIALIDAD <select><option value='10'>FAMILIA</option></select></label>"
                "<label>DESPACHO <select><option value='130013110007'>130013110007 - JUZGADO 007 DE FAMILIA DE CARTAGENA</option></select></label>"
                "<input type='date' name='fechaIni'/><input type='date' name='fechaFin'/>"
                "<button type='button'>BUSCAR</button>"
                f"<div>Fecha de Publicación: 2026-12-16 <a href='{base_u}/detalle'>Ver detalle</a></div>"
                "</body></html>"
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html_ini)

    srv_dl = ThreadingHTTPServer(("127.0.0.1", 0), HandlerDetalleSoloEstado)
    t_dl = threading.Thread(target=srv_dl.serve_forever, daemon=True)
    t_dl.start()
    try:
        env = _aislar_entorno_qt(tmp_path)
        env["GEMMA_ESTADO_DEGRADADO"] = str(tmp_path / "estado_deg_live.json")
        env["GEMMA_BITACORA_EJECUCION"] = str(tmp_path / "bitacora_dl.jsonl")
        codigo_dl = f"""
import json, descargar_rama
descargar_rama.URL_INICIO = "http://127.0.0.1:{srv_dl.server_port}/inicio"
descargar_rama.CARPETA_DESCARGAS = {json.dumps(str(tmp_path / "descargas"))}
descargar_rama.RUTA_LOG = {json.dumps(str(tmp_path / "dl.log"))}
descargar_rama.leer_pdf_completo = lambda _r: (
    "SECRETARIA JUZGADO SEPTIMO DE FAMILIA DE CARTAGENA - ESTADO No. 215-2026\\n"
    "0101-2026 | AUTO ADMITE DEMANDA | CASO SIN PROVIDENCIA SUELTA | 15 DIC 2026\\n"
)
proc = {{
    "radicado": "{RAD_EXITO}",
    "nombre": "CASO SIN PROVIDENCIA SUELTA",
    "despacho": "JUZGADO 007 DE FAMILIA DE CARTAGENA",
}}
res = descargar_rama.navegar_y_descargar_auto(proc, "2026-12-16", "Descarga el auto")
print(json.dumps(res, ensure_ascii=False))
"""
        p_dl = subprocess.run(
            [sys.executable, "-c", codigo_dl],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert p_dl.returncode == 0, f"stdout:\n{p_dl.stdout}\nstderr:\n{p_dl.stderr}"
        res_live = json.loads(p_dl.stdout.strip().splitlines()[-1])
    finally:
        srv_dl.shutdown()
        srv_dl.server_close()

    assert busquedas_internas == []
    assert res_live["ok"] is False
    assert res_live["sin_providencia_suelta"] is True
    assert res_live["reanudable"] is False
    assert "no tiene providencia suelta" in res_live["mensaje"].lower()
    assert "ESTADO_215.pdf" in res_live["mensaje"]
    assert "AUTO ADMITE DEMANDA" in res_live["mensaje"]
    assert "auto individual" not in res_live["mensaje"].lower()


def test_es_doc_estado_general_no_descarta_autos_reales():
    for nombre_estado in ("ESTADO_215.pdf", "01 ESTADO No. 215.pdf", "ESTADO 042-2026.pdf"):
        assert revisar_rama._es_doc_estado_general(nombre_estado) is True
        assert descargar_rama.es_documento_estado_general(nombre_estado) is True

    for nombre_auto in (
        "AUTO ESTADO CIVIL.pdf",
        "AUTO FIJACIÓN DE FECHA.pdf",
        "AUTO TRASLADO EXCEPCIONES.pdf",
        "AUTO LISTA DE TESTIGOS.pdf",
    ):
        assert revisar_rama._es_doc_estado_general(nombre_auto) is False
        assert descargar_rama.es_documento_estado_general(nombre_auto) is False


def test_proceso_sin_providencia_suelta_exige_fecha_y_sin_flag_global():
    proc = {
        "tiene_providencia_suelta": False,
        "providencia_suelta": False,
        "novedades": [
            {"fecha_iso": "2026-12-01", "titulo": "ESTADO_200.pdf", "tiene_providencia_suelta": False},
        ],
    }
    assert descargar_rama.proceso_sin_providencia_suelta(proc, "") == (False, "")
    assert descargar_rama.proceso_sin_providencia_suelta(proc, "2026-12-10") == (False, "")
    assert descargar_rama.proceso_sin_providencia_suelta(proc, "2026-12-01") == (True, "ESTADO_200.pdf")
    assert descargar_rama.proceso_sin_providencia_suelta(
        {"tiene_providencia_suelta": False, "providencia_suelta": False}, "2026-12-01"
    ) == (False, "")


def test_consultar_todos_shutdown_sin_wait():
    fuente = (ROOT / "revisar_rama.py").read_text(encoding="utf-8")
    assert "executor.shutdown(wait=False, cancel_futures=True)" in fuente
    assert "executor.shutdown(wait=True, cancel_futures=True)" not in fuente


