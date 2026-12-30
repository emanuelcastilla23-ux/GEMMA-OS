"""Pruebas unitarias de resiliencia v1.3.5.3 (Etapa 1).

Cubre con mocks deterministas y radicados sintéticos 99001:
a) CircuitBreakerPorFuente independiente y basado en reloj monotónico.
b) _http_get_con_headers(): HTTP 429, reintentos dentro de deadline_pared con Retry-After
   y corte limpio cuando el margen restante es insuficiente.
c) CPNU preventivo + reactivo: caché TTL en memoria (240 s), pacing solo entre llamadas
   de red reales y disyuntor que corta el resto del lote sin frenar Publicaciones Procesales.
d) Reintento selectivo (--radicados / --solo-pendientes): omite los que ya dieron OK.
e) Estructura retrocompatible de resumen_fuentes en estado y bitácora.
"""

from __future__ import annotations

import email.message
import time
import urllib.error
from unittest.mock import patch

import cpnu_cache
import resiliencia
import revisar_rama
import vigilancia_rama


RAD_A = "99001310300120260000100"
RAD_B = "99001310300120260000200"
RAD_C = "99001310300120260000300"


def _http_error(codigo: int, retry_after: str | None = None, url: str = "https://portal.test/p") -> urllib.error.HTTPError:
    hdrs = email.message.Message()
    if retry_after is not None:
        hdrs["Retry-After"] = retry_after
    return urllib.error.HTTPError(url, codigo, f"HTTP {codigo}", hdrs, None)


class _RelojFalso:
    def __init__(self, t: float = 100.0):
        self.t = float(t)

    def __call__(self) -> float:
        return self.t

    def avanzar(self, seg: float) -> None:
        self.t += float(seg)


def test_circuit_breaker_independiente_y_monotonico():
    reloj = _RelojFalso(10.0)
    cb = resiliencia.CircuitBreakerPorFuente(clock_fn=reloj)

    assert cb.esta_abierto("cpnu") is False
    assert cb.esta_abierto("rama_portal") is False

    # 1er fallo en cpnu no abre todavía (umbral = 2)
    assert cb.registrar_fallo("cpnu") is False
    assert cb.esta_abierto("cpnu") is False
    # 2do fallo abre cpnu por 150s; rama_portal sigue cerrada
    assert cb.registrar_fallo("cpnu") is True
    assert cb.esta_abierto("cpnu") is True
    assert cb.segundos_restantes("cpnu") == 150.0
    assert cb.esta_abierto("rama_portal") is False

    # Durante el enfriamiento sigue abierto
    reloj.avanzar(100.0)
    assert cb.esta_abierto("cpnu") is True
    assert cb.segundos_restantes("cpnu") == 50.0

    # Al vencer el reloj monotónico se cierra automáticamente
    reloj.avanzar(50.0)
    assert cb.esta_abierto("cpnu") is False
    assert cb.segundos_restantes("cpnu") == 0.0

    # rama_portal tiene umbral 3 y enfriamiento 90s
    assert cb.registrar_fallo("rama_portal") is False
    assert cb.registrar_fallo("rama_portal") is False
    assert cb.registrar_fallo("rama_portal") is True
    assert cb.esta_abierto("rama_portal") is True
    assert cb.segundos_restantes("rama_portal") == 90.0
    assert cb.esta_abierto("cpnu") is False

    # Éxito reinicia el contador
    cb.registrar_exito("rama_portal")
    assert cb.esta_abierto("rama_portal") is False
    assert cb.registrar_fallo("rama_portal") is False


def test_http_get_con_headers_429_reintenta_con_retry_after_en_deadline():
    assert revisar_rama._es_fallo_red_o_timeout(_http_error(429)) is True
    llamadas = {"n": 0}
    esperas = []

    def fake_http_get_bytes(url, **kwargs):
        llamadas["n"] += 1
        if llamadas["n"] == 1:
            raise _http_error(429, retry_after="0.2", url=url)
        return b"ok-portal"

    with patch.object(resiliencia, "http_get_bytes", side_effect=fake_http_get_bytes):
        data, _ = revisar_rama._http_get_con_headers(
            opener=None,
            url="https://portal.test/inicio",
            timeout=5.0,
            reintentos=2,
            esperas_reintento=(0.05, 0.1),
            sleep_fn=lambda s: esperas.append(s),
            deadline_pared=time.time() + 10.0,
        )

    assert data == b"ok-portal"
    assert llamadas["n"] == 2
    assert len(esperas) == 1
    assert esperas[0] == 0.2


