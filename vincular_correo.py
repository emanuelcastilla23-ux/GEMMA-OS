"""Vinculación local OAuth2 de Gmail y Outlook."""

from __future__ import annotations

import base64
import errno
import hashlib
import hmac
import html
import http.server
import json
import os
import re
import secrets
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from typing import Any

import correo_credenciales

HOST = "127.0.0.1"
PORT = 8765
URL_LOCAL = f"http://{HOST}:{PORT}/"
REDIRECT_URI = f"http://{HOST}:{PORT}/callback"
URL_AUTORIZACION_GMAIL = "https://accounts.google.com/o/oauth2/v2/auth"
URL_TOKEN_GMAIL = "https://oauth2.googleapis.com/token"
URL_PERFIL_GMAIL = "https://openidconnect.googleapis.com/v1/userinfo"
URL_AUTORIZACION_OUTLOOK = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize"
URL_PERFIL_OUTLOOK = "https://graph.microsoft.com/oidc/userinfo"
SCOPE_GMAIL = "openid email https://www.googleapis.com/auth/gmail.compose"
SCOPE_OUTLOOK = (
    "openid profile email offline_access "
    "https://graph.microsoft.com/Mail.ReadWrite https://graph.microsoft.com/Mail.Send"
)
_GUID_TENANT = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


class ErrorOAuth(Exception):
    """Error de vinculación sin datos sensibles."""


class PuertoOcupadoError(ErrorOAuth):
    """El puerto local de callback ya está en uso."""


def _tenant(configuracion: dict[str, Any]) -> str:
    tenant = str(configuracion.get("tenant") or configuracion.get("tenant_id") or "common").strip()
    if tenant != "common" and not _GUID_TENANT.fullmatch(tenant):
        raise ErrorOAuth("El tenant de Outlook es inválido; usa common o un GUID.")
    return tenant


def _validar_configuracion(proveedor: str, configuracion: dict[str, Any]) -> None:
    if proveedor not in correo_credenciales.PROVEEDORES:
        raise ErrorOAuth("Proveedor no compatible.")
    for campo in (
        "client_id", "client_secret", "client_type", "tenant", "tenant_id", "apps_script_url", "apps_script_token"
    ):
        if isinstance(configuracion.get(campo), str):
            configuracion[campo] = configuracion[campo].strip()
    if not configuracion.get("client_id"):
        raise ErrorOAuth("Falta el client_id de la aplicación.")
    if proveedor == "gmail":
        if not str(configuracion["client_id"]).endswith(".apps.googleusercontent.com"):
            raise ErrorOAuth("El client_id de Gmail debe terminar en .apps.googleusercontent.com.")
        if not configuracion.get("client_secret"):
            raise ErrorOAuth("Falta el client_secret de Gmail.")
        if not str(configuracion["client_secret"]).startswith("GOCSPX-"):
            raise ErrorOAuth("El client_secret de Gmail debe empezar por GOCSPX-.")
        if configuracion.get("client_type") not in ("desktop", "web"):
            raise ErrorOAuth("Selecciona cliente Gmail de escritorio o web.")
        url_script = bool(configuracion.get("apps_script_url"))
        token_script = bool(configuracion.get("apps_script_token"))
        if url_script != token_script:
            raise ErrorOAuth("Completa la URL y el token de Apps Script, o deja ambos vacíos.")
        if url_script:
            url = urllib.parse.urlsplit(str(configuracion["apps_script_url"]))
            if url.scheme != "https" or not url.hostname or url.username or url.password:
                raise ErrorOAuth("La URL de Apps Script debe usar HTTPS y no incluir credenciales.")
    else:
        configuracion["tenant"] = _tenant(configuracion)


def _code_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def crear_url_autorizacion(
    proveedor: str,
    configuracion: dict[str, Any],
    state: str,
    code_verifier: str | None = None,
) -> str:
    _validar_configuracion(proveedor, configuracion)
    if not state:
        raise ErrorOAuth("Falta el estado de autorización.")
    if proveedor == "gmail":
        endpoint = URL_AUTORIZACION_GMAIL
        parametros = {
            "client_id": str(configuracion["client_id"]),
            "redirect_uri": REDIRECT_URI,
            "response_type": "code",
            "scope": SCOPE_GMAIL,
            "state": state,
            "access_type": "offline",
            "prompt": "consent",
        }
    else:
        if not code_verifier:
            raise ErrorOAuth("Falta el verificador PKCE de Outlook.")
        endpoint = URL_AUTORIZACION_OUTLOOK.format(tenant=_tenant(configuracion))
        parametros = {
            "client_id": str(configuracion["client_id"]),
            "redirect_uri": REDIRECT_URI,
            "response_type": "code",
            "response_mode": "query",
            "scope": SCOPE_OUTLOOK,
            "state": state,
            "code_challenge": _code_challenge(code_verifier),
            "code_challenge_method": "S256",
        }
    return endpoint + "?" + urllib.parse.urlencode(parametros)


