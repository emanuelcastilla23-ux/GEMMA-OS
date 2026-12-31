"""Pruebas del puente Python <-> JS para copilot_ui.html (sin red ni datos reales)."""

from __future__ import annotations

import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
import pytest

from copilot import engine as _copilot_engine
from copilot.ui_web import CopilotWebBridge


@pytest.fixture(autouse=True)
def _mock_motor_offline(monkeypatch) -> None:
    """Evita llamadas reales a motor.responder durante pruebas offline."""
    import motor

    def _sin_ia(*_args, **_kwargs):
        raise RuntimeError("offline test mock")

    monkeypatch.setattr(motor, "responder", _sin_ia)
    monkeypatch.setattr(_copilot_engine, "_llamar_gemma_os", _sin_ia)


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_bridge_listar_radicados_y_pdfs(tmp_path: Path) -> None:
    _app()
    rad_file = tmp_path / "radicados.json"
    rad_file.write_text(
        json.dumps(
            {
                "procesos": [
                    {
                        "radicado": "13001-31-10-007-2026-00570-00",
                        "nombre": "Adjudicación de Apoyo",
                        "despacho": "Juzgado 007 de Familia",
                        "clase": "Familia",
                        "activo": True,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    caso_dir = tmp_path / "casos" / "13001311000720260057000"
    caso_dir.mkdir(parents=True)
    pdf = caso_dir / "auto_inadmite.pdf"
    pdf.write_bytes(b"%PDF-1.4 demo")

    bridge = CopilotWebBridge(
        guiones_dir=tmp_path / "guiones",
        resumenes_dir=tmp_path / "resumenes",
        radicados_path=rad_file,
        casos_dir=tmp_path / "casos",
        api_key="",
    )

    res = json.loads(bridge.listar_radicados())
    assert res["ok"] is True
    assert len(res["radicados"]) == 1
    item = res["radicados"][0]
    assert item["radicado"] == "13001-31-10-007-2026-00570-00"
    assert item["jurisdiccion"] == "familia"
    assert len(item["pdfs"]) == 1
    assert item["pdfs"][0]["nombre"] == "auto_inadmite.pdf"


def test_bridge_generar_guardar_abrir_y_eliminar_guion(tmp_path: Path) -> None:
    _app()
    bridge = CopilotWebBridge(
        guiones_dir=tmp_path / "guiones",
        resumenes_dir=tmp_path / "resumenes",
        radicados_path=tmp_path / "no_existe.json",
        casos_dir=tmp_path / "casos",
        api_key="",
    )

    gen = json.loads(
        bridge.generar_guion(
            json.dumps(
                {
                    "titulo": "Audiencia Inicial Civil",
                    "jurisdiccion": "civil",
                    "rol_procesal": "Apoderado demandante",
                    "radicado": "13001-31-03-001-2026-00111-00",
                    "hechos": "Incumplimiento contractual de compraventa.",
                    "testigos": ["Juan Pérez"],
                    "rutas_pdf": [],
                }
            )
        )
    )
    assert gen["ok"] is True
    guion = gen["guion"]
    assert guion["jurisdiccion"] == "civil"
    assert len(guion["etapas"]) >= 1

    # Modificar texto de la primera etapa y guardar
    guion["etapas"][0]["intervencion_sugerida"] = "Intervención editada en prueba."
    saved = json.loads(bridge.guardar_guion(json.dumps(guion)))
    assert saved["ok"] is True
    guion_id = saved["guion_id"]
    assert Path(saved["ruta"]).is_file()

    listed = json.loads(bridge.listar_guiones())
    assert listed["ok"] is True
    assert any(g["guion_id"] == guion_id for g in listed["guiones"])

    opened = json.loads(bridge.abrir_guion(guion_id))
    assert opened["ok"] is True
    assert opened["guion"]["etapas"][0]["intervencion_sugerida"] == "Intervención editada en prueba."

    deleted = json.loads(bridge.eliminar_guion(guion_id))
    assert deleted["ok"] is True
    assert deleted["eliminado"] is True
    listed_after = json.loads(bridge.listar_guiones())
    assert listed_after["guiones"] == []


def test_bridge_evaluar_nota_rapida_resumen_y_efimero(tmp_path: Path) -> None:
    _app()
    resumenes_dir = tmp_path / "resumenes"
    bridge = CopilotWebBridge(
        guiones_dir=tmp_path / "guiones",
        resumenes_dir=resumenes_dir,
        radicados_path=tmp_path / "no_existe.json",
        casos_dir=tmp_path / "casos",
        api_key="",
    )

    bridge.generar_guion(
        json.dumps(
            {
                "titulo": "Audiencia Penal",
                "jurisdiccion": "penal",
                "rol_procesal": "Defensa",
                "radicado": "13001-60-01-128-2026-00999-00",
            }
        )
    )

    obj = json.loads(
        bridge.evaluar_nota_rapida(
            json.dumps(
                {
                    "texto": "¿No es cierto que usted salió corriendo a las 10pm?",
                    "etapa": "Interrogatorio directo",
                    "jurisdiccion": "penal",
                }
            )
        )
    )
    assert obj["ok"] is True
    assert obj["resultado"]["hay_objecion"] is True
    assert obj["total_alertas"] == 1

    reaj = json.loads(
        bridge.evaluar_nota_rapida(
            json.dumps(
                {
                    "texto": "No recuerdo la fecha, antes dije otra fecha distinta.",
                    "etapa": "Contrainterrogatorio",
                    "jurisdiccion": "penal",
                }
            )
        )
    )
    assert reaj["ok"] is True
    assert reaj["resultado"]["hay_reajuste"] is True
    assert reaj["total_alertas"] == 2
    assert reaj["total_notas"] == 2

    res = json.loads(bridge.guardar_resumen(""))
    assert res["ok"] is True
    assert Path(res["ruta_json"]).is_file()
    assert Path(res["ruta_md"]).is_file()
    assert Path(res["ruta_json"]).parent == resumenes_dir

    # Cierre efímero limpia RAM
    cerrado = json.loads(bridge.cerrar_efimero())
    assert cerrado["ok"] is True
    assert bridge.historial_notas == []
    assert bridge.historial_alertas == []


def test_bridge_modo_ventana_signal(tmp_path: Path) -> None:
    _app()
    bridge = CopilotWebBridge(
        guiones_dir=tmp_path / "guiones",
        resumenes_dir=tmp_path / "resumenes",
        radicados_path=tmp_path / "no_existe.json",
        casos_dir=tmp_path / "casos",
        api_key="",
    )
    modos: list[str] = []
    estados_vivo: list[str] = []
    bridge.solicitar_modo_ventana.connect(modos.append)
    bridge.solicitar_estado_vivo.connect(estados_vivo.append)

    res = json.loads(bridge.cambiar_modo_ventana("vivo"))
    assert res["ok"] is True
    assert res["modo"] == "vivo"
    bridge.cambiar_modo_ventana("menu")
    assert modos == ["vivo", "menu"]

    assert json.loads(bridge.ajustar_modo_altura_vivo("guion"))["modo_altura"] == "guion"
    assert json.loads(bridge.ajustar_modo_altura_vivo("sala"))["modo_altura"] == "sala"
    assert json.loads(bridge.ajustar_modo_altura_vivo("expandido"))["modo_altura"] == "expandido"
    assert json.loads(bridge.ajustar_modo_altura_vivo("compacto"))["modo_altura"] == "compacto"
    assert estados_vivo == ["guion", "sala", "expandido", "compacto"]


def test_bridge_sala_mapeo_1a1_roles_y_limpieza_efimera(tmp_path: Path) -> None:
    _app()
    bridge = CopilotWebBridge(
        guiones_dir=tmp_path / "guiones",
        resumenes_dir=tmp_path / "resumenes",
        radicados_path=tmp_path / "no_existe.json",
        casos_dir=tmp_path / "casos",
        api_key="",
    )
    bridge.generar_guion(
        json.dumps(
            {
                "titulo": "Audiencia Civil de Prueba",
                "jurisdiccion": "civil",
                "rol_procesal": "Apoderado",
                "hechos": "El contrato se firmó el 10 de mayo en Cartagena.",
            }
        )
    )

    # Mapeo 1-a-1: asignar Voz 1 a Contraparte y luego moverla a Testigo
    r1 = json.loads(bridge.asignar_voz_rol("Voz 1", "Contraparte"))
    assert r1["ok"] is True
    assert r1["mapa_voces"] == {"Contraparte": "Voz 1"}

    r2 = json.loads(bridge.asignar_voz_rol("Voz 1", "Testigo"))
    assert r2["ok"] is True
    assert r2["mapa_voces"] == {"Testigo": "Voz 1"}
    assert "Contraparte" not in r2["mapa_voces"]

    # Asignar Voz 2 a Juez y Micrófono (Tú) a Tú
    bridge.asignar_voz_rol("Voz 2", "Juez")
    bridge.asignar_voz_rol("Voz 3", "Contraparte")
    bridge.asignar_voz_rol("Micrófono (Tú)", "Tú")

    # 1) Contraparte con pregunta sugestiva -> SÍ dispara objeción
    ev_contra = json.loads(
        bridge.evaluar_nota_rapida(
            json.dumps(
                {
                    "texto": "¿No es cierto que usted firmó sin leer?",
                    "etapa": "Interrogatorio",
                    "voz_id": "Voz 3",
                }
            )
        )
    )
    assert ev_contra["ok"] is True
    assert ev_contra["rol_interviniente"] == "Contraparte"
    assert ev_contra["nota_etiquetada"].startswith("[CONTRAPARTE]")
    assert ev_contra["resultado"]["hay_objecion"] is True
    assert ev_contra["resultado"]["frase_juez"] != ""

    # 2) Juez con texto que parecería sugestivo -> NUNCA dispara objeción
    ev_juez = json.loads(
        bridge.evaluar_nota_rapida(
            json.dumps(
                {
                    "texto": "¿No es cierto que se conceden 5 días para aportar el recibo?",
                    "etapa": "Saneamiento",
                    "voz_id": "Voz 2",
                }
            )
        )
    )
    assert ev_juez["ok"] is True
    assert ev_juez["rol_interviniente"] == "Juez"
    assert ev_juez["nota_etiquetada"].startswith("[JUEZ]")
    assert ev_juez["resultado"]["hay_objecion"] is False
    assert ev_juez["resultado"]["tipo"] == "orden"

    # 3) Testigo con contradicción -> dispara reajuste / repregunta
    ev_testigo = json.loads(
        bridge.evaluar_nota_rapida(
            json.dumps(
                {
                    "texto": "No recuerdo, antes dije otra fecha distinta.",
                    "etapa": "Práctica de pruebas",
                    "voz_id": "Voz 1",
                }
            )
        )
    )
    assert ev_testigo["ok"] is True
    assert ev_testigo["rol_interviniente"] == "Testigo"
    assert ev_testigo["nota_etiquetada"].startswith("[TESTIGO]")
    assert ev_testigo["resultado"]["hay_objecion"] is False
    assert ev_testigo["resultado"]["hay_reajuste"] is True
    assert ev_testigo["resultado"]["pregunta_sugerida"] != ""

    # 4) Tú -> evalúa objetivo de la etapa sin objeción
    ev_tu = json.loads(
        bridge.evaluar_nota_rapida(
            json.dumps(
                {
                    "texto": "¿Qué día exacto se celebró el contrato en Cartagena?",
                    "etapa": "Interrogatorio directo",
                    "voz_id": "Micrófono (Tú)",
                }
            )
        )
    )
    assert ev_tu["ok"] is True
    assert ev_tu["rol_interviniente"] == "Tú"
    assert ev_tu["nota_etiquetada"].startswith("[TÚ]")
    assert ev_tu["resultado"]["hay_objecion"] is False
    assert ev_tu["resultado"]["tipo"] == "evaluacion"

    # Desasignar voz y validar historial en estado de sala
    estado = json.loads(bridge.obtener_estado_sala())
    assert estado["ultima_por_rol"]["Contraparte"] is not None
    assert estado["ultima_por_rol"]["Juez"] is not None
    assert estado["ultima_por_rol"]["Testigo"] is not None
    assert estado["ultima_por_rol"]["Tú"] is not None

    r_un = json.loads(bridge.asignar_voz_rol("Sin asignar", "Testigo"))
    assert "Testigo" not in r_un["mapa_voces"]

    # Limpieza efímera purga todo el estado en RAM
    bridge.seleccionar_hablante("Contraparte")
    assert bridge.hablante_activo == "Contraparte"
    cerrado = json.loads(bridge.cerrar_efimero())
    assert cerrado["ok"] is True
    assert bridge.mapa_voces == {}
    assert bridge.hablante_activo == ""
    assert all(len(v) == 0 for v in bridge.historial_por_rol.values())
    assert bridge.historial_notas == []
    assert bridge.historial_alertas == []
    assert bridge.ajustes_en_vivo == []


def test_bridge_guion_etapa_y_ajustes_en_vivo_ram(tmp_path: Path) -> None:
    _app()
    bridge = CopilotWebBridge(
        guiones_dir=tmp_path / "guiones",
        resumenes_dir=tmp_path / "resumenes",
        radicados_path=tmp_path / "no_existe.json",
        casos_dir=tmp_path / "casos",
        api_key="",
    )

    # Sin guion cargado -> devuelve tiene_guion=False
    vacio = json.loads(bridge.obtener_guion_etapa(0))
    assert vacio["ok"] is True
    assert vacio["tiene_guion"] is False
    assert vacio["etapa"] is None
    assert vacio["ajustes_en_vivo"] == []

    # Generar guion y consultar etapas activas
    gen = json.loads(
        bridge.generar_guion(
            json.dumps(
                {
                    "titulo": "Audiencia Laboral",
                    "jurisdiccion": "laboral",
                    "rol_procesal": "Apoderado",
                    "testigos": ["Carlos Ruiz"],
                }
            )
        )
    )
    assert gen["ok"] is True
    total_etapas = len(gen["guion"]["etapas"])
    assert total_etapas >= 1

    e0 = json.loads(bridge.obtener_guion_etapa(0))
    assert e0["ok"] is True
    assert e0["tiene_guion"] is True
    assert e0["indice"] == 0
    assert e0["total_etapas"] == total_etapas
    assert e0["etapa"]["nombre"] == gen["guion"]["etapas"][0]["nombre"]

    # Índice fuera de rango se ajusta al último disponible
    e_last = json.loads(bridge.obtener_guion_etapa(999))
    assert e_last["indice"] == total_etapas - 1

    # Nota rápida (objeción) y transcripción (reajuste) alimentan ajustes_en_vivo en RAM
    obj = json.loads(
        bridge.evaluar_nota_rapida(
            json.dumps(
                {
                    "texto": "¿No es cierto que usted salió corriendo a las 10pm?",
                    "etapa": "Interrogatorio",
                    "jurisdiccion": "laboral",
                    "rol_interviniente": "Contraparte",
                }
            )
        )
    )
    assert obj["ok"] is True
    assert len(obj["ajustes_en_vivo"]) == 1
    assert obj["ajustes_en_vivo"][0]["tipo"] == "objecion"

    tr = json.loads(
        bridge.procesar_transcripcion(
            "No recuerdo, antes dije otra fecha distinta.",
            "Voz 1",
            "Contrainterrogatorio",
        )
    )
    assert tr["ok"] is True
    assert len(tr["ajustes_en_vivo"]) == 2
    assert tr["ajustes_en_vivo"][0]["tipo"] == "reajuste"

    lista = json.loads(bridge.obtener_ajustes_en_vivo())
    assert lista["ok"] is True
    assert lista["total"] == 2

    # Cierre efímero purga ajustes_en_vivo
    cerrado = json.loads(bridge.cerrar_efimero())
    assert cerrado["ok"] is True
    assert bridge.ajustes_en_vivo == []
    assert json.loads(bridge.obtener_ajustes_en_vivo())["total"] == 0


def test_bridge_seleccionar_pdfs_locales_y_generar_guion(tmp_path: Path, monkeypatch) -> None:
    from unittest.mock import MagicMock

    import copilot.ui_web as ui_web

    _app()
    pdf_radicado = tmp_path / "demanda_radicado.pdf"
    pdf_adjunto = tmp_path / "anexo_real_usuario.pdf"
    pdf_radicado.write_bytes(b"%PDF-1.4 radicado")
    pdf_adjunto.write_bytes(b"%PDF-1.4 adjunto")

    monkeypatch.setattr(
        ui_web.QFileDialog,
        "getOpenFileNames",
        lambda *args, **kwargs: ([str(pdf_adjunto), str(pdf_adjunto)], "Documentos PDF (*.pdf)"),
    )

    mock_generar = MagicMock(
        return_value=ui_web.GuionAudiencia(
            titulo="Audiencia con PDFs",
            jurisdiccion="civil",
            rol_procesal="Apoderado",
            documentos_fuente=[str(pdf_radicado), str(pdf_adjunto)],
        )
    )
    monkeypatch.setattr(ui_web, "generar_guion", mock_generar)

    bridge = CopilotWebBridge(
        guiones_dir=tmp_path / "guiones",
        resumenes_dir=tmp_path / "resumenes",
        radicados_path=tmp_path / "no_existe.json",
        casos_dir=tmp_path / "casos",
        api_key="",
    )

    sel = json.loads(bridge.seleccionar_pdfs_locales())
    assert sel["ok"] is True
    assert sel["rutas"] == [str(pdf_adjunto)]
    assert sel["pdfs"] == [{"nombre": "anexo_real_usuario.pdf", "ruta": str(pdf_adjunto)}]

    rutas_totales = [str(pdf_radicado), *sel["rutas"]]
    gen = json.loads(
        bridge.generar_guion(
            json.dumps(
                {
                    "titulo": "Audiencia con PDFs",
                    "jurisdiccion": "civil",
                    "rol_procesal": "Apoderado",
                    "rutas_pdf": rutas_totales,
                }
            )
        )
    )
    assert gen["ok"] is True
    assert mock_generar.call_count == 1
    assert mock_generar.call_args.kwargs["rutas_pdf"] == [str(pdf_radicado), str(pdf_adjunto)]


def test_historial_sala_acotado_15_y_contradiccion_previa(tmp_path: Path, monkeypatch) -> None:
    from copilot.engine import evaluar_intervencion_en_vivo
    import copilot.ui_web as ui_web

    _app()
    bridge = CopilotWebBridge(
        guiones_dir=tmp_path / "guiones",
        resumenes_dir=tmp_path / "resumenes",
        radicados_path=tmp_path / "no_existe.json",
        casos_dir=tmp_path / "casos",
        api_key="",
    )
    bridge.generar_guion(
        json.dumps(
            {
                "titulo": "Audiencia Civil Memoria",
                "jurisdiccion": "civil",
                "rol_procesal": "Apoderado demandante",
                "hechos": "Compraventa celebrada en Cartagena.",
                "testigos": ["Ana Gómez"],
            }
        )
    )

    capturados: list[list[dict]] = []
    orig_eval = ui_web.evaluar_intervencion_en_vivo

    def _spy(*args, **kwargs):
        capturados.append(list(kwargs.get("historial_sala") or []))
        return orig_eval(*args, **kwargs)

    monkeypatch.setattr(ui_web, "evaluar_intervencion_en_vivo", _spy)

    # 18 turnos -> la ventana en RAM debe quedar acotada a 15
    for i in range(18):
        res = json.loads(
            bridge.evaluar_nota_rapida(
                json.dumps(
                    {
                        "texto": f"Manifestación número {i} sobre el trámite procesal.",
                        "etapa": "Saneamiento",
                        "rol_interviniente": "Juez",
                    }
                )
            )
        )
        assert res["ok"] is True
        assert res["historial_sala_count"] == min(i + 1, 15)

    assert len(bridge.historial_sala) == 15
    assert "número 17" in bridge.historial_sala[-1]["texto"]
    assert "número 2" not in bridge.historial_sala[0]["texto"]
    assert len(capturados[-1]) == 15

    # Contradicción directa del testigo contra un turno previo en historial_sala
    bridge.evaluar_nota_rapida(
        json.dumps(
            {
                "texto": "El testigo afirma que el contrato se firmó el 10 de mayo de 2025.",
                "etapa": "Interrogatorio",
                "rol_interviniente": "Testigo",
            }
        )
    )
    contra = json.loads(
        bridge.evaluar_nota_rapida(
            json.dumps(
                {
                    "texto": "El testigo declara que el contrato se firmó el 22 de agosto de 2025.",
                    "etapa": "Contrainterrogatorio",
                    "rol_interviniente": "Testigo",
                }
            )
        )
    )
    assert contra["ok"] is True
    assert contra["resultado"]["tipo"] == "contradiccion"
    assert contra["resultado"]["hay_reajuste"] is True
    assert "10" in contra["resultado"]["pregunta_sugerida"]

    # Compatibilidad retroactiva: llamada posicional sin historial_sala
    directa = evaluar_intervencion_en_vivo(
        bridge.guion_actual,
        "Interrogatorio",
        "¿No es cierto que usted salió?",
        "civil",
        "Contraparte",
        api_key="",
    )
    assert directa["hay_objecion"] is True


def test_consultar_copiloto_no_ensucia_tarjetas_y_purga_efimera(tmp_path: Path) -> None:
    from copilot.engine import consultar_copiloto_en_vivo

    _app()
    bridge = CopilotWebBridge(
        guiones_dir=tmp_path / "guiones",
        resumenes_dir=tmp_path / "resumenes",
        radicados_path=tmp_path / "no_existe.json",
        casos_dir=tmp_path / "casos",
        api_key="",
    )
    bridge.generar_guion(
        json.dumps(
            {
                "titulo": "Audiencia Civil Consulta",
                "jurisdiccion": "civil",
                "rol_procesal": "Apoderado",
                "hechos": "Cobro ejecutivo de pagaré.",
            }
        )
    )
    bridge.evaluar_nota_rapida(
        json.dumps(
            {
                "texto": "El pagaré venció el 15 de marzo de 2025.",
                "etapa": "Pruebas",
                "rol_interviniente": "Testigo",
            }
        )
    )

    # Snapshot previo del estado de las 4 tarjetas y memoria de sala
    notas_antes = list(bridge.historial_notas)
    alertas_antes = list(bridge.historial_alertas)
    ajustes_antes = list(bridge.ajustes_en_vivo)
    sala_antes = list(bridge.historial_sala)
    por_rol_antes = {k: list(v) for k, v in bridge.historial_por_rol.items()}

    # Función pura del motor
    direct = consultar_copiloto_en_vivo(
        bridge.guion_actual,
        "Pruebas",
        "¿Qué artículo del CGP invoco para objetar?",
        "civil",
        historial_sala=bridge.historial_sala,
        api_key="",
    )
    assert direct["respuesta"]
    assert direct["fundamento_normativo"]
    assert direct["frase_sugerida"]

    # Slot del bridge con prefijo `?`
    res = json.loads(
        bridge.consultar_copiloto("? redáctame en 3 líneas una reposición contra el auto")
    )
    assert res["ok"] is True
    assert res["respuesta"]
    assert "318" in res["fundamento_normativo"]
    assert res["frase_sugerida"]
    assert res["total_consultas"] == 1
    assert len(bridge.historial_consultas) == 1

    # No debe ensuciar ninguna tarjeta de rol ni historial de sala
    assert bridge.historial_notas == notas_antes
    assert bridge.historial_alertas == alertas_antes
    assert bridge.ajustes_en_vivo == ajustes_antes
    assert bridge.historial_sala == sala_antes
    assert bridge.historial_por_rol == por_rol_antes

    # Cierre efímero purga historial_sala e historial_consultas
    cerrado = json.loads(bridge.cerrar_efimero())
    assert cerrado["ok"] is True
    assert cerrado["historial_sala_count"] == 0
    assert cerrado["total_consultas"] == 0
    assert bridge.historial_sala == []
    assert bridge.historial_consultas == []
