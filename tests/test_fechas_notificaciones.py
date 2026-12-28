import json

import aprendizaje_autonomo
import bitacora_consultorio
import bitacora_ejecucion
import degradacion_servicios
import descargar_rama
import gestion_radicados
import revisar_rama
import terminos_rama
import ui_html
import vigilancia_rama


_VERIF = {
    "fase": "corto",
    "despacho_confirmado": True,
    "radicado_completo": False,
    "verificado_en": "2026-12-16 09:00",
}


def test_estado_sin_resultados_muestra_publicacion_visible_sin_novedad():
    resumen = ui_html._resumen_rama_proceso({
        "estado_consulta": "ok_sin_resultados",
        "historial_portal": [],
        "ultimas_publicaciones_visibles": [{
            "fecha": "2026-11-20",
            "archivo": "estado_215.pdf",
            **_VERIF,
        }],
    })

    assert resumen["estadoActuacion"] == "publicacion_estado"
    assert resumen["etiquetaEstado"] == "Publicación en estado: 20 Nov 2026"
    assert resumen["actuacion"] == "estado_215.pdf"
    assert not resumen["conNovedad"]


def test_historial_de_consulta_actual_prevalece_sobre_publicacion_visible():
    resumen = ui_html._resumen_rama_proceso({
        "estado_consulta": "ok_con_resultados",
        "historial_portal": [{"titulo": "Auto admisorio", "fecha_iso": "2026-12-10", **_VERIF}],
        "novedades": [{"titulo": "Auto admisorio", "fecha_iso": "2026-12-10", **_VERIF}],
        "ultimas_publicaciones_visibles": [{
            "fecha": "2026-12-15",
            "archivo": "estado_215.pdf",
            **_VERIF,
        }],
    })

    assert resumen["actuacion"] == "Auto admisorio"
    assert resumen["estadoActuacion"] == "consulta_actual"
    assert resumen["tipoActuacion"] == "actuacion"


def test_titulo_de_archivo_se_etiqueta_como_publicacion():
    resumen = ui_html._resumen_rama_proceso({
        "estado_consulta": "ok_con_resultados",
        "historial_portal": [{"titulo": "ESTADO 215-2026.pdf", "fecha_iso": "", **_VERIF}],
    })

    assert resumen["tipoActuacion"] == "publicacion"
    assert resumen["etiquetaEstado"] == "Publicación"
    assert not resumen["fechaISO"]


def test_sin_consulta_actual_ni_publicacion_registrada():
    resumen = ui_html._resumen_rama_proceso({
        "estado_consulta": "ok_sin_resultados",
        "historial_portal": [],
        "ultimas_publicaciones_visibles": [],
    })

    assert resumen["estadoActuacion"] == "sin_actuaciones"
    assert resumen["etiquetaEstado"] == "Sin actuaciones registradas"


def test_consulta_sin_resultados_conserva_publicaciones_como_historicas(tmp_path):
    ruta = tmp_path / "radicados.json"
    ruta.write_text(json.dumps({
        "procesos": [{
            "radicado": "11001400300120260000400",
            "ultimas_publicaciones_visibles": [{
                "fecha": "2026-11-20",
                "archivo": "publicacion.pdf",
                "vigente": True,
                **_VERIF,
            }],
        }],
    }), encoding="utf-8")

    revisar_rama.aplicar_resultados_a_radicados(
        {"11001400300120260000400": {
            "estado": "ok_sin_resultados",
            "detalle": "Sin publicaciones",
            "items": [],
            "fases_verificadas": ["largo"],
            "fases_truncadas": [],
        }},
        "2026-12-16",
        "2026-12-16 12:00:00",
        ruta=str(ruta),
    )

    proceso = json.loads(ruta.read_text(encoding="utf-8"))["procesos"][0]
    assert proceso["ultimas_publicaciones_visibles"] == [{
        "fecha": "2026-11-20",
        "archivo": "publicacion.pdf",
        "vigente": False,
        "fecha_consulta": "2026-12-16",
        **_VERIF,
    }]


