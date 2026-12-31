"""Puente Python <-> JS (PySide6 QWebEngineView + QWebChannel) para copilot_ui.html."""

from __future__ import annotations

from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from pathlib import Path
import queue
import re
import threading
from typing import Any

from PySide6.QtCore import QObject, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineScript, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMainWindow, QVBoxLayout

from .audio_capture import (
    AudioCapture,
    FUENTE_AMBOS,
    FUENTE_PC,
    normalizar_fuente_audio,
)
from .engine import consultar_copiloto_en_vivo, evaluar_intervencion_en_vivo, generar_guion
from .reglas_procesales import normalizar_jurisdiccion
from .schemas import EtapaAudiencia, GuionAudiencia, PreguntaTestigo
from .storage import (
    GEMMA_OS_CASOS_DIR,
    GEMMA_OS_RADICADOS_JSON,
    GUIONES_DIR,
    LAB_ROOT,
    cargar_guion,
    eliminar_guion,
    guardar_guion,
    listar_guiones,
    listar_pdfs_radicado,
    listar_radicados_gemma,
)
from .transcriber import DualTranscriber, MOTOR_LOCAL, normalizar_motor_transcripcion

HTML_UI_PATH = Path(__file__).resolve().parent / "ui" / "copilot_ui.html"
RESUMENES_DIR = LAB_ROOT / "data" / "resumenes"
_LOGGER = logging.getLogger(__name__)
_TAILWIND_CDN_TAG = '<script src="https://cdn.tailwindcss.com"></script>'


def _slug(texto: str) -> str:
    limpio = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(texto or "").strip()).strip("_")
    return limpio or "audiencia"


def _construir_resumen_ejecutivo(
    guion: GuionAudiencia | None,
    notas: list[dict[str, str]],
    alertas: list[dict[str, Any]],
) -> dict[str, Any]:
    titulo = guion.titulo if guion else "Audiencia sin guion"
    radicado = guion.radicado if guion else ""
    jurisdiccion = guion.jurisdiccion if guion else "civil"
    ahora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return {
        "titulo": titulo,
        "radicado": radicado,
        "jurisdiccion": jurisdiccion,
        "generado_en": ahora,
        "total_notas": len(notas),
        "total_alertas": len(alertas),
        "notas": list(notas),
        "alertas": list(alertas),
    }


def _resumen_a_markdown(resumen: dict[str, Any]) -> str:
    lineas = [
        f"# Resumen Ejecutivo — {resumen.get('titulo', 'Audiencia')}",
        "",
        f"- **Radicado:** {resumen.get('radicado') or 'No indicado'}",
        f"- **Jurisdicción:** {resumen.get('jurisdiccion', '').upper()}",
        f"- **Generado en:** {resumen.get('generado_en', '')}",
        f"- **Alertas detectadas:** {resumen.get('total_alertas', 0)}",
        f"- **Notas rápidas:** {resumen.get('total_notas', 0)}",
        "",
        "## Alertas en vivo",
    ]
    alertas = resumen.get("alertas") or []
    if not alertas:
        lineas.append("- Sin alertas registradas.")
    else:
        for a in alertas:
            tipo = str(a.get("tipo") or "").upper()
            causal = a.get("causal") or "Revisión"
            fund = a.get("fundamento") or ""
            detalle = a.get("frase_juez") or a.get("pregunta_sugerida") or a.get("explicacion") or ""
            lineas.append(f"- **[{tipo}] {causal}** ({fund}): {detalle}")

    lineas.append("")
    lineas.append("## Notas rápidas")
    notas = resumen.get("notas") or []
    if not notas:
        lineas.append("- Sin notas registradas.")
    else:
        for n in notas:
            lineas.append(f"- `{n.get('etapa', 'General')}`: {n.get('texto', '')}")

    lineas.append("")
    return "\n".join(lineas)


def _inferir_jurisdiccion(clase: str, despacho: str) -> str:
    blob = f"{clase} {despacho}".lower()
    if "familia" in blob or "apoyo" in blob or "suces" in blob or "aliment" in blob:
        return "familia"
    if "penal" in blob or "garant" in blob or "906" in blob or "fiscal" in blob:
        return "penal"
    if "laboral" in blob or "trabajo" in blob or "seguridad social" in blob:
        return "laboral"
    return "civil"


