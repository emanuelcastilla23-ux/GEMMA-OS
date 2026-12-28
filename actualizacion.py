"""Actualización en un clic de GEMMA OS: detección, instalación segura en sitio y reinicio automático.

Soporta instalaciones con repositorio `.git` (fast-forward limpio) e instalaciones sin `.git`
(paquete Windows/ZIP descargado desde GitHub), blindando los datos del usuario y revirtiendo
ante cualquier fallo de red, permisos o conflicto.
"""

import hashlib
import hmac
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

try:
    import subprocess_compat as subprocess
except Exception:
    import subprocess

try:
    from PySide6 import QtCore
except ImportError:
    from PyQt6 import QtCore

import plataforma
import resiliencia

Signal = getattr(QtCore, "Signal", None) or getattr(QtCore, "pyqtSignal")

REPO = "emanuelcastilla23-ux/GEMMA-OS"
RAMA = "main"
RAIZ = Path(__file__).resolve().parent
INTERVALO_MS = 6 * 60 * 60 * 1000  # revisa cada 6 horas
PRIMERA_REVISION_MS = 5000

_HOSTS_ACTUALIZACION_PERMITIDOS = frozenset({
    "github.com",
    "raw.githubusercontent.com",
    "api.github.com",
    "codeload.github.com",
})
MAX_BYTES_META = 2 * 1024 * 1024              # 2 MiB para VERSION/API
MAX_BYTES_ZIP = 100 * 1024 * 1024             # 100 MiB para descarga ZIP
MAX_ARCHIVOS_ZIP = 5000
MAX_BYTES_DESCOMPRIMIDOS_ZIP = 250 * 1024 * 1024  # 250 MiB
ARCHIVO_BLOQUEO_ACTUALIZACION = ".bloquear_actualizacion_remota"
ARCHIVO_COMMIT_LOCAL = ".gemma_commit"
ENV_BLOQUEO_ACTUALIZACION = "GEMMA_BLOQUEAR_ACTUALIZACION"
_RE_SHA_HEX = re.compile(r"^[0-9a-f]{7,40}$")
_MSG_BLOQUEO_REMOTO = "Las actualizaciones remotas están deshabilitadas en esta instalación."

_vivos = []  # evita que Python recolecte hilos y diálogos activos
_pospuesta_sesion = False
_instalando = False
_buscando = False
_lock_busqueda = threading.Lock()
_ultima_disponible = None


def busqueda_en_curso() -> bool:
    """Indica si hay una búsqueda de actualizaciones (manual o automática) en curso."""
    with _lock_busqueda:
        return bool(_buscando)


def _adquirir_busqueda() -> bool:
    global _buscando
    with _lock_busqueda:
        if _buscando or _instalando:
            return False
        _buscando = True
        return True


def _liberar_busqueda() -> None:
    global _buscando
    with _lock_busqueda:
        _buscando = False

_DIRS_BLINDADOS = {
    ".git", ".venv", "venv", "runtime", "__pycache__",
    "historial", "casos", "transcripciones", "_tmp", ".freebuff",
}

_ARCHIVOS_BLINDADOS = {
    ".env",
    "radicados.json",
    "terminos.json",
    "reglas_permanentes.json",
    "perfil_abogado.json",
    "historial_chat.json",
    "casos_meta.json",
    "tareas.json",
    "eventos.json",
    "conocimiento_integral.json",
    "cache_redaccion_ia.json",
    "novedades_ui.json",
    "razonamiento_motores.json",
    "fuente_audio.json",
    "config_temperatura.json",
    "config_ui.json",
    "config_ui_editorial.json",
    "ajedrez_config.json",
    "themis_parametros.json",
    "modelo_agy.txt",
    "web_clave.txt",
    "agenda_casos.ics",
    "sistema_manifiesto.json",
    "gemma-os-windows.zip",
    "ultimo_debate.json",
    "memoria_agente.db",
    "memoria_agente.db-wal",
    "memoria_agente.db-shm",
    "memoria_agente.db-journal",
    "cpnu_cache.db",
    "cpnu_cache.db-wal",
    "cpnu_cache.db-shm",
    "cpnu_cache.db-journal",
    "bitacora_ejecucion.jsonl",
    "estado_degradado.json",
}

_PREFS_RASTREADAS = {
    "fuente_audio.json",
    "razonamiento_motores.json",
    "config_ui_editorial.json",
    "config_temperatura.json",
}


def es_ruta_blindada(rel) -> bool:
    """Devuelve True si la ruta relativa pertenece a datos privados del usuario o runtime local."""
    p = Path(rel)
    if not p.parts:
        return True
    partes_low = [seg.lower() for seg in p.parts]
    if any(seg in _DIRS_BLINDADOS for seg in partes_low):
        return True
    nombre = partes_low[-1]
    if nombre in _ARCHIVOS_BLINDADOS:
        return True
    if nombre.startswith((".env.", ".estado_", ".consulta_", "alerta_", "cola_", "memoria", "estado_")):
        if nombre.startswith("memoria") and not nombre.endswith(".json"):
            return False
        if nombre.startswith("estado_") and not nombre.endswith(".json"):
            return False
        return True
    if nombre.endswith((".log", ".jsonl", ".lock", ".gemma_pend", ".db", ".db-wal", ".db-shm", ".db-journal", ".sqlite", ".sqlite3")) or ".bak" in nombre or nombre.startswith(("memoria_agente.db", "bitacora_ejecucion")):
        return True
    return False


def posponer_en_sesion() -> None:
    """Marca que el usuario eligió 'Más tarde' y evita repetir el aviso automático en esta sesión."""
    global _pospuesta_sesion
    _pospuesta_sesion = True


def fue_pospuesta_en_sesion() -> bool:
    return bool(_pospuesta_sesion)


def ultima_disponible():
    return dict(_ultima_disponible) if isinstance(_ultima_disponible, dict) else None


def reiniciar_estado_sesion() -> None:
    """Restablece banderas de sesión (usado en pruebas automáticas)."""
    global _pospuesta_sesion, _instalando, _ultima_disponible
    _pospuesta_sesion = False
    _instalando = False
    _ultima_disponible = None


