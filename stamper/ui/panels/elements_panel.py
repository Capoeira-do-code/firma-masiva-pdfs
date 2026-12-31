"""Elementos del PDF. La miniatura, el nombre y la página identifican cada uno."""

from __future__ import annotations

from typing import Sequence

from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QListWidget, QListWidgetItem,
                               QStyle, QStyledItemDelegate, QToolTip, QWidget)

from ...core.models import Element, ElementKind
from ...core.pages import MissingPagePolicy, PageScope
from .. import icons, theme
from ..i18n import tr
from ..widgets import Card, IconButton

ID_ROLE = Qt.ItemDataRole.UserRole + 1
PAGE_ROLE = ID_ROLE + 1
TYPE_ROLE = ID_ROLE + 2
ROW_HEIGHT = 62


class _LayerDelegate(QStyledItemDelegate):
    """Las acciones usan los mismos rectángulos al pintar y al hacer clic."""

    duplicate_clicked = Signal(str)
    delete_clicked = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.thumbnails: dict[str, QPixmap] = {}

    def sizeHint(self, option, index) -> QSize:          # noqa: N802
        return QSize(1, ROW_HEIGHT)

    @staticmethod
    def _rect(option, x, y, width, height):
        row = option.rect
        logical = QRect(row.left() + x, row.top() + y, width, height)
        return QStyle.visualRect(option.direction, row, logical)

    def _actions(self, option):
        width = option.rect.width()
        return (self._rect(option, 2, 15, 30, 32),
                self._rect(option, width - 61, 16, 29, 30),
                self._rect(option, width - 32, 16, 29, 30))

    def paint(self, painter, option, index) -> None:
        p = theme.active_palette()
        row = option.rect
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        active = index.data(Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked.value
        ratio = option.widget.devicePixelRatioF()
        check, copy, delete = self._actions(option)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setPen(Qt.PenStyle.NoPen)
        if selected or hover:
            painter.setBrush(QColor(p.accent_soft if selected else p.surface_alt))
            painter.drawRoundedRect(row.adjusted(0, 2, -1, -2), 8, 8)
        tick = check.adjusted(7, 8, -7, -8)
        painter.setBrush(QColor(p.accent if active else p.surface))
        painter.setPen(QPen(QColor(p.accent if active else p.border_strong), 1))
        painter.drawRoundedRect(tick, 4, 4)
        if active:
            painter.drawPixmap(tick.adjusted(1, 1, -1, -1),
                               icons.pixmap("check", p.accent_text, 14, ratio, 2.5))

        thumb = self._rect(option, 36, 10, 78, 42)
        painter.setPen(QPen(QColor(p.border), 1))
        painter.setBrush(Qt.GlobalColor.white)
        painter.drawRoundedRect(thumb, 5, 5)
        image = self.thumbnails.get(index.data(ID_ROLE))
        if image is None:
            image = icons.pixmap(index.data(TYPE_ROLE), "#555C6A", 18, ratio)
            size = QSize(18, 18)
        else:
            size = image.size().scaled(thumb.width() - 10, thumb.height() - 8,
                                       Qt.AspectRatioMode.KeepAspectRatio)
        target = QRect(0, 0, size.width(), size.height())
        target.moveCenter(thumb.center())
        painter.drawPixmap(target, image)

        flags = Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter
        available = max(1, row.width() - 190)
        name = " ".join((index.data() or "").splitlines())
        font = painter.font()
        font.setPixelSize(13)
        font.setWeight(font.Weight.DemiBold)
        font.setStrikeOut(not active)
        painter.setFont(font)
        painter.setPen(QColor(p.text if active else p.text_faint))
        painter.drawText(self._rect(option, 126, 10, available, 21), flags,
                         QFontMetrics(font).elidedText(name, Qt.TextElideMode.ElideRight, available))
        font.setPixelSize(12)
        font.setWeight(font.Weight.Normal)
        font.setStrikeOut(False)
        painter.setFont(font)
        painter.setPen(QColor(p.text_muted))
        painter.drawText(self._rect(option, 126, 31, available, 20), flags,
                         QFontMetrics(font).elidedText(index.data(PAGE_ROLE), Qt.TextElideMode.ElideRight, available))
        for rect, icon, colour in ((copy, "copy", p.text_muted), (delete, "trash", p.danger)):
            painter.drawPixmap(rect.adjusted(6, 6, -6, -7), icons.pixmap(icon, colour, 17, ratio))
        painter.restore()

    def helpEvent(self, event, view, option, index):                 # noqa: N802
        labels = (tr("Incluir al exportar"), tr("Duplicar"), tr("Eliminar elemento"))
        for rect, text in zip(self._actions(option), labels):
            if rect.contains(event.pos()):
                QToolTip.showText(event.globalPos(), text, view.viewport(), rect)
                return True
        return super().helpEvent(event, view, option, index)

    def editorEvent(self, event, model, option, index) -> bool:      # noqa: N802
        if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                            QEvent.Type.MouseButtonDblClick):
            if event.button() != Qt.MouseButton.LeftButton:
                return False
            point = event.position().toPoint()
            for i, rect in enumerate(self._actions(option)):
                if not rect.contains(point):
                    continue
                if event.type() == QEvent.Type.MouseButtonRelease:
                    if i == 0:
                        role = Qt.ItemDataRole.CheckStateRole
                        checked = index.data(role) == Qt.CheckState.Checked.value
                        model.setData(index, Qt.CheckState.Unchecked if checked
                                      else Qt.CheckState.Checked, role)
                    elif i == 1:
                        self.duplicate_clicked.emit(index.data(ID_ROLE))
                    else:
                        self.delete_clicked.emit(index.data(ID_ROLE))
                return True
            return False
        return super().editorEvent(event, model, option, index)


