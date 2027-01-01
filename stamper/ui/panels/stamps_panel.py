"""Biblioteca de sellos y firmas.

Rejilla de miniaturas con las firmas guardadas. Acepta imágenes arrastradas y
pegadas del portapapeles, porque recortar una firma y pegarla es más rápido que
guardarla en un archivo y buscarla con un diálogo.

Un doble clic aplica el sello al elemento seleccionado; si no hay ninguno,
crea uno nuevo. También se puede arrastrar una miniatura directamente al punto
del documento donde debe quedar.
"""

from __future__ import annotations

from PySide6.QtCore import QMimeData, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QDrag, QIcon, QImageReader, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QInputDialog, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QStyle,
                               QStyledItemDelegate, QWidget)

from ..i18n import tr
from ...services.stamp_library import Stamp
from .. import icons, theme
from ..widgets import Card, DropZone, IconButton, LabeledButton

ID_ROLE = Qt.ItemDataRole.UserRole + 1
EDITABLE_ROLE = ID_ROLE + 1
THUMB = QSize(104, 56)
LIBRARY_THUMB = QSize(158, 78)
STAMP_MIME_TYPE = "application/x-firma-masiva-stamp-id"


class _StampDelegate(QStyledItemDelegate):
    """El papel siempre es blanco para conservar el contraste de la tinta."""

    def sizeHint(self, option, index) -> QSize:          # noqa: N802
        return self.parent().gridSize()

    def paint(self, painter, option, index) -> None:
        p = theme.active_palette()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        cell = option.rect.adjusted(4, 2, -4, -2)
        height = self.parent().iconSize().height()
        paper = QRect(cell.topLeft(), QSize(cell.width(), height))
        caption = cell.adjusted(0, height + 4, 0, 0)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        border = p.selection if selected else (p.border_strong if hovered else p.border)
        painter.setPen(QPen(QColor(border), 2 if selected else 1))
        painter.setBrush(Qt.GlobalColor.white)
        painter.drawRoundedRect(paper, 5, 5)
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        if icon:
            icon.paint(painter, paper.adjusted(6, 5, -6, -5))
        painter.setPen(QColor(p.handle if selected else p.text_muted))
        name = " ".join((index.data() or "").splitlines())
        editable = index.data(EDITABLE_ROLE)
        text = option.fontMetrics.elidedText(
            name, Qt.TextElideMode.ElideRight, caption.width() - (17 if editable else 0))
        if editable:
            width = option.fontMetrics.horizontalAdvance(text) + 17
            group = QRect(caption)
            group.setWidth(width)
            group.moveCenter(caption.center())
            pencil = QRect(group.left(), group.center().y() - 6, 12, 12)
            painter.drawPixmap(QStyle.visualRect(option.direction, group, pencil).topLeft(),
                               icons.pixmap("pencil", p.handle if selected else p.text_muted,
                                            12, painter.device().devicePixelRatioF()))
            caption = QStyle.visualRect(option.direction, group, group.adjusted(17, 0, 0, 0))
        painter.drawText(caption, Qt.AlignmentFlag.AlignCenter, text)
        painter.restore()