def _token(raiz=None):
    t = os.environ.get("GITHUB_TOKEN")
    if t:
        return t.strip()
    env = (Path(raiz) if raiz else RAIZ) / ".env"
    if env.exists():
        for linea in env.read_text(encoding="utf-8", errors="ignore").splitlines():
            if linea.strip().startswith("GITHUB_TOKEN="):
                return linea.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def version_local(raiz=None):
    f = (Path(raiz) if raiz else RAIZ) / "VERSION"
    try:
        return f.read_text(encoding="utf-8").strip() or "0.0.0"
    except Exception:
        return "0.0.0"


__version__ = version_local()


def _tupla(v):
    return tuple(int(x) for x in re.findall(r"\d+", str(v or ""))) or (0,)


def actualizacion_remota_bloqueada(raiz=None) -> bool:
    """Devuelve True si las actualizaciones remotas están bloqueadas por variable de entorno o archivo marcador."""
    env_val = str(os.environ.get(ENV_BLOQUEO_ACTUALIZACION, "") or "").strip().lower()
    if env_val in ("1", "true", "si", "sí", "yes"):
        return True
    base = Path(raiz) if raiz else RAIZ
    return (base / ARCHIVO_BLOQUEO_ACTUALIZACION).exists()


def _validar_url_actualizacion(url: str) -> str:
    """Exige estrictamente https:// y un host en la allowlist oficial de GitHub."""
    url_txt = str(url or "").strip()
    partes = urllib.parse.urlsplit(url_txt)
    esquema = partes.scheme.lower()
    if esquema != "https":
        raise ValueError(
            f"URL de actualización rechazada: se requiere esquema https:// (recibido: '{esquema or 'vacío'}://')."
        )
    host = (partes.hostname or "").strip().lower().rstrip(".")
    if host not in _HOSTS_ACTUALIZACION_PERMITIDOS:
        raise ValueError(
            f"URL de actualización rechazada: host no autorizado '{host or 'vacío'}'."
        )
    return url_txt


def _leer_stream_con_limite(resp, max_bytes: int, etiqueta: str = "respuesta") -> bytes:
    """Lee una respuesta HTTP en bloques respetando estrictamente max_bytes."""
    tope = int(max_bytes)
    if tope <= 0:
        raise ValueError(f"max_bytes debe ser > 0 (recibido: {max_bytes!r}).")
    headers = getattr(resp, "headers", None)
    if headers is not None and hasattr(headers, "get"):
        raw_cl = headers.get("Content-Length")
        if raw_cl is not None:
            try:
                cl_val = int(str(raw_cl).strip())
            except ValueError:
                cl_val = None
            if cl_val is not None and cl_val > tope:
                raise ValueError(
                    f"La {etiqueta} excedió el tamaño máximo permitido ({tope} bytes; Content-Length={cl_val})."
                )
    trozos = []
    total = 0
    while True:
        tam_lectura = min(64 * 1024, (tope - total) + 1)
        bloque = resp.read(tam_lectura)
        if not bloque:
            break
        total += len(bloque)
        if total > tope:
            raise ValueError(
                f"La {etiqueta} excedió el tamaño máximo permitido ({tope} bytes)."
            )
        trozos.append(bloque)
    return b"".join(trozos)


def _verificar_sha256_archivo(ruta: Path, sha256_esperado: str) -> None:
    """Verifica el hash SHA-256 de un archivo en tiempo constante."""
    esperado = str(sha256_esperado or "").strip().lower()
    if esperado.startswith("sha256:"):
        esperado = esperado.split(":", 1)[1].strip()
    if not re.fullmatch(r"[0-9a-f]{64}", esperado):
        raise ValueError("El hash SHA-256 esperado no tiene un formato válido (64 caracteres hexadecimales).")
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        while True:
            bloque = f.read(64 * 1024)
            if not bloque:
                break
            h.update(bloque)
    actual = h.hexdigest().lower()
    if not hmac.compare_digest(actual, esperado):
        raise ValueError(
            "La verificación de integridad SHA-256 del paquete de actualización falló (hash no coincide)."
        )


def _registrar_advertencia(mensaje: str, advertencias: list | None = None) -> None:
    """Registra una advertencia sanitizada en stderr y opcionalmente en la lista devuelta al usuario."""
    texto = str(mensaje or "").strip()
    if not texto:
        return
    print(f"[actualizacion] ADVERTENCIA: {texto}", file=sys.stderr, flush=True)
    if advertencias is not None:
        advertencias.append(texto)


