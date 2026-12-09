"""Descarga las fuentes de fonts_remote.css (solo subconjuntos latin) y genera fonts.css local."""
import os
import re
import urllib.request

AQUI = os.path.dirname(os.path.abspath(__file__))
css = open(os.path.join(AQUI, "fonts_remote.css"), encoding="utf-8").read()
os.makedirs(os.path.join(AQUI, "fuentes"), exist_ok=True)

salida = []
for bloque in re.findall(r"/\*\s*([\w-]+)\s*\*/\s*(@font-face\s*\{.*?\})", css, re.S):
    subconjunto, regla = bloque
    if subconjunto not in ("latin", "latin-ext"):
        continue
    familia = re.search(r"font-family:\s*'([^']+)'", regla).group(1).replace(" ", "")
    peso = re.search(r"font-weight:\s*(\d+)", regla).group(1)
    url = re.search(r"url\((https://[^)]+\.woff2)\)", regla).group(1)
    nombre = f"{familia}-{peso}-{subconjunto}.woff2"
    destino = os.path.join(AQUI, "fuentes", nombre)
    if not os.path.exists(destino):
        urllib.request.urlretrieve(url, destino)
    salida.append(regla.replace(url, f"fuentes/{nombre}"))

open(os.path.join(AQUI, "fonts.css"), "w", encoding="utf-8").write("\n".join(salida) + "\n")
print(f"{len(salida)} reglas @font-face generadas")
