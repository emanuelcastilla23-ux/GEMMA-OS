#!/usr/bin/env python3
"""Pruebas puras del clasificador; no importan Avatar ni sus módulos con efectos."""

import sys

sys.dont_write_bytecode = True

import enrutador_intenciones as enrutador


CASOS = (
    ("Redacta un impulso procesal para Ejemplo Demandante", "generar_memorial"),
    ("Genera memorial de impulso para Ejemplo Demandante", "generar_memorial"),
    ("Prepara una demanda de alimentos para Ana", "generar_memorial"),
    ("Redacta recurso de reposición para este proceso", "generar_memorial"),
    ("Elabora contestación de demanda", "generar_memorial"),
    ("Prepara sustitución de poder a favor de María Pérez", "generar_memorial"),
    ("Redacta memorial para una audiencia de conciliación", "generar_memorial"),
    ("Genera acta de conciliación entre Ana Pérez y Luis Díaz", "conciliacion"),
    ("Prepara audiencia de conciliación, convocante Ana y convocado Luis", "conciliacion"),
    ("Acta de conciliación solicitada por Ana Pérez contra Luis Díaz", "conciliacion"),
    ("Convocante: Ana Pérez; convocado: Luis Díaz; asunto alimentos", "conciliacion"),
    ("Calcula 15 días hábiles desde el 10 de junio", "terminos_rama"),
    ("¿Qué términos procesales tengo pendientes?", "terminos_rama"),
    ("Revisa los vencimientos del proceso", "terminos_rama"),
    ("Consulta el estado de mis procesos en Rama Judicial", "vigilancia_rama"),
    ("Busca novedades de Rama Judicial para Ejemplo Demandante", "vigilancia_rama"),
    ("Revisa publicaciones procesales de mis expedientes", "vigilancia_rama"),
    ("Regla permanente: responde con frases breves", "reglas_permanentes"),
    ("Guarda esta regla: no preguntes el radicado si está en memoria", "reglas_permanentes"),
    ("Mis reglas", "reglas_permanentes"),
    ("Ver reglas", "reglas_permanentes"),
    ("Eliminar regla 3", "reglas_permanentes"),
    ("/grill-me estrategia para una audiencia", "modo_interrogatorio"),
    ("Grill: analiza esta decisión", "modo_interrogatorio"),
    ("Interrógame: prepara una estrategia para el caso", "modo_interrogatorio"),
    ("Hola, ¿cómo estás?", None),
    ("¿Qué significa acta de conciliación?", None),
    ("¿Qué es un memorial?", None),
)


def ejecutar_pruebas():
    llamadas = []

    def crear_handler(nombre):
        def handler(_texto):
            llamadas.append(nombre)
            return nombre
        return handler

    handlers = {
        nombre: crear_handler(nombre)
        for _, esperado in CASOS if esperado
        for nombre in (esperado,)
    }
    for frase, esperado in CASOS:
        obtenido = enrutador.clasificar_intencion(frase)
        assert obtenido == esperado, f"{frase!r}: esperado {esperado!r}, obtenido {obtenido!r}"
        antes = len(llamadas)
        respuesta = enrutador.interceptar_chat(frase, handlers)
        if esperado is None:
            assert respuesta is None and len(llamadas) == antes, f"Se despachó una consulta general: {frase!r}"
        else:
            assert respuesta == esperado, f"No se despachó a {esperado}: {frase!r}"
            assert llamadas[antes:] == [esperado], f"Más de un módulo atendió {frase!r}: {llamadas[antes:]}"

    print(f"OK: {len(CASOS)} frases clasificadas y despachadas sin importar Avatar, archivos ni audio.")


if __name__ == "__main__":
    ejecutar_pruebas()