def test_http_get_con_headers_corta_limpio_si_deadline_corto():
    llamadas = {"n": 0}
    esperas = []

    def fake_http_get_bytes(url, **kwargs):
        llamadas["n"] += 1
        raise _http_error(429, retry_after="5.0", url=url)

    with patch.object(resiliencia, "http_get_bytes", side_effect=fake_http_get_bytes):
        try:
            revisar_rama._http_get_con_headers(
                opener=None,
                url="https://portal.test/inicio",
                timeout=2.0,
                reintentos=2,
                esperas_reintento=(0.5, 1.0),
                sleep_fn=lambda s: esperas.append(s),
                deadline_pared=time.time() + 0.4,
            )
            assert False, "Debió propagar el error al no alcanzar deadline_pared"
        except resiliencia.ErrorResiliencia as exc:
            assert exc.codigo_http == 429

    assert llamadas["n"] == 1
    assert esperas == []


def test_cpnu_cache_memoria_ttl_y_breaker_corta_lote(tmp_path):
    db_path = str(tmp_path / "cpnu_test.db")
    cpnu_cache.limpiar_cache_memoria_cpnu()
    reloj = _RelojFalso(1000.0)
    calls = []

    def fake_ok(url):
        calls.append(url)
        if "NumeroRadicacion" in url:
            return {"procesos": [{"idProceso": 77, "fechaUltimaActuacion": "2026-12-01"}]}
        return {
            "paginacion": {"cantidadPaginas": 1},
            "actuaciones": [
                {
                    "idRegActuacion": "101",
                    "consActuacion": 1,
                    "fechaActuacion": "2026-12-01",
                    "actuacion": "Auto de prueba",
                    "anotacion": "Sin datos reales",
                }
            ],
        }

    with patch("gestion_radicados.radicados_activos", return_value={RAD_A, RAD_B, RAD_C}):
        r1 = cpnu_cache.consultar_cpnu_incremental(
            RAD_A,
            fetcher_json=fake_ok,
            ruta_db=db_path,
            ttl_segundos=vigilancia_rama.CPNU_TTL_S,
            clock_fn=reloj,
        )
        assert r1["ok"] is True
        n_calls_1 = len(calls)
        assert n_calls_1 == 2

        # Dentro de TTL (240s): hit de caché en memoria, 0 llamadas HTTP nuevas
        reloj.avanzar(120.0)
        r2 = cpnu_cache.consultar_cpnu_incremental(
            RAD_A,
            fetcher_json=fake_ok,
            ruta_db=db_path,
            ttl_segundos=vigilancia_rama.CPNU_TTL_S,
            clock_fn=reloj,
        )
        assert r2["ok"] is True
        assert r2["desde_cache"] is True
        assert r2.get("desde_cache_memoria") is True
        assert len(calls) == n_calls_1

        # Pacing 0s cuando hay hit de caché
        sleeps = []
        cb = resiliencia.CircuitBreakerPorFuente(clock_fn=reloj)
        res_cache = vigilancia_rama._consultar_cpnu_procesos(
            [{"radicado": RAD_A, "activo": True}],
            ruta_db=db_path,
            fetcher_json=fake_ok,
            guardar_radicados=False,
            breaker=cb,
            sleep_fn=lambda s: sleeps.append(s),
            clock_fn=reloj,
        )
        assert res_cache["ok"] is True
        assert res_cache["cache_hits"] == 1
        assert sleeps == []

        # Ahora 3 procesos que fallan con 503: tras 2 fallos, breaker abre y omite el 3ro
        llamadas_fallo = []

        def fake_503(url):
            llamadas_fallo.append(url)
            raise _http_error(503, url=url)

        cpnu_cache.limpiar_cache_memoria_cpnu()
        db_fail_path = str(tmp_path / "cpnu_fail.db")
        sleeps_fallo = []
        res_fail = vigilancia_rama._consultar_cpnu_procesos(
            [
                {"radicado": RAD_A, "activo": True},
                {"radicado": RAD_B, "activo": True},
                {"radicado": RAD_C, "activo": True},
            ],
            ruta_db=db_fail_path,
            fetcher_json=fake_503,
            guardar_radicados=False,
            breaker=cb,
            pacing_rango=(0.35, 0.75),
            sleep_fn=lambda s: sleeps_fallo.append(s),
            rng_fn=lambda a, b: 0.5,
            clock_fn=reloj,
        )
        assert res_fail["ok"] is False
        assert res_fail["degradado"] is True
        assert res_fail["circuit_breaker_abierto"] is True
        assert res_fail["omitidos_breaker"] == 1
        assert len(llamadas_fallo) == 2
        assert sleeps_fallo == [0.5]
        assert res_fail["por_radicado"][RAD_C]["estado_cpnu"] == "cpnu_degradado_temporal"


