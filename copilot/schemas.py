"""Modelos de datos para guiones de audiencia de GEMMA Copilot."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from typing import Any
from uuid import uuid4


def _ahora_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class PreguntaTestigo:
    """Pregunta preparada para interrogatorio o contrainterrogatorio."""

    testigo: str
    texto: str
    objetivo: str = ""
    tipo: str = "directo"  # directo | contrainterrogatorio | redirecto | aclaracion
    orden: int = 1
    respuesta_esperada: str = ""
    alerta_objecion: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PreguntaTestigo:
        return cls(
            testigo=str(data.get("testigo", "")).strip(),
            texto=str(data.get("texto", "")).strip(),
            objetivo=str(data.get("objetivo", "")).strip(),
            tipo=str(data.get("tipo", "directo")).strip() or "directo",
            orden=int(data.get("orden", 1) or 1),
            respuesta_esperada=str(data.get("respuesta_esperada", "")).strip(),
            alerta_objecion=str(data.get("alerta_objecion", "")).strip(),
        )


@dataclass
class AlertaObjecion:
    """Causal procesal de objeción y respuesta rápida sugerida."""

    codigo: str
    nombre: str
    fundamento: str
    descripcion: str
    respuesta_sugerida: str = ""
    aplica_a: str = "ambos"  # directo | contrainterrogatorio | ambos

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AlertaObjecion:
        return cls(
            codigo=str(data.get("codigo", "")).strip(),
            nombre=str(data.get("nombre", "")).strip(),
            fundamento=str(data.get("fundamento", "")).strip(),
            descripcion=str(data.get("descripcion", "")).strip(),
            respuesta_sugerida=str(data.get("respuesta_sugerida", "")).strip(),
            aplica_a=str(data.get("aplica_a", "ambos")).strip() or "ambos",
        )


@dataclass
class EtapaAudiencia:
    """Etapa procesal dentro de un guion de audiencia."""

    orden: int
    nombre: str
    objetivo: str
    turno_principal: str
    fundamento: str = ""
    duracion_min: int = 10
    intervencion_sugerida: str = ""
    preguntas: list[PreguntaTestigo] = field(default_factory=list)
    notas: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "orden": self.orden,
            "nombre": self.nombre,
            "objetivo": self.objetivo,
            "turno_principal": self.turno_principal,
            "fundamento": self.fundamento,
            "duracion_min": self.duracion_min,
            "intervencion_sugerida": self.intervencion_sugerida,
            "preguntas": [p.to_dict() for p in self.preguntas],
            "notas": self.notas,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EtapaAudiencia:
        preguntas_raw = data.get("preguntas") or []
        return cls(
            orden=int(data.get("orden", 1) or 1),
            nombre=str(data.get("nombre", "")).strip(),
            objetivo=str(data.get("objetivo", "")).strip(),
            turno_principal=str(data.get("turno_principal", "")).strip(),
            fundamento=str(data.get("fundamento", "")).strip(),
            duracion_min=int(data.get("duracion_min", 10) or 10),
            intervencion_sugerida=str(data.get("intervencion_sugerida", "")).strip(),
            preguntas=[
                PreguntaTestigo.from_dict(p)
                for p in preguntas_raw
                if isinstance(p, dict)
            ],
            notas=str(data.get("notas", "")).strip(),
        )


@dataclass
class GuionAudiencia:
    """Guion completo estructurado para preparación y uso en audiencia."""

    titulo: str
    jurisdiccion: str  # civil | familia | penal | laboral
    rol_procesal: str
    radicado: str = ""
    hechos_resumen: str = ""
    testigos: list[str] = field(default_factory=list)
    documentos_fuente: list[str] = field(default_factory=list)
    etapas: list[EtapaAudiencia] = field(default_factory=list)
    alertas_objecion: list[AlertaObjecion] = field(default_factory=list)
    observaciones: str = ""
    modelo_ia: str = ""
    origen: str = "plantilla_local"  # gemini | plantilla_local | manual
    guion_id: str = field(default_factory=lambda: uuid4().hex[:12])
    creado_en: str = field(default_factory=_ahora_iso)
    actualizado_en: str = field(default_factory=_ahora_iso)

    def tocar(self) -> None:
        self.actualizado_en = _ahora_iso()

    def to_dict(self) -> dict[str, Any]:
        return {
            "guion_id": self.guion_id,
            "titulo": self.titulo,
            "jurisdiccion": self.jurisdiccion,
            "rol_procesal": self.rol_procesal,
            "radicado": self.radicado,
            "hechos_resumen": self.hechos_resumen,
            "testigos": list(self.testigos),
            "documentos_fuente": list(self.documentos_fuente),
            "etapas": [e.to_dict() for e in self.etapas],
            "alertas_objecion": [a.to_dict() for a in self.alertas_objecion],
            "observaciones": self.observaciones,
            "modelo_ia": self.modelo_ia,
            "origen": self.origen,
            "creado_en": self.creado_en,
            "actualizado_en": self.actualizado_en,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> GuionAudiencia:
        jurisdiccion = str(data.get("jurisdiccion", "civil")).strip().lower()
        titulo = str(data.get("titulo", "")).strip() or "Guion sin título"
        rol = str(data.get("rol_procesal", "")).strip() or "Apoderado"
        return cls(
            guion_id=str(data.get("guion_id") or uuid4().hex[:12]).strip(),
            titulo=titulo,
            jurisdiccion=jurisdiccion,
            rol_procesal=rol,
            radicado=str(data.get("radicado", "")).strip(),
            hechos_resumen=str(data.get("hechos_resumen", "")).strip(),
            testigos=[str(t).strip() for t in (data.get("testigos") or []) if str(t).strip()],
            documentos_fuente=[
                str(d).strip()
                for d in (data.get("documentos_fuente") or [])
                if str(d).strip()
            ],
            etapas=[
                EtapaAudiencia.from_dict(e)
                for e in (data.get("etapas") or [])
                if isinstance(e, dict)
            ],
            alertas_objecion=[
                AlertaObjecion.from_dict(a)
                for a in (data.get("alertas_objecion") or [])
                if isinstance(a, dict)
            ],
            observaciones=str(data.get("observaciones", "")).strip(),
            modelo_ia=str(data.get("modelo_ia", "")).strip(),
            origen=str(data.get("origen", "plantilla_local")).strip() or "plantilla_local",
            creado_en=str(data.get("creado_en") or _ahora_iso()),
            actualizado_en=str(data.get("actualizado_en") or _ahora_iso()),
        )

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    @classmethod
    def from_json(cls, raw: str) -> GuionAudiencia:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("El JSON del guion debe ser un objeto.")
        return cls.from_dict(data)
