import json
import os
import sys
import uuid
from pathlib import Path

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFileDialog,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from recursos import resolver_ruta_asset
from iconos_hud import obtener_icono_hud
from ui_editorial.accesos_rapidos import BarraAccesosRapidosHUD, saludo_hora_editorial
from ui_editorial.burbuja_slide_fade import BurbujaChatAnimada
from ui_editorial.efecto_hover_cinetico import aplicar_hover_cinetico, aplicar_hover_a_botones
from ui_editorial.efecto_glitch_motor import disparar_glitch_motor, animar_indicador_elastico
from ui_editorial.animaciones_hud import (
    obtener_laser_telemetria,
    aplicar_retroceso_a_botones,
    instalar_reticula_arrastre,
)
from ui_editorial.command_deck import (
    CommandDeckEditorialHUD,
    MenuComandosEditorialHUD,
    StepperAgenteHUD,
    TarjetaActuacionHairlineHUD,
)
from ui_editorial.editorial_hud import (
    CarruselMotorEditorialHUD,
    CortinaSplashHUD,
    FichaHairlineHUD,
    TituloBlockWipeHUD,
    info_motor_editorial,
)
from ui_editorial.fuentes_macos import aplicar_tipografia_macos, crear_fuente_mac
from ui_editorial.historial_drop import DropZoneEditorialHUD, HistorialEditorialHUD
from ui_editorial.micro_interacciones import (
    BotonGlowHUD,
    HojaConfirmacionMac,
    InsigniaExportacionHUD,
    InsigniaVersionHUD,
)
from ui_editorial.nucleo_aura import NucleoAuraWidget
from ui_editorial.panel_hud import PanelPlegableHUD
from ui_editorial.sonidos_ui import ReproductorSonidosHUD
from ui_editorial.tarjeta_skeleton import TarjetaSkeletonWidget
from ui_editorial.temas_ui import (
    ACENTOS_PRESET,
    MODOS_BASE,
    TEMAS_GEMMA,
    GestorTemasHUD,
    LienzoChatTematizable,
)


_MOTOR_COLORES = {
    "claude_code": "#F97316",
    "claude": "#D97757",
    "codex": "#10B981",
    "antigravity": "#A855F7",
    "themis": "#E2C285",
    "copilot": "#6366F1",
    "deepseek": "#06B6D4",
    "opencode": "#F59E0B",
}

_ETIQUETA_A_MODO = {
    "Claude Code": "claude_code",
    "Claude": "claude",
    "Codex": "codex",
    "Antigravity": "antigravity",
    "Themis": "themis",
    "Copilot": "copilot",
    "GitHub Copilot": "copilot",
    "DeepSeek": "deepseek",
    "OpenCode": "opencode",
}

_ALIAS_MOTORES = {"github_copilot": "copilot"}


def _normalizar_modo_motor(mode):
    normalized = str(mode).strip().casefold().replace("-", "_").replace(" ", "_")
    return _ALIAS_MOTORES.get(normalized, normalized)


class _MotorPickerModel:
    """Compatibilidad de consulta para integraciones que leían el antiguo selector."""

    def __init__(self, window, engines):
        self.window = window
        self.engines = list(engines)
        self.index = 0

    def count(self):
        return len(self.engines)

    def itemText(self, index):
        return self.engines[index][1]

    def itemData(self, index):
        return self.engines[index][0]

    def itemIcon(self, index):
        return self.window._engine_icon(self.engines[index][0])

    def currentIndex(self):
        return self.index

    def currentData(self):
        return self.engines[self.index][0] if self.engines else None

    def findData(self, mode):
        return next((i for i, item in enumerate(self.engines) if item[0] == mode), -1)

    def setCurrentIndex(self, index):
        if not 0 <= index < len(self.engines):
            return
        self.index = index
        self.window._select_engine(self.window._label_by_mode[self.engines[index][0]])


