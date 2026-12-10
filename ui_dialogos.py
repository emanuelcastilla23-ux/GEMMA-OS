"""Ventana de conversación del avatar.

Dirección visual: energía 2, ritmo 2, movimiento 2. El fondo obsidiana y los
acentos cian separan lectura, controles y estado sin competir con el contenido;
el orbe usa el color solo para reflejar estados reales del asistente.
"""

import json
import math
import os
import threading
import sys
from recursos import resolver_ruta_asset
try:
    import telemetria_motores
except Exception:
    telemetria_motores = None
from datetime import datetime

from PySide6.QtCore import QByteArray, QEvent, QObject, QSize, Qt, QTimer, Signal, QUrl
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QIcon,
    QKeySequence,
    QPainter,
    QPixmap,
    QRadialGradient,
    QShortcut,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFrame,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)


_MESES = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")


class _CopilotDeviceLoginSignals(QObject):
    device_code = Signal(str, str)
    completed = Signal(str)
    failed = Signal(str)
    finished = Signal()


def _run_copilot_device_login(cancel_event, signals):
    import motor

    try:
        token = motor.github_copilot_device_login(
            cancel_event,
            signals.device_code.emit,
        )
        signals.completed.emit(token)
    except (OSError, RuntimeError, ValueError) as error:
        signals.failed.emit(str(error))
    finally:
        signals.finished.emit()


def _fecha_corta():
    ahora = datetime.now()
    return "%d %s" % (ahora.day, _MESES[ahora.month - 1])


_QSS = """
QMainWindow, QDialog, QWidget#root { background: #0B101B; color: #E5EDF7; font-family: 'SF Pro Text', 'Noto Sans', 'Inter', sans-serif; font-size: 10pt; }
QFrame#header, QFrame#toolbar, QFrame#composer { background: #111827; border: 1px solid #1E293B; border-radius: 14px; }
QFrame#updateNotice { background: #12232B; border: 1px solid #38BDF8; border-radius: 9px; }
QLabel#updateNoticeText { color: #E5EDF7; }
QLabel { color: #E5EDF7; }
QLabel#title { color: #F1F5F9; font-size: 15pt; font-weight: 700; letter-spacing: 1px; }
QLabel#subtle, QLabel#timestamp, QLabel#badge { color: #94A3B8; font-size: 8.5pt; }
QLabel#badge { background: #172235; border: 1px solid #26364B; border-radius: 8px; padding: 3px 8px; color: #7DD3FC; }
QPushButton { background: #172235; color: #D9E5F2; border: 1px solid #26364B; border-radius: 9px; padding: 7px 10px; }
QPushButton:hover { background: #1D2A3F; border-color: #38BDF8; }
QPushButton:pressed { background: #0F172A; }
QPushButton:checked { background: #123341; color: #67E8F9; border-color: #00B8D9; }
QPushButton:disabled { background: #111827; color: #64748B; border-color: #1E293B; }
QPushButton:focus, QComboBox:focus, QLineEdit:focus, QPlainTextEdit:focus { border: 2px solid #00E5FF; }
QComboBox, QLineEdit, QPlainTextEdit { background: #0D1420; color: #E5EDF7; border: 1px solid #26364B; border-radius: 10px; padding: 8px 10px; selection-background-color: #155E75; }
QComboBox:hover { border-color: #38BDF8; }
QComboBox:disabled { color: #64748B; border-color: #1E293B; }
QComboBox::drop-down { border: 0; width: 24px; }
QScrollArea { border: 0; background: #0B0F17; }
QScrollBar:vertical { background: transparent; width: 9px; margin: 3px 1px; }
QScrollBar::handle:vertical { background: #334155; border-radius: 4px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: #38BDF8; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QMenu { background: #111827; color: #E5EDF7; border: 1px solid #26364B; padding: 5px; }
QMenu::item { padding: 7px 18px; border-radius: 6px; }
QMenu::item:selected { background: #1E293B; color: #7DD3FC; }
"""


class OrbWidget(QWidget):
    """Orbe vectorial, animado suavemente según el estado activo."""

    _COLORS = {
        "ready": QColor("#00E5FF"),
        "processing": QColor("#F59E0B"),
        "paused": QColor("#64748B"),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(48, 48)
        self.setAccessibleName("Estado visual de Gemma")
        self._state = "ready"
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(65)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def set_state(self, state):
        if state not in self._COLORS:
            state = "ready"
        self._state = state
        self.update()

    def _tick(self):
        self._phase = (self._phase + 0.09) % 6.283
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy = self.width() / 2, self.height() / 2
        color = QColor(self._COLORS[self._state])
        pulse = (1.0 + math.sin(self._phase)) / 2.0
        if self._state == "processing" and math.sin(self._phase * 1.7) > 0:
            color = QColor("#A78BFA")
        alpha = 45 + int(pulse * 42)
        p.setPen(Qt.PenStyle.NoPen)
        halo = QRadialGradient(cx, cy, 23)
        halo.setColorAt(0, QColor(color.red(), color.green(), color.blue(), alpha))
        halo.setColorAt(1, QColor(color.red(), color.green(), color.blue(), 0))
        p.setBrush(halo)
        p.drawEllipse(1, 1, 46, 46)
        p.save()
        p.translate(cx, cy)
        p.rotate(self._phase * 18)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QColor(color.red(), color.green(), color.blue(), 145))
        p.drawEllipse(-17, -8, 34, 16)
        p.rotate(62)
        p.setPen(QColor(color.red(), color.green(), color.blue(), 85))
        p.drawEllipse(-17, -8, 34, 16)
        p.restore()
        core = QRadialGradient(cx - 3, cy - 4, 15)
        core.setColorAt(0, QColor("#F8FEFF"))
        core.setColorAt(0.22, color.lighter(135))
        core.setColorAt(1, color.darker(170))
        p.setBrush(core)
        p.setPen(QColor(color.red(), color.green(), color.blue(), 210))
        radius = 7 + pulse * 1.2 if self._state == "processing" else 8
        p.drawEllipse(int(cx - radius), int(cy - radius), int(radius * 2), int(radius * 2))
        p.end()


