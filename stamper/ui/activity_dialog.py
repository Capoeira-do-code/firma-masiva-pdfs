"""Registro e incidencias con búsqueda, filtros y copia del detalle completo."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from pathlib import Path
import re

from PySide6.QtCore import QAbstractListModel, QModelIndex, QRect, QSize, Qt, QSignalBlocker
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QGuiApplication, QKeySequence,
                           QPainter, QShortcut)
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout,
                               QListView, QMessageBox, QPlainTextEdit, QStyle,
                               QStyledItemDelegate, QVBoxLayout, QWidget)

from ..core.batch import BatchReport, ItemStatus
from ..services.log import ActivityLog
from . import icons, theme
from .controls import SearchField
from .i18n import fold, tr
from .theme import Space
from .widgets import Badge, Card, DialogHeader, FileNameLabel, Hint, LabeledButton
from .window_chrome import ToolDialog

# La etiqueta se guarda en español aunque la aplicación cambie de idioma.
_TAGS = {
    "ERROR": ("Error", "close", "danger"),
    "AVISO": ("Aviso", "alert", "warning"),
    "OMITIDO": ("Omitido", "arrow-right", "warning"),
    "OK": ("Completado", "check", "success"),
    "INFO": ("Registro", "info", "handle"),
}
_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)  (\w+) +(.+)$")


@dataclass(frozen=True)
class _Entry:
    tag: str
    title: str
    detail: str
    original: str

    @classmethod
    def from_log(cls, line: str) -> _Entry:
        match = _LINE.match(line)
        if not match:
            return cls("INFO", line, "", line)
        date, tag, text = match.groups()
        if tag not in _TAGS:
            return cls("INFO", line, date, line)
        title, detail = text, date
        if tag != "INFO":
            parts = re.split(r"(?<=\.pdf)(?:  +|: | -> )", text, 1, flags=re.IGNORECASE)
            if len(parts) == 2:
                title, message = parts
                detail = f"{date}   ·   {message}"
        return cls(tag, title, detail, line)

    @property
    def label(self) -> str:
        return tr(_TAGS[self.tag][0])


class _ActivityModel(QAbstractListModel):
    """Solo se dibujan las filas visibles, incluso con miles de entradas."""

    def __init__(self, parent):
        super().__init__(parent)
        self.entries = []
        self.visible = []

    def filter(self, text: str, tag: str) -> None:
        term = fold(text.strip())
        self.beginResetModel()
        self.visible = [e for e in self.entries if (not tag or tag == e.tag)
                        and (not term or term in fold(e.original + " " + e.label))]
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self.visible)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        entry = self.visible[index.row()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return f"{entry.label} · {entry.title} {entry.detail}"
        if role == Qt.ItemDataRole.UserRole:
            return entry
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"<qt>{escape(entry.original)}</qt>"
        return None


class _ActivityDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):  # noqa: N802
        return QSize(1, 62)

    def paint(self, painter, option, index):
        entry = index.data(Qt.ItemDataRole.UserRole)
        p = theme.active_palette()
        _, symbol, role = _TAGS[entry.tag]
        ink = getattr(p, role)
        row = option.rect

        def box(x, y, width, height):
            rect = QRect(row.left() + x, row.top() + y, width, height)
            return QStyle.visualRect(option.direction, row, rect)

        painter.save()
        painter.setClipRect(row)
        painter.setLayoutDirection(option.direction)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        if option.state & (QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver):
            selected = option.state & QStyle.StateFlag.State_Selected
            painter.setBrush(QColor(p.accent_soft if selected else p.surface_alt))
            painter.drawRoundedRect(row.adjusted(0, 1, 0, -1), 10, 10)
        painter.setBrush(theme.with_alpha(ink, .12))
        painter.drawEllipse(box(12, 14, 34, 34))
        mark = icons.pixmap(symbol, ink, 18, painter.device().devicePixelRatioF(), 2.2)
        painter.drawPixmap(box(20, 22, 18, 18).topLeft(), mark)
        font = QFont(option.font)
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.DemiBold)
        metrics = QFontMetrics(font)
        width = min(metrics.horizontalAdvance(entry.label) + 18, row.width() // 3)
        tag = box(row.width() - width - 12, 20, width, 22)
        painter.drawRoundedRect(tag, 7, 7)
        painter.setFont(font)
        painter.setPen(QColor(ink))
        painter.drawText(tag, Qt.AlignmentFlag.AlignCenter,
                         metrics.elidedText(entry.label, Qt.TextElideMode.ElideRight, width - 6))
        area = row.width() - width - 84
        for title, text, y in ((True, entry.title, 10), (False, entry.detail, 31)):
            font.setPixelSize(14 if title else 12)
            font.setWeight(QFont.Weight.DemiBold if title else QFont.Weight.Normal)
            painter.setFont(font)
            painter.setPen(QColor(p.text if title else p.text_muted))
            line = QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, area)
            painter.drawText(box(58, y, area, 20), Qt.AlignVCenter | Qt.AlignLeading, line)
        painter.restore()


class _ActivityDialog(ToolDialog):
    def __init__(self, title: str, symbol: str, subtitle: str, parent: QWidget | None):
        super().__init__(title, parent)
        screen = self.screen().availableGeometry()
        self.resize(min(790, screen.width() - 48), min(596, screen.height() - 64))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(Space.XL, self.top_margin, Space.XL, Space.XL)
        outer.setSpacing(Space.LG)
        header = DialogHeader(symbol, title, subtitle)
        self.count = Badge()
        header.row.addWidget(self.count, 0, Qt.AlignmentFlag.AlignVCenter)
        outer.addWidget(header)
        content = Card(spacing=Space.MD)
        outer.addWidget(content, 1)
        tools = QHBoxLayout()
        self.search = SearchField()
        self.search.setAccessibleName(title)
        self.search.setPlaceholderText(tr("Detalle") + "…")
        self.search.textChanged.connect(self._filter)
        QShortcut(QKeySequence.StandardKey.Find, self, self.search.setFocus)
        tools.addWidget(self.search, 1)
        self.kind = QComboBox()
        self.kind.setAccessibleName(tr("Tipo"))
        self.kind.setMinimumHeight(38)
        self.kind.setMinimumWidth(152)
        self.kind.currentIndexChanged.connect(self._filter)
        tools.addWidget(self.kind)
        content.add_layout(tools)

        self.model = _ActivityModel(self)
        self.list = QListView()
        self.list.setModel(self.model)
        self.list.setAccessibleName(title)
        self.list.setUniformItemSizes(True)
        self.list.setItemDelegate(_ActivityDelegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.selectionModel().selectionChanged.connect(self._select)
        QShortcut(QKeySequence.StandardKey.Copy, self.list, self._copy_selected,
                  context=Qt.ShortcutContext.WidgetShortcut)
        content.body.addWidget(self.list, 1)
        self.empty = Hint(tr("Sin resultados"))
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        content.body.addWidget(self.empty, 1)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setAccessibleName(tr("Detalle"))
        self.detail.setFixedHeight(68)
        content.add(self.detail)
        self.actions = QHBoxLayout()
        outer.addLayout(self.actions)
        self.close_button = LabeledButton("", tr("Cerrar"))
        self.close_button.setMinimumWidth(92)
        self.close_button.clicked.connect(self.accept)
        self.close_button.setDefault(True)
        self.actions.addStretch()
        self.actions.addWidget(self.close_button)

    def _set_entries(self, entries):
        self.model.entries = entries
        previous = self.kind.currentData()
        with QSignalBlocker(self.kind):
            self.kind.clear()
            self.kind.addItem(tr("Tipo") + f"  ·  {len(entries)}", "")
            for key, (label, _, _) in _TAGS.items():
                count = sum(e.tag == key for e in entries)
                if count:
                    self.kind.addItem(f"{tr(label)}  ·  {count}", key)
            self.kind.setCurrentIndex(max(0, self.kind.findData(previous)))
        self.kind.setEnabled(bool(entries))
        self._filter()

    def _filter(self):
        self.model.filter(self.search.text(), self.kind.currentData())
        n = self.model.rowCount()
        self.count.set_state(str(n), "accent")
        self.empty.setVisible(not n)
        self.list.setVisible(bool(n))
        self.detail.clear()
        self.detail.hide()
        self.list.scrollToTop()

    def _selected_text(self):
        rows = sorted(self.list.selectedIndexes(), key=lambda i: i.row())
        return "\n".join(self.model.visible[i.row()].original for i in rows)

    def _select(self):
        text = self._selected_text()
        self.detail.setPlainText(text.replace("\t", "   ·   "))
        self.detail.setVisible(bool(text))

    def _copy_selected(self):
        text = self._selected_text()
        if text:
            QGuiApplication.clipboard().setText(text)


class LogDialog(_ActivityDialog):
    def __init__(self, log: ActivityLog, parent: QWidget | None = None):
        super().__init__(tr("Registro de actividad"), "list", "", parent)
        self._log = log
        location = FileNameLabel()
        location.setStyleSheet("")
        location.setObjectName("Hint")
        location.set_name(str(log.path))
        location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.layout().insertWidget(1, location)
        self.search.setPlaceholderText(f"{tr('Fecha y hora')}  ·  {tr('Detalle')}")
        refresh = LabeledButton("refresh", tr("Actualizar"))
        refresh.clicked.connect(self.reload)
        export = LabeledButton("save", tr("Exportar…"))
        export.clicked.connect(self._export)
        clear = LabeledButton("trash", tr("Vaciar"), danger=True)
        clear.clicked.connect(self._clear)
        for index, button in enumerate((refresh, export, clear)):
            self.actions.insertWidget(index, button)
        self.reload()

    def reload(self):
        lines = self._log.read().splitlines() if self._log.size() else []
        self._set_entries([_Entry.from_log(line) for line in reversed(lines) if line.strip()])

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


class ErrorsDialog(_ActivityDialog):
    def __init__(self, report: BatchReport, parent: QWidget | None = None):
        entries = []
        for result in report.results:
            if result.status is ItemStatus.ERROR:
                tag = "ERROR"
            elif result.status is ItemStatus.SKIPPED:
                tag = "OMITIDO"
            elif result.warnings:
                tag = "AVISO"
            else:
                continue
            detail = " ".join(filter(None, [result.message, *result.warnings]))
            label = tr(_TAGS[tag][0])
            entries.append(_Entry(tag, result.source.name, detail,
                                  f"{label}\t{result.source}\t{detail}"))
        entries.sort(key=lambda e: ("ERROR", "OMITIDO", "AVISO").index(e.tag))
        super().__init__(tr("Documentos con incidencias"), "alert", tr(
            "{0} de {1} documentos necesitan atención. El resto se ha generado correctamente.",
            len(entries), report.total), parent)
        self.search.setPlaceholderText(f"{tr('Documento')}  ·  {tr('Detalle')}")
        self._set_entries(entries)
        copy = LabeledButton("copy", tr("Copiar el detalle"))
        copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(
            "\n".join(entry.original for entry in self.model.entries)))
        self.actions.insertWidget(0, copy)
