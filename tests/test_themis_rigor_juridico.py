"""Pruebas unitarias de rigor jurídico colombiano para THEMIS (Bloque 2).

100% mocks y tmp_path: sin red, sin datos personales ni rutas privadas.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import auditor_memorial
import themis
import themis_base


def test_catalogo_incluye_ley_2213_y_cptss_https():
    slugs = {slug: nombre for slug, nombre in themis_base.CATALOGO}
    assert "ley_2213_2022" in slugs
    assert "2213" in slugs["ley_2213_2022"]
    assert "codigo_procedimiento_laboral" in slugs
    assert "CPTSS" in slugs["codigo_procedimiento_laboral"]
    assert "2158" in slugs["codigo_procedimiento_laboral"]

    assert themis_base.SENADO.startswith("https://")
    assert themis_base.CORTE.startswith("https://")
    for slug in slugs:
        url = themis_base.SENADO % slug
        assert url.startswith("https://")
        assert not url.startswith("http://")


def test_busqueda_prioriza_ley_2213_cptss_y_temas_procesales(tmp_path, monkeypatch):
    monkeypatch.setattr(themis, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(themis, "_cache", {"firma": None, "chunks": [], "df": {}})

    (tmp_path / "ley_2213_2022.md").write_text(
        "Artículo 5. Poderes especiales para cualquier actuación judicial podrán conferirse mediante mensaje de datos. Correo inscrito en el SIRNA.\n\n"
        "Artículo 6. Demanda y envío simultáneo por canal digital.",
        encoding="utf-8",
    )
    (tmp_path / "codigo_procedimiento_laboral.md").write_text(
        "Artículo 2. Competencia general de la jurisdicción ordinaria en sus especialidades laboral y de seguridad social CPTSS.\n\n"
        "Artículo 66. Apelación en el proceso ordinario laboral.",
        encoding="utf-8",
    )
    (tmp_path / "ley_1564_2012.md").write_text(
        "Artículo 100. Excepciones previas. Salvo disposición en contrario, el demandado podrá proponer las siguientes excepciones previas.\n\n"
        "Artículo 322. Oportunidad y requisitos de la apelación. Reparos concretos.\n\n"
        "Artículo 352. Procedencia del recurso de queja cuando el juez niega la apelación.\n\n"
        "Artículo 353. Interposición y trámite del recurso de queja.",
        encoding="utf-8",
    )

    res_2213 = themis.buscar("requisitos Ley 2213 poder especial")
    assert len(res_2213) <= themis.TOP
    assert any("ley_2213_2022" in r["fuente"] for r in res_2213[:2])

    res_cptss = themis.buscar("competencia CPTSS laboral")
    assert res_cptss and "codigo_procedimiento_laboral" in res_cptss[0]["fuente"]

    res_exc = themis.buscar("excepciones previas")
    assert res_exc and "100" in res_exc[0]["texto"]

    res_queja = themis.buscar("recurso de queja")
    assert res_queja and ("352" in res_queja[0]["texto"] or "353" in res_queja[0]["texto"])

    res_apel = themis.buscar("apelación reparos concretos")
    assert res_apel and "322" in res_apel[0]["texto"]


def test_detecta_normas_derogadas_y_permite_mencion_historica():
    texto_cpc = "Solicito decretar la prueba conforme al Código de Procedimiento Civil y Decreto 1400 de 1970."
    res_cpc = auditor_memorial.auditar_rigor_juridico(texto_cpc)
    assert any("CPC" in a or "1400" in a for a in res_cpc["normas_derogadas"])

    texto_cca = "La demanda procede según el Código Contencioso Administrativo, Decreto 01 de 1984."
    res_cca = auditor_memorial.auditar_rigor_juridico(texto_cca)
    assert any("CCA" in a or "01 de 1984" in a for a in res_cca["normas_derogadas"])

    texto_806 = "Notifíquese conforme al Decreto 806 de 2020."
    res_806 = auditor_memorial.auditar_rigor_juridico(texto_806)
    assert any("806 de 2020" in a for a in res_806["normas_derogadas"])

    texto_hist = (
        "El antiguo Código de Procedimiento Civil (derogado) fue reemplazado por el CGP. "
        "El anterior Decreto 01 de 1984 (CCA derogado) dio paso al CPACA. "
        "El Decreto 806 de 2020 fue adoptado como legislación permanente por la Ley 2213 de 2022."
    )
    res_hist = auditor_memorial.auditar_rigor_juridico(texto_hist)
    assert res_hist["normas_derogadas"] == []


def test_sentencias_no_verificadas_y_verificadas_en_base_local(tmp_path, monkeypatch):
    sent_dir = tmp_path / "sentencias"
    sent_dir.mkdir()
    (sent_dir / "T-188-17.md").write_text("# Sentencia T-188-17", encoding="utf-8")
    monkeypatch.setattr(themis, "BASE_DIR", str(tmp_path))

    res_falsa = auditor_memorial.auditar_rigor_juridico(
        "Con fundamento en la sentencia T-999/2026 se solicita amparo."
    )
    assert len(res_falsa["sentencias_no_verificadas"]) == 1
    assert "T-999/2026" in res_falsa["sentencias_no_verificadas"][0]

    res_ok = auditor_memorial.auditar_rigor_juridico(
        "Con fundamento en la sentencia T-188/2017 se solicita amparo."
    )
    assert res_ok["sentencias_no_verificadas"] == []
    assert any("T-188/2017" in c for c in res_ok["checklist_cumplidos"])

    res_avisada = auditor_memorial.auditar_rigor_juridico(
        "Según la sentencia T-999/2026 (cita por verificar antes de radicar)."
    )
    assert res_avisada["sentencias_no_verificadas"] == []


def test_checklist_demanda_excepciones_recursos_y_poder():
    # Demanda sin juramento estimatorio, sin competencia/cuantía y sin envío simultáneo
    demanda_incompleta = (
        "DEMANDA VERBAL\n"
        "HECHOS: El demandado incumplió el contrato.\n"
        "PRETENSIONES: Condenar al pago de indemnización de perjuicios por daño emergente.\n"
        "PRUEBAS: Documentales.\n"
        "FUNDAMENTOS DE DERECHO: Art. 82 CGP."
    )
    r_dem = auditor_memorial.auditar_rigor_juridico(demanda_incompleta, tipo_escrito="demanda")
    assert any("cuantía" in a.lower() for a in r_dem["checklist_faltantes"])
    assert any("juramento estimatorio" in a.lower() for a in r_dem["checklist_faltantes"])
    assert any("envío simultáneo" in a.lower() for a in r_dem["checklist_faltantes"])

    # Excepciones previas mezcladas con mérito sin escrito separado
    exc_mezcladas = (
        "CONTESTACIÓN DE LA DEMANDA\n"
        "Me pronuncio sobre los hechos y niego las pretensiones.\n"
        "EXCEPCIONES PREVIAS: Falta de competencia.\n"
        "EXCEPCIONES DE MÉRITO: Pago total de la obligación."
    )
    r_exc = auditor_memorial.auditar_rigor_juridico(exc_mezcladas, tipo_escrito="excepciones")
    assert any("escrito separado" in a.lower() for a in r_exc["checklist_faltantes"])
    assert any("art. 100" in a.lower() for a in r_exc["checklist_faltantes"])

    # Apelación incompleta vs completa
    r_apel_bad = auditor_memorial.auditar_rigor_juridico("Interpongo recurso de apelación.", tipo_escrito="apelacion")
    assert any("reparos concretos" in a.lower() for a in r_apel_bad["checklist_faltantes"])

    # Queja bien sustentada
    queja_ok = (
        "RECURSO DE QUEJA\n"
        "Interpongo recurso de queja conforme a los arts. 352 y 353 del CGP "
        "dentro del término legal, en subsidio de la reposición frente al auto que denegó la apelación, "
        "solicitando reproducción de la providencia denegada."
    )
    r_queja = auditor_memorial.auditar_rigor_juridico(queja_ok, sentencias_verificadas=set())
    assert r_queja["ok"] is True
    assert r_queja["alertas"] == []

    # Poder especial bajo Ley 2213/2022 sin SIRNA
    poder_sin_sirna = (
        "PODER ESPECIAL\n"
        "Confiero poder especial para que me represente en el proceso civil con facultad para conciliar y desistir, "
        "remitido como mensaje de datos bajo la Ley 2213 de 2022 al correo abogado@ejemplo.test."
    )
    r_pod = auditor_memorial.auditar_rigor_juridico(poder_sin_sirna)
    assert any("sirna" in a.lower() for a in r_pod["checklist_faltantes"])


def test_adjuntar_alertas_no_ensucia_respuestas_limpias():
    limpio = "El término de ejecutoria de la providencia es de tres días hábiles."
    assert themis.auditar_salida(limpio) == limpio

    riesgo = "Puede fundamentarse en el Decreto 806 de 2020."
    out = themis.auditar_salida(riesgo)
    assert out.startswith(riesgo)
    assert "Alertas de rigor jurídico:" in out
    assert "806 de 2020" in out
