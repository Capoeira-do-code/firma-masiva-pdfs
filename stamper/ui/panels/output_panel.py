"""Destino de exportación y ejemplo del nombre para el documento seleccionado."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QMenu, QSizePolicy, QVBoxLayout, QWidget)

from ...core.models import DEFAULT_FILENAME_TEMPLATE, ConflictPolicy, OutputConfig, OutputMode
from ...core.naming import OutputNamer
from ...core.variables import VariableContext, unknown_variables
from .. import icons, theme
from ..documents_model import DocumentsModel
from ..i18n import tr
from ..theme import Space
from ..widgets import (Card, FieldLabel, FileNameLabel, Hint, IconButton, LabeledButton,
                       labelled, pair, row)


class _FolderField(QLineEdit):
    """El campo completo abre el selector. Se puede seleccionar y copiar la ruta."""

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and not self.hasSelectedText():
            self.returnPressed.emit()


class _ExampleName(QLabel):
    """Conservar el nombre completo al copiar, aunque el dibujo omita el centro."""

    def paintEvent(self, event) -> None:  # noqa: N802
        visible = self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideMiddle, self.width())
        if visible == self.text() or self.hasSelectedText():
            super().paintEvent(event)
        else:
            with QPainter(self) as painter:
                painter.setPen(theme.qcolor(theme.active_palette().text))
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignLeading |
                                 Qt.AlignmentFlag.AlignVCenter, visible)


class OutputPanel(Card):
    """La vista previa se calcula sin consultar el disco ni reservar nombres."""

    config_edited = Signal(object)
    folder_requested = Signal()
    open_folder_requested = Signal()

    def __init__(self, parent: QWidget | None = None, *,
                 documents: DocumentsModel | None = None) -> None:
        super().__init__(tr("Opciones de exportación"), parent, padding=Space.MD)
        self.layout().setContentsMargins(14, 9, 14, 10)
        self._documents = documents
        self._config = OutputConfig()
        self._sample: Path | None = None
        self._loading = False

        self.title_label.setWordWrap(True)
        self.header.takeAt(1)  # La ruta ocupa el espacio libre de la cabecera.
        self._summary = FileNameLabel()
        self._summary.setStyleSheet("")
        self._summary.setObjectName("Hint")
        self._summary.setAlignment(Qt.AlignmentFlag.AlignTrailing | Qt.AlignmentFlag.AlignVCenter)
        self._summary.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.header.addWidget(self._summary, 1)
        self._build_example()

        self._mode = QComboBox()
        self._mode.addItem(tr("Carpeta elegida"), OutputMode.CUSTOM_FOLDER.value)
        self._mode.addItem(tr("Junto al original"), OutputMode.SAME_FOLDER.value)
        self._mode.setCurrentIndex(-1)
        self._mode.setAccessibleName(tr("Carpeta"))
        self._mode.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._mode.currentIndexChanged.connect(self._emit)
        self._subfolder = QLineEdit()
        self._subfolder.setPlaceholderText(tr("Sin subcarpeta"))
        self._subfolder.setAccessibleName(tr("Subcarpeta"))
        self._subfolder.setToolTip(
            tr("Subcarpeta opcional dentro del destino, por ejemplo: Firmados"))
        self._subfolder.textChanged.connect(self._emit)
        self.add(pair(labelled(tr("Carpeta"), self._mode), labelled(tr("Subcarpeta"), self._subfolder)))

        self._folder = _FolderField()
        self._folder.setPlaceholderText(tr("Elige una carpeta de destino…"))
        self._folder.setAccessibleName(tr("Elegir la carpeta de destino"))
        self._folder.setReadOnly(True)
        self._folder.setCursor(Qt.CursorShape.PointingHandCursor)
        self._folder.returnPressed.connect(self.folder_requested.emit)
        self._browse = self._folder.addAction(
            icons.icon("folder", theme.active_palette().text_muted), QLineEdit.ActionPosition.LeadingPosition)
        self._browse.setToolTip(self._folder.accessibleName())
        self._browse.triggered.connect(self.folder_requested.emit)
        self.add(self._folder)

        self._template = QLineEdit()
        self._template.setPlaceholderText(DEFAULT_FILENAME_TEMPLATE)
        self._template.setAccessibleName(tr("Nombre del archivo"))
        self._template.setToolTip(tr("Plantilla del nombre. Variables disponibles: {0}…",
                                     "{filename}, {date}, {index}"))
        self._template.textChanged.connect(self._emit)
        self._insert = LabeledButton("plus", tr("Insertar"), icon_size=13)
        self._insert.setObjectName("InsertVariable")
        self._insert.setMinimumHeight(31)
        self._insert.setMenu(QMenu(self._insert))
        self._insert.menu().aboutToShow.connect(self._variables)
        name = QVBoxLayout()
        name.setSpacing(3)
        name.addWidget(FieldLabel(self._template.accessibleName()))
        fields = row(self._template, self._insert)
        fields.setStretch(0, 1)
        name.addLayout(fields)
        self.add_layout(name)

        self._conflict = QComboBox()
        for policy in ConflictPolicy:
            self._conflict.addItem(tr(policy.label), policy.value)
        self._conflict.setAccessibleName(tr("Si el archivo ya existe"))
        self._conflict.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._conflict.currentIndexChanged.connect(self._emit)
        self.add(labelled(self._conflict.accessibleName(), self._conflict))
        self._conflict_warning = Hint()
        self._conflict_warning.setObjectName("Warning")
        self._conflict_warning.setTextFormat(Qt.TextFormat.PlainText)
        self.add(self._conflict_warning)

        self._defer = QTimer(self)
        self._defer.setSingleShot(True)
        self._defer.timeout.connect(self._refresh_preview)
        if documents is not None:
            documents.countChanged.connect(self._batch_changed)
            documents.dataChanged.connect(self._batch_changed)
        self.set_config(self._config)
        self.set_collapsible(True)
        self.refresh_icon()

    def _build_example(self) -> None:
        self._example = QFrame()
        self._example.setObjectName("OutputExample")
        layout = QHBoxLayout(self._example)
        layout.setContentsMargins(10, 8, 6, 8)
        layout.setSpacing(Space.SM)
        self._file_icon = QLabel()
        layout.addWidget(self._file_icon)
        names = QVBoxLayout()
        names.setSpacing(2)
        self._preview = _ExampleName()
        self._preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._preview.setTextFormat(Qt.TextFormat.PlainText)
        self._preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._preview.setStyleSheet("font-size: 13px; font-weight: 600;")
        self._path = FileNameLabel()
        self._path.setStyleSheet("")
        self._path.setObjectName("Hint")
        names.addWidget(self._preview)
        names.addWidget(self._path)
        layout.addLayout(names, 1)
        self._open = IconButton("external", tr("Abrir la carpeta de destino"),
                                button_size=28, size=15)
        self._open.clicked.connect(self.open_folder_requested.emit)
        layout.addWidget(self._open)
        self.add(self._example)

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        self._example.setStyleSheet(
            f"QFrame#OutputExample {{background: {p.surface_alt}; border-radius: 5px;}}")
        self._file_icon.setPixmap(icons.pixmap("file", p.text_muted, 25, self.devicePixelRatioF(), 1.5))
        self._browse.setIcon(icons.icon("folder", p.text_muted, 16, self.devicePixelRatioF()))

    def set_collapsed(self, collapsed: bool) -> None:
        self._summary.setVisible(collapsed)
        super().set_collapsed(collapsed)

    def set_config(self, config: OutputConfig) -> None:
        # No devolver la edición del usuario al campo que la acaba de emitir.
        if self._config == config and self._mode.currentIndex() >= 0:
            return
        self._loading = True
        try:
            self._config = config.copy()
            self._mode.setCurrentIndex(self._mode.findData(config.mode.value))
            self._folder.setText(config.folder)
            self._subfolder.setText(config.subfolder)
            self._template.setText(config.filename_template)
            self._conflict.setCurrentIndex(self._conflict.findData(config.conflict.value))
        finally:
            self._loading = False
        self._refresh_preview()

    def config(self) -> OutputConfig:
        return self._config.copy()

    def set_sample_source(self, source: Path | None) -> None:
        self._sample = Path(source) if source else None
        self._refresh_preview()

    def set_folder(self, folder: str) -> None:
        self._folder.setText(folder)
        self._emit()

    def _emit(self) -> None:
        if self._loading:
            return
        config = self._config.copy()
        config.mode = OutputMode(self._mode.currentData())
        config.folder = self._folder.text().strip()
        config.subfolder = self._subfolder.text().strip()
        config.filename_template = self._template.text().strip() or DEFAULT_FILENAME_TEMPLATE
        config.conflict = ConflictPolicy(self._conflict.currentData())
        self._config = config
        self._refresh_preview()
        self.config_edited.emit(config)

    def _batch_changed(self) -> None:
        # Los metadatos de un lote llegan en grupos. Basta una actualización por ciclo.
        if any(key in self._config.filename_template for key in ("{index}", "{count}", "{pages}")):
            self._defer.start(0)

    def _context(self) -> VariableContext:
        source = self._sample or Path("documento.pdf")
        docs = self._documents
        if docs is None:
            return VariableContext(source=source)
        entry = docs.entry(docs.row_of(source))
        return VariableContext(source=source, index=docs.batch_index(entry),
                               total=max(1, docs.usable_count),
                               page_count=max(1, entry.page_count) if entry else 1)

    def _variables(self) -> None:
        menu = self._insert.menu()
        menu.clear()
        examples = self._context().as_mapping()
        for key in ("filename", "index", "count", "pages", "parent", "ext",
                    "date_iso", "date", "time", "datetime", "year", "month", "day"):
            if key == "date_iso":
                menu.addSeparator()
            token = "{" + key + "}"
            sample = self.fontMetrics().elidedText(examples[key], Qt.TextElideMode.ElideMiddle, 182)
            item = menu.addAction(f"{token}     {sample.replace('&', '&&')}")
            item.triggered.connect(lambda _checked=False, value=token: self._insert_token(value))

    def _insert_token(self, value: str) -> None:
        self._template.insert(value)
        self._template.setFocus()

    def _refresh_preview(self) -> None:
        config = self._config
        custom = config.mode is OutputMode.CUSTOM_FOLDER
        self._folder.setVisible(custom)
        self._folder.setToolTip(config.folder or self._folder.accessibleName())
        self._mode.setToolTip(self._mode.currentText())
        self._conflict.setToolTip(self._conflict.currentText())
        context = self._context()
        source = context.source
        namer = OutputNamer(config)
        stem = namer.build_stem(source, index=context.index, total=context.total,
                                page_count=context.page_count)
        folder = namer.target_folder(source)
        name = f"{stem}.pdf"
        if self.missing_folder():
            path = tr("Elige la carpeta de destino al exportar.")
            summary = ""
        elif not custom and not self._sample:
            path = summary = tr("Junto al original")
        else:
            path = str(folder)
            summary = (folder.name or path) if custom else tr("Junto al original")
        self._summary.set_name(summary)
        self._preview.setText(name)
        self._preview.setToolTip(name)
        self._path.set_name(path)
        self._open.setEnabled(not self.missing_folder() and bool(custom or self._sample))

        warnings = []
        if config.conflict is ConflictPolicy.OVERWRITE:
            warnings.append(tr("Se sustituirán los resultados anteriores que tengan el mismo nombre. "
                               "Los PDFs originales nunca se sobrescriben."))
        unknown = unknown_variables(config.filename_template)
        if unknown:
            warnings.append(tr("Estas variables no existen y se escribirán tal cual: {0}",
                               ", ".join(unknown)))
        self._conflict_warning.setText("\n".join(warnings))
        self._conflict_warning.setVisible(bool(warnings))

    def missing_folder(self) -> bool:
        return self._config.mode is OutputMode.CUSTOM_FOLDER and not self._config.folder.strip()
