"""Plantillas procesales colombianas para Civil, Familia, Penal y Laboral."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from .schemas import AlertaObjecion, EtapaAudiencia, GuionAudiencia, PreguntaTestigo

_OBJECIONES_CGP: list[dict[str, str]] = [
    {
        "codigo": "CGP-IMP",
        "nombre": "Pregunta impertinente o inconducente",
        "fundamento": "Art. 168 y Art. 220 CGP (Ley 1564 de 2012)",
        "descripcion": "No guarda relación con los hechos fijados en el litigio o no es idónea para probarlos.",
        "respuesta_sugerida": "Objeción, señor juez: la pregunta es impertinente conforme al art. 220 del CGP; no se relaciona con el objeto del litigio fijado.",
        "aplica_a": "ambos",
    },
    {
        "codigo": "CGP-SUG",
        "nombre": "Pregunta sugestiva",
        "fundamento": "Art. 220 CGP",
        "descripcion": "Insinúa o contiene la respuesta esperada en su formulación.",
        "respuesta_sugerida": "Objeción, señor juez: pregunta sugestiva que induce la respuesta del testigo (art. 220 CGP).",
        "aplica_a": "directo",
    },
    {
        "codigo": "CGP-CAP",
        "nombre": "Pregunta capciosa o engañosa",
        "fundamento": "Art. 220 CGP",
        "descripcion": "Busca confundir al testigo o parte mediante supuestos falsos o ambiguos.",
        "respuesta_sugerida": "Objeción, señor juez: pregunta capciosa que induce a error al declarante.",
        "aplica_a": "ambos",
    },
    {
        "codigo": "CGP-REP",
        "nombre": "Pregunta repetitiva",
        "fundamento": "Art. 220 CGP",
        "descripcion": "Ya fue formulada y respondida previamente por el mismo declarante.",
        "respuesta_sugerida": "Objeción, señor juez: el hecho ya fue respondido por el testigo; solicito rechazar la pregunta repetitiva.",
        "aplica_a": "ambos",
    },
    {
        "codigo": "CGP-CMP",
        "nombre": "Pregunta compuesta",
        "fundamento": "Art. 220 CGP",
        "descripcion": "Incluye dos o más interrogantes en una sola pregunta.",
        "respuesta_sugerida": "Objeción, señor juez: pregunta compuesta; solicito que se formule una sola pregunta a la vez.",
        "aplica_a": "ambos",
    },
    {
        "codigo": "CGP-NO-PROB",
        "nombre": "Supone hechos no probados",
        "fundamento": "Art. 220 CGP",
        "descripcion": "Asume como cierto un hecho controvertido que no obra en el expediente.",
        "respuesta_sugerida": "Objeción, señor juez: la pregunta da por probado un hecho que está en controversia.",
        "aplica_a": "ambos",
    },
]

_OBJECIONES_PENAL: list[dict[str, str]] = [
    {
        "codigo": "CPP-SUG",
        "nombre": "Pregunta sugestiva en interrogatorio directo",
        "fundamento": "Art. 392 Ley 906 de 2004",
        "descripcion": "Sugiere la respuesta en interrogatorio directo (permitida con límites en contrainterrogatorio).",
        "respuesta_sugerida": "Objeción, señor juez: pregunta sugestiva en interrogatorio directo, prohibida por el art. 392 del CPP.",
        "aplica_a": "directo",
    },
    {
        "codigo": "CPP-CAP",
        "nombre": "Pregunta capciosa",
        "fundamento": "Art. 392 Ley 906 de 2004",
        "descripcion": "Pretende engañar al testigo o aprovechar su confusión.",
        "respuesta_sugerida": "Objeción, señor juez: pregunta capciosa conforme al art. 392 de la Ley 906.",
        "aplica_a": "ambos",
    },
    {
        "codigo": "CPP-ARG",
        "nombre": "Pregunta argumentativa",
        "fundamento": "Art. 392 y Art. 395 Ley 906 de 2004",
        "descripcion": "No indaga hechos sino que discute o debate con el testigo.",
        "respuesta_sugerida": "Objeción, señor juez: pregunta argumentativa; la contraparte debate en lugar de interrogar.",
        "aplica_a": "ambos",
    },
    {
        "codigo": "CPP-REF",
        "nombre": "Prueba de referencia sin excepción",
        "fundamento": "Art. 437 y Art. 438 Ley 906 de 2004",
        "descripcion": "Busca introducir declaraciones fuera de juicio sin causal legal de admisibilidad.",
        "respuesta_sugerida": "Objeción, señor juez: solicita declaración de referencia inadmisible conforme al art. 438 del CPP.",
        "aplica_a": "ambos",
    },
    {
        "codigo": "CPP-ESP",
        "nombre": "Pregunta especulativa u opinión no pericial",
        "fundamento": "Art. 392 y Art. 402 Ley 906 de 2004",
        "descripcion": "Pide al testigo no perito que suponga hechos o emita conceptos técnicos.",
        "respuesta_sugerida": "Objeción, señor juez: pregunta especulativa; el testigo solo declara sobre hechos percibidos personalmente.",
        "aplica_a": "ambos",
    },
    {
        "codigo": "CPP-IMP",
        "nombre": "Pregunta impertinente o repetitiva",
        "fundamento": "Art. 375 y Art. 392 Ley 906 de 2004",
        "descripcion": "Irrelevante para la teoría del caso o reiteración innecesaria de un punto ya contestado.",
        "respuesta_sugerida": "Objeción, señor juez: pregunta impertinente/repetitiva que no hace más o menos probable ningún hecho relevante.",
        "aplica_a": "ambos",
    },
]

PLANTILLAS_PROCESALES: dict[str, dict[str, Any]] = {
    "civil": {
        "nombre": "Civil (CGP - Ley 1564 de 2012)",
        "normativa": "Arts. 372 y 373 CGP (Audiencia inicial y de instrucción y juzgamiento)",
        "turnos": ["Juez", "Demandante (Apoderado)", "Demandado (Apoderado)", "Testigos", "Peritos"],
        "etapas": [
            {
                "orden": 1,
                "nombre": "Instalación y control de asistencia",
                "objetivo": "Verificar asistencia de partes y apoderados y acreditar personerías.",
                "turno_principal": "Juez",
                "fundamento": "Art. 372 núm. 1-2 CGP",
                "duracion_min": 5,
            },
            {
                "orden": 2,
                "nombre": "Conciliación",
                "objetivo": "Explorar fórmulas de arreglo total o parcial sobre pretensiones disponibles.",
                "turno_principal": "Juez / Partes",
                "fundamento": "Art. 372 núm. 6 CGP",
                "duracion_min": 15,
            },
            {
                "orden": 3,
                "nombre": "Interrogatorios de las partes",
                "objetivo": "Absolver interrogatorio de parte y procurar confesión o aclaración de hechos.",
                "turno_principal": "Apoderado / Contraparte",
                "fundamento": "Art. 372 núm. 7 y Arts. 198-205 CGP",
                "duracion_min": 25,
            },
            {
                "orden": 4,
                "nombre": "Fijación del litigio y control de legalidad",
                "objetivo": "Depurar hechos probados, hechos en controversia y sanear nulidades.",
                "turno_principal": "Juez / Apoderados",
                "fundamento": "Art. 372 núm. 7-8 CGP",
                "duracion_min": 15,
            },
            {
                "orden": 5,
                "nombre": "Decreto y práctica de pruebas (testimonios y peritajes)",
                "objetivo": "Interrogar testigos sobre hechos objeto de prueba y controvertir dictámenes.",
                "turno_principal": "Apoderado / Testigos / Contraparte",
                "fundamento": "Art. 372 núm. 10 y Art. 373 núm. 3 CGP",
                "duracion_min": 40,
            },
            {
                "orden": 6,
                "nombre": "Alegatos de conclusión",
                "objetivo": "Sintetizar hechos probados, valoración probatoria y pretensión o excepción final.",
                "turno_principal": "Demandante / Demandado",
                "fundamento": "Art. 373 núm. 4 CGP",
                "duracion_min": 20,
            },
            {
                "orden": 7,
                "nombre": "Sentencia",
                "objetivo": "Escuchar sentido del fallo o sentencia oral y evaluar recursos (apelación).",
                "turno_principal": "Juez",
                "fundamento": "Art. 373 núm. 5 CGP",
                "duracion_min": 15,
            },
        ],
        "alertas_objecion": _OBJECIONES_CGP,
    },
    "familia": {
        "nombre": "Familia (CGP - Ley 1564 de 2012)",
        "normativa": "Arts. 372-373 y Art. 392 CGP (verbal / verbal sumario de familia)",
        "turnos": ["Juez", "Demandante (Apoderado)", "Demandado (Apoderado)", "Ministerio Público / Defensor de Familia", "Testigos"],
        "etapas": [
            {
                "orden": 1,
                "nombre": "Instalación, reserva y verificación de partes",
                "objetivo": "Confirmar comparecencia de partes, Defensor de Familia/Ministerio Público si aplica y medidas provisionales.",
                "turno_principal": "Juez",
                "fundamento": "Arts. 372 y 392 CGP; Art. 44 CP",
                "duracion_min": 10,
            },
            {
                "orden": 2,
                "nombre": "Conciliación sobre derechos disponibles",
                "objetivo": "Intentar acuerdo en custodia, visitas, cuota alimentaria o liquidación, protegiendo el interés superior del NNA.",
                "turno_principal": "Juez / Partes",
                "fundamento": "Art. 372 núm. 6 CGP; Ley 2220 de 2022",
                "duracion_min": 20,
            },
            {
                "orden": 3,
                "nombre": "Interrogatorio de parte y fijación del litigio",
                "objetivo": "Precisar capacidad económica, necesidades del beneficiario y hechos controvertidos.",
                "turno_principal": "Apoderado / Contraparte",
                "fundamento": "Art. 372 núm. 7 CGP",
                "duracion_min": 25,
            },
            {
                "orden": 4,
                "nombre": "Práctica de pruebas e informes psicosociales",
                "objetivo": "Escuchar testigos familiares/laborales y valorar dictámenes de trabajo social o psicología.",
                "turno_principal": "Apoderado / Testigos / Contraparte",
                "fundamento": "Art. 373 núm. 3 CGP",
                "duracion_min": 35,
            },
            {
                "orden": 5,
                "nombre": "Concepto Ministerio Público / Defensor de Familia",
                "objetivo": "Atender concepto sobre garantías de niños, niñas, adolescentes o sujetos de especial protección.",
                "turno_principal": "Ministerio Público / Defensor de Familia",
                "fundamento": "Art. 46 CGP; Ley 1098 de 2006",
                "duracion_min": 10,
            },
            {
                "orden": 6,
                "nombre": "Alegatos de conclusión y sentencia",
                "objetivo": "Exponer síntesis probatoria y liquidación/fórmula solicitada; oír fallo y definir recursos.",
                "turno_principal": "Apoderados / Juez",
                "fundamento": "Art. 373 núm. 4-5 y Art. 392 CGP",
                "duracion_min": 20,
            },
        ],
        "alertas_objecion": _OBJECIONES_CGP + [
            {
                "codigo": "FAM-NNA",
                "nombre": "Exposición indebida o revictimización de NNA",
                "fundamento": "Art. 44 CP y Art. 26 Ley 1098 de 2006",
                "descripcion": "Pregunta invasiva, culpabilizadora o innecesaria sobre menores de edad.",
                "respuesta_sugerida": "Objeción, señor juez: la pregunta afecta la intimidad e interés superior del menor; solicito reformulación.",
                "aplica_a": "ambos",
            }
        ],
    },
    "penal": {
        "nombre": "Penal (Ley 906 de 2004 - SPA)",
        "normativa": "Arts. 366 a 447 Ley 906 de 2004 (Juicio Oral)",
        "turnos": ["Juez", "Fiscalía", "Defensa", "Víctimas / Ministerio Público", "Testigos"],
        "etapas": [
            {
                "orden": 1,
                "nombre": "Instalación del juicio y verificación de garantías",
                "objetivo": "Instalar audiencia, confirmar derechos del acusado y estipulaciones probatorias.",
                "turno_principal": "Juez",
                "fundamento": "Arts. 366-368 Ley 906 de 2004",
                "duracion_min": 10,
            },
            {
                "orden": 2,
                "nombre": "Declaración inicial de teoría del caso (alegatos de apertura)",
                "objetivo": "Presentar de forma breve y fáctica la teoría del caso y qué probarán los testigos.",
                "turno_principal": "Fiscalía / Defensa",
                "fundamento": "Art. 371 Ley 906 de 2004",
                "duracion_min": 15,
            },
            {
                "orden": 3,
                "nombre": "Práctica probatoria de la Fiscalía",
                "objetivo": "Interrogatorio directo fiscal, contrainterrogatorio de la defensa, redirecto y recontrainterrogatorio.",
                "turno_principal": "Fiscalía / Defensa / Testigos",
                "fundamento": "Arts. 390-395 Ley 906 de 2004",
                "duracion_min": 45,
            },
            {
                "orden": 4,
                "nombre": "Práctica probatoria de la Defensa",
                "objetivo": "Acreditar hechos extintivos, justificantes o duda razonable con testigos propios.",
                "turno_principal": "Defensa / Fiscalía / Testigos",
                "fundamento": "Arts. 390-395 Ley 906 de 2004",
                "duracion_min": 40,
            },
            {
                "orden": 5,
                "nombre": "Alegatos de conclusión",
                "objetivo": "Argumentar tipicidad, antijuridicidad, culpabilidad, credibilidad de testigos y estándar de prueba.",
                "turno_principal": "Fiscalía / Víctimas / Ministerio Público / Defensa",
                "fundamento": "Art. 443 Ley 906 de 2004",
                "duracion_min": 25,
            },
            {
                "orden": 6,
                "nombre": "Sentido del fallo",
                "objetivo": "Escuchar decisión absolutoria o condenatoria y preparar audiencia de individualización de pena si aplica.",
                "turno_principal": "Juez",
                "fundamento": "Arts. 446-447 Ley 906 de 2004",
                "duracion_min": 10,
            },
        ],
        "alertas_objecion": _OBJECIONES_PENAL,
    },
    "laboral": {
        "nombre": "Laboral (CPTSS - Ley 1149 de 2007)",
        "normativa": "Arts. 77 y 80 CPTSS (Conciliación, saneamiento, trámite y juzgamiento)",
        "turnos": ["Juez", "Demandante (Trabajador / Apoderado)", "Demandado (Empleador / Apoderado)", "Testigos"],
        "etapas": [
            {
                "orden": 1,
                "nombre": "Audiencia obligatoria de conciliación (Art. 77)",
                "objetivo": "Explorar conciliación sobre derechos inciertos y discutibles (nunca irrenunciables).",
                "turno_principal": "Juez / Partes",
                "fundamento": "Art. 77 CPTSS; Art. 15 CST",
                "duracion_min": 15,
            },
            {
                "orden": 2,
                "nombre": "Decisión de excepciones previas y saneamiento",
                "objetivo": "Resolver excepciones previas, depurar nulidades y fijar el litigio laboral.",
                "turno_principal": "Juez / Apoderados",
                "fundamento": "Art. 77 CPTSS",
                "duracion_min": 15,
            },
            {
                "orden": 3,
                "nombre": "Decreto de pruebas",
                "objetivo": "Verificar pertinencia de documentales, interrogatorios y testimonios laborales.",
                "turno_principal": "Juez / Apoderados",
                "fundamento": "Art. 77 CPTSS",
                "duracion_min": 10,
            },
            {
                "orden": 4,
                "nombre": "Práctica de pruebas en trámite (Art. 80)",
                "objetivo": "Acreditar subordinación, horario, salario, extremos temporales y terminación del contrato.",
                "turno_principal": "Apoderado / Testigos / Contraparte",
                "fundamento": "Art. 80 CPTSS; Arts. 23-24 CST",
                "duracion_min": 40,
            },
            {
                "orden": 5,
                "nombre": "Alegatos de conclusión",
                "objetivo": "Sustentar liquidación de prestaciones, indemnizaciones, prescripción o inexistencia de vínculo.",
                "turno_principal": "Demandante / Demandado",
                "fundamento": "Art. 80 CPTSS",
                "duracion_min": 15,
            },
            {
                "orden": 6,
                "nombre": "Sentencia oral",
                "objetivo": "Escuchar fallo laboral y dejar constancia de recurso de apelación o consulta.",
                "turno_principal": "Juez",
                "fundamento": "Arts. 66, 69 y 80 CPTSS",
                "duracion_min": 15,
            },
        ],
        "alertas_objecion": [
            {
                **item,
                "fundamento": f"{item['fundamento']} (por remisión Art. 145 CPTSS)",
            }
            for item in _OBJECIONES_CGP
        ],
    },
}


def normalizar_jurisdiccion(jurisdiccion: str) -> str:
    clave = (jurisdiccion or "").strip().lower()
    if clave not in PLANTILLAS_PROCESALES:
        validas = ", ".join(sorted(PLANTILLAS_PROCESALES))
        raise ValueError(f"Jurisdicción no soportada: {jurisdiccion!r}. Use: {validas}")
    return clave


def listar_jurisdicciones() -> list[tuple[str, str]]:
    """Devuelve lista de (clave, etiqueta legible)."""
    return [(k, v["nombre"]) for k, v in PLANTILLAS_PROCESALES.items()]


def obtener_plantilla(jurisdiccion: str) -> dict[str, Any]:
    clave = normalizar_jurisdiccion(jurisdiccion)
    return deepcopy(PLANTILLAS_PROCESALES[clave])


def obtener_causales_objecion(jurisdiccion: str) -> list[AlertaObjecion]:
    plantilla = obtener_plantilla(jurisdiccion)
    return [AlertaObjecion.from_dict(a) for a in plantilla["alertas_objecion"]]


def crear_guion_desde_plantilla(
    *,
    titulo: str,
    jurisdiccion: str,
    rol_procesal: str,
    radicado: str = "",
    hechos_resumen: str = "",
    testigos: list[str] | None = None,
    documentos_fuente: list[str] | None = None,
    observaciones: str = "",
) -> GuionAudiencia:
    """Construye un guion base estructurado a partir de la plantilla colombiana."""
    clave = normalizar_jurisdiccion(jurisdiccion)
    plantilla = obtener_plantilla(clave)
    lista_testigos = [t.strip() for t in (testigos or []) if t.strip()]

    etapas: list[EtapaAudiencia] = []
    for raw in plantilla["etapas"]:
        preguntas: list[PreguntaTestigo] = []
        if lista_testigos and (
            "prueba" in raw["nombre"].lower()
            or "probatoria" in raw["nombre"].lower()
            or "interrogatorio" in raw["nombre"].lower()
        ):
            if (
                "testigo" in raw["nombre"].lower()
                or "prueba" in raw["nombre"].lower()
                or "probatoria" in raw["nombre"].lower()
                or "trámite" in raw["nombre"].lower()
            ):
                for idx, testigo in enumerate(lista_testigos, start=1):
                    preguntas.append(
                        PreguntaTestigo(
                            testigo=testigo,
                            texto=f"¿Cuál es su relación con los hechos objeto de este proceso y cómo tuvo conocimiento directo de ellos?",
                            objetivo="Establecer conocimiento directo y credibilidad del testigo.",
                            tipo="directo",
                            orden=idx,
                            alerta_objecion="Evitar preguntas sugestivas o compuestas.",
                        )
                    )
        etapas.append(
            EtapaAudiencia(
                orden=raw["orden"],
                nombre=raw["nombre"],
                objetivo=raw["objetivo"],
                turno_principal=raw["turno_principal"],
                fundamento=raw.get("fundamento", ""),
                duracion_min=int(raw.get("duracion_min", 10)),
                intervencion_sugerida=(
                    f"[{rol_procesal}] Preparar puntos clave conforme a {raw.get('fundamento', plantilla['normativa'])}."
                ),
                preguntas=preguntas,
            )
        )

    return GuionAudiencia(
        titulo=titulo.strip() or f"Audiencia {clave.capitalize()} — {radicado or 'Sin radicado'}",
        jurisdiccion=clave,
        rol_procesal=rol_procesal.strip() or "Apoderado",
        radicado=radicado.strip(),
        hechos_resumen=hechos_resumen.strip(),
        testigos=lista_testigos,
        documentos_fuente=list(documentos_fuente or []),
        etapas=etapas,
        alertas_objecion=[AlertaObjecion.from_dict(a) for a in plantilla["alertas_objecion"]],
        observaciones=observaciones.strip() or f"Base generada con plantilla {plantilla['nombre']}.",
        origen="plantilla_local",
    )
