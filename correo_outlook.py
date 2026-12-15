"""Conector de Outlook vía Microsoft Graph (R4B.2).

- Inmediato: borrador -> adjuntos -> /send.
- Programado: el borrador lleva `PidTagDeferredSendTime` (SystemTime 0x3FEF, UTC) y se envía; Exchange
  lo retiene en la nube hasta la hora indicada aunque la app o el PC estén apagados.
- Adjuntos < 3 MB: fileAttachment en base64. >= 3 MB: sesión de carga por tramos.
"""

from __future__ import annotations

import base64
import json
import os
import time
from datetime import timezone
from typing import Any

import correo_cola
import correo_credenciales as cred
import email_schema

GRAPH = "https://graph.microsoft.com/v1.0"
UMBRAL_ADJUNTO_PEQUENO = 3 * 1024 * 1024
TRAMO_CARGA = 320 * 1024 * 10  # múltiplo de 320 KiB exigido por Graph
PID_DEFERRED_SEND_TIME = "SystemTime 0x3FEF"


def _destinatarios(lista: list[str]) -> list[dict[str, Any]]:
    return [{"emailAddress": {"address": a}} for a in lista]


class OutlookGraphDispatcher(correo_cola.EmailDispatcher):
    def __init__(self, almacen: cred.AlmacenCuentas, *, transporte: cred.Transporte | None = None) -> None:
        self.almacen = almacen
        self.http = transporte or almacen.transporte

    def _llamar(
        self, metodo: str, ruta_o_url: str, cuerpo: Any = None, *,
        token: str | None = None, exigir_status: int | None = None,
    ) -> Any:
        url = ruta_o_url if ruta_o_url.startswith("http") else GRAPH + ruta_o_url
        data = None
        if cuerpo is not None:
            data = json.dumps(cuerpo).encode("utf-8")
        renovado = False
        reintentos_429 = 0
        while True:
            headers = {"Authorization": f"Bearer {token}"} if token else {}
            if data is not None:
                headers["Content-Type"] = "application/json"
            status, resp = self.http(metodo, url, headers, data)
            if status == 401 and token and not renovado:
                token = self.almacen.token_acceso("outlook", forzar=True)
                renovado = True
                continue
            if status == 429 and reintentos_429 < 2:
                time.sleep(0.1 * (2**reintentos_429))
                reintentos_429 += 1
                continue
            if status >= 400 or (exigir_status is not None and status != exigir_status):
                raise cred.ErrorHttpProveedor(status, "Microsoft Graph")
            return resp

    def _subir_grande(self, msg_id: str, ruta: str, token: str) -> None:
        tam = os.path.getsize(ruta)
        sesion = self._llamar(
            "POST",
            f"/me/messages/{msg_id}/attachments/createUploadSession",
            {"AttachmentItem": {"attachmentType": "file", "name": os.path.basename(ruta), "size": tam}},
            token=token,
        )
        url = (sesion or {}).get("uploadUrl")
        if not url:
            raise cred.ErrorProveedor("Graph no devolvió URL de carga para el adjunto grande.")
        with open(ruta, "rb") as f:
            inicio = 0
            while inicio < tam:
                trozo = f.read(TRAMO_CARGA)
                fin = inicio + len(trozo) - 1
                headers = {"Content-Length": str(len(trozo)), "Content-Range": f"bytes {inicio}-{fin}/{tam}"}
                status, _ = self.http("PUT", url, headers, trozo)  # sin Authorization: la URL ya está firmada
                if status >= 400:
                    raise cred.ErrorProveedor(f"Falló la carga del adjunto grande (HTTP {status}).")
                inicio = fin + 1

    def enviar(self, payload: dict[str, Any]) -> dict[str, Any]:
        token = self.almacen.token_acceso("outlook")
        programado = payload.get("send_mode") == "scheduled"
        mensaje: dict[str, Any] = {
            "subject": payload["subject"],
            "body": {"contentType": "Text", "content": payload["body"]},
            "toRecipients": _destinatarios(payload["to"]),
            "ccRecipients": _destinatarios(payload.get("cc") or []),
            "bccRecipients": _destinatarios(payload.get("bcc") or []),
        }
        if programado:
            dt = email_schema.parsear_fecha_programada_bogota(payload["scheduled_at"], exigir_futura=False)
            utc = dt.astimezone(timezone.utc)
            mensaje["singleValueExtendedProperties"] = [
                {"id": PID_DEFERRED_SEND_TIME, "value": utc.strftime("%Y-%m-%dT%H:%M:%SZ")}
            ]
        borrador = self._llamar("POST", "/me/messages", mensaje, token=token)
        msg_id = (borrador or {}).get("id")
        if not msg_id:
            raise cred.ErrorProveedor("Graph no devolvió el id del borrador.")
        try:
            for ruta in payload.get("attachments") or []:
                if os.path.getsize(ruta) < UMBRAL_ADJUNTO_PEQUENO:
                    with open(ruta, "rb") as f:
                        b64 = base64.b64encode(f.read()).decode("ascii")
                    self._llamar(
                        "POST",
                        f"/me/messages/{msg_id}/attachments",
                        {"@odata.type": "#microsoft.graph.fileAttachment", "name": os.path.basename(ruta), "contentBytes": b64},
                        token=token,
                    )
                else:
                    self._subir_grande(msg_id, ruta, token)
            self._llamar("POST", f"/me/messages/{msg_id}/send", token=token, exigir_status=202)
        except cred.ErrorHttpProveedor as exc:
            if exc.status >= 500:
                raise cred.EntregaIncierta(msg_id, "Outlook") from None
            try:  # no dejar borradores huérfanos si algo falló
                self._llamar("DELETE", f"/me/messages/{msg_id}", token=token)
            except Exception:
                pass
            raise
        except (TimeoutError, OSError, cred.ErrorProveedor):
            raise cred.EntregaIncierta(msg_id, "Outlook") from None
        if programado:
            return {"ok": True, "programado": True, "ref": msg_id, "detalle": f"Programado en Outlook para {payload['scheduled_at']}."}
        return {"ok": True, "programado": False, "ref": msg_id, "detalle": "Enviado por Outlook."}

    def cancelar(self, ref: str, proveedor: str | None = None) -> dict[str, Any]:
        token = self.almacen.token_acceso("outlook")
        self._llamar("DELETE", f"/me/messages/{ref}", token=token)
        return {"ok": True, "detalle": "Mensaje programado eliminado de Outlook."}
