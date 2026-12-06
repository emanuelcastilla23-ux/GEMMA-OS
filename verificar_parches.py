#!/usr/bin/env python3
"""
Verifica que los cambios hechos siguen en su sitio (por si otra herramienta los deshizo)
y que el actualizador puede consultar GitHub. No modifica nada.

    cd ~/GEMMA-OS && python3 verificar_parches.py
"""
import glob
import os
import re
import sys

RAIZ = os.path.dirname(os.path.abspath(__file__))
os.chdir(RAIZ)
sys.path.insert(0, RAIZ)

# archivo -> [(texto que debe estar, descripción)]
DEBE_TENER = {
    "plataforma.py": [("def bloquear(", "bloqueo de archivos multiplataforma")],
    "subprocess_compat.py": [
        ("CREATE_NO_WINDOW", "sin ventana de consola"),
        ("PYTHONUTF8", "UTF-8 en Windows"),
        ("_ampliar_path", "PATH ampliado"),
    ],
    "lanzar.pyw": [
        ("GEMMA_UTF8", "reinicio en modo UTF-8"),
        ("radicados.json", "crea radicados.json vacío"),
        ("dirname(sys.executable)", "Python de la app en el PATH"),
    ],
    "instalar_windows.bat": [("-X utf8", "acceso directo en UTF-8")],
    "actualizacion.py": [("def buscar_manual", "botón de buscar actualización")],
    "ui_editorial/accesos_rapidos.py": [("actualizar_solicitado", "botón ↻"), ("setFixedWidth(40)", "botón compacto")],
    "ui_editorial/ventana.py": [("_buscar_actualizacion", "conexión del botón")],
    "ui_editorial/micro_interacciones.py": [("_version_app", "versión real en el badge")],
    "motor.py": [
        ("import temperatura", "temperatura"),
        ("temperatura.con_rigor", "regla de rigor"),
        ("subprocess_compat", "subprocess sin consola"),
    ],
    "motores_api.py": [("temperatura.temperatura_para", "temperatura en la API")],
    "temperatura.py": [("def temperatura_para", "módulo de temperatura")],
    "config_temperatura.json": [("rigurosa", "valores de temperatura")],
    "hud_prompt.py": [('"radicados.json") + "):', "ruta real de radicados en el prompt")],
    "especialidad.py": [("_rutas_reales", "ruta real en las instrucciones")],
    "aprendizaje_autonomo.py": [("/Users/", "detección de archivos en Mac y Windows")],
}
NO_DEBE_TENER = {
    "temporizadores.py": ["import fcntl"],
    "ver_tablero.py": ["import fcntl"],
    "vigia_ajedrez.py": ["import fcntl"],
    "aviso_actualizacion.py": ["/home/emanuel23"],
}

faltan = 0
print("== Cambios ==")
for archivo, reglas in DEBE_TENER.items():
    if not os.path.exists(archivo):
        print(f"FALTA el archivo   {archivo}")
        faltan += 1
        continue
    txt = open(archivo, encoding="utf-8", errors="ignore").read()
    for marca, desc in reglas:
        if marca not in txt:
            print(f"FALTA  {archivo}: {desc}")
            faltan += 1
for archivo, malas in NO_DEBE_TENER.items():
    if not os.path.exists(archivo):
        continue
    txt = open(archivo, encoding="utf-8", errors="ignore").read()
    for marca in malas:
        if marca in txt:
            print(f"VUELTO ATRÁS  {archivo}: contiene '{marca}'")
            faltan += 1
print("Todo en su sitio." if not faltan else f"{faltan} problema(s).")

print("\n== subprocess sin pasar por subprocess_compat ==")
sueltos = []
for f in sorted(glob.glob("*.py")):
    if f in ("subprocess_compat.py",) or f.startswith("parche_"):
        continue
    t = open(f, encoding="utf-8", errors="ignore").read()
    if re.search(r"(?m)^[ \t]*import subprocess[ \t]*(?:as \w+)?[ \t]*$", t):
        sueltos.append(f)
print(", ".join(sueltos) if sueltos else "Ninguno.")

print("\n== Sintaxis ==")
malos = []
for f in sorted(glob.glob("*.py") + glob.glob("*.pyw") + glob.glob("ui_editorial/*.py")):
    try:
        compile(open(f, encoding="utf-8", errors="ignore").read(), f, "exec")
    except Exception as e:
        malos.append((f, str(e)))
for f, e in malos:
    print(f"ERROR  {f}: {e}")
print("Todos compilan." if not malos else f"{len(malos)} archivo(s) con error.")

print("\n== Actualizador ==")
try:
    import actualizacion

    print("versión local :", actualizacion.version_local())
    url = "https://api.github.com/repos/%s/contents/VERSION?ref=%s" % (actualizacion.REPO, actualizacion.RAMA)
    remota = actualizacion._pedir(url, "application/vnd.github.raw+json").read().decode().strip()
    print("versión GitHub:", remota)
    print("¿hay nueva?   :", actualizacion._tupla(remota) > actualizacion._tupla(actualizacion.version_local()))
except Exception as e:
    print("El actualizador falla:", type(e).__name__, e)
