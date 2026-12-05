import os
import subprocess as _subprocess

import glob
import sys


def _ampliar_path():
    """Agrega al PATH las carpetas donde suelen quedar las CLIs instaladas."""
    home = os.path.expanduser("~")
    if sys.platform.startswith("win"):
        extras = [
            os.path.join(os.environ.get("APPDATA", ""), "npm"),
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Links"),
            os.path.join(home, ".local", "bin"),
        ]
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
