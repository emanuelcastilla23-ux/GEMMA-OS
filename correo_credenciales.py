"""Credenciales y tokens OAuth2 de correo (R4B.1).

Se guardan FUERA del repositorio: `~/.config/gemma-os/correo_cuentas.json` (permisos 0600),
o la ruta de la variable de entorno `GEMMA_CORREO_CUENTAS`. Nunca se versionan.
"""

from __future__ import annotations

import json
import os
import plataforma
import tempfile
import time
import contextlib
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

PROVEEDORES = ("gmail", "outlook")
MARGEN_RENOVACION_S = 120

URL_TOKEN = {
    "outlook": "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
    "gmail": "https://oauth2.googleapis.com/token",
}

# Transporte HTTP: (metodo, url, headers, body_bytes|None) -> (status, dict|bytes-decodificado)
Transporte = Callable[[str, str, dict[str, str], bytes | None], tuple[int, Any]]


class CuentaNoVinculada(Exception):
    """La cuenta no está vinculada o su autorización expiró; el usuario debe vincularla de nuevo."""


class ErrorProveedor(Exception):
    """Fallo de red o de API del proveedor."""


class ErrorHttpProveedor(ErrorProveedor):
    def __init__(self, status: int, proveedor: str):
        self.status = status
        super().__init__(f"{proveedor} respondió HTTP {status}.")


class EntregaIncierta(ErrorProveedor):
    def __init__(self, ref: str, proveedor: str):
        self.ref = ref
        super().__init__(
            f"Entrega de correo no confirmada por {proveedor}; revisa el borrador {ref} antes de reintentar."
        )


def ruta_config(ruta: str | None = None) -> str:
    if ruta:
        return ruta
    env = os.environ.get("GEMMA_CORREO_CUENTAS")
    if env:
        return env
    return os.path.join(os.path.expanduser("~"), ".config", "gemma-os", "correo_cuentas.json")


def transporte_urllib(metodo: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, Any]:
    req = urllib.request.Request(url, data=body, headers=headers, method=metodo)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            status, crudo = r.status, r.read()
    except urllib.error.HTTPError as exc:
        status, crudo = exc.code, exc.read()
    except (urllib.error.URLError, OSError, TimeoutError):
        raise ErrorProveedor("Sin conexión con el proveedor.") from None
    try:
        return status, (json.loads(crudo.decode("utf-8")) if crudo else {})
    except ValueError:
        return status, None