class MessageCard(QFrame):
    def __init__(self, entry, on_copy=None, parent=None):
        super().__init__(parent)
        self.entry = entry
        role = entry.get("role", "assistant")
        self.setObjectName("messageCard")
        self.setStyleSheet("QFrame#messageCard { background: transparent; border: 0; }")
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addStretch(1) if role == "user" else None
        body = QFrame()
        body.setObjectName("messageBody")
        body.setStyleSheet(
            "QFrame#messageBody { background: %s; border: 1px solid %s; border-radius: 13px; }"
            % ("#1E293B" if role == "user" else "#131C2E", "#2B3A50" if role == "user" else "#1E293B")
        )
        body.setMaximumWidth(450)
        self.body = body
        layout = QVBoxLayout(body)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(5)
        head = QHBoxLayout()
        if role == "assistant":
            name = QLabel("Gemma")
            name.setStyleSheet("font-weight: 700; color: #E2E8F0")
            name.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            head.addWidget(name)
            badge = QLabel(entry.get("source", "Gemma"))
            badge.setObjectName("badge")
            head.addWidget(badge)
        else:
            name = QLabel("el usuario")
            name.setStyleSheet("font-weight: 700; color: #C7D2E0")
            name.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            head.addWidget(name)
        head.addStretch(1)
        stamp = QLabel(entry.get("time", ""))
        stamp.setObjectName("timestamp")
        head.addWidget(stamp)
        if on_copy:
            self.copy_button = QPushButton("Copiar")
            self.copy_button.setFixedHeight(25)
            self.copy_button.clicked.connect(lambda: on_copy(self.copy_button, entry.get("text", "")))
            head.addWidget(self.copy_button)
        layout.addLayout(head)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setPlainText(entry.get("text", ""))
        text.setFrameShape(QFrame.Shape.NoFrame)
        text.setStyleSheet("background: transparent; border: 0; padding: 0; color: #DCE6F2; selection-background-color: #155E75")
        text.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        text.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        text.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        text_option = text.document().defaultTextOption()
        text_option.setAlignment(Qt.AlignmentFlag.AlignLeft)
        text.document().setDefaultTextOption(text_option)
        raw_text = entry.get("text", "")
        visual_lines = sum(max(1, math.ceil(len(line) / 38)) for line in raw_text.splitlines()) or 1
        text.setFixedHeight(max(38, min(420, visual_lines * 20 + 12)))
        layout.addWidget(text)
        outer.addWidget(body)
        if role == "assistant":
            outer.addStretch(1)

    def set_bubble_width(self, width):
        """Ajusta el ancho útil de la burbuja (75 % del área de chat)."""
        self.body.setMaximumWidth(max(200, int(width)))


class EnterTextEdit(QPlainTextEdit):
    def __init__(self, submit, parent=None):
        super().__init__(parent)
        self._submit = submit
        self.setPlaceholderText("Escribe tu mensaje. Enter envía, Shift+Enter crea una línea nueva")
        self.setTabChangesFocus(False)
        self.setMinimumHeight(43)
        self.setMaximumHeight(135)
        self.textChanged.connect(self._resize_to_content)
        self._resize_to_content()

    def _resize_to_content(self):
        self.document().setDocumentMargin(2)
        vis_lines = sum(max(1, self.document().findBlockByNumber(i).layout().lineCount()) for i in range(self.document().blockCount()))
        lines = max(1, min(5, vis_lines))
        self.setFixedHeight(min(135, max(48, lines * 22 + 18)))
        self.ensureCursorVisible()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            if self.toPlainText().strip():
                self._submit()
                event.accept()
                return
        super().keyPressEvent(event)


