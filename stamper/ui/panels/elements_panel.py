"""Panel de elementos: las capas que se estampan.

Cada fila es un elemento con su casilla de activación. El orden de la lista es el
orden de dibujado (el último queda encima), y se puede cambiar con los botones de
subir y bajar o arrastrando.

La casilla permite montar una plantilla con varias variantes y activar solo las
que hagan falta ese día, sin borrar nada.
"""

from __future__ import annotations

from typing import Sequence

from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QListWidget,
                               QListWidgetItem, QStyledItemDelegate,
                               QStyleOptionViewItem, QWidget)

from ...core.models import Element, ElementKind
from .. import icons, theme
from ..theme import Space
from ..widgets import Card, Hint, IconButton, LabeledButton

ID_ROLE = Qt.ItemDataRole.UserRole + 1


class _LayerDelegate(QStyledItemDelegate):
    """Dibuja las acciones de cada capa y convierte sus clics en señales."""

    duplicate_clicked = Signal(str)
    delete_clicked = Signal(str)
    ACTION_WIDTH = 58

    def sizeHint(self, option, index) -> QSize:              # noqa: N802
        hint = super().sizeHint(option, index)
        return QSize(hint.width(), max(hint.height(), 34))

    @classmethod
    def _action_rects(cls, rect: QRect) -> tuple[QRect, QRect]:
        y = rect.center().y() - 11
        return (QRect(rect.right() - 51, y, 22, 22),
                QRect(rect.right() - 25, y, 22, 22))

    def paint(self, painter, option, index) -> None:
        content = QStyleOptionViewItem(option)
        content.rect = option.rect.adjusted(0, 0, -self.ACTION_WIDTH, 0)
        super().paint(painter, content, index)

        copy_rect, delete_rect = self._action_rects(option.rect)
        palette = theme.active_palette()
        ratio = (option.widget.devicePixelRatioF()
                 if option.widget is not None else 1.0)
        painter.drawPixmap(copy_rect, icons.pixmap(
            "copy", palette.text_muted, 14, ratio))
        painter.drawPixmap(delete_rect, icons.pixmap(
            "trash", palette.danger, 14, ratio))

    def editorEvent(self, event, model, option, index) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.MouseButtonRelease:
            copy_rect, delete_rect = self._action_rects(option.rect)
            point = event.position().toPoint()
            element_id = index.data(ID_ROLE)
            if element_id and copy_rect.contains(point):
                self.duplicate_clicked.emit(element_id)
                return True
            if element_id and delete_rect.contains(point):
                self.delete_clicked.emit(element_id)
                return True
        return super().editorEvent(event, model, option, index)


