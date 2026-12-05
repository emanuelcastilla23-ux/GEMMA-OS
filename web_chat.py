import hmac
import json
import os
import re
import secrets
import subprocess_compat as subprocess
import sys
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Página de chat privada para usar el avatar desde el iPhone (por Tailscale).
# - Escucha SOLO en la IP de Tailscale (o la de WEB_IP); nunca en 0.0.0.0.
# - Exige una clave larga (web_clave.txt, permisos solo para tu usuario).
# - Usa el mismo motor, especialidad y memoria del avatar, pero no escribe en memoria.json.

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
RUTA_CLAVE = os.path.join(BASE, "web_clave.txt")
PUERTO = int(os.environ.get("WEB_PUERTO", "8787"))
MAX_TEXTO = 4000
MAX_CUERPO = 20000
TURNOS_MEMORIA = 6

AVISO_CANAL = (
    "[CANAL: el usuario te escribe desde su iPhone por una página web privada. "
    "Este canal es solo de consulta: no ejecutes comandos, no modifiques ni crees archivos, "
    "no guardes memoria, no abras programas ni controles el navegador. Si pide una acción, "
    "explícale que debe hacerla desde el PC.]\n"
)

PAGINA = r"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="Asistente">
<title>Asistente</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  html, body { height: 100%; margin: 0; }
  body { background: #14141c; color: #eceef5; font: 16px -apple-system, system-ui, sans-serif;
         display: flex; flex-direction: column;
         padding-top: env(safe-area-inset-top, 0px); padding-bottom: env(safe-area-inset-bottom, 0px); }
  header { display: flex; justify-content: space-between; align-items: center; padding: 10px 14px;
           border-bottom: 1px solid #2a2a38; font-weight: 600; }
  header button { background: #2a2a38; color: #eceef5; border: 0; border-radius: 12px; padding: 6px 12px; font-size: 13px; }
  #chat { flex: 1; overflow-y: auto; padding: 12px 14px; display: flex; flex-direction: column; gap: 10px; }
  .m { max-width: 86%; padding: 10px 13px; border-radius: 16px; white-space: pre-wrap; word-wrap: break-word; line-height: 1.35; }
  .yo { align-self: flex-end; background: #3a5bd9; border-bottom-right-radius: 4px; }
  .ia { align-self: flex-start; background: #262634; border-bottom-left-radius: 4px; }
  .sis { align-self: center; color: #9a9ab0; font-size: 13px; }
  form { display: flex; gap: 8px; padding: 10px 12px; border-top: 1px solid #2a2a38; }
  textarea { flex: 1; resize: none; background: #1d1d28; color: #eceef5; border: 1px solid #2f2f40;
             border-radius: 14px; padding: 10px 12px; font: inherit; max-height: 120px; }
  #enviar { background: #3a5bd9; color: #fff; border: 0; border-radius: 14px; padding: 0 16px; font-size: 16px; }
  #enviar:disabled { opacity: .5; }
</style>
</head>
<body>
<header><span>Asistente</span><button id="nuevo" type="button">Nueva</button></header>
<div id="chat"></div>
<form id="f">
  <textarea id="t" rows="1" placeholder="Escribe un mensaje..."></textarea>
  <button id="enviar" type="submit">Enviar</button>
</form>
<script>
(function () {
  var chat = document.getElementById("chat");
  var caja = document.getElementById("t");
  var boton = document.getElementById("enviar");
  var clave = "";
  try {
    var h = location.hash || "";
    var m = h.match(/clave=([A-Za-z0-9_-]+)/);
    if (m) {
      localStorage.setItem("clave_avatar", m[1]);
      history.replaceState(null, "", location.pathname);
    }
    clave = localStorage.getItem("clave_avatar") || "";
  } catch (e) {}

  function burbuja(texto, clase) {
    var d = document.createElement("div");
    d.className = "m " + clase;
    d.textContent = texto;
    chat.appendChild(d);
    chat.scrollTop = chat.scrollHeight;
    return d;
  }

  function pedirClave() {
    var c = window.prompt("Clave de acceso:");
    if (c) {
      clave = c.trim();
      try { localStorage.setItem("clave_avatar", clave); } catch (e) {}
    }
  }

  async function llamar(ruta, cuerpo) {
    var r = await fetch(ruta, {
      method: "POST",
      headers: { "Authorization": "Bearer " + clave, "Content-Type": "application/json" },
      body: JSON.stringify(cuerpo || {})
    });
    if (r.status === 401) {
      try { localStorage.removeItem("clave_avatar"); } catch (e) {}
      clave = "";
      throw new Error("Clave incorrecta. Vuelve a intentarlo.");
    }
    if (r.status === 429) { throw new Error("Demasiados intentos. Espera un minuto."); }
    var d = await r.json();
    if (!r.ok) { throw new Error(d.error || ("Error " + r.status)); }
    return d;
  }

  async function enviar(texto) {
    if (!clave) { pedirClave(); }
    if (!clave) { return; }
    burbuja(texto, "yo");
    var espera = burbuja("Pensando...", "sis");
    boton.disabled = true;
    try {
      var d = await llamar("/chat", { texto: texto });
      espera.remove();
      burbuja(d.respuesta, "ia");
    } catch (e) {
      espera.remove();
      burbuja(String(e.message || e), "sis");
    }
    boton.disabled = false;
  }

  document.getElementById("f").addEventListener("submit", function (ev) {
    ev.preventDefault();
    var t = caja.value.trim();
    if (!t) { return; }
    caja.value = "";
    caja.style.height = "auto";
    enviar(t);
  });
  caja.addEventListener("input", function () {
    caja.style.height = "auto";
    caja.style.height = Math.min(caja.scrollHeight, 120) + "px";
  });
  document.getElementById("nuevo").addEventListener("click", async function () {
    if (!clave) { pedirClave(); }
    try { await llamar("/nuevo"); chat.innerHTML = ""; burbuja("Conversación nueva.", "sis"); }
    catch (e) { burbuja(String(e.message || e), "sis"); }
  });
  burbuja(clave ? "Listo. Escribe tu mensaje." : "Escribe un mensaje y te pediré la clave.", "sis");
})();
</script>
</body>
</html>
"""

M = {}
_lock = threading.Lock()
_historial = []
_fallos = {}


def importar(nombre, obligatorio=False):
    try:
        M[nombre] = __import__(nombre)
    except Exception as e:
        M[nombre] = None
        print("[web] no pude importar %s: %s" % (nombre, e), file=sys.stderr, flush=True)
        if obligatorio:
            sys.exit(1)


def cargar_clave():
    if os.path.exists(RUTA_CLAVE):
        try:
            clave = open(RUTA_CLAVE, encoding="utf-8").read().strip()
        except OSError:
            clave = ""
        if len(clave) >= 32:
            os.chmod(RUTA_CLAVE, 0o600)
            return clave
    clave = secrets.token_urlsafe(32)
    fd = os.open(RUTA_CLAVE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(clave + "\n")
    return clave


def ip_de_escucha():
    ip = os.environ.get("WEB_IP", "").strip()
    if not ip:
        try:
            r = subprocess.run(["tailscale", "ip", "-4"], capture_output=True, text=True, timeout=5)
            salida = (r.stdout or "").strip().splitlines()
            ip = salida[0].strip() if salida else ""
        except Exception:
            ip = ""
    return ip


def historial_texto():
    if not _historial:
        return ""
    lineas = ["[CONVERSACIÓN RECIENTE EN ESTE CHAT WEB]"]
    for rol, t in _historial[-TURNOS_MEMORIA * 2:]:
        lineas.append(("Usuario: " if rol == "user" else "Asistente: ") + t[:1500])
    lineas.append("[FIN DE LA CONVERSACIÓN RECIENTE]")
    return "\n".join(lineas) + "\n"


def _pieza(modulo, funcion, *args):
    mod = M.get(modulo)
    if mod is None:
        return ""
    try:
        return getattr(mod, funcion)(*args) or ""
    except Exception as e:
        print("[web] %s.%s falló: %s" % (modulo, funcion, e), file=sys.stderr, flush=True)
        return ""


def contexto(texto):
    return (_pieza("especialidad", "prefijo", texto, False)
            + _pieza("memoria", "como_texto")
            + _pieza("memoria_agente", "como_texto", texto)
            + _pieza("ajedrez", "contexto", texto)
            + _pieza("auditor_memorial", "contexto_auditoria", texto)
            + _pieza("documentos", "instruccion", texto))



def _normalizar(texto):
    sin_acentos = "".join(
        c for c in unicodedata.normalize("NFD", (texto or "").lower())
        if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"\s+", " ", sin_acentos).strip()


def _es_orden_local(texto):
    t = _normalizar(texto)
    inicio = t.lstrip("¿¡ ")
    if re.match(
        r"^(?:que|como|por que|para que|cuales|cuando|explicame|explica|"
        r"cuentame|dime como)\b",
        inicio,
    ):
        return False

    verbos = (
        r"redact\w*|elabor\w*|gener\w*|haz\w*|hacer|cre\w*|prepar\w*|escrib\w*|"
        r"formul\w*|actualiz\w*|registr\w*|agreg\w*|anad\w*|elimin\w*|borr\w*|"
        r"cancel\w*|activ\w*|desactiv\w*|abr\w*|descarg\w*|export\w*|inici\w*|"
        r"pon\w*|program\w*|recuerdame|avisame|limpi\w*|liber\w*|ejecut\w*|"
        r"mezcl\w*|narr\w*|verific\w*|consult\w*|revis\w*|muestr\w*"
    )
    solicitud = re.match(
        rf"^(?:(?:por favor|quiero que|necesito que|puedes|podrias|quisiera que)\s+)*"
        rf"(?:me\s+)?(?:{verbos})\b",
        inicio,
    )
    if not solicitud and re.search(
        r"\b(?:que es|que significa|como funciona|explicame|explica|cuentame|"
        r"cuales son|por que|para que sirve)\b",
        t,
    ):
        return False
    if solicitud:
        return True

    if any(inicio.startswith(prefijo) for prefijo in (
        "acta de conciliacion", "constancia de inasistencia",
        "constancia de no acuerdo", "constancia de asunto no conciliable",
        "guion de audiencia", "hoja de ruta", "informe de gestion",
        "reporte de gestion", "bitacora",
        "copiloto de audiencia", "modo copiloto", "modo debate",
        "modo estudio", "acompaname", "mira mi pantalla",
    )):
        return True

    return bool(
        re.search(r"\b(?:alarma|temporizador|recordatorio|pomodoro)\b", t)
        and re.search(r"\b(?:en\s+\d+|manana|hoy|a\s+las)\b", t)
    )


def responder(texto):
    texto = (texto or "").strip()
    if not texto:
        return "No recibí texto en la respuesta."
    if len(texto) > MAX_TEXTO:
        return "El mensaje supera el límite de 4000 caracteres; acórtalo y vuelve a enviarlo."
    with _lock:
        if _es_orden_local(texto):
            return (
                "Desde el chat web puedo responder consultas, pero no ejecutar acciones "
                "en el equipo, crear o modificar archivos ni abrir aplicaciones. "
                "Para eso usa el avatar en el PC."
            )

        previo = contexto(texto) + AVISO_CANAL + historial_texto()
        r = M["motor"].ejecutar(texto, [], previo, solo_lectura=True)
        lineas = [l for l in (r.stdout or "").splitlines() if l.strip() and not l.startswith(">")]
        salida = "\n".join(lineas).replace("*", "").strip()
        final = salida or (getattr(r, "stderr", "") or "").strip()[-300:] or "No recibí texto en la respuesta."
        if salida:
            _historial.append(("user", texto))
            _historial.append(("assistant", salida))
            del _historial[:-TURNOS_MEMORIA * 2]
        return final


def bloqueado(ip):
    ahora = time.time()
    intentos = [t for t in _fallos.get(ip, []) if ahora - t < 60]
    _fallos[ip] = intentos
    return len(intentos) >= 8


class Manejador(BaseHTTPRequestHandler):
    server_version = "AvatarWeb"

    def log_message(self, *args):
        pass  # no se registra el contenido de las conversaciones

    def _enviar(self, codigo, tipo, cuerpo):
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(cuerpo)

    def _json(self, codigo, obj):
        self._enviar(codigo, "application/json; charset=utf-8", json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _autorizado(self):
        ip = self.client_address[0]
        if bloqueado(ip):
            self._json(429, {"error": "Demasiados intentos"})
            return False
        enc = self.headers.get("Authorization", "")
        ok = enc.startswith("Bearer ") and hmac.compare_digest(enc[7:].strip().encode("utf-8"), CLAVE.encode("utf-8"))
        if not ok:
            _fallos.setdefault(ip, []).append(time.time())
            self._json(401, {"error": "Clave incorrecta"})
        return ok

    def do_GET(self):
        ruta = self.path.split("?")[0]
        if ruta == "/":
            self._enviar(200, "text/html; charset=utf-8", PAGINA.encode("utf-8"))
        elif ruta == "/salud":
            self._json(200, {"ok": True})
        else:
            self._json(404, {"error": "No encontrado"})

    def do_POST(self):
        ruta = self.path.split("?")[0]
        if ruta not in ("/chat", "/nuevo"):
            return self._json(404, {"error": "No encontrado"})
        if not self._autorizado():
            return
        try:
            largo = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            return self._json(400, {"error": "Longitud de petición no válida"})
        if largo < 0:
            return self._json(400, {"error": "Longitud de petición no válida"})
        if largo > MAX_CUERPO:
            self.close_connection = True
            return self._json(413, {"error": "Mensaje demasiado largo"})
        try:
            cuerpo = self.rfile.read(largo)
            if len(cuerpo) != largo:
                self.close_connection = True
                return self._json(400, {"error": "Petición incompleta"})
            datos = json.loads(cuerpo or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError, TypeError):
            return self._json(400, {"error": "Petición no válida"})
        if not isinstance(datos, dict):
            return self._json(400, {"error": "El cuerpo debe ser un objeto JSON"})
        if ruta == "/nuevo":
            with _lock:
                _historial.clear()
            return self._json(200, {"ok": True})
        valor_texto = datos.get("texto", "")
        if not isinstance(valor_texto, str):
            return self._json(400, {"error": "El campo texto debe ser una cadena"})
        texto = valor_texto.strip()
        if not texto:
            return self._json(400, {"error": "Mensaje vacío"})
        if len(texto) > MAX_TEXTO:
            return self._json(413, {"error": "Mensaje demasiado largo"})
        print("[web] mensaje de %s (%d caracteres)" % (self.client_address[0], len(texto)), file=sys.stderr, flush=True)
        try:
            self._json(200, {"respuesta": responder(texto)})
        except Exception as e:
            print("[web] error: %s" % e, file=sys.stderr, flush=True)
            self._json(500, {"error": "No pude obtener respuesta del motor"})


def main():
    global CLAVE
    os.environ["AGENTMEMORY_NO_AUTOSTART"] = "1"
    for nombre in (
        "especialidad", "memoria", "memoria_agente", "ajedrez",
        "auditor_memorial", "documentos",
    ):
        importar(nombre)
    importar("motor", obligatorio=True)

    if "--probar" in sys.argv:
        i = sys.argv.index("--probar")
        texto = sys.argv[i + 1] if i + 1 < len(sys.argv) else "Responde solo: ok"
        print(responder(texto))
        return

    CLAVE = cargar_clave()
    ip = ip_de_escucha()
    if ip in ("", "0.0.0.0", "::", "::0"):
        print("No puedo arrancar: no encuentro la IP de Tailscale (o es 0.0.0.0, que no permito).")
        print("Comprueba 'tailscale ip -4' o define WEB_IP con la IP privada.")
        sys.exit(1)

    servidor = ThreadingHTTPServer((ip, PUERTO), Manejador)
    print("Servidor listo en http://%s:%d  (solo accesible por la red privada)" % (ip, PUERTO), flush=True)
    print("Clave en: " + RUTA_CLAVE, flush=True)
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor detenido.")


CLAVE = ""
if __name__ == "__main__":
    main()
