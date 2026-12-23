from datetime import datetime
import os
from pathlib import Path
import re
import persistencia_json
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

try:
    from ui_editorial.fuentes_macos import crear_fuente_mac
    from ui_editorial.temas_ui import MODOS_BASE, color_texto_legible
except ImportError:
    from fuentes_macos import crear_fuente_mac
    from temas_ui import MODOS_BASE, color_texto_legible

COLORES_MOTORES = {
    "Auto": "#38BDF8",
    "Claude Code": "#F97316",
    "Codex": "#10B981",
    "Antigravity": "#A855F7",
    "Copilot": "#6366F1",
    "DeepSeek": "#06B6D4",
}


_SESION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def _validar_sesion_id(sesion_id: str) -> str | None:
    if not isinstance(sesion_id, str):
        return None
    limpio = sesion_id.strip()
    if not _SESION_ID_RE.fullmatch(limpio):
        return None
    return limpio


class HistorialEditorialHUD(QFrame):
    """Cajón editorial de sesiones guardadas en JSON con índices 01/02/03 y divisores 1px."""

    sesion_seleccionada = Signal(str)
    nueva_sesion = Signal()

    def __init__(self, carpeta_historial: str | None = None, parent=None):
        super().__init__(parent)
        self._carpeta = carpeta_historial or os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "historial"
        )
        self._tema = dict(MODOS_BASE["oscuro"])
        self.setStyleSheet("QFrame{background:#111927;border:1px solid #22304A;border-radius:14px}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        top = QHBoxLayout()
        self._titulo = QLabel("ARCHIVO DE SESIONES · HISTORIAL")
        self._titulo.setFont(crear_fuente_mac(9, QFont.Weight.Bold, 103.0))
        self._titulo.setStyleSheet("color:#38BDF8;border:none;background:transparent;")

        btn_new = QPushButton("+ Nueva sesión")
        btn_new.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_new.setFont(crear_fuente_mac(9, QFont.Weight.DemiBold, 99.0))
        btn_new.setStyleSheet(
            "QPushButton{background:#162033;color:#E2E8F0;border:1px solid #26344E;border-radius:8px;padding:4px 10px}"
            "QPushButton:hover{border-color:#38BDF8;color:#FFFFFF}"
        )
        btn_new.clicked.connect(self.nueva_sesion.emit)
        self._btn_new = btn_new
        top.addWidget(self._titulo)
        top.addStretch()
        top.addWidget(btn_new)
        lay.addLayout(top)

        self._search = QLineEdit()
        self._search.setPlaceholderText("Filtrar sesiones por radicado, tema o motor...")
        self._search.setFont(crear_fuente_mac(10, QFont.Weight.Normal, 99.0))
        self._search.setStyleSheet(
            "QLineEdit{background:#0B101B;color:#F8FAFC;border:1px solid #1E293B;border-radius:8px;padding:6px 10px}"
            "QLineEdit:focus{border-color:#38BDF8}"
        )
        self._search.textChanged.connect(self._filtrar)
        lay.addWidget(self._search)

        self._lista_layout = QVBoxLayout()
        self._lista_layout.setSpacing(0)
        lay.addLayout(self._lista_layout)

        self._items: list[tuple[str, QWidget]] = []
        self.recargar()

    def guardar_sesion(self, sesion_id: str, titulo: str, motor: str, mensajes: list[dict]) -> str:
        sid = _validar_sesion_id(sesion_id)
        if not sid:
            raise ValueError(f"ID de sesión inválido: {sesion_id!r}")
        os.makedirs(self._carpeta, exist_ok=True)
        carpeta_real = Path(self._carpeta).resolve()
        ruta = (carpeta_real / f"{sid}.json").resolve()
        if ruta.parent != carpeta_real:
            raise ValueError("Ruta de sesión fuera de la carpeta de historial.")
        payload = {
            "id": sid,
            "titulo": titulo.strip() or "Sesión sin título",
            "motor": motor,
            "fecha": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "mensajes": mensajes,
            "buscar": " ".join(
                str(item.get("texto", item.get("text", "")))
                for item in mensajes
                if isinstance(item, dict)
            ),
        }
        persistencia_json.escribir_json_atomico(
            ruta,
            payload,
            usar_lock=True,
            indent=2,
            ensure_ascii=False,
        )
        self.recargar()
        return str(ruta)

    def eliminar_sesion(self, sesion_id: str) -> bool:
        sid = _validar_sesion_id(sesion_id)
        if not sid or not os.path.isdir(self._carpeta):
            return False
        carpeta_real = Path(self._carpeta).resolve()
        ruta = (carpeta_real / f"{sid}.json").resolve()
        if ruta.parent != carpeta_real or not ruta.is_file():
            return False
        try:
            ruta.unlink()
        except OSError:
            return False
        self.recargar()
        return True

    def listar_sesiones(self, limite: int = 12) -> list[dict]:
        if not os.path.isdir(self._carpeta):
            return []
        archivos = sorted(
            (os.path.join(self._carpeta, n) for n in os.listdir(self._carpeta) if n.endswith(".json")),
            key=lambda p: os.path.getmtime(p),
            reverse=True,
        )[:limite]
        res = []
        for ruta in archivos:
            try:
                data, ok = persistencia_json.leer_json_seguro(
                    ruta,
                    dict,
                    tipo_esperado=dict,
                    respaldar_corrupto=True,
                )
                if ok and isinstance(data, dict) and "id" in data:
                    res.append(data)
            except Exception:
                continue
        return res

    def recargar(self) -> None:
        while self._lista_layout.count():
            item = self._lista_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._items.clear()

        sesiones = self.listar_sesiones()
        if not sesiones:
            self._vacio = QLabel("Sin sesiones guardadas todavía. Inicia una consulta para archivarla.")
            self._vacio.setFont(crear_fuente_mac(9, QFont.Weight.Normal, 99.0))
            self._vacio.setStyleSheet(
                "color:%s;padding:8px 4px;border:none;background:transparent;"
                % self._tema["texto_sec"]
            )
            self._lista_layout.addWidget(self._vacio)
            return

        for idx, s in enumerate(sesiones):
            sid = str(s.get("id", ""))
            titulo = str(s.get("titulo", "Consulta"))
            motor = str(s.get("motor", "Auto"))
            fecha = str(s.get("fecha", ""))
            buscar = str(s.get("buscar", ""))
            color = color_texto_legible(
                COLORES_MOTORES.get(motor, "#38BDF8"),
                self._tema["bg_card"],
            )

            row = QPushButton()
            row.setCursor(Qt.CursorShape.PointingHandCursor)
            borde_inf = "border-bottom:1px solid #1E293B;" if idx < len(sesiones) - 1 else "border-bottom:none;"
            row.setStyleSheet(self._estilo_fila(borde_inf))
            row.clicked.connect(lambda _=False, target=sid: self.sesion_seleccionada.emit(target))

            rl = QHBoxLayout(row)
            rl.setContentsMargins(6, 7, 6, 7)
            rl.setSpacing(10)

            l_num = QLabel(f"{idx + 1:02d}")
            l_num.setFont(crear_fuente_mac(10, QFont.Weight.Bold, 102.0))
            l_num.setStyleSheet(f"color:{color};border:none;background:transparent;")

            l_tit = QLabel(titulo)
            l_tit.setFont(crear_fuente_mac(10, QFont.Weight.Medium, 98.5))
            l_tit.setStyleSheet(
                "color:%s;border:none;background:transparent;" % self._tema["texto"]
            )

            l_meta = QLabel(f"{motor} · {fecha}")
            l_meta.setFont(crear_fuente_mac(9, QFont.Weight.Normal, 99.0))
            l_meta.setStyleSheet(
                "color:%s;border:none;background:transparent;" % self._tema["texto_sec"]
            )

            rl.addWidget(l_num)
            rl.addWidget(l_tit, 1)
            rl.addWidget(l_meta)
            self._lista_layout.addWidget(row)
            self._items.append((f"{titulo} {motor} {fecha} {buscar}".lower(), row))

    def _estilo_fila(self, borde_inferior: str) -> str:
        paleta = self._tema
        return (
            "QPushButton{background:transparent;border:none;%s"
            "border-radius:6px;text-align:left;padding:2px;color:%s}"
            "QPushButton:hover{background:%s}"
            % (borde_inferior, paleta["texto"], paleta["bg_sub"])
        )

    def aplicar_tema(self, paleta: dict) -> None:
        self._tema = dict(paleta)
        self.setStyleSheet(
            "QFrame{background:%s;border:1px solid %s;border-radius:14px}"
            % (paleta["bg_card"], paleta["borde"])
        )
        self._titulo.setStyleSheet(
            "color:%s;border:none;background:transparent;" % paleta["acento_texto"]
        )
        self._btn_new.setStyleSheet(
            "QPushButton{background:%s;color:%s;border:1px solid %s;"
            "border-radius:8px;padding:4px 10px}"
            "QPushButton:hover{border-color:%s}"
            % (
                paleta["bg_sub"],
                paleta["texto"],
                paleta["borde"],
                paleta["acento"],
            )
        )
        self._search.setStyleSheet(
            "QLineEdit{background:%s;color:%s;border:1px solid %s;"
            "border-radius:8px;padding:6px 10px}"
            "QLineEdit:focus{border-color:%s}"
            % (
                paleta["bg_app"],
                paleta["texto"],
                paleta["borde"],
                paleta["acento"],
            )
        )
        self.recargar()
        self._filtrar(self._search.text())

    def _filtrar(self, q: str) -> None:
        term = q.strip().lower()
        for meta, row in self._items:
            row.setVisible(not term or term in meta)


class DropZoneEditorialHUD(QFrame):
    """Zona de arrastre de archivos con píldora hairline de adjunto."""

    archivo_adjuntado = Signal(str)
    adjunto_limpiado = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tema = dict(MODOS_BASE["oscuro"])
        self.setAcceptDrops(True)
        self._arrastrando = False
        self._ruta_actual = ""
        self.setFixedHeight(64)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 8, 14, 8)
        lay.setSpacing(4)

        self._lbl = QLabel("Arrastra aquí un PDF, XLSX o archivo de código para adjuntarlo")
        self._lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lbl.setFont(crear_fuente_mac(9, QFont.Weight.Medium, 99.0))
        self._lbl.setStyleSheet("color:#94A3B8;background:transparent;border:none;")
        lay.addWidget(self._lbl)

        self._pill = QWidget()
        self._pill.setVisible(False)
        pl = QHBoxLayout(self._pill)
        pl.setContentsMargins(8, 2, 8, 2)
        self._lbl_file = QLabel("")
        self._lbl_file.setFont(crear_fuente_mac(9, QFont.Weight.DemiBold, 99.0))
        self._lbl_file.setStyleSheet("color:#38BDF8;background:transparent;border:none;")
        btn_x = QPushButton("Quitar")
        btn_x.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_x.setFont(crear_fuente_mac(8, QFont.Weight.Bold, 102.0))
        btn_x.setStyleSheet(
            "QPushButton{background:#162033;color:#CBD5E1;border:1px solid #26344E;border-radius:6px;padding:2px 8px}"
            "QPushButton:hover{border-color:#F43F5E;color:#FECDD3}"
        )
        btn_x.clicked.connect(self.limpiar_adjunto)
        self._btn_quitar = btn_x
        pl.addWidget(self._lbl_file)
        pl.addStretch()
        pl.addWidget(btn_x)
        lay.addWidget(self._pill)

    def aplicar_tema(self, paleta: dict) -> None:
        self._tema = dict(paleta)
        self._lbl.setStyleSheet(
            "color:%s;background:transparent;border:none;"
            % (paleta["acento"] if self._arrastrando else paleta["texto_sec"])
        )
        self._lbl_file.setStyleSheet(
            "color:%s;background:transparent;border:none;" % paleta["acento_texto"]
        )
        self._btn_quitar.setStyleSheet(
            "QPushButton{background:%s;color:%s;border:1px solid %s;"
            "border-radius:6px;padding:2px 8px}"
            "QPushButton:hover{border-color:#F43F5E;color:#BE123C}"
            % (paleta["bg_sub"], paleta["texto"], paleta["borde"])
        )
        self.update()

    @property
    def ruta_adjunta(self) -> str:
        return self._ruta_actual

    def adjuntar_archivo(self, ruta: str) -> None:
        if not ruta:
            return
        self._ruta_actual = ruta
        nombre = os.path.basename(ruta)
        self._lbl.setVisible(False)
        self._lbl_file.setText(f"ADJUNTO · {nombre}")
        self._pill.setVisible(True)
        self.archivo_adjuntado.emit(ruta)
        self.update()

    def limpiar_adjunto(self) -> None:
        self._ruta_actual = ""
        self._pill.setVisible(False)
        self._lbl.setText("Arrastra aquí un PDF, XLSX o archivo de código para adjuntarlo")
        self._lbl.setStyleSheet(
            "color:%s;background:transparent;border:none;"
            % self._tema["texto_sec"]
        )
        self._lbl.setVisible(True)
        self.adjunto_limpiado.emit()
        self.update()

    def dragEnterEvent(self, e) -> None:
        if e.mimeData().hasUrls():
            self._arrastrando = True
            self._lbl.setText("SUELTA EL ARCHIVO PARA ADJUNTARLO AL HUD")
            self._lbl.setStyleSheet(
                "color:%s;background:transparent;border:none;"
                % self._tema["acento_texto"]
            )
            self.update()
            e.acceptProposedAction()

    def dragLeaveEvent(self, _e) -> None:
        self._arrastrando = False
        if not self._ruta_actual:
            self._lbl.setText("Arrastra aquí un PDF, XLSX o archivo de código para adjuntarlo")
            self._lbl.setStyleSheet(
                "color:%s;background:transparent;border:none;" % self._tema["texto_sec"]
            )
        self.update()

    def dropEvent(self, e) -> None:
        self._arrastrando = False
        urls = e.mimeData().urls()
        if urls:
            self.adjuntar_archivo(urls[0].toLocalFile())
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            r = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
            activo = self._arrastrando or bool(self._ruta_actual)
            pen = QPen(
                QColor(self._tema["acento"] if activo else self._tema["borde"]), 1.2
            )
            if not self._ruta_actual:
                pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.setBrush(
                QBrush(QColor(self._tema["bg_sub"] if activo else self._tema["bg_card"]))
            )
            p.drawRoundedRect(r, 12.0, 12.0)
        finally:
            p.end()