def _http(
    transporte: correo_credenciales.Transporte,
    metodo: str,
    url: str,
    headers: dict[str, str],
    cuerpo: bytes | None,
    proveedor: str,
    operacion: str,
) -> dict[str, Any]:
    try:
        status, respuesta = transporte(metodo, url, headers, cuerpo)
    except (correo_credenciales.ErrorProveedor, OSError, TimeoutError, ValueError):
        raise ErrorOAuth(f"No se pudo completar {operacion} de {proveedor}.") from None
    if status != 200 or not isinstance(respuesta, dict):
        raise ErrorOAuth(f"No se pudo completar {operacion} de {proveedor} (HTTP {status}).")
    return respuesta


def procesar_callback(
    proveedor: str,
    parametros: dict[str, str],
    state_esperado: str,
    configuracion: dict[str, Any],
    almacen: correo_credenciales.AlmacenCuentas,
    transporte: correo_credenciales.Transporte,
) -> dict[str, str | bool]:
    recibido = str(parametros.get("state") or "")
    if not recibido or not hmac.compare_digest(recibido, state_esperado):
        raise ErrorOAuth("El state de autorización es inválido.")
    error = parametros.get("error")
    if error:
        if error == "access_denied":
            raise ErrorOAuth("El usuario denegó el acceso.")
        raise ErrorOAuth("El proveedor rechazó la autorización.")
    codigo = str(parametros.get("code") or "")
    if not codigo:
        raise ErrorOAuth("Falta el código de autorización.")
    _validar_configuracion(proveedor, configuracion)

    if proveedor == "gmail":
        endpoint_token = URL_TOKEN_GMAIL
        endpoint_perfil = URL_PERFIL_GMAIL
        campos = {
            "client_id": str(configuracion["client_id"]),
            "client_secret": str(configuracion["client_secret"]),
            "code": codigo,
            "grant_type": "authorization_code",
            "redirect_uri": REDIRECT_URI,
        }
    else:
        tenant = _tenant(configuracion)
        endpoint_token = correo_credenciales.URL_TOKEN["outlook"].format(tenant=tenant)
        endpoint_perfil = URL_PERFIL_OUTLOOK
        campos = {
            "client_id": str(configuracion["client_id"]),
            "code": codigo,
            "code_verifier": str(configuracion.get("code_verifier") or ""),
            "grant_type": "authorization_code",
            "redirect_uri": REDIRECT_URI,
            "scope": SCOPE_OUTLOOK,
        }
        if not campos["code_verifier"]:
            raise ErrorOAuth("Falta el verificador PKCE de Outlook.")

    token = _http(
        transporte,
        "POST",
        endpoint_token,
        {"Content-Type": "application/x-www-form-urlencoded"},
        urllib.parse.urlencode(campos).encode("utf-8"),
        proveedor,
        "intercambio de código",
    )
    access_token = token.get("access_token")
    refresh_token = token.get("refresh_token")
    if not isinstance(access_token, str) or not access_token:
        raise ErrorOAuth(f"{proveedor.capitalize()} no devolvió un token de acceso.")
    if not isinstance(refresh_token, str) or not refresh_token:
        raise ErrorOAuth(f"{proveedor.capitalize()} no devolvió autorización renovable; vuelve a vincular.")

    perfil = _http(
        transporte,
        "GET",
        endpoint_perfil,
        {"Authorization": f"Bearer {access_token}"},
        None,
        proveedor,
        "consulta de cuenta",
    )
    email_cuenta = perfil.get("email") or perfil.get("preferred_username")
    if not isinstance(email_cuenta, str) or not email_cuenta.strip():
        raise ErrorOAuth(f"{proveedor.capitalize()} no devolvió el correo de la cuenta.")
    try:
        segundos = int(token.get("expires_in") or 3600)
    except (TypeError, ValueError):
        raise ErrorOAuth(f"{proveedor.capitalize()} devolvió una expiración inválida.") from None

    cuenta: dict[str, Any] = {
        "client_id": str(configuracion["client_id"]),
        "email": email_cuenta.strip(),
        "refresh_token": refresh_token,
        "access_token": access_token,
        "expires_at": almacen.reloj() + segundos,
    }
    if proveedor == "gmail":
        cuenta["client_secret"] = str(configuracion["client_secret"])
        if configuracion.get("apps_script_url") and configuracion.get("apps_script_token"):
            cuenta["apps_script_url"] = str(configuracion["apps_script_url"])
            cuenta["apps_script_token"] = str(configuracion["apps_script_token"])
    else:
        cuenta["tenant"] = _tenant(configuracion)
    almacen.guardar_cuenta(proveedor, **cuenta)
    return {"ok": True, "email": email_cuenta.strip()}