class _StampList(QListWidget):
    """Lista que permite llevar un sello de la biblioteca al lienzo."""

    max_rows = 2

    def update_grid(self) -> None:
        """Ajusta el alto al número de filas disponibles."""
        thumb = self.iconSize()
        columns = max(1, self.contentsRect().width() // thumb.width())
        rows = max(1, (self.count() + columns - 1) // columns)
        # IconMode reserva espacio para la barra automática incluso sin
        # desplazamiento y salta de línea al tocar el borde exacto.
        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn if rows > self.max_rows
            else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        width = self.maximumViewportSize().width() - 1
        height = thumb.height() + self.fontMetrics().height() + 10
        cell = QSize(max(1, width // columns), height)
        if cell != self.gridSize():
            self.setGridSize(cell)
        self.setFixedHeight(min(self.max_rows, rows) * height + 2 * self.frameWidth())

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.update_grid()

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
    edit_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(tr("Sellos y firmas"), parent, padding=16, spacing=10)
        self.setAcceptDrops(True)
        self._standalone = False

        self._add = IconButton("plus", tr("Añadir una imagen a la biblioteca"), self,
                               button_size=28, size=17)
        self._add.clicked.connect(self.add_requested.emit)
        self._paste = IconButton("clipboard", tr("Pegar una imagen del portapapeles (Ctrl+V)"),
                                 self, button_size=28, size=16)
        self._paste.clicked.connect(self.paste_requested.emit)
        self.header.setSpacing(2)
        self.add_header_widget(self._paste)
        self.add_header_widget(self._add)

        self.list = _StampList(self)
        self.list.setAccessibleName(tr("Sellos y firmas"))
        self.list.setViewMode(QListWidget.ViewMode.IconMode)
        self.list.setIconSize(THUMB)
        self.list.setItemDelegate(_StampDelegate(self.list))
        self.list.setUniformItemSizes(True)
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setMovement(QListWidget.Movement.Static)
        self.list.setDragEnabled(True)
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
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
        self._empty.setStyleSheet("QWidget#DropZone { border-radius: 5px; }")
        self._empty.clicked.connect(self.add_requested.emit)
        self._empty.files_dropped.connect(self.paths_dropped.emit)
        self.add(self._empty)

        self.use_button = LabeledButton("plus", tr("Añadir al documento"), self)
        self.use_button.setEnabled(False)
        self.use_button.clicked.connect(self._use_selected)
        self.add(self.use_button)
        self.edit_button = LabeledButton("pencil", tr("Editar firma"), self)
        self.edit_button.clicked.connect(self._edit_selected)
        self.list.currentItemChanged.connect(self._update_actions)
        self.import_button = LabeledButton("arrow-down", tr("Importar firmas…"), self)
        self.import_button.setObjectName("Ghost")
        self.import_button.clicked.connect(self.import_requested.emit)
        actions = QHBoxLayout()
        actions.setSpacing(6)
        actions.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        for button in (self.edit_button, self.import_button):
            button.setAccessibleName(button.text())
            button.setToolTip(button.text())
            button.setMinimumWidth(40)
            actions.addWidget(button)
        self.body.addLayout(actions)

        self.set_stamps([])
        self.set_collapsible(False)

    def set_standalone(self, enabled: bool) -> None:
        """En portada se ven más firmas y el destino aún no está abierto."""
        self._standalone = enabled
        self.use_button.setVisible(not enabled and bool(self.list.count()))
        self._collapse_button.setVisible(not enabled)
        self._header_widget.blockSignals(enabled)
        self._header_widget.setCursor(Qt.CursorShape.ArrowCursor if enabled
                                      else Qt.CursorShape.PointingHandCursor)
        self._header_widget.setToolTip(
            "" if enabled else tr("Haz clic para desplegar o comprimir esta sección"))
        self.set_collapsed(False)
        self.list.max_rows = 3 if enabled else 2
        self.list.setIconSize(LIBRARY_THUMB if enabled else THUMB)
        self.list.setDragEnabled(not enabled)
        self.list.update_grid()

    def set_stamps(self, stamps: list[Stamp], selected_id: str | None = None) -> None:
        self.list.clear()
        for stamp in stamps:
            item = QListWidgetItem(stamp.name)
            item.setData(ID_ROLE, stamp.id)
            item.setData(EDITABLE_ROLE, stamp.editable)
            info = f"{stamp.name}\n{stamp.describe()}"
            if not self._standalone:
                info += "\n" + tr("Doble clic para colocar · También puedes arrastrar al documento.")
            item.setToolTip(info)
            # Una miniatura por sello, incluso con fotografías grandes.
            reader = QImageReader(str(stamp.path()))
            size = reader.size()
            if size.isValid():
                reader.setScaledSize(size.scaled(self.list.iconSize() * 2, Qt.AspectRatioMode.KeepAspectRatio))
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
        self.use_button.setVisible(has_any and not self._standalone)
        self.edit_button.setVisible(any(stamp.editable for stamp in stamps))
        self._fit_actions()
        self._update_actions()
        self.list.update_grid()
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
    def _use_selected(self) -> None:
        stamp_id = self.selected_id()
        if stamp_id:
            self.stamp_chosen.emit(stamp_id)

    def _update_actions(self) -> None:
        item = self.list.currentItem()
        self.use_button.setEnabled(item is not None)
        self.edit_button.setEnabled(item is not None and bool(item.data(EDITABLE_ROLE)))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit_actions()

    def _fit_actions(self) -> None:
        # En el inspector estrecho se conserva el nombre de la acción de edición.
        available = self.width() - 40
        edit, load = self.edit_button, self.import_button
        total = sum(button.fontMetrics().horizontalAdvance(button.accessibleName()) + 50
                    for button in (edit, load) if not button.isHidden())
        compact = total > available and not edit.isHidden()
        load.setText("" if compact else load.accessibleName())
        edit.setText(edit.fontMetrics().elidedText(
            edit.accessibleName(), Qt.TextElideMode.ElideRight, max(1, available - 96)))

    def _edit_selected(self) -> None:
        item = self.list.currentItem()
        if item is not None and item.data(EDITABLE_ROLE):
            self.edit_requested.emit(item.data(ID_ROLE))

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
        edit = menu.addAction(tr("Editar firma")) if item.data(EDITABLE_ROLE) else None
        menu.addSeparator()
        rename = menu.addAction(tr("Renombrar…"))
        duplicate = menu.addAction(tr("Duplicar"))
        menu.addSeparator()
        delete = menu.addAction(tr("Eliminar de la biblioteca"))

        chosen = menu.exec(self.list.viewport().mapToGlobal(position))
        if chosen is use:
            self.stamp_chosen.emit(stamp_id)
        elif edit is not None and chosen is edit:
            self.edit_requested.emit(stamp_id)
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
