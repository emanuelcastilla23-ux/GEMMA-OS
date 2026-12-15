"""Asistente de redacción del correo (R4A.3): pulir con IA, contexto de adjuntos y Deshacer.

Solo propone texto para Asunto/Cuerpo. Nunca envía, programa ni confirma nada.
El ejecutor de IA es inyectable (`callable(prompt) -> str`), así los tests usan mocks.
"""

from __future__ import annotations

import json
import os
import re
import zipfile
from typing import Any, Callable

MAX_PAGINAS_CONTEXTO = 5
MAX_CHARS_CONTEXTO = 8000
EXTENSIONES_CONTEXTO = (".pdf", ".docx", ".txt")

REGLA_NO_INVENTAR = (
    "REGLA ESTRICTA: no inventes hechos, fechas, nombres, cifras ni números de radicado. "
    "Usa únicamente lo que aparece en el borrador y en el contexto de adjuntos. "
    "Si falta un dato, déjalo como está o no lo menciones."
)


def _leer_txt(ruta: str, max_chars: int) -> str:
    with open(ruta, "r", encoding="utf-8", errors="replace") as f:
        return f.read(max_chars + 1)


def _leer_docx(ruta: str, max_chars: int) -> str:
    with zipfile.ZipFile(ruta) as z:
        xml = z.read("word/document.xml").decode("utf-8", errors="replace")
    xml = re.sub(r"</w:p>", "\n", xml)
    texto = re.sub(r"<[^>]+>", "", xml)
    texto = (
        texto.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
        .replace("&quot;", '"').replace("&apos;", "'")
    )
    return texto[: max_chars + 1]


def _leer_pdf_defecto(ruta: str, max_paginas: int) -> str:
    import ocr_pdf_rama  # reutiliza el extractor/OCR de R1 (R1.4/R1.5)

    return ocr_pdf_rama.leer_texto_pdf(ruta, max_paginas_ocr=max_paginas)


def leer_contexto_adjuntos(
    rutas: list[str] | None,
    *,
    max_paginas: int = MAX_PAGINAS_CONTEXTO,
    max_chars: int = MAX_CHARS_CONTEXTO,
    lector_pdf: Callable[[str, int], str] | None = None,
) -> dict[str, Any]:
    """Lee .pdf/.docx/.txt con tope seguro (máx. 5 páginas y 8.000 caracteres en total)."""
    lector_pdf = lector_pdf or _leer_pdf_defecto
    restante = int(max_chars)
    partes: list[str] = []
    detalle: list[dict[str, Any]] = []
    truncado = False

    for ruta in rutas or []:
        nombre = os.path.basename(str(ruta))
        ext = os.path.splitext(nombre)[1].lower()
        info: dict[str, Any] = {"name": nombre, "chars": 0, "error": ""}
        if ext not in EXTENSIONES_CONTEXTO:
            info["error"] = "tipo no soportado como contexto"
            detalle.append(info)
            continue
        if restante <= 0:
            truncado = True
            info["error"] = "omitido por tope de lectura"
            detalle.append(info)
            continue
        try:
            if ext == ".txt":
                texto = _leer_txt(ruta, restante)
            elif ext == ".docx":
                texto = _leer_docx(ruta, restante)
            else:
                texto = lector_pdf(ruta, int(max_paginas)) or ""
        except Exception as exc:  # archivo ilegible: se informa, no se interrumpe
            info["error"] = f"no se pudo leer ({type(exc).__name__})"
            detalle.append(info)
            continue
        texto = re.sub(r"[ \t]+", " ", texto or "").strip()
        if len(texto) > restante:
            texto = texto[:restante]
            truncado = True
        info["chars"] = len(texto)
        restante -= len(texto)
        if texto:
            partes.append(f"[{nombre}]\n{texto}")
        detalle.append(info)

    return {"texto": "\n\n".join(partes), "archivos": detalle, "truncado": truncado}


