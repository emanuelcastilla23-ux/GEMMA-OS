"""Cola SQLite de correos y despachadores desacoplados (R4A.4 / R4B.4).

- `DryRunEmailDispatcher`: simula el envío, jamás contacta a Gmail/Outlook (solo tests y modo seguro).
- `DespachadorReal`: enruta cada correo al conector del proveedor elegido en la encuesta
  (`correo_outlook.OutlookGraphDispatcher` o `correo_gmail.GmailAppsScriptDispatcher`).
"""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from abc import ABC, abstractmethod
from contextlib import contextmanager
from datetime import datetime
from typing import Any

import email_schema
import correo_credenciales as credenciales

ESTADOS = ("pendiente", "enviando", "simulado", "enviado", "programado_en_nube", "error", "revision", "cancelado")
ESTADOS_CANCELABLES = ("pendiente", "programado_en_nube")

_ESQUEMA_TABLA = """CREATE TABLE IF NOT EXISTS correos_cola (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    creado_en TEXT NOT NULL,
                    actualizado_en TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    send_mode TEXT NOT NULL,
                    scheduled_at TEXT,
                    estado TEXT NOT NULL DEFAULT 'pendiente'
                        CHECK (estado IN ('pendiente','enviando','simulado','enviado','programado_en_nube','error','revision','cancelado')),
                    detalle TEXT NOT NULL DEFAULT '',
                    ref TEXT NOT NULL DEFAULT '',
                    clave_idempotencia TEXT,
                    payload_json TEXT NOT NULL
                )"""