def _pedir(url, aceptar="application/vnd.github+json", timeout=25):
    url_valida = _validar_url_actualizacion(url)
    cab = {
        "Accept": aceptar,
        "User-Agent": "gemma-os-actualizador",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    tok = _token()
    if tok:
        cab["Authorization"] = "Bearer " + tok
    t_eff = resiliencia.validar_timeout(timeout, defecto=25.0)
    resp = resiliencia.http_abrir(
        urllib.request.Request(url_valida, headers=cab),
        timeout=t_eff,
        servicio="actualizacion",
        operacion="github_actualizacion",
        bloquear_downgrade=True,
    )
    url_final = ""
    if hasattr(resp, "geturl"):
        try:
            url_final = str(resp.geturl() or "")
        except Exception:
            url_final = ""
    if not url_final:
        url_final = str(getattr(resp, "url", "") or "")
    if url_final:
        try:
            _validar_url_actualizacion(url_final)
        except Exception:
            cerrar = getattr(resp, "close", None)
            if callable(cerrar):
                try:
                    cerrar()
                except Exception:
                    pass
            raise
    return resp


def _respaldar_datos_blindados(raiz: Path) -> dict:
    """Snapshot en memoria de archivos de datos/preferencias del usuario y carpeta historial/."""
    respaldo = {}
    try:
        for entry in raiz.iterdir():
            if entry.is_file() and es_ruta_blindada(entry.name):
                try:
                    respaldo[entry.name] = entry.read_bytes()
                except OSError:
                    pass
    except OSError:
        pass
    hist_dir = raiz / "historial"
    if hist_dir.is_dir():
        for f in hist_dir.rglob("*"):
            if f.is_file():
                try:
                    rel = f.relative_to(raiz).as_posix()
                    respaldo[rel] = f.read_bytes()
                except OSError:
                    pass
    return respaldo


def _restaurar_datos_blindados(raiz: Path, respaldo: dict) -> None:
    """Garantiza que ningún archivo blindado del usuario haya sido alterado o eliminado."""
    for rel_posix, raw in (respaldo or {}).items():
        dest = raiz / rel_posix
        try:
            if dest.is_file() and dest.read_bytes() == raw:
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.parent / (f".{dest.name}.gemma_restore_{os.getpid()}")
            tmp.write_bytes(raw)
            os.replace(tmp, dest)
        except OSError:
            pass


def _verificar_permisos_escritura(raiz: Path) -> tuple[bool, str]:
    prueba = raiz / f".gemma_upd_perm_{os.getpid()}"
    try:
        prueba.write_text("ok", encoding="utf-8")
        prueba.unlink(missing_ok=True)
        return True, ""
    except OSError as exc:
        return False, f"Sin permisos de escritura en {raiz}: {exc}"


def _construir_comando_reparar_accesos(raiz=None) -> list[str] | None:
    """Construye el comando PowerShell seguro para reparar accesos directos en Windows."""
    base = Path(raiz).resolve() if raiz else RAIZ
    script = base / "instalador" / "crear_accesos.ps1"
    if not script.is_file():
        return None
    return [
        "powershell",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(script),
    ]


def reparar_accesos_windows(raiz=None) -> bool:
    """Repara silenciosamente y sin bloquear los accesos directos GEMMA OS.lnk en Windows."""
    if sys.platform != "win32":
        return False
    cmd = _construir_comando_reparar_accesos(raiz)
    if not cmd:
        return False
    base = Path(raiz).resolve() if raiz else RAIZ
    kwargs = {
        "cwd": str(base),
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "stdin": subprocess.DEVNULL,
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
    }
    try:
        subprocess.Popen(cmd, **kwargs)
        return True
    except Exception as exc:
        _registrar_advertencia(f"No se pudo iniciar la reparación de accesos directos: {exc}")
        return False


def _construir_comando_reparar_app_macos(raiz=None) -> list[str] | None:
    """Construye el comando seguro para reparar ~/Applications/GEMMA OS.app en macOS."""
    base = Path(raiz).resolve() if raiz else RAIZ
    script = base / "instalador" / "crear_app_macos.sh"
    if not script.is_file():
        return None
    return ["bash", str(script), str(base)]


def reparar_app_macos(raiz=None) -> bool:
    """Repara silenciosamente y sin bloquear el bundle GEMMA OS.app en macOS."""
    if sys.platform != "darwin":
        return False
    cmd = _construir_comando_reparar_app_macos(raiz)
    if not cmd:
        return False
    base = Path(raiz).resolve() if raiz else RAIZ
    kwargs = {
        "cwd": str(base),
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "stdin": subprocess.DEVNULL,
    }
    try:
        subprocess.Popen(cmd, **kwargs)
        return True
    except Exception as exc:
        _registrar_advertencia(f"No se pudo iniciar la reparación de GEMMA OS.app: {exc}")
        return False


def _actualizar_manifiesto_post_install(raiz: Path, nueva_ver: str) -> list[str]:
    """Regenera sistema_manifiesto.json con la nueva versión y firmas de módulos actualizadas."""
    advertencias: list[str] = []
    py_bin = plataforma.python_app(raiz)
    script = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "import autoconocimiento; autoconocimiento.obtener_manifiesto(forzar=True)"
    )
    try:
        r = subprocess.run(
            [py_bin, "-X", "utf8", "-c", script, str(raiz)],
            cwd=str(raiz),
            capture_output=True,
            text=True,
            timeout=20,
        )
        if r.returncode == 0 and (raiz / "sistema_manifiesto.json").is_file():
            return advertencias
        detalle = (r.stderr or r.stdout or f"código de salida {r.returncode}").strip()[:200]
        _registrar_advertencia(f"No se pudo regenerar sistema_manifiesto.json ({detalle}); se intentará fallback.", advertencias)
    except Exception as exc:
        _registrar_advertencia(f"Error al ejecutar regeneración de manifiesto: {exc}", advertencias)
    # Fallback directo si el subproceso no pudo ejecutarse
    try:
        ruta_m = raiz / "sistema_manifiesto.json"
        if ruta_m.is_file():
            datos = json.loads(ruta_m.read_text(encoding="utf-8"))
            if isinstance(datos, dict):
                datos.setdefault("identidad", {})["version"] = nueva_ver
                datos["firma"] = f"{nueva_ver}|post_update"
                tmp = ruta_m.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
                os.replace(tmp, ruta_m)
    except Exception as exc:
        _registrar_advertencia(f"Fallback de manifiesto falló: {exc}", advertencias)
    return advertencias


def _sincronizar_dependencias_si_cambio(raiz: Path, req_antes) -> list[str]:
    advertencias: list[str] = []
    req_path = raiz / "requirements.txt"
    if not req_path.is_file():
        return advertencias
    try:
        req_despues = req_path.read_bytes()
    except OSError as exc:
        _registrar_advertencia(f"No se pudo leer requirements.txt tras actualizar: {exc}", advertencias)
        return advertencias
    if req_antes == req_despues:
        return advertencias
    if not ((raiz / ".venv").is_dir() or (raiz / "venv").is_dir()):
        return advertencias
    py_bin = plataforma.python_app(raiz)
    try:
        r = subprocess.run(
            [py_bin, "-m", "pip", "install", "--disable-pip-version-check", "--quiet", "-r", str(req_path)],
            cwd=str(raiz),
            capture_output=True,
            text=True,
            timeout=120,
        )
        if getattr(r, "returncode", 0) != 0:
            detalle = (getattr(r, "stderr", "") or getattr(r, "stdout", "") or f"código {r.returncode}").strip()[:200]
            _registrar_advertencia(f"pip install devolvió error al sincronizar dependencias: {detalle}", advertencias)
    except Exception as exc:
        _registrar_advertencia(f"No se pudieron sincronizar dependencias con pip: {exc}", advertencias)
    return advertencias


