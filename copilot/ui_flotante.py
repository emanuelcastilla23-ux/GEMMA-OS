"""Barra flotante ultra-silenciosa para GEMMA Copilot en Vivo (Etapa 2).

- Sin bordes, arrastrable, Always-on-Top (`Qt.WindowStaysOnTopHint`).
- Compacta por defecto; se expande solo ante alerta (Objeción / Reajuste) o Nota rápida.
- Atajo `Ctrl+Shift+H` (`QShortcut`) para ocultar/mostrar al instante.
- Efímera por defecto: historial solo en RAM, se limpia al cerrar salvo «Guardar resumen».
"""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .engine import evaluar_intervencion_en_vivo
from .schemas import GuionAudiencia

RESUMENES_DIR = Path(__file__).resolve().parent.parent / "data" / "resumenes"

_ESTILO_BARRA = """
QFrame#shell {
    background-color: #0B0E14;
    border: 1px solid #1F2937;
    border-radius: 12px;
}
QFrame#shell[alerta="objecion"] {
    background-color: #160D10;
    border: 2px solid #EF4444;
    border-radius: 12px;
}
QFrame#shell[alerta="reajuste"] {
    background-color: #14120B;
    border: 2px solid #F59E0B;
    border-radius: 12px;
}
QLabel {
    color: #E5E7EB;
    background: transparent;
    font-family: "Inter", "Segoe UI", "DejaVu Sans", sans-serif;
    font-size: 12px;
}
QLabel#etapaLbl {
    color: #F9FAFB;
    font-weight: 700;
    font-size: 12px;
}
QLabel#alertaTituloObj {
    color: #FCA5A5;
    font-weight: 700;
    font-size: 12px;
}
QLabel#alertaTituloReaj {
    color: #FCD34D;
    font-weight: 700;
    font-size: 12px;
}
QLabel#fraseBox {
    background-color: #121722;
    border: 1px solid #374151;
    border-radius: 8px;
    padding: 7px 9px;
    color: #F3F4F6;
    font-size: 12px;
}
QPushButton {
    background-color: #121722;
    border: 1px solid #1F2937;
    border-radius: 7px;
    color: #E5E7EB;
    padding: 4px 8px;
    font-size: 11px;
    font-weight: 600;
}
QPushButton:hover {
    border-color: #38BDF8;
    background-color: #1A2232;
}
QPushButton#pausaBtn:checked {
    background-color: #291F0B;
    border-color: #F59E0B;
    color: #FCD34D;
}
QPushButton#guardarBtn {
    background-color: #1E1B4B;
    border: 1px solid #6366F1;
    color: #E0E7FF;
}
QPushButton#guardarBtn:hover {
    background-color: #312E81;
}
QPushButton#cerrarBtn:hover {
    background-color: #451A1E;
    border-color: #EF4444;
    color: #FCA5A5;
}
QLineEdit {
    background-color: #121722;
    border: 1px solid #283244;
    border-radius: 7px;
    padding: 5px 8px;
    color: #F3F4F6;
    font-size: 12px;
}
QLineEdit:focus {
    border-color: #6366F1;
}
"""