class EmailDispatcher(ABC):
    """Interfaz de los conectores. Debe devolver {'ok': bool, 'detalle': str}.

    Si el conector programa en la nube (Exchange / Apps Script), declara `programa_en_nube = True`:
    la cola envía el correo de inmediato para que quede agendado en el proveedor.
    """

    programa_en_nube = False

    @abstractmethod
    def enviar(self, payload: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError


class DryRunEmailDispatcher(EmailDispatcher):
    """No envía nada: registra en memoria lo que habría enviado."""

    def __init__(self) -> None:
        self.simulados: list[dict[str, Any]] = []

    def enviar(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.simulados.append(dict(payload))
        return {"ok": True, "simulado": True, "detalle": f"Simulado vía {payload.get('provider')} (sin envío real)."}


class DespachadorReal(EmailDispatcher):
    """Conecta la cuenta elegida en la encuesta con su conector real (Graph o Gmail + Apps Script)."""

    programa_en_nube = True

    def __init__(self, almacen: Any) -> None:
        self.almacen = almacen

    def _conector(self, proveedor: str) -> Any:
        if proveedor == "outlook":
            import correo_outlook

            return correo_outlook.OutlookGraphDispatcher(self.almacen)
        if proveedor == "gmail":
            import correo_gmail

            return correo_gmail.GmailAppsScriptDispatcher(self.almacen)
        raise ValueError(f"Proveedor de correo desconocido: {proveedor!r}")

    def enviar(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._conector(str(payload.get("provider") or "")).enviar(payload)

    def cancelar(self, ref: str, proveedor: str | None = None) -> dict[str, Any]:
        return self._conector(str(proveedor or "")).cancelar(ref)

class ColaCorreos:
    def __init__(
        self,
        db_path: str,
        dispatcher: EmailDispatcher | None = None,
        *,
        ruta_bitacora: str | None = None,
    ) -> None:
        self.db_path = db_path
        self.dispatcher = dispatcher or DryRunEmailDispatcher()
        self.ruta_bitacora = ruta_bitacora
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        with self._conn() as c:
            c.execute(_ESQUEMA_TABLA)
            self._migrar_esquema(c)
        self._recuperar_interrumpidos()

    @staticmethod
    def _migrar_esquema(c: sqlite3.Connection) -> None:
        """Migra la cola R4A/R4B preservando filas e instala su clave idempotente."""
        fila = c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='correos_cola'").fetchone()
        columnas = {r[1] for r in c.execute("PRAGMA table_info(correos_cola)").fetchall()}
        sql = str((fila or [""])[0] or "")
        if not ("ref" in columnas and "enviando" in sql and "revision" in sql):
            c.execute("ALTER TABLE correos_cola RENAME TO correos_cola_r4a")
            c.execute(_ESQUEMA_TABLA)
            c.execute(
                "INSERT INTO correos_cola (id, creado_en, actualizado_en, provider, send_mode, scheduled_at,"
                " estado, detalle, ref, payload_json)"
                " SELECT id, creado_en, actualizado_en, provider, send_mode, scheduled_at, estado, detalle, '',"
                " payload_json FROM correos_cola_r4a"
            )
            c.execute("DROP TABLE correos_cola_r4a")
            columnas = {r[1] for r in c.execute("PRAGMA table_info(correos_cola)").fetchall()}
        if "clave_idempotencia" not in columnas:
            c.execute("ALTER TABLE correos_cola ADD COLUMN clave_idempotencia TEXT")
        c.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_correos_cola_clave_idempotencia "
            "ON correos_cola(clave_idempotencia)"
        )

    def _recuperar_interrumpidos(self) -> None:
        ts = email_schema.formatear_iso_bogota(email_schema.ahora_bogota())
        with self._conn() as c:
            c.execute(
                "UPDATE correos_cola SET estado='revision', detalle=?, actualizado_en=? WHERE estado='enviando'",
                ("El proceso se interrumpió durante el envío. Verifica el borrador antes de reintentar.", ts),
            )

    @contextmanager
    def _conn(self):
        c = sqlite3.connect(self.db_path, timeout=15.0)
        c.execute("PRAGMA busy_timeout = 15000")
        c.row_factory = sqlite3.Row
        try:
            with c:
                yield c
        finally:
            c.close()

    def _log(self, nivel: str, mensaje: str, contexto: dict[str, Any]) -> None:
        try:
            import bitacora_ejecucion

            bitacora_ejecucion.registrar(
                nivel, "correo_cola", mensaje, evento="correo_cola", contexto=contexto, ruta=self.ruta_bitacora
            )
        except Exception:
            pass  # la bitácora nunca debe romper la cola

    def encolar(
        self,
        payload: dict[str, Any],
        *,
        ahora: datetime | None = None,
        clave_idempotencia: str | None = None,
    ) -> int:
        """Guarda un payload ya validado como `pendiente`. No lo despacha."""
        if clave_idempotencia is None:
            clave_idempotencia = str(uuid.uuid4())
        elif not isinstance(clave_idempotencia, str):
            raise ValueError("La clave de confirmación no es válida.")
        else:
            try:
                clave_idempotencia = str(uuid.UUID(clave_idempotencia))
            except (ValueError, AttributeError, TypeError) as exc:
                raise ValueError("La clave de confirmación no es válida.") from exc
        res = email_schema.validar_borrador_correo(payload, ahora=ahora)
        if not res["ok"]:
            raise email_schema.EmailValidationError(res["errores"])
        p = res["payload"]
        ts = email_schema.formatear_iso_bogota(email_schema.ahora_bogota(ahora))
        with self._conn() as c:
            cur = c.execute(
                "INSERT INTO correos_cola (creado_en, actualizado_en, provider, send_mode, scheduled_at,"
                " clave_idempotencia, payload_json) VALUES (?,?,?,?,?,?,?)"
                " ON CONFLICT(clave_idempotencia) DO NOTHING",
                (
                    ts, ts, p["provider"], p["send_mode"], p["scheduled_at"],
                    clave_idempotencia, json.dumps(p, ensure_ascii=False),
                ),
            )
            if cur.rowcount:
                nuevo = int(cur.lastrowid)
                creado = True
            else:
                fila_existente = c.execute(
                    "SELECT id FROM correos_cola WHERE clave_idempotencia=?", (clave_idempotencia,)
                ).fetchone()
                if fila_existente is None:
                    raise RuntimeError("No fue posible recuperar la confirmación idempotente.")
                nuevo = int(fila_existente["id"])
                creado = False
        if creado:
            self._log("INFO", f"Correo #{nuevo} en cola ({p['send_mode']})", {"id": nuevo, "provider": p["provider"], "to": len(p["to"])})
        return nuevo

    def _cambiar_estado(self, id_: int, estado: str, detalle: str, ahora: datetime | None, ref: str | None = None) -> None:
        assert estado in ESTADOS
        ts = email_schema.formatear_iso_bogota(email_schema.ahora_bogota(ahora))
        with self._conn() as c:
            c.execute(
                "UPDATE correos_cola SET estado=?, detalle=?, actualizado_en=?, ref=COALESCE(?, ref) WHERE id=?",
                (estado, detalle, ts, ref, id_),
            )

    def _fila(self, id_: int) -> sqlite3.Row | None:
        with self._conn() as c:
            return c.execute("SELECT * FROM correos_cola WHERE id=?", (id_,)).fetchone()
    def procesar(self, id_: int, *, ahora: datetime | None = None) -> str:
        """Despacha un correo pendiente con el conector configurado. Devuelve el estado resultante."""
        fila = self._fila(id_)
        if fila is None:
            raise KeyError(id_)
        if fila["estado"] != "pendiente":
            return fila["estado"]
        ts = email_schema.formatear_iso_bogota(email_schema.ahora_bogota(ahora))
        with self._conn() as c:
            cur = c.execute(
                "UPDATE correos_cola SET estado='enviando', detalle='Envío en curso.', actualizado_en=? "
                "WHERE id=? AND estado='pendiente'",
                (ts, id_),
            )
        if cur.rowcount != 1:
            fila_actual = self._fila(id_)
            return fila_actual["estado"] if fila_actual else ""
        fila = self._fila(id_)
        payload = json.loads(fila["payload_json"])
        ref = ""
        estado_error = "error"
        try:
            r = self.dispatcher.enviar(payload)
            if not isinstance(r, dict):
                raise TypeError("El despachador devolvió una respuesta inválida.")
            ok = r.get("ok") is True
            detalle = str(r.get("detalle") or "")
            ref = str(r.get("ref") or "")
        except credenciales.EntregaIncierta as exc:
            ok, detalle, estado_error = False, str(exc), "revision"
            ref = exc.ref
        except (credenciales.CuentaNoVinculada, credenciales.ErrorHttpProveedor) as exc:
            ok, detalle = False, str(exc)
        except credenciales.ErrorProveedor as exc:
            ok, detalle = False, f"{type(exc).__name__}: No se pudo completar el envío."
        except Exception as exc:
            ok, detalle = False, f"{type(exc).__name__}: No se pudo completar el envío."
        if not ok:
            estado = estado_error
        elif r.get("simulado"):
            estado = "simulado"
        elif payload.get("send_mode") == "scheduled" or r.get("programado"):
            estado = "programado_en_nube"
        else:
            estado = "enviado"
        self._cambiar_estado(id_, estado, detalle, ahora, ref=ref or None)
        self._log(
            "INFO" if ok else "ERROR",
            f"Correo #{id_} {estado}",
            {"id": id_, "estado": estado, "provider": fila["provider"], "send_mode": fila["send_mode"]},
        )
        return estado

    def procesar_vencidos(self, *, ahora: datetime | None = None) -> list[int]:
        """Procesa los pendientes inmediatos o cuya fecha programada ya llegó."""
        ref = email_schema.ahora_bogota(ahora)
        hechos: list[int] = []
        for fila in self.listar(estado="pendiente"):
            if fila["send_mode"] == "now" or (
                fila["scheduled_at"] and email_schema.parsear_fecha_programada_bogota(
                    fila["scheduled_at"], ahora=ref, exigir_futura=False
                ) <= ref
            ):
                self.procesar(fila["id"], ahora=ahora)
                hechos.append(fila["id"])
        return hechos

    def cancelar_detalle(self, id_: int, *, ahora: datetime | None = None) -> dict[str, Any]:
        """Cancela un correo pendiente o lo retira de la nube (borrador/disparador). Nunca finge éxito."""
        fila = self._fila(id_)
        if fila is None:
            return {"ok": False, "motivo": "no_existe", "detalle": f"No existe el correo #{id_}."}
        if fila["estado"] == "pendiente":
            self._cambiar_estado(id_, "cancelado", "Cancelado por el usuario antes de salir.", ahora)
            self._log("WARN", f"Correo #{id_} cancelado en la cola", {"id": id_, "provider": fila["provider"]})
            return {"ok": True, "motivo": "cola", "detalle": "Correo cancelado antes de salir."}
        if fila["estado"] != "programado_en_nube":
            return {
                "ok": False,
                "motivo": "estado",
                "detalle": f"El correo #{id_} está {fila['estado']}: solo se cancela lo pendiente o lo programado en la nube.",
            }
        cancelar = getattr(self.dispatcher, "cancelar", None)
        if cancelar is None:
            return {"ok": False, "motivo": "sin_conector", "detalle": "El conector actual no permite cancelar en la nube."}
        try:
            r = cancelar(fila["ref"], fila["provider"]) or {}
            ok = bool(r.get("ok"))
            detalle = str(r.get("detalle") or "")
        except Exception as exc:
            ok, detalle = False, f"{type(exc).__name__}: No se pudo cancelar en el proveedor."
        if not ok:
            self._cambiar_estado(id_, "programado_en_nube", f"No se pudo cancelar: {detalle}", ahora)
            self._log(
                "ERROR",
                f"No se pudo cancelar el correo #{id_} en la nube",
                {"id": id_, "provider": fila["provider"], "detalle": detalle},
            )
            return {"ok": False, "motivo": "proveedor", "detalle": detalle}
        self._cambiar_estado(id_, "cancelado", detalle or "Programación eliminada en la nube.", ahora, ref="")
        self._log("WARN", f"Correo #{id_} cancelado en la nube", {"id": id_, "provider": fila["provider"]})
        return {"ok": True, "motivo": "nube", "detalle": detalle or "Programación eliminada en la nube."}

    def cancelar(self, id_: int, *, ahora: datetime | None = None) -> bool:
        return bool(self.cancelar_detalle(id_, ahora=ahora).get("ok"))

    def listar(self, estado: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM correos_cola", ()
        if estado:
            sql, args = sql + " WHERE estado=?", (estado,)
        with self._conn() as c:
            filas = c.execute(sql + " ORDER BY id DESC", args).fetchall()
        return [dict(f) for f in filas]

    def confirmar(
        self,
        payload: dict[str, Any],
        *,
        ahora: datetime | None = None,
        clave_idempotencia: str | None = None,
    ) -> int:
        """Confirmación del usuario: encola y despacha si es inmediato o si el conector programa en la nube."""
        id_ = self.encolar(payload, ahora=ahora, clave_idempotencia=clave_idempotencia)
        if payload.get("send_mode") == "now" or getattr(self.dispatcher, "programa_en_nube", False):
            self.procesar(id_, ahora=ahora)
        return id_

    def estado(self, id_: int) -> dict[str, Any]:
        """Devuelve estado, detalle y ref del correo, para que la UI nunca muestre un éxito falso."""
        fila = self._fila(id_)
        if fila is None:
            return {"id": id_, "estado": "", "detalle": "", "ref": ""}
        return {"id": id_, "estado": fila["estado"], "detalle": fila["detalle"], "ref": fila["ref"]}

    def items_ui(self) -> list[dict[str, Any]]:
        salida = []
        for f in self.listar():
            payload = json.loads(f["payload_json"])
            salida.append(
                {
                    "id": f["id"],
                    "payload": payload,
                    "attachmentCount": len(payload.get("attachments") or []),
                    "createdAt": f["creado_en"][11:16],
                    "estado": f["estado"],
                    "detalle": f["detalle"],
                    "puedeCancelar": f["estado"] in ESTADOS_CANCELABLES,
                }
            )
        return salida
