"""Orígenes configurables y selección de firmas antes de guardarlas."""

from __future__ import annotations

from functools import partial
from pathlib import Path
from threading import Event

from PySide6.QtCore import QSize, Qt, QThreadPool
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
                               QListWidget, QListWidgetItem, QVBoxLayout, QWidget)

from ..core.pdf_engine import PDFEngine
from ..services import reveal
from ..services.settings_store import SIGNATURE_APPS, SettingsStore, SignatureSources
from ..services.signature_import import SearchResult, Signature, search_signatures
from ..services.stamp_library import StampLibrary
from .i18n import tr
from .widgets import Card, Hint, LabeledButton
from .workers import SignatureTask


def _write_sheet(path: Path) -> Path:
    data = PDFEngine.blank_signature_sheet()
    with path.open("xb") as file:
        file.write(data)
    return path


def _thumbnail(signature: Signature) -> QIcon:
    # Mantener la tinta negra visible también con el tema oscuro.
    canvas = QPixmap(300, 128)
    canvas.fill(Qt.GlobalColor.white)
    ink = QPixmap()
    ink.loadFromData(signature.preview)
    ink = ink.scaled(272, 110, Qt.AspectRatioMode.KeepAspectRatio,
                     Qt.TransformationMode.SmoothTransformation)
    painter = QPainter(canvas)
    painter.drawPixmap((300 - ink.width()) // 2, (128 - ink.height()) // 2, ink)
    painter.end()
    return QIcon(canvas)


class SignatureSourcesDialog(QDialog):
    """Los cambios se aplican al guardar. Quitar una ruta nunca borra archivos."""

    def __init__(self, settings: SettingsStore, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Orígenes de firmas"))
        self.resize(550, 520)
        self._settings = settings
        current = settings.signature_sources
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)
        title = QLabel(tr("Orígenes de firmas"))
        title.setObjectName("Title")
        layout.addWidget(title)
        layout.addWidget(Hint(tr(
            "Elige dónde buscar al abrir el importador. Solo se copian las firmas que marques.")))

        apps = Card(tr("Aplicaciones"))
        self.checks = {}
        for key, name in SIGNATURE_APPS.items():
            check = QCheckBox(name)
            check.setChecked(key in current.apps)
            self.checks[key] = check
            apps.add(check)
        layout.addWidget(apps)

        folders = Card(tr("Carpetas personalizadas"))
        self.folders = QListWidget()
        self.folders.setMinimumHeight(78)
        self.folders.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        for folder in current.folders:
            self._add_path(folder)
        folders.add(self.folders)
        buttons = QHBoxLayout()
        add = LabeledButton("folder-plus", tr("Añadir carpeta…"))
        add.clicked.connect(self._choose)
        self.remove = LabeledButton("minus", tr("Quitar carpeta"))
        self.remove.setEnabled(False)
        self.remove.clicked.connect(lambda: self.folders.takeItem(self.folders.currentRow()))
        self.folders.currentRowChanged.connect(lambda row: self.remove.setEnabled(row >= 0))
        buttons.addWidget(add)
        buttons.addWidget(self.remove)
        buttons.addStretch()
        folders.add_layout(buttons)
        folders.add(Hint(tr(
            "Solo se revisan los PDF y las imágenes de cada carpeta, sin entrar en sus subcarpetas.")))
        layout.addWidget(folders, 1)
        footer = QHBoxLayout()
        footer.addStretch()
        cancel = LabeledButton("", tr("Cancelar"))
        cancel.clicked.connect(self.reject)
        self.save = LabeledButton("save", tr("Guardar"), primary=True)
        self.save.setDefault(True)
        self.save.clicked.connect(self.accept)
        footer.addWidget(cancel)
        footer.addWidget(self.save)
        layout.addLayout(footer)

    def _add_path(self, folder: Path) -> QListWidgetItem:
        item = QListWidgetItem(str(folder), self.folders)
        item.setToolTip(str(folder))
        return item

    def _choose(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("Añadir carpeta…"))
        if not folder:
            return
        path = Path(folder)
        for row in range(self.folders.count()):
            if path == Path(self.folders.item(row).text()):
                self.folders.setCurrentRow(row)
                return
        self.folders.setCurrentItem(self._add_path(path))

    def accept(self) -> None:
        apps = frozenset(key for key, check in self.checks.items() if check.isChecked())
        paths = tuple(Path(self.folders.item(i).text()) for i in range(self.folders.count()))
        self._settings.signature_sources = SignatureSources(apps, paths)
        super().accept()


class SignatureImportDialog(QDialog):
    def __init__(self, library: StampLibrary, pool: QThreadPool, parent: QWidget,
                 *, settings: SettingsStore | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Importar firmas"))
        self.resize(730, 540)
        self._pool = pool
        self._settings = settings or SettingsStore()
        self._library = library
        self._cancel = Event()
        self._writing = False
        self._busy = False
        self._sheet: Path | None = None
        self._items: list[tuple[str, Signature]] = []
        self.added: list[str] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        title = QLabel(tr("Importar firmas"))
        title.setObjectName("Title")
        header = QHBoxLayout()
        header.addWidget(title)
        header.addStretch()
        self.sources = LabeledButton("settings", tr("Orígenes"))
        self.sources.setToolTip(tr("Configurar orígenes…"))
        self.sources.clicked.connect(self._configure)
        header.addWidget(self.sources)
        layout.addLayout(header)
        layout.addWidget(Hint(tr(
            "Marca las firmas que quieras copiar a tu biblioteca. Solo se guarda la imagen visible de cada página. Los originales se conservan.")))

        toolbar = QHBoxLayout()
        self.search = LabeledButton("refresh", tr("Buscar en este equipo"))
        self.files = LabeledButton("file", tr("Elegir archivos…"))
        self.folder = LabeledButton("folder", tr("Elegir carpeta…"))
        self.search.clicked.connect(lambda: self.scan())
        self.files.clicked.connect(self._choose_files)
        self.folder.clicked.connect(self._choose_folder)
        for button in (self.search, self.files, self.folder):
            toolbar.addWidget(button)
        toolbar.addStretch()
        layout.addLayout(toolbar)

        self.status = Hint("")
        layout.addWidget(self.status)
        self.list = QListWidget(self)
        self.list.setIconSize(QSize(150, 64))
        self.list.setSpacing(2)
        self.list.setMinimumHeight(104)
        self.list.itemChanged.connect(self._update_selection)
        layout.addWidget(self.list, 1)
        self.empty = QLabel(tr("Elige un PDF de firma, una imagen o la carpeta de una copia de seguridad."))
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setObjectName("Hint")
        self.empty.setWordWrap(True)
        layout.addWidget(self.empty, 1)

        help_card = Card(tr("Otras aplicaciones"))
        help_card.add(Hint(tr(
            "Para usar una firma de Vista Previa, PDF Expert, DocuSign u otra aplicación, crea una hoja en blanco. Coloca solo tu firma en esa hoja, guarda el PDF y vuelve a leerlo aquí.")))
        sheet_row = QHBoxLayout()
        self.blank = LabeledButton("save", tr("Crear hoja en blanco…"))
        self.blank.clicked.connect(self._choose_sheet)
        self.show_sheet = LabeledButton("folder", tr("Mostrar en la carpeta"))
        self.show_sheet.clicked.connect(self._show_sheet)
        self.show_sheet.hide()
        self.reread = LabeledButton("refresh", tr("Leer hoja firmada"))
        self.reread.clicked.connect(lambda: self.scan([self._sheet]) if self._sheet else None)
        self.reread.hide()
        sheet_row.addWidget(self.blank)
        sheet_row.addWidget(self.show_sheet)
        sheet_row.addWidget(self.reread)
        sheet_row.addStretch()
        help_card.add_layout(sheet_row)
        layout.addWidget(help_card)
        actions = QHBoxLayout()
        self.cancel = LabeledButton("", tr("Cancelar"))
        self.cancel.clicked.connect(self.reject)
        self.confirm = LabeledButton("arrow-down", tr("Importar"), primary=True)
        self.confirm.setDefault(True)
        self.confirm.clicked.connect(self._import)
        actions.addWidget(Hint(tr("Solo firmas visuales. Los certificados y las claves quedan fuera.")), 1)
        actions.addWidget(self.cancel)
        actions.addWidget(self.confirm)
        layout.addLayout(actions)
        self.scan()

    def _set_busy(self, busy: bool, *, writing: bool = False) -> None:
        self._writing = writing
        self._busy = busy
        for control in (self.sources, self.search, self.files, self.folder, self.blank,
                        self.reread, self.show_sheet, self.list):
            control.setEnabled(not busy)
        self.cancel.setEnabled(not writing)
        self._update_selection()

    def _run(self, operation, done, message: str, *, writing: bool = False) -> None:
        self._set_busy(True, writing=writing)
        self.status.setText(message)
        task = SignatureTask(operation)
        task.signals.finished.connect(done)
        task.signals.failed.connect(self._failed)
        self._pool.start(task, 1)

    def _failed(self, message: str) -> None:
        self._set_busy(False)
        self.status.setText(message)

    def _configure(self) -> None:
        dialog = SignatureSourcesDialog(self._settings, self)
        if dialog.exec():
            self.scan()
        dialog.deleteLater()

    def scan(self, paths: list[Path] | None = None) -> None:
        if self._busy:
            return
        self.empty.hide()
        self._run(partial(search_signatures, paths, locations=self._settings.signature_sources,
                          cancelled=self._cancel.is_set),
                  self._show_result, tr("Buscando firmas compatibles…"))

    def _show_result(self, result: SearchResult) -> None:
        if self._cancel.is_set():
            return
        self.list.blockSignals(True)
        self.list.clear()
        self._items.clear()
        saved = {stamp.filename for stamp in self._library.stamps}
        for signature in result.signatures:
            name = (tr("Firma de {0}", signature.provider) if signature.provider
                    else signature.source.stem)
            detail = signature.source.name
            if signature.page is not None:
                detail += tr(" · página {0}", signature.page)
            if signature.filename in saved:
                detail += tr(" · Ya importada")
            item = QListWidgetItem(_thumbnail(signature), f"{name}\n{detail}")
            item.setSizeHint(QSize(0, 76))
            item.setToolTip(str(signature.source))
            item.setCheckState(Qt.CheckState.Unchecked)
            if signature.filename in saved:
                item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(item)
            self._items.append((name, signature))
        self.list.blockSignals(False)
        self.list.setVisible(bool(self._items))
        self.empty.setVisible(not self._items)
        messages = [tr("Firmas encontradas · {0}", len(self._items)) if self._items
                    else tr("No se encontraron firmas compatibles.")]
        if result.unavailable:
            messages.append(tr("Carpetas no disponibles · {0}", result.unavailable))
        if result.private_adobe:
            messages.append(tr("Para esta firma de Adobe, usa la hoja en blanco."))
        if result.unreadable:
            messages.append(tr("Páginas vacías o archivos que no se pudieron leer · {0}",
                               result.unreadable))
        if result.limited:
            messages.append(tr("Se alcanzó el límite de lectura. Elige menos archivos cada vez."))
        self.status.setText("  ".join(messages))
        self._set_busy(False)

    def _selected(self) -> list[tuple[str, Signature]]:
        return [value for row, value in enumerate(self._items)
                if self.list.item(row).checkState() == Qt.CheckState.Checked]

    def _update_selection(self) -> None:
        count = len(self._selected())
        self.confirm.setText(tr("Importar ({0})", count) if count else tr("Importar"))
        self.confirm.setEnabled(not self._busy and count > 0)

    def _choose_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, tr("Elegir archivos…"), "",
            tr("Firmas (*.pdf *.acrodata *.png *.jpg *.jpeg *.webp *.bmp *.tif *.tiff *.gif);;Todos los archivos (*)"))
        if files:
            self.scan([Path(path) for path in files])

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, tr("Elegir carpeta…"))
        if folder:
            self.scan([Path(folder)])

    def _choose_sheet(self) -> None:
        target, _ = QFileDialog.getSaveFileName(
            self, tr("Crear hoja en blanco…"), tr("Mi firma.pdf"), "PDF (*.pdf)")
        if target:
            path = Path(target)
            if path.suffix.lower() != ".pdf":
                path = Path(target + ".pdf")
            self._run(partial(_write_sheet, path), self._sheet_ready,
                      tr("Un momento…"), writing=True)

    def _sheet_ready(self, path: Path) -> None:
        self._sheet = path
        self.show_sheet.show()
        self.reread.show()
        self.reread.setToolTip(str(path))
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setText(tr("Abre {0} en tu aplicación de firma. Guarda el PDF y pulsa Leer hoja firmada.", path.name))
        self._set_busy(False)

    def _show_sheet(self) -> None:
        if self._sheet is not None:
            reveal.reveal_in_file_manager(self._sheet)

    def _import(self) -> None:
        selected = self._selected()
        if selected and not self._busy:
            self._run(partial(self._library.import_signatures, selected),
                      self._saved, tr("Guardando firmas…"), writing=True)

    def _saved(self, added: list[str]) -> None:
        self.added = added
        self._writing = False
        self.accept()

    def reject(self) -> None:
        if not self._writing:
            self._cancel.set()
            super().reject()