class ElementsPanel(Card):
    """Lista de capas con sus acciones."""

    element_selected = Signal(str)
    element_toggled = Signal(str, bool)
    add_image_requested = Signal()
    add_text_requested = Signal()
    duplicate_requested = Signal(str)
    delete_requested = Signal(str)
    reorder_requested = Signal(list)
    rename_requested = Signal(str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Capas del documento", parent)
        self._loading = False

        self._add_image = IconButton("image", "Añadir una imagen de firma o sello",
                                     self, button_size=26, size=15)
        self._add_image.clicked.connect(self.add_image_requested.emit)
        self._add_text = IconButton("text", "Añadir un texto o una fecha",
                                    self, button_size=26, size=15)
        self._add_text.clicked.connect(self.add_text_requested.emit)
        self.add_header_widget(self._add_image)
        self.add_header_widget(self._add_text)

        self.list = QListWidget(self)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked)
        self._delegate = _LayerDelegate(self.list)
        self._delegate.duplicate_clicked.connect(self.duplicate_requested.emit)
        self._delegate.delete_clicked.connect(self.delete_requested.emit)
        self.list.setItemDelegate(self._delegate)
        self.list.setMaximumHeight(150)
        self.list.setMinimumHeight(56)
        self.list.currentItemChanged.connect(self._on_current_changed)
        self.list.itemChanged.connect(self._on_item_changed)
        self.list.model().rowsMoved.connect(lambda *_: self._emit_order())
        self.add(self.list)

        self._empty_hint = Hint("Añade una firma o un texto para empezar.")
        self.add(self._empty_hint)

        actions = QHBoxLayout()
        actions.setSpacing(Space.XS)
        self._up = IconButton("arrow-up", "Subir una capa", self, button_size=26, size=14)
        self._down = IconButton("arrow-down", "Bajar una capa", self, button_size=26, size=14)
        self._up.clicked.connect(lambda: self._move(-1))
        self._down.clicked.connect(lambda: self._move(1))
        for button in (self._up, self._down):
            actions.addWidget(button)
        actions.addWidget(Hint("Arrastra para ordenar · acciones en cada capa"))
        actions.addStretch(1)
        self.add_layout(actions)

        self._new_image = LabeledButton("image", "Firma o sello", self)
        self._new_image.clicked.connect(self.add_image_requested.emit)
        self._new_text = LabeledButton("text", "Texto o fecha", self)
        self._new_text.clicked.connect(self.add_text_requested.emit)
        buttons = QHBoxLayout()
        buttons.setSpacing(Space.XS)
        buttons.addWidget(self._new_image, 1)
        buttons.addWidget(self._new_text, 1)
        self.add_layout(buttons)

        self._refresh_buttons()

    # ------------------------------------------------------------------
    def set_elements(self, elements: Sequence[Element],
                     selected_id: str | None = None) -> None:
        """Rellena la lista. La capa superior se muestra arriba."""
        self._loading = True
        self.list.clear()
        # El orden de dibujado pone el último encima; en la lista resulta más
        # natural ver la capa de arriba en la primera fila.
        for element in reversed(list(elements)):
            item = QListWidgetItem(element.name or "Elemento")
            item.setData(ID_ROLE, element.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable
                          | Qt.ItemFlag.ItemIsEditable)
            item.setCheckState(Qt.CheckState.Checked if element.enabled
                               else Qt.CheckState.Unchecked)
            item.setToolTip(f"{element.name}\n{element.describe()}\n"
                            f"{element.pages.describe()}")
            ratio = self.devicePixelRatioF() or 1.0
            colour = theme.active_palette().text_muted
            name = "image" if element.kind is ElementKind.IMAGE else "text"
            item.setIcon(icons.icon(name, colour, 14, ratio))
            self.list.addItem(item)
            if selected_id and element.id == selected_id:
                self.list.setCurrentItem(item)
        if selected_id is None and self.list.count():
            self.list.setCurrentRow(0)
        self._loading = False
        self._empty_hint.setVisible(self.list.count() == 0)
        self.list.setVisible(self.list.count() > 0)
        self._refresh_buttons()

    def selected_id(self) -> str | None:
        item = self.list.currentItem()
        return item.data(ID_ROLE) if item is not None else None

    def select(self, element_id: str | None) -> None:
        if element_id is None:
            self.list.setCurrentItem(None)
            return
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.data(ID_ROLE) == element_id:
                self.list.setCurrentItem(item)
                return

    # ------------------------------------------------------------------
    def _on_current_changed(self, current: QListWidgetItem | None, _previous) -> None:
        self._refresh_buttons()
        if self._loading or current is None:
            return
        self.element_selected.emit(current.data(ID_ROLE))

    def _on_item_changed(self, item: QListWidgetItem) -> None:
        if self._loading:
            return
        element_id = item.data(ID_ROLE)
        if not element_id:
            return
        self.element_toggled.emit(element_id,
                                  item.checkState() == Qt.CheckState.Checked)
        text = item.text().strip()
        if text:
            self.rename_requested.emit(element_id, text)

    def _emit_order(self) -> None:
        if self._loading:
            return
        # Se devuelve en orden de dibujado, invirtiendo la vista.
        ids = [self.list.item(row).data(ID_ROLE)
               for row in range(self.list.count())]
        self.reorder_requested.emit(list(reversed([i for i in ids if i])))

    def _move(self, offset: int) -> None:
        row = self.list.currentRow()
        target = row + offset
        if row < 0 or not (0 <= target < self.list.count()):
            return
        self._loading = True
        item = self.list.takeItem(row)
        self.list.insertItem(target, item)
        self.list.setCurrentItem(item)
        self._loading = False
        self._emit_order()
        self._refresh_buttons()

    def _on_duplicate(self) -> None:
        element_id = self.selected_id()
        if element_id:
            self.duplicate_requested.emit(element_id)

    def _on_delete(self) -> None:
        element_id = self.selected_id()
        if element_id:
            self.delete_requested.emit(element_id)

    def _refresh_buttons(self) -> None:
        row = self.list.currentRow()
        has = row >= 0
        self._up.setEnabled(has and row > 0)
        self._down.setEnabled(has and row < self.list.count() - 1)
