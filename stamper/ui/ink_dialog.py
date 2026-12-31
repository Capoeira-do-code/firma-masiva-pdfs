"""Mesa de firma. Una sola página de referencia, sin modificar el original."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThreadPool, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QKeySequence, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QFileDialog,
                               QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QSizePolicy, QSlider, QVBoxLayout, QWidget)

from ..core.images import SUPPORTED_SUFFIXES
from ..services.stamp_library import Stamp, StampLibrary
from . import icons, theme
from .i18n import tr
from .ink_canvas import InkCanvas
from .ink_io import InkBackgroundTask, InkSaveTask
from .widgets import Hint, IconButton, LabeledButton, SectionTitle, Separator


class InkDialog(QDialog):
    """El guardado siempre crea una firma en la biblioteca, nunca en el PDF."""

    def __init__(self, library: StampLibrary, pool: QThreadPool, parent: QWidget,
                 *, document: Path | None = None, page_index: int = 0) -> None:
        super().__init__(parent)
        self.setObjectName("InkDialog")
        self.setWindowTitle(tr("Crear firma"))
        self.setAcceptDrops(True)
        screen = parent.screen().availableGeometry()
        self.resize(min(1020, screen.width() - 24), min(670, screen.height() - 52))
        self._pool = pool
        self._library = library
        self._load_job: InkBackgroundTask | None = None
        self._save_job: InkSaveTask | None = None
        self._document = document
        self._source: Path | None = None
        self._page_index = 0
        self._page_count = 0
        self._token = 0
        self.stamp: Stamp | None = None
        self.canvas = InkCanvas()
        self.canvas.setAccessibleName(tr("Firma aquí"))
        self._preview_timer = QTimer(self, singleShot=True, interval=70)
        self._preview_timer.timeout.connect(self._render_preview)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 18)
        outer.setSpacing(16)
        heading = QHBoxLayout()
        heading.setSpacing(8)
        title = QLabel(tr("Crear firma"))
        title.setFont(theme.display_font(34))
        heading.addWidget(title)
        heading.addStretch()
        self.blank_button = LabeledButton("file", tr("Papel en blanco"))
        self.blank_button.clicked.connect(self._blank)
        heading.addWidget(self.blank_button)
        self.open_button = LabeledButton("folder", tr("PDF o imagen"))
        self.open_button.clicked.connect(self._choose_file)
        heading.addWidget(self.open_button)
        self.document_button = LabeledButton("layers", tr("Documento"))
        if document is not None:
            self.document_button.setToolTip(f"{document.name} · " + tr("Página {0}", page_index + 1))
            self.document_button.clicked.connect(lambda: self.load_base(document, page_index))
        self.document_button.setVisible(document is not None)
        heading.addWidget(self.document_button)
        outer.addLayout(heading)

        main = QHBoxLayout()
        main.setSpacing(20)
        self.work_area = QFrame()
        self.work_area.setObjectName("WorkArea")
        paper = QVBoxLayout(self.work_area)
        paper.setContentsMargins(0, 0, 0, 0)
        paper.setSpacing(0)
        paper.addWidget(self._tools())
        paper.addWidget(self.canvas, 1)
        paper.addWidget(self._navigation())
        main.addWidget(self.work_area, 1)
        main.addWidget(self._inspector(document is not None))
        outer.addLayout(main, 1)
        footer = QHBoxLayout()
        self.notice = Hint("")
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        self.notice.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        footer.addWidget(self.notice, 1)
        self.cancel_button = LabeledButton("", tr("Cancelar"))
        self.cancel_button.clicked.connect(self.reject)
        footer.addWidget(self.cancel_button)
        self.save_button = LabeledButton("signature", tr("Guardar firma"), primary=True, icon_size=18)
        self.save_button.clicked.connect(self._save)
        footer.addWidget(self.save_button)
        outer.addLayout(footer)
        # Intro no debe enviar una firma accidentalmente mientras se escribe el nombre.
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self.canvas.changed.connect(self._update_state)
        self.canvas.zoom_changed.connect(self._zoom_changed)
        self._set_pen()
        self._update_state()
        self._zoom_changed(self.canvas.zoom)
        self._render_preview()
        self.canvas.setFocus()

    def _tools(self) -> QFrame:
        tools = QFrame()
        tools.setObjectName("InkTools")
        row = QHBoxLayout(tools)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(6)
        self.pen = IconButton("signature", tr("Dibujar firma"), checkable=True)
        self.pen.setChecked(True)
        self.pen.clicked.connect(self._use_pen)
        row.addWidget(self.pen)
        self.colours = QButtonGroup(tools)
        for index, value in enumerate(("#181B22", "#123FC6", "#176356", "#992841")):
            button = QPushButton()
            button.setFixedSize(26, 26)
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(value)
            button.setAccessibleName(value)
            button.setProperty("ink", value)
            button.setStyleSheet(f"""
                QPushButton {{ padding: 0; border-radius: 13px;
                    background: {value}; border: 2px solid {theme.active_palette().surface}; }}
                QPushButton:checked {{ color: white; font-size: 15px; font-weight: 700; }}
                QPushButton:hover, QPushButton:focus {{ border-color: {theme.active_palette().handle}; }}
            """)
            self.colours.addButton(button, index)
            button.toggled.connect(lambda checked, b=button: b.setText("✓" if checked else ""))
            button.setChecked(index == 1)
            row.addWidget(button)
        self.colours.idClicked.connect(self._use_pen)
        self.colours.idClicked.connect(self._set_pen)
        row.addSpacing(8)
        label = QLabel(tr("Grosor"))
        label.setObjectName("Hint")
        row.addWidget(label)
        self.width_slider = QSlider(Qt.Orientation.Horizontal)
        self.width_slider.setAccessibleName(tr("Grosor"))
        self.width_slider.setRange(5, 80)
        self.width_slider.setValue(23)
        self.width_slider.setMaximumWidth(105)
        self.width_slider.valueChanged.connect(self._set_pen)
        row.addWidget(self.width_slider, 1)
        row.addStretch()
        self.undo = IconButton("undo", tr("Deshacer (Ctrl+Z)"))
        self.undo.setShortcut(QKeySequence.StandardKey.Undo)
        self.undo.clicked.connect(self.canvas.undo)
        self.redo = IconButton("redo", tr("Rehacer (Ctrl+Shift+Z)"))
        self.redo.setShortcut(QKeySequence.StandardKey.Redo)
        self.redo.clicked.connect(self.canvas.redo)
        self.clear = IconButton("trash", tr("Vaciar"))
        self.clear.clicked.connect(self.canvas.clear)
        for button in (self.undo, self.redo, self.clear):
            row.addWidget(button)
        return tools

    def _navigation(self) -> QFrame:
        nav = QFrame()
        nav.setObjectName("InkTools")
        row = QHBoxLayout(nav)
        row.setContentsMargins(10, 5, 10, 5)
        row.setSpacing(4)
        back = "chevron-right" if self.isRightToLeft() else "chevron-left"
        forward = "chevron-left" if self.isRightToLeft() else "chevron-right"
        self.previous = IconButton(back, tr("Página anterior"))
        self.previous.clicked.connect(lambda: self.load_base(self._source, self._page_index - 1))
        self.page = QLabel()
        self.page.setObjectName("Hint")
        self.next = IconButton(forward, tr("Página siguiente"))
        self.next.clicked.connect(lambda: self.load_base(self._source, self._page_index + 1))
        for widget in (self.previous, self.page, self.next):
            row.addWidget(widget)
        row.addStretch()
        self.out_button = IconButton("minus", tr("Reducir"))
        self.out_button.clicked.connect(lambda: self.canvas.set_zoom(self.canvas.zoom / 1.4))
        self.percent = QLabel()
        self.percent.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.percent.setObjectName("Hint")
        self.percent.setMinimumWidth(55)
        self.in_button = IconButton("plus", tr("Ampliar"))
        self.in_button.clicked.connect(lambda: self.canvas.set_zoom(self.canvas.zoom * 1.4))
        fit = IconButton("fit-page", tr("Ajustar la página"))
        fit.clicked.connect(lambda: self.canvas.set_zoom(1))
        for widget in (self.out_button, self.percent, self.in_button, fit):
            row.addWidget(widget)
        return nav

    def _inspector(self, has_document: bool) -> QWidget:
        inspector = QWidget()
        inspector.setFixedWidth(238)
        layout = QVBoxLayout(inspector)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(SectionTitle(tr("Vista previa")))
        self.preview = QLabel()
        self.preview.setAccessibleName(tr("Vista previa"))
        self.preview.setObjectName("InkPreview")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setFixedHeight(138)
        self.preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.preview)
        self.include_base = QCheckBox(tr("Incluir fondo"))
        self.include_base.toggled.connect(self._update_state)
        layout.addWidget(self.include_base)
        self.ink_only = Hint(tr("Solo tinta"))
        layout.addWidget(self.ink_only)
        self.crop_button = LabeledButton("crop", tr("Recortar"))
        self.crop_button.setCheckable(True)
        self.crop_button.toggled.connect(self._set_crop)
        self.remove_crop = IconButton("close", tr("Quitar"))
        self.remove_crop.clicked.connect(self.canvas.clear_crop)
        crop_actions = QHBoxLayout()
        crop_actions.addWidget(self.crop_button, 1)
        crop_actions.addWidget(self.remove_crop)
        layout.addLayout(crop_actions)
        layout.addSpacing(3)
        layout.addWidget(Separator())
        name = SectionTitle(tr("Nombre:"))
        layout.addWidget(name)
        self.name = QLineEdit()
        self.name.setMaxLength(100)
        self.name.setPlaceholderText(tr("Mi firma"))
        self.name.setAccessibleName(tr("Nombre:"))
        name.setBuddy(self.name)
        layout.addWidget(self.name)
        self.place_after = QCheckBox(tr("Añadir al documento"))
        self.place_after.setChecked(has_document)
        self.place_after.setVisible(has_document)
        layout.addWidget(self.place_after)
        layout.addStretch()
        return inspector

    def _use_pen(self) -> None:
        self.crop_button.setChecked(False)
        self.pen.setChecked(True)
        self.canvas.setFocus()

    def _set_crop(self, enabled: bool) -> None:
        self.pen.setChecked(not enabled)
        if enabled:
            self.include_base.setChecked(True)
        self.canvas.set_crop_mode(enabled)
        self._update_state()

    def _set_pen(self) -> None:
        colour = self.colours.checkedButton().property("ink")
        self.canvas.set_pen(QColor(colour), self.width_slider.value() / 10)

    def _zoom_changed(self, zoom: float) -> None:
        self.percent.setText(f"{zoom:.0%}")
        self.out_button.setEnabled(zoom > 1)
        self.in_button.setEnabled(zoom < 8)

    def _update_state(self) -> None:
        active = self._save_job is None and self._load_job is None
        has_base = self._source is not None
        self.work_area.setEnabled(active)
        self.blank_button.setEnabled(active and has_base)
        self.open_button.setEnabled(self._save_job is None)
        self.document_button.setEnabled(self._save_job is None)
        self.include_base.setEnabled(active)
        self.include_base.setVisible(has_base)
        self.ink_only.setVisible(not has_base)
        self.name.setEnabled(self._save_job is None)
        self.place_after.setEnabled(self._save_job is None)
        self.crop_button.setVisible(has_base)
        self.crop_button.setEnabled(active)
        self.remove_crop.setVisible(self.canvas.has_crop)
        self.remove_crop.setEnabled(active)
        self.previous.setVisible(self._page_count > 1)
        self.next.setVisible(self._page_count > 1)
        self.previous.setEnabled(self._page_index > 0)
        self.next.setEnabled(self._page_index + 1 < self._page_count)
        self.page.setText(tr("Página {0} de {1}", self._page_index + 1, self._page_count)
                          if self._page_count > 1 else "")
        self.undo.setEnabled(self.canvas.can_undo)
        self.redo.setEnabled(self.canvas.can_redo)
        self.clear.setEnabled(self.canvas.has_ink or self.canvas.has_crop)
        if not self.include_base.isChecked():
            self.crop_button.setChecked(False)
        content = self.canvas.has_ink or (has_base and self.include_base.isChecked())
        self.save_button.setEnabled(active and content)
        self.cancel_button.setEnabled(self._save_job is None)
        if self._load_job:
            text = tr("Leyendo…")
        elif self._save_job:
            text = tr("Guardando firmas…")
        elif self.crop_button.isChecked():
            text = tr("Arrastra para recortar. Usa la rueda para ampliar y espacio para mover.")
        elif has_base:
            text = self.notice.fontMetrics().elidedText(
                self._source.name, Qt.TextElideMode.ElideMiddle, max(240, self.notice.width()))
        else:
            text = tr("Dibuja tu firma o abre un PDF o una imagen para firmar encima.")
        self.notice.setText(text)
        self.notice.setToolTip(self._source.name if has_base else "")
        self._preview_timer.start()

    def _render_preview(self) -> None:
        self.preview.clear()
        if self.canvas.has_ink or self.include_base.isChecked():
            image = self.canvas.export_image(self.include_base.isChecked(), max_side=480)
            if not image.isNull():
                ratio = self.devicePixelRatioF()
                thumb = QPixmap.fromImage(image).scaled(
                    round(214 * ratio), round(114 * ratio), Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation)
                thumb.setDevicePixelRatio(ratio)
                self.preview.setPixmap(thumb)
        else:
            self.preview.setPixmap(icons.pixmap("signature", "#C6CCDA", 46,
                                                self.devicePixelRatioF(), 1.3))

    def _choose_file(self) -> None:
        patterns = " ".join(f"*{s}" for s in sorted(SUPPORTED_SUFFIXES))
        path, _ = QFileDialog.getOpenFileName(self, tr("PDF o imagen"), "",
                                             f"{tr('PDF o imagen')} (*.pdf {patterns})")
        if path:
            self.load_base(Path(path))

    def dragEnterEvent(self, event) -> None:
        if not self._save_job and any(u.isLocalFile() for u in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        for url in event.mimeData().urls():
            if url.isLocalFile() and not self._save_job:
                event.acceptProposedAction()
                self.load_base(Path(url.toLocalFile()))
                return

    def _can_discard(self) -> bool:
        if not self.canvas.has_ink and not self.canvas.has_crop:
            return True
        buttons = QMessageBox.StandardButton
        return QMessageBox.question(
            self, tr("Cambios sin guardar"), tr("Se perderán los cambios de la firma."),
            buttons.Discard | buttons.Cancel, buttons.Cancel) == buttons.Discard

    def _blank(self) -> None:
        if self._can_discard():
            self._source = None
            self._page_index = self._page_count = 0
            self._set_sheet(None)

    def load_base(self, path: Path, page_index: int = 0) -> None:
        if self._save_job or not self._can_discard():
            return
        if self._load_job:
            self._load_job.cancelled.set()
        self._token += 1
        self._requested = (Path(path), page_index)
        self._load_job = InkBackgroundTask(path, page_index, self._token)
        self._load_job.signals.finished.connect(self._loaded)
        self._load_job.signals.failed.connect(self._failed)
        self._update_state()
        self._pool.start(self._load_job, 1)

    def _loaded(self, token: int, image: QImage, count: int) -> None:
        if token != self._token:
            return
        self._load_job = None
        self._source, self._page_index = self._requested
        self._page_count = count
        self._set_sheet(image)

    def _set_sheet(self, image: QImage | None) -> None:
        self.crop_button.setChecked(False)
        self.canvas.setFocus()
        self.canvas.set_base(image)
        # No incorporar automáticamente todo un documento al sello reutilizable.
        self.include_base.setChecked(image is not None and self._source.suffix.lower() != ".pdf")
        self._zoom_changed(self.canvas.zoom)
        self._update_state()

    def _failed(self, token: int, message: str) -> None:
        if token == self._token:
            self._load_job = None
            self._update_state()
            self.notice.setText(message)

    def _save(self) -> None:
        if not self.save_button.isEnabled() or self._save_job:
            return
        image = self.canvas.export_image(self.include_base.isChecked())
        if image.isNull():
            return
        self._save_job = InkSaveTask(self._library, image, self.name.text().strip() or tr("Mi firma"))
        self._save_job.signals.finished.connect(self._saved)
        self._save_job.signals.failed.connect(self._save_failed)
        self._update_state()
        self._pool.start(self._save_job, 1)

    @property
    def signed_page(self) -> int | None:
        """Página del documento abierto sobre la que se dibujó la tinta aislada."""
        if self._source is not None and self._source == self._document and not self.include_base.isChecked():
            return self._page_index
        return None

    def _saved(self, stamp: Stamp) -> None:
        self.stamp = stamp
        self._save_job = None
        self.accept()

    def _save_failed(self, message: str) -> None:
        self._save_job = None
        self._update_state()
        self.notice.setText(message)

    def reject(self) -> None:
        if self._save_job or not self._can_discard():
            return
        self._token += 1
        if self._load_job:
            self._load_job.cancelled.set()
        super().reject()
