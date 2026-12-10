import json
import os
import re
import shutil
import sys
import time

RUTA = os.path.join(os.environ.get("AVATAR_DIR") or os.path.dirname(os.path.abspath(__file__)), "memoria.json")

# Frases típicas de las respuestas que dicen "no tengo acceso al audio / a lo que se habló"
PATRON = re.compile(
    r"no tengo acceso|sin acceso al|"
    r"no recib[ií]\b.{0,60}(audio|transcrip|canal de voz)|"
    r"ni recib[ií]\b.{0,60}(audio|transcrip)|"
    r"solo recib[ií] tu mensaje escrito|"
    r"no puedo resumirlo fielmente|"
    r"no (puedo|podr[ií]a) atribuir (frases|intervenciones)",
    re.I | re.S,
)


def vista_previa(entrada):
    # Muestra el texto más largo de la entrada, recortado
    textos = []
    if isinstance(entrada, dict):
        textos = [str(v) for v in entrada.values() if isinstance(v, str)]
    else:
        textos = [str(entrada)]
    texto = max(textos, key=len) if textos else ""
    texto = " ".join(texto.split())
    return texto[:150] + ("..." if len(texto) > 150 else "")


def main():
    aplicar = "--aplicar" in sys.argv
    if not os.path.exists(RUTA):
        print("No encuentro " + RUTA)
        sys.exit(1)
    try:
        datos = json.load(open(RUTA, encoding="utf-8"))
    except Exception as e:
        print("No pude leer memoria.json: %s" % e)
        sys.exit(1)
    if not isinstance(datos, list):
        print("memoria.json no es una lista; no lo toco.")
        sys.exit(1)

    marcadas = [i for i, x in enumerate(datos) if PATRON.search(json.dumps(x, ensure_ascii=False))]
    print("memoria.json tiene %d entradas; %d coinciden con 'no tengo acceso al audio'." % (len(datos), len(marcadas)))
    for i in marcadas:
        print("  [%d] %s" % (i, vista_previa(datos[i])))

    if not marcadas:
        return
    if not aplicar:
        print("\nNo se borró nada. Si la lista es correcta, ejecútalo con --aplicar")
        return

    respaldo = RUTA + ".bak_limpieza_" + time.strftime("%Y%m%d_%H%M%S")
    shutil.copy(RUTA, respaldo)
    nuevos = [x for i, x in enumerate(datos) if i not in set(marcadas)]
    temporal = RUTA + ".nuevo"
    with open(temporal, "w", encoding="utf-8") as f:
        json.dump(nuevos, f, ensure_ascii=False, indent=2)
    os.replace(temporal, RUTA)
    print("\nBorradas %d entradas. Quedan %d. Respaldo: %s" % (len(marcadas), len(nuevos), respaldo))
    print("Reinicia el avatar para que cargue la memoria limpia.")


main()