def test_extraer_metadatos_estado_pdf_pie_y_fecha_auto_separada():
    texto_estado = (
        "SECRETARIA JUZGADO SEPTIMO DE FAMILIA DE CARTAGENA- ESTADO No. 215-2026\n"
        "RAD | PROCESO | DEMANDANTE | DEMANDADO | FECHA AUTO | CUAD. | AUTO PDF | No.\n"
        "0001-2026 | ADJ. APOYO | NOMBRE A | NOMBRE B | DICIEMB 11/2026 | PPAL | | 6\n"
        "SE FIJA EL PRESENTE ESTADO No 215-2026, HOY 14 DE DICIEMBRE DE 2026 A LAS 8:00 A.M.\n"
        "DESFIJADO EL PRESENTE ESTADO No 215-2026, HOY 14 DE DICIEMBRE DE 2026 A LAS 5:00 P.M.\n"
    )
    meta = revisar_rama.extraer_metadatos_estado_pdf(
        texto_estado,
        rad="11001310300120260000100",
        nombre_doc="ESTADO_215.pdf",
    )
    assert meta["fecha_iso"] == "2026-12-14"
    assert meta["fecha_publicacion_conocida"] is True
    assert meta["numero_estado"] == "215-2026"
    assert meta["fecha_auto"] == "2026-12-11"


def test_extraer_metadatos_estado_pdf_respaldo_desfijado_y_mes_truncado():
    texto_estado = (
        "SECRETARIA JUZGADO SEPTIMO DE FAMILIA DE CARTAGENA - ESTADO No. 218-2026\n"
        "0001-2026 | VERBAL | NOMBRE A | NOMBRE B | SEPTIEMB 03/2026 | PPAL | | 2\n"
        "DESFIJADO EL PRESENTE ESTADO No 218-2026, HOY 04 DE SEPTIEMBRE DE 2026 A LAS 5:00 P.M.\n"
    )
    meta = revisar_rama.extraer_metadatos_estado_pdf(texto_estado, rad="11001310300120260000100")
    assert meta["fecha_iso"] == "2026-09-04"
    assert meta["numero_estado"] == "218-2026"
    assert meta["fecha_auto"] == "2026-09-03"


def test_extraer_metadatos_estado_pdf_sin_fecha_parseable_ni_fecha_invalida():
    texto_sin_pie = (
        "JUZGADO SEPTIMO DE FAMILIA DE CARTAGENA - ESTADO No. 219-2026\n"
        "0001-2026 | ADJ. APOYO | NOMBRE A | NOMBRE B | DICIEMB 11/2026 | PPAL | | 6\n"
    )
    meta_sin = revisar_rama.extraer_metadatos_estado_pdf(texto_sin_pie, rad="11001310300120260000100")
    assert meta_sin["fecha_iso"] == ""
    assert meta_sin["fecha_publicacion_conocida"] is False
    assert meta_sin["fecha_auto"] == "2026-12-11"

    texto_invalida = (
        "SE FIJA EL PRESENTE ESTADO No 220-2026, HOY 31 DE FEBRERO DE 2026 A LAS 8:00 A.M.\n"
        "0001-2026 | ADJ. APOYO | NOMBRE A | NOMBRE B | FEB 30/2026 | PPAL | | 6\n"
    )
    meta_inv = revisar_rama.extraer_metadatos_estado_pdf(texto_invalida, rad="11001310300120260000100")
    assert meta_inv["fecha_iso"] == ""
    assert meta_inv["fecha_publicacion_conocida"] is False
    assert meta_inv["fecha_auto"] == ""
    assert revisar_rama.parsear_fecha_es("2026-02-30") == ""


def test_aplicar_resultados_sin_fecha_guarda_fecha_detectada_y_estado(tmp_path):
    ruta = tmp_path / "radicados.json"
    ruta.write_text(json.dumps({
        "procesos": [{
            "radicado": "11001310300120260000100",
            "nombre": "NOMBRE A CONTRA NOMBRE B",
            "despacho": "JUZGADO 007 DE FAMILIA DE CARTAGENA",
        }],
    }), encoding="utf-8")

    revisar_rama.aplicar_resultados_a_radicados(
        {"11001310300120260000100": {
            "estado": "ok_con_resultados",
            "detalle": "1 publicación",
            "items": [{
                "titulo": "ESTADO_215.pdf",
                "texto": "ESTADO_215.pdf",
                "fecha_iso": "",
                "numero_estado": "215-2026",
                "fecha_auto": "2026-12-11",
                "fecha_publicacion_conocida": False,
            }],
            "fases_verificadas": ["corto"],
            "fases_truncadas": [],
        }},
        "2026-12-16",
        "2026-12-16 09:00",
        ruta=str(ruta),
    )

    proc = json.loads(ruta.read_text(encoding="utf-8"))["procesos"][0]
    hist = proc["historial_portal"][0]
    vis = proc["ultimas_publicaciones_visibles"][0]
    assert hist["fecha_iso"] == ""
    assert hist["fecha_detectada"] == "2026-12-16"
    assert hist["fecha_publicacion_conocida"] is False
    assert hist["numero_estado"] == "215-2026"
    assert hist["fecha_auto"] == "2026-12-11"
    assert vis["fecha"] == ""
    assert vis["fecha_detectada"] == "2026-12-16"
    assert vis["fecha_publicacion_conocida"] is False
    assert vis["numero_estado"] == "215-2026"
    assert vis["fecha_auto"] == "2026-12-11"