_HTML = """<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Vincular cuenta de correo</title>
<style>
body{font:16px system-ui,sans-serif;background:#10131a;color:#f1f5f9;margin:0;padding:2rem}
main{max-width:38rem;margin:auto;background:#1b202b;padding:2rem;border-radius:1rem}
label{display:block;margin:1rem 0 .35rem}input,select,button{box-sizing:border-box;width:100%;padding:.75rem;border-radius:.5rem}
input,select{background:#0b0e13;color:#fff;border:1px solid #465064}button{margin-top:1.5rem;background:#635bff;color:white;border:0;font-weight:700}
.hint{color:#bdc7d8;font-size:.9rem}#resultado{min-height:1.5rem;color:#ffc8c8;white-space:pre-wrap}
</style>
</head>
<body><main>
<h1>Vincular cuenta de correo</h1>
<p class="hint">Las credenciales se envían solo al proveedor OAuth y se guardan localmente con permisos privados.</p>
<form id="form">
<input type="hidden" name="csrf" value="{{csrf}}">
<label for="provider">Proveedor</label>
<select id="provider" name="provider"><option value="gmail">Gmail</option><option value="outlook">Outlook</option></select>
<section id="gmail">
<label for="client_type">Tipo de cliente Gmail</label>
<select id="client_type" name="client_type"><option value="desktop">App de escritorio</option><option value="web">Aplicación web</option></select>
<label for="client_id">Client ID</label><input id="client_id" name="client_id" autocomplete="off" required>
<label for="client_secret">Client secret</label><input id="client_secret" name="client_secret" type="password" autocomplete="new-password" required>
<p class="hint">Para cliente web, registra esta URI de redirección: {{redirect_uri}}</p>
<label for="apps_script_url">URL opcional de Apps Script</label><input id="apps_script_url" name="apps_script_url" type="url" autocomplete="off">
<label for="apps_script_token">Token opcional de Apps Script</label><input id="apps_script_token" name="apps_script_token" type="password" autocomplete="new-password">
</section>
<section id="outlook" hidden>
<label for="outlook_client_id">Client ID</label><input id="outlook_client_id" name="outlook_client_id" autocomplete="off">
<label for="tenant">Tenant de Microsoft</label><input id="tenant" name="tenant" value="common" autocomplete="off">
<p class="hint">Usa common o el GUID de tu tenant organizacional. Outlook usa PKCE y no requiere client secret.</p>
</section>
<button type="submit">Continuar con el proveedor</button>
</form><p id="resultado" role="status" aria-live="polite"></p>
<script>
const form=document.getElementById('form'), provider=document.getElementById('provider');
const gmail=document.getElementById('gmail'), outlook=document.getElementById('outlook');
function actualizar(){const esGmail=provider.value==='gmail';gmail.hidden=!esGmail;outlook.hidden=esGmail;
document.getElementById('client_id').required=esGmail;document.getElementById('client_secret').required=esGmail;
for(const campo of gmail.querySelectorAll('input,select'))campo.disabled=!esGmail;
document.getElementById('outlook_client_id').required=!esGmail;}
provider.addEventListener('change',actualizar);actualizar();
form.addEventListener('submit',async e=>{e.preventDefault();const datos=Object.fromEntries(new FormData(form));
if(provider.value==='outlook'){datos.client_id=datos.outlook_client_id;delete datos.outlook_client_id;}
try{const r=await fetch('/authorize',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},
body:new URLSearchParams(datos)});const d=await r.json();if(!r.ok||!d.ok)throw new Error(d.error||'No se pudo iniciar OAuth.');
window.location.assign(d.url);}catch(err){document.getElementById('resultado').textContent=err.message;}});
</script></main></body></html>"""


class _Servidor(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, direccion, manejador):
        super().__init__(direccion, manejador)
        self.csrf = secrets.token_urlsafe(32)
        self.configuracion: dict[str, Any] | None = None
        self.state_esperado = ""
        self.almacen = correo_credenciales.AlmacenCuentas()
        self._callback_lock = threading.Lock()
        self._callback_consumido = False

    def tomar_callback(self) -> bool:
        with self._callback_lock:
            if self._callback_consumido:
                return False
            self._callback_consumido = True
            return True

    def handle_error(self, request, client_address):
        sys.stderr.write("Fallo interno del servidor local de vinculación.\n")


