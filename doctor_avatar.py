#!/usr/bin/env python3
"""Autodiagnóstico de solo lectura para GEMMA OS / Avatar (sin importar módulos de ejecución)."""

import ast
import json
import shutil
import socket
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree


HOME = Path.home()
PROYECTO = Path(__file__).resolve().parent
ASISTENTE = HOME / "Documentos" / "Asistente"
EXCEL_PUBLICACIONES = ASISTENTE / "Informes_Rama" / "Publicaciones_Procesales_USB.xlsx"
EXCEL_TERMINOS = ASISTENTE / "Control_Terminos_Procesales_USB.xlsx"
TIMER_DIR = HOME / ".config" / "systemd" / "user"
TIMER_FILE = TIMER_DIR / "avatar-rama.timer"
REGLAS_FILE = PROYECTO / "reglas_permanentes.json"
EXCLUIR_DIRS = {"venv", ".venv", "__pycache__", ".git", "runtime", "node_modules", "_archivo_scripts"}


def check(label, state, detail=""):
    suffix = f" — {detail}" if detail else ""
    print(f"[{state}] {label}{suffix}")


def auditar_sintaxis():
    archivos = [
        p for p in sorted(PROYECTO.rglob("*.py"))
        if not (set(p.relative_to(PROYECTO).parts) & EXCLUIR_DIRS)
    ]
    errores = []
    for path in archivos:
        try:
            ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, UnicodeError, SyntaxError, ValueError) as exc:
            errores.append(f"{path.relative_to(PROYECTO)}: {exc}")
    check("Sintaxis Python", "OK" if not errores else "FALLO",
          f"{len(archivos)} archivos revisados" + ("; " + " | ".join(errores[:8]) if errores else ""))
    return not errores


def auditar_timer():
    vig_integrada = (PROYECTO / "vigilancia_fondo.py").is_file() and (PROYECTO / "vigilancia_rama.py").is_file()
    duplicados = []
    if TIMER_DIR.is_dir():
        for path in TIMER_DIR.glob("*.timer"):
            try:
                schedules = [line.partition("=")[2].strip() for line in
                             path.read_text(encoding="utf-8").splitlines()
                             if line.strip().startswith("OnCalendar=")]
                if path != TIMER_FILE and any("19:00:00" in value and "Mon..Fri" in value
                                              for value in schedules):
                    duplicados.append(path.name)
            except OSError:
                continue
    check("Timers duplicados del horario de las 7:00 PM", "OK" if not duplicados else "FALLO",
          "ninguno" if not duplicados else ", ".join(duplicados))

    if not TIMER_FILE.exists():
        if vig_integrada:
            check("Vigilancia Rama Judicial", "OK", "integrada cada 15 min (vigilancia_fondo.py + vigilancia_rama.py)")
            return not duplicados
        check("Vigilancia Rama Judicial", "AVISO", "sin avatar-rama.timer ni vigilancia_fondo.py")
        return False

    try:
        contenido = TIMER_FILE.read_text(encoding="utf-8")
        calendarios = [line.partition("=")[2].strip() for line in contenido.splitlines()
                       if line.strip().startswith("OnCalendar=")]
        hora_ok = any("19:00:00" in valor for valor in calendarios)
        check("Horario en unidad avatar-rama.timer", "OK" if hora_ok else "FALLO",
              ", ".join(calendarios) if calendarios else "sin OnCalendar")
    except OSError as exc:
        check("Horario en unidad avatar-rama.timer", "FALLO", str(exc))
        hora_ok = False

    if not shutil.which("systemctl"):
        check("Estado activo del timer", "INFO", "systemctl no disponible; vigilancia integrada activa")
        return hora_ok and not duplicados
    try:
        result = subprocess.run(["systemctl", "--user", "is-active", "avatar-rama.timer"],
                                capture_output=True, text=True, timeout=3, check=False)
        active = result.stdout.strip()
        check("Estado activo del timer", "OK" if active == "active" else "AVISO",
              active or result.stderr.strip() or f"código {result.returncode}")
        return hora_ok and not duplicados and (active == "active" or vig_integrada)
    except (OSError, subprocess.TimeoutExpired) as exc:
        check("Estado activo del timer", "NO VERIFICABLE", str(exc))
        return hora_ok and not duplicados and vig_integrada


