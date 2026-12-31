"""Diálogos de la aplicación.

Se usan con cuentagotas: casi todo el trabajo se hace en la ventana principal. Un
diálogo aparece solo cuando hay que concentrarse en una tarea puntual (ajustar el
fondo de una firma, revisar los errores de un lote, cambiar preferencias).
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMessageBox,
                               QPlainTextEdit, QPushButton, QScrollArea, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from .i18n import tr
from .. import VERSION
from ..core.batch import BatchReport
from ..core.errors import ImageLoadError
from ..core.images import (load_image, remove_white_background)
from ..core.models import WhiteRemoval
from ..core.units import Unit
from ..services import paths as app_paths
from ..services import reveal
from ..services.history import BatchHistory
from ..services.log import ActivityLog
from ..services.settings_store import SettingsStore, Theme
from ..services.updater import RELEASES_URL
from .signature_dialog import SignatureSourcesDialog
from . import theme
from .theme import Radius, Space, mono_font
from .widgets import Card, FieldLabel, Hint, LabeledButton, SectionTitle, SliderField


def checkerboard(size: QSize, cell: int = 8) -> QPixmap:
    """Fondo de cuadros para que se vea donde la imagen es transparente."""
    p = theme.active_palette()
    pixmap = QPixmap(size)
    light = QColor(p.surface_alt)
    dark = QColor(p.border)
    pixmap.fill(light)
    painter = QPainter(pixmap)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(dark)
    for y in range(0, size.height(), cell):
        for x in range(0, size.width(), cell):
            if (x // cell + y // cell) % 2:
                painter.drawRect(x, y, cell, cell)
    painter.end()
    return pixmap


class _ImagePreview(QLabel):
    """Muestra una imagen sobre el fondo de cuadros."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(212, 132)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setToolTip(title)
        p = theme.active_palette()
        self.setStyleSheet(f"border: 1px solid {p.border};"
                           f"border-radius: {Radius.SM}px;")
        self._empty()

    def _empty(self) -> None:
        self.setPixmap(checkerboard(self.size()))

    def show_image(self, image: QImage) -> None:
        background = checkerboard(self.size())
        scaled = image.scaled(self.size() * 0.92,
                              Qt.AspectRatioMode.KeepAspectRatio,
                              Qt.TransformationMode.SmoothTransformation)
        painter = QPainter(background)
        x = (background.width() - scaled.width()) // 2
        y = (background.height() - scaled.height()) // 2
        painter.drawImage(x, y, scaled)
        painter.end()
        self.setPixmap(background)