class _SettingsPanel(QFrame):
    def __init__(self, window, parent=None):
        super().__init__(parent)
        self.window = window
        self.setObjectName("MisReglasPanel")
        self.setStyleSheet(
            "QFrame{background:#111927;border:1px solid #22304A;border-radius:14px}"
            "QLabel{background:transparent;color:#E2E8F0}"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(9)

        self._section(layout, "APARIENCIA")
        themes = QHBoxLayout()
        for label, mode in (("Obsidian", "obsidian"), ("Nordic", "nordic"), ("Forest", "forest"), ("Alabaster", "alabaster")):
            button = QPushButton(label)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _=False, value=mode: window.temas.set_modo(value))
            themes.addWidget(button)
        layout.addLayout(themes)

        accents = QHBoxLayout()
        for label, color in ACENTOS_PRESET:
            button = QPushButton(label)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setStyleSheet(f"border-bottom:2px solid {color}")
            button.clicked.connect(lambda _=False, value=color: window.temas.set_acento(value))
            accents.addWidget(button)
        custom = QPushButton("Color…")
        custom.clicked.connect(self._choose_accent)
        accents.addWidget(custom)
        layout.addLayout(accents)

        backgrounds = QHBoxLayout()
        for label, value in (("Sólido", "solido"), ("Degradado", "degradado"), ("Puntos HUD", "puntos")):
            button = QPushButton(label)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(lambda _=False, kind=value: window.temas.set_fondo(kind))
            backgrounds.addWidget(button)
        image = QPushButton("Imagen propia")
        image.clicked.connect(self._choose_background)
        backgrounds.addWidget(image)
        layout.addLayout(backgrounds)

        self._section(layout, "TIPOGRAFÍA Y OPACIDAD")
        font_row = QHBoxLayout()
        font_row.addWidget(QLabel("Tamaño"))
        smaller = QPushButton("A−")
        larger = QPushButton("A+")
        smaller.clicked.connect(lambda: window.temas.set_font_size(window.temas.font_size - 1))
        larger.clicked.connect(lambda: window.temas.set_font_size(window.temas.font_size + 1))
        font_row.addWidget(smaller)
        font_row.addWidget(larger)
        font_row.addSpacing(14)
        font_row.addWidget(QLabel("Opacidad HUD"))
        opacity = QSlider(Qt.Orientation.Horizontal)
        opacity.setRange(75, 100)
        opacity.setValue(int(window.temas.opacidad_hud * 100))
        opacity.valueChanged.connect(lambda value: window.temas.set_opacidad_hud(value / 100))
        font_row.addWidget(opacity, 1)
        layout.addLayout(font_row)

        self._section(layout, "TEMPERATURA DEL MODELO")
        temp_row = QHBoxLayout()
        self.temp_label = QLabel()
        temperature = QSlider(Qt.Orientation.Horizontal)
        temperature.setRange(0, 100)
        temperature.setValue(int(window.temas.temperatura * 100))
        temperature.valueChanged.connect(self._temperature_changed)
        temp_row.addWidget(self.temp_label)
        temp_row.addWidget(temperature, 1)
        for label, value in (("Preciso 0.1", 0.1), ("Equilibrado 0.5", 0.5), ("Creativo 0.8", 0.8)):
            button = QPushButton(label)
            button.clicked.connect(lambda _=False, v=value: temperature.setValue(int(v * 100)))
            temp_row.addWidget(button)
        layout.addLayout(temp_row)
        self._temperature_changed(temperature.value())

        sound_row = QHBoxLayout()
        self.sounds = QCheckBox("Sonidos de interfaz")
        self.sounds.setChecked(window.temas.sonidos_activos)
        self.sounds.toggled.connect(self._toggle_sounds)
        sound_row.addWidget(self.sounds)
        sound_row.addStretch()
        reset = QPushButton("Restablecer estilo")
        reset.clicked.connect(window.temas.restablecer)
        sound_row.addWidget(reset)
        configure = QPushButton("Configurar API Keys")
        window.configure_engine_button = configure
        configure.clicked.connect(lambda: window._call("configure_engine", window.current_engine_mode()))
        sound_row.addWidget(configure)
        layout.addLayout(sound_row)

        model_row = QHBoxLayout()
        model_row.addWidget(QLabel("Modelo Antigravity"))
        choose_agy = QPushButton("Elegir modelo…")
        choose_agy.setCursor(Qt.CursorShape.PointingHandCursor)
        choose_agy.clicked.connect(lambda: window._call("antigravity_model"))
        model_row.addWidget(choose_agy)
        model_row.addStretch()
        layout.addLayout(model_row)

        folder_btn = QPushButton("Abrir carpeta de documentos")
        folder_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        folder_btn.clicked.connect(window._open_docs_folder)
        folder_btn.setStyleSheet("text-align:left;color:#38BDF8;border:0;padding:5px")
        layout.addWidget(folder_btn)

    @staticmethod
    def _section(layout, title):
        label = QLabel(title)
        label.setFont(crear_fuente_mac(9))
        label.setStyleSheet("color:#38BDF8")
        layout.addWidget(label)

    def _choose_accent(self):
        from PySide6.QtGui import QColor

        color = QColorDialog.getColor(QColor(self.window.temas.acento), self, "Color de acento")
        if color.isValid():
            self.window.temas.set_acento(color.name())

    def _choose_background(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Seleccionar imagen de fondo", str(Path.home()),
            "Imágenes (*.png *.jpg *.jpeg *.webp)",
        )
        if path:
            self.window.temas.set_fondo("imagen", path)

    def _temperature_changed(self, value):
        temperature = value / 100
        self.window.temas.set_temperatura(temperature)
        try:
            import temperatura as _temp_mod
            _temp_mod.fijar_equilibrada(temperature)
        except Exception:
            pass
        self.temp_label.setText(f"TEMPERATURA · {temperature:.2f}")

    def _toggle_sounds(self, enabled):
        self.window.temas.set_sonidos_activos(enabled)
        self.window.sonidos.set_silenciado(not enabled)

    def aplicar_tema(self, paleta):
        self.setStyleSheet(
            "QFrame#MisReglasPanel{background:%s;border:1px solid %s;border-radius:14px}"
            "QLabel{background:transparent;color:%s}"
            "QPushButton{background:%s;color:%s;border:1px solid %s;border-radius:7px;padding:4px 8px}"
            "QPushButton:hover{border-color:%s;background:%s}"
            "QCheckBox{color:%s}"
            "QSlider::groove:horizontal{height:4px;background:%s;border-radius:2px}"
            "QSlider::handle:horizontal{width:12px;margin:-4px 0;background:%s;border-radius:6px}"
            % (
                paleta["bg_card"],
                paleta["borde"],
                paleta["texto"],
                paleta["bg_sub"],
                paleta["texto"],
                paleta["borde"],
                paleta["acento"],
                paleta["bg_sub"],
                paleta["texto"],
                paleta["borde"],
                paleta["acento"],
            )
        )
        secciones = {
            "APARIENCIA",
            "TIPOGRAFÍA Y OPACIDAD",
            "TEMPERATURA DEL MODELO",
        }
        for label in self.findChildren(QLabel):
            color = paleta["acento_texto"] if label.text() in secciones else paleta["texto"]
            label.setStyleSheet("color:%s;background:transparent;" % color)
        for button in self.findChildren(QPushButton):
            if button.text() in {label for label, _color in ACENTOS_PRESET}:
                color = dict(ACENTOS_PRESET)[button.text()]
                button.setStyleSheet(
                    "border-bottom:2px solid %s;background:%s;color:%s;"
                    % (color, paleta["bg_sub"], paleta["texto"])
                )
            elif button.text() == "Desinstalar GEMMA OS":
                button.setStyleSheet(
                    "text-align:left;color:%s;border:0;padding:5px"
                    % ("#BE123C" if paleta["es_claro"] else "#F43F5E")
                )
        self._sync_controls()

    def _sync_controls(self):
        self.sounds.blockSignals(True)
        self.sounds.setChecked(self.window.temas.sonidos_activos)
        self.sounds.blockSignals(False)

    def _choose_antigravity_model(self, model, checked):
        if not checked:
            return
        self.window.set_antigravity_model(model)
        self.window._call("antigravity_model", model)


_LEGADO_SESION_ID = "legado_historial_anterior"
_LEGADO_MARCADOR = ".migracion_legado.json"


def _generar_titulo_sesion(texto: str, max_len: int = 48) -> str:
    limpio = " ".join(str(texto or "").split()).strip(" \t\r\n\"'“”`—–-:;.,")
    if not limpio:
        return "Consulta"
    if len(limpio) <= max_len:
        return limpio
    recorte = limpio[:max_len].rsplit(" ", 1)[0].strip(" \t\r\n\"'“”`—–-:;.,")
    if not recorte:
        recorte = limpio[:max_len].rstrip()
    return f"{recorte}…"


def _load_session_safe(history, session_id):
    return next(
        (item for item in history.listar_sesiones(100) if item.get("id") == session_id),
        None,
    )


