"""Libreta de firma. Una sola página de referencia, sin modificar el original."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QLocale, QSignalBlocker, QSize, QThreadPool, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QKeySequence, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QColorDialog, QFileDialog, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QScrollArea,
                               QSizePolicy, QSlider, QVBoxLayout, QWidget)

from ..core.images import SUPPORTED_SUFFIXES
from ..services.settings_store import InkStyle, SettingsStore
from ..services.stamp_library import Stamp, StampLibrary
from . import icons, theme
from .controls import Switch
from .i18n import tr
from .ink_canvas import InkCanvas
from .ink_favorites import InkFavorites
from .ink_io import InkBackgroundTask, InkSaveTask
from .ink_tools import Instrument, PaperDesk, Swatch, WidthSample
from .mobile_dialog import MobileDialog
from .unsaved_dialog import UnsavedDialog
from .widgets import (FileNameLabel, Hint, IconButton, LabeledButton, SectionTitle,
                      Separator)
from .window_chrome import ToolDialog, WindowHeader


class _Source(LabeledButton):
    """En ventanas pequeñas se conserva el icono y el nombre accesible."""

    def __init__(self, symbol: str, title: str):
        super().__init__(symbol, title, icon_size=16)
        self.setObjectName("InkSource")
        self.setToolTip(title)
        self.setAccessibleName(title)
        self.setFixedHeight(34)

    def preferred_width(self) -> int:
        return self.fontMetrics().horizontalAdvance(self.accessibleName()) + 50

    def compact(self, active: bool) -> None:
        text = "" if active else self.accessibleName()
        if text != self.text():
            self.setText(text)
            self.refresh_icon()

    def refresh_icon(self) -> None:
        palette = theme.active_palette()
        space = 6 if self.text() else 0
        self.setIconSize(QSize(16 + space, 16))
        self.setIcon(icons.icon(self._icon_name, palette.handle if self.property("active")
                                else palette.text_muted, 16, self.devicePixelRatioF(),
                                spacing=space, rtl=self.isRightToLeft()))


class InkDialog(ToolDialog):
    """El guardado siempre crea una firma en la biblioteca, nunca en el PDF."""

    def __init__(self, library: StampLibrary, pool: QThreadPool, parent: QWidget,
                 *, document: Path | None = None, page_index: int = 0,
                 settings: SettingsStore | None = None) -> None:
        super().__init__(tr("Crear firma"), parent)
        self.setObjectName("InkDialog")
        self.setAcceptDrops(True)
        screen = parent.screen().availableGeometry()
        self.resize(min(1080, screen.width() - 24), min(690, screen.height() - 52))
        self._pool = pool
        self._library = library
        self._editing_stamp: Stamp | None = None
        self.favorites = InkFavorites(settings or SettingsStore())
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
        self._preview_timer = QTimer(self, singleShot=True, interval=55)
        self._preview_timer.timeout.connect(self._render_preview)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._header(document, page_index))
        main = QHBoxLayout()
        main.setSpacing(0)
        self.work_area = QFrame()
        self.work_area.setObjectName("WorkArea")
        paper = QVBoxLayout(self.work_area)
        paper.setContentsMargins(0, 0, 0, 0)
        paper.setSpacing(0)
        paper.addWidget(self._tools())
        self.desk = PaperDesk(self.canvas)
        self.desk.setMinimumHeight(190)
        paper.addWidget(self.desk, 1)
        paper.addWidget(self._navigation())
        main.addWidget(self.work_area, 1)
        main.addWidget(self._inspector(document is not None))
        outer.addLayout(main, 1)

        footer = QFrame()
        footer.setObjectName("Footer")
        actions = QHBoxLayout(footer)
        actions.setSpacing(10)
        actions.setContentsMargins(20, 13, 18, 13)
        self.mobile_button = LabeledButton("phone", tr("Firmar con el móvil"))
        self.mobile_button.clicked.connect(self._sign_from_mobile)
        actions.addWidget(self.mobile_button)
        self.notice = Hint("")
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        self.notice.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        actions.addWidget(self.notice, 1)
        self.cancel_button = LabeledButton("", tr("Cancelar"))
        self.cancel_button.clicked.connect(self.reject)
        actions.addWidget(self.cancel_button)
        self.save_button = LabeledButton("signature", tr("Guardar firma"), primary=True, icon_size=18)
        self.save_button.clicked.connect(self._save)
        actions.addWidget(self.save_button)
        outer.addWidget(footer)
        # Intro no debe enviar una firma accidentalmente mientras se escribe el nombre.
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self.canvas.changed.connect(self._update_state)
        self.canvas.zoom_changed.connect(self._zoom_changed)
        self.favorites.selected.connect(self._apply_style)
        style = self.favorites.last_style()
        if style:
            self._apply_style(*style)
        else:
            self._set_pen()
        self._update_state()
        self._zoom_changed(self.canvas.zoom)
        self._render_preview()
        self.canvas.setFocus()

    def _header(self, document: Path | None, page_index: int) -> QWidget:
        header = WindowHeader(self)
        header.setObjectName("Header")
        heading = QHBoxLayout(header)
        leading = 82 if self.integrated_title else 20
        heading.setContentsMargins(leading if not self.isRightToLeft() else 20, 14,
                                   leading if self.isRightToLeft() else 20, 14)
        self._title = QLabel(self.accessibleName())
        self._title.setFont(theme.display_font(30))
        self._title.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        heading.addWidget(self._title, 1)
        self.blank_button = _Source("file", tr("Papel en blanco"))
        self.blank_button.clicked.connect(self._blank)
        self.open_button = _Source("folder", tr("PDF o imagen"))
        self.open_button.clicked.connect(self._choose_file)
        self.document_button = _Source("layers", tr("Documento"))
        if document is not None:
            self.document_button.setToolTip(f"{document.name} · " + tr("Página {0}", page_index + 1))
            self.document_button.clicked.connect(lambda: self.load_base(document, page_index))
        self.document_button.setVisible(document is not None)
        self._sources = (self.blank_button, self.open_button, self.document_button)
        for button in self._sources:
            heading.addWidget(button)
        return header

    def resizeEvent(self, event) -> None:  # noqa: N802
        room = self.width() - (125 if self.integrated_title else 64)
        title = self._title.fontMetrics().horizontalAdvance(self.accessibleName())
        needed = sum(b.preferred_width() for b in self._sources if not b.isHidden())
        for button in self._sources:
            button.compact(needed + title > room)
        self._title.setText(self._title.fontMetrics().elidedText(
            self.accessibleName(), Qt.ElideRight, room - min(needed, 160)
            if needed + title > room else room))
        super().resizeEvent(event)

    def _tools(self) -> QFrame:
        tools = QFrame()
        row = QHBoxLayout(tools)
        row.setContentsMargins(14, 0, 14, 0)
        row.setSpacing(2)
        self.pen = Instrument("fountain", tr("Pluma"))
        self.ball = Instrument("ball", tr("Bolígrafo"))
        self.eraser = Instrument("eraser", tr("Borrar trazo"))
        self._pens = QButtonGroup(tools)
        for button in (self.pen, self.ball, self.eraser):
            self._pens.addButton(button)
            row.addWidget(button)
        self.pen.setChecked(True)
        self._last_pen = self.pen
        self._pens.buttonClicked.connect(self._choose_tool)
        row.addStretch()
        self.colours = QButtonGroup(tools)
        for index, value in enumerate(("#171f2d", "#153ebd", "#006b61", "#8d2940", "#69449c")):
            button = Swatch(value, value)
            self.colours.addButton(button, index)
            button.setChecked(index == 1)
            row.addWidget(button)
        self.custom = Swatch(tr("Cambiar el color"))
        self.colours.addButton(self.custom, 5)
        row.addWidget(self.custom)
        self._active_colour = self.colours.checkedButton()
        self.colours.buttonClicked.connect(self._choose_colour)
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
        row = QHBoxLayout(nav)
        row.setContentsMargins(14, 8, 14, 8)
        row.setSpacing(4)
        self.guides = QButtonGroup(nav)
        for index, (symbol, guide, label) in enumerate((
                ("file", "plain", tr("Papel en blanco")),
                ("paper-dots", "dots", tr("Papel punteado")),
                ("paper-lines", "lines", tr("Papel rayado")))):
            button = IconButton(symbol, label, checkable=True)
            self.guides.addButton(button, index)
            button.setChecked(index == 1)
            button.clicked.connect(lambda _, style=guide: self.canvas.set_guide(style))
            row.addWidget(button)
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
        self.source_name = FileNameLabel()
        self.source_name.setAlignment(Qt.AlignCenter)
        row.addWidget(self.source_name, 1)
        self.out_button = IconButton("minus", tr("Reducir"))
        self.out_button.clicked.connect(lambda: self.canvas.set_zoom(self.canvas.zoom / 1.4))
        self.percent = QLabel()
        self.percent.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.percent.setMinimumWidth(55)
        self.in_button = IconButton("plus", tr("Ampliar"))
        self.in_button.clicked.connect(lambda: self.canvas.set_zoom(self.canvas.zoom * 1.4))
        fit = IconButton("fit-page", tr("Ajustar la página"))
        fit.clicked.connect(lambda: self.canvas.set_zoom(1))
        for widget in (self.out_button, self.percent, self.in_button, fit):
            row.addWidget(widget)
        return nav

    def _inspector(self, has_document: bool) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(286)
        inspector = QWidget()
        scroll.setWidget(inspector)
        layout = QVBoxLayout(inspector)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        top = QHBoxLayout()
        title = SectionTitle(tr("Vista previa"))
        title.setWordWrap(True)
        top.addWidget(title, 1)
        self.ink_only = Hint(tr("Solo tinta"))
        top.addWidget(self.ink_only)
        layout.addLayout(top)
        self.preview = QLabel()
        self.preview.setAccessibleName(tr("Vista previa"))
        self.preview.setObjectName("InkPreview")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setFixedHeight(122)
        self.preview.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        layout.addWidget(self.preview)
        self.include_base = Switch(tr("Incluir fondo"))
        self.include_base.toggled.connect(self._update_state)
        layout.addWidget(self.include_base)
        self.crop_button = LabeledButton("crop", tr("Recortar"))
        self.crop_button.setCheckable(True)
        self.crop_button.toggled.connect(self._set_crop)
        self.remove_crop = IconButton("close", tr("Quitar"))
        self.remove_crop.clicked.connect(self.canvas.clear_crop)
        crop_actions = QHBoxLayout()
        crop_actions.addWidget(self.crop_button, 1)
        crop_actions.addWidget(self.remove_crop)
        layout.addLayout(crop_actions)
        layout.addWidget(Separator())
        width = QHBoxLayout()
        thickness = SectionTitle(tr("Grosor"))
        width.addWidget(thickness, 1)
        self.width_sample = WidthSample()
        width.addWidget(self.width_sample)
        layout.addLayout(width)
        self.width_slider = QSlider(Qt.Horizontal)
        self.width_slider.setAccessibleName(tr("Grosor"))
        self.width_slider.setRange(5, 80)
        self.width_slider.setValue(30)
        self.width_slider.valueChanged.connect(self._set_pen)
        thickness.setBuddy(self.width_slider)
        sizing = QHBoxLayout()
        sizing.addWidget(self.width_slider, 1)
        self.thickness_value = QLabel()
        self.thickness_value.setObjectName("Hint")
        self.thickness_value.setMinimumWidth(44)
        self.thickness_value.setAlignment(Qt.AlignTrailing | Qt.AlignVCenter)
        sizing.addWidget(self.thickness_value)
        layout.addLayout(sizing)
        layout.addWidget(self.favorites)
        layout.addWidget(Separator())
        name = SectionTitle(tr("Nombre:").rstrip(":："))
        layout.addWidget(name)
        self.name = QLineEdit()
        self.name.setMaxLength(100)
        self.name.setPlaceholderText(tr("Mi firma"))
        self.name.setAccessibleName(name.text())
        name.setBuddy(self.name)
        layout.addWidget(self.name)
        self.place_after = Switch(tr("Añadir al documento"))
        self.place_after.setChecked(has_document)
        self.place_after.setVisible(has_document)
        layout.addWidget(self.place_after)
        layout.addStretch()
        return scroll

    def restore_stamp(self, stamp: Stamp) -> bool:
        if not self.canvas.restore_ink(self._library.load_ink(stamp.id)):
            return False
        self._editing_stamp = stamp
        title = tr("Editar firma")
        self.setAccessibleName(title)
        if not self.integrated_title:
            self.setWindowTitle(title)
        self._title.setText(title)
        self.name.setText(tr("{0} copia", stamp.name))
        self.save_button.setText(tr("Guardar copia"))
        self.place_after.setChecked(False)
        if self.canvas.last_pen:
            colour, width, fountain = self.canvas.last_pen
            self._apply_style(fountain, colour, width)
        self._render_preview()
        return True

    def _sign_from_mobile(self) -> None:
        style = InkStyle(self._last_pen is self.pen, self._active_colour.property("ink"),
                         self.width_slider.value() / 10)
        dialog = MobileDialog(self, style)
        if dialog.exec() and dialog.drawing is not None:
            self._choose_tool(self._last_pen)
            drawing = dialog.drawing
            if not self.canvas.add_normalized_strokes(drawing.strokes, drawing.aspect):
                self.notice.setText(tr("No se ha podido abrir la firma."))
        dialog.deleteLater()

    def _apply_style(self, fountain: bool, colour: QColor, width: float) -> None:
        swatch = next((b for b in self.colours.buttons()
                       if b.property("ink") == colour.name()), self.custom)
        if swatch is self.custom:
            swatch.setProperty("ink", colour.name())
            swatch.setToolTip(f'{tr("Cambiar el color")} · {colour.name()}')
            swatch.update()
        swatch.setChecked(True)
        self._active_colour = swatch
        with QSignalBlocker(self.width_slider):
            self.width_slider.setValue(round(width * 10))
        self._choose_tool(self.pen if fountain else self.ball)

    def _choose_tool(self, tool) -> None:
        self.crop_button.setChecked(False)
        tool.setChecked(True)
        if tool is not self.eraser:
            self._last_pen = tool
        self.canvas.set_eraser(tool is self.eraser)
        self._set_pen()
        self.canvas.setFocus()

    def _choose_colour(self, button) -> None:
        if button is self.custom:
            colour = QColorDialog.getColor(QColor(self._active_colour.property("ink")),
                                           self, tr("Cambiar el color"))
            if not colour.isValid():
                self._active_colour.setChecked(True)
                return
            button.setProperty("ink", colour.name())
            button.setToolTip(f'{tr("Cambiar el color")} · {colour.name()}')
            button.update()
        self._active_colour = button
        self._choose_tool(self._last_pen)

    def _set_crop(self, enabled: bool) -> None:
        if enabled:
            self.include_base.setChecked(True)
            self._pens.setExclusive(False)
            self._pens.checkedButton().setChecked(False)
            self._pens.setExclusive(True)
        else:
            self._last_pen.setChecked(True)
        self.canvas.set_crop_mode(enabled)
        self._update_state()

    def _set_pen(self) -> None:
        colour = QColor(self._active_colour.property("ink"))
        width = self.width_slider.value() / 10
        fountain = self._last_pen is self.pen
        for button in (self.pen, self.ball):
            button.colour = colour
            button.update()
        self.thickness_value.setText(QLocale().toString(width, 'f', 1) + " px")
        self.width_sample.set_pen(colour, width, fountain)
        self.canvas.set_pen(colour, width, fountain=fountain)
        self.favorites.set_current(fountain, colour, width)

    def _zoom_changed(self, zoom: float) -> None:
        self.percent.setText(f"{zoom:.0%}")
        self.out_button.setEnabled(zoom > 1)
        self.in_button.setEnabled(zoom < 8)

    def _update_state(self) -> None:
        active = self._save_job is None and self._load_job is None
        has_base = self._source is not None
        self.work_area.setEnabled(active)
        self.width_slider.setEnabled(active)
        self.mobile_button.setEnabled(active)
        self.favorites.setEnabled(active)
        target = self.blank_button if not has_base else (
            self.document_button if self._source == self._document else self.open_button)
        for button in self._sources:
            if button.property("active") != (button is target):
                button.setProperty("active", button is target)
                button.style().unpolish(button)
                button.style().polish(button)
                button.refresh_icon()
        for guide in self.guides.buttons():
            guide.setVisible(not has_base)
        self.blank_button.setEnabled(active)
        self.open_button.setEnabled(self._save_job is None)
        self.document_button.setEnabled(self._save_job is None)
        self.include_base.setEnabled(active)
        self.include_base.setVisible(has_base)
        self.ink_only.setVisible(not self.include_base.isChecked())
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
        elif content:
            size = self.canvas.export_size(self.include_base.isChecked())
            text = f"PNG   ·   {size.width()} × {size.height()} px"
        elif has_base:
            text = ""
        else:
            text = tr("Dibuja tu firma o abre un PDF o una imagen para firmar encima.")
        self.notice.setText(text)
        self.notice.setToolTip(text)
        self._preview_timer.start()

    def _render_preview(self) -> None:
        self.preview.clear()
        if self.canvas.has_ink or self.include_base.isChecked():
            image = self.canvas.export_image(self.include_base.isChecked(), max_side=480)
            if not image.isNull():
                ratio = self.devicePixelRatioF()
                thumb = QPixmap.fromImage(image).scaled(
                    round(214 * ratio), round(98 * ratio), Qt.AspectRatioMode.KeepAspectRatio,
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
        if not self.canvas.modified:
            return True
        # Mostrar solo los trazos pendientes, nunca el documento de fondo.
        ink = self.canvas.export_image(False, max_side=220) if self.canvas.has_ink else None
        dialog = UnsavedDialog(self, ink=ink)
        try:
            return dialog.exec() == UnsavedDialog.DialogCode.Accepted
        finally:
            dialog.deleteLater()

    def _blank(self) -> None:
        if self._source is not None and self._can_discard():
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
        self.desk.reference = image is not None
        self.desk.update()
        self.source_name.set_name(self._source.name if self._source else "")
        self._choose_tool(self._last_pen)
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
        self._save_job = InkSaveTask(
            self._library, image, self.name.text().strip() or tr("Mi firma"),
            ink=None if self.include_base.isChecked() else self.canvas.export_ink(),
            source=self._editing_stamp)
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