class CopilotWebBridge(QObject):
    """Expone storage.py y engine.py al frontend HTML vía QWebChannel."""

    ROLES_SALA: tuple[str, ...] = ("Juez", "Testigo", "Contraparte", "Tú")
    MAX_HISTORIAL_SALA: int = 15
    VOCES_VALIDAS: tuple[str, ...] = (
        "Sin asignar",
        "Voz 1",
        "Voz 2",
        "Voz 3",
        "Micrófono (Tú)",
    )
    _ETIQUETAS_ROL: dict[str, str] = {
        "Juez": "[JUEZ]",
        "Testigo": "[TESTIGO]",
        "Contraparte": "[CONTRAPARTE]",
        "Tú": "[TÚ]",
    }

    solicitar_modo_ventana = Signal(str)
    solicitar_mover_ventana = Signal(int, int)
    solicitar_alto_vivo = Signal(bool)
    solicitar_estado_vivo = Signal(str)
    transcripcion_recibida = Signal(str)
    audio_estado_cambiado = Signal(str)

    def __init__(
        self,
        *,
        guiones_dir: Path | None = None,
        resumenes_dir: Path | None = None,
        radicados_path: Path | None = None,
        casos_dir: Path | None = None,
        api_key: str | None = None,
        audio_capture: AudioCapture | None = None,
        transcriber: DualTranscriber | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.guiones_dir = Path(guiones_dir) if guiones_dir is not None else GUIONES_DIR
        self.resumenes_dir = Path(resumenes_dir) if resumenes_dir is not None else RESUMENES_DIR
        self.radicados_path = (
            Path(radicados_path) if radicados_path is not None else GEMMA_OS_RADICADOS_JSON
        )
        self.casos_dir = Path(casos_dir) if casos_dir is not None else GEMMA_OS_CASOS_DIR
        self._api_key = api_key

        self.guion_actual: GuionAudiencia | None = None
        self.historial_notas: list[dict[str, str]] = []
        self.historial_alertas: list[dict[str, Any]] = []
        self.ajustes_en_vivo: list[dict[str, Any]] = []
        self.mapa_voces: dict[str, str] = {}
        self.historial_por_rol: dict[str, list[dict[str, str]]] = {
            r: [] for r in self.ROLES_SALA
        }
        self.historial_sala: list[dict[str, str]] = []
        self.historial_consultas: list[dict[str, Any]] = []
        self.hablante_activo: str = ""
        self._etapa_actual_idx: int = 0
        self._etapa_actual_nombre: str = ""

        # Audio en vivo (solo RAM)
        self._audio_queue: queue.Queue[tuple[bytes, str, bool] | None] = queue.Queue(maxsize=12)
        self._audio_worker: threading.Thread | None = None
        self._audio_worker_stop = threading.Event()
        self._ultimo_aviso_voz: dict[str, bool] = {}

        self.transcriber = transcriber if transcriber is not None else DualTranscriber(
            motor_inicial=MOTOR_LOCAL,
            api_key=self._api_key,
            on_estado=self._on_estado_audio,
        )
        self.audio_capture = audio_capture if audio_capture is not None else AudioCapture(
            on_segmento=self._on_segmento_audio,
            on_actividad=self._on_actividad_audio,
            on_estado=self._on_estado_audio,
        )
        self._audio_fuente = FUENTE_PC
        self._audio_estado = "detenido"
        self._audio_mensaje = ""
        self._audio_tiene_voz = False
        self._audio_nivel = 0.0

    def _normalizar_rol_sala(self, rol: str) -> str:
        limpio = str(rol or "").strip().lower()
        if not limpio:
            return ""
        if "juez" in limpio or "jueza" in limpio or "despacho" in limpio:
            return "Juez"
        if "testigo" in limpio or "perito" in limpio or "declarant" in limpio:
            return "Testigo"
        if "contraparte" in limpio or "fiscal" in limpio or "opositor" in limpio:
            return "Contraparte"
        if limpio in ("tú", "tu", "yo", "mic") or "micrófono" in limpio or "microfono" in limpio:
            return "Tú"
        return ""

    def _normalizar_voz(self, voz_id: str) -> str:
        limpio = str(voz_id or "").strip()
        if not limpio or limpio.lower() == "sin asignar":
            return "Sin asignar"
        for opcion in self.VOCES_VALIDAS:
            if opcion.lower() == limpio.lower():
                return opcion
        return ""

    def _rol_por_voz(self) -> dict[str, str]:
        return {v: r for r, v in self.mapa_voces.items()}

    def _ultima_por_rol(self) -> dict[str, dict[str, str] | None]:
        return {
            r: (self.historial_por_rol[r][-1] if self.historial_por_rol[r] else None)
            for r in self.ROLES_SALA
        }

    @Slot(str, str, result=str)
    def asignar_voz_rol(self, voz_id: str, rol: str) -> str:
        """Asigna 1-a-1 una huella de voz a un rol de sala (en RAM)."""
        rol_norm = self._normalizar_rol_sala(rol)
        if not rol_norm:
            return self._err(f"Rol de sala inválido: {rol}")
        voz_norm = self._normalizar_voz(voz_id)
        if not voz_norm:
            return self._err(f"Huella de voz inválida: {voz_id}")

        if voz_norm == "Sin asignar":
            self.mapa_voces.pop(rol_norm, None)
        else:
            # Mapeo estricto 1-a-1: quitar esta voz de cualquier otra tarjeta
            for otro_rol in [r for r, v in self.mapa_voces.items() if v == voz_norm]:
                self.mapa_voces.pop(otro_rol, None)
            self.mapa_voces[rol_norm] = voz_norm

        return self._ok(
            rol=rol_norm,
            voz_id=voz_norm,
            mapa_voces=dict(self.mapa_voces),
            rol_por_voz=self._rol_por_voz(),
        )

    @Slot(str, result=str)
    def seleccionar_hablante(self, rol: str) -> str:
        """Establece el hablante activo en el tablero de sala (en RAM)."""
        rol_norm = self._normalizar_rol_sala(rol)
        if not rol_norm:
            return self._err(f"Rol de sala inválido: {rol}")
        self.hablante_activo = rol_norm
        return self._ok(hablante_activo=self.hablante_activo)

    @Slot(result=str)
    def obtener_estado_sala(self) -> str:
        """Devuelve el estado efímero en RAM del tablero de 4 tarjetas."""
        return self._ok(
            roles=list(self.ROLES_SALA),
            mapa_voces=dict(self.mapa_voces),
            rol_por_voz=self._rol_por_voz(),
            hablante_activo=self.hablante_activo,
            ultima_por_rol=self._ultima_por_rol(),
        )

    def _ok(self, **extra: Any) -> str:
        payload: dict[str, Any] = {"ok": True}
        payload.update(extra)
        return json.dumps(payload, ensure_ascii=False)

    def _err(self, mensaje: str) -> str:
        return json.dumps({"ok": False, "error": str(mensaje)}, ensure_ascii=False)

    @Slot(result=str)
    def listar_radicados(self) -> str:
        """Lista radicados de GEMMA OS (solo lectura) junto con sus PDFs."""
        radicados = listar_radicados_gemma(radicados_path=self.radicados_path)
        items: list[dict[str, Any]] = []
        for r in radicados:
            pdfs = [
                {"nombre": p.name, "ruta": str(p)}
                for p in listar_pdfs_radicado(r["radicado"], casos_dir=self.casos_dir)
            ]
            items.append(
                {
                    **r,
                    "jurisdiccion": _inferir_jurisdiccion(r.get("clase", ""), r.get("despacho", "")),
                    "pdfs": pdfs,
                }
            )
        return self._ok(radicados=items)

    @Slot(str, result=str)
    def listar_pdfs(self, radicado: str) -> str:
        """Lista PDFs existentes de un radicado (solo lectura)."""
        pdfs = [
            {"nombre": p.name, "ruta": str(p)}
            for p in listar_pdfs_radicado(radicado, casos_dir=self.casos_dir)
        ]
        return self._ok(radicado=radicado, pdfs=pdfs)

    @Slot(result=str)
    def seleccionar_pdfs_locales(self) -> str:
        """Abre un selector nativo de archivos PDF (solo lectura) y devuelve sus rutas reales."""
        try:
            rutas_raw, _ = QFileDialog.getOpenFileNames(
                None,
                "Seleccionar documentos PDF",
                "",
                "Documentos PDF (*.pdf)",
            )
            rutas: list[str] = []
            vistos: set[str] = set()
            for r in rutas_raw or []:
                limpio = str(r or "").strip()
                if limpio and limpio not in vistos:
                    vistos.add(limpio)
                    rutas.append(limpio)
            return self._ok(
                rutas=rutas,
                pdfs=[{"nombre": Path(r).name, "ruta": r} for r in rutas],
            )
        except Exception as exc:
            return self._err(str(exc))

    @Slot(result=str)
    def listar_guiones(self) -> str:
        """Lista guiones guardados en data/guiones/."""
        guiones = [g.to_dict() for g in listar_guiones(base_dir=self.guiones_dir)]
        return self._ok(guiones=guiones)

    @Slot(str, result=str)
    def abrir_guion(self, guion_id: str) -> str:
        """Abre un guion guardado por ID y lo establece como guion actual."""
        try:
            guion = cargar_guion(guion_id, base_dir=self.guiones_dir)
        except Exception as exc:
            return self._err(str(exc))
        self.guion_actual = guion
        return self._ok(guion=guion.to_dict())

    @Slot(str, result=str)
    def generar_guion(self, payload_json: str) -> str:
        """Genera un guion real con engine.generar_guion y lo mantiene en memoria."""
        try:
            data = json.loads(payload_json or "{}")
            jurisdiccion = normalizar_jurisdiccion(str(data.get("jurisdiccion") or "civil"))
            titulo = str(data.get("titulo") or f"Audiencia {jurisdiccion.capitalize()}").strip()
            rol = str(data.get("rol_procesal") or "Apoderado").strip()
            radicado = str(data.get("radicado") or "").strip()
            hechos = str(data.get("hechos") or "").strip()
            testigos = [str(t).strip() for t in (data.get("testigos") or []) if str(t).strip()]
            rutas_pdf = [str(p).strip() for p in (data.get("rutas_pdf") or []) if str(p).strip()]

            guion = generar_guion(
                titulo=titulo,
                jurisdiccion=jurisdiccion,
                rol_procesal=rol,
                radicado=radicado,
                hechos=hechos,
                testigos=testigos,
                rutas_pdf=rutas_pdf,
                api_key=self._api_key,
            )
            self.guion_actual = guion
            return self._ok(guion=guion.to_dict())
        except Exception as exc:
            return self._err(str(exc))

    @Slot(str, result=str)
    def guardar_guion(self, payload_json: str) -> str:
        """Guarda un guion editado o el guion actual en data/guiones/."""
        try:
            data = json.loads(payload_json or "{}") if payload_json else {}
            if isinstance(data, dict) and data.get("titulo"):
                # Normalizar etapas si vienen desde el editor HTML
                if "etapas" in data and isinstance(data["etapas"], list):
                    etapas_norm = []
                    for idx, e in enumerate(data["etapas"], start=1):
                        if not isinstance(e, dict):
                            continue
                        preguntas_raw = e.get("preguntas") or []
                        preguntas = [
                            PreguntaTestigo.from_dict(p)
                            for p in preguntas_raw
                            if isinstance(p, dict) and str(p.get("texto") or "").strip()
                        ]
                        etapas_norm.append(
                            EtapaAudiencia(
                                orden=int(e.get("orden") or idx),
                                nombre=str(e.get("nombre") or f"Etapa {idx}").strip(),
                                objetivo=str(e.get("objetivo") or "").strip(),
                                turno_principal=str(e.get("turno_principal") or "Juez").strip(),
                                fundamento=str(e.get("fundamento") or "").strip(),
                                duracion_min=int(e.get("duracion_min") or 10),
                                intervencion_sugerida=str(e.get("intervencion_sugerida") or "").strip(),
                                preguntas=preguntas,
                                notas=str(e.get("notas") or "").strip(),
                            ).to_dict()
                        )
                    data["etapas"] = etapas_norm
                if "jurisdiccion" in data:
                    data["jurisdiccion"] = normalizar_jurisdiccion(str(data["jurisdiccion"]))
                guion = GuionAudiencia.from_dict(data)
            elif self.guion_actual is not None:
                guion = self.guion_actual
            else:
                return self._err("No hay guion cargado para guardar.")

            ruta = guardar_guion(guion, base_dir=self.guiones_dir)
            self.guion_actual = guion
            return self._ok(guion_id=guion.guion_id, ruta=str(ruta), guion=guion.to_dict())
        except Exception as exc:
            return self._err(str(exc))

    @Slot(str, result=str)
    def eliminar_guion(self, guion_id: str) -> str:
        """Elimina un guion local de data/guiones/."""
        try:
            eliminado = eliminar_guion(guion_id, base_dir=self.guiones_dir)
            if eliminado and self.guion_actual and self.guion_actual.guion_id == guion_id:
                self.guion_actual = None
            return self._ok(eliminado=eliminado, guion_id=guion_id)
        except Exception as exc:
            return self._err(str(exc))

    @Slot(str, result=str)
    def evaluar_nota_rapida(self, payload_json: str) -> str:
        """Evalúa una nota rápida o intervención en vivo con evaluar_intervencion_en_vivo."""
        try:
            data = json.loads(payload_json or "{}")
            texto = str(data.get("texto") or "").strip()
            etapa = str(data.get("etapa") or "Audiencia en curso").strip()
            jur = str(
                data.get("jurisdiccion")
                or (self.guion_actual.jurisdiccion if self.guion_actual else "civil")
            )
            if not texto:
                return self._err("Escribe una nota o intervención para evaluar.")

            voz_raw = str(data.get("voz_id") or "").strip()
            voz_norm = self._normalizar_voz(voz_raw) if voz_raw else ""
            if voz_norm == "Sin asignar":
                voz_norm = ""

            rol_por_voz = self._rol_por_voz()
            rol_resuelto = ""
            if voz_norm and voz_norm in rol_por_voz:
                rol_resuelto = rol_por_voz[voz_norm]
            elif data.get("rol_interviniente"):
                rol_resuelto = self._normalizar_rol_sala(str(data.get("rol_interviniente")))
            elif self.hablante_activo:
                rol_resuelto = self.hablante_activo

            etiqueta = self._ETIQUETAS_ROL.get(rol_resuelto, "")
            if etiqueta and not texto.upper().startswith(etiqueta):
                nota_etiquetada = f"{etiqueta} {texto}"
            else:
                nota_etiquetada = texto

            ahora = datetime.now(timezone.utc).isoformat(timespec="seconds")
            entrada = {
                "hora": ahora,
                "etapa": etapa,
                "texto": nota_etiquetada,
                "texto_limpio": texto,
                "rol": rol_resuelto,
                "voz_id": voz_norm or (self.mapa_voces.get(rol_resuelto, "") if rol_resuelto else ""),
            }
            self.historial_notas.append(entrada)
            if rol_resuelto in self.historial_por_rol:
                self.historial_por_rol[rol_resuelto].append(entrada)

            historial_previo = list(self.historial_sala)
            self.historial_sala.append(
                {
                    "hora": ahora,
                    "etapa": etapa,
                    "rol": rol_resuelto or "Sala",
                    "texto": texto,
                }
            )
            if len(self.historial_sala) > self.MAX_HISTORIAL_SALA:
                self.historial_sala = self.historial_sala[-self.MAX_HISTORIAL_SALA :]

            resultado = evaluar_intervencion_en_vivo(
                guion=self.guion_actual,
                etapa_actual=etapa,
                texto_evento=texto,
                jurisdiccion=jur,
                rol_interviniente=rol_resuelto,
                historial_sala=historial_previo,
                api_key=self._api_key,
            )
            if resultado.get("hay_objecion") or resultado.get("hay_reajuste"):
                self.historial_alertas.append(dict(resultado))
                es_obj = bool(resultado.get("hay_objecion"))
                ajuste = {
                    "hora": ahora,
                    "etapa": etapa,
                    "rol": rol_resuelto,
                    "etiqueta": etiqueta,
                    "tipo": "objecion" if es_obj else "reajuste",
                    "causal": str(
                        resultado.get("causal") or ("Objeción" if es_obj else "Reajuste")
                    ).strip(),
                    "fundamento": str(resultado.get("fundamento") or "").strip(),
                    "texto_principal": str(
                        resultado.get("frase_juez")
                        if es_obj
                        else (resultado.get("pregunta_sugerida") or resultado.get("explicacion") or "")
                    ).strip(),
                    "explicacion": str(resultado.get("explicacion") or "").strip(),
                    "frase_origen": texto,
                    "origen": str(resultado.get("origen") or "offline"),
                    "detalle_error": str(resultado.get("detalle_error") or "").strip(),
                }
                self.ajustes_en_vivo.insert(0, ajuste)
            return self._ok(
                resultado=resultado,
                rol_interviniente=rol_resuelto,
                voz_id=entrada["voz_id"],
                etiqueta=etiqueta,
                nota_etiquetada=nota_etiquetada,
                ultima_por_rol=self._ultima_por_rol(),
                ajustes_en_vivo=list(self.ajustes_en_vivo),
                total_alertas=len(self.historial_alertas),
                total_notas=len(self.historial_notas),
                historial_sala_count=len(self.historial_sala),
            )
        except Exception as exc:
            return self._err(str(exc))

    def _etapa_activa_para_consulta(self) -> EtapaAudiencia | str:
        if self.guion_actual is not None and self.guion_actual.etapas:
            idx = max(0, min(self._etapa_actual_idx, len(self.guion_actual.etapas) - 1))
            return self.guion_actual.etapas[idx]
        if self._etapa_actual_nombre:
            return self._etapa_actual_nombre
        if self.historial_sala:
            return self.historial_sala[-1].get("etapa") or "Audiencia en curso"
        return "Audiencia en curso"

    @Slot(str, result=str)
    def consultar_copiloto(self, pregunta: str) -> str:
        """Consulta directa al copiloto en RAM sin ensuciar las tarjetas de rol de Sala."""
        try:
            limpia = str(pregunta or "").strip()
            if limpia.startswith("?"):
                limpia = limpia[1:].strip()
            if not limpia:
                return self._err("Escribe una pregunta para consultar al copiloto.")

            etapa_activa = self._etapa_activa_para_consulta()
            etapa_nombre = (
                etapa_activa.nombre if isinstance(etapa_activa, EtapaAudiencia) else str(etapa_activa)
            )
            jur = self.guion_actual.jurisdiccion if self.guion_actual else "civil"
            resultado = consultar_copiloto_en_vivo(
                guion=self.guion_actual,
                etapa_actual=etapa_activa,
                pregunta_usuario=limpia,
                jurisdiccion=jur,
                historial_sala=list(self.historial_sala),
                api_key=self._api_key,
            )
            ahora = datetime.now(timezone.utc).isoformat(timespec="seconds")
            registro = {
                "hora": ahora,
                "etapa": etapa_nombre,
                "pregunta": limpia,
                "respuesta": str(resultado.get("respuesta") or ""),
                "fundamento_normativo": str(resultado.get("fundamento_normativo") or ""),
                "frase_sugerida": str(resultado.get("frase_sugerida") or ""),
                "origen": str(resultado.get("origen") or "offline"),
                "detalle_error": str(resultado.get("detalle_error") or "").strip(),
            }
            self.historial_consultas.append(registro)
            return self._ok(
                pregunta=limpia,
                etapa=etapa_nombre,
                respuesta=registro["respuesta"],
                fundamento_normativo=registro["fundamento_normativo"],
                frase_sugerida=registro["frase_sugerida"],
                origen=registro["origen"],
                detalle_error=registro["detalle_error"],
                resultado=resultado,
                total_consultas=len(self.historial_consultas),
            )
        except Exception as exc:
            return self._err(str(exc))

    @Slot(int, result=str)
    def obtener_guion_etapa(self, indice: int = 0) -> str:
        """Devuelve la etapa activa del guion cargado y los ajustes en vivo en RAM."""
        if self.guion_actual is None or not self.guion_actual.etapas:
            return self._ok(
                tiene_guion=False,
                titulo_guion="Guion por defecto",
                radicado="",
                indice=0,
                total_etapas=0,
                etapa=None,
                ajustes_en_vivo=list(self.ajustes_en_vivo),
            )
        etapas = self.guion_actual.etapas
        idx = max(0, min(int(indice or 0), len(etapas) - 1))
        self._etapa_actual_idx = idx
        self._etapa_actual_nombre = etapas[idx].nombre
        return self._ok(
            tiene_guion=True,
            titulo_guion=self.guion_actual.titulo,
            radicado=self.guion_actual.radicado,
            indice=idx,
            total_etapas=len(etapas),
            etapa=etapas[idx].to_dict(),
            ajustes_en_vivo=list(self.ajustes_en_vivo),
        )

    @Slot(result=str)
    def obtener_ajustes_en_vivo(self) -> str:
        """Devuelve las repreguntas, reajustes y objeciones detectadas en vivo en RAM."""
        return self._ok(
            ajustes_en_vivo=list(self.ajustes_en_vivo),
            total=len(self.ajustes_en_vivo),
        )

    @Slot(result=str)
    def cerrar_efimero(self) -> str:
        """Detiene audio y purga notas, alertas, voces e historial de sala en RAM."""
        self._detener_pipeline_audio()
        self.historial_notas.clear()
        self.historial_alertas.clear()
        self.ajustes_en_vivo.clear()
        self.mapa_voces.clear()
        self.historial_por_rol = {r: [] for r in self.ROLES_SALA}
        self.historial_sala.clear()
        self.historial_consultas.clear()
        self.hablante_activo = ""
        self._etapa_actual_idx = 0
        self._etapa_actual_nombre = ""
        self._ultimo_aviso_voz.clear()
        return self._ok(
            notas=0,
            alertas=0,
            ajustes_en_vivo=[],
            mapa_voces={},
            historial_sala_count=0,
            total_consultas=0,
            audio_activo=False,
            mensaje="Sesión efímera cerrada. Audio detenido y memoria RAM purgada sin rastros.",
        )

    def _emitir_estado_audio(self) -> None:
        payload = {
            "activo": self.audio_capture.activo,
            "pausado": self.audio_capture.pausado,
            "tiene_voz": self._audio_tiene_voz,
            "nivel": round(float(self._audio_nivel), 4),
            "fuente": self._audio_fuente,
            "motor": self.transcriber.motor,
            "estado": self._audio_estado,
            "mensaje": self._audio_mensaje,
        }
        self.audio_estado_cambiado.emit(json.dumps(payload, ensure_ascii=False))

    def _on_estado_audio(self, estado: str, mensaje: str) -> None:
        self._audio_estado = str(estado or "")
        self._audio_mensaje = str(mensaje or "")
        self._emitir_estado_audio()

    def _on_actividad_audio(self, tiene_voz: bool, nivel_rms: float) -> None:
        cambio = (bool(tiene_voz) != self._audio_tiene_voz)
        self._audio_tiene_voz = bool(tiene_voz)
        self._audio_nivel = float(nivel_rms)
        if cambio:
            self._emitir_estado_audio()

    def _on_segmento_audio(self, pcm_bytes: bytes, voz_id: str, es_microfono: bool) -> None:
        if not pcm_bytes:
            return
        try:
            self._audio_queue.put_nowait((pcm_bytes, voz_id, es_microfono))
        except queue.Full:
            # Descartar el segmento más antiguo para evitar latencia acumulada en RAM
            try:
                self._audio_queue.get_nowait()
                self._audio_queue.put_nowait((pcm_bytes, voz_id, es_microfono))
            except Exception:
                pass

    def _asegurar_worker_audio(self) -> None:
        if self._audio_worker is not None and self._audio_worker.is_alive():
            return
        self._audio_worker_stop.clear()
        self._audio_worker = threading.Thread(
            target=self._bucle_transcripcion,
            name="gemma-transcriber-worker",
            daemon=True,
        )
        self._audio_worker.start()

    def _bucle_transcripcion(self) -> None:
        while not self._audio_worker_stop.is_set():
            try:
                item = self._audio_queue.get(timeout=0.3)
            except queue.Empty:
                continue
            if item is None:
                break
            pcm_bytes, voz_id, es_microfono = item
            if self._audio_worker_stop.is_set():
                break
            texto, origen = self.transcriber.transcribir(pcm_bytes)
            texto = str(texto or "").strip()
            if not texto:
                continue
            payload = {
                "texto": texto,
                "voz_id": voz_id,
                "es_microfono": bool(es_microfono),
                "motor": self.transcriber.motor,
                "origen": origen,
            }
            self.transcripcion_recibida.emit(json.dumps(payload, ensure_ascii=False))

    def _vaciar_cola_audio(self) -> None:
        while True:
            try:
                self._audio_queue.get_nowait()
            except queue.Empty:
                break

    def _detener_pipeline_audio(self) -> None:
        self._audio_worker_stop.set()
        self.audio_capture.detener()
        self._vaciar_cola_audio()
        try:
            self._audio_queue.put_nowait(None)
        except Exception:
            pass
        if self._audio_worker is not None and self._audio_worker.is_alive():
            self._audio_worker.join(timeout=1.0)
        self._audio_worker = None
        self._audio_tiene_voz = False
        self._audio_nivel = 0.0
        self._audio_estado = "detenido"
        self._audio_mensaje = "Captura detenida."
        self._emitir_estado_audio()

    def resolver_rol_para_voz(self, voz_id: str) -> tuple[str, str]:
        """Resuelve voz_id -> rol con mapeo 1-a-1; devuelve (rol, aviso_si_sin_asignar)."""
        voz_norm = self._normalizar_voz(voz_id)
        if voz_norm == "Sin asignar":
            voz_norm = ""
        rol_por_voz = self._rol_por_voz()
        if voz_norm and voz_norm in rol_por_voz:
            return rol_por_voz[voz_norm], ""
        aviso = ""
        if voz_norm and voz_norm != "Micrófono (Tú)":
            aviso = f"Detectada {voz_norm} — asígnala en Sala"
        elif voz_norm == "Micrófono (Tú)" and "Tú" in self.ROLES_SALA:
            return "Tú", ""
        return self.hablante_activo, aviso

    @Slot(str, str, result=str)
    def iniciar_audio(self, fuente: str, motor: str) -> str:
        """Inicia la captura de audio en vivo y fija el motor de transcripción."""
        self._audio_fuente = normalizar_fuente_audio(fuente)
        motor_norm = self.transcriber.set_motor(motor)
        self._asegurar_worker_audio()
        self.audio_capture.iniciar(fuente=self._audio_fuente)
        self._emitir_estado_audio()
        return self._ok(
            fuente=self._audio_fuente,
            motor=motor_norm,
            activo=self.audio_capture.activo,
            pausado=self.audio_capture.pausado,
        )

    @Slot(str, result=str)
    def cambiar_fuente_audio(self, fuente: str) -> str:
        self._audio_fuente = normalizar_fuente_audio(fuente)
        self._asegurar_worker_audio()
        self.audio_capture.cambiar_fuente(self._audio_fuente)
        self._emitir_estado_audio()
        return self._ok(
            fuente=self._audio_fuente,
            activo=self.audio_capture.activo,
            pausado=self.audio_capture.pausado,
        )

    @Slot(str, result=str)
    def cambiar_motor_audio(self, motor: str) -> str:
        motor_norm = self.transcriber.set_motor(motor)
        self._emitir_estado_audio()
        return self._ok(motor=motor_norm)

    @Slot(bool, result=str)
    def pausar_reanudar_audio(self, pausado: bool) -> str:
        if pausado:
            self.audio_capture.pausar()
        else:
            self._asegurar_worker_audio()
            self.audio_capture.reanudar()
        self._emitir_estado_audio()
        return self._ok(
            pausado=self.audio_capture.pausado,
            activo=self.audio_capture.activo,
        )

    @Slot(result=str)
    def detener_audio(self) -> str:
        self._detener_pipeline_audio()
        return self._ok(activo=False, pausado=False)

    @Slot(str, str, str, result=str)
    def procesar_transcripcion(self, texto: str, voz_id: str, etapa: str = "") -> str:
        """Evalúa una transcripción recibida, resuelve su rol y actualiza la sala."""
        rol_resuelto, aviso_voz = self.resolver_rol_para_voz(voz_id)
        if rol_resuelto:
            self.hablante_activo = rol_resuelto
        payload = json.dumps(
            {
                "texto": texto,
                "etapa": etapa or "Audiencia en curso",
                "jurisdiccion": self.guion_actual.jurisdiccion if self.guion_actual else "civil",
                "voz_id": voz_id,
                "rol_interviniente": rol_resuelto,
            },
            ensure_ascii=False,
        )
        raw = self.evaluar_nota_rapida(payload)
        try:
            res = json.loads(raw)
        except Exception:
            return raw
        if res.get("ok"):
            res["aviso_voz"] = aviso_voz
            res["hablante_activo"] = self.hablante_activo
        return json.dumps(res, ensure_ascii=False)

    @Slot(str, result=str)
    def guardar_resumen(self, payload_json: str = "") -> str:
        """Guarda explícitamente el resumen ejecutivo en gemma-lab/data/resumenes/."""
        try:
            if payload_json:
                extra = json.loads(payload_json)
                if isinstance(extra, dict) and extra.get("radicado") and self.guion_actual:
                    self.guion_actual.radicado = str(extra["radicado"]).strip()

            self.resumenes_dir.mkdir(parents=True, exist_ok=True)
            resumen = _construir_resumen_ejecutivo(
                self.guion_actual,
                self.historial_notas,
                self.historial_alertas,
            )
            sello = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            base = f"resumen_{_slug(resumen.get('radicado') or resumen.get('titulo'))}_{sello}"
            ruta_json = self.resumenes_dir / f"{base}.json"
            ruta_md = self.resumenes_dir / f"{base}.md"
            ruta_json.write_text(json.dumps(resumen, ensure_ascii=False, indent=2), encoding="utf-8")
            ruta_md.write_text(_resumen_a_markdown(resumen), encoding="utf-8")
            return self._ok(
                ruta_json=str(ruta_json),
                ruta_md=str(ruta_md),
                resumen=resumen,
            )
        except Exception as exc:
            return self._err(str(exc))

    @Slot(str, result=str)
    def cambiar_modo_ventana(self, modo: str) -> str:
        modo_limpio = str(modo or "menu").strip().lower()
        if modo_limpio not in ("menu", "guion", "vivo"):
            modo_limpio = "menu"
        if modo_limpio != "vivo":
            self._detener_pipeline_audio()
        self.solicitar_modo_ventana.emit(modo_limpio)
        return self._ok(modo=modo_limpio)

    @Slot(int, int)
    def mover_ventana(self, dx: int, dy: int) -> None:
        self.solicitar_mover_ventana.emit(int(dx), int(dy))

    @Slot(bool, result=str)
    def ajustar_altura_vivo(self, expandido: bool) -> str:
        self.solicitar_alto_vivo.emit(bool(expandido))
        return self._ok(expandido=bool(expandido))

    @Slot(str, result=str)
    def ajustar_modo_altura_vivo(self, modo_altura: str) -> str:
        modo = str(modo_altura or "compacto").strip().lower()
        if modo not in ("compacto", "expandido", "sala", "guion"):
            modo = "compacto"
        self.solicitar_estado_vivo.emit(modo)
        return self._ok(modo_altura=modo)


_ADAPTADOR_JS = r"""
(function () {
  if (window.__gemmaBridgeInstalled) return;
  window.__gemmaBridgeInstalled = true;

  const LIVE_STYLE = document.createElement('style');
  LIVE_STYLE.textContent = `
    body.desktop-live-mode {
      background: #0F1420 !important;
      overflow: hidden !important;
      margin: 0 !important;
      padding: 0 !important;
      width: 100% !important;
      box-sizing: border-box !important;
    }
    body.desktop-live-mode > header,
    body.desktop-live-mode #view-menu,
    body.desktop-live-mode #view-guion,
    body.desktop-live-mode #view-vivo > div:not(:first-child),
    body.desktop-live-mode #view-vivo > div:first-child > :not(#floating-island) {
      display: none !important;
    }
    body.desktop-live-mode #floating-island,
    body.desktop-live-mode #island-card {
      display: block !important;
      visibility: visible !important;
    }
    body.desktop-live-mode #island-note-panel:not(.hidden),
    body.desktop-live-mode #island-expansion:not(.hidden) {
      display: block !important;
      visibility: visible !important;
    }
    body.desktop-live-mode #island-expansion {
      max-height: 210px !important;
      overflow-y: auto !important;
    }
    body.desktop-live-mode #finish-modal:not(.hidden) {
      display: flex !important;
      align-items: center !important;
      justify-content: center !important;
      padding: 8px !important;
    }
    body.desktop-live-mode #finish-modal > div {
      max-height: 324px !important;
      overflow-y: auto !important;
      padding: 16px !important;
      max-width: 100% !important;
    }
    body.desktop-live-mode > main {
      padding: 0 !important;
      margin: 0 !important;
      width: 100% !important;
      max-width: 100% !important;
      box-sizing: border-box !important;
    }
    body.desktop-live-mode #view-vivo {
      margin: 0 !important;
      padding: 0 !important;
      width: 100% !important;
      max-width: 100% !important;
      box-sizing: border-box !important;
      gap: 0 !important;
    }
    body.desktop-live-mode #view-vivo > div:first-child {
      min-height: 0 !important;
      background: #0F1420 !important;
      border: none !important;
      box-shadow: none !important;
      border-radius: 0 !important;
      margin: 0 !important;
      padding: 6px !important;
      width: 100% !important;
      max-width: 100% !important;
      box-sizing: border-box !important;
    }
    body.desktop-live-mode #floating-island {
      position: relative !important;
      top: 0 !important;
      left: 0 !important;
      transform: none !important;
      width: 100% !important;
      max-width: 100% !important;
      padding: 0 !important;
      margin: 0 !important;
      box-sizing: border-box !important;
    }
    body.desktop-live-mode #island-drag-handle {
      flex-wrap: nowrap !important;
      gap: 6px !important;
      padding: 6px 10px !important;
      width: 100% !important;
      min-width: 0 !important;
      box-sizing: border-box !important;
    }
    body.desktop-live-mode #island-drag-handle > div:first-child,
    body.desktop-live-mode #island-drag-handle > div:nth-child(3) {
      flex-shrink: 0 !important;
      gap: 6px !important;
    }
    body.desktop-live-mode #island-drag-handle > div:nth-child(2) {
      flex: 1 1 auto !important;
      min-width: 0 !important;
      justify-content: center !important;
    }
    body.desktop-live-mode #live-stage-label {
      min-width: 0 !important;
      max-width: 100% !important;
      overflow: hidden !important;
      text-overflow: ellipsis !important;
      white-space: nowrap !important;
    }
    body.desktop-live-mode #btn-island-menu {
      flex-shrink: 0 !important;
      white-space: nowrap !important;
    }
    body.desktop-live-mode .gemma-glass,
    body.desktop-live-mode #island-card,
    body.desktop-live-mode #finish-modal,
    body.desktop-live-mode #toast-container > div {
      backdrop-filter: none !important;
      -webkit-backdrop-filter: none !important;
      filter: none !important;
      background: #0F1420 !important;
      border-color: #1F2937 !important;
    }
    body.desktop-live-mode #island-card {
      box-shadow: none !important;
      transition: none !important;
    }
    body.desktop-live-mode .animate-pulse-soft,
    body.desktop-live-mode .animate-view {
      animation: none !important;
    }
    #sala-board {
      background: #0F1420;
      border-top: 1px solid #1F2937;
      padding: 10px 12px 12px;
      box-sizing: border-box;
    }
    #sala-board.hidden {
      display: none !important;
    }
    .sala-grid {
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 10px;
    }
    .sala-card {
      background: #141B2B;
      border: 1px solid #263148;
      border-radius: 12px;
      padding: 10px 12px;
      cursor: pointer;
      display: flex;
      flex-direction: column;
      gap: 8px;
      min-height: 118px;
      box-sizing: border-box;
    }
    .sala-card:hover {
      border-color: #3B4C6B;
    }
    .sala-card.is-active {
      border-color: #10B981 !important;
      background: #13222A;
    }
    .sala-badge-hablando {
      display: none;
      font-size: 10px;
      font-weight: 600;
      color: #6EE7B7;
      background: rgba(16, 185, 129, 0.16);
      border: 1px solid rgba(16, 185, 129, 0.35);
      border-radius: 999px;
      padding: 1px 7px;
      white-space: nowrap;
    }
    .sala-card.is-active .sala-badge-hablando {
      display: inline-flex;
      align-items: center;
      gap: 4px;
    }
    .sala-voice-select {
      background: #090B10;
      color: #E5E7EB;
      border: 1px solid #2B364D;
      border-radius: 8px;
      padding: 3px 6px;
      font-size: 11px;
      outline: none;
    }
    .sala-last-text {
      font-size: 11px;
      color: #CBD5E1;
      line-height: 1.35;
      background: #0B101B;
      border: 1px solid #1E293B;
      border-radius: 8px;
      padding: 6px 8px;
      min-height: 40px;
      max-height: 58px;
      overflow-y: auto;
      word-break: break-word;
    }
    #guion-panel {
      background: #0F1420;
      border-top: 1px solid #1F2937;
      padding: 10px 12px 12px;
      box-sizing: border-box;
      max-height: 444px;
      overflow-y: auto;
      display: flex;
      flex-direction: column;
      gap: 10px;
    }
    #guion-panel.hidden {
      display: none !important;
    }
    .guion-header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      flex-wrap: wrap;
    }
    .guion-link-btn {
      background: rgba(99, 102, 241, 0.16);
      color: #C7D2FE;
      border: 1px solid rgba(99, 102, 241, 0.4);
      border-radius: 8px;
      padding: 3px 9px;
      font-size: 11px;
      font-weight: 600;
      cursor: pointer;
    }
    .guion-link-btn:hover {
      background: rgba(99, 102, 241, 0.28);
    }
    .guion-ajustes-box {
      background: #141B2B;
      border: 1px solid #334155;
      border-radius: 10px;
      padding: 9px 11px;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .guion-ajuste-item {
      background: #0B101B;
      border: 1px solid #263148;
      border-left: 3px solid #F59E0B;
      border-radius: 8px;
      padding: 7px 9px;
      display: flex;
      flex-direction: column;
      gap: 3px;
    }
    .guion-ajuste-item.is-objecion {
      border-left-color: #F43F5E;
      background: #1A1118;
    }
    .guion-stage-box {
      background: #141B2B;
      border: 1px solid #263148;
      border-radius: 10px;
      padding: 10px 12px;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }
    .guion-q-item {
      display: flex;
      align-items: flex-start;
      gap: 8px;
      background: #0B101B;
      border: 1px solid #1E293B;
      border-radius: 8px;
      padding: 7px 9px;
      cursor: pointer;
      font-size: 12px;
      color: #E2E8F0;
      line-height: 1.35;
    }
    .guion-q-item.is-done {
      opacity: 0.55;
    }
    .guion-q-item.is-done .guion-q-text {
      text-decoration: line-through;
      color: #94A3B8;
    }
    body.desktop-live-mode #live-stage-label {
      cursor: pointer !important;
    }
    body.desktop-live-mode #live-stage-label:hover {
      color: #C7D2FE !important;
      text-decoration: underline;
    }
    #island-drag-handle { cursor: move; }
  `;
  document.head.appendChild(LIVE_STYLE);

  function parseJson(raw) {
    try { return JSON.parse(raw || '{}'); } catch (_) { return { ok: false, error: 'Respuesta inválida' }; }
  }

  function escapeHtml(text) {
    const d = document.createElement('div');
    d.textContent = String(text ?? '');
    return d.innerHTML;
  }

  function jurBadge(jur) {
    const map = {
      civil: 'Civil · CGP',
      familia: 'Familia · CGP',
      penal: 'Penal · Ley 906',
      laboral: 'Laboral · CPTSS'
    };
    return map[(jur || 'civil').toLowerCase()] || 'Civil · CGP';
  }

  function stageFromBackend(etapa, idx) {
    const id = 'e_' + (etapa.orden || idx + 1) + '_' + idx;
    const preguntas = Array.isArray(etapa.preguntas) ? etapa.preguntas : [];
    const turno = etapa.turno_principal || 'Juez';
    return {
      id,
      orden: etapa.orden || idx + 1,
      title: `${etapa.orden || idx + 1}. ${etapa.nombre || 'Etapa'}`,
      nombreRaw: etapa.nombre || `Etapa ${idx + 1}`,
      objetivo: etapa.objetivo || '',
      fundamento: etapa.fundamento || '',
      duracion_min: etapa.duracion_min || 10,
      notas: etapa.notas || '',
      turn: turno,
      text: etapa.intervencion_sugerida || '',
      isWitnessStage: preguntas.length > 0 || /testig|interrog|declarac/i.test(etapa.nombre || ''),
      questions: preguntas.map((p) => ({
        q: p.texto || '',
        purpose: p.objetivo || '',
        testigo: p.testigo || '',
        tipo: p.tipo || 'directo',
        orden: p.orden || 1,
        respuesta_esperada: p.respuesta_esperada || '',
        alerta_objecion: p.alerta_objecion || ''
      }))
    };
  }

  function stageToBackend(s, idx) {
    return {
      orden: s.orden || idx + 1,
      nombre: s.nombreRaw || String(s.title || '').replace(/^\d+\.\s*/, '').trim() || `Etapa ${idx + 1}`,
      objetivo: s.objetivo || '',
      turno_principal: s.turn || 'Juez',
      fundamento: s.fundamento || '',
      duracion_min: s.duracion_min || 10,
      intervencion_sugerida: s.text || '',
      notas: s.notas || '',
      preguntas: (s.questions || []).map((q, qi) => ({
        testigo: q.testigo || (state.witnesses && state.witnesses[0]) || 'Testigo',
        texto: q.q || '',
        objetivo: q.purpose || '',
        tipo: q.tipo || 'directo',
        orden: q.orden || qi + 1,
        respuesta_esperada: q.respuesta_esperada || '',
        alerta_objecion: q.alerta_objecion || ''
      }))
    };
  }

  function aplicarGuionAEstado(guion) {
    if (!guion) return;
    window.__currentGuionMeta = {
      guion_id: guion.guion_id,
      creado_en: guion.creado_en,
      actualizado_en: guion.actualizado_en,
      hechos_resumen: guion.hechos_resumen || '',
      observaciones: guion.observaciones || '',
      modelo_ia: guion.modelo_ia || '',
      origen: guion.origen || 'plantilla_local'
    };
    state.jurisdiction = (guion.jurisdiccion || 'civil').toLowerCase();
    state.role = guion.rol_procesal || state.role;
    state.witnesses = Array.isArray(guion.testigos) ? [...guion.testigos] : [];
    state.pdfs = Array.isArray(guion.documentos_fuente)
      ? guion.documentos_fuente.map((p) => String(p).split(/[\\/]/).pop())
      : [];
    window.__currentPdfPaths = Array.isArray(guion.documentos_fuente)
      ? [...guion.documentos_fuente]
      : [];

    const titleEl = document.getElementById('script-title');
    const radEl = document.getElementById('script-radicado-badge');
    const jurEl = document.getElementById('script-jur-badge');
    const liveRad = document.getElementById('live-radicado-label');
    const sumRad = document.getElementById('summary-radicado');
    const roleSel = document.getElementById('role-select');

    if (titleEl) titleEl.textContent = guion.titulo || 'Guion de audiencia';
    if (radEl) radEl.textContent = guion.radicado || 'Sin radicado vinculado';
    if (jurEl) jurEl.textContent = jurBadge(state.jurisdiction);
    if (liveRad) liveRad.textContent = guion.radicado || 'Sin radicado vinculado';
    if (sumRad) sumRad.textContent = guion.radicado || 'Sin radicado vinculado';
    if (roleSel && guion.rol_procesal) {
      let found = Array.from(roleSel.options).some((o) => o.value === guion.rol_procesal);
      if (!found) {
        const opt = document.createElement('option');
        opt.value = guion.rol_procesal;
        opt.textContent = guion.rol_procesal;
        roleSel.appendChild(opt);
      }
      roleSel.value = guion.rol_procesal;
    }

    ['civil', 'familia', 'penal', 'laboral'].forEach((k) => {
      const btn = document.getElementById('jur-' + k);
      if (!btn) return;
      if (k === state.jurisdiction) {
        btn.classList.add('bg-indigo-500/20', 'text-indigo-200', 'border', 'border-indigo-500/35');
        btn.classList.remove('text-white/55', 'hover:text-white/85', 'border-transparent');
      } else {
        btn.classList.remove('bg-indigo-500/20', 'text-indigo-200', 'border', 'border-indigo-500/35');
        btn.classList.add('text-white/55', 'hover:text-white/85', 'border-transparent');
      }
    });

    const etapas = Array.isArray(guion.etapas) ? guion.etapas : [];
    state.stages = etapas.map(stageFromBackend);
    state.openStageIds = new Set(state.stages.slice(0, 2).map((s) => s.id));
    const ws = state.stages.find((s) => s.isWitnessStage);
    if (ws) state.openStageIds.add(ws.id);
    state.liveStageIndex = 0;
    if (window.__guionPanelState) {
      window.__guionPanelState.hasLoadedScript = true;
      window.__guionPanelState.checkedQuestions.clear();
    }

    renderPdfChips();
    renderWitnesses();
    renderStages();
    updateLiveStageLabel();
  }

  function injectBackButtonAndDrag(bridge) {
    const islandCard = document.getElementById('island-card');
    if (!islandCard) return;
    const row = islandCard.firstElementChild;
    if (!row || document.getElementById('btn-island-menu')) return;
    row.id = 'island-drag-handle';

    const btn = document.createElement('button');
    btn.id = 'btn-island-menu';
    btn.type = 'button';
    btn.title = 'Volver al menú';
    btn.className = 'px-2 py-1 rounded-lg bg-white/[0.06] hover:bg-white/[0.12] border border-white/[0.08] text-[10px] font-medium text-white/75 transition-colors shrink-0';
    btn.textContent = '← Menú';
    btn.onclick = () => switchView('menu');
    row.appendChild(btn);

    let dragging = false;
    let lastX = 0;
    let lastY = 0;
    row.addEventListener('mousedown', (e) => {
      if (['INPUT', 'SELECT', 'BUTTON', 'TEXTAREA', 'OPTION'].includes(e.target.tagName)) return;
      dragging = true;
      lastX = e.screenX;
      lastY = e.screenY;
    });
    window.addEventListener('mousemove', (e) => {
      if (!dragging) return;
      const dx = e.screenX - lastX;
      const dy = e.screenY - lastY;
      lastX = e.screenX;
      lastY = e.screenY;
      if (dx !== 0 || dy !== 0) bridge.mover_ventana(dx, dy);
    });
    window.addEventListener('mouseup', () => { dragging = false; });
  }

  function ensureHechosTextarea() {
    if (document.getElementById('hechos-input')) return;
    const roleSel = document.getElementById('role-select');
    if (!roleSel || !roleSel.parentElement) return;
    const wrap = document.createElement('div');
    wrap.className = 'space-y-1.5 pt-2';
    wrap.innerHTML = `
      <label class="text-[11px] font-medium text-white/55">Hechos / Contexto clave</label>
      <textarea id="hechos-input" rows="2" placeholder="Resumen breve de los hechos para personalizar el guion..." class="w-full rounded-xl bg-[#090B10]/80 border border-white/[0.08] px-3 py-2 text-xs text-white/85 placeholder-white/30 focus:outline-none focus:border-indigo-500/45 resize-y"></textarea>
    `;
    roleSel.parentElement.after(wrap);
  }

  function wireBridge(bridge) {
    window.copilotBridge = bridge;
    window.__currentPdfPaths = [];
    window.__attachedPdfPaths = [];
    window.__currentGuionMeta = null;
    ensureHechosTextarea();
    injectBackButtonAndDrag(bridge);

    const basenamePdf = (ruta) => String(ruta || '').split(/[\\/]/).pop() || String(ruta || '');

    window.renderPdfChips = function () {
      const container = document.getElementById('meta-pdfs');
      if (!container) return;
      const rutas = Array.isArray(window.__currentPdfPaths) ? window.__currentPdfPaths : [];
      const nombres = rutas.length ? rutas.map(basenamePdf) : (Array.isArray(state.pdfs) ? state.pdfs : []);
      if (!nombres.length) {
        container.innerHTML = `<span class="text-[11px] text-white/35">Sin documentos PDF adjuntos.</span>`;
        return;
      }
      container.innerHTML = nombres.map((pdf, idx) => `
        <span class="inline-flex items-center gap-1.5 px-2 py-1 rounded-lg bg-[#161A26] border border-white/[0.08] text-[11px] font-mono text-white/75 max-w-full" title="${escapeHtml(rutas[idx] || pdf)}">
          <svg class="w-3 h-3 text-rose-400 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
            <polyline points="14 2 14 8 20 8"></polyline>
          </svg>
          <span class="truncate max-w-[180px]">${escapeHtml(pdf)}</span>
          <button type="button" onclick="removePdfAt(${idx})" class="ml-0.5 text-white/40 hover:text-rose-300 leading-none font-sans text-xs px-0.5" title="Quitar de la lista">×</button>
        </span>
      `).join('');
    };

    window.removePdfAt = function (idx) {
      const rutas = Array.isArray(window.__currentPdfPaths) ? window.__currentPdfPaths : [];
      if (idx >= 0 && idx < rutas.length) {
        const [quitada] = rutas.splice(idx, 1);
        window.__currentPdfPaths = rutas;
        window.__attachedPdfPaths = (window.__attachedPdfPaths || []).filter((p) => p !== quitada);
        state.pdfs = rutas.map(basenamePdf);
      } else if (Array.isArray(state.pdfs) && idx >= 0 && idx < state.pdfs.length) {
        state.pdfs.splice(idx, 1);
      }
      window.renderPdfChips();
    };

    window.simulateUploadPdf = function () {
      if (typeof bridge.seleccionar_pdfs_locales !== 'function') {
        showToast('Selector de PDFs no disponible.', 'info');
        return;
      }
      bridge.seleccionar_pdfs_locales((raw) => {
        const res = parseJson(raw);
        if (!res.ok) {
          showToast(res.error || 'No se pudieron seleccionar PDFs.', 'info');
          return;
        }
        const nuevas = Array.isArray(res.rutas) ? res.rutas : [];
        if (!nuevas.length) return;
        const actuales = Array.isArray(window.__currentPdfPaths) ? [...window.__currentPdfPaths] : [];
        const adjuntas = Array.isArray(window.__attachedPdfPaths) ? [...window.__attachedPdfPaths] : [];
        const vistos = new Set(actuales);
        let agregadas = 0;
        nuevas.forEach((ruta) => {
          const limpia = String(ruta || '').trim();
          if (limpia && !vistos.has(limpia)) {
            vistos.add(limpia);
            actuales.push(limpia);
            if (!adjuntas.includes(limpia)) adjuntas.push(limpia);
            agregadas += 1;
          }
        });
        window.__currentPdfPaths = actuales;
        window.__attachedPdfPaths = adjuntas;
        state.pdfs = actuales.map(basenamePdf);
        window.renderPdfChips();
        if (agregadas > 0) {
          showToast(`${agregadas} PDF${agregadas === 1 ? '' : 's'} adjuntado${agregadas === 1 ? '' : 's'} (solo lectura).`, 'success');
        }
      });
    };

    // 1. Cargar radicados reales (solo lectura)
    const cargarRadicados = () => {
      bridge.listar_radicados((raw) => {
        const res = parseJson(raw);
        if (!res.ok) return;
        const sel = document.getElementById('case-select');
        if (!sel) return;
        const radicados = res.radicados || [];
        radicados.forEach((r) => {
          const key = 'gemma_' + (r.digitos || r.radicado);
          CASES_DB[key] = {
            radicado: r.radicado,
            titulo: r.nombre || 'Proceso GEMMA OS',
            despacho: r.despacho || 'Despacho por definir',
            partes: r.clase || r.nombre || 'Partes del expediente',
            jurisdiccion: r.jurisdiccion || 'civil',
            pdfs: (r.pdfs || []).map((p) => p.nombre),
            pdfPaths: (r.pdfs || []).map((p) => p.ruta),
            testigos: []
          };
        });
        const prev = sel.value;
        sel.innerHTML = '';
        Object.keys(CASES_DB).forEach((k) => {
          const item = CASES_DB[k];
          const opt = document.createElement('option');
          opt.value = k;
          opt.textContent = `${item.radicado} — ${item.titulo}`;
          sel.appendChild(opt);
        });
        const firstReal = radicados[0] ? 'gemma_' + (radicados[0].digitos || radicados[0].radicado) : prev;
        if (firstReal && CASES_DB[firstReal]) {
          sel.value = firstReal;
          window.handleCaseChange(firstReal, false);
        }
      });
    };

    const origHandleCaseChange = window.handleCaseChange;
    window.handleCaseChange = function (caseKey, notify = true) {
      origHandleCaseChange(caseKey, notify);
      const data = CASES_DB[caseKey];
      const radPaths = (data && Array.isArray(data.pdfPaths)) ? [...data.pdfPaths] : [];
      const merged = [...radPaths];
      const vistos = new Set(merged);
      (window.__attachedPdfPaths || []).forEach((p) => {
        if (p && !vistos.has(p)) {
          vistos.add(p);
          merged.push(p);
        }
      });
      window.__currentPdfPaths = merged;
      state.pdfs = merged.map(basenamePdf);
      window.renderPdfChips();
    };

    // 2. Listar, abrir y eliminar guiones reales
    window.renderSavedScripts = function () {
      bridge.listar_guiones((raw) => {
        const res = parseJson(raw);
        if (!res.ok) return;
        const guiones = res.guiones || [];
        SAVED_SCRIPTS = guiones.map((g) => ({
          id: g.guion_id,
          title: g.titulo,
          radicado: g.radicado || 'Sin radicado',
          jurKey: g.jurisdiccion || 'civil',
          jurLabel: jurBadge(g.jurisdiccion),
          updated: String(g.actualizado_en || '').replace('T', ' ').slice(0, 16)
        }));
        const badge = document.getElementById('saved-count-badge');
        if (badge) badge.textContent = String(SAVED_SCRIPTS.length);
        const container = document.getElementById('saved-scripts-list');
        if (!container) return;
        if (SAVED_SCRIPTS.length === 0) {
          container.innerHTML = `<div class="px-5 py-6 text-center text-xs text-white/45">No hay guiones guardados aún en data/guiones/.</div>`;
          return;
        }
        container.innerHTML = SAVED_SCRIPTS.map((item) => `
          <div class="px-5 py-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 hover:bg-white/[0.02] transition-colors">
            <div class="space-y-1 min-w-0">
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-sm font-medium text-white">${escapeHtml(item.title)}</span>
                <span class="px-2 py-0.5 rounded-md text-[10px] font-medium bg-indigo-500/15 text-indigo-300 border border-indigo-500/20">${escapeHtml(item.jurLabel)}</span>
              </div>
              <div class="flex items-center gap-2 text-xs text-white/45 font-mono">
                <span>${escapeHtml(item.radicado)}</span>
                <span class="text-white/20">•</span>
                <span class="font-sans text-[11px]">${escapeHtml(item.updated)}</span>
              </div>
            </div>
            <div class="flex items-center gap-2 shrink-0">
              <button onclick="openSavedScript('${escapeHtml(item.id)}', 'guion')" class="px-3 py-1.5 rounded-lg bg-white/[0.05] hover:bg-white/[0.1] border border-white/[0.08] text-xs font-medium text-white/85 transition-colors">Abrir Guion</button>
              <button onclick="openSavedScript('${escapeHtml(item.id)}', 'vivo')" class="px-3 py-1.5 rounded-lg bg-emerald-500/15 hover:bg-emerald-500/25 border border-emerald-500/25 text-xs font-medium text-emerald-300 transition-colors">Lanzar en Vivo</button>
              <button onclick="deleteSavedScript('${escapeHtml(item.id)}')" class="px-2.5 py-1.5 rounded-lg bg-rose-500/10 hover:bg-rose-500/20 border border-rose-500/20 text-xs font-medium text-rose-300 transition-colors">Eliminar</button>
            </div>
          </div>
        `).join('');
      });
    };

    window.openSavedScript = function (id, targetView) {
      bridge.abrir_guion(id, (raw) => {
        const res = parseJson(raw);
        if (!res.ok) {
          showToast(res.error || 'No se pudo abrir el guion.', 'info');
          return;
        }
        aplicarGuionAEstado(res.guion);
        window.switchView(targetView || 'guion');
        showToast(`Guion cargado: ${res.guion.titulo}`, 'success');
      });
    };

    window.deleteSavedScript = function (id) {
      bridge.eliminar_guion(id, (raw) => {
        const res = parseJson(raw);
        if (res.ok && res.eliminado) {
          showToast('Guion eliminado de data/guiones/.', 'info');
          window.renderSavedScripts();
        }
      });
    };

    // 3. Generar guion real con engine.py
    window.generateScriptWithAI = function () {
      const btn = document.getElementById('btn-generate');
      const banner = document.getElementById('ai-loading-banner');
      if (btn) { btn.disabled = true; btn.classList.add('opacity-70'); }
      if (banner) banner.classList.remove('hidden');

      const data = CASES_DB[state.caseKey] || {};
      const payload = {
        titulo: (document.getElementById('script-title')?.textContent || data.titulo || 'Audiencia').trim(),
        jurisdiccion: state.jurisdiction,
        rol_procesal: state.role,
        radicado: (data.radicado && data.radicado !== 'Sin radicado vinculado') ? data.radicado : '',
        hechos: (document.getElementById('hechos-input')?.value || '').trim(),
        testigos: [...(state.witnesses || [])],
        rutas_pdf: [...(window.__currentPdfPaths || [])]
      };

      bridge.generar_guion(JSON.stringify(payload), (raw) => {
        if (banner) banner.classList.add('hidden');
        if (btn) { btn.disabled = false; btn.classList.remove('opacity-70'); }
        const res = parseJson(raw);
        if (!res.ok) {
          showToast(res.error || 'Error generando guion.', 'info');
          return;
        }
        aplicarGuionAEstado(res.guion);
        showToast(`Guion generado (${res.guion.origen || 'local'}).`, 'success');
      });
    };

    // 4. Guardar guion real en data/guiones/
    window.saveCurrentScript = function () {
      const data = CASES_DB[state.caseKey] || {};
      const meta = window.__currentGuionMeta || {};
      const payload = {
        guion_id: meta.guion_id || undefined,
        titulo: (document.getElementById('script-title')?.textContent || data.titulo || 'Guion sin título').trim(),
        jurisdiccion: state.jurisdiction,
        rol_procesal: state.role,
        radicado: (document.getElementById('script-radicado-badge')?.textContent || '').trim(),
        hechos_resumen: (document.getElementById('hechos-input')?.value || meta.hechos_resumen || '').trim(),
        testigos: [...(state.witnesses || [])],
        documentos_fuente: [...(window.__currentPdfPaths || state.pdfs || [])],
        etapas: (state.stages || []).map(stageToBackend),
        observaciones: meta.observaciones || '',
        modelo_ia: meta.modelo_ia || '',
        origen: meta.origen || 'manual'
      };
      bridge.guardar_guion(JSON.stringify(payload), (raw) => {
        const res = parseJson(raw);
        if (!res.ok) {
          showToast(res.error || 'No se pudo guardar el guion.', 'info');
          return;
        }
        window.__currentGuionMeta = {
          ...(window.__currentGuionMeta || {}),
          guion_id: res.guion_id,
          actualizado_en: res.guion?.actualizado_en
        };
        window.renderSavedScripts();
        showToast('Guion guardado en data/guiones/.', 'success');
      });
    };

    // 5. Tablero Interactivo de Sala (4 tarjetas estilo Zoom + mapeo 1-a-1 de voces)
    const SALA_ROLES = ['Juez', 'Testigo', 'Contraparte', 'Tú'];
    const SALA_VOCES = ['Sin asignar', 'Voz 1', 'Voz 2', 'Voz 3', 'Micrófono (Tú)'];
    const SALA_ROL_TAGS = {
      Juez: '[JUEZ]',
      Testigo: '[TESTIGO]',
      Contraparte: '[CONTRAPARTE]',
      Tú: '[TÚ]'
    };
    const SALA_ROL_DESC = {
      Juez: 'Dirección · Orden / decisión procesal',
      Testigo: 'Declaración · Contradicciones y repregunta',
      Contraparte: 'Alegatos / preguntas · Objeciones',
      Tú: 'Intervención propia · Objetivo de etapa'
    };
    const salaState = {
      isOpen: false,
      hablanteActivo: '',
      mapaVoces: {},
      ultimaPorRol: {}
    };
    const guionPanelState = {
      isOpen: false,
      hasLoadedScript: false,
      checkedQuestions: new Set(),
      ajustesEnVivo: []
    };
    window.__guionPanelState = guionPanelState;

    const renderSalaCards = () => {
      const grid = document.getElementById('sala-cards-grid');
      if (!grid) return;
      grid.querySelectorAll('.sala-card').forEach((card) => {
        const rol = card.dataset.rol;
        const isActive = salaState.hablanteActivo === rol;
        card.classList.toggle('is-active', isActive);
        const sel = card.querySelector('.sala-voice-select');
        if (sel) {
          sel.value = salaState.mapaVoces[rol] || 'Sin asignar';
        }
        const lastEl = card.querySelector('.sala-last-text');
        if (lastEl) {
          const entry = salaState.ultimaPorRol[rol];
          if (entry && entry.texto) {
            const hora = String(entry.hora || '').slice(11, 16);
            lastEl.innerHTML = `<span style="color:#94A3B8;font-size:10px;">${escapeHtml(hora)}</span> ${escapeHtml(entry.texto)}`;
          } else {
            lastEl.innerHTML = `<span style="color:#64748B;">Sin intervenciones registradas en esta sesión.</span>`;
          }
        }
      });
      const btnSala = document.getElementById('btn-island-sala');
      if (btnSala) {
        btnSala.classList.toggle('bg-emerald-500/20', salaState.isOpen);
        btnSala.classList.toggle('text-emerald-200', salaState.isOpen);
        btnSala.classList.toggle('border-emerald-500/40', salaState.isOpen);
      }
      const activeBadge = document.getElementById('sala-active-label');
      if (activeBadge) {
        activeBadge.textContent = salaState.hablanteActivo
          ? `Hablando: ${salaState.hablanteActivo}`
          : 'Clic en una tarjeta para marcar quién habla';
      }
    };

    const ensureSalaUI = () => {
      const islandCard = document.getElementById('island-card');
      const row = document.getElementById('island-drag-handle');
      if (!islandCard || !row) return;

      if (!document.getElementById('btn-island-sala')) {
        const btn = document.createElement('button');
        btn.id = 'btn-island-sala';
        btn.type = 'button';
        btn.title = 'Abrir/cerrar Tablero Interactivo de Sala';
        btn.className = 'px-2 py-1 rounded-lg bg-white/[0.06] hover:bg-white/[0.12] border border-white/[0.08] text-[10px] font-medium text-white/80 transition-colors shrink-0';
        btn.textContent = 'Sala';
        btn.onclick = () => window.toggleSalaBoard();

        const notaBtn = Array.from(row.querySelectorAll('button')).find((b) =>
          (b.textContent || '').trim().toLowerCase().includes('nota')
        );
        if (notaBtn && notaBtn.parentElement) {
          notaBtn.after(btn);
        } else {
          const menuBtn = document.getElementById('btn-island-menu');
          if (menuBtn) row.insertBefore(btn, menuBtn);
          else row.appendChild(btn);
        }
      }

      if (!document.getElementById('sala-board')) {
        const board = document.createElement('div');
        board.id = 'sala-board';
        board.className = 'hidden';
        const cardsHtml = SALA_ROLES.map((rol) => `
          <div class="sala-card" data-rol="${escapeHtml(rol)}">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
              <div style="display:flex;align-items:center;gap:6px;min-width:0;">
                <span style="font-size:12px;font-weight:700;color:#F8FAFC;">${escapeHtml(rol)}</span>
                <span class="sala-badge-hablando">● Hablando</span>
              </div>
              <select class="sala-voice-select" data-rol="${escapeHtml(rol)}" title="Asignar huella de voz a ${escapeHtml(rol)}">
                ${SALA_VOCES.map((v) => `<option value="${escapeHtml(v)}">${escapeHtml(v)}</option>`).join('')}
              </select>
            </div>
            <div style="font-size:10px;color:#94A3B8;">${escapeHtml(SALA_ROL_DESC[rol] || '')}</div>
            <div class="sala-last-text">
              <span style="color:#64748B;">Sin intervenciones registradas en esta sesión.</span>
            </div>
          </div>
        `).join('');
        board.innerHTML = `
          <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;">
            <span style="font-size:11px;font-weight:600;color:#E2E8F0;">Tablero de Sala (RAM efímero · Mapeo 1-a-1)</span>
            <span id="sala-active-label" style="font-size:10px;color:#94A3B8;">Clic en una tarjeta para marcar quién habla</span>
          </div>
          <div id="sala-cards-grid" class="sala-grid">${cardsHtml}</div>
        `;
        islandCard.appendChild(board);

        board.querySelectorAll('.sala-card').forEach((card) => {
          card.addEventListener('click', (e) => {
            if (e.target && ['SELECT', 'OPTION', 'BUTTON'].includes(e.target.tagName)) return;
            const rol = card.dataset.rol;
            salaState.hablanteActivo = rol;
            renderSalaCards();
            if (typeof bridge.seleccionar_hablante === 'function') {
              bridge.seleccionar_hablante(rol);
            }
          });
        });

        board.querySelectorAll('.sala-voice-select').forEach((sel) => {
          sel.addEventListener('click', (e) => e.stopPropagation());
          sel.addEventListener('change', (e) => {
            e.stopPropagation();
            const rol = sel.dataset.rol;
            const voz = sel.value;
            bridge.asignar_voz_rol(voz, rol, (raw) => {
              const res = parseJson(raw);
              if (res.ok) {
                salaState.mapaVoces = res.mapa_voces || {};
                renderSalaCards();
              } else {
                showToast(res.error || 'No se pudo asignar voz.', 'info');
              }
            });
          });
        });
      }

      const notePanel = document.getElementById('island-note-panel');
      if (notePanel && !document.getElementById('quick-note-voice-select')) {
        const input = document.getElementById('quick-note-input');
        const sel = document.createElement('select');
        sel.id = 'quick-note-voice-select';
        sel.title = 'Etiquetar nota por huella de voz o tarjeta activa';
        sel.className = 'sala-voice-select shrink-0';
        sel.innerHTML = [
          '<option value="">Tarjeta activa</option>',
          '<option value="Voz 1">Voz 1</option>',
          '<option value="Voz 2">Voz 2</option>',
          '<option value="Voz 3">Voz 3</option>',
          '<option value="Micrófono (Tú)">Micrófono (Tú)</option>'
        ].join('');

        const modeWrap = document.createElement('div');
        modeWrap.id = 'quick-note-mode-toggle';
        modeWrap.style.cssText = 'display:inline-flex;align-items:center;border:1px solid rgba(255,255,255,0.14);border-radius:8px;overflow:hidden;flex-shrink:0;background:rgba(15,23,42,0.85);';
        modeWrap.innerHTML = `
          <button type="button" data-mode="sala" style="padding:4px 8px;font-size:10px;font-weight:700;cursor:pointer;border:0;background:rgba(99,102,241,0.35);color:#E0E7FF;">Sala</button>
          <button type="button" data-mode="ia" style="padding:4px 8px;font-size:10px;font-weight:700;cursor:pointer;border:0;background:transparent;color:#94A3B8;">Preguntar a IA</button>
        `;
        window.__quickNoteMode = 'sala';
        const syncModeToggle = () => {
          const mode = window.__quickNoteMode || 'sala';
          modeWrap.querySelectorAll('button').forEach((btn) => {
            const active = btn.dataset.mode === mode;
            if (btn.dataset.mode === 'ia') {
              btn.style.background = active ? 'rgba(6,182,212,0.32)' : 'transparent';
              btn.style.color = active ? '#CFFAFE' : '#94A3B8';
            } else {
              btn.style.background = active ? 'rgba(99,102,241,0.35)' : 'transparent';
              btn.style.color = active ? '#E0E7FF' : '#94A3B8';
            }
          });
          sel.style.display = mode === 'ia' ? 'none' : '';
          if (input) {
            input.placeholder = mode === 'ia'
              ? 'Pregunta al copiloto (ej. qué artículo invocar o redactar reposición)...'
              : 'Nota de sala o inicia con ? para preguntar a IA...';
          }
        };
        modeWrap.querySelectorAll('button').forEach((btn) => {
          btn.addEventListener('click', () => {
            window.__quickNoteMode = btn.dataset.mode || 'sala';
            syncModeToggle();
            if (input) input.focus();
          });
        });

        if (input && input.parentElement) {
          input.parentElement.insertBefore(modeWrap, input);
          input.parentElement.insertBefore(sel, input);
        } else {
          notePanel.prepend(sel);
          notePanel.prepend(modeWrap);
        }
        syncModeToggle();
      }
    };

    const renderGuionPanel = () => {
      const btnGuion = document.getElementById('btn-island-guion');
      if (btnGuion) {
        btnGuion.classList.toggle('bg-indigo-500/20', guionPanelState.isOpen);
        btnGuion.classList.toggle('text-indigo-200', guionPanelState.isOpen);
        btnGuion.classList.toggle('border-indigo-500/40', guionPanelState.isOpen);
      }
      const panel = document.getElementById('guion-panel');
      if (!panel) return;
      const stages = Array.isArray(state.stages) ? state.stages : [];
      const idx = Math.max(0, Math.min(state.liveStageIndex || 0, Math.max(0, stages.length - 1)));
      const current = stages[idx] || null;
      const stageKey = current ? (current.id || String(idx)) : 'default';

      const linkHtml = guionPanelState.hasLoadedScript
        ? `<span style="font-size:10px;color:#94A3B8;">Sincronizado con &lt; y &gt; · ${idx + 1}/${Math.max(1, stages.length)}</span>`
        : `<button type="button" id="btn-guion-preparar" class="guion-link-btn">Cargar o preparar guion</button>`;

      const ajustes = Array.isArray(guionPanelState.ajustesEnVivo) ? guionPanelState.ajustesEnVivo : [];
      const ajustesHtml = ajustes.length === 0
        ? `<div style="font-size:11px;color:#64748B;">Las nuevas repreguntas, reajustes u objeciones detectadas por la IA aparecerán aquí en vivo.</div>`
        : ajustes.map((a) => {
            const isObj = a.tipo === 'objecion';
            const badgeColor = isObj ? '#FDA4AF' : '#FCD34D';
            const badgeLabel = isObj ? 'OBJECIÓN' : 'REAJUSTE / REPREGUNTA';
            const tag = a.etiqueta ? `${escapeHtml(a.etiqueta)} ` : '';
            const hora = String(a.hora || '').slice(11, 16);
            const fund = a.fundamento ? ` (${escapeHtml(a.fundamento)})` : '';
            return `
              <div class="guion-ajuste-item ${isObj ? 'is-objecion' : ''}">
                <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;flex-wrap:wrap;">
                  <span style="font-size:10px;font-weight:700;color:${badgeColor};">${tag}${badgeLabel} · ${escapeHtml(a.causal || '')}${fund}</span>
                  <div style="display:flex;align-items:center;gap:6px;">
                    ${renderOrigenBadgeHtml(a.origen, a.detalle_error)}
                    <span style="font-size:10px;color:#64748B;">${escapeHtml(hora)}</span>
                  </div>
                </div>
                <div style="font-size:13px;font-weight:600;color:#F8FAFC;line-height:1.35;">${escapeHtml(a.texto_principal || a.explicacion || '')}</div>
              </div>
            `;
          }).join('');

      const preguntas = (current && Array.isArray(current.questions)) ? current.questions : [];
      const preguntasHtml = preguntas.length === 0
        ? `<div style="font-size:11px;color:#64748B;">Sin preguntas configuradas para esta etapa.</div>`
        : preguntas.map((q, qi) => {
            const qKey = `${stageKey}::${qi}`;
            const done = guionPanelState.checkedQuestions.has(qKey);
            const texto = q.q || q.texto || '';
            const purpose = q.purpose || q.objetivo || '';
            return `
              <label class="guion-q-item ${done ? 'is-done' : ''}" data-qkey="${escapeHtml(qKey)}">
                <input type="checkbox" class="guion-q-check" data-qkey="${escapeHtml(qKey)}" ${done ? 'checked' : ''} style="margin-top:2px;accent-color:#10B981;cursor:pointer;" />
                <div style="min-width:0;flex:1;">
                  <div class="guion-q-text">${escapeHtml(texto)}</div>
                  ${purpose ? `<div style="font-size:10px;color:#94A3B8;margin-top:2px;">Objetivo: ${escapeHtml(purpose)}</div>` : ''}
                </div>
              </label>
            `;
          }).join('');

      const stageTitle = current ? (current.title || `Etapa ${idx + 1}`) : 'Sin etapa seleccionada';
      const stageObj = current ? (current.objetivo || '') : '';
      const stageText = current ? (current.text || current.notas || 'Sin libreto registrado para esta etapa.') : 'Sin guion activo.';
      const stageTurn = current ? (current.turn || '') : '';

      panel.innerHTML = `
        <div class="guion-header">
          <div style="display:flex;align-items:center;gap:8px;min-width:0;">
            <span style="font-size:12px;font-weight:700;color:#F8FAFC;">Guion en Vivo</span>
            <span style="font-size:10px;color:#94A3B8;">Teleprompter táctico</span>
          </div>
          ${linkHtml}
        </div>
        <div class="guion-ajustes-box">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
            <span style="font-size:11px;font-weight:700;color:#FDE68A;text-transform:uppercase;letter-spacing:0.04em;">Ajustes en vivo</span>
            <span style="font-size:10px;color:#94A3B8;">${ajustes.length} en RAM</span>
          </div>
          <div style="display:flex;flex-direction:column;gap:6px;">${ajustesHtml}</div>
        </div>
        <div class="guion-stage-box">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
            <span style="font-size:13px;font-weight:700;color:#F8FAFC;">${escapeHtml(stageTitle)}</span>
            ${stageTurn ? `<span style="font-size:10px;color:#A5B4FC;background:rgba(99,102,241,0.14);border:1px solid rgba(99,102,241,0.3);border-radius:999px;padding:1px 7px;">Turno: ${escapeHtml(stageTurn)}</span>` : ''}
          </div>
          ${stageObj ? `<div style="font-size:11px;color:#CBD5E1;"><strong style="color:#94A3B8;">Objetivo:</strong> ${escapeHtml(stageObj)}</div>` : ''}
          <div style="font-size:12px;color:#E2E8F0;line-height:1.45;background:#0B101B;border:1px solid #1E293B;border-radius:8px;padding:8px 10px;white-space:pre-wrap;">${escapeHtml(stageText)}</div>
        </div>
        <div class="guion-stage-box">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
            <span style="font-size:11px;font-weight:700;color:#CBD5E1;text-transform:uppercase;letter-spacing:0.04em;">Banco de preguntas</span>
            <span style="font-size:10px;color:#94A3B8;">${preguntas.length} en etapa</span>
          </div>
          <div style="display:flex;flex-direction:column;gap:6px;">${preguntasHtml}</div>
        </div>
      `;

      const prepBtn = document.getElementById('btn-guion-preparar');
      if (prepBtn) {
        prepBtn.onclick = () => window.switchView('guion');
      }
      panel.querySelectorAll('.guion-q-check').forEach((chk) => {
        chk.addEventListener('change', (e) => {
          const key = e.target.dataset.qkey;
          if (!key) return;
          if (e.target.checked) guionPanelState.checkedQuestions.add(key);
          else guionPanelState.checkedQuestions.delete(key);
          const lbl = e.target.closest('.guion-q-item');
          if (lbl) lbl.classList.toggle('is-done', e.target.checked);
        });
      });
    };

    const ensureGuionUI = () => {
      const islandCard = document.getElementById('island-card');
      const row = document.getElementById('island-drag-handle');
      if (!islandCard || !row) return;

      if (!document.getElementById('btn-island-guion')) {
        const btn = document.createElement('button');
        btn.id = 'btn-island-guion';
        btn.type = 'button';
        btn.title = 'Abrir/cerrar Guion en Vivo (teleprompter táctico)';
        btn.className = 'px-2 py-1 rounded-lg bg-white/[0.06] hover:bg-white/[0.12] border border-white/[0.08] text-[10px] font-medium text-white/80 transition-colors shrink-0';
        btn.textContent = 'Guion';
        btn.onclick = () => window.toggleGuionPanel();

        const salaBtn = document.getElementById('btn-island-sala');
        if (salaBtn) {
          salaBtn.after(btn);
        } else {
          const menuBtn = document.getElementById('btn-island-menu');
          if (menuBtn) row.insertBefore(btn, menuBtn);
          else row.appendChild(btn);
        }
      }

      const stageLabel = document.getElementById('live-stage-label');
      if (stageLabel && !stageLabel.dataset.guionBound) {
        stageLabel.dataset.guionBound = '1';
        stageLabel.title = 'Clic para abrir/cerrar Guion en Vivo';
        stageLabel.addEventListener('click', (e) => {
          e.stopPropagation();
          window.toggleGuionPanel();
        });
      }

      if (!document.getElementById('guion-panel')) {
        const panel = document.createElement('div');
        panel.id = 'guion-panel';
        panel.className = 'hidden';
        islandCard.appendChild(panel);
      }
    };

    ensureSalaUI();
    ensureGuionUI();

    const origUpdateLiveStageLabel = window.updateLiveStageLabel;
    if (typeof origUpdateLiveStageLabel === 'function') {
      window.updateLiveStageLabel = function () {
        origUpdateLiveStageLabel.apply(this, arguments);
        if (document.getElementById('guion-panel')) {
          renderGuionPanel();
        }
      };
    }

    // 6. Sincronización estable de altura en modo En Vivo (82px / 340px / 520px / 540px)
    let lastLiveMode = null;
    const syncLiveWindowHeight = () => {
      if (!document.body.classList.contains('desktop-live-mode')) return;
      const notePanel = document.getElementById('island-note-panel');
      const expPanel = document.getElementById('island-expansion');
      const modal = document.getElementById('finish-modal');
      const salaBoard = document.getElementById('sala-board');
      const guionPanel = document.getElementById('guion-panel');
      let targetMode = 'compacto';
      if (guionPanel && !guionPanel.classList.contains('hidden')) {
        targetMode = 'guion';
      } else if (salaBoard && !salaBoard.classList.contains('hidden')) {
        targetMode = 'sala';
      } else if (
        (notePanel && !notePanel.classList.contains('hidden')) ||
        (expPanel && !expPanel.classList.contains('hidden')) ||
        (modal && !modal.classList.contains('hidden'))
      ) {
        targetMode = 'expandido';
      }
      if (targetMode === lastLiveMode) return;
      lastLiveMode = targetMode;
      if (typeof bridge.ajustar_modo_altura_vivo === 'function') {
        bridge.ajustar_modo_altura_vivo(targetMode);
      } else if (typeof bridge.ajustar_altura_vivo === 'function') {
        bridge.ajustar_altura_vivo(targetMode !== 'compacto');
      }
    };

    window.toggleGuionPanel = function () {
      ensureSalaUI();
      ensureGuionUI();
      const panel = document.getElementById('guion-panel');
      if (!panel) return;
      guionPanelState.isOpen = panel.classList.contains('hidden');
      panel.classList.toggle('hidden', !guionPanelState.isOpen);
      if (guionPanelState.isOpen) {
        const board = document.getElementById('sala-board');
        if (board) board.classList.add('hidden');
        salaState.isOpen = false;
        renderSalaCards();
        renderGuionPanel();
        if (typeof bridge.obtener_guion_etapa === 'function') {
          bridge.obtener_guion_etapa(state.liveStageIndex || 0, (raw) => {
            const res = parseJson(raw);
            if (res.ok && Array.isArray(res.ajustes_en_vivo)) {
              guionPanelState.ajustesEnVivo = res.ajustes_en_vivo;
              renderGuionPanel();
            }
          });
        }
      } else {
        renderGuionPanel();
      }
      syncLiveWindowHeight();
    };

    window.toggleSalaBoard = function () {
      ensureSalaUI();
      ensureGuionUI();
      const board = document.getElementById('sala-board');
      if (!board) return;
      salaState.isOpen = board.classList.contains('hidden');
      board.classList.toggle('hidden', !salaState.isOpen);
      if (salaState.isOpen) {
        const guionPanel = document.getElementById('guion-panel');
        if (guionPanel) guionPanel.classList.add('hidden');
        guionPanelState.isOpen = false;
        renderGuionPanel();
      }
      if (salaState.isOpen && typeof bridge.obtener_estado_sala === 'function') {
        bridge.obtener_estado_sala((raw) => {
          const res = parseJson(raw);
          if (res.ok) {
            salaState.mapaVoces = res.mapa_voces || {};
            salaState.ultimaPorRol = res.ultima_por_rol || {};
            if (res.hablante_activo) salaState.hablanteActivo = res.hablante_activo;
          }
          renderSalaCards();
        });
      } else {
        renderSalaCards();
      }
      syncLiveWindowHeight();
    };

    const origToggleQuickNote = window.toggleQuickNote;
    window.toggleQuickNote = function () {
      origToggleQuickNote();
      syncLiveWindowHeight();
    };

    // 5b. Audio en Vivo (PipeWire + Whisper/Nube + indicador discreto)
    const ensureAudioControls = () => {
      const srcSel = document.getElementById('audio-source-select');
      if (srcSel && !Array.from(srcSel.options).some((o) => o.value === 'Ambos (PC + Micro)')) {
        const opt = document.createElement('option');
        opt.value = 'Ambos (PC + Micro)';
        opt.textContent = 'Ambos (PC + Micro)';
        const soloOpt = Array.from(srcSel.options).find((o) => o.value === 'Solo Notas');
        if (soloOpt) srcSel.insertBefore(opt, soloOpt);
        else srcSel.appendChild(opt);
      }
      const dot = document.getElementById('listen-dot');
      if (dot && !document.getElementById('audio-status-badge') && dot.parentElement) {
        const badge = document.createElement('span');
        badge.id = 'audio-status-badge';
        badge.className = 'hidden lg:inline text-[10px] text-white/55 truncate max-w-[140px]';
        badge.textContent = '';
        dot.parentElement.appendChild(badge);
      }
    };

    const renderAudioIndicator = (info) => {
      const dot = document.getElementById('listen-dot');
      const badge = document.getElementById('audio-status-badge');
      const estado = String(info.estado || '').toLowerCase();
      if (dot) {
        dot.classList.remove('bg-emerald-400', 'bg-slate-500', 'bg-amber-400', 'animate-pulse-soft', 'opacity-70');
        if (info.pausado || !info.activo || estado === 'detenido' || estado === 'solo_notas') {
          dot.classList.add('bg-slate-500');
          dot.title = info.mensaje || 'Escucha en pausa';
        } else if (estado === 'cargando_whisper' || estado === 'sin_audio' || estado === 'sin_api_key' || estado.startsWith('error_')) {
          dot.classList.add('bg-amber-400', 'animate-pulse-soft');
          dot.title = info.mensaje || 'Atención con el audio';
        } else if (info.tiene_voz) {
          dot.classList.add('bg-emerald-400', 'animate-pulse-soft');
          dot.title = 'Captando voz en vivo';
        } else {
          dot.classList.add('bg-emerald-400', 'opacity-70');
          dot.title = info.mensaje || 'Escucha activa';
        }
      }
      if (badge) {
        let textoBadge = '';
        if (estado === 'cargando_whisper') textoBadge = 'Cargando Whisper...';
        else if (estado === 'sin_audio') textoBadge = 'Sin audio';
        else if (estado === 'sin_api_key') textoBadge = 'Falta API key';
        else if (estado === 'error_whisper') textoBadge = 'Whisper no disp.';
        else if (info.pausado) textoBadge = 'En pausa';
        else if (info.tiene_voz) textoBadge = 'Voz detectada';
        badge.textContent = textoBadge;
      }
    };

    const renderOrigenBadgeHtml = (origen, detalleError) => {
      const orig = String(origen || '').trim();
      const origLow = orig.toLowerCase();
      if (origLow.startsWith('gemma-os')) {
        const sub = orig.includes(':') ? orig.split(':').slice(1).join(':') : '';
        const label = sub ? `GEMMA-OS · ${sub}` : 'GEMMA-OS';
        return `<span style="display:inline-flex;align-items:center;gap:4px;padding:1px 6px;border-radius:9999px;font-size:9px;font-weight:700;background:rgba(16,185,129,0.16);color:#6EE7B7;border:1px solid rgba(52,211,153,0.4);">● ${escapeHtml(label)}</span>`;
      }
      if (origLow === 'gemini') {
        return `<span style="display:inline-flex;align-items:center;gap:4px;padding:1px 6px;border-radius:9999px;font-size:9px;font-weight:700;background:rgba(16,185,129,0.16);color:#6EE7B7;border:1px solid rgba(52,211,153,0.4);">● Gemini</span>`;
      }
      const motivo = String(detalleError || '').trim();
      const titleAttr = motivo ? ` title="${escapeHtml(motivo)}"` : '';
      return `<span${titleAttr} style="display:inline-flex;align-items:center;gap:4px;padding:1px 6px;border-radius:9999px;font-size:9px;font-weight:700;background:rgba(245,158,11,0.16);color:#FCD34D;border:1px solid rgba(251,191,36,0.4);">● Offline · Plantilla</span>`;
    };

    const renderOrigenBadgeTw = (origen, detalleError) => {
      const esGemini = String(origen || '').toLowerCase() === 'gemini';
      if (esGemini) {
        return `<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-emerald-500/15 text-emerald-300 border border-emerald-400/35">● Gemini</span>`;
      }
      const motivo = String(detalleError || '').trim();
      const titleAttr = motivo ? ` title="${escapeHtml(motivo)}"` : '';
      return `<span${titleAttr} class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold bg-amber-500/15 text-amber-300 border border-amber-400/35">● Offline · Plantilla</span>`;
    };

    const renderOfflineMotivo = (origen, detalleError) => {
      if (String(origen || '').toLowerCase() === 'gemini') return '';
      const motivo = String(detalleError || '').trim();
      if (!motivo) return '';
      return `<div class="text-[10px] text-amber-300/85 bg-amber-500/10 border border-amber-400/25 rounded-lg px-2 py-1">Motivo offline: ${escapeHtml(motivo)}</div>`;
    };

    const showAlertCardFromResult = (res, text) => {
      const r = res.resultado || {};
      const rolTag = res.etiqueta || (SALA_ROL_TAGS[res.rol_interviniente] || '');
      const tagPrefix = rolTag ? `${rolTag} ` : '';
      if (r.hay_objecion) {
        const exp = document.getElementById('island-expansion');
        const card = document.getElementById('island-card');
        if (!state.isIslandVisible) toggleIslandVisibility();
        collapseIslandExpansion();
        card.classList.add('border-rose-500/50', 'shadow-glow-rose');
        exp.innerHTML = `
          <div class="flex items-center justify-between gap-2 flex-wrap">
            <div class="flex items-center gap-1.5 flex-wrap">
              <span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[11px] font-semibold border bg-rose-500/15 text-rose-300 border-rose-500/30">
                <span class="w-1.5 h-1.5 rounded-full bg-current"></span>
                ${escapeHtml(tagPrefix)}OBJECIÓN · ${escapeHtml(r.causal || 'Causal procesal')} (${escapeHtml(r.fundamento || '')})
              </span>
              ${renderOrigenBadgeTw(r.origen, r.detalle_error)}
            </div>
            <button onclick="collapseIslandExpansion()" class="px-2.5 py-1 rounded-lg bg-white/[0.06] hover:bg-white/[0.12] text-[11px] font-medium text-white/80 transition-colors">Entendido / Colapsar</button>
          </div>
          ${renderOfflineMotivo(r.origen, r.detalle_error)}
          <p class="text-xs text-white/65">${escapeHtml(r.explicacion || '')}</p>
          <div class="rounded-xl bg-[#090B10]/90 border border-white/[0.1] p-3.5">
            <div class="text-[10px] uppercase tracking-wider text-white/40 font-semibold mb-1">Dile al Juez</div>
            <div class="text-sm sm:text-base font-semibold text-white leading-snug">${escapeHtml(r.frase_juez || '')}</div>
          </div>
        `;
        exp.classList.remove('hidden');
        syncLiveWindowHeight();
      } else if (r.hay_reajuste) {
        const exp = document.getElementById('island-expansion');
        const card = document.getElementById('island-card');
        if (!state.isIslandVisible) toggleIslandVisibility();
        collapseIslandExpansion();
        card.classList.add('border-amber-500/50');
        exp.innerHTML = `
          <div class="flex items-center justify-between gap-2 flex-wrap">
            <div class="flex items-center gap-1.5 flex-wrap">
              <span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[11px] font-semibold border bg-amber-500/15 text-amber-300 border-amber-500/30">
                <span class="w-1.5 h-1.5 rounded-full bg-current"></span>
                ${escapeHtml(tagPrefix)}${escapeHtml(r.causal || 'REAJUSTE / CONTRADICCIÓN')}
              </span>
              ${renderOrigenBadgeTw(r.origen, r.detalle_error)}
            </div>
            <button onclick="collapseIslandExpansion()" class="px-2.5 py-1 rounded-lg bg-white/[0.06] hover:bg-white/[0.12] text-[11px] font-medium text-white/80 transition-colors">Colapsar</button>
          </div>
          ${renderOfflineMotivo(r.origen, r.detalle_error)}
          <p class="text-xs text-white/65">${escapeHtml(r.explicacion || text || '')}</p>
          <div class="rounded-xl bg-[#090B10]/90 border border-white/[0.1] p-3.5">
            <div class="text-[10px] uppercase tracking-wider text-white/40 font-semibold mb-1">Repregunta / Reajuste sugerido</div>
            <div class="text-sm font-semibold text-white leading-snug">${escapeHtml(r.pregunta_sugerida || r.explicacion || '')}</div>
          </div>
        `;
        exp.classList.remove('hidden');
        syncLiveWindowHeight();
      }
    };

    ensureAudioControls();
    const audioSourceSel = document.getElementById('audio-source-select');
    const engineModeSel = document.getElementById('engine-mode-select');
    if (audioSourceSel) {
      audioSourceSel.onchange = function () {
        const fuente = this.value;
        if (typeof bridge.cambiar_fuente_audio === 'function') {
          bridge.cambiar_fuente_audio(fuente);
        }
        showToast('Fuente de audio: ' + fuente, 'info');
      };
    }
    if (engineModeSel) {
      engineModeSel.onchange = function () {
        const motor = this.value;
        if (typeof bridge.cambiar_motor_audio === 'function') {
          bridge.cambiar_motor_audio(motor);
        }
        showToast('Motor cambiado a: ' + motor, 'info');
      };
    }

    const origTogglePause = window.togglePauseListening;
    window.togglePauseListening = function () {
      if (typeof origTogglePause === 'function') {
        origTogglePause();
      }
      const pausado = Boolean(state.isPaused);
      if (typeof bridge.pausar_reanudar_audio === 'function') {
        bridge.pausar_reanudar_audio(pausado);
      }
      renderAudioIndicator({ activo: true, pausado, tiene_voz: false, estado: pausado ? 'pausado' : 'escuchando' });
    };

    if (bridge.audio_estado_cambiado && typeof bridge.audio_estado_cambiado.connect === 'function') {
      bridge.audio_estado_cambiado.connect((raw) => {
        const info = parseJson(raw);
        renderAudioIndicator(info);
        if (info.estado === 'cargando_whisper' || info.estado === 'error_whisper' || info.estado === 'sin_api_key' || info.estado === 'sin_audio') {
          if (info.mensaje) showToast(info.mensaje, 'info');
        }
      });
    }

    const avisosVozMostrados = new Set();
    if (bridge.transcripcion_recibida && typeof bridge.transcripcion_recibida.connect === 'function') {
      bridge.transcripcion_recibida.connect((raw) => {
        const msg = parseJson(raw);
        const texto = String(msg.texto || '').trim();
        if (!texto) return;
        const vozId = String(msg.voz_id || '');
        const current = state.stages[state.liveStageIndex] || state.stages[0];
        const etapa = current ? current.title : 'Audiencia en curso';
        bridge.procesar_transcripcion(texto, vozId, etapa, (resRaw) => {
          const res = parseJson(resRaw);
          if (!res.ok) return;
          if (res.hablante_activo) salaState.hablanteActivo = res.hablante_activo;
          if (res.ultima_por_rol) salaState.ultimaPorRol = res.ultima_por_rol;
          renderSalaCards();
          if (Array.isArray(res.ajustes_en_vivo)) {
            guionPanelState.ajustesEnVivo = res.ajustes_en_vivo;
            renderGuionPanel();
          }
          if (res.aviso_voz && !avisosVozMostrados.has(res.aviso_voz)) {
            avisosVozMostrados.add(res.aviso_voz);
            showToast(res.aviso_voz, 'info');
          }
          // Solo desplegar tarjeta si hay alerta real (Objeción o Reajuste)
          showAlertCardFromResult(res, texto);
        });
      });
    }

    const origCollapseIsland = window.collapseIslandExpansion;
    window.collapseIslandExpansion = function () {
      origCollapseIsland();
      syncLiveWindowHeight();
    };

    const origTriggerObjection = window.triggerObjection;
    window.triggerObjection = function () {
      origTriggerObjection.apply(this, arguments);
      syncLiveWindowHeight();
    };

    const origTriggerContradiction = window.triggerContradiction;
    window.triggerContradiction = function () {
      origTriggerContradiction.apply(this, arguments);
      syncLiveWindowHeight();
    };

    const origOpenFinishModal = window.openFinishModal;
    window.openFinishModal = function () {
      origOpenFinishModal();
      syncLiveWindowHeight();
    };

    // Nota rápida en vivo -> Sala (evaluar_nota_rapida) o Preguntar a IA (consultar_copiloto)
    window.processQuickNote = function () {
      const input = document.getElementById('quick-note-input');
      if (!input) return;
      const text = input.value.trim();
      if (!text) return;

      const esConsultaIA = (window.__quickNoteMode === 'ia') || text.startsWith('?');
      if (esConsultaIA) {
        const pregunta = text.startsWith('?') ? text.slice(1).trim() : text;
        if (!pregunta) return;
        bridge.consultar_copiloto(pregunta, (raw) => {
          const res = parseJson(raw);
          if (!res.ok) {
            showToast(res.error || 'Error consultando copiloto.', 'info');
            return;
          }
          const exp = document.getElementById('island-expansion');
          const card = document.getElementById('island-card');
          if (!state.isIslandVisible) toggleIslandVisibility();
          collapseIslandExpansion();
          card.classList.add('border-cyan-400/50');
          exp.innerHTML = `
            <div class="rounded-xl border border-cyan-400/45 bg-cyan-950/35 p-3.5 space-y-2.5">
              <div class="flex items-center justify-between gap-2 flex-wrap">
                <div class="flex items-center gap-1.5 flex-wrap">
                  <span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[11px] font-semibold border bg-cyan-500/20 text-cyan-200 border-cyan-400/40">
                    <span class="w-1.5 h-1.5 rounded-full bg-cyan-300"></span>
                    COPILOTO IA · ${escapeHtml(res.etapa || 'Audiencia')}
                  </span>
                  ${renderOrigenBadgeTw(res.origen, res.detalle_error)}
                </div>
                <button onclick="collapseIslandExpansion()" class="px-2.5 py-1 rounded-lg bg-white/[0.06] hover:bg-white/[0.12] text-[11px] font-medium text-white/80 transition-colors">Colapsar</button>
              </div>
              ${renderOfflineMotivo(res.origen, res.detalle_error)}
              <div>
                <div class="text-[10px] uppercase tracking-wider text-cyan-300/80 font-semibold mb-0.5">Respuesta</div>
                <div class="text-xs text-white/90 leading-relaxed">${escapeHtml(res.respuesta || '')}</div>
              </div>
              ${res.fundamento_normativo ? `
              <div>
                <div class="text-[10px] uppercase tracking-wider text-indigo-300/85 font-semibold mb-0.5">Fundamento</div>
                <div class="text-xs text-indigo-100/90 leading-snug">${escapeHtml(res.fundamento_normativo)}</div>
              </div>` : ''}
              ${res.frase_sugerida ? `
              <div class="rounded-lg bg-[#090B10]/90 border border-cyan-400/25 p-2.5">
                <div class="text-[10px] uppercase tracking-wider text-cyan-300/75 font-semibold mb-1">Frase sugerida para decir en sala</div>
                <div class="text-sm font-semibold text-white leading-snug">${escapeHtml(res.frase_sugerida)}</div>
              </div>` : ''}
            </div>
          `;
          exp.classList.remove('hidden');
          input.value = '';
          syncLiveWindowHeight();
        });
        return;
      }

      const voiceSel = document.getElementById('quick-note-voice-select');
      const vozId = voiceSel ? voiceSel.value : '';
      const current = state.stages[state.liveStageIndex] || state.stages[0];
      const payload = {
        texto: text,
        etapa: current ? current.title : 'Audiencia en curso',
        jurisdiccion: state.jurisdiction,
        voz_id: vozId,
        rol_interviniente: salaState.hablanteActivo || ''
      };
      bridge.evaluar_nota_rapida(JSON.stringify(payload), (raw) => {
        const res = parseJson(raw);
        if (!res.ok) {
          showToast(res.error || 'Error evaluando nota.', 'info');
          return;
        }
        if (res.ultima_por_rol) {
          salaState.ultimaPorRol = res.ultima_por_rol;
          renderSalaCards();
        }
        if (Array.isArray(res.ajustes_en_vivo)) {
          guionPanelState.ajustesEnVivo = res.ajustes_en_vivo;
          renderGuionPanel();
        }
        const r = res.resultado || {};
        const rolTag = res.etiqueta || (SALA_ROL_TAGS[res.rol_interviniente] || '');
        const tagPrefix = rolTag ? `${rolTag} ` : '';
        if (r.hay_objecion || r.hay_reajuste) {
          showAlertCardFromResult(res, text);
        } else {
          const exp = document.getElementById('island-expansion');
          const card = document.getElementById('island-card');
          if (!state.isIslandVisible) toggleIslandVisibility();
          collapseIslandExpansion();
          card.classList.add('border-indigo-500/40');
          exp.innerHTML = `
            <div class="flex items-center justify-between gap-2 flex-wrap">
              <div class="flex items-center gap-1.5 flex-wrap">
                <span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[11px] font-semibold border bg-indigo-500/15 text-indigo-200 border-indigo-500/30">
                  <span class="w-1.5 h-1.5 rounded-full bg-current"></span>
                  ${escapeHtml(tagPrefix)}${escapeHtml(r.causal || 'NOTA EVALUADA')}
                </span>
                ${renderOrigenBadgeTw(r.origen, r.detalle_error)}
              </div>
              <button onclick="collapseIslandExpansion()" class="px-2.5 py-1 rounded-lg bg-white/[0.06] hover:bg-white/[0.12] text-[11px] font-medium text-white/80 transition-colors">Colapsar</button>
            </div>
            ${renderOfflineMotivo(r.origen, r.detalle_error)}
            <div class="rounded-xl bg-[#090B10]/90 border border-white/[0.1] p-3">
              <div class="text-[10px] uppercase tracking-wider text-white/40 font-semibold mb-1">Evaluación del motor</div>
              <div class="text-xs text-white/85 leading-relaxed">${escapeHtml(r.explicacion || 'Nota registrada sin causal de objeción ni contradicción.')}</div>
            </div>
          `;
          exp.classList.remove('hidden');
          syncLiveWindowHeight();
        }
        input.value = '';
      });
    };

    // 7. Cierre efímero y guardado explícito de resumen
    window.saveExecutiveSummary = function () {
      const box = document.getElementById('summary-preview-box');
      if (box && box.classList.contains('hidden')) {
        box.classList.remove('hidden');
        document.getElementById('btn-save-summary').textContent = 'Confirmar y guardar acta';
        return;
      }
      const rad = (document.getElementById('summary-radicado')?.textContent || '').trim();
      bridge.guardar_resumen(JSON.stringify({ radicado: rad }), (raw) => {
        const res = parseJson(raw);
        if (!res.ok) {
          showToast(res.error || 'No se pudo guardar el resumen.', 'info');
          return;
        }
        document.getElementById('finish-modal').classList.add('hidden');
        collapseIslandExpansion();
        showToast('Resumen ejecutivo guardado en gemma-lab/data/resumenes/.', 'success');
      });
    };

    window.closeFinishModal = function (purgedOnly) {
      document.getElementById('finish-modal').classList.add('hidden');
      collapseIslandExpansion();
      if (purgedOnly) {
        salaState.isOpen = false;
        salaState.hablanteActivo = '';
        salaState.mapaVoces = {};
        salaState.ultimaPorRol = {};
        guionPanelState.isOpen = false;
        guionPanelState.checkedQuestions.clear();
        guionPanelState.ajustesEnVivo = [];
        const board = document.getElementById('sala-board');
        if (board) board.classList.add('hidden');
        const guionPanel = document.getElementById('guion-panel');
        if (guionPanel) guionPanel.classList.add('hidden');
        renderSalaCards();
        renderGuionPanel();
        syncLiveWindowHeight();
        bridge.cerrar_efimero(() => {
          showToast('Sesión cerrada. Memoria RAM purgada sin rastros.', 'info');
        });
      }
    };

    // 8. Modo de ventana escritorio sincronizado con la vista activa
    const origSwitchView = window.switchView;
    window.switchView = function (viewName) {
      origSwitchView(viewName);
      if (viewName === 'vivo') {
        document.body.classList.add('desktop-live-mode');
        ensureSalaUI();
        ensureGuionUI();
        const notePanel = document.getElementById('island-note-panel');
        const expPanel = document.getElementById('island-expansion');
        const board = document.getElementById('sala-board');
        const guionPanel = document.getElementById('guion-panel');
        if (notePanel) notePanel.classList.add('hidden');
        if (expPanel) expPanel.classList.add('hidden');
        if (board) board.classList.add('hidden');
        if (guionPanel) guionPanel.classList.add('hidden');
        salaState.isOpen = false;
        guionPanelState.isOpen = false;
        state.isQuickNoteOpen = false;
        lastLiveMode = 'compacto';
        renderSalaCards();
        renderGuionPanel();
        ensureAudioControls();
        if (typeof bridge.iniciar_audio === 'function') {
          const srcSel = document.getElementById('audio-source-select');
          const engSel = document.getElementById('engine-mode-select');
          bridge.iniciar_audio(
            srcSel ? srcSel.value : 'Audio PC · Teams',
            engSel ? engSel.value : 'Local Whisper'
          );
        }
      } else {
        document.body.classList.remove('desktop-live-mode');
        lastLiveMode = null;
        if (typeof bridge.detener_audio === 'function') {
          bridge.detener_audio();
        }
      }
      bridge.cambiar_modo_ventana(viewName);
    };

    cargarRadicados();
    window.renderSavedScripts();
  }

  function boot() {
    if (typeof QWebChannel === 'undefined' || typeof qt === 'undefined' || !qt.webChannelTransport) {
      return;
    }
    new QWebChannel(qt.webChannelTransport, (channel) => {
      if (channel.objects && channel.objects.copilotBridge) {
        wireBridge(channel.objects.copilotBridge);
      }
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
"""


class _CopilotWebPage(QWebEnginePage):
    """QWebEnginePage que registra mensajes de consola JS y errores de carga."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.console_messages: list[tuple[int, str, int, str]] = []

    def javaScriptConsoleMessage(
        self,
        level: QWebEnginePage.JavaScriptConsoleMessageLevel,
        message: str,
        line_number: int,
        source_id: str,
    ) -> None:
        self.console_messages.append((int(level.value), message, line_number, source_id))
        if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
            _LOGGER.warning("JS console error (%s:%s): %s", source_id, line_number, message)
        else:
            _LOGGER.debug("JS console (%s:%s): %s", source_id, line_number, message)


def _iniciar_servidor_ui(html_path: Path) -> tuple[ThreadingHTTPServer, str]:
    """Levanta un servidor HTTP local en 127.0.0.1 (puerto efímero) para evitar bloqueos CORS/file://."""
    ui_dir = html_path.parent.resolve()
    html_name = html_path.name
    local_tailwind = ui_dir / "tailwindcss.js"

    class _UiHandler(SimpleHTTPRequestHandler):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, directory=str(ui_dir), **kwargs)

        def do_GET(self) -> None:  # noqa: N802
            req_path = self.path.split("?", 1)[0]
            if req_path in ("/", f"/{html_name}") and html_path.exists():
                content = html_path.read_text(encoding="utf-8")
                if local_tailwind.exists():
                    content = content.replace(
                        _TAILWIND_CDN_TAG,
                        '<script src="/tailwindcss.js"></script>',
                    )
                body = content.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            super().do_GET()

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            _LOGGER.debug("UI HTTP: " + format, *args)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _UiHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}/{html_name}"