def test_ui_publicaciones_fechas_chips_y_datos_antiguos():
    # Sin fecha con fecha_detectada -> chip gris con detectada, nunca Última actuación ni nombre de archivo
    res_sin_fecha = ui_html._formatear_publicacion_ui(ui_html._resumen_rama_proceso({
        "estado_consulta": "ok_con_resultados",
        "historial_portal": [{
            "titulo": "ESTADO_215.pdf",
            "fecha_iso": "",
            "fecha_detectada": "2026-12-16",
            "fecha_publicacion_conocida": False,
            **_VERIF,
        }],
    }))
    assert res_sin_fecha["tipoActuacion"] == "publicacion"
    assert res_sin_fecha["actuacion"] == "Publicación"
    assert res_sin_fecha["etiquetaEstado"] == "Publicación sin fecha · detectada 2026-12-16"

    # Fecha conocida con numero_estado -> Publicación · estado {numero_estado} · {fecha}
    res_con_fecha = ui_html._formatear_publicacion_ui(ui_html._resumen_rama_proceso({
        "estado_consulta": "ok_con_resultados",
        "historial_portal": [{
            "titulo": "ESTADO_215.pdf",
            "fecha_iso": "2026-12-14",
            "numero_estado": "215-2026",
            "fecha_publicacion_conocida": True,
            **_VERIF,
        }],
    }))
    assert res_con_fecha["actuacion"] == "Publicación"
    assert res_con_fecha["etiquetaEstado"] == "Publicación · estado 215-2026 · 14 Dic 2026"

    # Fecha inválida tratada como sin fecha
    res_invalida = ui_html._formatear_publicacion_ui(ui_html._resumen_rama_proceso({
        "estado_consulta": "ok_con_resultados",
        "historial_portal": [{
            "titulo": "ESTADO_215.pdf",
            "fecha_iso": "2026-02-30",
            "fecha_detectada": "2026-12-16",
            **_VERIF,
        }],
    }))
    assert res_invalida["fechaISO"] == ""
    assert res_invalida["etiquetaEstado"] == "Publicación sin fecha · detectada 2026-12-16"

    # Dato antiguo sin fecha_detectada
    res_antiguo = ui_html._formatear_publicacion_ui(ui_html._resumen_rama_proceso({
        "estado_consulta": "ok_con_resultados",
        "ultimas_publicaciones_visibles": [{
            "archivo": "estado_viejo.pdf",
            "fecha": "",
            **_VERIF,
        }],
    }))
    assert res_antiguo["actuacion"] == "Publicación"
    assert res_antiguo["etiquetaEstado"] == "Publicación sin fecha"

    # Actuación válida en historial_portal prevalece como Última actuación
    res_act = ui_html._formatear_publicacion_ui(ui_html._resumen_rama_proceso({
        "estado_consulta": "ok_con_resultados",
        "historial_portal": [
            {"titulo": "ESTADO_215.pdf", "fecha_iso": "", **_VERIF},
            {"titulo": "Auto fija fecha", "fecha_iso": "2026-12-12", **_VERIF},
        ],
    }))
    assert res_act["tipoActuacion"] == "actuacion"
    assert res_act["actuacion"] == "Auto fija fecha"
    assert res_act["etiquetaEstado"] == "Última actuación"


