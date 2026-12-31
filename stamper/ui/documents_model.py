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
from collections import OrderedDict
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Sequence

from PySide6.QtCore import (QAbstractListModel, QEvent, QModelIndex, QRect, QSize,
                            Qt, QThreadPool, Signal, Slot)
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QLinearGradient, QPainter,
                           QPainterPath, QPixmap)
from PySide6.QtWidgets import (QListView, QStyle, QStyledItemDelegate,
                               QStyleOptionViewItem)

from .i18n import tr
from ..core.batch import ItemStatus
from ..core.pdf_engine import DocumentInfo, PDFEngine
from ..core.units import describe_page_size
from . import theme
from .theme import Radius
from .workers import RenderResult, RenderTask

ROW_HEIGHT = 68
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
        self._shortest: int | None = None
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

    def shortest_page_count(self) -> int:
        """Solo se necesita prever páginas ausentes si algún PDF es más corto."""
        if self._shortest is None:
            self._shortest = min((entry.page_count for entry in self._entries
                                  if entry.is_usable()), default=0)
        return self._shortest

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
            self._shortest = None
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
        self._shortest = None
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
        if entry.is_usable() and entry.page_count == self._shortest:
            self._shortest = None
        entry.info = info
        entry.metadata_error = error or ""
        if entry.is_usable() and self._shortest is not None:
            self._shortest = min(self._shortest or entry.page_count, entry.page_count)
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
    """Nombre en la primera línea, estado y metadatos en la segunda."""

    _PAPER = QSize(36, 49)
    _CACHE_LIMIT = 128

    def __init__(self, parent: QListView | None = None, *,
                 pool: QThreadPool | None = None) -> None:
        super().__init__(parent)
        self._pool = pool
        self._engine = PDFEngine()
        self._thumbnails: OrderedDict[Path, tuple[DocumentInfo, QPixmap | None]] = OrderedDict()
        self._pending: tuple[RenderTask, Path, DocumentInfo] | None = None
        self._token = 0
        if parent is not None and pool is not None:
            parent.installEventFilter(self)
            if parent.model() is not None:
                parent.model().modelAboutToBeReset.connect(self._reset)

    def _cancel(self) -> None:
        if self._pending:
            self._pending[0].cancelled.set()
            self._pending = None

    def _reset(self) -> None:
        self._cancel()
        self._thumbnails.clear()

    def eventFilter(self, watched, event):          # noqa: N802
        if watched is self.parent():
            if event.type() in (QEvent.Type.Hide, QEvent.Type.EnabledChange):
                self._cancel()
            return False
        return super().eventFilter(watched, event)

    def _thumbnail(self, entry: DocumentEntry, row: QRect) -> QPixmap | None:
        info = entry.info
        if not info or not info.pages or entry.metadata_error:
            return None
        cached = self._thumbnails.get(entry.path)
        if cached and cached[0] is info:
            self._thumbnails.move_to_end(entry.path)
            return cached[1]

        # La propia pintura elige la siguiente fila. Desplazarse por la lista
        # no deja cientos de trabajos por delante de la página seleccionada.
        view = self.parent()
        if (self._pending or self._pool is None or view is None or not view.isVisible()
                or not view.isEnabled() or not view.viewport().rect().intersects(row)):
            return None
        page = info.first
        # El motor impone una escala mínima. Evita mapas grandes en planos
        # gigantes y guarda una sola versión nítida para pantallas de hasta 3x.
        if not (0 < page.width <= 4096 and 0 < page.height <= 4096):
            return None
        scale = 3 * min(self._PAPER.width() / page.width, self._PAPER.height() / page.height)
        self._token += 1
        task = RenderTask(self._engine, entry.path, 0, scale, self._token)
        task.signals.finished.connect(self._finished)
        task.signals.failed.connect(self._failed)
        self._pending = task, entry.path, info
        self._pool.start(task, -1)
        return None

    @Slot(object)
    def _finished(self, result: RenderResult) -> None:
        self._store(result.token, QPixmap.fromImage(result.image))

    @Slot(int, str)
    def _failed(self, token: int, message: str) -> None:
        self._store(token, None)

    def _store(self, token: int, pixmap: QPixmap | None) -> None:
        if not self._pending or token != self._token:
            return
        _, path, info = self._pending
        self._pending = None
        # También se recuerdan los errores para no reintentarlos en cada pintura.
        self._thumbnails[path] = info, pixmap
        self._thumbnails.move_to_end(path)
        if len(self._thumbnails) > self._CACHE_LIMIT:
            self._thumbnails.popitem(last=False)
        self.parent().viewport().update()

    def sizeHint(self, option: QStyleOptionViewItem,      # noqa: N802
                 index: QModelIndex) -> QSize:
        return QSize(1, max(ROW_HEIGHT, option.fontMetrics.height() * 2 + 14))

    @staticmethod
    @lru_cache(maxsize=6)
    def _pdf_icon(ratio: float, dark: bool) -> QPixmap:
        """Hoja con esquina doblada. Se rasteriza una vez por escala y tema."""
        icon = QPixmap(round(24 * ratio), round(30 * ratio))
        icon.setDevicePixelRatio(ratio)
        icon.fill(Qt.GlobalColor.transparent)
        painter = QPainter(icon)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        page = QPainterPath()
        page.moveTo(4, 0)
        page.lineTo(16, 0)
        page.lineTo(24, 8)
        page.lineTo(24, 26)
        page.quadTo(24, 30, 20, 30)
        page.lineTo(4, 30)
        page.quadTo(0, 30, 0, 26)
        page.lineTo(0, 4)
        page.quadTo(0, 0, 4, 0)
        ink = QLinearGradient(0, 0, 0, 30)
        ink.setColorAt(0, QColor("#FD644B" if dark else "#F85338"))
        ink.setColorAt(1, QColor("#D93723" if dark else "#CD301C"))
        painter.fillPath(page, ink)

        fold = QPainterPath()
        fold.moveTo(16, 0)
        fold.lineTo(16, 5)
        fold.quadTo(16, 8, 19, 8)
        fold.lineTo(24, 8)
        painter.fillPath(fold, QColor(255, 255, 255, 150))
        font = QFont()
        font.setPixelSize(9)
        font.setWeight(QFont.Weight.Bold)
        painter.setFont(font)
        painter.setPen(Qt.GlobalColor.white)
        painter.drawText(QRect(0, 10, 24, ICON_SIZE), Qt.AlignmentFlag.AlignCenter, "PDF")
        painter.end()
        return icon

    def paint(self, painter: QPainter, option: QStyleOptionViewItem,
              index: QModelIndex) -> None:
        entry: DocumentEntry | None = index.data(DocumentsModel.ENTRY_ROLE)
        if entry is None:
            return
        p = theme.active_palette()
        row = option.rect
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        alignment = QStyle.visualAlignment(
            option.direction, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        def visual(rect: QRect) -> QRect:
            return QStyle.visualRect(option.direction, row, rect)

        painter.save()
        painter.setClipRect(row, Qt.ClipOperation.IntersectClip)
        painter.setLayoutDirection(option.direction)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        if selected or hovered:
            painter.setBrush(QColor(p.accent_soft if selected else p.surface_alt))
            painter.drawRoundedRect(row.adjusted(0, 1, 0, -1), Radius.SM, Radius.SM)
        if selected:
            painter.setBrush(QColor(p.accent))
            painter.drawRoundedRect(visual(QRect(row.x(), row.center().y() - 10, 3, 22)), 1.5, 1.5)

        box = visual(QRect(row.left() + PAD_X, row.top(), self._PAPER.width(), row.height()))
        preview = self._thumbnail(entry, row)
        if preview is None:
            icon = self._pdf_icon(painter.device().devicePixelRatioF(), p.dark)
            paper = QRect(0, 0, 24, 30)
            paper.moveCenter(box.center())
            painter.drawPixmap(paper.topLeft(), icon)
        else:
            size = preview.size().scaled(self._PAPER, Qt.AspectRatioMode.KeepAspectRatio)
            paper = QRect(0, 0, max(1, size.width()), max(1, size.height()))
            paper.moveCenter(box.center())
            frame = paper.adjusted(-1, -1, 1, 1)
            shadow = QColor(p.page_shadow)
            shadow.setAlpha(32)
            painter.fillRect(frame.translated(0, 2), shadow)
            painter.fillRect(frame, QColor(p.border))
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(paper, preview)
        text = row.adjusted(PAD_X + box.width() + 10, 0, -PAD_X, 0)
        if not (selected or hovered):
            line = QRect(text.x(), row.bottom(), text.width(), 1)
            painter.fillRect(visual(line), QColor(p.border))

        name_font = QFont(option.font)
        name_font.setWeight(QFont.Weight.DemiBold if selected else QFont.Weight.Medium)
        detail_font = QFont(option.font)
        detail_font.setPixelSize(11)
        names = QFontMetrics(name_font)
        details = QFontMetrics(detail_font)
        y = row.y() + (row.height() - names.height() - details.height() - 3) // 2
        title = QRect(text.x(), y, text.width(), names.height())
        painter.setFont(name_font)
        painter.setPen(QColor(p.text))
        painter.drawText(visual(title), alignment,
                         names.elidedText(entry.name, Qt.TextElideMode.ElideMiddle, title.width()))

        detail = QRect(text.x(), title.bottom() + 4, text.width(), details.height())
        painter.setFont(detail_font)
        subtitle = entry.message or entry.subtitle()
        if entry.status is not ItemStatus.PENDING or entry.metadata_error:
            colour = {"success": p.success, "danger": p.danger, "warning": p.warning,
                      "accent": p.accent}[entry.status_kind()]
            painter.setPen(QColor(colour))
            label = details.elidedText(entry.status_text(), Qt.TextElideMode.ElideRight,
                                       detail.width())
            painter.drawText(visual(detail), alignment, label)
            detail.setLeft(detail.left() + details.horizontalAdvance(label))
            # Separador independiente para que datos mixtos (árabe + KB, A4)
            # no desplacen el punto al extremo opuesto del renglón.
            if detail.width() >= 60:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(p.text_faint))
                painter.drawEllipse(visual(QRect(detail.x() + 6, detail.center().y(), 2, 2)))
                detail.setLeft(detail.left() + 14)
            else:
                subtitle = ""

        if subtitle:
            painter.setPen(QColor(p.text_muted))
            painter.drawText(visual(detail), alignment,
                             details.elidedText(subtitle, Qt.TextElideMode.ElideRight,
                                                detail.width()))
        painter.restore()