class VentanaCopilotWeb(QMainWindow):
    """Ventana de escritorio con QWebEngineView + QWebChannel cargando copilot_ui.html."""

    ANCHO_VIVO = 980
    ALTO_VIVO_COMPACTO = 82
    ALTO_VIVO_EXPANDIDO = 340
    ALTO_VIVO_GUION = 520
    ALTO_VIVO_SALA = 540

    def __init__(
        self,
        *,
        html_path: Path | None = None,
        bridge: CopilotWebBridge | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)  # type: ignore[arg-type]
        self.html_path = Path(html_path) if html_path is not None else HTML_UI_PATH
        self.bridge = bridge if bridge is not None else CopilotWebBridge(parent=self)
        self._modo_actual = "menu"
        self._vivo_expandido = False
        self._vivo_modo_altura = "compacto"
        self._geometria_normal = (1280, 820)
        self._http_server: ThreadingHTTPServer | None = None
        self._ventana_vivo: QDialog | None = None
        self._shortcut_toggle_vivo: QShortcut | None = None

        self.setWindowTitle("GEMMA Copilot de Audiencias")
        self.resize(*self._geometria_normal)
        self._flags_normales = self.windowFlags()

        self.webview = QWebEngineView(self)
        self._page = _CopilotWebPage(self.webview)
        self.webview.setPage(self._page)
        self._configurar_webview_settings()
        self.setCentralWidget(self.webview)

        self.channel = QWebChannel(self._page)
        self.channel.registerObject("copilotBridge", self.bridge)
        self._page.setWebChannel(self.channel)

        self._instalar_script_adaptador()
        self.bridge.solicitar_modo_ventana.connect(self.aplicar_modo_ventana)
        self.bridge.solicitar_mover_ventana.connect(self._mover_delta)
        self.bridge.solicitar_alto_vivo.connect(self.ajustar_alto_vivo)
        self.bridge.solicitar_estado_vivo.connect(self.ajustar_estado_vivo)

        self._shortcut_toggle = QShortcut(QKeySequence("Ctrl+Shift+H"), self)
        self._shortcut_toggle.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self._shortcut_toggle.activated.connect(self.alternar_visibilidad)

        try:
            self._http_server, url_local = _iniciar_servidor_ui(self.html_path)
            self.webview.load(QUrl(url_local))
        except Exception as exc:
            _LOGGER.warning("No se pudo iniciar servidor local UI (%s); usando file://", exc)
            self.webview.load(QUrl.fromLocalFile(str(self.html_path)))

    def _configurar_webview_settings(self) -> None:
        settings = self.webview.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.AllowRunningInsecureContent, True)

    def _instalar_script_adaptador(self) -> None:
        profile_scripts = self.webview.page().scripts()

        # Inyectar qwebchannel.js antes del adaptador
        qc_script = QWebEngineScript()
        qc_script.setName("gemma_qwebchannel")
        qc_script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        qc_script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        qc_script.setRunsOnSubFrames(False)
        try:
            from PySide6.QtCore import QFile, QIODevice

            qfile = QFile(":/qtwebchannel/qwebchannel.js")
            if qfile.open(QIODevice.OpenModeFlag.ReadOnly):
                qc_script.setSourceCode(bytes(qfile.readAll()).decode("utf-8"))
                qfile.close()
                profile_scripts.insert(qc_script)
        except Exception:
            pass

        adapt_script = QWebEngineScript()
        adapt_script.setName("gemma_copilot_bridge")
        adapt_script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        adapt_script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        adapt_script.setRunsOnSubFrames(False)
        adapt_script.setSourceCode(_ADAPTADOR_JS)
        profile_scripts.insert(adapt_script)

    def _ancho_vivo_actual(self) -> int:
        screen = QApplication.primaryScreen()
        if screen is not None:
            disponible = int(screen.availableGeometry().width() * 0.94)
            if disponible > 0:
                return min(self.ANCHO_VIVO, disponible)
        return self.ANCHO_VIVO

    def _alto_vivo_sala(self) -> int:
        screen = QApplication.primaryScreen()
        if screen is not None:
            disponible = int(screen.availableGeometry().height() * 0.88)
            if disponible > 0:
                return min(self.ALTO_VIVO_SALA, disponible)
        return self.ALTO_VIVO_SALA

    def _crear_ventana_vivo(self) -> QDialog:
        dialog = QDialog(
            None,
            Qt.WindowType.Dialog
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        dialog.setWindowTitle("GEMMA Copilot · En Vivo")
        dialog.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, False)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        dialog.setFixedSize(self._ancho_vivo_actual(), self.ALTO_VIVO_COMPACTO)
        shortcut = QShortcut(QKeySequence("Ctrl+Shift+H"), dialog)
        shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        shortcut.activated.connect(self.alternar_visibilidad)
        self._shortcut_toggle_vivo = shortcut
        return dialog

    def aplicar_modo_ventana(self, modo: str) -> None:
        modo_limpio = str(modo or "menu").strip().lower()
        if modo_limpio == self._modo_actual:
            return
        self._modo_actual = modo_limpio
        was_visible = self.isVisible() or (
            self._ventana_vivo is not None and self._ventana_vivo.isVisible()
        )

        if modo_limpio == "vivo":
            self._geometria_normal = (self.width(), self.height())
            self._vivo_expandido = False
            self._vivo_modo_altura = "compacto"
            self.webview.page().setBackgroundColor(QColor("#0F1420"))

            if self._ventana_vivo is None:
                self._ventana_vivo = self._crear_ventana_vivo()
            layout = self._ventana_vivo.layout()
            if layout is not None and layout.indexOf(self.webview) == -1:
                self.takeCentralWidget()
                layout.addWidget(self.webview)

            ancho_vivo = self._ancho_vivo_actual()
            self._ventana_vivo.setFixedSize(ancho_vivo, self.ALTO_VIVO_COMPACTO)
            screen = QApplication.primaryScreen()
            if screen is not None:
                geo = screen.availableGeometry()
                self._ventana_vivo.move(
                    geo.x() + (geo.width() - ancho_vivo) // 2,
                    geo.y() + 24,
                )
            self.hide()
            if was_visible:
                self._ventana_vivo.show()
                self._ventana_vivo.raise_()
                self._ventana_vivo.activateWindow()
        else:
            self._vivo_expandido = False
            self.webview.page().setBackgroundColor(Qt.GlobalColor.black)
            if self._ventana_vivo is not None:
                self._ventana_vivo.hide()
                layout = self._ventana_vivo.layout()
                if layout is not None:
                    layout.removeWidget(self.webview)
                self.setCentralWidget(self.webview)
                self._ventana_vivo.deleteLater()
                self._ventana_vivo = None
                self._shortcut_toggle_vivo = None
            if self.windowFlags() != self._flags_normales:
                self.setWindowFlags(self._flags_normales)
            self.setMinimumSize(0, 0)
            self.setMaximumSize(16777215, 16777215)
            self.resize(*self._geometria_normal)
            if was_visible:
                self.show()
                self.raise_()
                self.activateWindow()

    def ajustar_estado_vivo(self, modo_altura: str) -> None:
        if self._modo_actual != "vivo" or self._ventana_vivo is None:
            return
        modo = str(modo_altura or "compacto").strip().lower()
        if modo == "guion":
            alto_objetivo = self.ALTO_VIVO_GUION
        elif modo == "sala":
            alto_objetivo = self._alto_vivo_sala()
        elif modo == "expandido":
            alto_objetivo = self.ALTO_VIVO_EXPANDIDO
        else:
            modo = "compacto"
            alto_objetivo = self.ALTO_VIVO_COMPACTO
        if modo == self._vivo_modo_altura and self._ventana_vivo.height() == alto_objetivo:
            return
        self._vivo_modo_altura = modo
        self._vivo_expandido = modo != "compacto"
        self._ventana_vivo.setFixedSize(self._ancho_vivo_actual(), alto_objetivo)

    def ajustar_alto_vivo(self, expandido: bool) -> None:
        self.ajustar_estado_vivo("expandido" if expandido else "compacto")

    def _mover_delta(self, dx: int, dy: int) -> None:
        target = self._ventana_vivo if self._modo_actual == "vivo" and self._ventana_vivo is not None else self
        target.move(target.x() + dx, target.y() + dy)

    def alternar_visibilidad(self) -> None:
        target = self._ventana_vivo if self._modo_actual == "vivo" and self._ventana_vivo is not None else self
        if target.isVisible():
            target.hide()
        else:
            target.show()
            target.raise_()
            target.activateWindow()

    def closeEvent(self, event: Any) -> None:
        if self._ventana_vivo is not None:
            self._ventana_vivo.hide()
            self._ventana_vivo.deleteLater()
            self._ventana_vivo = None
        self.bridge.cerrar_efimero()
        if self._http_server is not None:
            try:
                self._http_server.shutdown()
                self._http_server.server_close()
            except Exception:
                pass
            self._http_server = None
        super().closeEvent(event)


def main_web() -> int:
    app = QApplication.instance() or QApplication([])
    ventana = VentanaCopilotWeb()
    ventana.show()
    return app.exec()