def test_consultar_corto_portal_acotado_lee_fecha_en_pie_de_pdf(monkeypatch):
    html_inicio = """
    <html><body>
      <div id="PublicacionesEfectosProcesalesPortletV2_INSTANCE_BIyXQFHVaYaq">
        <select><option value="110013103001">JUZGADO 007 DE FAMILIA DE CARTAGENA</option></select>
        <div>
          Despacho: 110013103001 - JUZGADO 007 DE FAMILIA DE CARTAGENA
          <a href="/web/publicaciones-procesales/inicio?detail.jsp&amp;id=1" title="Ver ESTADO 215">Ver detalle</a>
        </div>
      </div>
    </body></html>
    """
    html_det = '<html><body><a href="/documents/ESTADO_215.pdf">ESTADO_215.pdf</a></body></html>'
    texto_pdf = (
        "SECRETARIA JUZGADO SEPTIMO DE FAMILIA DE CARTAGENA- ESTADO No. 215-2026\n"
        "0001-2026 | ADJ. APOYO | NOMBRE A | NOMBRE B | DICIEMB 11/2026 | PPAL | | 6\n"
        "SE FIJA EL PRESENTE ESTADO No 215-2026, HOY 14 DE DICIEMBRE DE 2026 A LAS 8:00 A.M.\n"
    )

    def fake_get(opener, url, timeout=30, reintentos=2, esperas_reintento=None, **_kw):
        if "detail.jsp" in url:
            return html_det.encode("utf-8")
        if url.endswith(".pdf"):
            return b"%PDF-1.4 fake"
        return html_inicio.encode("utf-8")

    monkeypatch.setattr(revisar_rama, "_http_get_bytes", fake_get)
    import ocr_pdf_rama
    monkeypatch.setattr(ocr_pdf_rama, "extraer_texto_pdf", lambda raw, **_kw: {"texto": texto_pdf, "ocr_aplicado": False})

    res = revisar_rama.consultar_corto_portal_acotado(
        {
            "radicado": "11001310300120260000100",
            "nombre": "NOMBRE A CONTRA NOMBRE B",
            "despacho": "JUZGADO 007 DE FAMILIA DE CARTAGENA",
        },
        desde="2026-12-01",
        url_inicio="https://portal.test/web/publicaciones-procesales/inicio",
        cache_portal={},
    )
    assert res["ok"] is True
    assert len(res["confirmados"]) == 1
    item = res["confirmados"][0]
    assert item["fecha_iso"] == "2026-12-14"
    assert item["fecha_publicacion_conocida"] is True
    assert item["numero_estado"] == "215-2026"
    assert item["fecha_auto"] == "2026-12-11"


def test_descarga_sin_fecha_usa_rango_hacia_atras_desde_fecha_detectada(tmp_path, monkeypatch):
    ruta = tmp_path / "radicados.json"
    ruta.write_text(json.dumps({
        "procesos": [{
            "radicado": "11001310300120260000100",
            "nombre": "NOMBRE A CONTRA NOMBRE B",
            "despacho": "JUZGADO 007 DE FAMILIA DE CARTAGENA",
            "historial_portal": [{
                "titulo": "ESTADO_215.pdf",
                "fecha_iso": "",
                "fecha_detectada": "2026-12-16",
                "fecha_publicacion_conocida": False,
            }],
        }],
    }), encoding="utf-8")

    monkeypatch.setattr(descargar_rama, "RUTA_JSON", str(ruta))
    capturado = {}

    def fake_navegar(proc, fecha_obj, palabras_extra, fecha_detectada=""):
        capturado["fecha_obj"] = fecha_obj
        capturado["fecha_detectada"] = fecha_detectada
        capturado["rango"] = descargar_rama.calcular_rango_busqueda_fechas(fecha_obj, fecha_detectada)
        return {"ok": True}

    monkeypatch.setattr(descargar_rama, "navegar_y_descargar_auto", fake_navegar)
    res = descargar_rama.ejecutar_solicitud("Descarga el auto del radicado 11001310300120260000100")
    assert res["ok"] is True
    assert capturado["fecha_obj"] == ""
    assert capturado["fecha_detectada"] == "2026-12-16"
    assert capturado["rango"] == ("2026-12-04", "2026-12-16")
    assert descargar_rama.calcular_rango_busqueda_fechas("", "") == ("", "")


def test_descarga_mensaje_nuevo_conserva_estado_previo():
    assert descargar_rama.MENSAJE_ESTADOS_NO_LEIDOS == (
        "No pude leer los estados de ese despacho; no significa que no existan. Ábrelos manualmente."
    )
    diag = degradacion_servicios.diagnosticar_fallo_externo(
        descargar_rama.MENSAJE_ESTADOS_NO_LEIDOS,
        servicio="descarga",
    )
    assert descargar_rama.MENSAJE_ESTADOS_NO_LEIDOS in diag["causa_real"]
    assert "conservó" in diag["accion_sugerida"].lower()