class AlmacenCuentas:
    def __init__(self, ruta: str | None = None, *, transporte: Transporte | None = None, reloj: Callable[[], float] = time.time):
        self.ruta = ruta_config(ruta)
        self.transporte = transporte or transporte_urllib
        self.reloj = reloj

    @contextlib.contextmanager
    def _bloqueo_archivo(self):
        directorio = os.path.dirname(os.path.abspath(self.ruta))
        os.makedirs(directorio, mode=0o700, exist_ok=True)
        os.chmod(directorio, 0o700)
        ruta_lock = self.ruta + ".lock"
        with open(ruta_lock, "a+", encoding="utf-8") as lock:
            os.chmod(ruta_lock, 0o600)
            import plataforma

            plataforma.bloquear(lock)
            try:
                yield
            finally:
                plataforma.desbloquear(lock)

    def _respaldar_corrupto(self, contenido: bytes) -> str:
        base = self.ruta + ".corrupt"
        indice = 0
        while True:
            destino = base if indice == 0 else f"{base}.{indice}"
            indice += 1
            try:
                fd = os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                try:
                    with open(destino, "rb") as respaldo:
                        if respaldo.read() == contenido:
                            return destino
                except OSError:
                    pass
                continue
            try:
                os.fchmod(fd, 0o600)
                with os.fdopen(fd, "wb") as respaldo:
                    respaldo.write(contenido)
                    respaldo.flush()
                    os.fsync(respaldo.fileno())
                return destino
            except Exception:
                try:
                    os.unlink(destino)
                except OSError:
                    pass
                raise

    def _leer_bloqueado(self) -> dict[str, Any]:
        try:
            with open(self.ruta, "rb") as archivo:
                contenido = archivo.read()
        except FileNotFoundError:
            return {}
        try:
            datos = json.loads(contenido.decode("utf-8"))
            if not isinstance(datos, dict):
                raise ValueError("raíz inválida")
            return datos
        except (UnicodeError, ValueError):
            respaldo = self._respaldar_corrupto(contenido)
            raise CuentaNoVinculada(
                f"El archivo de cuentas está dañado. Se conservó una copia privada en {os.path.basename(respaldo)}; "
                "revisa la configuración y vuelve a vincular la cuenta."
            ) from None

    def _leer(self) -> dict[str, Any]:
        with self._bloqueo_archivo():
            return self._leer_bloqueado()

    def _escribir_bloqueado(self, datos: dict[str, Any]) -> None:
        directorio = os.path.dirname(os.path.abspath(self.ruta))
        os.makedirs(directorio, mode=0o700, exist_ok=True)
        os.chmod(directorio, 0o700)
        fd, tmp = tempfile.mkstemp(prefix=".correo_cuentas.", suffix=".tmp", dir=directorio)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(datos, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            plataforma.reemplazar_atomico(tmp, self.ruta)
        finally:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass

    def _escribir(self, datos: dict[str, Any]) -> None:
        with self._bloqueo_archivo():
            self._escribir_bloqueado(datos)

    def guardar_cuenta(self, proveedor: str, **campos: Any) -> None:
        if proveedor not in PROVEEDORES:
            raise ValueError(f"Proveedor desconocido: {proveedor}")
        with self._bloqueo_archivo():
            datos = self._leer_bloqueado()
            cuenta = datos.setdefault(proveedor, {})
            if not isinstance(cuenta, dict):
                raise CuentaNoVinculada(f"Los datos guardados de {proveedor} están dañados; revisa la cuenta.")
            cuenta.update(campos)
            self._escribir_bloqueado(datos)

    def cuenta(self, proveedor: str) -> dict[str, Any]:
        c = self._leer().get(proveedor)
        if c is not None and not isinstance(c, dict):
            raise CuentaNoVinculada(f"Los datos guardados de {proveedor} están dañados; revisa la cuenta.")
        if not c or not c.get("refresh_token") or not c.get("client_id"):
            raise CuentaNoVinculada(
                f"La cuenta de {proveedor} no está vinculada. Vincúlala en la configuración de correo antes de enviar."
            )
        return c

    def vinculada(self, proveedor: str) -> bool:
        try:
            self.cuenta(proveedor)
            return True
        except CuentaNoVinculada:
            return False

    def resumen_cuentas(self) -> dict[str, dict[str, str | bool]]:
        cuentas = self._leer()
        resumen: dict[str, dict[str, str | bool]] = {}
        for proveedor in PROVEEDORES:
            cuenta = cuentas.get(proveedor)
            cuenta = cuenta if isinstance(cuenta, dict) else {}
            conectada = bool(cuenta.get("client_id") and cuenta.get("refresh_token"))
            resumen[proveedor] = {
                "conectada": conectada,
                "email": (str(cuenta.get("email") or "correo no disponible") if conectada else ""),
                "apps_script_configurado": bool(
                    proveedor == "gmail" and cuenta.get("apps_script_url") and cuenta.get("apps_script_token")
                ),
            }
        return resumen

    def desvincular(self, proveedor: str) -> None:
        with self._bloqueo_archivo():
            datos = self._leer_bloqueado()
            if datos.pop(proveedor, None) is not None:
                self._escribir_bloqueado(datos)

    def token_acceso(self, proveedor: str, *, forzar: bool = False) -> str:
        """Devuelve un access token vigente; renueva con el refresh token si caducó."""
        c = self.cuenta(proveedor)
        try:
            vence_en = float(c.get("expires_at") or 0)
        except (TypeError, ValueError, OverflowError):
            vence_en = 0
        if not forzar and c.get("access_token") and vence_en - self.reloj() > MARGEN_RENOVACION_S:
            return str(c["access_token"])
        campos = {
            "client_id": c["client_id"],
            "grant_type": "refresh_token",
            "refresh_token": c["refresh_token"],
        }
        if c.get("client_secret"):
            campos["client_secret"] = c["client_secret"]
        if proveedor == "outlook":
            campos["scope"] = "https://graph.microsoft.com/Mail.ReadWrite https://graph.microsoft.com/Mail.Send offline_access"
        url = URL_TOKEN[proveedor].format(tenant=c.get("tenant") or c.get("tenant_id") or "common")
        status, resp = self.transporte(
            "POST", url, {"Content-Type": "application/x-www-form-urlencoded"}, urllib.parse.urlencode(campos).encode()
        )
        if status in (400, 401) and isinstance(resp, dict) and resp.get("error") in ("invalid_grant", "interaction_required"):
            raise CuentaNoVinculada(
                f"La autorización de {proveedor} expiró o fue revocada. Re-vincula la cuenta en la encuesta."
            )
        if status != 200 or not isinstance(resp, dict) or not resp.get("access_token"):
            raise ErrorHttpProveedor(status, f"El proveedor {proveedor}")
        nuevo = {
            "access_token": resp["access_token"],
            "expires_at": self.reloj() + int(resp.get("expires_in") or 3600),
        }
        if resp.get("refresh_token"):  # Microsoft rota el refresh token
            nuevo["refresh_token"] = resp["refresh_token"]
        self.guardar_cuenta(proveedor, **nuevo)
        return str(resp["access_token"])