def construir_prompt(asunto: str, cuerpo: str, contexto: str = "") -> str:
    pedir_asunto = not (asunto or "").strip()
    prompt = [
        "Eres un asistente que mejora la redacción de un correo formal en español.",
        REGLA_NO_INVENTAR,
        "Conserva el sentido, mejora claridad, ortografía y tono respetuoso.",
        'Responde SOLO con JSON: {"asunto": "...", "cuerpo": "..."}.',
    ]
    if pedir_asunto:
        prompt.append("El asunto está vacío: sugiere uno breve basado solo en el cuerpo y el contexto.")
    else:
        prompt.append("Devuelve el asunto sin cambios.")
    prompt.append(f"ASUNTO ACTUAL: {asunto or '(vacío)'}")
    prompt.append(f"CUERPO ACTUAL:\n{cuerpo}")
    if contexto:
        prompt.append(f"CONTEXTO DE ADJUNTOS (solo lectura, no inventes más allá):\n{contexto}")
    return "\n\n".join(prompt)


def _parsear_respuesta(texto: str) -> dict[str, str] | None:
    crudo = str(texto or "")
    m = re.search(r"\{.*\}", crudo, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    return {"asunto": str(data.get("asunto") or "").strip(), "cuerpo": str(data.get("cuerpo") or "").strip()}


def _numeros(texto: str) -> set[str]:
    return set(re.findall(r"\d+", texto or ""))


class AsistenteRedaccion:
    """Pule Asunto/Cuerpo con IA y conserva una pila para el botón «Deshacer»."""

    def __init__(
        self,
        ejecutor: Callable[[str], str],
        *,
        lector_pdf: Callable[[str, int], str] | None = None,
    ):
        self._ejecutor = ejecutor
        self._lector_pdf = lector_pdf
        self._pila: list[dict[str, str]] = []

    @property
    def puede_deshacer(self) -> bool:
        return bool(self._pila)

    def pulir(
        self,
        borrador: dict[str, Any],
        *,
        leer_adjuntos: bool = False,
        adjuntos: list[str] | None = None,
    ) -> dict[str, Any]:
        asunto = str((borrador or {}).get("subject") or "").strip()
        cuerpo = str((borrador or {}).get("body") or "").strip()
        if not cuerpo:
            return {"ok": False, "error": "Escribe un borrador en el cuerpo antes de pulirlo."}

        contexto = {"texto": "", "archivos": [], "truncado": False}
        if leer_adjuntos and adjuntos:
            contexto = leer_contexto_adjuntos(adjuntos, lector_pdf=self._lector_pdf)

        try:
            respuesta = self._ejecutor(construir_prompt(asunto, cuerpo, contexto["texto"]))
        except Exception as exc:
            return {"ok": False, "error": f"El motor de IA no respondió ({type(exc).__name__})."}

        nuevo = _parsear_respuesta(respuesta)
        if not nuevo or not nuevo["cuerpo"]:
            return {"ok": False, "error": "La IA no devolvió una redacción utilizable. No se cambió nada."}

        fuente = " ".join([asunto, cuerpo, contexto["texto"]])
        inventados = _numeros(nuevo["asunto"] + " " + nuevo["cuerpo"]) - _numeros(fuente)
        if inventados:
            return {
                "ok": False,
                "error": "La IA añadió datos que no están en tu borrador (" + ", ".join(sorted(inventados)[:3]) + "). No se cambió nada.",
            }

        asunto_final = asunto or nuevo["asunto"]  # solo sugiere el asunto si estaba vacío
        self._pila.append({"subject": asunto, "body": cuerpo})
        return {
            "ok": True,
            "subject": asunto_final,
            "body": nuevo["cuerpo"],
            "asunto_sugerido": (not asunto) and bool(asunto_final),
            "puede_deshacer": True,
            "contexto": {"archivos": contexto["archivos"], "truncado": contexto["truncado"]},
        }

    def deshacer(self) -> dict[str, Any]:
        if not self._pila:
            return {"ok": False, "error": "No hay una redacción anterior para restaurar.", "puede_deshacer": False}
        previo = self._pila.pop()
        return {"ok": True, "subject": previo["subject"], "body": previo["body"], "puede_deshacer": bool(self._pila)}


class ControladorCorreo:
    """Traduce las acciones de la encuesta (JS) en respuestas para la página. Sin Qt, testeable.

    El gancho `al_confirmar` lo enchufa R4A.4 (cola). Este controlador jamás envía correos.
    """

    def __init__(
        self,
        asistente: AsistenteRedaccion,
        *,
        al_confirmar: Callable[[dict[str, Any]], Any] | None = None,
        cola: Any = None,
    ):
        self.asistente = asistente
        self.al_confirmar = al_confirmar
        self.cola = cola  # correo_cola.ColaCorreos (despachador simulado en esta fase)

    def _estado_cola(self) -> list[tuple[str, list[Any]]]:
        return [("cola", [self.cola.items_ui()])] if self.cola is not None else []

    def adjuntos_desde_rutas(self, rutas: list[str]) -> list[tuple[str, list[Any]]]:
        info = []
        for ruta in rutas or []:
            if os.path.isfile(ruta):
                info.append({"path": os.path.abspath(ruta), "name": os.path.basename(ruta), "size": os.path.getsize(ruta)})
        return [("adjuntos", [info])] if info else []

    def _toast_estado(self, id_: int, estado: str, detalle: str) -> tuple[str, list[Any]]:
        if estado == "enviado":
            return ("toast", ["Correo enviado", detalle or "El proveedor confirmó el envío.", "success"])
        if estado == "programado_en_nube":
            return ("toast", ["Programado en la nube", detalle or "Se enviará aunque la app esté cerrada.", "success"])
        if estado == "simulado":
            return ("toast", [f"Correo #{id_} simulado", "Modo simulado: no se envió ningún correo real.", "info"])
        if estado == "error":
            return ("toast", ["No se pudo enviar", detalle or "El proveedor rechazó el envío.", "error"])
        return ("toast", [f"Correo #{id_} en cola", detalle or "Pendiente de envío.", "info"])

    def manejar(self, d: dict[str, Any]) -> list[tuple[str, list[Any]]]:
        accion = d.get("a")
        if accion == "correo_pulir":
            r = self.asistente.pulir(d, leer_adjuntos=bool(d.get("leer_adjuntos")), adjuntos=list(d.get("adjuntos") or []))
            return [("pulido", [r])]
        if accion == "correo_deshacer":
            return [("deshecho", [self.asistente.deshacer()])]
        if accion == "correo_confirmar":
            import email_schema

            res = email_schema.validar_borrador_correo(d.get("payload"))
            if not res["ok"]:
                return [("errores", [res["errores"]])]
            if self.cola is not None:
                clave = d.get("clave_idempotencia")
                try:
                    if clave is None:
                        id_ = self.cola.confirmar(res["payload"])
                    else:
                        id_ = self.cola.confirmar(res["payload"], clave_idempotencia=clave)
                except ValueError:
                    return [("errores", [["La clave de confirmación no es válida."]])]
                est = self.cola.estado(id_) if hasattr(self.cola, "estado") else {}
                estado = est.get("estado", "pendiente")
                detalle = est.get("detalle", "")
                if estado == "error":
                    return [
                        *self._estado_cola(),
                        ("toast", ["No se pudo enviar", detalle or "El proveedor rechazó el envío.", "error"]),
                    ]
                return [
                    ("confirmado", []),
                    *self._estado_cola(),
                    self._toast_estado(id_, estado, detalle),
                ]
            if self.al_confirmar is not None:
                self.al_confirmar(res["payload"])
                return []
            return [("toast", ["Correo validado", "La cola de envío se activa en la siguiente fase."])]
        if accion == "correo_listo":
            return self._estado_cola()
        if accion == "correo_cancelar" and self.cola is not None:
            id_ = int(d.get("id", 0))
            if hasattr(self.cola, "cancelar_detalle"):
                r = self.cola.cancelar_detalle(id_)
                ok, detalle = bool(r.get("ok")), str(r.get("detalle") or "")
            else:
                ok, detalle = self.cola.cancelar(id_), ""
            extra = [] if ok else [("toast", ["No se pudo cancelar", detalle or "Solo se cancelan correos pendientes o programados."])]
            return [*self._estado_cola(), *extra]
        return []