def test_reintento_selectivo_omite_ok():
    procs = [
        {"radicado": RAD_A, "activo": True, "estado_consulta": "ok_sin_resultados"},
        {"radicado": RAD_B, "activo": True, "estado_consulta": "error_portal"},
        {"radicado": RAD_C, "activo": True, "estado_consulta": "revision_parcial"},
    ]
    solo_pend = vigilancia_rama._filtrar_procesos_selectivo(procs, solo_pendientes=True)
    assert [p["radicado"] for p in solo_pend] == [RAD_B, RAD_C]

    explicitos = vigilancia_rama._filtrar_procesos_selectivo(procs, radicados_filtro=[RAD_B])
    assert [p["radicado"] for p in explicitos] == [RAD_B]


def test_resumen_fuentes_retrocompatible():
    rf = vigilancia_rama._construir_resumen_fuentes(
        ok_rev=True,
        total_activos=3,
        completos_n=2,
        parciales_n=1,
        no_conf_eff=0,
        causa_real_ciclo="",
        res_cpnu={
            "consultados": 2,
            "con_error": 2,
            "cache_hits": 1,
            "omitidos_breaker": 1,
            "circuit_breaker_abierto": True,
        },
        cpnu_ok=False,
        causa_cpnu="HTTP 503",
        rad_pendientes_portal=[RAD_C],
    )
    assert rf["publicaciones"]["estado"] == "parcial"
    assert rf["publicaciones"]["completos"] == 2
    assert rf["cpnu"]["estado"] == "degradado_temporal"
    assert rf["cpnu"]["breaker_abierto"] is True
    assert rf["cpnu"]["omitidos_breaker"] == 1
    assert rf["radicados_pendientes_publicaciones"] == [RAD_C]


def test_cpnu_ttl_cero_omite_cache_memoria_y_sqlite(tmp_path):
    db_path = str(tmp_path / "cpnu_ttl0.db")
    cpnu_cache.limpiar_cache_memoria_cpnu()
    reloj = _RelojFalso(2000.0)
    calls = []

    def fake_ok(url):
        calls.append(url)
        if "NumeroRadicacion" in url:
            return {"procesos": [{"idProceso": 55, "fechaUltimaActuacion": "2026-12-01"}]}
        return {
            "paginacion": {"cantidadPaginas": 1},
            "actuaciones": [
                {
                    "idRegActuacion": "501",
                    "consActuacion": 1,
                    "fechaActuacion": "2026-12-01",
                    "actuacion": "Auto de tramite",
                    "anotacion": "Dato sintetico",
                }
            ],
        }

    with patch("gestion_radicados.radicados_activos", return_value={RAD_A}):
        # Primera llamada con TTL positivo puebla memoria y SQLite
        r1 = cpnu_cache.consultar_cpnu_incremental(
            RAD_A,
            fetcher_json=fake_ok,
            ruta_db=db_path,
            ttl_segundos=240,
            clock_fn=reloj,
        )
        assert r1["ok"] is True
        assert len(calls) == 2

        # Con ttl_segundos=0 debe omitir tanto caché en memoria como TTL en SQLite
        r2 = cpnu_cache.consultar_cpnu_incremental(
            RAD_A,
            fetcher_json=fake_ok,
            ruta_db=db_path,
            ttl_segundos=0,
            clock_fn=reloj,
        )
        assert r2["ok"] is True
        assert r2.get("desde_cache_memoria") is not True
        assert r2.get("desde_cache_sqlite") is not True
        assert len(calls) == 3  # consultó NumeroRadicacion (no salió por caché memoria/SQLite)


