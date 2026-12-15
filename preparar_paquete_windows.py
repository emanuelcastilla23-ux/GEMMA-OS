#!/usr/bin/env python3
"""Prepara runtime/python312 y runtime/node22 (Windows x64) para distribuir GEMMA OS.

Uso (desde Linux, macOS o Windows):  python3 preparar_paquete_windows.py [--zip]
 - Python 3.12: paquete NuGet oficial (CPython completo con pip y venv, no el "embeddable").
 - Node.js 22: zip oficial win-x64 de nodejs.org (incluye npm).
 --zip  genera además GEMMA-OS-Windows.zip listo para compartir.
"""
import re
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
RUNTIME = RAIZ / "runtime"
TMP = RUNTIME / "_tmp"
PY_VER = "3.12.10"
EXCLUIR = {".git", ".venv", "venv", "__pycache__", "_tmp", ".freebuff", "historial", "transcripciones"}
EXT_CODIGO = {".py", ".pyw", ".html", ".bat", ".command", ".sh", ".ps1", ".vbs", ".css", ".js", ".woff2", ".png", ".ico", ".icns", ".svg", ".wav"}
EXACTOS_CODIGO = {"VERSION", "requirements.txt", "perfil_abogado.example.json"}


def incluir_en_paquete(rel: Path, versionados: set) -> bool:
    """Decide si un archivo entra al paquete Windows: incluye módulos nuevos y bloquea datos personales."""
    if not rel.parts:
        return False
    if rel.parts[0] == "runtime":
        if "_tmp" in rel.parts:
            return False
        n_rt = rel.name
        if (
            n_rt.endswith((".jsonl", ".log", ".lock"))
            or n_rt.startswith(("bitacora_ejecucion", "estado_degradado"))
            or ".tmp" in n_rt
        ):
            return False
        return True
    if set(rel.parts) & EXCLUIR:
        return False
    n = rel.name
    if n.endswith((".log", ".lock")) or ".bak" in n or n.startswith((".env", ".estado_", ".consulta_", "parche_", "aplicar_", "cola_", "alerta_")):
        return False
    if n in {"GEMMA-OS-Windows.zip", "radicados.json"} or n.endswith("_demo.py") or n.startswith("memoria_agente.db") or n.endswith((".db", ".db-wal", ".db-shm", ".db-journal", ".sqlite", ".sqlite3")):
        return False
    if n.endswith(".json") and n not in EXACTOS_CODIGO:
        return False
    if rel.as_posix() in versionados:
        return True
    if rel.parts[0] in {"assets", "instalador", "ui_editorial"} or len(rel.parts) == 1:
        return rel.suffix.lower() in EXT_CODIGO or n in EXACTOS_CODIGO
    return False


def bajar(url: str, destino: Path) -> None:
    print(f"  descargando {url}")
    with urllib.request.urlopen(url, timeout=120) as r, open(destino, "wb") as f:
        shutil.copyfileobj(r, f)


def preparar_python() -> None:
    destino = RUNTIME / "python312"
    if (destino / "python.exe").exists():
        print("Python 3.12: ya está.")
        return
    print("Python 3.12...")
    z = TMP / "python.zip"
    bajar(f"https://www.nuget.org/api/v2/package/python/{PY_VER}", z)
    x = TMP / "py"
    with zipfile.ZipFile(z) as zf:
        zf.extractall(x)
    shutil.rmtree(destino, ignore_errors=True)
    shutil.move(str(x / "tools"), destino)


def preparar_node() -> None:
    destino = RUNTIME / "node22"
    if (destino / "node.exe").exists():
        print("Node.js 22: ya está.")
        return
    print("Node.js 22...")
    base = "https://nodejs.org/dist/latest-v22.x/"
    with urllib.request.urlopen(base + "SHASUMS256.txt", timeout=60) as r:
        m = re.search(r"(node-v22\.[0-9.]+-win-x64)\.zip", r.read().decode())
    if not m:
        sys.exit("No encontré el zip de Node.js 22 para win-x64.")
    nombre = m.group(1)
    z = TMP / "node.zip"
    bajar(f"{base}{nombre}.zip", z)
    x = TMP / "node"
    with zipfile.ZipFile(z) as zf:
        zf.extractall(x)
    shutil.rmtree(destino, ignore_errors=True)
    shutil.move(str(x / nombre), destino)


def verificar() -> None:
    requeridos = ["python312/python.exe", "python312/pythonw.exe", "python312/Lib/venv/__init__.py",
                  "python312/Lib/ensurepip/__init__.py", "node22/node.exe", "node22/npm.cmd"]
    faltan = [r for r in requeridos if not (RUNTIME / r).exists()]
    if faltan:
        sys.exit("Faltan en runtime/: " + ", ".join(faltan))
    print("Verificación OK.")


def empaquetar() -> None:
    import subprocess
    salida = RAIZ / "GEMMA-OS-Windows.zip"
    versionados = set(subprocess.run(["git", "ls-files"], cwd=RAIZ, capture_output=True,
                                     text=True, check=True).stdout.splitlines())
    print(f"Creando {salida.name}...")
    with zipfile.ZipFile(salida, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(RAIZ.rglob("*")):
            if p == salida or not p.is_file():
                continue
            rel = p.relative_to(RAIZ)
            if not incluir_en_paquete(rel, versionados):
                continue
            zf.write(p, Path("GEMMA-OS") / rel)
        zf.writestr("GEMMA-OS/radicados.json", '{"procesos": []}\n')
    print(f"Listo: {salida} ({salida.stat().st_size // 1_000_000} MB)")


def main() -> None:
    TMP.mkdir(parents=True, exist_ok=True)
    try:
        preparar_python()
        preparar_node()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    verificar()
    if "--zip" in sys.argv:
        empaquetar()


if __name__ == "__main__":
    main()