def test_descarga_verifica_despacho_en_encabezado_estado():
    proc = {
        "radicado": "11001310300120260000100",
        "nombre": "NOMBRE A CONTRA NOMBRE B",
        "despacho": "JUZGADO 007 DE FAMILIA DE CARTAGENA",
    }
    estado_ok = (
        "SECRETARIA JUZGADO SEPTIMO DE FAMILIA DE CARTAGENA- ESTADO No. 215-2026\n"
        "0001-2026 | ADJ. APOYO | NOMBRE A | NOMBRE B | DICIEMB 11/2026 | PPAL | | 6\n"
    )
    res_ok = descargar_rama.verificar_despacho_estado(estado_ok, proc)
    assert res_ok["ok"] is True
    assert "SEPTIMO" in res_ok["despacho_leido"].upper()

    estado_otro = (
        "SECRETARIA JUZGADO OCTAVO DE FAMILIA DE CARTAGENA- ESTADO No. 215-2026\n"
        "0001-2026 | ADJ. APOYO | NOMBRE A | NOMBRE B | DICIEMB 11/2026 | PPAL | | 6\n"
    )
    res_otro = descargar_rama.verificar_despacho_estado(estado_otro, proc)
    assert res_otro["ok"] is False
    assert "OCTAVO" in res_otro["despacho_leido"].upper()
    assert "OCTAVO" in res_otro["motivo"].upper()


def test_publicacion_sin_fecha_entra_a_novedades_y_genera_notificacion_vigilancia(tmp_path, monkeypatch):
    ruta_rad = tmp_path / "radicados.json"
    ruta_rad.write_text(json.dumps({
        "fecha_inicio_global": "2026-12-01",
        "procesos": [{
            "radicado": "11001310300120260000100",
            "nombre": "NOMBRE A CONTRA NOMBRE B",
            "despacho": "JUZGADO 007 DE FAMILIA DE CARTAGENA",
            "desde": "2026-12-01",
            "novedades": [],
            "historial_portal": [],
        }],
    }), encoding="utf-8")
    ruta_term = tmp_path / "terminos.json"
    ruta_term.write_text(json.dumps({"terminos": []}), encoding="utf-8")
    ruta_estado = tmp_path / "estado_vigilancia.json"
    ruta_alerta = tmp_path / "alerta_rama_pendiente.txt"
    ruta_lock = tmp_path / ".vigilancia.lock"
    carpeta_inf = tmp_path / "Informes_Rama"

    monkeypatch.setattr(vigilancia_rama, "RUTA_JSON", str(ruta_rad))
    monkeypatch.setattr(vigilancia_rama, "RUTA_ESTADO", str(ruta_estado))
    monkeypatch.setattr(vigilancia_rama, "RUTA_ALERTA", str(ruta_alerta))
    monkeypatch.setattr(vigilancia_rama, "RUTA_LOCK", str(ruta_lock))
    monkeypatch.setattr(vigilancia_rama, "CARPETA_INFORMES", str(carpeta_inf))
    monkeypatch.setattr(gestion_radicados, "RUTA_JSON", str(ruta_rad))
    monkeypatch.setattr(terminos_rama, "RUTA_JSON", str(ruta_rad))
    monkeypatch.setattr(terminos_rama, "RUTA_TERMINOS", str(ruta_term))
    monkeypatch.setattr(terminos_rama, "CARPETA_SALIDA", str(tmp_path))
    monkeypatch.setattr(terminos_rama, "RUTA_XLSX", str(tmp_path / "Control_Terminos.xlsx"))
    monkeypatch.setattr(bitacora_consultorio, "CARPETA_BITACORA", str(tmp_path / "Bitacora"))
    monkeypatch.setattr(bitacora_consultorio, "RUTA_LOG", str(tmp_path / "Bitacora" / "bitacora_gestion.json"))
    monkeypatch.setattr(aprendizaje_autonomo, "registrar_resultado_procesos", lambda **kw: None)
    monkeypatch.setenv(degradacion_servicios.ENV_RUTA_CHECKPOINTS, str(tmp_path / "estado_degradado.json"))
    monkeypatch.setattr(bitacora_ejecucion, "registrar", lambda *a, **kw: None)

    notificaciones = []
    monkeypatch.setattr(vigilancia_rama, "_notificar_escritorio", lambda t, c: notificaciones.append((t, c)))

    def fake_script(nombre_script, args=None, timeout=240, deadline_pared=None, **_kw):
        if nombre_script == "revisar_rama.py":
            revisar_rama.aplicar_resultados_a_radicados(
                {"11001310300120260000100": {
                    "estado": "ok_con_resultados",
                    "detalle": "1 publicación",
                    "items": [{
                        "titulo": "ESTADO_215.pdf",
                        "texto": "ESTADO_215.pdf",
                        "fecha_iso": "",
                        "fecha_publicacion_conocida": False,
                    }],
                    "fases_verificadas": ["corto"],
                    "fases_truncadas": [],
                }},
                "2026-12-16",
                "2026-12-16 09:00",
                ruta=str(ruta_rad),
            )
            return True, "ok"
        return True, "ok"

    monkeypatch.setattr(vigilancia_rama, "_ejecutar_script", fake_script)

    estado = vigilancia_rama.ciclo_vigilancia(notificar=True)
    proc = json.loads(ruta_rad.read_text(encoding="utf-8"))["procesos"][0]
    assert len(proc["novedades"]) == 1
    nov = proc["novedades"][0]
    assert nov["fecha_publicacion"] == ""
    assert nov["fecha_deteccion"] == "2026-12-16"
    assert nov["rotulo_fecha"] == "fecha de publicación desconocida · detectada 2026-12-16"
    assert len(estado["hallazgos_nuevos"]) == 1
    assert notificaciones
    assert "fecha de publicación desconocida · detectada 2026-12-16" in notificaciones[0][1]
    assert "()" not in notificaciones[0][1]
    alerta_txt = ruta_alerta.read_text(encoding="utf-8")
    assert "fecha de publicación desconocida · detectada 2026-12-16" in alerta_txt
    assert "()" not in alerta_txt