def test_cpnu_ttl_corto_sqlite_entre_subprocesos_privado_y_vacio(tmp_path):
    db_path = str(tmp_path / "cpnu_priv_vacio.db")
    cpnu_cache.limpiar_cache_memoria_cpnu()
    reloj = _RelojFalso(3000.0)
    calls = []

    def fake_priv_y_vacio(url):
        calls.append(url)
        if RAD_A in url:
            return {"procesos": [{"idProceso": 88, "esPrivado": True, "sujetosProcesales": "PROCESO PRIVADO"}]}
        if RAD_B in url:
            return {"procesos": [{"idProceso": 89, "fechaUltimaActuacion": ""}]}
        if "/Proceso/Actuaciones/89" in url:
            return {"paginacion": {"cantidadPaginas": 1}, "actuaciones": []}
        return {"procesos": []}

    with patch("gestion_radicados.radicados_activos", return_value={RAD_A, RAD_B}):
        cb = resiliencia.CircuitBreakerPorFuente(clock_fn=reloj)
        r1 = vigilancia_rama._consultar_cpnu_procesos(
            [{"radicado": RAD_A, "activo": True}, {"radicado": RAD_B, "activo": True}],
            ruta_db=db_path,
            ttl_segundos=vigilancia_rama.CPNU_TTL_S,
            fetcher_json=fake_priv_y_vacio,
            guardar_radicados=False,
            breaker=cb,
            pacing_rango=(0.35, 0.75),
            sleep_fn=lambda s: None,
            rng_fn=lambda a, b: 0.5,
            clock_fn=reloj,
        )
        assert r1["ok"] is True
        assert r1["por_radicado"][RAD_A]["proceso_privado"] is True
        assert r1["por_radicado"][RAD_B]["estado_cpnu"] == "sin_resultados"
        n_calls_1 = len(calls)
        assert n_calls_1 == 3

        # Simula nuevo subproceso: limpia caché en memoria
        cpnu_cache.limpiar_cache_memoria_cpnu()
        sleeps = []
        r2 = vigilancia_rama._consultar_cpnu_procesos(
            [{"radicado": RAD_A, "activo": True}, {"radicado": RAD_B, "activo": True}],
            ruta_db=db_path,
            ttl_segundos=vigilancia_rama.CPNU_TTL_S,
            fetcher_json=fake_priv_y_vacio,
            guardar_radicados=False,
            breaker=cb,
            pacing_rango=(0.35, 0.75),
            sleep_fn=lambda s: sleeps.append(s),
            rng_fn=lambda a, b: 0.5,
            clock_fn=reloj,
        )
        assert r2["ok"] is True
        assert r2["cache_hits"] == 2
        assert r2["por_radicado"][RAD_A]["proceso_privado"] is True
        assert r2["por_radicado"][RAD_A]["desde_cache"] is True
        assert r2["por_radicado"][RAD_B]["desde_cache"] is True
        assert len(calls) == n_calls_1
        assert sleeps == []


