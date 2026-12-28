import glob
import os
import shutil
import subprocess as _subprocess
import sys


def _rutas_tesseract_windows(env=None):
    """Devuelve las rutas estándar de instalación de Tesseract-OCR en Windows."""
    env_map = os.environ if env is None else env
    candidatos = []
    pf = env_map.get("ProgramFiles") or r"C:\Program Files"
    pfx86 = env_map.get("ProgramFiles(x86)") or r"C:\Program Files (x86)"
    local = env_map.get("LOCALAPPDATA") or ""
    for base in (
        os.path.join(pf, "Tesseract-OCR", "tesseract.exe"),
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        os.path.join(pfx86, "Tesseract-OCR", "tesseract.exe"),
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        os.path.join(local, "Programs", "Tesseract-OCR", "tesseract.exe") if local else "",
    ):
        if base and base not in candidatos:
            candidatos.append(base)
    return candidatos


def _rutas_tessdata_windows(env=None):
    """Devuelve carpetas tessdata estándar / de usuario en Windows."""
    env_map = os.environ if env is None else env
    local = env_map.get("LOCALAPPDATA") or ""
    candidatos = []
    if local:
        for rel in (
            os.path.join(local, "Tesseract-OCR", "tessdata"),
            os.path.join(local, "Programs", "Tesseract-OCR", "tessdata"),
        ):
            if rel not in candidatos:
                candidatos.append(rel)
    return candidatos


def _rutas_tesseract_darwin():
    """Rutas estándar de instalación de Tesseract (Homebrew) en macOS."""
    return [
        "/opt/homebrew/bin/tesseract",
        "/usr/local/bin/tesseract",
    ]


def _rutas_tessdata_darwin():
    """Carpetas tessdata estándar de Homebrew en macOS."""
    return [
        "/opt/homebrew/share/tessdata",
        "/usr/local/share/tessdata",
    ]


def kwargs_subproceso_oculto(plataforma=None):
    """Kwargs para ocultar la ventana de consola en Windows (CREATE_NO_WINDOW)."""
    plat = sys.platform if plataforma is None else str(plataforma)
    if plat.startswith("win"):
        return {"creationflags": getattr(_subprocess, "CREATE_NO_WINDOW", 0x08000000)}
    return {}


def resolver_tesseract(plataforma=None, env=None, which_fn=None, es_archivo_fn=None):
    """Resuelve la ruta al ejecutable de Tesseract en PATH, TESSERACT_CMD o rutas estándar Windows/macOS."""
    plat = sys.platform if plataforma is None else str(plataforma)
    env_map = os.environ if env is None else env
    buscar = shutil.which if which_fn is None else which_fn
    existe = os.path.isfile if es_archivo_fn is None else es_archivo_fn

    cmd_env = (env_map.get("TESSERACT_CMD") or "").strip()
    if cmd_env:
        if existe(cmd_env):
            return cmd_env
        encontrado = buscar(cmd_env) if env is None else shutil.which(cmd_env, path=env_map.get("PATH"))
        if encontrado:
            return encontrado

    if env is None or which_fn is not None:
        encontrado = buscar("tesseract")
    else:
        encontrado = shutil.which("tesseract", path=env_map.get("PATH"))
    if encontrado:
        return encontrado

    if plat.startswith("win"):
        for ruta in _rutas_tesseract_windows(env_map):
            if existe(ruta):
                return ruta
    elif plat == "darwin":
        for ruta in _rutas_tesseract_darwin():
            if existe(ruta):
                return ruta
    return None


def _contiene_traineddata(carpeta, es_archivo_fn=None):
    existe = os.path.isfile if es_archivo_fn is None else es_archivo_fn
    if existe(os.path.join(carpeta, "spa.traineddata")):
        return True, True
    try:
        tiene_alguno = any(fn.endswith(".traineddata") for fn in os.listdir(carpeta))
    except OSError:
        tiene_alguno = False
    return False, tiene_alguno


def resolver_tessdata(bin_tesseract=None, plataforma=None, env=None, es_dir_fn=None, es_archivo_fn=None):
    """Detecta el directorio tessdata disponible y si contiene idioma español ('spa')."""
    plat = sys.platform if plataforma is None else str(plataforma)
    env_map = os.environ if env is None else env
    es_dir = os.path.isdir if es_dir_fn is None else es_dir_fn
    existe = os.path.isfile if es_archivo_fn is None else es_archivo_fn

    candidatos = []
    prefijo_env = (env_map.get("TESSDATA_PREFIX") or "").strip()
    if prefijo_env:
        candidatos.append(prefijo_env)
    if plat == "darwin":
        candidatos.extend(_rutas_tessdata_darwin())
    if bin_tesseract:
        candidatos.append(os.path.join(os.path.dirname(bin_tesseract), "tessdata"))
    if plat.startswith("win"):
        candidatos.extend(_rutas_tessdata_windows(env_map))

    vistos = set()
    primero_con_datos = None
    primero_existente = None
    for cand in candidatos:
        if not cand or cand in vistos:
            continue
        vistos.add(cand)
        if not es_dir(cand):
            continue
        if primero_existente is None:
            primero_existente = cand
        tiene_spa, tiene_alguno = _contiene_traineddata(cand, es_archivo_fn=existe)
        if tiene_spa:
            return {"dir": cand, "tiene_spa": True}
        if tiene_alguno and primero_con_datos is None:
            primero_con_datos = cand
    if primero_con_datos:
        return {"dir": primero_con_datos, "tiene_spa": False}
    if primero_existente:
        return {"dir": primero_existente, "tiene_spa": False}
    return None