class QuickConnectDialog(QDialog):
    def __init__(self, engine, details, callbacks, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.details = details
        self.callbacks = callbacks
        self._device_login_cancel_event = None
        self._device_login_thread = None
        self._device_login_signals = None
        self._device_login_url = "https://github.com/login/device"
        self.setWindowTitle("Conexión rápida: " + details["label"])
        self.setModal(True)
        self.setMinimumWidth(560)
        self.setStyleSheet(_QSS)

        layout = QVBoxLayout(self)
        heading = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(self._svg_pixmap(details["icon_svg"]))
        icon.setFixedSize(20, 20)
        icon.setAccessibleName("Icono de " + details["label"])
        heading.addWidget(icon)
        title_text = (
            "Configurar API Key: " + details["label"]
            if details["state"] == "conectado"
            else details["label"] + " aún no está conectado"
        )
        title = QLabel(title_text)
        title.setStyleSheet("font-size: 13pt; font-weight: 700; color: #F1F5F9;")
        heading.addWidget(title, 1)
        layout.addLayout(heading)

        self.key_selector = QComboBox()
        for variable in details["key_vars"]:
            self.key_selector.addItem(variable, variable)
        self.key_selector.setCurrentIndex(
            max(0, self.key_selector.findData(details["key_env"]))
        )
        self.key_selector.setCursor(Qt.CursorShape.PointingHandCursor)
        self.key_selector.setAccessibleName("Variable de entorno para la API key")
        form = QFormLayout()
        form.addRow("Variable de API key", self.key_selector)

        self.key_input = QLineEdit()
        self.key_input.setEchoMode(QLineEdit.EchoMode.Password)
        key_label = (
            "Token de GitHub (GITHUB_TOKEN)"
            if engine == "github_copilot"
            else "API key"
        )
        self.key_input.setAccessibleName(key_label)
        show_key = QPushButton("Mostrar")
        show_key.setCheckable(True)
        show_key.setAccessibleName("Mostrar u ocultar API key")
        show_key.toggled.connect(
            lambda visible: (
                self.key_input.setEchoMode(
                    QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
                ),
                show_key.setText("Ocultar" if visible else "Mostrar"),
            )
        )
        key_row = QHBoxLayout()
        key_row.addWidget(self.key_input, 1)
        key_row.addWidget(show_key)
        key_container = QWidget()
        key_container.setLayout(key_row)
        form.addRow(key_label, key_container)
        layout.addLayout(form)

        self.options_button = QPushButton("Base URL / Modelo")
        self.options_button.setCheckable(True)
        self.options_button.setAccessibleName("Mostrar opciones de Base URL y modelo")
        self.provider_panel = QWidget()
        provider_form = QFormLayout(self.provider_panel)
        self.base_url_input = QLineEdit(details["base_url"])
        self.base_url_input.setAccessibleName("Base URL del proveedor")
        self.model_input = QLineEdit(details["model"])
        self.model_input.setAccessibleName("Modelo del proveedor")
        provider_form.addRow("Base URL", self.base_url_input)
        provider_form.addRow("Modelo", self.model_input)
        self.key_selector.currentIndexChanged.connect(self._key_variable_changed)
        self.options_button.toggled.connect(self.provider_panel.setVisible)
        layout.addWidget(self.options_button)
        layout.addWidget(self.provider_panel)
        has_provider_options = bool(details["base_env"])
        self.options_button.setVisible(has_provider_options)
        self.provider_panel.setVisible(False)

        self.security_note = QLabel(
            "La clave se guardará en .env y solo se enviará al proveedor indicado. "
            "Usa HTTPS y endpoints de confianza."
        )
        if engine == "github_copilot":
            self.security_note.setText(
                "GitHub Copilot requiere un token OAuth de Copilot que comience por "
                "ghu_. Inicia sesión en el navegador o pega un token ghu_ válido. "
                "Tu cuenta debe tener una suscripción activa de GitHub Copilot. "
                "Los tokens github_pat_ y gho_ no son compatibles."
            )
        self.security_note.setWordWrap(True)
        self.security_note.setStyleSheet("color: #CBD5E1;")
        layout.addWidget(self.security_note)

        self.device_login_button = QPushButton(
            "Iniciar sesión con GitHub en navegador"
        )
        self.device_login_button.setAccessibleName(
            "Iniciar sesión con GitHub Copilot en el navegador"
        )
        self.device_login_button.clicked.connect(self._start_github_copilot_login)
        self.device_login_button.setVisible(engine == "github_copilot")
        layout.addWidget(self.device_login_button)

        self.device_login_status = QLabel("")
        self.device_login_status.setWordWrap(True)
        self.device_login_status.setAccessibleName("Estado del inicio de sesión GitHub")
        self.device_login_status.hide()
        layout.addWidget(self.device_login_status)

        self.device_code_label = QLabel("")
        self.device_code_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.device_code_label.setAccessibleName("Código de autorización GitHub")
        self.device_code_label.setStyleSheet(
            "font-size: 15pt; font-weight: 700; color: #7DD3FC;"
        )
        self.device_code_label.hide()
        layout.addWidget(self.device_code_label)

        self.device_link_button = QPushButton(
            "Abrir https://github.com/login/device"
        )
        self.device_link_button.setAccessibleName(
            "Abrir la página de autorización de GitHub"
        )
        self.device_link_button.clicked.connect(self._open_device_login_page)
        self.device_link_button.hide()
        layout.addWidget(self.device_link_button)

        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet("color: #FCA5A5;")
        layout.addWidget(self.error_label)

        buttons = QHBoxLayout()
        self.get_key_button = QPushButton(
            "Guía de inicio de sesión OAuth"
            if engine == "github_copilot"
            else "Obtener API Key / Iniciar sesión"
        )
        self.get_key_button.setVisible(engine != "github_copilot")
        self.get_key_button.clicked.connect(self._open_credentials)
        buttons.addWidget(self.get_key_button, 1)
        self.connect_button = QPushButton("Conectar y guardar")
        self.connect_button.clicked.connect(self._save)
        buttons.addWidget(self.connect_button)
        cancel_button = QPushButton("Cancelar / Cerrar")
        cancel_button.clicked.connect(self.reject)
        buttons.addWidget(cancel_button)
        for button in (
            show_key,
            self.options_button,
            self.get_key_button,
            self.device_login_button,
            self.device_link_button,
            self.connect_button,
            cancel_button,
        ):
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addLayout(buttons)
        self.key_input.setFocus()

    @staticmethod
    def _svg_pixmap(svg):
        renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
        if not renderer.isValid():
            raise ValueError("El icono SVG del motor no es válido.")
        pixmap = QPixmap(20, 20)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        return pixmap

    def _open_credentials(self):
        try:
            opened = self.callbacks["open_url"](self.engine)
        except (OSError, RuntimeError) as error:
            self.error_label.setText("No se pudo abrir el navegador: " + str(error))
            return
        if not opened:
            self.error_label.setText("No se pudo abrir el navegador predeterminado.")

    def _open_device_login_page(self):
        open_url = self.callbacks.get("open_device_url")
        try:
            opened = (
                open_url(self._device_login_url)
                if open_url
                else QDesktopServices.openUrl(QUrl(self._device_login_url))
            )
        except (OSError, RuntimeError) as error:
            self.error_label.setText(
                "No se pudo abrir GitHub en el navegador: " + str(error)
            )
            return
        if not opened:
            self.error_label.setText(
                "No se pudo abrir el navegador. Visita "
                + self._device_login_url
                + " e introduce el código mostrado."
            )

    def _start_github_copilot_login(self):
        if (
            self._device_login_thread is not None
            and self._device_login_thread.is_alive()
        ):
            return
        self.error_label.clear()
        self.device_login_status.setText("Solicitando código de autorización...")
        self.device_login_status.show()
        self.device_code_label.clear()
        self.device_code_label.hide()
        self.device_link_button.hide()
        self.device_login_button.setEnabled(False)
        self._device_login_cancel_event = threading.Event()
        self._device_login_signals = _CopilotDeviceLoginSignals()
        self._device_login_signals.device_code.connect(self._show_device_code)
        self._device_login_signals.completed.connect(self._save_device_login_token)
        self._device_login_signals.failed.connect(self._device_login_failed)
        self._device_login_signals.finished.connect(self._device_login_finished)
        self._device_login_thread = threading.Thread(
            target=_run_copilot_device_login,
            args=(self._device_login_cancel_event, self._device_login_signals),
            name="github-copilot-device-login",
            daemon=True,
        )
        self._device_login_thread.start()

    def _show_device_code(self, code, url):
        self._device_login_url = url
        self.device_login_status.setText(
            "Autoriza en la página indicada. Esperando la confirmación de GitHub."
        )
        self.device_code_label.setText("Código: " + code)
        self.device_code_label.show()
        self.device_link_button.setText("Abrir " + url)
        self.device_link_button.show()
        self._open_device_login_page()

    def _save_device_login_token(self, token):
        if not token.startswith("ghu_"):
            self.error_label.setText(
                "GitHub no devolvió un token ghu_ de Copilot."
            )
            return
        try:
            result = self.callbacks["save"](
                self.engine,
                "GITHUB_TOKEN",
                token,
                self.base_url_input.text(),
                self.model_input.text(),
            )
        except (OSError, ValueError, RuntimeError) as error:
            self.error_label.setText(str(error))
            return
        if not result or result.get("estado") != "conectado":
            self.error_label.setText(
                "El token se obtuvo, pero no se pudo guardar la conexión."
            )
            return
        self.device_login_status.setText("Token OAuth guardado en GITHUB_TOKEN.")
        self.accept()

    def _device_login_failed(self, message):
        self.device_login_status.setText("No se completó el inicio de sesión.")
        self.error_label.setText(message)

    def _device_login_finished(self):
        if self.result() != QDialog.DialogCode.Accepted:
            self.device_login_button.setEnabled(True)
        self._device_login_thread = None
        self._device_login_cancel_event = None
        self._device_login_signals = None

    def _cancel_device_login(self):
        if self._device_login_cancel_event is not None:
            self._device_login_cancel_event.set()

    def reject(self):
        self._cancel_device_login()
        super().reject()

    def closeEvent(self, event):
        self._cancel_device_login()
        super().closeEvent(event)

    def _key_variable_changed(self, _index):
        get_details = self.callbacks.get("details")
        if not get_details or not self.details["base_env"]:
            return
        details = get_details(self.engine, self.key_selector.currentData())
        self.base_url_input.setText(details["base_url"])
        self.model_input.setText(details["model"])

    def _save(self):
        if self.engine == "github_copilot":
            token = self.key_input.text().strip()
            if not token.startswith("ghu_"):
                if token.startswith("github_pat_"):
                    error = (
                        "Los Personal Access Token github_pat_ no sirven para "
                        "GitHub Copilot. Usa el botón de inicio de sesión o un token ghu_."
                    )
                elif token.startswith("gho_"):
                    error = (
                        "El token gho_ de GitHub CLI no sirve para Copilot. "
                        "Usa el botón de inicio de sesión o un token ghu_."
                    )
                else:
                    error = (
                        "Introduce un token OAuth ghu_ o usa el botón "
                        "«Iniciar sesión con GitHub en navegador»."
                    )
                self.error_label.setText(error)
                return
        try:
            result = self.callbacks["save"](
                self.engine,
                self.key_selector.currentData(),
                self.key_input.text(),
                self.base_url_input.text(),
                self.model_input.text(),
            )
        except (OSError, ValueError, RuntimeError) as error:
            self.error_label.setText(str(error))
            if self.details["base_env"] and (
                "Base URL" in str(error) or "modelo" in str(error)
            ):
                self.options_button.setChecked(True)
            return
        if not result or result.get("estado") != "conectado":
            self.error_label.setText("El motor no quedó conectado. Revisa la configuración.")
            return
        self.key_input.clear()
        self.accept()


class ModernAvatarWindow(QMainWindow):
    submit_requested = Signal(str, list)

    EXPANDED_SIZE = (540, 740)
    COMPACT_SIZE = (380, 130)
    MIN_EXPANDED_SIZE = (400, 300)

    def __init__(self, history_path, engines, callbacks=None, parent=None, version=""):
        super().__init__(parent)
        self.history_path = history_path
        self.callbacks = callbacks or {}
        self._messages = self._load_history()
        self._compact = False
        self._normal_size = self.EXPANDED_SIZE
        self._pending_source = "Gemma"
        self._processing = False
        self._attached = []
        self._pinned = False
        self._dragging = False
        self._drag_offset = None
        self._search_was_visible = False
        self._update_url = ""
        self._update_message = ""
        self._update_notice_dismissed = False
        self.setWindowTitle("GEMMA OS")
        icono = resolver_ruta_asset(
            "assets/gemma_os.ico" if os.name == "nt"
            else "assets/gemma_os.icns" if sys.platform == "darwin"
            else "assets/gemma_os.png"
        )
        if icono:
            self.setWindowIcon(QIcon(icono))
        # Ventana flotante y sin marco: KWin/Krohnkite la tratan como utilidad y
        # no la estiran a pantalla completa. El pin añade "siempre visible".
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.setMinimumSize(*self.MIN_EXPANDED_SIZE)
        self.resize(*self._normal_size)
        self.setStyleSheet(_QSS)
        self._build(engines)
        self._restore_history()
        self._bind_shortcuts()
        if version:
            self.version_label.setText("v" + version)
            self.version_label.setAccessibleName("Versión actual " + version)
        try:
            self._save_history()
        except OSError:
            pass

    def _load_history(self):
        try:
            with open(self.history_path, encoding="utf-8") as stream:
                data = json.load(stream)
            if isinstance(data, list):
                return [m for m in data[-300:] if isinstance(m, dict) and m.get("role") in ("user", "assistant", "separator")]
        except (OSError, ValueError, TypeError):
            pass
        return []

    def _save_history(self):
        os.makedirs(os.path.dirname(self.history_path), exist_ok=True)
        temp_path = self.history_path + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as stream:
            json.dump(self._messages[-300:], stream, ensure_ascii=False, indent=2)
        os.replace(temp_path, self.history_path)

    def _build(self, engines):
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        page = QVBoxLayout(root)
        page.setContentsMargins(11, 10, 11, 10)
        page.setSpacing(9)
        self.page = page

        header = QFrame()
        header.setObjectName("header")
        self.header = header
        head = QHBoxLayout(header)
        head.setContentsMargins(12, 8, 8, 8)
        self.head_layout = head
        self.orb = OrbWidget()
        head.addWidget(self.orb)
        titles = QVBoxLayout()
        title_row = QHBoxLayout()
        title = QLabel("GEMMA OS")
        title.setObjectName("title")
        self.title_label = title
        self.version_label = QLabel("")
        self.version_label.setStyleSheet("font-size: 8pt; color: #CBD5E1;")
        title_row.addWidget(title)
        title_row.addWidget(self.version_label, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addStretch(1)
        self.status = QLabel("Lista para ayudarte")
        self.status.setObjectName("subtle")
        titles.addLayout(title_row)
        titles.addWidget(self.status)
        head.addLayout(titles, 1)
        self.search_button = self._button("⌕", "Buscar en el historial", self.toggle_search)
        self.compact_button = self._button("Compactar", "Cambiar a modo compacto", self.toggle_compact)
        self.update_button = self._button("Actualizar", "Buscar e instalar actualizaciones de GEMMA OS", self._manual_update)
        self.pin_button = self._button("📌", "Mantener siempre visible", self.toggle_pin)
        self.pin_button.setCheckable(True)
        self.min_button = self._button("−", "Ocultar (reabrir con abrir.sh)", self.hide)
        self.hide_button = self._button("×", "Ocultar en la bandeja", self.hide)
        for button in (self.search_button, self.compact_button, self.update_button, self.pin_button, self.min_button, self.hide_button):
            head.addWidget(button)
        page.addWidget(header)

        # La barra superior (y sus etiquetas) arrastra la ventana en Wayland.
        self._drag_widgets = (header, self.orb, title, self.status)
        for widget in self._drag_widgets:
            widget.installEventFilter(self)
            widget.setCursor(Qt.CursorShape.OpenHandCursor)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Buscar en conversaciones anteriores")
        self.search.setAccessibleName("Buscar en conversaciones anteriores")
        self.search.setClearButtonEnabled(True)
        self.search.hide()
        self.search.textChanged.connect(self._filter_messages)
        page.addWidget(self.search)

        self.toolbar = QFrame()
        self.toolbar.setObjectName("toolbar")
        tools = QVBoxLayout(self.toolbar)
        tools.setContentsMargins(10, 8, 10, 8)
        tools.setSpacing(7)
        row2 = QHBoxLayout()
        self.engine = QComboBox()
        self.engine.setCursor(Qt.CursorShape.PointingHandCursor)
        self.engine.setAccessibleName("Motor de respuesta")
        self.engine.setIconSize(QSize(16, 16))
        for key, label in engines:
            self.engine.addItem(self._engine_icon(key), label, key)
        self.engine.currentIndexChanged.connect(self._engine_changed)
        self.engine.currentTextChanged.connect(lambda _: self._sync_telemetry_now())
        row2.addWidget(QLabel("Motor"))
        row2.addWidget(self.engine, 1)
        # Este control contextual evita recargar la barra cuando Antigravity no está activo.
        self.antigravity_model_row = QWidget()
        model_row = QHBoxLayout(self.antigravity_model_row)
        model_row.setContentsMargins(0, 0, 0, 0)
        model_row.setSpacing(7)
        self.antigravity_model_label = QLabel("Modelo Antigravity")
        self.antigravity_model = QComboBox()
        self.antigravity_model.addItems(("gemini-3.8-flash", "hydrogen"))
        self.antigravity_model.setCursor(Qt.CursorShape.PointingHandCursor)
        self.antigravity_model.setAccessibleName("Modelo de Antigravity")
        self.antigravity_model.setToolTip(
            "Selecciona el modelo de Antigravity. Si no está disponible, se probarán modelos alternativos."
        )
        self.antigravity_model.setFixedWidth(170)
        self.antigravity_model.setMaximumHeight(32)
        self.antigravity_model.setStyleSheet(
            "QComboBox { padding: 3px 8px; border-radius: 8px; }"
        )
        self.antigravity_model.currentTextChanged.connect(
            lambda model: self._call("antigravity_model", model)
        )
        model_row.addWidget(self.antigravity_model_label)
        model_row.addWidget(self.antigravity_model)
        model_row.addStretch(1)
        self.antigravity_model_row.hide()
        tools.addWidget(self.antigravity_model_row)
        self.configure_engine_button = self._button(
            "Configurar API Key",
            "Configurar o cambiar la API key del motor seleccionado",
            lambda: self._call("configure_engine", self.engine.currentData()),
        )
        row2.addWidget(self.configure_engine_button)
        self.prompt_button = self._button("Prompt", "Editar el prompt del sistema", lambda: self._call("prompt"))
        row2.addWidget(self.prompt_button)
        tools.addLayout(row2)

        # Sub-barra dedicada de telemetría en vivo (ancho completo).
        self.telemetry_bar = QFrame()
        self.telemetry_bar.setObjectName("toolbar")
        tb_layout = QHBoxLayout(self.telemetry_bar)
        tb_layout.setContentsMargins(10, 4, 10, 4)
        self.telemetry_pill = QLabel("● Listo")
        self.telemetry_pill.setObjectName("badge")
        self.telemetry_pill.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        tb_layout.addWidget(self.telemetry_pill, 1)
        page.addWidget(self.toolbar)
        page.addWidget(self.telemetry_bar)

        self.update_notice = QFrame()
        self.update_notice.setObjectName("updateNotice")
        update_row = QHBoxLayout(self.update_notice)
        update_row.setContentsMargins(10, 7, 7, 7)
        self.update_notice_label = QLabel("")
        self.update_notice_label.setObjectName("updateNoticeText")
        self.update_notice_label.setTextFormat(Qt.TextFormat.PlainText)
        self.update_notice_label.setWordWrap(True)
        self.update_notice_label.setAccessibleName("Aviso de actualización")
        update_row.addWidget(self.update_notice_label, 1)
        self.update_notice_button = self._button(
            "Ver en GitHub",
            "Abrir en GitHub la información de esta versión",
            self._open_update_page,
        )
        update_row.addWidget(self.update_notice_button)
        self.update_notice_close = self._button(
            "×",
            "Cerrar aviso de actualización",
            self._dismiss_update_notice,
        )
        update_row.addWidget(self.update_notice_close)
        self.update_notice.hide()
        page.addWidget(self.update_notice)

        self._telemetry_timer = QTimer(self)
        self._telemetry_timer.setInterval(1000)
        self._telemetry_timer.timeout.connect(self._update_telemetry_pill)
        self._telemetry_timer.start()
        self._telemetry_sync_timer = QTimer(self)
        self._telemetry_sync_timer.setInterval(5000)
        self._telemetry_sync_timer.timeout.connect(self._sync_telemetry_now)
        self._telemetry_sync_timer.start()
        QTimer.singleShot(0, self._sync_telemetry_now)
        QTimer.singleShot(0, self._update_telemetry_pill)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chat = QWidget()
        self.chat.setObjectName("chat")
        self.chat.setStyleSheet("background: #0B0F17;")
        self.chat_layout = QVBoxLayout(self.chat)
        self.chat_layout.setContentsMargins(4, 4, 4, 4)
        self.chat_layout.setSpacing(9)
        self.chat_layout.addStretch(1)
        self.scroll.setWidget(self.chat)
        self.scroll.viewport().setStyleSheet("background: #0B0F17;")
        page.addWidget(self.scroll, 1)

        self.thinking = QLabel("Gemma está analizando")
        self.thinking.setObjectName("badge")
        self.thinking.hide()
        self._thinking_frame = 0
        self._thinking_timer = QTimer(self)
        self._thinking_timer.setInterval(420)
        self._thinking_timer.timeout.connect(self._animate_thinking)

        self.quick_row = QHBoxLayout()
        self.quick_grill = self._button("/grill-me", "Iniciar una ronda de preguntas", lambda: self._quick_send("/grill-me"))
        self.quick_rules = self._button("Mis reglas", "Consultar reglas permanentes", lambda: self._quick_send("Mis reglas"))
        for button in (self.quick_grill, self.quick_rules):
            self.quick_row.addWidget(button)
        page.addLayout(self.quick_row)

        composer = QFrame()
        composer.setObjectName("composer")
        self.composer = composer
        compose = QHBoxLayout(composer)
        compose.setContentsMargins(9, 8, 9, 8)
        self.compose_layout = compose
        self.attach_button = self._button("＋", "Adjuntar archivos", lambda: self._call("attach"))
        compose.addWidget(self.attach_button)
        input_label = QLabel("Mensaje")
        input_label.setObjectName("subtle")
        self.input_label = input_label
        self.input = EnterTextEdit(self._submit)
        self.input.setStyleSheet("padding: 5px 10px; color: #E5EDF7; background: #0D1420;")
        self.input.setAccessibleName("Mensaje para Gemma")
        compose.addWidget(input_label)
        compose.addWidget(self.input, 1)
        self.paste_button = self._button("Pegar", "Adjuntar elementos del portapapeles", lambda: self._call("paste"))
        compose.addWidget(self.paste_button)
        self.send_button = self._button("Enviar", "Enviar mensaje", self._submit)
        compose.addWidget(self.send_button)
        page.addWidget(composer)
        self.input.setFocus()

        # Esquina inferior derecha: permite redimensionar la ventana sin marco.
        self.size_grip = QSizeGrip(self)
        self.size_grip.setFixedSize(14, 14)
        self.size_grip.setStyleSheet("background: transparent;")
        self._position_size_grip()
        self.size_grip.raise_()

    def _button(self, text, accessible_name, callback):
        button = QPushButton(text)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setAccessibleName(accessible_name)
        button.clicked.connect(callback)
        return button

    def set_update_notice(self, version, notes, url):
        self._update_url = url
        message = f"Actualización disponible: v{version}"
        if notes:
            note = " ".join(notes.split())
            message += "\n" + (note[:220] + ("…" if len(note) > 220 else ""))
        self._update_message = message
        self._update_notice_dismissed = False
        self.update_notice_label.setText(message)
        if not self._compact:
            self.update_notice.show()

    def _dismiss_update_notice(self):
        self._update_notice_dismissed = True
        self.update_notice.hide()

    def _open_update_page(self):
        if not self._update_url:
            return
        callback = self.callbacks.get("open_update_url")
        opened = callback(self._update_url) if callback else QDesktopServices.openUrl(
            QUrl(self._update_url)
        )
        if not opened:
            self.update_notice_label.setText(
                "No se pudo abrir la publicación de GitHub. Comprueba el navegador del sistema."
            )

    def _bind_shortcuts(self):
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.toggle_search)
        QShortcut(QKeySequence("Escape"), self, activated=self._escape)

    def _escape(self):
        if self.search.isVisible():
            self.toggle_search()
        else:
            self.hide()

    # ---- Comportamiento de ventana flotante (Wayland / KWin) ----
    def _start_drag(self, event):
        handle = self.windowHandle()
        if handle is not None and handle.startSystemMove():
            return
        # Respaldo manual si el compositor no acepta el movimiento del sistema.
        self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        self._dragging = True
        for widget in self._drag_widgets:
            widget.setCursor(Qt.CursorShape.ClosedHandCursor)

    def eventFilter(self, obj, event):
        if obj in self._drag_widgets:
            kind = event.type()
            if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._start_drag(event)
                return True
            if kind == QEvent.Type.MouseMove and self._dragging:
                if event.buttons() & Qt.MouseButton.LeftButton and self._drag_offset is not None:
                    self.move(event.globalPosition().toPoint() - self._drag_offset)
                return True
            if kind == QEvent.Type.MouseButtonRelease:
                self._dragging = False
                self._drag_offset = None
                for widget in self._drag_widgets:
                    widget.setCursor(Qt.CursorShape.OpenHandCursor)
                return True
        return super().eventFilter(obj, event)

    def toggle_pin(self, checked=False):
        """Activa o desactiva "siempre visible" sin perder el tamaño actual."""
        self._pinned = bool(checked)
        flags = self.windowFlags()
        if self._pinned:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowType.WindowStaysOnTopHint
        visible = self.isVisible()
        geometry = self.geometry()
        self.setWindowFlags(flags)
        if visible:
            self.show()
            self.setGeometry(geometry)
            self.raise_()
            self.activateWindow()

    def _manual_update(self):
        """Invoca la comprobación y actualización manual de GEMMA OS."""
        cb = self.callbacks.get("update")
        if cb:
            cb()
        else:
            try:
                import actualizacion
                actualizacion.buscar_manual(self)
            except Exception as exc:
                from PySide6.QtWidgets import QMessageBox
                msg = QMessageBox(self)
                msg.setIcon(QMessageBox.Icon.Warning)
                msg.setWindowTitle("Actualizaciones - GEMMA OS")
                msg.setText(f"Error al verificar actualizaciones:\n{exc}")
                msg.setWindowFlags(msg.windowFlags() | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Dialog)
                msg.exec()

    def _bubble_width(self):
        ancho = self.scroll.viewport().width() if hasattr(self, "scroll") else 0
        if ancho <= 0:
            ancho = max(0, self.width() - 40)
        return max(220, int(ancho * 0.75))

    def _update_bubble_widths(self):
        if not hasattr(self, "chat_layout"):
            return
        ancho = self._bubble_width()
        for index in range(self.chat_layout.count()):
            widget = self.chat_layout.itemAt(index).widget()
            if isinstance(widget, MessageCard):
                widget.set_bubble_width(ancho)

    def _position_size_grip(self):
        grip = getattr(self, "size_grip", None)
        if grip is None:
            return
        grip.move(
            max(0, self.width() - grip.width() - 2),
            max(0, self.height() - grip.height() - 2),
        )
        grip.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_bubble_widths()
        self._position_size_grip()

    def showEvent(self, event):
        super().showEvent(event)
        QTimer.singleShot(0, self._update_bubble_widths)
        QTimer.singleShot(0, self._position_size_grip)

    def _restore_history(self):
        for entry in self._messages:
            self._insert_card(entry, persist=False, autoscroll=False)
        QTimer.singleShot(0, self._scroll_to_bottom)

    def _call(self, action, value=None):
        callback = self.callbacks.get(action)
        if callback:
            callback(value) if value is not None else callback()

    @staticmethod
    def _engine_icon(mode):
        import motor
        svg = motor.icono_svg(mode)
        renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
        if not renderer.isValid():
            raise ValueError(f"El icono SVG de {mode} no es válido.")
        pixmap = QPixmap(16, 16)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        return QIcon(pixmap)

    def _engine_changed(self, index):
        self._update_antigravity_model_visibility()
        if index >= 0:
            self._call("engine", self.engine.itemData(index))

    def _update_antigravity_model_visibility(self):
        self.antigravity_model_row.setVisible(
            self.engine.currentData() == "antigravity"
        )

    def set_antigravity_model(self, model):
        index = self.antigravity_model.findText(model)
        if index < 0:
            index = self.antigravity_model.findText("gemini-3.8-flash")
        was_blocked = self.antigravity_model.blockSignals(True)
        self.antigravity_model.setCurrentIndex(index)
        self.antigravity_model.blockSignals(was_blocked)

    def _sync_telemetry_now(self):
        if telemetria_motores is None:
            return
        try:
            telemetria_motores.sincronizar_telemetria_local()
        except Exception:
            pass
        self._update_telemetry_pill()
        self.actualizar_barra_telemetria()

    def actualizar_barra_telemetria(self):
        self._update_telemetry_pill()

    def set_engine(self, mode):
        index = self.engine.findData(mode)
        if index >= 0 and index != self.engine.currentIndex():
            self.engine.blockSignals(True)
            self.engine.setCurrentIndex(index)
            self.engine.blockSignals(False)
        self._update_antigravity_model_visibility()
        self.refresh_engine_statuses()

    def refresh_engine_statuses(self):
        import motor
        for index in range(self.engine.count()):
            mode = self.engine.itemData(index)
            status = motor.estado_motor(mode)
            self.engine.setItemIcon(index, self._engine_icon(mode))
            self.engine.setItemData(
                index,
                status["estado"].replace("_", " "),
                Qt.ItemDataRole.AccessibleDescriptionRole,
            )

    def _update_telemetry_pill(self):
        if telemetria_motores is None:
            return
        try:
            mode = telemetria_motores.normalizar_motor(self.engine.currentData() or "Codex")
            text = telemetria_motores.pildora_ui(mode, compact=bool(getattr(self, "_compact", False)), processing=bool(getattr(self, "_processing", False)))
            tip = telemetria_motores.tooltip(mode)
            self.telemetry_pill.setText(text)
            self.telemetry_pill.setToolTip(tip)
            self.telemetry_bar.setToolTip(tip)
            for i in range(self.engine.count()):
                self.engine.setItemData(i, telemetria_motores.tooltip(self.engine.itemData(i)), 3)
        except Exception:
            pass

    def _refresh_orb(self):
        if self._processing:
            self.orb.set_state("processing")
        else:
            self.orb.set_state("ready")

    def set_status(self, text):
        self.status.setText(text)

    def set_processing(self, active, source=None):
        near_bottom = self._is_near_bottom()
        self._processing = bool(active)
        if source:
            self._pending_source = source
        if self._processing:
            self.chat_layout.removeWidget(self.thinking)
            self.chat_layout.insertWidget(max(0, self.chat_layout.count() - 1), self.thinking)
            self.thinking.setVisible(True)
            self._thinking_timer.start()
            self.status.setText("Procesando con " + self._pending_source)
        else:
            self.thinking.hide()
            self._thinking_timer.stop()
            self.status.setText("Lista para ayudarte")
        self._refresh_orb()
        if self._processing and near_bottom:
            self._scroll_to_bottom()

    def _animate_thinking(self):
        self._thinking_frame = (self._thinking_frame + 1) % 4
        self.thinking.setText("Gemma está analizando" + "." * self._thinking_frame)
        if self._is_near_bottom():
            self._scroll_to_bottom()

            self.status.setText("Lista para ayudarte")

    def append_user(self, text, attachments=None):
        cuerpo = str(text)
        nombres = [os.path.basename(r) for r in (attachments or [])]
        if nombres:
            cuerpo += "\n\n📎 " + ", ".join(nombres)
        self._append("user", cuerpo, "")

    def append_assistant(self, text, source=None):
        fuente = source or self._pending_source
        self._append("assistant", text, fuente)
        self.set_processing(False)
        self._pending_source = "Gemma"

    def append_separator(self, text="--- Nueva sesión ---"):
        self._append("separator", text, "")

    def _append(self, role, text, source):
        near_bottom = self._is_near_bottom()
        entry = {
            "role": role,
            "text": str(text),
            "source": source,
            "time": _fecha_corta(),
            "iso": datetime.now().isoformat(timespec="seconds"),
        }
        self._messages.append(entry)
        self._messages = self._messages[-300:]
        try:
            self._save_history()
        except OSError:
            self.status.setText("No pude guardar el historial en disco")
        self._insert_card(entry, persist=False, autoscroll=near_bottom)
        self._trim_message_widgets()

    def _insert_card(self, entry, persist=False, autoscroll=True):
        if entry.get("role") == "separator":
            label = QLabel(entry.get("text", "--- Nueva sesión ---"))
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setObjectName("subtle")
            item = label
        else:
            item = MessageCard(entry, self._copy_message)
            item.set_bubble_width(self._bubble_width())
        # El vínculo con la entrada se guarda como atributo Python: es más
        # estable que una propiedad Qt cuando la entrada es un diccionario.
        item.entry = entry
        self.chat_layout.insertWidget(max(0, self.chat_layout.count() - 1), item)
        self._filter_messages(self.search.text())
        # La barra de desplazamiento puede aparecer al insertar: se recalcula
        # el 75 % en el siguiente ciclo, cuando el viewport ya tiene su ancho.
        QTimer.singleShot(0, self._update_bubble_widths)
        if autoscroll:
            QTimer.singleShot(0, self._scroll_to_bottom)

    def _trim_message_widgets(self):
        items = [
            self.chat_layout.itemAt(i).widget()
            for i in range(self.chat_layout.count())
            if getattr(self.chat_layout.itemAt(i).widget(), "entry", None) is not None
        ]
        while len(items) > 300:
            widget = items.pop(0)
            self.chat_layout.removeWidget(widget)
            widget.deleteLater()

    def _copy_message(self, button, text):
        QApplication.clipboard().setText(text)
        button.setText("Copiado ✓")

        def _restaurar():
            try:
                button.setText("Copiar")
            except RuntimeError:
                pass

        QTimer.singleShot(1400, _restaurar)

    def _scroll_to_bottom(self):
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _is_near_bottom(self):
        bar = self.scroll.verticalScrollBar()
        return bar.maximum() - bar.value() < 55

    def _filter_messages(self, query):
        needle = query.strip().casefold()
        for i in range(max(0, self.chat_layout.count() - 1)):
            widget = self.chat_layout.itemAt(i).widget()
            if widget is None or widget is self.thinking:
                continue
            entry = getattr(widget, "entry", None)
            if entry is None:
                texto = widget.text() if hasattr(widget, "text") else ""
                widget.setVisible(not needle or needle in texto.casefold())
            else:
                visible = not needle or needle in (
                    str(entry.get("text", "")) + " " + str(entry.get("source", ""))
                ).casefold()
                widget.setVisible(visible)

    def toggle_search(self):
        self.search.setVisible(not self.search.isVisible())
        if self.search.isVisible():
            self.search.setFocus()
        else:
            self.search.clear()
            self.input.setFocus()

    def _submit(self):
        text = self.input.toPlainText().strip()
        if not text and not self._attached:
            return
        ensure_engine = self.callbacks.get("ensure_engine")
        if ensure_engine and not ensure_engine(self.engine.currentData()):
            return
        self.input.clear()
        query = text or "Mira lo que te adjunto y dime qué ves."
        paths = list(self._attached)
        self._attached.clear()
        self._render_attachments()
        self.append_user(query, paths)
        self.set_processing(True, self.source_for_query(query))
        self.submit_requested.emit(query, paths)

    def _quick_send(self, text):
        self.input.setPlainText(text)
        self._submit()

    @staticmethod
    def source_for_query(text):
        lower = (text or "").lower()
        if "/grill-me" in lower or lower.startswith("grill:") or "interrógame:" in lower:
            return "Grill-me"
        if any(w in lower for w in ("mis reglas", "listar reglas", "regla permanente:", "guarda esta regla", "nueva regla")):
            return "Reglas permanentes"
        accion = any(w in lower for w in (
            "redacta", "elabora", "genera", "prepara", "haz", "crea", "escribe", "formula",
        ))
        if accion and any(w in lower for w in (
            "memorial", "impulso procesal", "demanda", "recurso", "contestación", "contestacion",
            "sustitución de poder", "sustitucion de poder",
        )):
            return "Memorial"
        if accion and any(w in lower for w in ("conciliación", "conciliacion", "acta")):
            return "Conciliación"
        if any(w in lower for w in ("término", "termino", "vencimiento", "días hábiles", "dias habiles")):
            return "Términos Rama"
        if any(w in lower for w in ("estado", "publicación", "publicacion", "rama judicial", "novedad")):
            return "Rama Judicial"
        return "Gemma"

    def attach_paths(self, paths):
        self._attached.extend(paths or [])
        self._render_attachments()

    def _render_attachments(self):
        self.attach_button.setText("＋" if not self._attached else "＋ %d" % len(self._attached))
        self.attach_button.setToolTip("Adjuntar archivos" if not self._attached else "Adjuntos: " + ", ".join(os.path.basename(x) for x in self._attached))

    def toggle_compact(self):
        if self._compact:
            self._compact = False
            # Primero se libera el tamaño fijo; si no, el mínimo nuevo choca
            # con el máximo de 380x130 y Qt ignora el cambio.
            self.setMaximumSize(16777215, 16777215)
            self.setMinimumSize(*self.MIN_EXPANDED_SIZE)
            self.page.setContentsMargins(11, 10, 11, 10)
            self.page.setSpacing(9)
            self.head_layout.setContentsMargins(12, 8, 8, 8)
            self.compose_layout.setContentsMargins(9, 8, 9, 8)
            self.toolbar.show()
            self.scroll.show()
            self.status.show()
            if self._update_message and not self._update_notice_dismissed:
                self.update_notice.show()
            self.quick_grill.show()
            self.quick_rules.show()
            self.input_label.show()
            self.input.show()
            self.paste_button.show()
            self.attach_button.show()
            self.send_button.show()
            self.search_button.show()
            self.update_button.show()
            self.pin_button.show()
            self.min_button.show()
            self.hide_button.show()
            self.size_grip.show()
            self.resize(*self.EXPANDED_SIZE)
            if self._search_was_visible:
                self.search.show()
            self.compact_button.setText("Compactar")
            self._update_bubble_widths()
            self.input.setFocus()
        else:
            self._search_was_visible = self.search.isVisible()
            self._compact = True
            self.update_notice.hide()
            self.search.hide()
            self.toolbar.hide()
            self.scroll.hide()
            self.status.hide()
            self.quick_grill.hide()
            self.quick_rules.hide()
            self.input_label.hide()
            self.paste_button.hide()
            self.attach_button.hide()
            self.search_button.hide()
            self.update_button.hide()
            self.pin_button.hide()
            self.min_button.hide()
            self.hide_button.hide()
            self.size_grip.hide()
            self.page.setContentsMargins(7, 5, 7, 5)
            self.page.setSpacing(5)
            self.head_layout.setContentsMargins(8, 3, 8, 3)
            self.compose_layout.setContentsMargins(7, 4, 7, 4)
            # Tamaño real de la barra compacta: orbe + Expandir + caja rápida.
            self.setFixedSize(*self.COMPACT_SIZE)
            self.compact_button.setText("Expandir")
            self.input.setFocus()

    def closeEvent(self, event):
        event.ignore()
        self.hide()

class FocusDialog(QDialog):
    """Editor del prompt local con restauración del texto predeterminado."""

    def __init__(self, text, on_save, parent=None, default_text=""):
        super().__init__(parent)
        self.setWindowTitle("Prompt del sistema")
        self.resize(560, 440)
        layout = QVBoxLayout(self)
        editor = QPlainTextEdit()
        editor.setPlainText(text)
        editor.setAccessibleName("Prompt del sistema")
        layout.addWidget(editor, 1)
        self.prompt_editor = editor
        self._on_save = on_save
        self._default_prompt = default_text
        buttons = QHBoxLayout()
        restore = QPushButton("Restaurar predeterminado")
        restore.setAccessibleName("Restaurar el prompt jurídico predeterminado")
        self.restore_button = restore
        restore.clicked.connect(self._restore_prompt)
        buttons.addWidget(restore)
        buttons.addStretch(1)
        cancel = QPushButton("Cancelar")
        save = QPushButton("Guardar")
        self.save_button = save
        cancel.clicked.connect(self.reject)
        save.clicked.connect(self._save_current_prompt)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)

    def _save_prompt(self, text):
        if self._on_save(text):
            self.accept()

    def _save_current_prompt(self):
        self._save_prompt(self.prompt_editor.toPlainText())

    def _restore_prompt(self):
        self.prompt_editor.setPlainText(self._default_prompt)
        self._save_prompt(self._default_prompt)


from ui_editorial.ventana import EditorialAvatarWindow

ModernAvatarWindow = EditorialAvatarWindow
