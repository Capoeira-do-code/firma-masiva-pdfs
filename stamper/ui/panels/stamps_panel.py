"""Biblioteca de sellos y firmas.

Rejilla de miniaturas con las firmas guardadas. Acepta imágenes arrastradas y
pegadas del portapapeles, porque recortar una firma y pegarla es más rápido que
guardarla en un archivo y buscarla con un diálogo.

Un doble clic aplica el sello al elemento seleccionado; si no hay ninguno,
crea uno nuevo. También se puede arrastrar una miniatura directamente al punto
del documento donde debe quedar.
"""

from __future__ import annotations


from PySide6.QtCore import QMimeData, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QDrag, QIcon, QImageReader, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QInputDialog, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QWidget)

from ..i18n import tr
from ...services.stamp_library import Stamp
from .. import icons, theme
from ..widgets import Card, DropZone, Hint, IconButton, LabeledButton

ID_ROLE = Qt.ItemDataRole.UserRole + 1
THUMB = QSize(78, 52)
STAMP_MIME_TYPE = "application/x-firma-masiva-stamp-id"


class _StampList(QListWidget):
    """Lista que permite llevar un sello de la biblioteca al lienzo."""

    def startDrag(self, supported_actions) -> None:          # noqa: N802
        item = self.currentItem()
        stamp_id = item.data(ID_ROLE) if item is not None else None
        if not stamp_id:
            return
        mime = QMimeData()
        mime.setData(STAMP_MIME_TYPE, str(stamp_id).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        pixmap = item.icon().pixmap(THUMB)
        if not pixmap.isNull():
            drag.setPixmap(pixmap)
            drag.setHotSpot(pixmap.rect().center())
        drag.exec(Qt.DropAction.CopyAction)


class StampsPanel(Card):
    """Rejilla de sellos guardados."""

    stamp_chosen = Signal(str)
    add_requested = Signal()
    paste_requested = Signal()
    import_requested = Signal()
    paths_dropped = Signal(list)
    rename_requested = Signal(str, str)
    delete_requested = Signal(str)
    duplicate_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(tr("Sellos y firmas"), parent)
        self.setAcceptDrops(True)

        self._add = IconButton("plus", tr("Añadir una imagen a la biblioteca"), self,
                               button_size=26, size=15)
        self._add.clicked.connect(self.add_requested.emit)
        self._paste = IconButton("clipboard", tr("Pegar una imagen del portapapeles (Ctrl+V)"), self, button_size=26, size=15)
        self._paste.clicked.connect(self.paste_requested.emit)
        self.add_header_widget(self._paste)
        self.add_header_widget(self._add)

        self.list = _StampList(self)
        self.list.setViewMode(QListWidget.ViewMode.IconMode)
        self.list.setIconSize(THUMB)
        self.list.setGridSize(QSize(THUMB.width() + 18, THUMB.height() + 34))
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setMovement(QListWidget.Movement.Static)
        self.list.setDragEnabled(True)
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setWordWrap(True)
        self.list.setSpacing(2)
        self.list.setMinimumHeight(THUMB.height() + 44)
        self.list.setMaximumHeight(2 * (THUMB.height() + 38))
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._show_menu)
        # Un clic solo selecciona. El doble clic aplica el sello, evitando que
        # navegar por la biblioteca cambie el documento por accidente.
        self.list.itemDoubleClicked.connect(self._on_item_activated)
        self.add(self.list)

        self._empty = DropZone("stamp", tr("Arrastra tu firma"),
                               tr("o pulsa para elegir una imagen"),
                               accepts=(".png", ".jpg", ".jpeg", ".webp", ".bmp",
                                        ".tif", ".tiff"),
                               compact=True)
        self._empty.clicked.connect(self.add_requested.emit)
        self._empty.files_dropped.connect(self.paths_dropped.emit)
        self.add(self._empty)

        self._hint = Hint(
            tr("Doble clic para colocar · También puedes arrastrar al documento."))
        self.add(self._hint)

        self.import_button = LabeledButton("arrow-down", tr("Importar firmas…"), self)
        self.import_button.clicked.connect(self.import_requested.emit)
        self.add(self.import_button)

        self.set_stamps([])
        self.set_collapsible(False)

    # ------------------------------------------------------------------
    def set_stamps(self, stamps: list[Stamp], selected_id: str | None = None) -> None:
        self.list.clear()
        for stamp in stamps:
            item = QListWidgetItem(stamp.name)
            item.setData(ID_ROLE, stamp.id)
            item.setToolTip(f"{stamp.name}\n{stamp.describe()}")
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter
                                  | Qt.AlignmentFlag.AlignTop)
            # Una miniatura por sello, incluso con fotografías grandes.
            reader = QImageReader(str(stamp.path()))
            size = reader.size()
            if size.isValid():
                reader.setScaledSize(size.scaled(THUMB * 2, Qt.AspectRatioMode.KeepAspectRatio))
            pixmap = QPixmap.fromImage(reader.read())
            if not pixmap.isNull():
                item.setIcon(QIcon(pixmap))
            else:
                item.setIcon(icons.icon("image", theme.active_palette().text_faint,
                                        24, self.devicePixelRatioF() or 1.0))
            self.list.addItem(item)
            if selected_id and stamp.id == selected_id:
                self.list.setCurrentItem(item)

        has_any = bool(stamps)
        self.list.setVisible(has_any)
        self._hint.setVisible(has_any)
        self._empty.setVisible(not has_any)

    def selected_id(self) -> str | None:
        item = self.list.currentItem()
        return item.data(ID_ROLE) if item is not None else None

    def select(self, stamp_id: str | None) -> None:
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.data(ID_ROLE) == stamp_id:
                self.list.setCurrentItem(item)
                return
        self.list.setCurrentItem(None)

    # ------------------------------------------------------------------
    def _on_item_activated(self, item: QListWidgetItem) -> None:
        stamp_id = item.data(ID_ROLE)
        if stamp_id:
            self.stamp_chosen.emit(stamp_id)

    def _show_menu(self, position: QPoint) -> None:
        item = self.list.itemAt(position)
        if item is None:
            menu = QMenu(self)
            add = menu.addAction(tr("Añadir una imagen…"))
            paste = menu.addAction(tr("Pegar del portapapeles"))
            chosen = menu.exec(self.list.viewport().mapToGlobal(position))
            if chosen is add:
                self.add_requested.emit()
            elif chosen is paste:
                self.paste_requested.emit()
            return

        stamp_id = item.data(ID_ROLE)
        menu = QMenu(self)
        use = menu.addAction(tr("Usar este sello"))
        menu.addSeparator()
        rename = menu.addAction(tr("Renombrar…"))
        duplicate = menu.addAction(tr("Duplicar"))
        menu.addSeparator()
        delete = menu.addAction(tr("Eliminar de la biblioteca"))

        chosen = menu.exec(self.list.viewport().mapToGlobal(position))
        if chosen is use:
            self.stamp_chosen.emit(stamp_id)
        elif chosen is rename:
            name, accepted = QInputDialog.getText(
                self, tr("Renombrar sello"), tr("Nombre:"), text=item.text())
            if accepted and name.strip():
                self.rename_requested.emit(stamp_id, name.strip())
        elif chosen is duplicate:
            self.duplicate_requested.emit(stamp_id)
        elif chosen is delete:
            answer = QMessageBox.question(
                self, tr("Eliminar sello"),
                tr("Se quitará '{0}' de la biblioteca.\nEl archivo original que importaste no se toca.", item.text()),
                QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
                QMessageBox.StandardButton.Cancel)
            if answer == QMessageBox.StandardButton.Yes:
                self.delete_requested.emit(stamp_id)

    # ------------------------------------------------------------------
    def dragEnterEvent(self, event) -> None:              # noqa: N802
        if event.mimeData().hasUrls() or event.mimeData().hasImage():
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:               # noqa: N802
        if event.mimeData().hasUrls() or event.mimeData().hasImage():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:                   # noqa: N802
        data = event.mimeData()
        if data.hasUrls():
            paths = [url.toLocalFile() for url in data.urls() if url.toLocalFile()]
            if paths:
                event.acceptProposedAction()
                self.paths_dropped.emit(paths)
                return
        if data.hasImage():
            event.acceptProposedAction()
            self.paste_requested.emit()