def test_notificacion_retraso_deteccion_y_vacio_sin_parentesis():
    linea_vacia = vigilancia_rama.formatear_linea_hallazgo({
        "nombre": "NOMBRE A CONTRA NOMBRE B",
        "fecha": "",
        "titulo": "ESTADO_215.pdf",
    })
    assert "()" not in linea_vacia
    assert "(fecha desconocida)" in linea_vacia

    linea_retraso = vigilancia_rama.formatear_linea_hallazgo({
        "nombre": "NOMBRE A CONTRA NOMBRE B",
        "fecha_publicacion": "2026-12-11",
        "fecha_deteccion": "2026-12-16",
        "titulo": "ESTADO_215.pdf",
    })
    assert "Detectada con 3 días de retraso" in linea_retraso

    linea_sin_retraso = vigilancia_rama.formatear_linea_hallazgo({
        "nombre": "NOMBRE A CONTRA NOMBRE B",
        "fecha_publicacion": "2026-12-11",
        "fecha_deteccion": "2026-12-14",
        "titulo": "ESTADO_215.pdf",
    })
    assert "retraso" not in linea_sin_retraso


def test_ui_aviso_no_confirmadas_sin_spam_por_ciclo():
    aviso1 = ui_html.evaluar_aviso_no_confirmadas({
        "errores_portal": 5,
        "ultima_revision": "2026-12-16 09:00:00",
    }, "")
    assert aviso1["mostrar"] is True
    assert aviso1["mensaje"] == "5 procesos no se pudieron confirmar en la última revisión"
    assert aviso1["emitir_toast"] is True

    aviso_rep = ui_html.evaluar_aviso_no_confirmadas({
        "errores_portal": 5,
        "ultima_revision": "2026-12-16 09:00:00",
    }, aviso1["ciclo_id"])
    assert aviso_rep["mostrar"] is True
    assert aviso_rep["emitir_toast"] is False

    aviso_nuevo = ui_html.evaluar_aviso_no_confirmadas({
        "errores_portal": 2,
        "ultima_revision": "2026-12-16 09:15:00",
    }, aviso1["ciclo_id"])
    assert aviso_nuevo["mostrar"] is True
    assert aviso_nuevo["mensaje"] == "2 procesos no se pudieron confirmar en la última revisión"
    assert aviso_nuevo["emitir_toast"] is True

    aviso_ok = ui_html.evaluar_aviso_no_confirmadas({
        "errores_portal": 0,
        "ultima_revision": "2026-12-16 09:30:00",
    }, aviso_nuevo["ciclo_id"])
    assert aviso_ok["mostrar"] is False
    assert aviso_ok["emitir_toast"] is False