class EditorialAvatarWindow(QMainWindow):
    submit_requested = Signal(str, list)
    command_requested = Signal(str)

    def __init__(
        self,
        history_path,
        engines,
        callbacks=None,
        parent=None,
        version="0.1.5",
        history_dir=None,
        theme_path=None,
    ):
        super().__init__(parent)
        self.callbacks = callbacks or {}
        self.history_path = str(history_path)
        self._history_dir = history_dir
        self._theme_path = theme_path
        self.engines = [
            (_normalizar_modo_motor(mode), label) for mode, label in engines
        ]
        self._label_by_mode = {
            mode: label for mode, label in self.engines
        }
        self._mode_by_label = {label: mode for mode, label in self.engines}
        self._mode_by_label.update(_ETIQUETA_A_MODO)
        self._attached = []
        self._messages = []
        self._session_id = uuid.uuid4().hex
        self._session_title = "Nueva sesión"
        self._processing = False
        self._background_processing = False
        self._pending_turns = set()
        self._turn_widgets = {}
        self._turn_sources = {}
        self._last_submitted_turn_id = ""
        self._pending_source = ""
        self._engine_current_mode = self.engines[0][0] if self.engines else ""
        self.setWindowTitle("GEMMA OS")
        self.setMinimumSize(500, 640)
        self.resize(620, 820)
        self.setAcceptDrops(True)
        self.setWindowIcon(QIcon(resolver_ruta_asset(
            "assets/gemma_os.ico" if os.name == "nt"
            else "assets/gemma_os.icns" if sys.platform == "darwin"
            else "assets/gemma_os.png"
        )))
        app = QApplication.instance()
        if app:
            aplicar_tipografia_macos(app, 12)
        self._build(version)
        self._restore_legacy_history()
        self._bind_shortcuts()

    def _build(self, version):
        root = QWidget()
        root.setObjectName("editorialRoot")
        root.setStyleSheet(
            "QWidget#editorialRoot{background:#0B101B;color:#E2E8F0}"
            "QLabel{background:transparent;color:#E2E8F0}"
        )
        self.setCentralWidget(root)
        page = QVBoxLayout(root)
        page.setContentsMargins(14, 12, 14, 12)
        page.setSpacing(8)
        self.page = page

        header = QFrame()
        header.setObjectName("editorialHeader")
        header.setStyleSheet("QFrame{background:#111927;border:1px solid #22304A;border-radius:14px}")
        self.header = header
        head = QVBoxLayout(header)
        head.setContentsMargins(12, 8, 12, 8)
        head.setSpacing(4)
        identity = QHBoxLayout()
        identity.setSpacing(8)
        self.aura = NucleoAuraWidget(36)
        self.title = TituloBlockWipeHUD("GEMMA OS", "#38BDF8")
        self.title.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred
        )
        self.title.adjustSize()
        self.title.setFixedWidth(120)
        self.greeting = QLabel(saludo_hora_editorial())
        self.greeting.setFont(crear_fuente_mac(8, tracking_pct=104))
        self.greeting.setStyleSheet("color:#38BDF8")
        self.greeting.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred
        )
        self.greeting.adjustSize()
        self.version_badge = InsigniaVersionHUD("v" + version.removeprefix("v"))
        self.version_badge.setFixedSize(88, 26)
        self.version_badge.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        self.version_badge.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.version_badge.setCursor(Qt.CursorShape.ArrowCursor)
        self.version_badge.setAccessibleName("Versión oficial de GEMMA OS")
        self.version_badge.setToolTip("Versión oficial de GEMMA OS")
        self.history_button = BotonGlowHUD("Historial")
        self.rules_button = BotonGlowHUD("Mis reglas")
        self.settings_button = BotonGlowHUD("Ajustes")
        self.api_keys_button = BotonGlowHUD("API Keys")
        self.clear_button = BotonGlowHUD("Limpiar", "peligro")
        self.history_button.setFixedWidth(62)
        self.rules_button.setFixedWidth(72)
        self.settings_button.setFixedWidth(60)
        self.api_keys_button.setFixedWidth(62)
        self.clear_button.setFixedWidth(52)
        for widget in (self.aura, self.title, self.greeting):
            identity.addWidget(widget)
        identity.addSpacing(10)
        identity.addWidget(self.version_badge)
        identity.addStretch()
        self._crear_selector_temas(identity)
        head.addLayout(identity)
        header_actions = QHBoxLayout()
        header_actions.addStretch()
        for widget in (
            self.history_button,
            self.rules_button,
            self.settings_button,
            self.api_keys_button,
            self.clear_button,
        ):
            header_actions.addWidget(widget)
        head.addLayout(header_actions)
        self.history_button.clicked.connect(self._toggle_history)
        self.rules_button.clicked.connect(self._toggle_rules)
        self.settings_button.clicked.connect(self._toggle_settings)
        self.api_keys_button.clicked.connect(
            lambda: self._call("configure_engine", self.current_engine_mode())
        )
        self.clear_button.clicked.connect(self._ask_clear)
        page.addWidget(header)

        self.private_toolbar = QFrame()
        self.private_toolbar.setObjectName("privateControls")
        controls = QHBoxLayout(self.private_toolbar)
        controls.setContentsMargins(8, 4, 8, 4)
        controls.setSpacing(4)
        self.active_button = self._private_button(
            "Activo", "Activar o desactivar escucha activa", "active"
        )
        self.voice_button = self._private_button(
            "Voz", "Activar o desactivar respuestas habladas", "voice"
        )
        self.mira_button = self._private_button(
            "Mira", "Configurar Mira / Captura", "mira", checkable=False
        )
        self.system_mode = QComboBox()
        self.system_mode.setAccessibleName("Fuente de audio")
        self.system_mode.setToolTip("Fuente de audio para la escucha")
        for label, mode in (
            ("Sistema", "sistema"),
            ("Micrófono", "mic"),
            ("Ambos", "ambos"),
            ("Conversar", "conversar"),
        ):
            self.system_mode.addItem(label, mode)
        self.system_mode.currentIndexChanged.connect(self._audio_mode_changed)
        self.mic_button = self._private_button(
            "Micrófono", "Iniciar o detener la escucha", "listen"
        )
        self.forget_button = self._private_button(
            "Olvidar", "Limpiar la memoria de sesión", "forget", checkable=False
        )
        self.companion_button = self._private_button(
            "Compañero", "Activar o desactivar modo Compañero de pantalla", "companion"
        )
        self.copilot_button = self._private_button(
            "Copiloto: off", "Configurar Copiloto (Jurídico / Debate)", "copilot"
        )
        for _btn, _nombre, _activo in (
            (self.active_button, "activo", False),
            (self.voice_button, "voz", False),
            (self.mira_button, "mira", False),
            (self.mic_button, "microfono", False),
            (self.forget_button, "olvidar", False),
        ):
            _btn.setIcon(obtener_icono_hud(_nombre, _activo))
            _btn.setIconSize(QSize(18, 18))
        self.system_mode.setIconSize(QSize(18, 18))
        self.system_mode.setItemIcon(0, obtener_icono_hud("sistema", False))
        for button in (
            self.active_button,
            self.voice_button,
            self.mira_button,
            self.system_mode,
            self.mic_button,
            self.forget_button,
            self.companion_button,
            self.copilot_button,
        ):
            controls.addWidget(button)
        for _btn, _minimum_width in (
            (self.system_mode, 120),
            (self.mic_button, 126),
        ):
            _btn.setMinimumWidth(_minimum_width)
            _btn.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        page.addWidget(self.private_toolbar)
        aplicar_hover_a_botones(self.private_toolbar)
        aplicar_hover_cinetico(self.system_mode, color_acento="#38BDF8", radio=9.0)
        aplicar_retroceso_a_botones(self.private_toolbar, color_acento="#38BDF8", radio=9.0)

        self.export_badge = InsigniaExportacionHUD()
        page.addWidget(self.export_badge)

        self.history = HistorialEditorialHUD(
            str(
                Path(self._history_dir)
                if self._history_dir
                else Path(self.history_path).resolve().parent / "historial"
            )
        )
        self.history_panel = PanelPlegableHUD(self.history, abierto=False)
        self.history_panel.setVisible(False)
        page.addWidget(self.history_panel)
        self.history.sesion_seleccionada.connect(self._load_session)
        self.history.nueva_sesion.connect(self._new_session)

        self.temas = GestorTemasHUD(
            str(
                Path(self._theme_path)
                if self._theme_path
                else Path(self.history_path).resolve().parent / "config_ui_editorial.json"
            )
        )
        self.sonidos = ReproductorSonidosHUD(
            silenciado=not self.temas.sonidos_activos, parent=self
        )
        self.settings_widget = _SettingsPanel(self)
        self.settings_panel = PanelPlegableHUD(self.settings_widget, abierto=False)
        self.settings_panel.setVisible(False)
        page.addWidget(self.settings_panel)

        self.confirm_sheet = HojaConfirmacionMac(
            "¿Limpiar conversación actual?",
            "Se vaciarán los mensajes visibles del chat.",
        )
        self.confirm_sheet.confirmado.connect(self._clear_chat)
        self.confirm_sheet.cancelado.connect(lambda: self.sonidos.tocar("cerrar"))
        self.uninstall_sheet = HojaConfirmacionMac(
            "¿Desinstalar GEMMA OS?",
            "Puedes conservar o eliminar historial y configuración desde el desinstalador.",
        )
        self.uninstall_sheet.confirmado.connect(self._uninstall)
        page.addWidget(self.confirm_sheet)
        page.addWidget(self.uninstall_sheet)

        labels = [self._label_by_mode[mode] for mode, _ in self.engines]
        self.carousel = CarruselMotorEditorialHUD(labels)
        aplicar_hover_cinetico(self.carousel, color_acento=info_motor_editorial(self.carousel.motor_actual)[0], radio=14.0)
        self.facts = FichaHairlineHUD()
        page.addWidget(self.carousel)
        page.addWidget(self.facts)
        self.carousel.motor_cambiado.connect(self._select_engine)
        self.laser_telemetria = obtener_laser_telemetria(self.facts, color_acento="#38BDF8")

        self.quick_actions = BarraAccesosRapidosHUD()
        self.quick_actions.accion_solicitada.connect(self._run_quick_action)
        self.quick_actions.actualizar_solicitado.connect(self._buscar_actualizacion)
        page.addWidget(self.quick_actions)
        aplicar_retroceso_a_botones(self.quick_actions, color_acento="#38BDF8", radio=9.0)

        self.chat_canvas = LienzoChatTematizable(self.temas)
        canvas_layout = QVBoxLayout(self.chat_canvas)
        canvas_layout.setContentsMargins(10, 9, 10, 9)
        canvas_layout.setSpacing(7)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chat_body = QWidget()
        self.chat_body.setObjectName("ChatBody")
        self.chat_layout = QVBoxLayout(self.chat_body)
        self.chat_layout.setContentsMargins(3, 3, 3, 3)
        self.chat_layout.setSpacing(8)
        self.stepper = StepperAgenteHUD()
        self.skeleton = TarjetaSkeletonWidget("PROCESANDO CONSULTA")
        self.chat_layout.addWidget(self.stepper)
        self.chat_layout.addWidget(self.skeleton)
        self.chat_layout.addStretch(1)
        self.scroll.setWidget(self.chat_body)
        canvas_layout.addWidget(self.scroll)
        page.addWidget(self.chat_canvas, 1)

        self.drop_zone = DropZoneEditorialHUD()
        self.drop_zone.archivo_adjuntado.connect(self._add_attachment)
        self.drop_zone.adjunto_limpiado.connect(self._clear_attachments)
        page.addWidget(self.drop_zone)
        instalar_reticula_arrastre(self.drop_zone, color_acento="#38BDF8")
        self.command_menu = MenuComandosEditorialHUD(root)
        self.command_deck = CommandDeckEditorialHUD()
        aplicar_hover_a_botones(self.command_deck)
        aplicar_retroceso_a_botones(self.command_deck, color_acento="#38BDF8", radio=9.0)
        self.command_deck.texto_cambiado.connect(self._filter_commands)
        self.command_menu.comando_elegido.connect(self._select_command)
        self.command_deck.enviado.connect(self._submit_text)
        self.command_deck.adjuntar_solicitado.connect(self._choose_attachment)
        page.addWidget(self.command_deck)
        self.input = self.command_deck._input
        self.input.setAccessibleName("Mensaje para GEMMA OS")
        self.last_submitted_turn_id = ""

        self.engine = _MotorPickerModel(self, self.engines)
        self._update_engine_display(self._engine_current_mode, animated=False)
        self._apply_theme()
        self.temas.tema_cambiado.connect(self._apply_theme)
        self._position_command_menu()
        QTimer.singleShot(0, lambda: self.title.revelar("GEMMA OS", "#38BDF8"))
        self.input.setFocus()


    # --- Selector de 4 temas (diseño GEMMA OS v1.1.2) ---
    def _crear_selector_temas(self, layout):
        self._theme_dots = {}
        caja = QFrame()
        caja.setObjectName("themeDots")
        fila = QHBoxLayout(caja)
        fila.setContentsMargins(8, 4, 8, 4)
        fila.setSpacing(6)
        for modo in TEMAS_GEMMA:
            boton = QPushButton()
            boton.setFixedSize(16, 16)
            boton.setCursor(Qt.CursorShape.PointingHandCursor)
            boton.setToolTip(MODOS_BASE[modo]["nombre"] + "  (Alt+T)")
            boton.clicked.connect(lambda _=False, m=modo: self.temas.set_modo(m))
            fila.addWidget(boton)
            self._theme_dots[modo] = boton
        self.theme_dots_box = caja
        layout.addWidget(caja)

    def _actualizar_selector_temas(self, palette):
        caja = getattr(self, "theme_dots_box", None)
        if caja is None:
            return
        caja.setStyleSheet(
            "QFrame#themeDots{background:%s;border:1px solid %s;border-radius:11px}"
            % (palette["bg_sub"], palette["borde"])
        )
        for modo, boton in self._theme_dots.items():
            activo = palette.get("modo") == modo
            boton.setStyleSheet(
                "QPushButton{background:%s;border-radius:8px;border:2px solid %s}"
                "QPushButton:hover{border-color:%s}"
                % (
                    MODOS_BASE[modo]["acento_def"],
                    palette["texto"] if activo else palette["borde"],
                    palette["texto"],
                )
            )

    def _siguiente_tema(self):
        actual = self.temas.modo
        if actual in TEMAS_GEMMA:
            siguiente = TEMAS_GEMMA[(TEMAS_GEMMA.index(actual) + 1) % len(TEMAS_GEMMA)]
        else:
            siguiente = TEMAS_GEMMA[0]
        self.temas.set_modo(siguiente)

    def _bind_shortcuts(self):
        QShortcut(QKeySequence("Ctrl+M"), self, activated=self._cycle_engine)
        QShortcut(QKeySequence("Ctrl+L"), self, activated=self._ask_clear)
        QShortcut(QKeySequence("Escape"), self, activated=self._close_panels)
        QShortcut(QKeySequence("Alt+T"), self, activated=self._siguiente_tema)

    def focus_input(self):
        self.input.setFocus()

    def current_engine_mode(self):
        return self._engine_current_mode

    def _private_button(self, text, tooltip, action, checkable=True):
        button = QPushButton(text)
        button.setCheckable(checkable)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setToolTip(tooltip)
        button.clicked.connect(
            lambda _checked=False, name=action: self._call(
                "listen", self.system_mode.currentData()
            )
            if name == "listen"
            else self._call(name)
        )
        return button

    def _audio_mode_changed(self, index):
        if index >= 0:
            self._call("audio_mode", self.system_mode.itemData(index))

    def set_control(self, name, active, label=None):
        controls = {
            "active": (self.active_button, "Activo", "activo"),
            "voice": (self.voice_button, "Voz", "voz"),
            "mira": (self.mira_button, "Mira", "mira"),
            "companion": (self.companion_button, "Compañero", None),
        }
        control = controls.get(name)
        if control is None:
            return
        button, title, icono = control
        button.blockSignals(True)
        if button.isCheckable():
            button.setChecked(bool(active))
        if name != "mira":
            button.setText(label or title)
        if icono:
            button.setIcon(obtener_icono_hud(icono, bool(active)))
            button.setIconSize(QSize(18, 18))
        button.blockSignals(False)

    def set_copilot(self, active, specialty="juridico"):
        texto = "Debate" if "debate" in str(specialty).lower() else "Jurídico"
        self.copilot_button.blockSignals(True)
        self.copilot_button.setChecked(bool(active))
        self.copilot_button.setText("Copiloto: " + (texto if active else "off"))
        self.copilot_button.blockSignals(False)

    def set_listening(self, active):
        self.mic_button.blockSignals(True)
        self.mic_button.setChecked(bool(active))
        self.mic_button.setText("Detener escucha" if active else "Micrófono")
        self.mic_button.setIcon(obtener_icono_hud("microfono", bool(active)))
        self.mic_button.setIconSize(QSize(18, 18))
        self.mic_button.blockSignals(False)

    @staticmethod
    def _engine_icon(mode):
        import motor
        from PySide6.QtCore import QByteArray
        from PySide6.QtGui import QPainter, QPixmap
        from PySide6.QtSvg import QSvgRenderer

        renderer = QSvgRenderer(QByteArray(motor.icono_svg(mode).encode("utf-8")))
        if not renderer.isValid():
            raise ValueError(f"El icono SVG de {mode} no es válido.")
        pixmap = QPixmap(24, 24)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        return QIcon(pixmap)

    def _mode_for_label(self, label):
        mode = self._mode_by_label.get(label) or next(
            (mode for mode, _ in self.engines if self._label_by_mode[mode] == label),
            "",
        )
        return _normalizar_modo_motor(mode)

    def _update_engine_display(self, mode, animated=True):
        mode = _normalizar_modo_motor(mode)
        label = self._label_by_mode.get(mode, mode)
        color = _MOTOR_COLORES.get(mode, "#38BDF8")
        _default_color, description = info_motor_editorial(label)
        self._engine_current_mode = mode
        self.carousel.seleccionar(label, emitir=False)
        self.facts.actualizar_valores([label, description], color)
        if animated:
            self.aura.impulsar_cambio(color)
        else:
            self.aura.set_estado("reposo", color)

    def _select_engine(self, label):
        mode = self._mode_for_label(label)
        if not mode or mode == self._engine_current_mode:
            return
        self.set_engine(mode, animated=True)
        self.sonidos.tocar("abrir")
        self._call("engine", mode)
        motor_label = self._label_by_mode.get(mode, mode)
        color_acento = _MOTOR_COLORES.get(mode, "#38BDF8")
        disparar_glitch_motor(self.carousel, motor_label, color_acento)

    def set_engine(self, mode, animated=False):
        mode = _normalizar_modo_motor(mode)
        if mode not in self._label_by_mode:
            return
        self._engine_current_mode = mode
        self.engine.index = self.engine.findData(mode)
        self._update_engine_display(mode, animated=animated)

    def refresh_engine_statuses(self):
        return None

    def set_antigravity_model(self, model):
        self.antigravity_model_value = model
        for value in ("gemini-3.8-flash", "hydrogen"):
            button = getattr(
                self, "antigravity_" + value.replace("-", "_").replace(".", "_"), None
            )
            if button:
                button.blockSignals(True)
                button.setChecked(value == model)
                button.blockSignals(False)

    def _call(self, action, value=None):
        callback = self.callbacks.get(action)
        if callback:
            return callback(value) if value is not None else callback()
        return None

    def append_engine_notice(self, text):
        notice = BurbujaChatAnimada(
            text,
            es_usuario=False,
            acento="#F59E0B",
            texto_acento="#0B101B",
            es_claro=self.temas.pal()["es_claro"],
            font_size=11,
            etiqueta_autor="MOTOR · CONFIGURACIÓN",
            color_motor="#F59E0B",
        )
        notice.aplicar_tema(self.temas.pal())
        self.chat_layout.insertWidget(max(0, self.chat_layout.count() - 1), notice)
        QTimer.singleShot(0, self._scroll_to_bottom)

    def _toggle_history(self):
        self.history_panel.setVisible(True)
        self.history_panel.alternar()
        self.sonidos.tocar("abrir")

    def _toggle_rules(self):
        self._submit_text("Mis reglas")
        self.sonidos.tocar("abrir")

    def _close_panels(self):
        if self.history_panel.esta_abierto:
            self.history_panel.establecer_abierto(False)
        if self.settings_panel.esta_abierto:
            self.settings_panel.establecer_abierto(False)

    def _ask_clear(self):
        self.confirm_sheet.setVisible(True)

    def _toggle_settings(self):
        self.settings_panel.setVisible(True)
        self.settings_panel.alternar()
        self.sonidos.tocar("abrir")

    def _open_docs_folder(self):
        import plataforma
        carpeta = plataforma.carpeta_asistente()
        os.makedirs(carpeta, exist_ok=True)
        plataforma.abrir(carpeta)

    def _uninstall(self):
        choice = QMessageBox(self)
        choice.setWindowTitle("Datos locales")
        choice.setText("¿Qué deseas hacer con el historial y la configuración?")
        keep = choice.addButton("Conservar datos", QMessageBox.ButtonRole.AcceptRole)
        delete = choice.addButton("Eliminar datos", QMessageBox.ButtonRole.DestructiveRole)
        choice.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        choice.exec()
        selected = choice.clickedButton()
        if selected is keep:
            self._call("uninstall", True)
        elif selected is delete:
            self._call("uninstall", False)
        else:
            return
        self.close()

    def _clear_chat(self):
        self._messages.clear()
        self._turn_widgets.clear()
        self._turn_sources.clear()
        self._pending_turns.clear()
        self._background_processing = False
        self._processing = False
        self.command_deck.set_processing(False)
        for index in reversed(range(self.chat_layout.count())):
            item = self.chat_layout.itemAt(index)
            widget = item.widget() if item else None
            if widget not in (self.stepper, self.skeleton):
                self.chat_layout.takeAt(index)
                if widget:
                    widget.deleteLater()
        self.chat_layout.addStretch(1)
        self.skeleton.detener()
        self.stepper.detener()
        self._session_id = uuid.uuid4().hex
        self._session_title = "Nueva sesión"
        self._save_session()
        self.sonidos.tocar("cerrar")

    def _new_session(self):
        if self._messages:
            self._save_session()
        self._clear_chat()
        self.history_panel.establecer_abierto(False)

    def _save_session(self):
        if not self._messages:
            return
        try:
            self.history.guardar_sesion(
                self._session_id,
                self._session_title,
                self._label_by_mode.get(self._engine_current_mode, self._engine_current_mode),
                list(self._messages),
            )
        except OSError as error:
            self.set_status(f"No se pudo guardar el historial: {error}")

    def _load_session(self, session_id):
        session = _load_session_safe(self.history, session_id)
        if not session:
            self.set_status("No se encontró la sesión seleccionada.")
            return
        self._clear_chat()
        self._session_id = session_id
        self._session_title = str(session.get("titulo", "Consulta"))
        self._messages = list(session.get("mensajes", []))
        for entry in self._messages:
            role = entry.get("rol", entry.get("role", "assistant"))
            text = entry.get("texto", entry.get("text", ""))
            self._insert_message(role, str(text), entry.get("motor", ""))
        self.history_panel.establecer_abierto(False)

    def _delete_session(self, session_id):
        eliminada = self.history.eliminar_sesion(session_id)
        if eliminada and session_id == self._session_id:
            self._clear_chat()
        return eliminada

    def _insert_message(self, role, text, source="", layout_index=None):
        if role == "separator":
            label = QLabel(text)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setStyleSheet("color:%s" % self.temas.pal()["texto_sec"])
            self._insert_chat_widget(label, layout_index)
            return label
        is_user = role in ("user", "usuario")
        palette = self.temas.pal()
        label = self._label_by_mode.get(source, source)
        color = _MOTOR_COLORES.get(source, _MOTOR_COLORES.get(self._engine_current_mode, "#38BDF8"))
        rama_result = str(source).casefold() == "rama judicial"
        if not is_user and rama_result:
            card = TarjetaActuacionHairlineHUD(
                len(self._messages),
                "RESULTADO · RAMA JUDICIAL",
                [("ACTUACIÓN", text)],
                color,
            )
            card.exportar_pulsado.connect(self._export_xlsx)
            widget = card
        else:
            widget = BurbujaChatAnimada(
                text,
                es_usuario=is_user,
                acento=palette["acento"],
                texto_acento=palette["texto_acento"],
                es_claro=palette["es_claro"],
                font_size=palette["font_size"],
                etiqueta_autor="CONSULTA" if is_user else f"{label} · RESPUESTA",
                color_motor=color,
            )
        widget.aplicar_tema(palette)
        self._insert_chat_widget(widget, layout_index)
        return widget

    def _insert_chat_widget(self, widget, layout_index=None):
        index = (
            max(0, self.chat_layout.count() - 1)
            if layout_index is None
            else max(0, min(layout_index, self.chat_layout.count() - 1))
        )
        self.chat_layout.insertWidget(index, widget)
        widget.adjustSize()
        widget.updateGeometry()
        self.chat_layout.activate()
        self.chat_body.adjustSize()
        self.chat_body.updateGeometry()
        QTimer.singleShot(0, self._scroll_to_bottom)
        QTimer.singleShot(60, self._scroll_to_bottom)

    def append_user(self, text, attachments=None):
        body = str(text)
        files = list(attachments or [])
        if files:
            body += "\n\nAdjuntos: " + ", ".join(os.path.basename(path) for path in files)
        turn_id = uuid.uuid4().hex
        self._messages.append({
            "rol": "user",
            "texto": body,
            "motor": self._engine_current_mode,
            "turn_id": turn_id,
        })
        self._turn_sources[turn_id] = self._engine_current_mode
        if self._session_title in ("", "Nueva sesión", "Consulta") and len(self._messages) == 1:
            self._session_title = _generar_titulo_sesion(text)
        self._turn_widgets[turn_id] = self._insert_message(
            "user", body, self._engine_current_mode
        )
        self._save_session()
        self.sonidos.tocar("enviar")
        return turn_id

    def append_assistant(self, text, source=None, turn_id=None):
        motor_mode = self._turn_sources.get(turn_id, self._engine_current_mode)
        entry = {
            "rol": "assistant",
            "texto": str(text),
            "motor": motor_mode,
        }
        if turn_id:
            entry["turn_id"] = turn_id
        if turn_id in self._turn_widgets:
            message_index = next(
                index
                for index, message in enumerate(self._messages)
                if message.get("turn_id") == turn_id and message.get("rol") == "user"
            )
            insert_index = message_index + 1
            while (
                insert_index < len(self._messages)
                and self._messages[insert_index].get("turn_id") == turn_id
            ):
                insert_index += 1
            self._messages.insert(insert_index, entry)
            layout_index = self.chat_layout.indexOf(self._turn_widgets[turn_id]) + 1
            while layout_index < self.chat_layout.count() - 1:
                following = self.chat_layout.itemAt(layout_index).widget()
                if not following or getattr(following, "_turn_id", None) != turn_id:
                    break
                layout_index += 1
            widget = self._insert_message(
                "assistant",
                str(text),
                source or self._label_by_mode.get(motor_mode, motor_mode),
                layout_index,
            )
            widget._turn_id = turn_id
        else:
            self._messages.append(entry)
            self._insert_message(
                "assistant", str(text), source or self._pending_source or motor_mode
            )
        self._save_session()
        self.laser_telemetria.detener()
        self.set_processing(False, turn_id=turn_id)
        self.sonidos.tocar("respuesta")
        if turn_id:
            self._turn_widgets.pop(turn_id, None)
            self._turn_sources.pop(turn_id, None)

    def append_separator(self, text="Nueva sesión"):
        self._messages.append({"rol": "separator", "texto": text, "motor": ""})
        label = QLabel(text)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet("color:%s" % self.temas.pal()["texto_sec"])
        self._insert_chat_widget(label)
        self._save_session()

    def set_processing(self, active, source=None, turn_id=None):
        if turn_id:
            if active:
                self._pending_turns.add(turn_id)
            else:
                self._pending_turns.discard(turn_id)
        else:
            self._background_processing = bool(active)
        self._processing = bool(self._pending_turns or self._background_processing)
        self.command_deck.set_processing(self._processing)
        if not self._processing and hasattr(self, "laser_telemetria"):
            self.laser_telemetria.detener()
        if source:
            self._pending_source = str(source)
        color = _MOTOR_COLORES.get(self._engine_current_mode, "#38BDF8")
        self.aura.set_estado("procesando" if self._processing else "reposo", color)
        if self._processing:
            self.stepper.iniciar(0)
            self.skeleton.iniciar(f"PROCESANDO CON {self._label_by_mode.get(self._engine_current_mode, 'MOTOR').upper()}", color)
            QTimer.singleShot(700, lambda: self.stepper.set_paso(1) if self._processing else None)
            QTimer.singleShot(1600, lambda: self.stepper.set_paso(2) if self._processing else None)
        else:
            self.skeleton.detener()
            self.stepper.completar_y_ocultar(180)
            self._pending_source = ""

    def set_status(self, text):
        self.setToolTip(str(text))

    def _submit_text(self, text):
        query = text.strip()
        if not query and not self._attached:
            return
        command = query.lower()
        if command in ("/motor",):
            self._cycle_engine()
            return
        if command == "/razonamiento" or command.startswith("/razonamiento "):
            argumentos = query.split()
            modo = self.current_engine_mode()
            motor_label = self._label_by_mode.get(modo, modo)
            uso = "Uso: /razonamiento [low|medium|high]"
            if len(argumentos) > 2:
                QMessageBox.information(self, "Razonamiento", uso)
                return
            try:
                if len(argumentos) == 1:
                    nivel = self._call("reasoning_effort", (modo, None))
                    if nivel is None:
                        raise RuntimeError("No se pudo leer el nivel guardado.")
                    mensaje = f"{motor_label}: nivel actual {nivel}.\n\n{uso}"
                else:
                    nivel = self._call(
                        "reasoning_effort", (modo, argumentos[1].casefold())
                    )
                    if nivel is None:
                        raise RuntimeError("No se pudo guardar el nivel.")
                    mensaje = f"Razonamiento {nivel} guardado para {motor_label}."
            except (OSError, RuntimeError, ValueError) as error:
                QMessageBox.warning(self, "No se pudo cambiar el razonamiento", str(error))
                return
            QMessageBox.information(self, "Razonamiento", mensaje)
            return
        if command in ("/limpiar",):
            self._ask_clear()
            return
        if command in ("/excel", "exportar estados"):
            self._export_xlsx()
            return
        if command.startswith("/rama"):
            detalle = query[len("/rama"):].strip()
            query = "Consulta Rama Judicial: " + (
                detalle or "actuaciones recientes de mis procesos registrados."
            )
        elif command.startswith("/excel"):
            self._export_xlsx()
            return
        paths = list(dict.fromkeys(self._attached))
        self._attached.clear()
        self.drop_zone.limpiar_adjunto()
        turn_id = self.append_user(query, paths)
        self._last_submitted_turn_id = turn_id
        self.last_submitted_turn_id = turn_id
        self.set_processing(
            True,
            self._label_by_mode.get(self._engine_current_mode),
            turn_id=turn_id,
        )
        color_acento = _MOTOR_COLORES.get(self._engine_current_mode, "#38BDF8")
        self.laser_telemetria.iniciar(color_acento=color_acento)
        self.submit_requested.emit(query, paths)
        self.command_menu.setVisible(False)

    def _submit(self):
        self._submit_text(self.input.text())

    def _select_command(self, command):
        self.command_menu.setVisible(False)
        self.command_deck.clear()
        self._submit_text(command)

    def _filter_commands(self, texto):
        self.command_menu.filtrar(texto)
        if self.command_menu.isVisible():
            QTimer.singleShot(0, self._position_command_menu)

    def _position_command_menu(self):
        if not hasattr(self, "command_menu") or not self.command_menu.isVisible():
            return
        self.command_menu.adjustSize()
        origen = self.command_deck.mapTo(self.centralWidget(), QPoint(0, 0))
        alto = min(self.command_menu.sizeHint().height(), origen.y())
        self.command_menu.setGeometry(
            origen.x(),
            max(0, origen.y() - alto - 4),
            self.command_deck.width(),
            alto,
        )
        self.command_menu.raise_()

    def _buscar_actualizacion(self):
        try:
            import actualizacion
            actualizacion.buscar_manual(self)
        except Exception as e:
            print("[actualizacion] el botón falló:", e, flush=True)

    def _run_quick_action(self, action):
        normalized = action.casefold()
        if "exportar" in normalized:
            self._export_xlsx()
        elif "proceso" in normalized:
            self._submit_text("Revisar procesos registrados en Rama Judicial y sus últimas actuaciones.")
        else:
            self._submit_text("Consulta las actuaciones recientes de Rama Judicial para mis procesos registrados.")

    def _cycle_engine(self):
        next_index = (self.engine.index + 1) % max(1, self.engine.count())
        self.engine.setCurrentIndex(next_index)

    def _export_xlsx(self):
        try:
            import vigilancia_rama
            ruta, total, novedades, _meta = vigilancia_rama.exportar_excel_publicaciones(
                retornar_meta=True
            )
            if not ruta:
                self.sonidos.tocar("error")
                QMessageBox.information(self, "Exportación XLSX", "No hay procesos registrados para exportar.")
                return
            self.export_badge.disparar()
            self.sonidos.tocar("exito")
            self.setToolTip(f"Exportado: {ruta} · procesos {total} · novedades {novedades}")
        except (OSError, ValueError, RuntimeError) as error:
            self.sonidos.tocar("error")
            QMessageBox.warning(self, "No se pudo exportar XLSX", str(error))

    def _add_attachment(self, path):
        if path and path not in self._attached:
            self._attached.append(path)

    def _choose_attachment(self):
        paths, _selected_filter = QFileDialog.getOpenFileNames(
            self, "Adjuntar archivos a la consulta"
        )
        self.attach_paths(paths)

    def _clear_attachments(self):
        self._attached.clear()

    def attach_paths(self, paths):
        for path in paths or []:
            self._add_attachment(path)
        if self._attached:
            self.drop_zone.adjuntar_archivo(self._attached[-1])

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        self.attach_paths(paths)
        event.acceptProposedAction()

    def _restore_legacy_history(self):
        """Migra historial_chat.json una sola vez a historial/ sin cargarlo en la sesión activa."""
        carpeta = Path(self.history._carpeta)
        marcador = carpeta / _LEGADO_MARCADOR
        if marcador.exists():
            return False
        if any(s.get("id") == _LEGADO_SESION_ID for s in self.history.listar_sesiones(100)):
            return False
        try:
            with open(self.history_path, encoding="utf-8") as stream:
                entries = json.load(stream)
        except (OSError, ValueError, TypeError):
            return False
        if not isinstance(entries, list):
            return False
        mensajes = []
        for entry in entries[-100:]:
            if not isinstance(entry, dict):
                continue
            role = entry.get("role")
            text = entry.get("text")
            if role in ("user", "assistant") and isinstance(text, str):
                mensajes.append(
                    {"rol": role, "texto": text, "motor": entry.get("source", "")}
                )
        if not mensajes:
            return False
        try:
            self.history.guardar_sesion(
                _LEGADO_SESION_ID,
                "Historial anterior",
                "Legado",
                mensajes,
            )
            os.makedirs(carpeta, exist_ok=True)
            with open(marcador, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "migrado": True,
                        "sesion_id": _LEGADO_SESION_ID,
                        "origen": os.path.basename(self.history_path),
                    },
                    f,
                    ensure_ascii=False,
                )
        except (OSError, ValueError):
            return False
        return True

    def _apply_theme(self, palette=None):
        palette = palette or self.temas.pal()
        self._actualizar_selector_temas(palette)
        self.chat_canvas.update()
        self.chat_body.setStyleSheet("QWidget#ChatBody{background:transparent}")
        app = QApplication.instance()
        if app:
            app.setFont(crear_fuente_mac(palette["font_size"]))
        self.centralWidget().setStyleSheet(
            "QWidget#editorialRoot{background:%s;color:%s}"
            "QLabel{background:transparent;color:%s}"
            % (palette["bg_app"], palette["texto"], palette["texto"])
        )
        self.header.setStyleSheet(
            "QFrame#editorialHeader{background:%s;border:1px solid %s;border-radius:14px}"
            % (palette["bg_card"], palette["borde"])
        )
        self.private_toolbar.setStyleSheet(
            "QFrame#privateControls{background:%s;border:1px solid %s;border-radius:11px}"
            % (palette["bg_card"], palette["borde"])
        )
        for button in (
            self.active_button,
            self.voice_button,
            self.mira_button,
            self.mic_button,
            self.forget_button,
            self.companion_button,
            self.copilot_button,
        ):
            button.setFont(crear_fuente_mac(8, QFont.Weight.DemiBold, 98.0))
            button.setStyleSheet(
                "QPushButton{background:%s;color:%s;border:1px solid %s;"
                "border-radius:8px;padding:5px 8px}"
                "QPushButton:hover{border-color:%s}"
                "QPushButton:checked{background:%s;color:%s;border-color:%s}"
                % (
                    palette["bg_sub"],
                    palette["texto"],
                    palette["borde"],
                    palette["acento"],
                    palette["acento"],
                    palette["texto_acento"],
                    palette["acento"],
                )
            )
        self.system_mode.setStyleSheet(
            "QComboBox{background:%s;color:%s;border:1px solid %s;"
            "border-radius:8px;padding:5px 8px}"
            "QComboBox:focus{border-color:%s}"
            % (
                palette["bg_sub"],
                palette["texto"],
                palette["borde"],
                palette["acento"],
            )
        )
        self.greeting.setStyleSheet("color:%s" % palette["acento_texto"])
        self.aura.aplicar_tema(palette)
        self.title.aplicar_tema(palette)
        self.version_badge.aplicar_tema(palette)
        for button in (
            self.history_button,
            self.rules_button,
            self.settings_button,
            self.api_keys_button,
            self.clear_button,
        ):
            button.aplicar_tema(palette)
        self.settings_widget.aplicar_tema(palette)
        self.history.aplicar_tema(palette)
        self.carousel.aplicar_tema(palette)
        self.facts.aplicar_tema(palette)
        self.quick_actions.aplicar_tema(palette)
        self.command_menu.aplicar_tema(palette)
        self.command_deck.aplicar_tema(palette)
        self.drop_zone.aplicar_tema(palette)
        self.stepper.aplicar_tema(palette)
        self.skeleton.aplicar_tema(palette)
        self.confirm_sheet.aplicar_tema(palette)
        self.uninstall_sheet.aplicar_tema(palette)
        self.export_badge.aplicar_tema(palette)
        for index in range(self.chat_layout.count()):
            widget = self.chat_layout.itemAt(index).widget()
            aplicar_tema = getattr(widget, "aplicar_tema", None)
            if callable(aplicar_tema):
                aplicar_tema(palette)
            elif isinstance(widget, QLabel):
                widget.setStyleSheet("color:%s" % palette["texto_sec"])

    def _scroll_to_bottom(self):
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    @staticmethod
    def source_for_query(text):
        query = (text or "").casefold()
        if any(term in query for term in ("rama judicial", "radicado", "/rama")):
            return "Rama Judicial"
        if any(term in query for term in ("mis reglas", "regla permanente")):
            return "Reglas permanentes"
        if any(term in query for term in ("término", "termino", "vencimiento")):
            return "Términos Rama"
        return "GEMMA OS"

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.chat_canvas.update()
        if self.command_menu.isVisible():
            QTimer.singleShot(0, self._position_command_menu)

    def showEvent(self, event):
        super().showEvent(event)
        if getattr(self, "_splash_shown", False):
            return
        self._splash_shown = True
        self.splash = CortinaSplashHUD(self, version="v0.1.5")
        self.splash.show()
        QTimer.singleShot(250, self.splash.levantar)

    def closeEvent(self, event):
        self._save_session()
        event.accept()