class _Manejador(http.server.BaseHTTPRequestHandler):
    server: _Servidor

    def log_message(self, formato, *args):
        return

    def _local(self) -> bool:
        return (
            self.client_address[0] == HOST
            and self.headers.get("Host") in (f"{HOST}:{PORT}", HOST)
        )

    def _responder(self, estado: int, contenido: bytes, tipo: str) -> None:
        self.send_response(estado)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(contenido)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(contenido)

    def _pagina(self, estado: int, mensaje: str) -> None:
        contenido = (
            "<!doctype html><html lang='es'><meta charset='utf-8'><title>Correo</title>"
            "<body><main><h1>Vinculación de correo</h1><p>"
            + html.escape(mensaje)
            + "</p></main></body></html>"
        ).encode("utf-8")
        self._responder(estado, contenido, "text/html; charset=utf-8")

    def _json(self, estado: int, datos: dict[str, Any]) -> None:
        contenido = json.dumps(datos, ensure_ascii=False).encode("utf-8")
        self._responder(estado, contenido, "application/json; charset=utf-8")

    def do_GET(self):
        if not self._local():
            self._pagina(403, "Solicitud local no válida.")
            return
        ruta = urllib.parse.urlsplit(self.path)
        if ruta.path == "/":
            pagina = _HTML.replace("{{csrf}}", html.escape(self.server.csrf))
            pagina = pagina.replace("{{redirect_uri}}", html.escape(REDIRECT_URI))
            self._responder(200, pagina.encode("utf-8"), "text/html; charset=utf-8")
            return
        if ruta.path != "/callback":
            self._pagina(404, "Ruta no encontrada.")
            return
        if not self.server.tomar_callback():
            self._pagina(409, "Este callback ya fue procesado. Puedes cerrar esta ventana.")
            return
        parametros = {
            clave: valores[0]
            for clave, valores in urllib.parse.parse_qs(ruta.query, keep_blank_values=True).items()
        }
        try:
            if self.server.configuracion is None:
                raise ErrorOAuth("Inicia la vinculación desde la encuesta.")
            resultado = procesar_callback(
                str(self.server.configuracion["provider"]),
                parametros,
                self.server.state_esperado,
                self.server.configuracion,
                self.server.almacen,
                correo_credenciales.transporte_urllib,
            )
        except ErrorOAuth as exc:
            self._pagina(400, str(exc))
        else:
            self._pagina(200, f"Cuenta vinculada: {resultado['email']}. Puedes cerrar esta ventana.")
        threading.Thread(target=self.server.shutdown, daemon=True).start()

    def do_POST(self):
        if not self._local():
            self._json(403, {"ok": False, "error": "Solicitud local no válida."})
            return
        if urllib.parse.urlsplit(self.path).path != "/authorize":
            self._json(404, {"ok": False, "error": "Ruta no encontrada."})
            return
        try:
            largo = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            largo = 0
        if largo <= 0 or largo > 16_384:
            self._json(413, {"ok": False, "error": "Formulario inválido."})
            return
        datos = urllib.parse.parse_qs(self.rfile.read(largo).decode("utf-8"), keep_blank_values=True)
        primero = lambda nombre: datos.get(nombre, [""])[0].strip()
        csrf = primero("csrf")
        if not csrf or not hmac.compare_digest(csrf, self.server.csrf):
            self._json(403, {"ok": False, "error": "Sesión local inválida; recarga la encuesta."})
            return
        proveedor = primero("provider")
        configuracion: dict[str, Any] = {
            "provider": proveedor,
            "client_id": primero("client_id"),
            "client_secret": primero("client_secret"),
            "client_type": primero("client_type"),
            "tenant": primero("tenant") or "common",
            "apps_script_url": primero("apps_script_url"),
            "apps_script_token": primero("apps_script_token"),
        }
        estado = secrets.token_urlsafe(32)
        verificador = secrets.token_urlsafe(64) if proveedor == "outlook" else None
        if verificador:
            configuracion["code_verifier"] = verificador
        try:
            url = crear_url_autorizacion(proveedor, configuracion, estado, verificador)
        except ErrorOAuth as exc:
            self._json(400, {"ok": False, "error": str(exc)})
            return
        self.server.configuracion = configuracion
        self.server.state_esperado = estado
        self._json(200, {"ok": True, "url": url})

ThreadingHTTPServer = _Servidor


def crear_servidor(port: int = PORT) -> _Servidor:
    try:
        return ThreadingHTTPServer((HOST, port), _Manejador)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            raise PuertoOcupadoError(f"El puerto {port} ocupado; cierra otra encuesta de correo.") from None
        raise ErrorOAuth("No se pudo iniciar el servidor local de correo.") from None


def main() -> int:
    try:
        servidor = crear_servidor()
    except PuertoOcupadoError as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
    try:
        temporizador = threading.Timer(300, servidor.shutdown)
        temporizador.daemon = True
        temporizador.start()
        if not webbrowser.open(URL_LOCAL):
            sys.stderr.write(f"Abre esta dirección en tu navegador: {URL_LOCAL}\n")
        servidor.serve_forever()
    finally:
        if "temporizador" in locals():
            temporizador.cancel()
        servidor.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
