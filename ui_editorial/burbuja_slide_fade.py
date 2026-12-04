from PySide6.QtCore import QEasingCurve, QParallelAnimationGroup, QPoint, QPropertyAnimation, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

try:
    from ui_editorial.fuentes_macos import crear_fuente_mac
    from ui_editorial.temas_ui import MODOS_BASE, color_texto_legible
    from ui_editorial.efecto_hover_cinetico import aplicar_hover_cinetico
except ImportError:
    from fuentes_macos import crear_fuente_mac
    from temas_ui import MODOS_BASE, color_texto_legible
    from efecto_hover_cinetico import aplicar_hover_cinetico

_ALTURA_LIBRE = 16777215


class BurbujaChatAnimada(QFrame):
    """Burbuja editorial con cabecera hairline 1px, color del motor y entrada OutQuint."""

    def __init__(
        self,
        texto: str,
        es_usuario: bool = False,
        acento: str = "#38BDF8",
        texto_acento: str = "#0F172A",
        es_claro: bool = False,
        font_size: int = 13,
        etiqueta_autor: str | None = None,
        color_motor: str | None = None,
        animar: bool = True,
        parent=None,
    ):
        super().__init__(parent)
        self._grupo = None
        self._es_usuario = es_usuario
        self._acento = acento
        self._color_motor = color_motor or ("#0284C7" if es_claro else "#38BDF8")
        self._font_size = font_size
        self._tema = dict(MODOS_BASE["oscuro"])
        self.setObjectName("BurbujaHUDUser" if es_usuario else "BurbujaHUDAI")

        if es_usuario:
            self.setStyleSheet(
                f"QFrame#BurbujaHUDUser{{background:{acento};border:none;border-radius:14px;}}"
            )
            fg = texto_acento
            tag_fg = texto_acento
            sep_c = "rgba(15,23,42,0.18)" if texto_acento == "#0F172A" else "rgba(255,255,255,0.22)"
            autor = (etiqueta_autor or "01 · CONSULTA").upper()
            peso = QFont.Weight.Medium
        else:
            bg = "#F1F5F9" if es_claro else "#111927"
            bd = "#CBD5E1" if es_claro else "#22304A"
            fg = "#0F172A" if es_claro else "#E2E8F0"
            tag_fg = color_motor or ("#0284C7" if es_claro else "#38BDF8")
            sep_c = "#CBD5E1" if es_claro else "#1E293B"
            autor = (etiqueta_autor or "GEMMA OS · RESPUESTA").upper()
            self.setStyleSheet(
                f"QFrame#BurbujaHUDAI{{background:{bg};border:1px solid {bd};border-radius:14px;}}"
            )
            peso = QFont.Weight.Normal
        self._peso = peso

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 9, 14, 11)
        root.setSpacing(6)

        header = QWidget()
        header.setStyleSheet(f"border-bottom:1px solid {sep_c};background:transparent;")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(0, 0, 0, 4)

        self._lbl_tag = QLabel(autor)
        self._lbl_tag.setFont(crear_fuente_mac(8, QFont.Weight.Bold, 104.0))
        self._lbl_tag.setStyleSheet(f"color:{tag_fg};border:none;background:transparent;")
        hl.addWidget(self._lbl_tag)
        hl.addStretch()
        root.addWidget(header)

        self._lbl_texto = QLabel(texto)
        self._lbl_texto.setWordWrap(True)
        self._lbl_texto.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._lbl_texto.setFont(crear_fuente_mac(font_size, peso, 98.5))
        self._lbl_texto.setStyleSheet(f"color:{fg};border:none;background:transparent;")
        root.addWidget(self._lbl_texto)
        self._separador = header

        aplicar_hover_cinetico(self, color_acento=(acento if es_usuario else self._color_motor), radio=14.0)

        if animar:
            self.iniciar_entrada()

    def aplicar_tema(self, paleta: dict) -> None:
        self._tema = dict(paleta)
        if self._es_usuario:
            background = paleta["acento"]
            foreground = paleta["texto_acento"]
            tag = foreground
        else:
            background = paleta["bg_sub"]
            foreground = paleta["texto"]
            tag = color_texto_legible(self._color_motor, background)
        self.setStyleSheet(
            "QFrame#%s{background:%s;border:%s;border-radius:14px}"
            % (
                "BurbujaHUDUser" if self._es_usuario else "BurbujaHUDAI",
                background,
                "none" if self._es_usuario else "1px solid " + paleta["borde"],
            )
        )
        self._separador.setStyleSheet(
            "border-bottom:1px solid %s;background:transparent;" % paleta["borde"]
        )
        self._lbl_tag.setStyleSheet(
            "color:%s;border:none;background:transparent;" % tag
        )
        tamano = paleta["font_size"] if self._font_size >= 12 else self._font_size
        self._lbl_texto.setFont(crear_fuente_mac(tamano, self._peso, 98.5))
        self._lbl_texto.setStyleSheet(
            "color:%s;border:none;background:transparent;" % foreground
        )

    def iniciar_entrada(self) -> None:
        if self._grupo is not None:
            self._grupo.stop()
            self._limpiar()
        self.setMaximumHeight(_ALTURA_LIBRE)
        ef = QGraphicsOpacityEffect(self)
        ef.setOpacity(0.0)
        self.setGraphicsEffect(ef)

        p_fin = self.pos()
        self._pos_fin = p_fin
        p_ini = QPoint(p_fin.x(), p_fin.y() + 14)
        self.move(p_ini)

        a_op = QPropertyAnimation(ef, b"opacity", self)
        a_op.setDuration(240)
        a_op.setStartValue(0.0)
        a_op.setEndValue(1.0)
        a_op.setEasingCurve(QEasingCurve.Type.OutQuint)

        a_pos = QPropertyAnimation(self, b"pos", self)
        a_pos.setDuration(240)
        a_pos.setStartValue(p_ini)
        a_pos.setEndValue(p_fin)
        a_pos.setEasingCurve(QEasingCurve.Type.OutQuint)

        self._grupo = QParallelAnimationGroup(self)
        self._grupo.addAnimation(a_op)
        self._grupo.addAnimation(a_pos)
        self._grupo.finished.connect(self._limpiar)
        self._grupo.start()

    def _limpiar(self) -> None:
        self._grupo = None
        self.setMaximumHeight(_ALTURA_LIBRE)
        if hasattr(self, "_pos_fin"):
            self.move(self._pos_fin)
        efecto = self.graphicsEffect()
        if isinstance(efecto, QGraphicsOpacityEffect):
            efecto.setOpacity(1.0)
        self.setGraphicsEffect(None)
        self.updateGeometry()
