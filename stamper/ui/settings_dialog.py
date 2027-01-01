"""Preferencias por sección, con guardado inmediato."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QApplication, QBoxLayout, QButtonGroup, QComboBox, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from .. import APP_NAME, VERSION
from ..core.units import Unit
from ..services import paths, reveal
from ..services.log import ActivityLog
from ..services.settings_store import SettingsStore
from ..services.updater import RELEASES_URL
from . import icons, theme
from .controls import Switch
from .i18n import tr
from .settings_theme import ThemePicker
from .signature_dialog import SignatureSourcesDialog
from .theme import Space
from .window_chrome import ToolDialog
from .widgets import (Card, FileNameLabel, Hint, IconButton, LabeledButton,
                      SectionTitle, Separator, SliderField, row)


class _Actions(QWidget):
    """Permite apilar las acciones cuando una traducción no cabe en una fila."""

    def __init__(self, *buttons: QPushButton, center: bool = False) -> None:
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        self._buttons = buttons
        self._layout = row(*buttons, spacing=Space.MD)
        self.setLayout(self._layout)
        if center:
            self._layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)

    def resizeEvent(self, event) -> None:  # noqa: N802
        required = sum(b.sizeHint().width() for b in self._buttons) + self._layout.spacing()
        self._layout.setDirection(QBoxLayout.Direction.TopToBottom if self.width() < required
                                  else QBoxLayout.Direction.LeftToRight)
        super().resizeEvent(event)


class _Sidebar(QFrame):
    def __init__(self, dialog: ToolDialog) -> None:
        super().__init__(dialog)
        self.setObjectName("SettingsSidebar")
        self.group = QButtonGroup(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(Space.LG, dialog.top_margin + 10, Space.LG, Space.XXL)
        layout.setSpacing(5)
        logo = QLabel()
        image = QPixmap.fromImage(icons.app_icon_image(80))
        image.setDevicePixelRatio(2)
        logo.setPixmap(image)
        brand = QHBoxLayout()
        brand.setContentsMargins(6, 0, 6, 0)
        brand.setSpacing(10)
        brand.addWidget(logo)
        labels = QVBoxLayout()
        labels.setSpacing(2)
        name = QLabel(APP_NAME)
        name.setObjectName("Title")
        labels.addWidget(name)
        labels.addWidget(Hint(f"v{VERSION}"))
        brand.addLayout(labels, 1)
        layout.addLayout(brand)
        layout.addSpacing(Space.XL)
        title = Hint(dialog.accessibleName())
        title.setStyleSheet("padding: 0 10px 4px; font-size: 13px; font-weight: 600;")
        layout.addWidget(title)
        self.items = QVBoxLayout()
        self.items.setSpacing(Space.XS)
        layout.addLayout(self.items)
        layout.addStretch()
        self.refresh_icon()

    def add(self, index: int, title: str, symbol: str) -> None:
        button = QPushButton(title)
        button.setCheckable(True)
        button.setMinimumHeight(42)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setIconSize(QSize(26, 18))
        self.group.addButton(button, index)
        self.items.addWidget(button)
        button.setProperty("symbol", symbol)
        button.toggled.connect(lambda: self._icon(button))
        button.setChecked(index == 0)
        self._icon(button)

    def _icon(self, button: QPushButton) -> None:
        p = theme.active_palette()
        colour = p.accent_text if button.isChecked() else p.text_muted
        button.setIcon(icons.icon(button.property("symbol"), colour, 18, self.devicePixelRatioF(),
                                  1.8, spacing=8, rtl=self.isRightToLeft()))

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        align = "right" if self.isRightToLeft() else "left"
        self.setStyleSheet(f"""
            QFrame#SettingsSidebar {{
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                            stop:0 {p.accent_soft}, stop:1 {p.surface_alt});
            }}
            QFrame#SettingsSidebar QPushButton {{
                text-align: {align}; color: {p.text}; font-size: 13px; font-weight: 500;
                border-radius: 10px; padding: 8px 11px;
                background: transparent; border: 1px solid transparent;
            }}
            QFrame#SettingsSidebar QPushButton:hover {{ background: {p.surface}; }}
            QFrame#SettingsSidebar QPushButton:checked {{
                background: {p.accent}; color: {p.accent_text}; font-weight: 600;
            }}
            QFrame#SettingsSidebar QPushButton:focus {{ border-color: {p.handle}; }}
        """)
        for button in self.group.buttons():
            self._icon(button)


class SettingsDialog(ToolDialog):
    """Los ajustes se aplican al cambiar. Cerrar solo devuelve al editor."""

    theme_changed = Signal(str)
    unit_changed = Signal(object)
    show_log_requested = Signal()
    show_history_requested = Signal()
    check_updates_requested = Signal()
    import_signatures_requested = Signal()

    def __init__(self, settings: SettingsStore, log: ActivityLog,
                 parent: QWidget | None = None) -> None:
        super().__init__(tr("Configuración"), parent)
        self.setModal(True)
        self._settings = settings
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.sidebar = _Sidebar(self)
        layout.addWidget(self.sidebar)
        detail = QVBoxLayout()
        detail.setContentsMargins(Space.XXL, self.top_margin + 10, Space.XXL, Space.XL)
        detail.setSpacing(Space.XL)
        layout.addLayout(detail, 1)
        self.heading = QLabel()
        self.heading.setWordWrap(True)
        self.heading.setObjectName("HeroTitle")
        self.heading.setStyleSheet("font-size: 26px; font-weight: 700;")
        detail.addWidget(self.heading)
        self.tabs = QStackedWidget()
        self.sidebar.group.idClicked.connect(self.tabs.setCurrentIndex)
        detail.addWidget(self.tabs, 1)
        self._editing()
        self._signatures()
        self._updates()
        self._data()
        self.tabs.currentChanged.connect(self._select)
        self._select(0)

        close = LabeledButton("", tr("Cerrar"))
        close.setMinimumWidth(102)
        close.clicked.connect(self.accept)
        close.setDefault(True)
        detail.addWidget(close, 0, Qt.AlignmentFlag.AlignTrailing)
        available = self.screen().availableGeometry()
        width = max(234, max(b.sizeHint().width() for b in self.sidebar.group.buttons()) + 36)
        self.sidebar.setFixedWidth(width)
        self.resize(min(width + 604, available.width() - 32), min(556, available.height() - 54))

    def _select(self, index: int) -> None:
        button = self.sidebar.group.button(index)
        button.setChecked(True)
        self.heading.setText(button.text())

    def _section(self, title: str, symbol: str, *items: QWidget) -> None:
        """Solo se desplaza el contenido, sin perder la navegación ni Cerrar."""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(Space.LG)
        for item in items:
            layout.addWidget(item)
        layout.addStretch()
        scroll.setWidget(page)
        self.sidebar.add(self.tabs.addWidget(scroll), title, symbol)

    def _toggle(self, title: str, key: str) -> Switch:
        check = Switch()
        check.setAccessibleName(title)
        check.setChecked(getattr(self._settings, key))
        check.toggled.connect(lambda value: setattr(self._settings, key, value))
        return check

    @staticmethod
    def _setting(control: QWidget, description: str = "") -> QHBoxLayout:
        labels = QVBoxLayout()
        labels.setSpacing(Space.XS)
        title = QLabel(control.accessibleName())
        title.setBuddy(control)
        title.setStyleSheet("font-size: 13px; font-weight: 500;")
        title.setWordWrap(True)
        labels.addWidget(title)
        if description:
            labels.addWidget(Hint(description))
        line = QHBoxLayout()
        line.setSpacing(Space.XL)
        line.addLayout(labels, 1)
        line.addWidget(control)
        return line

    def _editing(self) -> None:
        self._theme = ThemePicker(self._settings.theme)
        self._theme.changed.connect(self.theme_changed)
        self._unit = QComboBox()
        labels = {Unit.MM: tr("Milímetros"), Unit.CM: tr("Centímetros"),
                  Unit.INCH: tr("Pulgadas"), Unit.PT: tr("Puntos PDF")}
        for unit in Unit:
            self._unit.addItem(labels[unit], unit.value)
        self._unit.setCurrentIndex(self._unit.findData(self._settings.unit.value))
        self._unit.currentIndexChanged.connect(
            lambda: self.unit_changed.emit(Unit(self._unit.currentData())))
        self._unit.setAccessibleName(tr("Unidades"))
        self._unit.setMinimumWidth(154)

        editing = Card(padding=Space.LG, spacing=Space.MD)
        editing.add_layout(self._setting(self._unit))
        editing.add(Separator())
        self._guides = self._toggle(tr("Mostrar guías inteligentes"), "show_guides")
        self._snap = self._toggle(tr("Enganchar a las guías"), "snap_to_guides")
        editing.add_layout(self._setting(self._guides))
        editing.add(Separator())
        editing.add_layout(self._setting(self._snap, tr(
            "Mantén Alt pulsada mientras arrastras para desactivar el enganche puntualmente.")))
        self._section(tr("Edición"), "pencil", SectionTitle(tr("Apariencia")), self._theme, editing)

    def _signatures(self) -> None:
        sources = Card(tr("Orígenes de firmas"), padding=Space.XL, spacing=Space.MD)
        sources.add(Hint(tr(
            "Configura las aplicaciones y carpetas que se revisarán al importar firmas.")))
        self.sources = LabeledButton("settings", tr("Configurar orígenes…"))
        self.sources.clicked.connect(self._configure_sources)
        self.import_signatures = LabeledButton("arrow-down", tr("Importar firmas…"), primary=True)
        self.import_signatures.clicked.connect(
            lambda: self._leave_for(self.import_signatures_requested))
        sources.add(_Actions(self.sources, self.import_signatures))

        quality = Card(tr("Calidad del sello"), padding=Space.XL, spacing=Space.LG)
        self._dpi = SliderField(
            tr("Resolución máxima de la imagen"), 150, 1200, int(self._settings.max_stamp_dpi),
            quality, suffix=tr(" ppp"),
            tooltip=tr("Por encima de 600 ppp no hay diferencia visible "
                       "y los archivos crecen sin motivo"))
        self._dpi.slider.setAccessibleName(tr("Resolución máxima de la imagen"))
        self._dpi.changed.connect(
            lambda value: setattr(self._settings, "max_stamp_dpi", float(value)))
        quality.add(self._dpi)
        quality.add(Hint(tr("Las páginas del PDF nunca se convierten en imagen: el sello se añade "
                            "encima como elemento gráfico, así que el texto y los vectores del "
                            "documento se conservan intactos.")))
        self._section(tr("Firmas y sellos"), "signature", sources, quality)

    def _updates(self) -> None:
        version = Card(padding=Space.XL, spacing=Space.MD)
        logo = QLabel()
        pixmap = QPixmap.fromImage(icons.app_icon_image(144))
        pixmap.setDevicePixelRatio(2)
        logo.setPixmap(pixmap)
        logo.setFixedHeight(72)
        name = QLabel(APP_NAME)
        name.setObjectName("Title")
        for label in (logo, name, Hint(tr("Versión instalada: {0}", VERSION))):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            version.add(label)
        self.check_updates = LabeledButton("refresh", tr("Comprobar ahora"), primary=True)
        self.check_updates.clicked.connect(self._check_updates)
        releases = LabeledButton("external", "GitHub Releases")
        releases.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(RELEASES_URL)))
        version.add(_Actions(self.check_updates, releases, center=True))
        self.update_status = Hint()
        self.update_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.update_status.setTextFormat(Qt.TextFormat.PlainText)
        self.update_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.update_status.setStyleSheet("font-size: 12px; font-weight: 500;")
        self.update_status.hide()
        version.add(self.update_status)

        automatic = Card(padding=Space.LG)
        self._auto_updates = self._toggle(
            tr("Buscar e instalar actualizaciones al iniciar"), "auto_updates")
        automatic.add_layout(self._setting(self._auto_updates))
        self._section(tr("Actualizaciones"), "refresh", version, automatic)

    def set_update_status(self, text: str, kind: str, busy: bool) -> None:
        """Mantener el resultado visible en su pestaña sin interrumpir otros ajustes."""
        self.check_updates.setEnabled(not busy)
        role = {"success": "Success", "warning": "Warning", "danger": "Danger",
                "info": "Step"}.get(kind, "Hint")
        self.update_status.setObjectName(role)
        self.update_status.style().unpolish(self.update_status)
        self.update_status.style().polish(self.update_status)
        self.update_status.setText(text)
        self.update_status.setVisible(bool(text))

    def _data(self) -> None:
        self.log_button = LabeledButton("list", tr("Ver el registro de actividad"))
        self.log_button.clicked.connect(lambda: self._leave_for(self.show_log_requested))
        self.history_button = LabeledButton("clock", tr("Lotes recientes"))
        self.history_button.clicked.connect(lambda: self._leave_for(self.show_history_requested))
        activity = _Actions(self.log_button, self.history_button)

        locations = Card(padding=Space.XL, spacing=Space.LG)
        grid = QGridLayout()
        grid.setHorizontalSpacing(Space.LG)
        grid.setVerticalSpacing(Space.SM)
        grid.setColumnStretch(1, 1)
        for index, (name, path) in enumerate(paths.describe_locations().items()):
            label = QLabel(tr(name))
            label.setStyleSheet("font-size: 13px; font-weight: 500;")
            field = FileNameLabel()
            field.setStyleSheet("")
            field.setObjectName("Hint")
            field.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            field.set_name(str(path))
            copy = IconButton("copy", f"{tr('Copiar')} · {label.text()}", size=15, button_size=28)
            copy.clicked.connect(
                lambda _, source=path, button=copy: self._copy_path(str(source), button))
            grid.addWidget(label, index, 0)
            grid.addWidget(field, index, 1)
            grid.addWidget(copy, index, 2)
        locations.add_layout(grid)
        locations.add(Separator())
        folder_button = LabeledButton("folder", tr("Abrir la carpeta de datos"))
        folder_button.clicked.connect(lambda: reveal.open_folder(paths.config_dir()))
        locations.body.addWidget(folder_button, 0, Qt.AlignmentFlag.AlignTrailing)
        self._section(tr("Datos y registro"), "folder", activity, locations)

    @staticmethod
    def _copy_path(path: str, button: IconButton) -> None:
        QApplication.clipboard().setText(path)
        button.set_icon_name("check")
        QTimer.singleShot(1200, button, lambda: button.set_icon_name("copy"))

    def _configure_sources(self) -> None:
        dialog = SignatureSourcesDialog(self._settings, self)
        dialog.exec()
        dialog.deleteLater()

    def _leave_for(self, request) -> None:
        # El diálogo modal debe soltar el foco antes de abrir otra herramienta.
        self.accept()
        request.emit()

    def _check_updates(self) -> None:
        self.check_updates_requested.emit()
