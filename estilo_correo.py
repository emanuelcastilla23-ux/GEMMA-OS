import re

_CORREO = re.compile(r"\b(correo|e-?mail)\b", re.I)
_REDACTAR = re.compile(r"\b(redact\w*|escrib\w*|responde\w*|respuesta|borrador|prepar\w*|gener\w*|arma\w*|humaniz\w*)\b", re.I)

BLOQUE = (
    "\n\n[ESTILO PARA CORREOS] Si vas a redactar un correo, escríbelo como lo haría una persona: "
    "frases cortas, una idea por oración; no anuncies lo que vas a decir (nada de \"con el ánimo de...\" ni \"le resumo...\"); "
    "evita pares simétricos de adjetivos y adjetivos de relleno; no numeres ni uses negritas, enlaza con conectores simples; "
    "en todas las fechas escribe el año; saluda y cierra una sola vez. "
    "No cambies datos del expediente (fechas, radicados, artículos, nombres, cifras). "
    "Esto aplica solo al texto del correo, no a memoriales ni escritos para el juzgado.\n\n"
)

def para(texto):
    t = texto or ""
    return BLOQUE if (_CORREO.search(t) and _REDACTAR.search(t)) else ""