class BarraFlotanteCopilot(QWidget):
    """Barra flotante compacta, arrastrable y efímera para audiencias en vivo."""

    resumen_guardado = Signal(str)

    def __init__(
        self,
        guion: GuionAudiencia | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle("GEMMA Copilot — En Vivo")

        self._guion: GuionAudiencia | None = guion
        self._etapas: list[str] = self._extraer_etapas(guion)
        self._idx_etapa: int = 0
        self._pausado: bool = False
        self._drag_offset: QPoint | None = None

        # Estado efímero (solo RAM; se limpia al cerrar)
        self._historial_notas: list[dict[str, Any]] = []
        self._historial_alertas: list[dict[str, Any]] = []
        self._alerta_actual: dict[str, Any] | None = None

        self._construir_ui()
        self._configurar_atajo()
        self._actualizar_estado_visual()
        self._ajustar_compacto()

    @staticmethod
    def _extraer_etapas(guion: GuionAudiencia | None) -> list[str]:
        if guion and guion.etapas:
            return [f"{e.orden}. {e.nombre}" for e in guion.etapas]
        return [
            "1. Instalación",
            "2. Interrogatorio",
            "3. Contrainterrogatorio",
            "4. Alegatos",
        ]

    def _construir_ui(self) -> None:
        self.setStyleSheet(_ESTILO_BARRA)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.shell = QFrame()
        self.shell.setObjectName("shell")
        self.shell.setProperty("alerta", "none")
        outer.addWidget(self.shell)

        self._lay_shell = QVBoxLayout(self.shell)
        self._lay_shell.setContentsMargins(10, 7, 10, 7)
        self._lay_shell.setSpacing(6)

        # ---- Fila compacta principal ----
        fila = QHBoxLayout()
        fila.setSpacing(6)

        self.lbl_dot = QLabel("●")
        self.lbl_dot.setStyleSheet("color: #10B981; font-size: 12px;")
        self.lbl_dot.setToolTip("Escucha activa")

        self.btn_prev = QPushButton("‹")
        self.btn_prev.setFixedWidth(24)
        self.btn_prev.setToolTip("Etapa anterior")
        self.btn_prev.clicked.connect(self._etapa_anterior)

        self.lbl_etapa = QLabel(self._etapas[0])
        self.lbl_etapa.setObjectName("etapaLbl")
        self.lbl_etapa.setMinimumWidth(145)
        self.lbl_etapa.setMaximumWidth(230)

        self.btn_next = QPushButton("›")
        self.btn_next.setFixedWidth(24)
        self.btn_next.setToolTip("Etapa siguiente")
        self.btn_next.clicked.connect(self._etapa_siguiente)

        self.btn_pausa = QPushButton("Pausar escucha")
        self.btn_pausa.setObjectName("pausaBtn")
        self.btn_pausa.setCheckable(True)
        self.btn_pausa.clicked.connect(self._alternar_pausa)

        self.btn_nota = QPushButton("Nota rápida")
        self.btn_nota.clicked.connect(self._alternar_nota)

        self.btn_cerrar = QPushButton("×")
        self.btn_cerrar.setObjectName("cerrarBtn")
        self.btn_cerrar.setFixedWidth(26)
        self.btn_cerrar.setToolTip("Cerrar (borra notas efímeras)")
        self.btn_cerrar.clicked.connect(self.close)

        fila.addWidget(self.lbl_dot)
        fila.addWidget(self.btn_prev)
        fila.addWidget(self.lbl_etapa)
        fila.addWidget(self.btn_next)
        fila.addWidget(self.btn_pausa)
        fila.addWidget(self.btn_nota)
        fila.addWidget(self.btn_cerrar)
        self._lay_shell.addLayout(fila)

        # ---- Panel desplegable inteligente (oculto por defecto) ----
        self.panel_expandido = QFrame()
        self.panel_expandido.setVisible(False)
        lay_exp = QVBoxLayout(self.panel_expandido)
        lay_exp.setContentsMargins(0, 4, 0, 2)
        lay_exp.setSpacing(6)

        # Bloque de alerta (Objeción / Reajuste)
        self.box_alerta = QFrame()
        self.box_alerta.setVisible(False)
        lay_al = QVBoxLayout(self.box_alerta)
        lay_al.setContentsMargins(0, 0, 0, 0)
        lay_al.setSpacing(4)

        top_al = QHBoxLayout()
        self.lbl_alerta_titulo = QLabel("")
        btn_descartar = QPushButton("Descartar")
        btn_descartar.clicked.connect(self._ocultar_alerta)
        top_al.addWidget(self.lbl_alerta_titulo, 1)
        top_al.addWidget(btn_descartar)

        self.lbl_alerta_detalle = QLabel("")
        self.lbl_alerta_detalle.setWordWrap(True)
        self.lbl_alerta_detalle.setStyleSheet("color: #9CA3AF; font-size: 11px;")

        self.lbl_frase_sugerida = QLabel("")
        self.lbl_frase_sugerida.setObjectName("fraseBox")
        self.lbl_frase_sugerida.setWordWrap(True)

        lay_al.addLayout(top_al)
        lay_al.addWidget(self.lbl_alerta_detalle)
        lay_al.addWidget(self.lbl_frase_sugerida)
        lay_exp.addWidget(self.box_alerta)

        # Bloque de Nota rápida
        self.box_nota = QFrame()
        self.box_nota.setVisible(False)
        lay_n = QVBoxLayout(self.box_nota)
        lay_n.setContentsMargins(0, 0, 0, 0)
        lay_n.setSpacing(5)

        fila_nota = QHBoxLayout()
        self.txt_nota = QLineEdit()
        self.txt_nota.setPlaceholderText("Escribe nota rápida o frase escuchada y pulsa Enter...")
        self.txt_nota.returnPressed.connect(self._enviar_nota_rapida)
        self.txt_nota.textChanged.connect(self._al_escribir_nota)

        self.btn_evaluar = QPushButton("Evaluar")
        self.btn_evaluar.clicked.connect(self._enviar_nota_rapida)
        fila_nota.addWidget(self.txt_nota, 1)
        fila_nota.addWidget(self.btn_evaluar)
        lay_n.addLayout(fila_nota)

        fila_pie = QHBoxLayout()
        self.lbl_ram_info = QLabel("Efímero (RAM): 0 notas · 0 alertas")
        self.lbl_ram_info.setStyleSheet("color: #6B7280; font-size: 11px;")
        self.btn_guardar_resumen = QPushButton("Guardar resumen")
        self.btn_guardar_resumen.setObjectName("guardarBtn")
        self.btn_guardar_resumen.clicked.connect(self.guardar_resumen)
        fila_pie.addWidget(self.lbl_ram_info, 1)
        fila_pie.addWidget(self.btn_guardar_resumen)
        lay_n.addLayout(fila_pie)

        lay_exp.addWidget(self.box_nota)
        self._lay_shell.addWidget(self.panel_expandido)

    def _configurar_atajo(self) -> None:
        self._shortcut_toggle = QShortcut(QKeySequence("Ctrl+Shift+H"), self)
        self._shortcut_toggle.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self._shortcut_toggle.activated.connect(self.alternar_visibilidad)

    # ------------------------------------------------------------------
    # API pública y controles
    # ------------------------------------------------------------------

    def cargar_guion(self, guion: GuionAudiencia | None) -> None:
        self._guion = guion
        self._etapas = self._extraer_etapas(guion)
        self._idx_etapa = 0
        self.lbl_etapa.setText(self._etapas[0])

    @property
    def esta_expandida(self) -> bool:
        return not self.panel_expandido.isHidden()

    @property
    def historial_notas(self) -> list[dict[str, Any]]:
        return self._historial_notas

    @property
    def historial_alertas(self) -> list[dict[str, Any]]:
        return self._historial_alertas

    def alternar_visibilidad(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()

    def _etapa_anterior(self) -> None:
        if self._idx_etapa > 0:
            self._idx_etapa -= 1
            self.lbl_etapa.setText(self._etapas[self._idx_etapa])

    def _etapa_siguiente(self) -> None:
        if self._idx_etapa < len(self._etapas) - 1:
            self._idx_etapa += 1
            self.lbl_etapa.setText(self._etapas[self._idx_etapa])

    def _alternar_pausa(self) -> None:
        self._pausado = self.btn_pausa.isChecked()
        self.btn_pausa.setText("Reanudar escucha" if self._pausado else "Pausar escucha")
        self._actualizar_estado_visual()

    def _alternar_nota(self) -> None:
        mostrar = self.box_nota.isHidden()
        self.box_nota.setVisible(mostrar)
        self._sincronizar_expansion()
        if mostrar:
            self.txt_nota.setFocus()

    def _al_escribir_nota(self, texto: str) -> None:
        if texto.strip() and self.box_nota.isHidden():
            self.box_nota.setVisible(True)
            self._sincronizar_expansion()

    def _actualizar_estado_visual(self) -> None:
        if self._pausado:
            self.lbl_dot.setStyleSheet("color: #F59E0B; font-size: 12px;")
            self.lbl_dot.setToolTip("Escucha en pausa")
        else:
            self.lbl_dot.setStyleSheet("color: #10B981; font-size: 12px;")
            self.lbl_dot.setToolTip("Escucha activa")
        self.lbl_ram_info.setText(
            f"Efímero (RAM): {len(self._historial_notas)} notas · {len(self._historial_alertas)} alertas"
        )

    def _refrescar_borde_shell(self, modo: str) -> None:
        self.shell.setProperty("alerta", modo)
        self.shell.style().unpolish(self.shell)
        self.shell.style().polish(self.shell)

    def _sincronizar_expansion(self) -> None:
        necesita = (not self.box_alerta.isHidden()) or (not self.box_nota.isHidden())
        self.panel_expandido.setVisible(necesita)
        self.adjustSize()

    def _ajustar_compacto(self) -> None:
        self.box_alerta.setVisible(False)
        self.box_nota.setVisible(False)
        self.panel_expandido.setVisible(False)
        self._refrescar_borde_shell("none")
        self.adjustSize()

    def _ocultar_alerta(self) -> None:
        self._alerta_actual = None
        self.box_alerta.setVisible(False)
        self._refrescar_borde_shell("none")
        self._sincronizar_expansion()

    def mostrar_alerta(self, resultado: dict[str, Any]) -> None:
        """Despliega la barra si hay Objeción o Contradicción / Reajuste."""
        hay_obj = bool(resultado.get("hay_objecion"))
        hay_reaj = bool(resultado.get("hay_reajuste"))
        if not (hay_obj or hay_reaj):
            return

        self._alerta_actual = resultado
        self._historial_alertas.append(
            {
                "hora": datetime.now().strftime("%H:%M:%S"),
                "etapa": self._etapas[self._idx_etapa],
                **resultado,
            }
        )
        causal = resultado.get("causal") or ("Objeción" if hay_obj else "Reajuste de pregunta")
        fund = resultado.get("fundamento") or ""
        if hay_obj:
            self._refrescar_borde_shell("objecion")
            self.lbl_alerta_titulo.setObjectName("alertaTituloObj")
            self.lbl_alerta_titulo.setText(f"OBJECIÓN · {causal}")
            self.lbl_frase_sugerida.setText(resultado.get("frase_juez") or "")
        else:
            self._refrescar_borde_shell("reajuste")
            self.lbl_alerta_titulo.setObjectName("alertaTituloReaj")
            self.lbl_alerta_titulo.setText(f"REAJUSTE · {causal}")
            self.lbl_frase_sugerida.setText(resultado.get("pregunta_sugerida") or "")

        self.lbl_alerta_titulo.style().unpolish(self.lbl_alerta_titulo)
        self.lbl_alerta_titulo.style().polish(self.lbl_alerta_titulo)
        self.lbl_alerta_detalle.setText(
            f"{fund} — {resultado.get('explicacion', '')}".strip(" —")
        )
        self.box_alerta.setVisible(True)
        self._actualizar_estado_visual()
        self._sincronizar_expansion()

    def procesar_evento(self, texto_evento: str) -> dict[str, Any]:
        """Evalúa una intervención contra el motor y actualiza la barra si aplica."""
        etapa = self._etapas[self._idx_etapa]
        jur = self._guion.jurisdiccion if self._guion else "civil"
        res = evaluar_intervencion_en_vivo(
            guion=self._guion,
            etapa_actual=etapa,
            texto_evento=texto_evento,
            jurisdiccion=jur,
        )
        if res.get("hay_objecion") or res.get("hay_reajuste"):
            self.mostrar_alerta(res)
        return res

    def _enviar_nota_rapida(self) -> None:
        texto = self.txt_nota.text().strip()
        if not texto:
            return
        self._historial_notas.append(
            {
                "hora": datetime.now().strftime("%H:%M:%S"),
                "etapa": self._etapas[self._idx_etapa],
                "texto": texto,
            }
        )
        self.txt_nota.clear()
        self._actualizar_estado_visual()
        if not self._pausado:
            self.procesar_evento(texto)

    def guardar_resumen(self, directorio: Path | None = None) -> Path:
        """Persiste explícitamente el resumen efímero en JSON y Markdown."""
        destino = Path(directorio) if directorio is not None else RESUMENES_DIR
        destino.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        titulo = self._guion.titulo if self._guion else "Audiencia sin guion"
        jurisdiccion = self._guion.jurisdiccion if self._guion else "civil"

        payload = {
            "titulo": titulo,
            "jurisdiccion": jurisdiccion,
            "fecha": datetime.now().isoformat(timespec="seconds"),
            "etapa_final": self._etapas[self._idx_etapa],
            "notas": list(self._historial_notas),
            "alertas": list(self._historial_alertas),
        }
        ruta_json = destino / f"resumen_{ts}.json"
        ruta_md = destino / f"resumen_{ts}.md"
        ruta_json.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        lineas = [
            f"# Resumen Copilot en Vivo — {titulo}",
            f"- **Jurisdicción:** {jurisdiccion}",
            f"- **Etapa final:** {payload['etapa_final']}",
            f"- **Fecha:** {payload['fecha']}",
            "",
            "## Alertas detectadas",
        ]
        if self._historial_alertas:
            for a in self._historial_alertas:
                frase = a.get("frase_juez") or a.get("pregunta_sugerida") or ""
                lineas.append(f"- [{a['hora']}] **{a.get('tipo', '').upper()}** ({a.get('causal', '')}): {frase}")
        else:
            lineas.append("- Sin alertas.")

        lineas.extend(["", "## Notas rápidas"])
        if self._historial_notas:
            for n in self._historial_notas:
                lineas.append(f"- [{n['hora']}] ({n['etapa']}) {n['texto']}")
        else:
            lineas.append("- Sin notas.")

        ruta_md.write_text("\n".join(lineas) + "\n", encoding="utf-8")
        self.lbl_ram_info.setText(f"Guardado: {ruta_json.name}")
        self.resumen_guardado.emit(str(ruta_json))
        return ruta_json

    def limpiar_memoria(self) -> None:
        """Borra todo el historial efímero en RAM."""
        self._historial_notas.clear()
        self._historial_alertas.clear()
        self._alerta_actual = None
        if hasattr(self, "txt_nota"):
            self.txt_nota.clear()
        self._ajustar_compacto()
        self._actualizar_estado_visual()

    # ------------------------------------------------------------------
    # Arrastrar ventana sin bordes y limpieza al cerrar
    # ------------------------------------------------------------------

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        self.limpiar_memoria()
        super().closeEvent(event)


def abrir_barra_flotante(guion: GuionAudiencia | None = None) -> BarraFlotanteCopilot:
    """Crea y muestra la barra flotante centrada en la parte superior."""
    barra = BarraFlotanteCopilot(guion=guion)
    screen = QApplication.primaryScreen()
    if screen is not None:
        geo = screen.availableGeometry()
        barra.move(geo.center().x() - barra.sizeHint().width() // 2, geo.top() + 18)
    barra.show()
    barra.raise_()
    return barra