def test_formatear_publicacion_conserva_etiqueta_sin_actuaciones_en_rama():
    res_con_fecha = ui_html._formatear_publicacion_ui(ui_html._resumen_rama_proceso({
        "estado_consulta": "ok_sin_resultados",
        "historial_portal": [],
        "ultimas_publicaciones_visibles": [{
            "fecha": "2026-11-20",
            "archivo": "estado_215.pdf",
            **_VERIF,
        }],
    }))
    assert res_con_fecha["estadoActuacion"] == "publicacion_estado"
    assert res_con_fecha["tipoActuacion"] == "publicacion"
    assert res_con_fecha["conNovedad"] is False
    assert res_con_fecha["etiquetaEstado"] == "Publicación en estado: 20 Nov 2026"

    res_con_num = ui_html._formatear_publicacion_ui(ui_html._resumen_rama_proceso({
        "estado_consulta": "ok_sin_resultados",
        "ultimas_publicaciones_visibles": [{
            "fecha": "2026-11-20",
            "numero_estado": "215-2026",
            "archivo": "estado_215.pdf",
            **_VERIF,
        }],
    }))
    assert "Publicación en estado 215-2026" in res_con_num["etiquetaEstado"]
    assert "20 Nov 2026" in res_con_num["etiquetaEstado"]

    res_det = ui_html._formatear_publicacion_ui(ui_html._resumen_rama_proceso({
        "estado_consulta": "ok_sin_resultados",
        "ultimas_publicaciones_visibles": [{
            "fecha": "",
            "fecha_detectada": "2026-12-16",
            "archivo": "estado_215.pdf",
            **_VERIF,
        }],
    }))
    assert "Publicación sin fecha" in res_det["etiquetaEstado"]
    assert "2026-12-16" in res_det["etiquetaEstado"]


def test_ok_sin_resultados_ignora_historial_portal_viejo():
    resumen = ui_html._resumen_rama_proceso({
        "estado_consulta": "ok_sin_resultados",
        "historial_portal": [{"titulo": "Auto viejo de prueba", "fecha_iso": "2026-12-15", **_VERIF}],
        "novedades": [{"titulo": "Auto viejo de prueba", "fecha_iso": "2026-12-15", **_VERIF}],
        "ultimas_publicaciones_visibles": [{
            "fecha": "2026-11-20",
            "archivo": "estado_215.pdf",
            **_VERIF,
        }],
    })
    assert resumen["estadoActuacion"] == "publicacion_estado"
    assert resumen["tipoActuacion"] == "publicacion"
    assert resumen["conNovedad"] is False
    assert "Publicación en estado" in resumen["etiquetaEstado"]
    assert "Sin actuaciones en la Rama" not in resumen["etiquetaEstado"]

    resumen_vacio = ui_html._resumen_rama_proceso({
        "estado_consulta": "ok_sin_resultados",
        "historial_portal": [{"titulo": "Auto viejo de prueba", "fecha_iso": "2026-12-15", **_VERIF}],
        "ultimas_publicaciones_visibles": [],
    })
    assert resumen_vacio["estadoActuacion"] == "sin_actuaciones"
    assert resumen_vacio["tipoActuacion"] == "ninguna"


