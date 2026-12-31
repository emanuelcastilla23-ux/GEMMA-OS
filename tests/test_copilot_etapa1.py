"""Pruebas unitarias — Etapa 1 de GEMMA Copilot de Audiencias."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

LAB_ROOT = Path(__file__).resolve().parent.parent
if str(LAB_ROOT) not in sys.path:
    sys.path.insert(0, str(LAB_ROOT))

from copilot.reglas_procesales import (
    PLANTILLAS_PROCESALES,
    crear_guion_desde_plantilla,
    listar_jurisdicciones,
    obtener_causales_objecion,
    obtener_plantilla,
)
from copilot.schemas import (
    AlertaObjecion,
    EtapaAudiencia,
    GuionAudiencia,
    PreguntaTestigo,
)
from copilot.storage import (
    cargar_guion,
    eliminar_guion,
    guardar_guion,
    listar_guiones,
    listar_pdfs_radicado,
    listar_radicados_gemma,
)


def test_schemas_roundtrip_json() -> None:
    pregunta = PreguntaTestigo(
        testigo="María Pérez",
        texto="¿Qué ocurrió el 10 de marzo?",
        objetivo="Acreditar incumplimiento",
        tipo="directo",
        orden=1,
    )
    alerta = AlertaObjecion(
        codigo="CGP-SUG",
        nombre="Sugestiva",
        fundamento="Art. 220 CGP",
        descripcion="Induce respuesta",
    )
    etapa = EtapaAudiencia(
        orden=1,
        nombre="Práctica de pruebas",
        objetivo="Interrogar testigos",
        turno_principal="Apoderado / Testigos",
        duracion_min=30,
        preguntas=[pregunta],
    )
    guion = GuionAudiencia(
        titulo="Audiencia Civil Demo",
        jurisdiccion="civil",
        rol_procesal="Apoderado demandante",
        radicado="13001310300620250026500",
        testigos=["María Pérez"],
        etapas=[etapa],
        alertas_objecion=[alerta],
    )

    reconstruido = GuionAudiencia.from_json(guion.to_json())
    assert reconstruido.guion_id == guion.guion_id
    assert reconstruido.jurisdiccion == "civil"
    assert len(reconstruido.etapas) == 1
    assert reconstruido.etapas[0].preguntas[0].testigo == "María Pérez"
    assert reconstruido.alertas_objecion[0].codigo == "CGP-SUG"


@pytest.mark.parametrize("jurisdiccion", ["civil", "familia", "penal", "laboral"])
def test_plantillas_cuatro_jurisdicciones(jurisdiccion: str) -> None:
    plantilla = obtener_plantilla(jurisdiccion)
    assert plantilla["etapas"]
    assert plantilla["turnos"]
    assert plantilla["alertas_objecion"]

    causales = obtener_causales_objecion(jurisdiccion)
    assert len(causales) >= 6

    guion = crear_guion_desde_plantilla(
        titulo=f"Caso {jurisdiccion}",
        jurisdiccion=jurisdiccion,
        rol_procesal="Apoderado",
        testigos=["Juan Gómez"],
    )
    assert guion.jurisdiccion == jurisdiccion
    assert len(guion.etapas) == len(PLANTILLAS_PROCESALES[jurisdiccion]["etapas"])
    assert any(e.preguntas for e in guion.etapas)


def test_listar_jurisdicciones_y_error_invalida() -> None:
    claves = [k for k, _ in listar_jurisdicciones()]
    assert set(claves) == {"civil", "familia", "penal", "laboral"}
    with pytest.raises(ValueError):
        obtener_plantilla("administrativo_inexistente")


def test_storage_crud_local(tmp_path: Path) -> None:
    guion = crear_guion_desde_plantilla(
        titulo="Audiencia Laboral",
        jurisdiccion="laboral",
        rol_procesal="Demandante",
        testigos=["Ana Ruiz"],
    )
    ruta = guardar_guion(guion, base_dir=tmp_path)
    assert ruta.is_file()

    lista = listar_guiones(base_dir=tmp_path)
    assert len(lista) == 1
    assert lista[0].guion_id == guion.guion_id

    cargado = cargar_guion(guion.guion_id, base_dir=tmp_path)
    assert cargado.titulo == "Audiencia Laboral"
    assert cargado.jurisdiccion == "laboral"

    assert eliminar_guion(guion.guion_id, base_dir=tmp_path) is True
    assert listar_guiones(base_dir=tmp_path) == []


def test_storage_adaptador_gemma_solo_lectura(tmp_path: Path) -> None:
    # Respaldo limpio cuando no existen rutas
    assert listar_radicados_gemma(tmp_path / "no_existe.json") == []
    assert listar_pdfs_radicado("13001-000", tmp_path / "casos_inexistente") == []

    # Lectura con datos simulados
    rad_file = tmp_path / "radicados.json"
    rad_file.write_text(
        json.dumps(
            {
                "procesos": [
                    {
                        "radicado": "13001310300620250026500",
                        "nombre": "Proceso Ejecutivo",
                        "despacho": "Juzgado 6 Civil",
                        "clase": "Ejecutivo",
                        "activo": True,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    radicados = listar_radicados_gemma(rad_file)
    assert len(radicados) == 1
    assert radicados[0]["digitos"] == "13001310300620250026500"

    carpeta_caso = tmp_path / "Casos" / "13001310300620250026500"
    carpeta_caso.mkdir(parents=True)
    pdf_demo = carpeta_caso / "demanda.pdf"
    pdf_demo.write_bytes(b"%PDF-1.4 demo")
    encontrados = listar_pdfs_radicado("13001-31-03-006-2025-00265-00", tmp_path / "Casos")
    assert encontrados == [pdf_demo]
