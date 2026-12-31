"""Lista de documentos: modelo de datos y dibujado de las filas.

Se usa un modelo propio en lugar de ``QListWidget`` porque la lista tiene que
aguantar mil archivos sin pestanear: los metadatos (número de páginas) llegan
poco a poco desde un hilo de fondo y solo se repinta la fila que cambia.

El dibujado es un delegado a medida. Una fila muestra nombre, páginas, tamaño y
estado, y es más legible en dos líneas con una etiqueta de color que en cuatro
columnas apretadas dentro de un panel de 300 px.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

from PySide6.QtCore import (QAbstractListModel, QModelIndex, QRect, QSize, Qt,
                            Signal)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem

from .i18n import tr
from ..core.batch import ItemStatus
from ..core.pdf_engine import DocumentInfo
from ..core.units import describe_page_size
from . import icons, theme
from .theme import Radius

ROW_HEIGHT = 54
PAD_X = 10
ICON_SIZE = 16


def human_size(size: int) -> str:
    """Tamaño de archivo en unidades que la gente lee de un vistazo."""
    value = float(max(size, 0))
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}".replace(".0 ", " ")
        value /= 1024
    return f"{value:.1f} GB"


@dataclass(slots=True)
class DocumentEntry:
    """Una fila de la lista."""

    path: Path
    info: DocumentInfo | None = None
    status: ItemStatus = ItemStatus.PENDING
    message: str = ""
    destination: Path | None = None
    warnings: list[str] = field(default_factory=list)
    metadata_error: str = ""

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def key(self) -> str:
        return os.path.normcase(str(self.path))

    @property
    def page_count(self) -> int:
        return self.info.page_count if self.info else 0

    def subtitle(self) -> str:
        """Segunda línea: páginas, tamaño y tamaño de página."""
        if self.metadata_error:
            return self.metadata_error
        if self.info is None:
            return tr("Leyendo…")
        pages = tr("{0} pag.", self.info.page_count) if self.info.page_count != 1 else tr("1 pag.")
        parts = [pages, human_size(self.info.file_size)]
        if self.info.pages:
            first = self.info.pages[0]
            parts.append(describe_page_size(first.width, first.height))
            if first.rotation:
                parts.append(f"{first.rotation}°")
        return "  ·  ".join(parts)

    def status_text(self) -> str:
        if self.status is ItemStatus.PENDING and self.metadata_error:
            return tr("Error")
        return tr(self.status.label)

    def status_kind(self) -> str:
        if self.metadata_error and self.status is ItemStatus.PENDING:
            return "danger"
        return {
            ItemStatus.PENDING: "neutral",
            ItemStatus.RUNNING: "accent",
            ItemStatus.DONE: "success",
            ItemStatus.SKIPPED: "warning",
            ItemStatus.ERROR: "danger",
        }[self.status]

    def is_usable(self) -> bool:
        """Si el documento se puede previsualizar y procesar."""
        return self.info is not None and not self.metadata_error


class DocumentsModel(QAbstractListModel):
    """Modelo de la cola de documentos."""

    ENTRY_ROLE = Qt.ItemDataRole.UserRole + 1
    countChanged = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._entries: list[DocumentEntry] = []
        self._rows: dict[str, int] = {}
        self._pages = 0
        self._usable = 0
        self._pending = 0
        self._counts = dict.fromkeys(ItemStatus, 0)

    # ------------------------------------------------------------------
    # API de Qt
    # ------------------------------------------------------------------
    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:   # noqa: N802
        return 0 if parent.isValid() else len(self._entries)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._entries)):
            return None
        entry = self._entries[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return entry.name
        if role == self.ENTRY_ROLE:
            return entry
        if role == Qt.ItemDataRole.ToolTipRole:
            lines = [str(entry.path), entry.subtitle()]
            if entry.message:
                lines.append(entry.message)
            lines.extend(entry.warnings)
            if entry.destination:
                lines.append(tr("Resultado: {0}", entry.destination))
            return "\n".join(line for line in lines if line)
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return (Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)

    # ------------------------------------------------------------------
    # Acceso
    # ------------------------------------------------------------------
    @property
    def entries(self) -> list[DocumentEntry]:
        return list(self._entries)

    def entry(self, row: int) -> DocumentEntry | None:
        if 0 <= row < len(self._entries):
            return self._entries[row]
        return None

    def paths(self) -> list[Path]:
        return [entry.path for entry in self._entries]

    def usable_paths(self) -> list[Path]:
        return [e.path for e in self._entries if e.is_usable()]

    def row_of(self, path: Path) -> int:
        return self._rows.get(os.path.normcase(str(path)), -1)

    @property
    def usable_count(self) -> int:
        return self._usable

    @property
    def pending_count(self) -> int:
        return self._pending

    def batch_index(self, entry: DocumentEntry | None) -> int:
        if entry is None:
            return 1
        row = self.row_of(entry.path)
        if self._usable == len(self._entries):
            return max(1, row + 1)
        return 1 + sum(e.is_usable() for e in self._entries[:max(row, 0)])

    def pending_metadata(self) -> list[Path]:
        return [e.path for e in self._entries
                if e.info is None and not e.metadata_error]

    def total_pages(self) -> int:
        return self._pages

    # ------------------------------------------------------------------
    # Modificación
    # ------------------------------------------------------------------
    def add_paths(self, paths: Iterable[Path]) -> list[Path]:
        """Añade documentos evitando duplicados. Devuelve los realmente añadidos."""
        fresh: list[DocumentEntry] = []
        for raw in paths:
            path = Path(raw)
            key = os.path.normcase(str(path))
            if key in self._rows:
                continue
            self._rows[key] = len(self._entries) + len(fresh)
            fresh.append(DocumentEntry(path))
        if not fresh:
            return []
        start = len(self._entries)
        self.beginInsertRows(QModelIndex(), start, start + len(fresh) - 1)
        self._entries.extend(fresh)
        self._counts[ItemStatus.PENDING] += len(fresh)
        self._pending += len(fresh)
        self.endInsertRows()
        self.countChanged.emit(len(self._entries))
        return [entry.path for entry in fresh]

    def remove_rows(self, rows: Sequence[int]) -> None:
        for row in sorted({r for r in rows if 0 <= r < len(self._entries)},
                          reverse=True):
            self.beginRemoveRows(QModelIndex(), row, row)
            entry = self._entries.pop(row)
            del self._rows[entry.key]
            self._pages -= entry.page_count
            self._usable -= int(entry.is_usable())
            self._pending -= int(entry.info is None and not entry.metadata_error)
            self._counts[entry.status] -= 1
            self.endRemoveRows()
        self._rows = {entry.key: i for i, entry in enumerate(self._entries)}
        self.countChanged.emit(len(self._entries))

    def clear(self) -> None:
        if not self._entries:
            return
        self.beginResetModel()
        self._entries.clear()
        self._rows.clear()
        self._pages = self._pending = self._usable = 0
        self._counts = dict.fromkeys(ItemStatus, 0)
        self.endResetModel()
        self.countChanged.emit(0)

    def _touch(self, row: int) -> None:
        index = self.index(row, 0)
        self.dataChanged.emit(index, index)

    def set_metadata(self, path: Path, info: DocumentInfo | None,
                     error: str | None = None) -> None:
        row = self.row_of(path)
        if row < 0:
            return
        entry = self._entries[row]
        self._pages -= entry.page_count
        self._usable -= int(entry.is_usable())
        self._pending -= int(entry.info is None and not entry.metadata_error)
        entry.info = info
        entry.metadata_error = error or ""
        self._pages += entry.page_count
        self._usable += int(entry.is_usable())
        self._pending += int(entry.info is None and not entry.metadata_error)
        self._touch(row)

    def set_status(self, path: Path, status: ItemStatus, *, message: str = "",
                   destination: Path | None = None,
                   warnings: Sequence[str] | None = None) -> None:
        row = self.row_of(path)
        if row < 0:
            return
        entry = self._entries[row]
        self._counts[entry.status] -= 1
        self._counts[status] += 1
        entry.status = status
        entry.message = message
        entry.destination = destination
        entry.warnings = list(warnings or [])
        self._touch(row)

    def reset_statuses(self) -> None:
        """Vuelve todo a Pendiente, conservando los metadatos ya leídos."""
        if not self._entries:
            return
        self._counts = dict.fromkeys(ItemStatus, 0)
        self._counts[ItemStatus.PENDING] = len(self._entries)
        for entry in self._entries:
            entry.status = ItemStatus.PENDING
            entry.message = ""
            entry.destination = None
            entry.warnings = []
        self.dataChanged.emit(self.index(0, 0),
                              self.index(len(self._entries) - 1, 0))

    def status_counts(self) -> dict[ItemStatus, int]:
        return self._counts.copy()


class DocumentDelegate(QStyledItemDelegate):
    """Dibuja una fila: nombre, detalle y etiqueta de estado."""

    def sizeHint(self, option: QStyleOptionViewItem,      # noqa: N802
                 index: QModelIndex) -> QSize:
        return QSize(1, ROW_HEIGHT)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem,
              index: QModelIndex) -> None:
        entry: DocumentEntry | None = index.data(DocumentsModel.ENTRY_ROLE)
        if entry is None:
            return
        p = theme.active_palette()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = option.rect.adjusted(4, 2, -4, -2)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        if selected:
            painter.setBrush(QColor(p.accent_soft))
            painter.setPen(QPen(QColor(p.accent), 1))
            painter.drawRoundedRect(rect, Radius.MD, Radius.MD)
        elif hovered:
            painter.setBrush(QColor(p.surface_alt))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, Radius.MD, Radius.MD)

        ratio = option.widget.devicePixelRatioF() if option.widget else 1.0

        # Icono del documento, con color según estado.
        icon_colour = {
            "success": p.success, "danger": p.danger, "warning": p.warning,
            "accent": p.accent, "neutral": p.text_faint,
        }[entry.status_kind()]
        icon_rect = QRect(rect.left() + PAD_X,
                          rect.top() + (rect.height() - ICON_SIZE) // 2,
                          ICON_SIZE, ICON_SIZE)
        painter.drawPixmap(icon_rect,
                           icons.pixmap("file", icon_colour, ICON_SIZE, ratio, 1.7))

        # Etiqueta de estado a la derecha (solo si aporta algo).
        text_right = rect.right() - PAD_X
        kind = entry.status_kind()
        if entry.status is not ItemStatus.PENDING or entry.metadata_error:
            label = entry.status_text()
            badge_font = QFont(option.font)
            badge_font.setPixelSize(10)
            badge_font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(badge_font)
            metrics = QFontMetrics(badge_font)
            badge_width = metrics.horizontalAdvance(label) + 16
            badge_height = metrics.height() + 4
            badge_rect = QRect(text_right - badge_width,
                               rect.top() + (rect.height() - badge_height) // 2,
                               badge_width, badge_height)
            fore = {"success": p.success, "danger": p.danger, "warning": p.warning,
                    "accent": p.accent, "neutral": p.text_muted}[kind]
            back = theme.with_alpha(fore, 0.15)
            painter.setBrush(back)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(badge_rect, Radius.PILL, Radius.PILL)
            painter.setPen(QColor(fore))
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, label)
            text_right = badge_rect.left() - 8

        # Nombre y detalle.
        text_left = icon_rect.right() + 10
        available = max(text_right - text_left, 20)

        name_font = QFont(option.font)
        name_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(name_font)
        painter.setPen(QColor(p.text))
        name_metrics = QFontMetrics(name_font)
        name = name_metrics.elidedText(entry.name, Qt.TextElideMode.ElideMiddle,
                                       available)
        name_rect = QRect(text_left, rect.top() + 9, available,
                          name_metrics.height())
        painter.drawText(name_rect, Qt.AlignmentFlag.AlignLeft
                         | Qt.AlignmentFlag.AlignVCenter, name)

        detail_font = QFont(option.font)
        detail_font.setPixelSize(11)
        painter.setFont(detail_font)
        detail_colour = p.danger if entry.metadata_error else p.text_muted
        painter.setPen(QColor(detail_colour))
        detail_metrics = QFontMetrics(detail_font)
        detail = detail_metrics.elidedText(
            entry.message or entry.subtitle(), Qt.TextElideMode.ElideRight, available)
        detail_rect = QRect(text_left, name_rect.bottom() + 1, available,
                            detail_metrics.height())
        painter.drawText(detail_rect, Qt.AlignmentFlag.AlignLeft
                         | Qt.AlignmentFlag.AlignVCenter, detail)

        painter.restore()
