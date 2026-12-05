import json
import os
import shutil
import subprocess_compat as subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

# agentmemory escucha por defecto en el puerto 3111 y todas sus rutas empiezan por /agentmemory
URL = os.environ.get("AGENTMEMORY_URL", "http://localhost:3111").rstrip("/")
BASE = URL + "/agentmemory"


def _leer_secreto():
    # Orden: variable de entorno, archivo ~/.agentmemory/secret (lo genera agentmemory) y ~/.agentmemory/.env
    s = os.environ.get("AGENTMEMORY_SECRET", "").strip()
    if s:
        return s
    carpeta = os.path.join(os.path.expanduser("~"), ".agentmemory")
    try:
        with open(os.path.join(carpeta, "secret"), encoding="utf-8") as f:
            s = f.read().strip()
        if s:
            return s
    except OSError:
        pass
    ruta = os.path.join(carpeta, ".env")
    try:
        with open(ruta, encoding="utf-8") as f:
            for linea in f:
                linea = linea.strip()
                if linea.startswith("AGENTMEMORY_SECRET="):
                    return linea.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def _llamar(metodo, ruta, cuerpo=None, timeout=8):
    datos = json.dumps(cuerpo).encode("utf-8") if cuerpo is not None else None
    req = urllib.request.Request(BASE + ruta, data=datos, method=metodo)
    req.add_header("Content-Type", "application/json")
    secreto = _leer_secreto()
    if secreto:
        req.add_header("Authorization", "Bearer " + secreto)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        texto = r.read().decode("utf-8", "replace")
    return json.loads(texto) if texto.strip() else {}


def disponible():
    # True si el servidor de agentmemory responde
    try:
        _llamar("GET", "/livez", timeout=2)
        return True
    except Exception:
        return False


def guardar_memoria(texto, conceptos=None):
    # Guarda un recuerdo de largo plazo. Devuelve (ok, mensaje).
    try:
        _llamar("POST", "/remember", {"content": texto, "concepts": conceptos or []})
        return True, "Memoria guardada."
    except urllib.error.HTTPError as e:
        return False, "agentmemory respondió con el código %s" % e.code
    except Exception as e:
        return False, "No pude conectar con agentmemory: %s" % e


def _contenido_completo(obs_id):
    # La búsqueda compacta solo trae el título; esto pide el texto completo del recuerdo.
    try:
        d = _llamar("GET", "/memories/" + urllib.parse.quote(str(obs_id), safe=""), timeout=4)
    except Exception:
        return ""
    if isinstance(d, dict):
        m = d.get("memory") if isinstance(d.get("memory"), dict) else d
        return str(m.get("content") or "").strip()
    return ""


def consultar_memoria(consulta, limite=5):
    # Busca recuerdos relacionados. Devuelve una lista de textos (vacía si no hay o si falla).
    try:
        datos = _llamar("POST", "/smart-search", {"query": consulta, "limit": limite})
    except Exception:
        return []
    if isinstance(datos, dict):
        items = datos.get("results") or datos.get("memories") or datos.get("data") or []
    else:
        items = datos
    salida = []
    for it in (items if isinstance(items, list) else []):
        if isinstance(it, dict):
            t = it.get("content") or it.get("text") or it.get("summary")
            if not t:
                identificador = it.get("obsId") or it.get("id")
                if identificador:
                    t = _contenido_completo(identificador)
            if not t:
                t = it.get("title")
        else:
            t = it
        if t:
            salida.append(str(t).strip())
    return salida


def como_texto(consulta, limite=5):
    # Texto listo para anteponer a un mensaje. Vacío si no hay recuerdos relevantes.
    recuerdos = consultar_memoria(consulta, limite)
    if not recuerdos:
        print("[avatar] memoria: sin recuerdos relevantes (o el servidor no responde)", file=sys.stderr, flush=True)
        return ""
    print("[avatar] memoria: %d recuerdo(s) añadidos al mensaje" % len(recuerdos), file=sys.stderr, flush=True)
    return ("[MEMORIA PREVIA relevante, guardada en agentmemory]\n"
            + "\n".join("- " + r for r in recuerdos)
            + "\n[FIN DE LA MEMORIA PREVIA]\n")


# ---- Arranque automático del servidor ----
# Cuando el avatar importa este módulo, si agentmemory no responde se arranca solo en segundo
# plano. No bloquea el avatar: mientras el servidor no esté listo, el avatar funciona sin memoria.

def _ruta_agentmemory():
    r = shutil.which("agentmemory")
    if r:
        return r
    local = os.path.join(os.path.expanduser("~"), ".local", "bin", "agentmemory")
    return local if os.path.exists(local) else None


def asegurar_servidor(esperar=90):
    # Devuelve True si agentmemory responde (ya estaba activo o se logró arrancar).
    if disponible():
        return True
    ruta = _ruta_agentmemory()
    comando = [ruta] if ruta else ["npx", "-y", "@agentmemory/agentmemory@latest"]
    print("[avatar] memoria: arrancando agentmemory...", file=sys.stderr, flush=True)
    try:
        proceso = subprocess.Popen(comando, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception as e:
        print("[avatar] memoria: no pude arrancar agentmemory: %s" % e, file=sys.stderr, flush=True)
        return False
    limite = time.time() + esperar
    while time.time() < limite:
        if disponible():
            proceso.poll()
            print("[avatar] memoria: agentmemory listo", file=sys.stderr, flush=True)
            return True
        time.sleep(2)
    print("[avatar] memoria: agentmemory no respondió a tiempo", file=sys.stderr, flush=True)
    return False


def iniciar_en_segundo_plano():
    threading.Thread(target=asegurar_servidor, daemon=True).start()


if not os.environ.get("AGENTMEMORY_NO_AUTOSTART"):
    iniciar_en_segundo_plano()