def _actualizar_por_git(raiz: Path, rama: str, emit) -> dict:
    emit(15, "Descargando actualización...", "descargando")
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")

    def _git(args, timeout=60):
        return subprocess.run(
            ["git", "-C", str(raiz)] + args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=timeout,
        )

    st = _git(["status", "--porcelain", "--untracked-files=no"])
    if st.returncode != 0:
        return {"ok": False, "modo": "git", "error": f"No se pudo leer el estado git: {(st.stderr or st.stdout).strip()}"}

    prefs_sucias = []
    codigo_sucio = []
    for linea in (st.stdout or "").splitlines():
        if len(linea) < 4:
            continue
        ruta_mod = linea[3:].strip().split(" -> ")[-1].strip('"')
        if ruta_mod.lower() in _PREFS_RASTREADAS:
            prefs_sucias.append(ruta_mod)
        else:
            codigo_sucio.append(ruta_mod)

    fetch = _git(["fetch", "--quiet", "origin", rama], timeout=90)
    if fetch.returncode != 0:
        err = (fetch.stderr or fetch.stdout or "Error de red al consultar origin").strip()
        return {"ok": False, "modo": "git", "error": f"No se pudo descargar desde GitHub (git fetch): {err[:240]}"}

    emit(55, "Instalando...", "instalando")

    if codigo_sucio:
        diff_rem = _git(["diff", "--name-only", "HEAD..FETCH_HEAD"])
        archivos_rem = set((diff_rem.stdout or "").splitlines())
        en_conflicto = [c for c in codigo_sucio if c in archivos_rem]
        if en_conflicto:
            return {
                "ok": False,
                "modo": "git",
                "error": (
                    "Hay cambios locales sin confirmar en archivos del sistema "
                    f"({', '.join(en_conflicto[:4])}). Confirma o descarta esos cambios antes de actualizar."
                ),
            }

    if prefs_sucias:
        _git(["checkout", "--"] + prefs_sucias)

    merge = _git(["merge", "--ff-only", "FETCH_HEAD"], timeout=60)
    if merge.returncode != 0:
        err = (merge.stderr or merge.stdout or "No se pudo aplicar fast-forward").strip()
        return {
            "ok": False,
            "modo": "git",
            "error": f"No se pudo aplicar la actualización limpiamente (se conservó tu versión actual): {err[:240]}",
        }

    return {"ok": True, "modo": "git", "pendientes_win": [], "error": ""}


def _localizar_raiz_extraida(carpeta_ext: Path) -> Path | None:
    if (carpeta_ext / "VERSION").is_file() and (carpeta_ext / "avatar.py").is_file():
        return carpeta_ext
    hijos = [p for p in carpeta_ext.iterdir() if p.is_dir()]
    for h in hijos:
        if (h / "VERSION").is_file() and (h / "avatar.py").is_file():
            return h
    return None


def _extraer_zip_seguro(
    zip_path: Path,
    destino: Path,
    max_archivos: int = MAX_ARCHIVOS_ZIP,
    max_bytes: int = MAX_BYTES_DESCOMPRIMIDOS_ZIP,
) -> None:
    base_res = destino.resolve()
    archivos_vistos = 0
    bytes_totales = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            nombre = info.filename or ""
            # Rechazar enlaces simbólicos (Unix S_IFLNK)
            if stat.S_ISLNK((info.external_attr or 0) >> 16):
                raise ValueError(f"Enlace simbólico no permitido en el paquete: {nombre}")
            # Rechazar rutas absolutas o con traversal
            if nombre.startswith(("/", "\\")) or Path(nombre).is_absolute():
                raise ValueError(f"Ruta absoluta insegura en el paquete: {nombre}")
            objetivo = (destino / nombre).resolve()
            if base_res not in objetivo.parents and objetivo != base_res:
                raise ValueError(f"Ruta insegura en el paquete: {nombre}")
            if info.is_dir():
                objetivo.mkdir(parents=True, exist_ok=True)
                continue
            archivos_vistos += 1
            if archivos_vistos > max_archivos:
                raise ValueError(
                    f"El paquete excede el número máximo de archivos permitidos ({max_archivos})."
                )
            objetivo.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, open(objetivo, "wb") as dst:
                while True:
                    tam = min(64 * 1024, max(1, (max_bytes - bytes_totales) + 1))
                    bloque = src.read(tam)
                    if not bloque:
                        break
                    bytes_totales += len(bloque)
                    if bytes_totales > max_bytes:
                        dst.close()
                        try:
                            objetivo.unlink(missing_ok=True)
                        except OSError:
                            pass
                        raise ValueError(
                            f"El paquete excede el tamaño máximo descomprimido permitido ({max_bytes} bytes)."
                        )
                    dst.write(bloque)