class ElementsPanel(Card):
    """La fila seleccionada también sirve como cabecera del editor."""

    element_selected = Signal(str)
    element_toggled = Signal(str, bool)
    duplicate_requested = Signal(str)
    delete_requested = Signal(str)
    reorder_requested = Signal(list)
    rename_requested = Signal(str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(tr("En el PDF"), parent, padding=0)
        self.layout().setContentsMargins(14, 8, 14, 8)
        self.setProperty("selection", True)
        self._loading = False
        self._page_count = 0
        self._policy = MissingPagePolicy.SKIP_DOCUMENT
        self._pages = {}

        self.list = QListWidget(self)
        self.list.setAccessibleName(tr("En el PDF"))
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked |
                                  QAbstractItemView.EditTrigger.EditKeyPressed)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setMouseTracking(True)
        self._delegate = _LayerDelegate(self.list)
        self._delegate.duplicate_clicked.connect(self.duplicate_requested.emit)
        self._delegate.delete_clicked.connect(self.delete_requested.emit)
        self.list.setItemDelegate(self._delegate)
        self.list.currentItemChanged.connect(self._on_current_changed)
        self.list.itemClicked.connect(lambda item: self.element_selected.emit(item.data(ID_ROLE)))
        self.list.itemChanged.connect(self._on_item_changed)
        self.list.model().rowsMoved.connect(lambda *_: self._emit_order())
        self.add(self.list)

        self._up = IconButton("arrow-up", tr("Subir una capa"), self, button_size=26, size=14)
        self._down = IconButton("arrow-down", tr("Bajar una capa"), self, button_size=26, size=14)
        self._up.clicked.connect(lambda: self._move(-1))
        self._down.clicked.connect(lambda: self._move(1))
        for button in (self._up, self._down):
            self.add_header_widget(button)
        self._refresh_buttons()

    def set_thumbnail(self, element_id: str, pixmap: QPixmap | None) -> None:
        if pixmap is not None and not pixmap.isNull():
            self._delegate.thumbnails[element_id] = pixmap.scaled(
                180, 90, Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation)
        else:
            self._delegate.thumbnails.pop(element_id, None)
        self.list.viewport().update()

    def _page_label(self, selection):
        if self._page_count:
            result = selection.resolve(self._page_count, self._policy)
            if result.ok:
                return tr("Página {0}", result.index + 1)
        if selection.scope is PageScope.SPECIFIC:
            return tr("Página {0}", selection.page_number)
        return tr(selection.scope.label)

    def set_page_context(self, count: int, policy: MissingPagePolicy) -> None:
        if (count, policy) == (self._page_count, self._policy):
            return
        self._page_count, self._policy = count, policy
        self._loading = True
        try:
            for row in range(self.list.count()):
                item = self.list.item(row)
                page = self._page_label(self._pages[item.data(ID_ROLE)])
                item.setData(PAGE_ROLE, page)
                item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, page)
        finally:
            self._loading = False

    def set_elements(self, elements: Sequence[Element],
                     selected_id: str | None = None) -> None:
        self._loading = True
        self._pages = {el.id: el.pages.copy() for el in elements}
        for key in self._delegate.thumbnails.keys() - self._pages.keys():
            del self._delegate.thumbnails[key]
        # Evitar destruir el editor de nombre, la selección y la posición del
        # desplazamiento al cambiar las propiedades de un elemento.
        order = [self.list.item(i).data(ID_ROLE) for i in range(self.list.count())]
        if order != list(reversed(self._pages)):
            self.list.clear()
        for row, element in enumerate(reversed(elements)):
            item = self.list.item(row)
            if item is None:
                item = QListWidgetItem(self.list)
                item.setData(ID_ROLE, element.id)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable
                              | Qt.ItemFlag.ItemIsEditable)
            item.setText(element.name or tr("Elemento"))
            item.setCheckState(Qt.CheckState.Checked if element.enabled
                               else Qt.CheckState.Unchecked)
            page = self._page_label(element.pages)
            item.setData(PAGE_ROLE, page)
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, page)
            item.setData(TYPE_ROLE, "image" if element.kind is ElementKind.IMAGE else "text")
            item.setToolTip(f"{element.name}\n{element.describe()}")
        self.select(selected_id)
        self._loading = False
        self.list.setFixedHeight(min(3, self.list.count()) * ROW_HEIGHT + 2 * self.list.frameWidth())
        self._header_widget.setVisible(self.list.count() > 1)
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

    def _on_current_changed(self, current: QListWidgetItem | None, _previous) -> None:
        self._refresh_buttons()
        if not self._loading and current is not None:
            self.element_selected.emit(current.data(ID_ROLE))

    def _on_item_changed(self, item: QListWidgetItem) -> None:
        if self._loading:
            return
        element_id = item.data(ID_ROLE)
        if not element_id:
            return
        text = item.text().strip()
        self.element_toggled.emit(element_id, item.checkState() == Qt.CheckState.Checked)
        if text:
            self.rename_requested.emit(element_id, text)

    def _emit_order(self) -> None:
        if not self._loading:
            self.reorder_requested.emit([self.list.item(row).data(ID_ROLE)
                                         for row in reversed(range(self.list.count()))])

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

    def _refresh_buttons(self) -> None:
        row = self.list.currentRow()
        self._up.setEnabled(row > 0)
        self._down.setEnabled(0 <= row < self.list.count() - 1)