def test_retry_after_no_finito_ignorado():
    for val in ("inf", "-inf", "nan", "NaN", "Infinity"):
        assert resiliencia._extraer_retry_after(_http_error(429, retry_after=val)) is None

    esperas = []
    llamadas = {"n": 0}

    def fake_429_inf(url, **kwargs):
        llamadas["n"] += 1
        if llamadas["n"] == 1:
            raise _http_error(429, retry_after="inf", url=url)
        return b"ok-sin-bloqueo"

    with patch.object(resiliencia, "http_get_bytes", side_effect=fake_429_inf):
        data, _ = revisar_rama._http_get_con_headers(
            opener=None,
            url="https://portal.test/inicio",
            timeout=5.0,
            reintentos=2,
            esperas_reintento=(0.05, 0.1),
            sleep_fn=lambda s: esperas.append(s),
            deadline_pared=time.time() + 5.0,
        )
    assert data == b"ok-sin-bloqueo"
    assert llamadas["n"] == 2
    assert esperas == [0.05]


def test_ciclo_selectivo_5_activos_filtra_publicaciones_y_cpnu(tmp_path):
    rads = [f"99001310300120260001{i}00" for i in range(1, 6)]
    rad_obj = rads[2]
    rad_prev_err = rads[0]
    procesos_db = [
        {
            "radicado": r,
            "nombre": f"Proceso {idx}",
            "activo": True,
            "estado_consulta": "error_portal" if r == rad_prev_err else "ok_sin_resultados",
            "sin_confirmar": (r == rad_prev_err),
            "fallos_consecutivos": 3 if r == rad_prev_err else 0,
            "sin_verificar_desde": "2026-12-01 08:00" if r == rad_prev_err else "",
            "ultima_verificacion": "2026-12-01 08:00",
        }
        for idx, r in enumerate(rads, start=1)
    ]

    llamadas_script = []
    llamadas_cpnu = []

    def fake_exec(nombre_script, args=None, timeout=240, deadline_pared=None):
        llamadas_script.append((nombre_script, list(args or [])))
        return True, "ok"

    def fake_cpnu(procs, **kwargs):
        llamadas_cpnu.append([p["radicado"] for p in procs])
        return {
            "ok": True,
            "degradado": False,
            "consultados": len(procs),
            "con_error": 0,
            "cache_hits": 0,
            "omitidos_breaker": 0,
            "circuit_breaker_abierto": False,
            "por_radicado": {},
            "errores": [],
        }

    ruta_estado = str(tmp_path / "estado_vig.json")
    ruta_alerta = str(tmp_path / "alerta_vig.txt")
    with (
        patch.object(vigilancia_rama, "RUTA_ESTADO", ruta_estado),
        patch.object(vigilancia_rama, "RUTA_ALERTA", ruta_alerta),
        patch.object(vigilancia_rama, "cargar_procesos", return_value=procesos_db),
        patch.object(vigilancia_rama, "_ejecutar_script", side_effect=fake_exec),
        patch.object(vigilancia_rama, "_consultar_cpnu_procesos", side_effect=fake_cpnu),
        patch.object(vigilancia_rama, "_extraer_avances_nuevos_ciclo", return_value=[]),
        patch.object(vigilancia_rama, "_recopilar_alertas_terminos", return_value=(True, [], [])),
        patch.object(
            vigilancia_rama,
            "_persistir_estado_vigilancia",
            side_effect=lambda est: dict(
                est,
                excel_generado="",
                total_excel=0,
                con_novedad_excel=0,
                resumen_excel={"errores_portal": 0},
            ),
        ),
        patch("bitacora_ejecucion.registrar"),
        patch("bitacora_consultorio.registrar_evento"),
        patch("aprendizaje_autonomo.registrar_resultado_procesos"),
        patch("vigilancia_rama.degradacion_servicios.obtener_checkpoint", return_value={}),
    ):
        est = vigilancia_rama._ciclo_vigilancia_bloqueado(
            notificar=False,
            solo_pendientes=True,
            radicados_filtro=[rad_obj],
        )

    assert llamadas_script == [("revisar_rama.py", ["--radicados", rad_obj])]
    assert llamadas_cpnu == [[rad_obj]]
    assert est["procesos_activos"] == 5
    assert est["total_objetivo"] == 1
    assert est["es_reintento_selectivo"] is True
    assert est["completos"] == 1
    assert est["parciales"] == 0
    assert est["no_confirmadas"] == 0
    rf = est["resumen_fuentes"]
    assert rf["total_objetivo"] == 1
    assert rf["es_reintento_selectivo"] is True
    assert rf["publicaciones"]["completos"] == 1
    assert rf["publicaciones"]["total_objetivo"] == 1
    assert rf["cpnu"]["consultados"] == 1
    assert rf["cpnu"]["total_objetivo"] == 1
    # Preserva alertas/estados previos de expedientes no incluidos en el reintento selectivo
    assert rad_prev_err in est["radicados_no_confirmados"]
    assert est["revisar_ok"] is True