class WhiteRemovalDialog(QDialog):
    """Ajuste no destructivo del fondo blanco de un sello.

    Se ve el antes y el después a la vez, porque el valor correcto de tolerancia
    depende del escaneo y no hay forma de acertarlo sin mirar.
    """

    def __init__(self, image_path: Path, settings: WhiteRemoval,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Eliminar el fondo blanco"))
        self.setModal(True)
        self._path = Path(image_path)
        self._settings = settings.copy()
        self._source: QImage | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(Space.LG, Space.LG, Space.LG, Space.LG)
        layout.setSpacing(Space.MD)

        layout.addWidget(Hint(
            tr("El archivo original no se modifica: el ajuste se aplica al estampar y se puede desactivar en cualquier momento.")))

        previews = QHBoxLayout()
        previews.setSpacing(Space.MD)
        before_column = QVBoxLayout()
        before_column.setSpacing(4)
        before_column.addWidget(FieldLabel("Original"))
        self._before = _ImagePreview("Original", self)
        before_column.addWidget(self._before)
        after_column = QVBoxLayout()
        after_column.setSpacing(4)
        after_column.addWidget(FieldLabel(tr("Resultado")))
        self._after = _ImagePreview(tr("Resultado"), self)
        after_column.addWidget(self._after)
        previews.addLayout(before_column)
        previews.addLayout(after_column)
        previews.addStretch(1)
        layout.addLayout(previews)

        self._enabled_toggle = QPushButton(tr("Eliminar el fondo blanco"), self)
        self._enabled_toggle.setCheckable(True)
        self._enabled_toggle.setChecked(self._settings.enabled)
        self._enabled_toggle.setObjectName("Chip")
        self._enabled_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self._enabled_toggle.toggled.connect(self._on_toggled)
        layout.addWidget(self._enabled_toggle)

        self._tolerance = SliderField(
            tr("Tolerancia"), 0, 120, self._settings.tolerance, self,
            tooltip=tr("Cuánto se aleja del blanco puro un píxel que aún se considera fondo"))
        self._tolerance.changed.connect(lambda _: self._refresh_after())
        layout.addWidget(self._tolerance)

        self._softness = SliderField(
            tr("Suavizado del borde"), 0, 60, self._settings.softness, self,
            tooltip=tr("Una transición suave evita el borde recortado y dentado"))
        self._softness.changed.connect(lambda _: self._refresh_after())
        layout.addWidget(self._softness)

        self._warning = Hint("")
        self._warning.setObjectName("Warning")
        self._warning.setVisible(False)
        layout.addWidget(self._warning)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr("Aplicar"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Cancelar"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._load()
        self._on_toggled(self._settings.enabled)

    # ------------------------------------------------------------------
    def _load(self) -> None:
        try:
            image = load_image(self._path)
        except ImageLoadError as exc:
            self._warning.setText(exc.user_message)
            self._warning.setVisible(True)
            return
        # Para la previsualización basta una versión pequeña, y así el
        # deslizador responde al instante incluso con un escaneo grande.
        preview = image.copy()
        preview.thumbnail((420, 300))
        self._preview_source = preview
        self._source = self._to_qimage(preview)
        if self._source is not None:
            self._before.show_image(self._source)
        self._refresh_after()

    @staticmethod
    def _to_qimage(pil_image) -> QImage | None:
        data = pil_image.convert("RGBA").tobytes("raw", "RGBA")
        image = QImage(data, pil_image.width, pil_image.height,
                       pil_image.width * 4, QImage.Format.Format_RGBA8888)
        return image.copy()

    def _on_toggled(self, enabled: bool) -> None:
        self._tolerance.setEnabled(enabled)
        self._softness.setEnabled(enabled)
        self._refresh_after()

    def _refresh_after(self) -> None:
        if self._source is None:
            return
        settings = self.result_settings()
        if not settings.enabled:
            self._after.show_image(self._source)
            self._warning.setVisible(False)
            return
        processed = remove_white_background(self._preview_source, settings)
        image = self._to_qimage(processed)
        if image is not None:
            self._after.show_image(image)

        # Aviso cuando la tolerancia es tan alta que se come el propio trazo.
        alpha = processed.getchannel("A")
        opaque = sum(alpha.histogram()[33:])
        total = max(processed.width * processed.height, 1)
        if opaque / total < 0.02:
            self._warning.setText(
                tr("Con esta tolerancia casi no queda nada visible. Prueba con un valor más bajo."))
            self._warning.setVisible(True)
        else:
            self._warning.setVisible(False)

    def result_settings(self) -> WhiteRemoval:
        return WhiteRemoval(enabled=self._enabled_toggle.isChecked(),
                            tolerance=self._tolerance.value(),
                            softness=self._softness.value())


class LogDialog(QDialog):
    """Ver, exportar y vaciar el registro de actividad."""

    def __init__(self, log: ActivityLog, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Registro de actividad"))
        self.setModal(False)
        self.resize(760, 520)
        self._log = log

        layout = QVBoxLayout(self)
        layout.setContentsMargins(Space.LG, Space.LG, Space.LG, Space.LG)
        layout.setSpacing(Space.SM)

        self._path_label = Hint(str(log.path))
        self._path_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._path_label)

        self._view = QPlainTextEdit(self)
        self._view.setReadOnly(True)
        self._view.setFont(mono_font())
        self._view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        layout.addWidget(self._view, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(Space.SM)
        refresh = LabeledButton("refresh", tr("Actualizar"), self)
        refresh.clicked.connect(self.reload)
        export = LabeledButton("save", tr("Exportar…"), self)
        export.clicked.connect(self._export)
        clear = LabeledButton("trash", tr("Vaciar"), self, danger=True)
        clear.clicked.connect(self._clear)
        close = LabeledButton("close", tr("Cerrar"), self)
        close.clicked.connect(self.accept)
        buttons.addWidget(refresh)
        buttons.addWidget(export)
        buttons.addWidget(clear)
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout.addLayout(buttons)

        self.reload()

    def reload(self) -> None:
        self._view.setPlainText(self._log.read())
        self._view.verticalScrollBar().setValue(
            self._view.verticalScrollBar().maximum())

    def _export(self) -> None:
        target, _ = QFileDialog.getSaveFileName(
            self, tr("Exportar el registro"),
            str(Path.home() / "registro-firma-masiva.txt"),
            tr("Archivo de texto (*.txt)"))
        if not target:
            return
        if self._log.export(Path(target)):
            QMessageBox.information(self, tr("Registro exportado"),
                                    tr("Guardado en:\n{0}", target))
        else:
            QMessageBox.warning(self, tr("Registro"),
                                tr("No se ha podido escribir el archivo."))

    def _clear(self) -> None:
        answer = QMessageBox.question(
            self, tr("Vaciar el registro"),
            tr("Se borrará todo el historial de actividad registrado."),
            QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            self._log.clear()
            self.reload()


class ErrorsDialog(QDialog):
    """Detalle de los documentos con error o con avisos."""

    open_requested = Signal(object)

    def __init__(self, report: BatchReport, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Documentos con incidencias"))
        self.resize(780, 440)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(Space.LG, Space.LG, Space.LG, Space.LG)
        layout.setSpacing(Space.SM)

        rows = [(r, tr("Error")) for r in report.failed]
        rows += [(r, tr("Omitido")) for r in report.skipped]
        rows += [(r, tr("Aviso")) for r in report.with_warnings
                 if r not in report.failed and r not in report.skipped]

        layout.addWidget(Hint(
            tr("{0} de {1} documentos necesitan atención. El resto se ha generado correctamente.", len(rows), report.total)))

        self._table = QTableWidget(len(rows), 3, self)
        self._table.setHorizontalHeaderLabels([tr("Documento"), tr("Tipo"), tr("Detalle")])
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setWordWrap(False)
        for row, (result, kind) in enumerate(rows):
            detail = result.message or ""
            if result.warnings:
                detail = (detail + "  " if detail else "") + " ".join(result.warnings)
            self._table.setItem(row, 0, QTableWidgetItem(result.source.name))
            self._table.setItem(row, 1, QTableWidgetItem(kind))
            item = QTableWidgetItem(detail.strip())
            item.setToolTip(f"{result.source}\n{detail.strip()}")
            self._table.setItem(row, 2, item)
        self._table.resizeColumnsToContents()
        self._table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self._table, 1)

        buttons = QHBoxLayout()
        copy = LabeledButton("copy", tr("Copiar el detalle"), self)
        copy.clicked.connect(lambda: self._copy(rows))
        close = LabeledButton("close", tr("Cerrar"), self)
        close.clicked.connect(self.accept)
        buttons.addWidget(copy)
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout.addLayout(buttons)

    def _copy(self, rows) -> None:
        from PySide6.QtGui import QGuiApplication
        lines = []
        for result, kind in rows:
            detail = result.message or ""
            if result.warnings:
                detail = (detail + " " if detail else "") + " ".join(result.warnings)
            lines.append(f"{kind}\t{result.source}\t{detail.strip()}")
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText("\n".join(lines))


class HistoryDialog(QDialog):
    """Lotes recientes. Solo información del proceso, nunca copias de los PDFs."""

    def __init__(self, history: BatchHistory, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Lotes recientes"))
        self.resize(560, 420)
        self._history = history

        layout = QVBoxLayout(self)
        layout.setContentsMargins(Space.LG, Space.LG, Space.LG, Space.LG)
        layout.setSpacing(Space.SM)
        layout.addWidget(Hint(
            tr("Se guarda solo el resumen del proceso y la carpeta de destino. Los documentos no se copian dentro de la aplicación.")))

        self._list = QListWidget(self)
        self._list.itemDoubleClicked.connect(self._open_selected)
        layout.addWidget(self._list, 1)

        buttons = QHBoxLayout()
        open_button = LabeledButton("folder", tr("Abrir la carpeta"), self)
        open_button.clicked.connect(self._open_selected)
        clear = LabeledButton("trash", tr("Vaciar el historial"), self, danger=True)
        clear.clicked.connect(self._clear)
        close = LabeledButton("close", tr("Cerrar"), self)
        close.clicked.connect(self.accept)
        buttons.addWidget(open_button)
        buttons.addWidget(clear)
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout.addLayout(buttons)

        self.reload()

    def reload(self) -> None:
        self._list.clear()
        entries = self._history.entries
        if not entries:
            item = QListWidgetItem(tr("Todavía no has procesado ningún lote."))
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._list.addItem(item)
            return
        for entry in entries:
            item = QListWidgetItem(f"{entry.date_label()}\n{entry.describe()}")
            item.setData(Qt.ItemDataRole.UserRole, entry.output_folder)
            if not entry.folder_exists():
                item.setToolTip(tr("La carpeta de destino ya no existe."))
            self._list.addItem(item)

    def _open_selected(self) -> None:
        item = self._list.currentItem()
        if item is None:
            return
        folder = item.data(Qt.ItemDataRole.UserRole)
        if folder and Path(folder).is_dir():
            reveal.open_folder(Path(folder))
        else:
            QMessageBox.information(self, tr("Carpeta no disponible"),
                                    tr("Esa carpeta ya no existe."))

    def _clear(self) -> None:
        answer = QMessageBox.question(
            self, tr("Vaciar el historial"), tr("Se borrará la lista de lotes recientes."),
            QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            self._history.clear()
            self.reload()


class SettingsDialog(QDialog):
    """Preferencias de la aplicación."""

    theme_changed = Signal(str)
    unit_changed = Signal(object)
    show_log_requested = Signal()
    show_history_requested = Signal()
    check_updates_requested = Signal()
    import_signatures_requested = Signal()

    def __init__(self, settings: SettingsStore, log: ActivityLog,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Configuración"))
        self.setModal(True)
        self.resize(570, min(740, self.screen().availableGeometry().height() - 64))
        self._settings = settings

        outer = QVBoxLayout(self)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)
        contents = QWidget()
        scroll.setWidget(contents)
        layout = QVBoxLayout(contents)
        layout.setContentsMargins(Space.LG, Space.LG, Space.LG, Space.LG)
        layout.setSpacing(Space.MD)

        # --- apariencia ------------------------------------------------
        appearance = Card(tr("Apariencia"))
        form = QFormLayout()
        form.setSpacing(Space.SM)
        self._theme = QComboBox(appearance)
        for value in Theme.ALL:
            self._theme.addItem(tr(Theme.LABELS[value]), value)
        index = self._theme.findData(settings.theme)
        if index >= 0:
            self._theme.setCurrentIndex(index)
        self._theme.currentIndexChanged.connect(
            lambda _: self.theme_changed.emit(self._theme.currentData()))
        form.addRow(tr("Tema"), self._theme)

        self._unit = QComboBox(appearance)
        labels = {Unit.MM: tr("Milímetros"), Unit.CM: tr("Centímetros"),
                  Unit.INCH: tr("Pulgadas"), Unit.PT: tr("Puntos PDF")}
        for unit in Unit:
            self._unit.addItem(labels[unit], unit.value)
        index = self._unit.findData(settings.unit.value)
        if index >= 0:
            self._unit.setCurrentIndex(index)
        self._unit.currentIndexChanged.connect(
            lambda _: self.unit_changed.emit(Unit(self._unit.currentData())))
        form.addRow(tr("Unidades"), self._unit)
        appearance.add_layout(form)
        layout.addWidget(appearance)

        signatures = Card(tr("Firmas y sellos"))
        signatures.add(Hint(tr(
            "Configura las aplicaciones y carpetas que se revisarán al importar firmas.")))
        row = QHBoxLayout()
        self.sources = LabeledButton("settings", tr("Configurar orígenes…"))
        self.sources.clicked.connect(self._configure_sources)
        self.import_signatures = LabeledButton("arrow-down", tr("Importar firmas…"))
        self.import_signatures.clicked.connect(self._open_import)
        row.addWidget(self.sources)
        row.addWidget(self.import_signatures)
        row.addStretch()
        signatures.add_layout(row)
        layout.addWidget(signatures)

        # --- edición ---------------------------------------------------
        editing = Card(tr("Edición"))
        self._guides = QPushButton(tr("Mostrar guías inteligentes"), editing)
        self._guides.setCheckable(True)
        self._guides.setObjectName("Chip")
        self._guides.setChecked(settings.show_guides)
        self._guides.setCursor(Qt.CursorShape.PointingHandCursor)
        self._guides.toggled.connect(lambda v: setattr(settings, "show_guides", v))
        editing.add(self._guides)

        self._snap = QPushButton(tr("Enganchar a las guías"), editing)
        self._snap.setCheckable(True)
        self._snap.setObjectName("Chip")
        self._snap.setChecked(settings.snap_to_guides)
        self._snap.setCursor(Qt.CursorShape.PointingHandCursor)
        self._snap.toggled.connect(lambda v: setattr(settings, "snap_to_guides", v))
        editing.add(self._snap)
        editing.add(Hint(tr("Mantén Alt pulsada mientras arrastras para desactivar el enganche puntualmente.")))
        layout.addWidget(editing)

        # --- calidad ---------------------------------------------------
        quality = Card(tr("Calidad del sello"))
        self._dpi = SliderField(tr("Resolución máxima de la imagen"), 150, 1200,
                                int(settings.max_stamp_dpi), quality, suffix=tr(" ppp"),
                                tooltip=tr("Por encima de 600 ppp no hay diferencia visible y los archivos crecen sin motivo"))
        self._dpi.changed.connect(
            lambda value: setattr(settings, "max_stamp_dpi", float(value)))
        quality.add(self._dpi)
        quality.add(Hint(
            tr("Las páginas del PDF nunca se convierten en imagen: el sello se añade encima como elemento gráfico, así que el texto y los vectores del documento se conservan intactos.")))
        layout.addWidget(quality)

        # --- actualizaciones -----------------------------------------
        updates = Card(tr("Actualizaciones"))
        self._auto_updates = QPushButton(
            tr("Buscar e instalar actualizaciones al iniciar"), updates)
        self._auto_updates.setCheckable(True)
        self._auto_updates.setObjectName("Chip")
        self._auto_updates.setChecked(settings.auto_updates)
        self._auto_updates.setCursor(Qt.CursorShape.PointingHandCursor)
        self._auto_updates.toggled.connect(
            lambda value: setattr(settings, "auto_updates", value))
        updates.add(self._auto_updates)

        actions = QHBoxLayout()
        actions.setSpacing(Space.XS)
        self.check_updates = LabeledButton("refresh", tr("Comprobar ahora"), updates)
        self.check_updates.clicked.connect(self._check_updates)
        actions.addWidget(self.check_updates)
        releases = LabeledButton("", "GitHub Releases", updates)
        releases.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(RELEASES_URL)))
        actions.addWidget(releases)
        actions.addStretch(1)
        updates.add_layout(actions)
        updates.add(Hint(tr("Versión instalada: {0}", VERSION)))
        layout.addWidget(updates)

        # --- datos -----------------------------------------------------
        data = Card(tr("Datos y registro"))
        log_button = LabeledButton("list", tr("Ver el registro de actividad"), data)
        log_button.clicked.connect(self.show_log_requested.emit)
        history_button = LabeledButton("clock", tr("Lotes recientes"), data)
        history_button.clicked.connect(self.show_history_requested.emit)
        folder_button = LabeledButton("folder", tr("Abrir la carpeta de datos"), data)
        folder_button.clicked.connect(
            lambda: reveal.open_folder(app_paths.config_dir()))
        data.add(log_button)
        data.add(history_button)
        data.add(folder_button)
        locations = "\n".join(f"{tr(name)}: {path}"
                              for name, path in app_paths.describe_locations().items())
        hint = Hint(locations)
        hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        data.add(hint)
        layout.addWidget(data)

        privacy = Hint(
            tr("Los PDFs siempre se procesan en local y nunca se envían. La única conexión opcional es con GitHub para comprobar actualizaciones."))
        privacy.setObjectName("Success")
        layout.addWidget(privacy)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText(tr("Cerrar"))
        buttons.rejected.connect(self.accept)
        buttons.accepted.connect(self.accept)
        outer.addWidget(buttons)

    def _configure_sources(self) -> None:
        dialog = SignatureSourcesDialog(self._settings, self)
        dialog.exec()
        dialog.deleteLater()

    def _open_import(self) -> None:
        self.accept()
        self.import_signatures_requested.emit()

    def _check_updates(self) -> None:
        self.accept()
        self.check_updates_requested.emit()


class TemplateManagerDialog(QDialog):
    """Guardar y administrar plantillas."""

    load_requested = Signal(str)
    delete_requested = Signal(str)
    save_requested = Signal(str)
    export_requested = Signal(str, object)
    import_requested = Signal(object)

    def __init__(self, names: list[str], current: str = "",
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Plantillas"))
        self.resize(460, 440)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(Space.LG, Space.LG, Space.LG, Space.LG)
        layout.setSpacing(Space.MD)

        layout.addWidget(SectionTitle(tr("Guardar la configuración actual")))
        save_row = QHBoxLayout()
        save_row.setSpacing(Space.XS)
        self._name = QLineEdit(self)
        self._name.setPlaceholderText(tr("Nombre de la plantilla"))
        self._name.setText(current)
        self._name.returnPressed.connect(self._on_save)
        save_button = LabeledButton("save", tr("Guardar"), self, primary=True)
        save_button.clicked.connect(self._on_save)
        save_row.addWidget(self._name, 1)
        save_row.addWidget(save_button)
        layout.addLayout(save_row)
        layout.addWidget(Hint(
            tr("Una plantilla guarda los elementos, su posición, las páginas y la configuración de salida.")))

        layout.addWidget(SectionTitle(tr("Plantillas guardadas")))
        self._list = QListWidget(self)
        self._list.addItems(names)
        self._list.itemDoubleClicked.connect(
            lambda item: self.load_requested.emit(item.text()))
        if current in names:
            self._list.setCurrentRow(names.index(current))
        layout.addWidget(self._list, 1)

        actions = QHBoxLayout()
        actions.setSpacing(Space.XS)
        load = LabeledButton("template", tr("Cargar"), self)
        load.clicked.connect(self._on_load)
        export = LabeledButton("external", tr("Exportar…"), self)
        export.clicked.connect(self._on_export)
        import_button = LabeledButton("plus", tr("Importar…"), self)
        import_button.clicked.connect(self._on_import)
        delete = LabeledButton("trash", tr("Eliminar"), self, danger=True)
        delete.clicked.connect(self._on_delete)
        actions.addWidget(load)
        actions.addWidget(export)
        actions.addWidget(import_button)
        actions.addStretch(1)
        actions.addWidget(delete)
        layout.addLayout(actions)

        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        close.button(QDialogButtonBox.StandardButton.Close).setText(tr("Cerrar"))
        close.rejected.connect(self.accept)
        layout.addWidget(close)

    def _selected(self) -> str | None:
        item = self._list.currentItem()
        return item.text() if item is not None else None

    def _on_save(self) -> None:
        name = self._name.text().strip()
        if name:
            self.save_requested.emit(name)

    def _on_load(self) -> None:
        name = self._selected()
        if name:
            self.load_requested.emit(name)

    def _on_delete(self) -> None:
        name = self._selected()
        if not name:
            return
        answer = QMessageBox.question(
            self, tr("Eliminar plantilla"), tr("Se eliminará la plantilla '{0}'.", name),
            QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            self.delete_requested.emit(name)

    def _on_export(self) -> None:
        name = self._selected()
        if not name:
            return
        target, _ = QFileDialog.getSaveFileName(
            self, tr("Exportar la plantilla"), str(Path.home() / f"{name}.json"),
            tr("Plantilla (*.json)"))
        if target:
            self.export_requested.emit(name, Path(target))

    def _on_import(self) -> None:
        source, _ = QFileDialog.getOpenFileName(
            self, tr("Importar una plantilla"), str(Path.home()), tr("Plantilla (*.json)"))
        if source:
            self.import_requested.emit(Path(source))

    def refresh(self, names: list[str], current: str = "") -> None:
        self._list.clear()
        self._list.addItems(names)
        if current in names:
            self._list.setCurrentRow(names.index(current))