def auditar_excel(path):
    if not path.exists():
        check(path.name, "AVISO", "aún no generado")
        return True
    try:
        with zipfile.ZipFile(path, "r") as book:
            bad_member = book.testzip()
            names = set(book.namelist())
            required = {"[Content_Types].xml", "xl/workbook.xml"}
            missing = required - names
            if bad_member or missing:
                detail = f"miembro dañado: {bad_member}" if bad_member else "faltan " + ", ".join(sorted(missing))
                check(path.name, "FALLO", detail)
                return False
            ElementTree.fromstring(book.read("xl/workbook.xml"))
        check(path.name, "OK", "existe, ZIP íntegro y workbook.xml legible")
        return True
    except (OSError, zipfile.BadZipFile, KeyError, ElementTree.ParseError) as exc:
        check(path.name, "FALLO", str(exc))
        return False


def auditar_archivos_auxiliares():
    encontrados = []
    if ASISTENTE.exists():
        for path in ASISTENTE.rglob("*"):
            if not path.is_file():
                continue
            name = path.name.lower()
            if name.endswith(".md") or name in {"terminos_rama.docx", "seguimiento_rama.docx"}:
                encontrados.append(path.relative_to(ASISTENTE).as_posix())
    basura = [p for p in encontrados if Path(p).name.lower() in {
        "seguimiento_rama.md", "terminos_rama.md", "terminos_procesales.md",
        "terminos_rama.docx", "seguimiento_rama.docx"}]
    check("Archivos auxiliares heredados", "OK" if not basura else "AVISO",
          "ninguno" if not basura else "detectados (no se modificaron): " + ", ".join(basura))
    otros_md = [p for p in encontrados if p not in basura]
    check("Otros .md en Asistente", "INFO", ", ".join(otros_md) if otros_md else "ninguno")
    return not basura


def _tcp_disponible(host, port):
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def auditar_motores():
    comandos = ("codex", "copilot", "agy", "opencode", "ollama")
    disponibles = [f"{cmd}={shutil.which(cmd) or 'ausente'}" for cmd in comandos]
    endpoints = (("OpenCode 127.0.0.1:4096", "127.0.0.1", 4096),
                 ("Ollama 127.0.0.1:11434", "127.0.0.1", 11434))
    online = [name for name, host, port in endpoints if _tcp_disponible(host, port)]
    configured = [name for name, host, port in endpoints]
    hay_bin = any(shutil.which(c) for c in comandos)
    check("Motores configurados (binarios)", "OK" if hay_bin else "AVISO",
          "; ".join(disponibles))
    check("Conectividad local de motores", "OK" if online else "AVISO",
          ", ".join(online) if online else "sin sockets disponibles; comprobados " + ", ".join(configured))
    return hay_bin


def auditar_reglas():
    if not REGLAS_FILE.exists():
        check("reglas_permanentes.json", "AVISO", "no existe aún")
        return True
    try:
        reglas = json.loads(REGLAS_FILE.read_text(encoding="utf-8"))
        validas = isinstance(reglas, list) and all(
            isinstance(r, dict) and isinstance(r.get("id"), int)
            and isinstance(r.get("regla"), str) and isinstance(r.get("activa"), bool)
            and r.get("ambito") in {"global", "juridico", "codigo", "documentos"}
            and isinstance(r.get("fecha_creacion"), str)
            for r in reglas
        )
        activas = sum(1 for r in reglas if r.get("activa")) if isinstance(reglas, list) else 0
        check("reglas_permanentes.json", "OK" if validas else "FALLO",
              f"estructura legible; {activas} activas" if validas else "JSON o esquema inválido")
        return validas
    except (OSError, json.JSONDecodeError) as exc:
        check("reglas_permanentes.json", "FALLO", str(exc))
        return False


def main():
    print(f"REPORTE DE SALUD — {PROYECTO.name} (solo lectura)")
    print(f"Proyecto: {PROYECTO}")
    resultados = [
        auditar_sintaxis(),
        auditar_timer(),
        auditar_excel(EXCEL_PUBLICACIONES),
        auditar_excel(EXCEL_TERMINOS),
        auditar_archivos_auxiliares(),
        auditar_motores(),
        auditar_reglas(),
    ]
    fallos = resultados.count(False)
    print(f"Resultado: {'SALUDABLE' if fallos == 0 else 'REVISAR'} ({fallos} comprobaciones no confirmadas/fallidas)")
    return 0 if fallos == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
