import ast
import os
import shutil
import sys

BASE = os.environ.get("AVATAR_DIR") or os.path.dirname(os.path.abspath(__file__))


def abortar(mensaje):
    print(mensaje)
    print("No toqué nada.")
    sys.exit(1)


def reemplazar_una_vez(src, viejo, nuevo, nombre):
    n = src.count(viejo)
    if n != 1:
        abortar("No encontré (o aparece %d veces) esto en discord_oido.py: %s" % (n, nombre))
    return src.replace(viejo, nuevo, 1)


def main():
    ruta = os.path.join(BASE, "discord_oido.py")
    if not os.path.exists(ruta):
        abortar("No encuentro " + ruta)
    src = open(ruta, encoding="utf-8").read()

    if "ESCUCHAR_A_TODOS" in src:
        print("discord_oido.py ya tiene este cambio. Nada que hacer.")
        return

    nuevo = src

    # 1) Nueva opción del .env: escuchar a todos aunque haya dueño
    ancla = 'DUENO_ID = int(os.getenv("DUENO_ID", "0"))\n'
    nuevo = reemplazar_una_vez(
        nuevo, ancla,
        ancla + '# 1 = transcribe a todos los del canal; los comandos siguen siendo solo del dueño (en el .env)\n'
                'ESCUCHAR_A_TODOS = os.getenv("ESCUCHAR_A_TODOS", "0") == "1"\n',
        "la línea DUENO_ID")

    # 2) El filtro de a quién se escucha respeta esa opción
    nuevo = reemplazar_una_vez(
        nuevo,
        "        if DUENO_ID and user_id != DUENO_ID:\n            continue\n",
        "        if DUENO_ID and not ESCUCHAR_A_TODOS and user_id != DUENO_ID:\n            continue\n",
        "el filtro de DUENO_ID en al_terminar_trozo")

    # 3) /unirse y /salir también quedan solo para el dueño
    comprobacion = ('    if not es_dueno(ctx):\n'
                    '        return await ctx.respond("Solo el dueño puede usar este comando.", ephemeral=True)\n')
    for firma in ("async def unirse(ctx: discord.ApplicationContext):\n",
                  "async def salir(ctx: discord.ApplicationContext):\n"):
        nuevo = reemplazar_una_vez(nuevo, firma, firma + comprobacion, firma.strip())

    try:
        ast.parse(nuevo)
    except SyntaxError as e:
        abortar("El resultado no era Python válido (" + str(e) + ").")

    shutil.copy(ruta, ruta + ".bak_dueno")
    temporal = ruta + ".nuevo"
    with open(temporal, "w", encoding="utf-8") as f:
        f.write(nuevo)
    os.replace(temporal, ruta)

    print("discord_oido.py actualizado (copia en discord_oido.py.bak_dueno).")
    print("Ahora /unirse, /salir, /resumen, /guardar y /limpiar son solo del dueño (DUENO_ID).")
    print("Para transcribir a TODOS los del canal, agrega al .env:  ESCUCHAR_A_TODOS=1")


main()