def test_ciclo_selectivo_objetivo_vacio_no_consulta_cpnu(tmp_path):
    import vigilancia_fondo as vf

    rads = [f"99001310300120260002{i}00" for i in range(1, 6)]
    rad_inexistente = "99001310300120269999900"
    procesos_db = [
        {
            "radicado": r,
            "nombre": f"Proceso {idx}",
            "activo": True,
            "estado_consulta": "ok_sin_resultados",
            "sin_confirmar": False,
            "fallos_consecutivos": 0,
            "ultima_verificacion": "2026-12-01 08:00",
        }
        for idx, r in enumerate(rads, start=1)
    ]

    casos = [
        ("solo_pendientes_sin_pendientes", {"solo_pendientes": True, "radicados_filtro": None}),
        ("radicado_inexistente", {"solo_pendientes": False, "radicados_filtro": [rad_inexistente]}),
    ]

    for nombre_caso, kwargs_ciclo in casos:
        llamadas_cpnu_http = []
        llamadas_script = []

        def fake_exec(nombre_script, args=None, timeout=240, deadline_pared=None):
            llamadas_script.append((nombre_script, list(args or [])))
            return True, "ok"

        def fake_cpnu_incremental(rad, **kwargs):
            llamadas_cpnu_http.append(rad)
            raise AssertionError(f"CPNU no debió consultarse en {nombre_caso}: {rad}")

        ruta_estado = str(tmp_path / f"estado_{nombre_caso}.json")
        ruta_alerta = str(tmp_path / f"alerta_{nombre_caso}.txt")
        with (
            patch.object(vigilancia_rama, "RUTA_ESTADO", ruta_estado),
            patch.object(vigilancia_rama, "RUTA_ALERTA", ruta_alerta),
            patch.object(vigilancia_rama, "cargar_procesos", return_value=procesos_db),
            patch.object(vigilancia_rama, "_ejecutar_script", side_effect=fake_exec),
            patch.object(cpnu_cache, "consultar_cpnu_incremental", side_effect=fake_cpnu_incremental),
            patch.object(vigilancia_rama, "_extraer_avances_nuevos_ciclo", return_value=[]),
            patch.object(vigilancia_rama, "_recopilar_alertas_terminos", return_value=(True, [], [])),
            patch.object(
                vigilancia_rama,
                "_persistir_estado_vigilancia",
                side_effect=lambda est: dict(
                    est,
                    excel_generado="",
                    total_excel=0,
                    con_novedad_excel=0,
                    resumen_excel={"errores_portal": 0},
                ),
            ),
            patch("bitacora_ejecucion.registrar"),
            patch("bitacora_consultorio.registrar_evento"),
            patch("aprendizaje_autonomo.registrar_resultado_procesos"),
            patch("vigilancia_rama.degradacion_servicios.obtener_checkpoint", return_value={}),
        ):
            est = vigilancia_rama._ciclo_vigilancia_bloqueado(notificar=False, **kwargs_ciclo)

        assert llamadas_cpnu_http == [], nombre_caso
        assert est["procesos_activos"] == 5, nombre_caso
        assert est["es_reintento_selectivo"] is True, nombre_caso
        assert est["total_objetivo"] == 0, nombre_caso
        assert est["resumen_fuentes"]["cpnu"]["consultados"] == 0, nombre_caso
        linea = vf.formatear_resumen_fuentes(
            est["resumen_fuentes"],
            activos=5,
            es_reintento_selectivo=True,
        )
        assert linea == "Publicaciones Procesales OK · CPNU OK", nombre_caso
        assert "/5" not in linea, nombre_caso