def entorno_tesseract(bin_tesseract=None, plataforma=None, env=None):
    """Devuelve un dict env con TESSDATA_PREFIX si hace falta apuntar a un tessdata alternativo."""
    info = resolver_tessdata(bin_tesseract=bin_tesseract, plataforma=plataforma, env=env)
    if not info or not info.get("dir"):
        return None
    env_map = os.environ if env is None else env
    actual = (env_map.get("TESSDATA_PREFIX") or "").strip()
    if actual and os.path.normcase(actual) == os.path.normcase(info["dir"]):
        return None
    if bin_tesseract:
        tessdata_hermano = os.path.join(os.path.dirname(bin_tesseract), "tessdata")
        if not actual and os.path.normcase(info["dir"]) == os.path.normcase(tessdata_hermano):
            return None
    nuevo_env = dict(env_map)
    nuevo_env["TESSDATA_PREFIX"] = info["dir"]
    return nuevo_env


def _ampliar_path():
    """Agrega al PATH las carpetas donde suelen quedar las CLIs instaladas."""
    home = os.path.expanduser("~")
    if sys.platform.startswith("win"):
        extras = [
            os.path.join(os.environ.get("APPDATA", ""), "npm"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Links"),
            os.path.join(home, ".local", "bin"),
        ] + [os.path.dirname(r) for r in _rutas_tesseract_windows()]
    else:
        extras = [
            "/opt/homebrew/bin",
            "/usr/local/bin",
            os.path.join(home, ".local", "bin"),
            os.path.join(home, ".npm-global", "bin"),
        ] + sorted(glob.glob(os.path.join(home, ".nvm", "versions", "node", "*", "bin")))
    actual = os.environ.get("PATH", "")
    partes = [p for p in actual.split(os.pathsep) if p]
    nuevos = [d for d in extras if d and os.path.isdir(d) and d not in partes]
    if nuevos:
        os.environ["PATH"] = os.pathsep.join(partes + nuevos)


_ampliar_path()


def _process_kwargs(kwargs, os_name=None):
    options = dict(kwargs)
    if (os.name if os_name is None else os_name) == "nt":
        options.pop("start_new_session", None)
        options.setdefault(
            "creationflags",
            getattr(_subprocess, "CREATE_NO_WINDOW", 0),
        )
        # Sin consola, el hijo heredaría una tubería desconectada y Windows
        # responde [WinError 233] al intentar usar stdin.
        if "stdin" not in options and "input" not in options:
            options["stdin"] = getattr(_subprocess, "DEVNULL", None)
        # Salida en UTF-8: sin esto Windows decodifica con cp1252 (tildes rotas: Ã³).
        if options.get("text") or options.get("universal_newlines") or "encoding" in options or "errors" in options:
            options.setdefault("encoding", "utf-8")
            options.setdefault("errors", "replace")
        env = dict(options.get("env") or os.environ)
        env.setdefault("PYTHONUTF8", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        options["env"] = env
    return options


def _pipe_roto(error):
    return isinstance(error, OSError) and (
        getattr(error, "winerror", None) == 233 or getattr(error, "errno", None) == 233
    )


def _con_reintento(funcion, popenargs, kwargs):
    try:
        return funcion(*popenargs, **kwargs)
    except OSError as error:
        if not _pipe_roto(error) or "input" in kwargs:
            raise
        reintento = dict(kwargs)
        reintento.setdefault("stdin", getattr(_subprocess, "DEVNULL", None))
        return funcion(*popenargs, **reintento)


def run(*popenargs, **kwargs):
    options = _process_kwargs(kwargs)
    return _con_reintento(_subprocess.run, popenargs, options)


def Popen(*popenargs, **kwargs):
    return _subprocess.Popen(*popenargs, **_process_kwargs(kwargs))


def check_output(*popenargs, **kwargs):
    options = _process_kwargs(kwargs)
    return _con_reintento(_subprocess.check_output, popenargs, options)


def check_call(*popenargs, **kwargs):
    options = _process_kwargs(kwargs)
    return _con_reintento(_subprocess.check_call, popenargs, options)


def call(*popenargs, **kwargs):
    options = _process_kwargs(kwargs)
    return _con_reintento(_subprocess.call, popenargs, options)


def __getattr__(name):
    return getattr(_subprocess, name)
