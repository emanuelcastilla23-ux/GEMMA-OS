"""Menú principal de GEMMA Copilot de Audiencias (PySide6, tema oscuro GEMMA OS)."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .schemas import GuionAudiencia
from .storage import eliminar_guion, listar_guiones

ESTILO_OSCURO = """
QWidget {
    background-color: #0B0E14;
    color: #E5E7EB;
    font-family: "Inter", "Segoe UI", "DejaVu Sans", sans-serif;
    font-size: 13px;
}
QFrame#card, QFrame#panel {
    background-color: #121722;
    border: 1px solid #1F2937;
    border-radius: 12px;
}
QFrame#accionCard {
    background-color: #121722;
    border: 1px solid #1F2937;
    border-radius: 12px;
}
QFrame#accionCard:hover {
    background-color: #171E2E;
    border-color: #6366F1;
}
QFrame#etapaCard {
    background-color: #0F1420;
    border: 1px solid #1F2937;
    border-radius: 10px;
}
QFrame#etapaCard[activa="true"] {
    background-color: #171E30;
    border: 1px solid #6366F1;
}
QLabel#titulo {
    font-size: 24px;
    font-weight: 700;
    color: #F9FAFB;
    letter-spacing: -0.2px;
}
QLabel#subtitulo {
    font-size: 13px;
    color: #9CA3AF;
}
QLabel#seccion {
    font-size: 14px;
    font-weight: 600;
    color: #38BDF8;
}
QLabel#badgeInfo {
    background-color: #1E1B4B;
    color: #A5B4FC;
    border: 1px solid #3730A3;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#contadorChip {
    background-color: #0C4A6E;
    color: #7DD3FC;
    border: 1px solid #0284C7;
    border-radius: 9px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 700;
}
QLabel#cardTitulo {
    font-size: 15px;
    font-weight: 700;
    color: #F3F4F6;
    background: transparent;
}
QLabel#cardDesc {
    font-size: 12px;
    color: #9CA3AF;
    background: transparent;
}
QPushButton {
    background-color: #171E2C;
    border: 1px solid #283244;
    border-radius: 8px;
    color: #E5E7EB;
    padding: 8px 14px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #1F2937;
    border-color: #38BDF8;
}
QPushButton#primario {
    background-color: #6366F1;
    border: 1px solid #818CF8;
    color: #FFFFFF;
}
QPushButton#primario:hover {
    background-color: #4F46E5;
}
QPushButton#enVivo {
    background-color: #0E7490;
    border: 1px solid #38BDF8;
    color: #F0F9FF;
}
QPushButton#enVivo:hover {
    background-color: #0284C7;
}
QPushButton#chipJur {
    background-color: #0F1420;
    border: 1px solid #1F2937;
    border-radius: 14px;
    color: #9CA3AF;
    padding: 5px 12px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton#chipJur:hover {
    border-color: #38BDF8;
    color: #E5E7EB;
}
QPushButton#chipJur:checked {
    background-color: #1E1B4B;
    border: 1px solid #6366F1;
    color: #E0E7FF;
}
QPushButton#peligro {
    background-color: #2A1215;
    border: 1px solid #7F1D1D;
    color: #FCA5A5;
}
QPushButton#peligro:hover {
    background-color: #451A1E;
    border-color: #EF4444;
}
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QListWidget, QTableWidget {
    background-color: #0B0E14;
    border: 1px solid #1F2937;
    border-radius: 8px;
    padding: 6px 9px;
    color: #E5E7EB;
    selection-background-color: #6366F1;
}
QLineEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus {
    border-color: #6366F1;
}
QListWidget::item {
    padding: 8px 10px;
    border-radius: 6px;
}
QListWidget::item:selected {
    background-color: #1E1B4B;
    color: #F3F4F6;
}
QHeaderView::section {
    background-color: #121722;
    color: #9CA3AF;
    border: 1px solid #1F2937;
    padding: 6px;
    font-weight: 600;
}
QScrollArea {
    border: none;
    background: transparent;
}
QScrollBar:vertical {
    background: #0B0E14;
    width: 9px;
}
QScrollBar::handle:vertical {
    background: #1F2937;
    border-radius: 4px;
    min-height: 22px;
}
QScrollBar::handle:vertical:hover {
    background: #374151;
}
"""


class _TarjetaAccion(QFrame):
    """Tarjeta clicable del menú principal con acento superior y subtítulo."""

    clicked = Signal()

    def __init__(
        self,
        titulo: str,
        subtitulo: str,
        acento: str = "#6366F1",
        badge_texto: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("accionCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(6)

        barra = QHBoxLayout()
        barra.setSpacing(8)
        punto = QLabel("●")
        punto.setStyleSheet(f"color: {acento}; font-size: 11px; background: transparent;")
        lbl_t = QLabel(titulo)
        lbl_t.setObjectName("cardTitulo")
        barra.addWidget(punto)
        barra.addWidget(lbl_t, 1)

        self.lbl_badge = QLabel(badge_texto)
        self.lbl_badge.setObjectName("contadorChip")
        self.lbl_badge.setVisible(bool(badge_texto))
        barra.addWidget(self.lbl_badge)

        lbl_s = QLabel(subtitulo)
        lbl_s.setObjectName("cardDesc")
        lbl_s.setWordWrap(True)

        lay.addLayout(barra)
        lay.addWidget(lbl_s)

    def set_badge(self, texto: str) -> None:
        self.lbl_badge.setText(texto)
        self.lbl_badge.setVisible(bool(texto))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class MenuCopilotWidget(QWidget):
    """Pantalla principal con 3 tarjetas clicables y gestor de guiones guardados."""

    solicitar_preparar = Signal()
    solicitar_abrir_guion = Signal(object)  # GuionAudiencia
    solicitar_copilot_vivo = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._construir_ui()
        self.refrescar_guardados()

    def _construir_ui(self) -> None:
        raiz = QVBoxLayout(self)
        raiz.setContentsMargins(28, 24, 28, 24)
        raiz.setSpacing(20)

        # Cabecera
        cabecera = QHBoxLayout()
        titulos = QVBoxLayout()
        titulos.setSpacing(4)
        lbl_titulo = QLabel("GEMMA Copilot de Audiencias")
        lbl_titulo.setObjectName("titulo")
        lbl_sub = QLabel(
            "Preparación procesal modular y barra flotante ultra-silenciosa (Ctrl+Shift+H)"
        )
        lbl_sub.setObjectName("subtitulo")
        titulos.addWidget(lbl_titulo)
        titulos.addWidget(lbl_sub)

        badge_lab = QLabel("LAB · ETAPAS 1 + 2")
        badge_lab.setObjectName("badgeInfo")
        cabecera.addLayout(titulos, 1)
        cabecera.addWidget(badge_lab, 0, Qt.AlignmentFlag.AlignTop)
        raiz.addLayout(cabecera)

        # 3 tarjetas clicables
        fila_cards = QHBoxLayout()
        fila_cards.setSpacing(14)

        self.card_preparar = _TarjetaAccion(
            "Preparar Guion de Audiencia",
            "Vincula radicados de GEMMA OS o PDFs y genera etapas con preguntas por testigo.",
            acento="#6366F1",
        )
        self.card_preparar.clicked.connect(self.solicitar_preparar.emit)

        self.card_vivo = _TarjetaAccion(
            "Iniciar Copilot en Vivo",
            "Abre la barra flotante silenciosa con alertas de objeción, reajustes y notas efímeras.",
            acento="#38BDF8",
            badge_texto="Ctrl+Shift+H",
        )
        self.card_vivo.clicked.connect(self.solicitar_copilot_vivo.emit)

        self.card_guardados = _TarjetaAccion(
            "Guiones Guardados",
            "Consulta, abre o elimina tus guiones locales guardados para audiencia.",
            acento="#10B981",
            badge_texto="0",
        )
        self.card_guardados.clicked.connect(self.refrescar_guardados)

        fila_cards.addWidget(self.card_preparar, 1)
        fila_cards.addWidget(self.card_vivo, 1)
        fila_cards.addWidget(self.card_guardados, 1)
        raiz.addLayout(fila_cards)

        # Panel de lista de guiones guardados
        col_lista = QFrame()
        col_lista.setObjectName("card")
        lay_lista = QVBoxLayout(col_lista)
        lay_lista.setContentsMargins(18, 16, 18, 16)
        lay_lista.setSpacing(12)

        top_lista = QHBoxLayout()
        lbl_g = QLabel("Biblioteca de Guiones Guardados")
        lbl_g.setObjectName("seccion")
        self.lbl_contador = QLabel("0 guiones")
        self.lbl_contador.setObjectName("contadorChip")
        top_lista.addWidget(lbl_g)
        top_lista.addStretch(1)
        top_lista.addWidget(self.lbl_contador)
        lay_lista.addLayout(top_lista)

        self.lista_guiones = QListWidget()
        self.lista_guiones.itemDoubleClicked.connect(lambda _item: self._abrir_seleccionado())
        lay_lista.addWidget(self.lista_guiones, 1)

        barra_btn = QHBoxLayout()
        barra_btn.setSpacing(8)
        btn_abrir = QPushButton("Abrir seleccionado")
        btn_abrir.setObjectName("primario")
        btn_abrir.clicked.connect(self._abrir_seleccionado)

        btn_refrescar = QPushButton("Actualizar")
        btn_refrescar.clicked.connect(self.refrescar_guardados)

        btn_eliminar = QPushButton("Eliminar")
        btn_eliminar.setObjectName("peligro")
        btn_eliminar.clicked.connect(self._eliminar_seleccionado)

        barra_btn.addWidget(btn_abrir)
        barra_btn.addWidget(btn_refrescar)
        barra_btn.addStretch(1)
        barra_btn.addWidget(btn_eliminar)
        lay_lista.addLayout(barra_btn)

        raiz.addWidget(col_lista, 1)

    def refrescar_guardados(self) -> None:
        self.lista_guiones.clear()
        guiones = listar_guiones()
        total = len(guiones)
        self.card_guardados.set_badge(str(total))
        self.lbl_contador.setText(f"{total} guion" if total == 1 else f"{total} guiones")

        if not guiones:
            placeholder = QListWidgetItem("Aún no hay guiones guardados. Crea el primero desde «Preparar Guion de Audiencia».")
            placeholder.setFlags(Qt.ItemFlag.NoItemFlags)
            self.lista_guiones.addItem(placeholder)
            return

        for guion in guiones:
            rad = f" · Rad. {guion.radicado}" if guion.radicado else ""
            texto = f"[{guion.jurisdiccion.upper()}]  {guion.titulo}{rad}  —  {guion.rol_procesal}"
            item = QListWidgetItem(texto)
            item.setData(Qt.ItemDataRole.UserRole, guion)
            self.lista_guiones.addItem(item)

    def _guion_seleccionado(self) -> GuionAudiencia | None:
        item = self.lista_guiones.currentItem()
        if item is None:
            return None
        data = item.data(Qt.ItemDataRole.UserRole)
        return data if isinstance(data, GuionAudiencia) else None

    def _abrir_seleccionado(self) -> None:
        guion = self._guion_seleccionado()
        if guion is None:
            QMessageBox.information(self, "Guiones Guardados", "Selecciona un guion de la lista.")
            return
        self.solicitar_abrir_guion.emit(guion)

    def _eliminar_seleccionado(self) -> None:
        guion = self._guion_seleccionado()
        if guion is None:
            return
        resp = QMessageBox.question(
            self,
            "Eliminar guion",
            f"¿Eliminar el guion «{guion.titulo}»?",
        )
        if resp == QMessageBox.StandardButton.Yes:
            eliminar_guion(guion.guion_id)
            self.refrescar_guardados()