def test_publicacion_reciente_nunca_con_novedad_ni_chip_verde(monkeypatch):
    from datetime import date
    from pathlib import Path
    import carpeta_probatoria
    import casos

    hoy_iso = date.today().isoformat()
    res_pub = ui_html._formatear_publicacion_ui(ui_html._resumen_rama_proceso({
        "estado_consulta": "ok_con_resultados",
        "historial_portal": [{
            "titulo": "ESTADO_999.pdf",
            "fecha_iso": hoy_iso,
            "numero_estado": "999-2026",
            **_VERIF,
        }],
    }))
    assert res_pub["tipoActuacion"] == "publicacion"
    assert res_pub["conNovedad"] is False

    res_act = ui_html._formatear_publicacion_ui(ui_html._resumen_rama_proceso({
        "estado_consulta": "ok_con_resultados",
        "historial_portal": [{
            "titulo": "Auto admite demanda",
            "fecha_iso": hoy_iso,
            **_VERIF,
        }],
    }))
    assert res_act["tipoActuacion"] == "actuacion"
    assert res_act["conNovedad"] is True

    proc_pub = {
        "radicado": "13001311000720260099100",
        "nombre": "PERSONA UNO CONTRA PERSONA DOS",
        "despacho": "JUZGADO 001 FICTICIO",
        "estado_consulta": "ok_con_resultados",
        "historial_portal": [{"titulo": "ESTADO_999.pdf", "fecha_iso": hoy_iso, **_VERIF}],
    }
    proc_act = {
        "radicado": "13001311000720260099200",
        "nombre": "PERSONA TRES CONTRA PERSONA CUATRO",
        "despacho": "JUZGADO 002 FICTICIO",
        "estado_consulta": "ok_con_resultados",
        "historial_portal": [{"titulo": "Auto admite demanda", "fecha_iso": hoy_iso, **_VERIF}],
    }
    monkeypatch.setattr(gestion_radicados, "reconciliar_procesos_activos", lambda: None)
    monkeypatch.setattr(gestion_radicados, "cargar_db", lambda: {"procesos": [proc_pub, proc_act]})
    monkeypatch.setattr(vigilancia_rama, "cargar_procesos", lambda: [proc_pub, proc_act])
    monkeypatch.setattr(casos, "agenda", lambda dias=3650: [])
    monkeypatch.setattr(casos, "_terminos", lambda: [])
    monkeypatch.setattr(casos, "get_meta", lambda rad: {"prioridad": "media"})
    monkeypatch.setattr(terminos_rama, "alertas_terminos_radicado", lambda incluir_amarillo=True: [])
    monkeypatch.setattr(carpeta_probatoria, "resumen_carpeta_probatoria", lambda rad, crear=False: None)

    win = ui_html.HtmlAvatarWindow.__new__(ui_html.HtmlAvatarWindow)
    win._vig_timer = True
    win._cargar_novedades = lambda: {}
    win._sincronizar_aviso_vigilancia = lambda: None
    lista = {item["radicado"]: item for item in win._lista_procesos()}
    assert lista["13001311000720260099100"]["tipoActuacion"] == "publicacion"
    assert lista["13001311000720260099100"]["conNovedad"] is False
    assert lista["13001311000720260099200"]["tipoActuacion"] == "actuacion"
    assert lista["13001311000720260099200"]["conNovedad"] is True

    html = Path(ui_html.__file__).with_name("gemma_ui.html").read_text(encoding="utf-8")
    assert "p.tipoActuacion !== 'actuacion'" in html
    assert "publicacionReciente(p)" in html


def test_aviso_no_confirmadas_no_repite_por_ultima_revision_y_detecta_cambio_de_conjunto():
    from datetime import datetime, timedelta

    base = datetime.now() - timedelta(hours=2)
    ts = lambda minutos: (base + timedelta(minutes=minutos)).strftime("%Y-%m-%d %H:%M:%S")

    # Mismo conteo y conjunto tras 15 minutos con nueva ultima_revision -> no repite toast
    av1 = ui_html.evaluar_aviso_no_confirmadas({
        "errores_portal": 2,
        "radicados_pendientes": ["13001311000720260011100", "13001311000720260022200"],
        "ultima_revision": ts(0),
    }, "")
    assert av1["mostrar"] is True
    assert av1["emitir_toast"] is True

    av2 = ui_html.evaluar_aviso_no_confirmadas({
        "errores_portal": 2,
        "radicados_pendientes": ["13001311000720260022200", "13001311000720260011100"],
        "ultima_revision": ts(15),
    }, av1["ciclo_id"])
    assert av2["mostrar"] is True
    assert av2["emitir_toast"] is False

    # Cambia el conjunto con mismo conteo -> vuelve a avisar
    av3 = ui_html.evaluar_aviso_no_confirmadas({
        "errores_portal": 2,
        "radicados_pendientes": ["13001311000720260011100", "13001311000720260033300"],
        "ultima_revision": ts(30),
    }, av2["ciclo_id"])
    assert av3["mostrar"] is True
    assert av3["emitir_toast"] is True

    # Pasa a 0 y luego vuelve a >0 en _sincronizar_aviso_vigilancia -> avisa de nuevo
    win = ui_html.HtmlAvatarWindow.__new__(ui_html.HtmlAvatarWindow)
    eventos = []
    win._js = lambda canal, *args: eventos.append((canal, args))
    win._sincronizar_aviso_vigilancia({
        "errores_portal": 1,
        "radicados_pendientes": ["13001311000720260011100"],
        "ultima_revision": ts(45),
    })
    win._sincronizar_aviso_vigilancia({
        "errores_portal": 0,
        "radicados_pendientes": [],
        "ultima_revision": ts(60),
    })
    win._sincronizar_aviso_vigilancia({
        "errores_portal": 1,
        "radicados_pendientes": ["13001311000720260011100"],
        "ultima_revision": ts(75),
    })
    toasts = [e for e in eventos if e[0] == "toast"]
    assert len(toasts) == 2
