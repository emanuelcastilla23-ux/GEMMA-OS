"""Conector de Gmail con Google Apps Script (R4B.3).

1. Crea el borrador MIME (con adjuntos) mediante Gmail API (`users.drafts.create`).
2. Inmediato: `users.drafts.send`.
3. Programado: llama al Web App de Apps Script del usuario (`docs/gmail_scheduler.gs`), que registra un
   `time-driven trigger` en la nube de Google; el envío ocurre aunque la app o el PC estén apagados.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import time
from datetime import timezone
from email.message import EmailMessage
from typing import Any

import correo_cola
import correo_credenciales as cred
import email_schema

GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
ERROR_APPS_SCRIPT = (
    "Faltan la URL y el token de Apps Script de Gmail. Configura ambos para programar; "
    "el envío inmediato no los requiere."
)


def construir_mime(payload: dict[str, Any]) -> EmailMessage:
    m = EmailMessage()
    m["To"] = ", ".join(payload["to"])
    if payload.get("cc"):
        m["Cc"] = ", ".join(payload["cc"])
    if payload.get("bcc"):
        m["Bcc"] = ", ".join(payload["bcc"])
    m["Subject"] = payload["subject"]
    m.set_content(payload["body"])
    for ruta in payload.get("attachments") or []:
        tipo, _ = mimetypes.guess_type(ruta)
        principal, _, sub = (tipo or "application/octet-stream").partition("/")
        with open(ruta, "rb") as f:
            m.add_attachment(f.read(), maintype=principal, subtype=sub, filename=os.path.basename(ruta))
    return m


class GmailAppsScriptDispatcher(correo_cola.EmailDispatcher):
    def __init__(self, almacen: cred.AlmacenCuentas, *, transporte: cred.Transporte | None = None) -> None:
        self.almacen = almacen
        self.http = transporte or almacen.transporte

    def _json(self, metodo: str, url: str, cuerpo: Any, token: str | None, etiqueta: str) -> Any:
        data = None if cuerpo is None else json.dumps(cuerpo).encode("utf-8")
        renovado = False
        reintentos_429 = 0
        while True:
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            status, resp = self.http(metodo, url, headers, data)
            if status == 401 and token and not renovado and etiqueta == "Gmail API":
                token = self.almacen.token_acceso("gmail", forzar=True)
                renovado = True
                continue
            if status == 429 and reintentos_429 < 2:
                time.sleep(0.1 * (2**reintentos_429))
                reintentos_429 += 1
                continue
            if status >= 400:
                raise cred.ErrorHttpProveedor(status, etiqueta)
            return resp

    def _script(self, cuenta: dict[str, Any], accion: dict[str, Any]) -> dict[str, Any]:
        url = cuenta.get("apps_script_url")
        if not url or not cuenta.get("apps_script_token"):
            raise cred.CuentaNoVinculada(ERROR_APPS_SCRIPT)
        resp = self._json("POST", url, {**accion, "token": cuenta["apps_script_token"]}, None, "Apps Script")
        if not isinstance(resp, dict) or resp.get("ok") is not True:
            raise cred.ErrorProveedor("Apps Script rechazó la solicitud o devolvió una respuesta inválida.")
        return resp

    def enviar(self, payload: dict[str, Any]) -> dict[str, Any]:
        cuenta = self.almacen.cuenta("gmail")
        programado = payload.get("send_mode") == "scheduled"
        if programado:  # validar antes de crear nada en la nube
            self._script_configurado(cuenta)
        token = self.almacen.token_acceso("gmail")
        raw = base64.urlsafe_b64encode(construir_mime(payload).as_bytes()).decode("ascii")
        borrador = self._json("POST", f"{GMAIL}/drafts", {"message": {"raw": raw}}, token, "Gmail API")
        draft_id = (borrador or {}).get("id")
        if not draft_id:
            raise cred.ErrorProveedor("Gmail no devolvió el id del borrador.")
        if not programado:
            try:
                enviado = self._json("POST", f"{GMAIL}/drafts/send", {"id": draft_id}, token, "Gmail API")
            except cred.ErrorHttpProveedor as exc:
                if exc.status >= 500:
                    raise cred.EntregaIncierta(draft_id, "Gmail") from None
                self._borrar_borrador(draft_id, token)
                raise
            except (TimeoutError, OSError, cred.ErrorProveedor):
                raise cred.EntregaIncierta(draft_id, "Gmail") from None
            if not isinstance(enviado, dict) or not enviado.get("id"):
                raise cred.EntregaIncierta(draft_id, "Gmail")
            return {"ok": True, "programado": False, "ref": draft_id, "detalle": "Enviado por Gmail."}
        dt = email_schema.parsear_fecha_programada_bogota(payload["scheduled_at"], exigir_futura=False)
        try:
            r = self._script(
                cuenta,
                {"action": "schedule", "draftId": draft_id, "sendAt": dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
            )
        except Exception:
            self._borrar_borrador(draft_id, token)
            raise
        trigger_id = r.get("triggerId")
        if not isinstance(trigger_id, str) or not trigger_id.strip():
            raise cred.EntregaIncierta(draft_id, "Gmail")
        ref = json.dumps({"draftId": draft_id, "triggerId": trigger_id})
        return {"ok": True, "programado": True, "ref": ref, "detalle": f"Programado en Gmail para {payload['scheduled_at']}."}

    @staticmethod
    def _script_configurado(cuenta: dict[str, Any]) -> None:
        if not cuenta.get("apps_script_url") or not cuenta.get("apps_script_token"):
            raise cred.CuentaNoVinculada(ERROR_APPS_SCRIPT)

    def _borrar_borrador(self, draft_id: str, token: str) -> None:
        try:
            self._json("DELETE", f"{GMAIL}/drafts/{draft_id}", None, token, "Gmail API")
        except Exception:
            pass

    def cancelar(self, ref: str, proveedor: str | None = None) -> dict[str, Any]:
        datos = json.loads(ref)
        cuenta = self.almacen.cuenta("gmail")
        self._script(cuenta, {"action": "cancel", "draftId": datos["draftId"], "triggerId": datos.get("triggerId", "")})
        self._borrar_borrador(datos["draftId"], self.almacen.token_acceso("gmail"))
        return {"ok": True, "detalle": "Disparador y borrador de Gmail eliminados."}