def _actualizar_por_zip(
    raiz: Path,
    rama: str,
    emit,
    url_zip_override=None,
    sha256_esperado: str | None = None,
) -> dict:
    emit(10, "Descargando actualización...", "descargando")
    url = url_zip_override or f"https://github.com/{REPO}/archive/refs/heads/{rama}.zip"
    tmpdir = Path(tempfile.mkdtemp(prefix="gemma_upd_"))
    try:
        zip_path = tmpdir / "update.zip"
        try:
            resp = _pedir(url, "*/*", timeout=45)
            try:
                raw_cl = resp.headers.get("Content-Length") if getattr(resp, "headers", None) is not None else None
                total = 0
                if raw_cl is not None:
                    try:
                        total = int(str(raw_cl).strip())
                    except ValueError:
                        total = 0
                if total > MAX_BYTES_ZIP:
                    return {
                        "ok": False,
                        "modo": "zip",
                        "error": f"El paquete de actualización excedió el tamaño máximo permitido ({MAX_BYTES_ZIP} bytes; Content-Length={total}).",
                    }
                leido = 0
                with open(zip_path, "wb") as out:
                    while True:
                        tam_lectura = min(64 * 1024, (MAX_BYTES_ZIP - leido) + 1)
                        bloque = resp.read(tam_lectura)
                        if not bloque:
                            break
                        leido += len(bloque)
                        if leido > MAX_BYTES_ZIP:
                            return {
                                "ok": False,
                                "modo": "zip",
                                "error": f"El paquete de actualización excedió el tamaño máximo permitido ({MAX_BYTES_ZIP} bytes).",
                            }
                        out.write(bloque)
                        if total > 0:
                            pct = 10 + int(48 * min(1.0, leido / total))
                            emit(pct, "Descargando actualización...", "descargando")
                        else:
                            emit(35, "Descargando actualización...", "descargando")
            finally:
                cerrar = getattr(resp, "close", None)
                if callable(cerrar):
                    cerrar()
        except Exception as exc:
            return {"ok": False, "modo": "zip", "error": f"Error de red al descargar la actualización: {exc}"}

        if sha256_esperado:
            try:
                _verificar_sha256_archivo(zip_path, sha256_esperado)
            except Exception as exc:
                return {"ok": False, "modo": "zip", "error": str(exc)}

        if not zipfile.is_zipfile(zip_path):
            return {"ok": False, "modo": "zip", "error": "El paquete descargado no es un archivo ZIP válido."}

        try:
            with zipfile.ZipFile(zip_path, "r") as zf_chk:
                primer_corrupto = zf_chk.testzip()
            if primer_corrupto is not None:
                return {
                    "ok": False,
                    "modo": "zip",
                    "error": f"El paquete descargado falló la verificación interna de integridad ({primer_corrupto}).",
                }
        except Exception as exc:
            return {"ok": False, "modo": "zip", "error": f"El paquete descargado está corrupto o es inválido: {exc}"}

        emit(62, "Instalando...", "instalando")
        ext_dir = tmpdir / "extracted"
        ext_dir.mkdir(parents=True, exist_ok=True)
        try:
            _extraer_zip_seguro(zip_path, ext_dir)
        except Exception as exc:
            return {"ok": False, "modo": "zip", "error": f"El paquete descargado está corrupto o es inválido: {exc}"}

        src_root = _localizar_raiz_extraida(ext_dir)
        if src_root is None:
            return {"ok": False, "modo": "zip", "error": "El paquete descargado no contiene una instalación válida de GEMMA OS."}

        archivos = []
        for f in sorted(src_root.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(src_root)
            if es_ruta_blindada(rel):
                continue
            archivos.append((rel, f))

        if not archivos:
            return {"ok": False, "modo": "zip", "error": "El paquete no contiene archivos aplicables."}

        respaldo_codigo = {}
        creados = []
        pendientes_win = []
        total_arch = max(1, len(archivos))

        try:
            for idx, (rel, src_file) in enumerate(archivos, 1):
                nuevo = src_file.read_bytes()
                dest = raiz / rel
                viejo = dest.read_bytes() if dest.is_file() else None
                if viejo == nuevo:
                    continue

                if viejo is not None:
                    respaldo_codigo[rel] = viejo
                else:
                    creados.append(dest)

                dest.parent.mkdir(parents=True, exist_ok=True)
                tmp_dest = dest.parent / f".{dest.name}.gemma_tmp_{os.getpid()}"
                tmp_dest.write_bytes(nuevo)
                try:
                    if dest.is_file():
                        os.chmod(tmp_dest, stat.S_IMODE(dest.stat().st_mode))
                    elif dest.suffix.lower() in (".sh", ".command"):
                        os.chmod(tmp_dest, 0o755)
                except OSError:
                    pass

                reemplazado = False
                ultimo_err = None
                for _ in range(3 if plataforma.ES_WIN else 1):
                    try:
                        os.replace(tmp_dest, dest)
                        reemplazado = True
                        break
                    except PermissionError as exc:
                        ultimo_err = exc
                        if plataforma.ES_WIN:
                            time.sleep(0.15)
                        else:
                            raise
                    except OSError:
                        raise

                if not reemplazado:
                    if plataforma.ES_WIN and isinstance(ultimo_err, PermissionError):
                        pend = dest.parent / f".{dest.name}.gemma_pend"
                        os.replace(tmp_dest, pend)
                        pendientes_win.append([str(pend), str(dest)])
                    else:
                        if tmp_dest.exists():
                            tmp_dest.unlink(missing_ok=True)
                        raise ultimo_err or OSError(f"No se pudo reemplazar {dest}")

                if idx % 10 == 0 or idx == total_arch:
                    pct = 65 + int(25 * idx / total_arch)
                    emit(pct, "Instalando...", "instalando")
        except Exception as exc:
            # Rollback completo para nunca dejar la aplicación a medio actualizar
            for rel_rb, raw_rb in respaldo_codigo.items():
                dest_rb = raiz / rel_rb
                try:
                    dest_rb.parent.mkdir(parents=True, exist_ok=True)
                    tmp_rb = dest_rb.parent / f".{dest_rb.name}.gemma_rb_{os.getpid()}"
                    tmp_rb.write_bytes(raw_rb)
                    os.replace(tmp_rb, dest_rb)
                except OSError:
                    pass
            for creado in creados:
                try:
                    if creado.exists():
                        creado.unlink()
                except OSError:
                    pass
            for pend_src, _ in pendientes_win:
                try:
                    if os.path.exists(pend_src):
                        os.remove(pend_src)
                except OSError:
                    pass
            return {
                "ok": False,
                "modo": "zip",
                "error": f"Falló la instalación y se revirtieron los cambios para proteger tu aplicación: {exc}",
            }

        return {"ok": True, "modo": "zip", "pendientes_win": pendientes_win, "error": ""}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def aplicar_actualizacion_en_sitio(
    raiz=None,
    al_progreso=None,
    url_zip_override=None,
    rama_override=None,
    sha256_esperado: str | None = None,
) -> dict:
    """Aplica la última versión en el mismo directorio, preservando todos los datos del usuario."""
    base = Path(raiz).resolve() if raiz else RAIZ
    rama = str(rama_override or RAMA).strip() or RAMA

    if actualizacion_remota_bloqueada(base):
        return {
            "ok": False,
            "modo": "bloqueado",
            "version": version_local(base),
            "pendientes_win": [],
            "advertencias": [],
            "error": _MSG_BLOQUEO_REMOTO,
        }

    def emit(pct, texto, fase):
        if callable(al_progreso):
            try:
                al_progreso(int(pct), str(texto), str(fase))
            except Exception:
                pass

    ok_perm, err_perm = _verificar_permisos_escritura(base)
    if not ok_perm:
        return {
            "ok": False,
            "modo": "none",
            "version": version_local(base),
            "pendientes_win": [],
            "advertencias": [],
            "error": err_perm,
        }

    respaldo_blindados = _respaldar_datos_blindados(base)
    req_path = base / "requirements.txt"
    req_antes = req_path.read_bytes() if req_path.is_file() else None

    try:
        usar_git = (base / ".git").exists() and bool(shutil.which("git")) and not url_zip_override
        if usar_git:
            res = _actualizar_por_git(base, rama, emit)
        else:
            res = _actualizar_por_zip(
                base,
                rama,
                emit,
                url_zip_override=url_zip_override,
                sha256_esperado=sha256_esperado,
            )
    finally:
        _restaurar_datos_blindados(base, respaldo_blindados)

    if not res.get("ok"):
        res.setdefault("version", version_local(base))
        res.setdefault("pendientes_win", [])
        res.setdefault("advertencias", [])
        return res

    advertencias = []
    advertencias.extend(_sincronizar_dependencias_si_cambio(base, req_antes) or [])
    nueva_ver = version_local(base)
    global __version__
    __version__ = nueva_ver
    advertencias.extend(_actualizar_manifiesto_post_install(base, nueva_ver) or [])
    if sys.platform == "win32":
        reparar_accesos_windows(base)
    elif sys.platform == "darwin":
        reparar_app_macos(base)
    try:
        sha_nuevo = ""
        if (base / ".git").exists() and shutil.which("git"):
            sha_nuevo = _obtener_sha_git_local(base)
        elif not url_zip_override:
            sha_nuevo, _ = _consultar_commit_remoto("https://api.github.com/repos/%s/commits/%s" % (REPO, rama))
        if sha_nuevo:
            _guardar_commit_local(base, sha_nuevo)
    except Exception:
        pass
    emit(96, "Reiniciando...", "reiniciando")

    return {
        "ok": True,
        "modo": res.get("modo", "zip"),
        "version": nueva_ver,
        "pendientes_win": list(res.get("pendientes_win") or []),
        "advertencias": advertencias,
        "error": "",
    }


def _shas_coinciden(sha_local: str, sha_remoto: str) -> bool:
    a = str(sha_local or "").strip().lower()
    b = str(sha_remoto or "").strip().lower()
    if not _RE_SHA_HEX.match(a) or not _RE_SHA_HEX.match(b):
        return False
    return a == b or a.startswith(b) or b.startswith(a)


def _obtener_sha_git_local(raiz: Path) -> str:
    if not (raiz / ".git").exists() or not shutil.which("git"):
        return ""
    try:
        r = subprocess.run(
            ["git", "-C", str(raiz), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if r.returncode == 0:
            sha = (r.stdout or "").strip().lower()
            if _RE_SHA_HEX.match(sha):
                return sha
    except Exception:
        pass
    return ""


def commit_local(raiz=None) -> str:
    """Devuelve el SHA local registrado (.gemma_commit o git rev-parse HEAD), o cadena vacía."""
    base = Path(raiz) if raiz else RAIZ
    marcador = base / ARCHIVO_COMMIT_LOCAL
    if marcador.is_file():
        try:
            sha = marcador.read_text(encoding="utf-8", errors="ignore").strip().lstrip("\ufeff").strip().lower()
            if _RE_SHA_HEX.match(sha):
                return sha
        except OSError:
            pass
    return _obtener_sha_git_local(base)


def _guardar_commit_local(raiz: Path, sha: str) -> bool:
    limpio = str(sha or "").strip().lower()
    if not _RE_SHA_HEX.match(limpio):
        return False
    destino = Path(raiz) / ARCHIVO_COMMIT_LOCAL
    tmp = destino.with_name(f".gemma_commit.tmp.{os.getpid()}")
    try:
        tmp.write_text(limpio + "\n", encoding="utf-8")
        plataforma.reemplazar_atomico(tmp, destino)
        return True
    except OSError:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        return False


def _consultar_commit_remoto(url_commit: str) -> tuple[str, list[str]]:
    """Consulta SHA y mensaje del último commit remoto usando el transporte HTTPS endurecido."""
    resp_c = _pedir(url_commit)
    try:
        c_raw = _leer_stream_con_limite(resp_c, MAX_BYTES_META, "respuesta de commit")
    finally:
        cerrar = getattr(resp_c, "close", None)
        if callable(cerrar):
            cerrar()
    data = json.loads(c_raw.decode("utf-8", "replace"))
    sha = str(data.get("sha") or "").strip().lower()
    if not _RE_SHA_HEX.match(sha):
        return "", []
    msg = str((data.get("commit") or {}).get("message") or "")
    novedades = [x.strip("-• ").strip() for x in msg.splitlines() if x.strip()][:6]
    return sha, novedades


class Revisor(QtCore.QThread):
    hay_nueva = Signal(str, list)
    sin_novedad = Signal()
    fallo = Signal(str)

    def __init__(self, raiz=None, url_version_override=None, url_commit_override=None, parent=None):
        super().__init__(parent)
        self._raiz = Path(raiz) if raiz else RAIZ
        self._url_version_override = url_version_override or os.environ.get("GEMMA_UPDATE_VERSION_URL") or ""
        self._url_commit_override = url_commit_override or os.environ.get("GEMMA_UPDATE_COMMIT_URL") or ""

    def run(self):
        if actualizacion_remota_bloqueada(self._raiz):
            self.fallo.emit(_MSG_BLOQUEO_REMOTO)
            return
        try:
            url = self._url_version_override or ("https://raw.githubusercontent.com/%s/%s/VERSION" % (REPO, RAMA))
            resp_v = _pedir(url, "*/*")
            try:
                remota = _leer_stream_con_limite(resp_v, MAX_BYTES_META, "respuesta de VERSION").decode("utf-8", "replace").strip()
            finally:
                cerrar = getattr(resp_v, "close", None)
                if callable(cerrar):
                    cerrar()
            if not remota:
                self.sin_novedad.emit()
                return
            tupla_rem = _tupla(remota)
            tupla_loc = _tupla(version_local(self._raiz))
            if tupla_rem < tupla_loc:
                self.sin_novedad.emit()
                return
            if tupla_rem == tupla_loc:
                sha_loc = commit_local(self._raiz)
                try:
                    c_url = self._url_commit_override or ("https://api.github.com/repos/%s/commits/%s" % (REPO, RAMA))
                    sha_rem, nov_commit = _consultar_commit_remoto(c_url)
                except Exception as exc:
                    self.fallo.emit(
                        f"No se pudo verificar el último parche disponible en GitHub ({type(exc).__name__}). "
                        "Reintenta más tarde."
                    )
                    return
                if not sha_rem:
                    self.fallo.emit(
                        "No se pudo verificar el identificador del último parche en GitHub. Reintenta más tarde."
                    )
                    return
                if not sha_loc or not _shas_coinciden(sha_loc, sha_rem):
                    self.hay_nueva.emit(remota, nov_commit or ["Parche de estabilización disponible para %s." % remota])
                    return
                self.sin_novedad.emit()
                return
            novedades = []
            if not self._url_version_override:
                try:
                    rel_url = "https://api.github.com/repos/%s/releases/latest" % REPO
                    resp_r = _pedir(rel_url)
                    try:
                        rel_raw = _leer_stream_con_limite(resp_r, MAX_BYTES_META, "respuesta de release")
                    finally:
                        cerrar = getattr(resp_r, "close", None)
                        if callable(cerrar):
                            cerrar()
                    rel = json.loads(rel_raw.decode("utf-8", "replace"))
                    tag_rel = str(rel.get("tag_name") or "").lstrip("vV")
                    if tag_rel == remota.lstrip("vV") and rel.get("body"):
                        novedades = [
                            re.sub(r"^[#*\-•\s]+", "", x).strip()
                            for x in str(rel["body"]).splitlines()
                            if x.strip() and not x.strip().startswith("##")
                        ][:6]
                except Exception:
                    pass
                if not novedades:
                    try:
                        c_url = self._url_commit_override or ("https://api.github.com/repos/%s/commits/%s" % (REPO, RAMA))
                        _, novedades = _consultar_commit_remoto(c_url)
                    except Exception:
                        pass
            self.hay_nueva.emit(remota, novedades or ["Mejoras y correcciones de GEMMA OS."])
        except Exception as e:
            self.fallo.emit(str(e))


class Instalador(QtCore.QThread):
    progreso = Signal(int, str, str)
    terminado = Signal(bool, dict)

    def __init__(self, raiz=None, url_zip_override=None, parent=None):
        super().__init__(parent)
        self._raiz = Path(raiz) if raiz else RAIZ
        self._url_zip_override = url_zip_override or os.environ.get("GEMMA_UPDATE_ZIP_URL") or None

    def run(self):
        res = aplicar_actualizacion_en_sitio(
            raiz=self._raiz,
            al_progreso=lambda pct, txt, fase: self.progreso.emit(pct, txt, fase),
            url_zip_override=self._url_zip_override,
        )
        self.terminado.emit(bool(res.get("ok")), res)


def _limpiar_hilo(hilo):
    try:
        if hilo in _vivos:
            _vivos.remove(hilo)
    except ValueError:
        pass


def _mostrar_aviso(padre, version_nueva, novedades):
    global _ultima_disponible
    actual = version_local()
    _ultima_disponible = {
        "local": actual,
        "remota": version_nueva,
        "notas": list(novedades or []),
    }
    if padre is not None and hasattr(padre, "mostrar_aviso_actualizacion") and getattr(padre, "_web_ok", False):
        padre.mostrar_aviso_actualizacion(actual, version_nueva, list(novedades or []))
        return

    from aviso_actualizacion import VentanaAvisoActualizacion

    dlg = VentanaAvisoActualizacion(
        version_actual=actual,
        version_nueva=version_nueva,
        novedades=novedades,
        parent=padre,
    )
    _vivos.append(dlg)
    dlg.pospuesto.connect(posponer_en_sesion)
    dlg.actualizar_solicitado.connect(lambda *_: iniciar_instalacion(padre, dialogo_clasico=dlg))
    dlg.show()
    dlg.raise_()


def iniciar_instalacion(padre=None, url_zip_override=None, dialogo_clasico=None):
    """Ejecuta la actualización en un clic en segundo plano y reinicia al terminar."""
    global _instalando
    if actualizacion_remota_bloqueada():
        if padre is not None and hasattr(padre, "error_actualizacion") and getattr(padre, "_web_ok", False):
            padre.error_actualizacion(_MSG_BLOQUEO_REMOTO)
        if dialogo_clasico is not None:
            dialogo_clasico.finalizar_actualizacion(False, _MSG_BLOQUEO_REMOTO)
        return False
    if _instalando:
        return False
    _instalando = True

    def _on_prog(pct, texto, fase):
        if padre is not None and hasattr(padre, "progreso_actualizacion") and getattr(padre, "_web_ok", False):
            padre.progreso_actualizacion(pct, texto, fase)
        if dialogo_clasico is not None:
            dialogo_clasico.set_progreso(pct, texto)

    def _on_fin(ok, res):
        global _instalando
        _limpiar_hilo(inst)
        if not ok:
            _instalando = False
            msg = str((res or {}).get("error") or "No se pudo completar la actualización.")
            if padre is not None and hasattr(padre, "error_actualizacion") and getattr(padre, "_web_ok", False):
                padre.error_actualizacion(msg)
            if dialogo_clasico is not None:
                dialogo_clasico.finalizar_actualizacion(False, msg)
            return

        _on_prog(100, "Reiniciando...", "reiniciando")
        pendientes = list((res or {}).get("pendientes_win") or [])

        def _disparar_reinicio():
            if padre is not None and hasattr(padre, "reiniciar_aplicacion"):
                padre.reiniciar_aplicacion(pendientes)
            else:
                if hasattr(plataforma, "programar_reinicio_app"):
                    plataforma.programar_reinicio_app(pendientes_reemplazo=pendientes, pid_espera=os.getpid())
                app_qt = QtCore.QCoreApplication.instance()
                if app_qt is not None:
                    app_qt.quit()

        QtCore.QTimer.singleShot(350, _disparar_reinicio)

    _on_prog(5, "Descargando actualización...", "descargando")
    inst = Instalador(raiz=RAIZ, url_zip_override=url_zip_override, parent=padre)
    _vivos.append(inst)
    inst.progreso.connect(_on_prog)
    inst.terminado.connect(_on_fin)
    inst.start()
    return True


def verificar(padre=None):
    """Chequeo automático en segundo plano: respeta 'Más tarde' y evita ejecución simultánea."""
    if actualizacion_remota_bloqueada():
        return None
    if _pospuesta_sesion or _instalando or not _adquirir_busqueda():
        return None
    try:
        r = Revisor(parent=padre)
    except Exception:
        _liberar_busqueda()
        raise
    _vivos.append(r)
    liberado = {"v": False}

    def _fin_busqueda():
        if not liberado["v"]:
            liberado["v"] = True
            _liberar_busqueda()
        _limpiar_hilo(r)

    def _al_encontrar(ver, notas):
        _fin_busqueda()
        if _pospuesta_sesion or _instalando:
            return
        _mostrar_aviso(padre, ver, notas)

    r.hay_nueva.connect(_al_encontrar)
    r.sin_novedad.connect(_fin_busqueda)
    r.fallo.connect(lambda e: (_fin_busqueda(), print("[actualizacion] no pude revisar:", e, flush=True)))
    if hasattr(r, "finished"):
        r.finished.connect(_fin_busqueda)
    try:
        r.start()
    except Exception:
        _fin_busqueda()
        raise
    return r


def iniciar(padre=None):
    """Revisa 5 segundos después de abrir y luego cada 6 horas."""
    if actualizacion_remota_bloqueada():
        return
    QtCore.QTimer.singleShot(PRIMERA_REVISION_MS, lambda: verificar(padre))
    t = QtCore.QTimer(padre)
    t.timeout.connect(lambda: verificar(padre))
    t.start(INTERVALO_MS)
    _vivos.append(t)


def buscar_manual(padre=None, raiz=None):
    """Búsqueda disparada por el usuario desde la pestaña Actualización (sin solapar con automática)."""
    usa_html = padre is not None and getattr(padre, "_web_ok", False) and hasattr(padre, "_js")
    if actualizacion_remota_bloqueada(raiz):
        actual = version_local(raiz)
        if usa_html:
            padre._js("toast", _MSG_BLOQUEO_REMOTO, "accent")
            padre._js("updateInfo", {
                "local": actual,
                "titulo": f"GEMMA OS v{actual.lstrip('vV')}",
                "estado": "Deshabilitada",
                "remoto": "Bloqueado",
                "notas": [_MSG_BLOQUEO_REMOTO],
                "nueva": False,
                "boton": "Deshabilitada",
            })
        return None
    if _instalando:
        return None
    if not _adquirir_busqueda():
        if usa_html:
            padre._js("toast", "Ya hay una búsqueda de actualizaciones en curso…", "accent")
        return None
    if usa_html:
        padre._js("toast", "Buscando actualizaciones en GitHub…", "accent")

    def _aviso_clasico(texto, grave=False):
        from PySide6 import QtWidgets
        icono = QtWidgets.QMessageBox.Icon.Warning if grave else QtWidgets.QMessageBox.Icon.Information
        m = QtWidgets.QMessageBox(icono, "GEMMA OS · Actualizaciones", texto, parent=padre)
        _vivos.append(m)
        m.show()

    try:
        r = Revisor(parent=padre)
    except Exception:
        _liberar_busqueda()
        raise
    _vivos.append(r)
    liberado = {"v": False}

    def _fin_busqueda():
        if not liberado["v"]:
            liberado["v"] = True
            _liberar_busqueda()
        _limpiar_hilo(r)

    def _si_nueva(ver, notas):
        _fin_busqueda()
        _mostrar_aviso(padre, ver, notas)

    def _sin_novedad():
        _fin_busqueda()
        actual = version_local()
        if usa_html:
            py_ver = "%d.%d.%d" % os.sys.version_info[:3] if hasattr(os, "sys") else ""
            padre._js("updateInfo", {
                "local": actual,
                "titulo": f"GEMMA OS v{actual.lstrip('vV')} al día",
                "estado": "Sistema al día",
                "remoto": f"v{actual.lstrip('vV')}",
                "notas": ["Tu instalación ya cuenta con la última versión publicada en GitHub."],
                "nueva": False,
                "boton": "Buscar actualización",
            })
            padre._js("toast", f"Ya tienes la última versión (v{actual.lstrip('vV')}).", "active")
        else:
            _aviso_clasico("Ya tienes la última versión (%s)." % actual)

    def _fallo(err):
        _fin_busqueda()
        msg = f"No pude consultar GitHub: {err}"
        if usa_html:
            padre._js("toast", msg, "accent")
            if hasattr(padre, "error_actualizacion"):
                padre._js("updateInfo", {
                    "local": version_local(),
                    "titulo": f"GEMMA OS v{version_local().lstrip('vV')}",
                    "estado": "Error de conexión",
                    "remoto": "No disponible",
                    "notas": [msg],
                    "nueva": False,
                    "boton": "Reintentar búsqueda",
                })
        else:
            _aviso_clasico("No pude consultar GitHub:\n%s" % err, True)

    r.hay_nueva.connect(_si_nueva)
    r.sin_novedad.connect(_sin_novedad)
    r.fallo.connect(_fallo)
    if hasattr(r, "finished"):
        r.finished.connect(_fin_busqueda)
    try:
        r.start()
    except Exception:
        _fin_busqueda()
        raise
    return r
