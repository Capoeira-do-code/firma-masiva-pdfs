"""Panel de salida: dónde y con qué nombre se guardan los resultados.

Muestra siempre un ejemplo del nombre que se va a generar. Es un detalle
pequeño que evita el error más caro de esta aplicación: descubrir después de
procesar 300 documentos que la plantilla de nombre no era la que se creía.

La opción de sobrescribir existe, pero está marcada como lo que es y nunca es la
predeterminada. El original no se puede sobrescribir en ningún caso: eso lo
garantiza ``OutputNamer``, no este panel.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLineEdit,
                               QVBoxLayout, QWidget)

from ..i18n import tr
from ...core.models import ConflictPolicy, OutputConfig, OutputMode
from ...core.naming import OutputNamer
from ...core.variables import VARIABLES
from ..theme import Space
from ..widgets import Card, ChipGroup, Hint, IconButton, labelled


class OutputPanel(Card):
    """Configuración de la carpeta y del nombre de salida."""

    config_edited = Signal(object)          # OutputConfig
    folder_requested = Signal()
    open_folder_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(tr("Opciones de exportación"), parent, padding=16)
        self._config = OutputConfig()
        self._sample: Path | None = None
        self._loading = False

        self._mode = ChipGroup([
            (OutputMode.CUSTOM_FOLDER, tr("Carpeta elegida")),
            (OutputMode.SAME_FOLDER, tr("Junto al original")),
        ], self)
        self._mode.changed.connect(self._on_mode_changed)
        self.add(self._mode)

        folder_row = QHBoxLayout()
        folder_row.setSpacing(Space.XS)
        self._folder = QLineEdit(self)
        self._folder.setPlaceholderText(tr("Elige una carpeta de destino…"))
        self._folder.setReadOnly(True)
        self._folder.setToolTip(tr("Carpeta donde se guardarán los PDFs sellados"))
        self._browse = IconButton("folder", tr("Elegir la carpeta de destino"), self,
                                  button_size=30, size=15)
        self._browse.clicked.connect(self.folder_requested.emit)
        self._open = IconButton("external", tr("Abrir la carpeta de destino"), self,
                                button_size=30, size=15)
        self._open.clicked.connect(self.open_folder_requested.emit)
        folder_row.addWidget(self._folder, 1)
        folder_row.addWidget(self._browse)
        folder_row.addWidget(self._open)
        self._folder_holder = QWidget(self)
        holder_layout = QVBoxLayout(self._folder_holder)
        holder_layout.setContentsMargins(0, 0, 0, 0)
        holder_layout.setSpacing(3)
        holder_layout.addLayout(folder_row)
        self.add(self._folder_holder)

        self._subfolder = QLineEdit(self)
        self._subfolder.setPlaceholderText(tr("Sin subcarpeta"))
        self._subfolder.setToolTip(
            tr("Subcarpeta opcional dentro del destino, por ejemplo: Firmados"))
        self._subfolder.textChanged.connect(lambda _: self._emit())
        self.add(labelled(tr("Subcarpeta"), self._subfolder))

        self._template = QLineEdit(self)
        self._template.setPlaceholderText("{filename}_firmado")
        variables = ", ".join(f"{{{spec.name}}}" for spec in VARIABLES[:8])
        self._template.setToolTip(
            tr("Plantilla del nombre. Variables disponibles: {0}…", variables))
        self._template.textChanged.connect(lambda _: self._emit())
        self.add(labelled(tr("Nombre del archivo"), self._template))

        self._preview = Hint("")
        self._preview.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.add(self._preview)

        self._conflict = QComboBox(self)
        for policy in ConflictPolicy:
            self._conflict.addItem(tr(policy.label), policy.value)
        self._conflict.setToolTip(tr("Qué hacer si ya existe un archivo con ese nombre"))
        self._conflict.currentIndexChanged.connect(lambda _: self._emit())
        self.add(labelled(tr("Si el archivo ya existe"), self._conflict))

        self._conflict_warning = Hint("")
        self._conflict_warning.setObjectName("Warning")
        self._conflict_warning.setVisible(False)
        self.add(self._conflict_warning)

        self.set_config(self._config)
        self.set_collapsible(True)

    # ------------------------------------------------------------------
    def set_config(self, config: OutputConfig) -> None:
        # No devolver la edición del usuario al campo que la acaba de emitir.
        if self._config == config and self._mode.value() is not None:
            return
        self._loading = True
        try:
            self._config = config.copy()
            self._mode.set_value(config.mode)
            self._folder.setText(config.folder)
            self._subfolder.setText(config.subfolder)
            self._template.setText(config.filename_template)
            index = self._conflict.findData(config.conflict.value)
            if index >= 0:
                self._conflict.setCurrentIndex(index)
            self._update_visibility()
        finally:
            self._loading = False
        self._refresh_preview()

    def config(self) -> OutputConfig:
        return self._config.copy()

    def set_sample_source(self, source: Path | None) -> None:
        """Documento que se usa para el ejemplo de nombre."""
        self._sample = Path(source) if source else None
        self._refresh_preview()

    def set_folder(self, folder: str) -> None:
        self._folder.setText(folder)
        self._emit()

    # ------------------------------------------------------------------
    def _current_config(self) -> OutputConfig:
        config = self._config.copy()
        config.mode = self._mode.value() or config.mode
        config.folder = self._folder.text().strip()
        config.subfolder = self._subfolder.text().strip()
        config.filename_template = self._template.text().strip() or "{filename}_firmado"
        config.conflict = ConflictPolicy(self._conflict.currentData() or ConflictPolicy.SUFFIX)
        return config

    def _update_visibility(self) -> None:
        custom = (self._mode.value() or self._config.mode) is OutputMode.CUSTOM_FOLDER
        self._folder_holder.setVisible(custom)

    def _emit(self) -> None:
        if self._loading:
            return
        self._config = self._current_config()
        self._update_visibility()
        self._refresh_preview()
        self.config_edited.emit(self._config)

    def _on_mode_changed(self, _mode: OutputMode) -> None:
        self._emit()

    def _refresh_preview(self) -> None:
        config = self._current_config()
        overwriting = config.conflict is ConflictPolicy.OVERWRITE
        self._conflict_warning.setVisible(overwriting)
        if overwriting:
            self._conflict_warning.setText(
                tr("Se sustituirán los resultados anteriores que tengan el mismo nombre. Los PDFs originales nunca se sobrescriben."))

        sample = self._sample or Path("documento.pdf")
        try:
            destination = OutputNamer(config).preview(sample)
        except Exception:
            self._preview.setText("")
            return
        if config.mode is OutputMode.SAME_FOLDER and self._sample is None:
            self._preview.setText(tr("Se generará:  {0}", destination.name))
        else:
            self._preview.setText(tr("Se generará:  {0}\n{1}", destination.name, destination.parent))

    def missing_folder(self) -> bool:
        """``True`` si hace falta una carpeta y todavía no se ha elegido."""
        config = self._current_config()
        return (config.mode is OutputMode.CUSTOM_FOLDER
                and not config.folder.strip())
