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
from pathlib import Path
from typing import Iterable, Sequence

from PySide6.QtCore import (QAbstractListModel, QEvent, QModelIndex, QRect, QSize,
                            Qt, QThreadPool, Signal, Slot)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPixmap
from PySide6.QtWidgets import (QListView, QStyle, QStyledItemDelegate,
                               QStyleOptionViewItem)

from ..core.batch import ItemStatus
from ..core.pdf_engine import DocumentInfo, PDFEngine
from ..core.units import describe_page_size
from . import icons, theme
from .i18n import tr
from .theme import Radius
from .workers import RenderResult, RenderTask

ROW_HEIGHT = 66
PAD_X = 10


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

    def subtitle_parts(self) -> list[str]:
        """Datos por orden de prioridad para paneles estrechos."""
        if self.metadata_error:
            return [self.metadata_error]
        if self.info is None:
            return [tr("Leyendo…")]
        pages = tr("{0} pag.", self.info.page_count) if self.info.page_count != 1 else tr("1 pag.")
        parts = [pages, human_size(self.info.file_size)]
        if self.info.pages:
            first = self.info.pages[0]
            parts.append(describe_page_size(first.width, first.height))
            if first.rotation:
                parts.append(f"{first.rotation}°")
        return parts

    def subtitle(self) -> str:
        return "  ·  ".join(self.subtitle_parts())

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
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return entry.name
        if role == self.ENTRY_ROLE:
            return entry
        if role in (Qt.ItemDataRole.ToolTipRole, Qt.ItemDataRole.AccessibleDescriptionRole):
            lines = [str(entry.path), entry.status_text(), entry.subtitle()]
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

    _PAPER = QSize(34, 46)
    _CACHE_LIMIT = 128

    def __init__(self, parent: QListView | None = None, *,
                 pool: QThreadPool | None = None) -> None:
        super().__init__(parent)
        self._pool = pool
        self._match_row = -1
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

    def set_match(self, row: int) -> None:
        """Resaltar la coincidencia sin tocar el modelo de selección del visor."""
        self._match_row = row
        self.parent().viewport().update()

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
    def _detail(entry: DocumentEntry, metrics: QFontMetrics, width: int) -> str:
        """Mostrar solo campos completos. El tooltip conserva todos los detalles."""
        if entry.message or entry.metadata_error:
            return metrics.elidedText(entry.message or entry.metadata_error,
                                      Qt.TextElideMode.ElideRight, width)
        parts = entry.subtitle_parts()
        if len(parts) >= 3:
            parts[2] = parts[2].removesuffix(" vertical").removesuffix(" horizontal")
        # Aislar cada campo mantiene unidos «6.8 KB» y «A4» en interfaces RTL.
        parts = [f"\u2068{part}\u2069" for part in parts]
        while parts:
            text = "  ·  ".join(parts)
            if metrics.horizontalAdvance(text) <= width:
                return text
            parts.pop()
        return ""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem,
              index: QModelIndex) -> None:
        entry: DocumentEntry | None = index.data(DocumentsModel.ENTRY_ROLE)
        if entry is None:
            return
        p = theme.active_palette()
        row = option.rect
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        match = index.row() == self._match_row
        ratio = painter.device().devicePixelRatioF()
        alignment = QStyle.visualAlignment(
            option.direction, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        def visual(rect: QRect) -> QRect:
            return QStyle.visualRect(option.direction, row, rect)

        painter.save()
        painter.setClipRect(row, Qt.ClipOperation.IntersectClip)
        painter.setLayoutDirection(option.direction)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        if selected or hovered or match:
            neutral = QColor(255, 255, 255, 16) if p.dark else QColor(0, 0, 0, 10)
            painter.setBrush(QColor(p.accent_soft) if selected else neutral)
            if match:
                painter.setPen(QColor(p.border_strong))
            painter.drawRoundedRect(row.adjusted(1, 1, -1, -1), Radius.MD, Radius.MD)

        box = visual(QRect(row.left() + PAD_X, row.top(), self._PAPER.width(), row.height()))
        preview = self._thumbnail(entry, row)
        if preview is None:
            failed = bool(entry.metadata_error)
            icon = icons.pixmap("alert" if failed else "file",
                                p.danger if failed else p.text_faint, 24, ratio, 1.6)
            paper = QRect(0, 0, 24, 24)
            paper.moveCenter(box.center())
            painter.drawPixmap(paper.topLeft(), icon)
        else:
            size = preview.size().scaled(self._PAPER, Qt.AspectRatioMode.KeepAspectRatio)
            paper = QRect(0, 0, max(1, size.width()), max(1, size.height()))
            paper.moveCenter(box.center())
            frame = paper.adjusted(-1, -1, 1, 1)
            shadow = QColor(p.page_shadow)
            shadow.setAlpha(20)
            painter.fillRect(frame.translated(0, 2), shadow)
            painter.fillRect(frame, QColor(p.border))
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(paper, preview)
        if selected:
            # La marca queda en la esquina de la miniatura y conserva el ancho del nombre.
            x = paper.left() if option.direction == Qt.RightToLeft else paper.right()
            mark = QRect(x - 7, paper.bottom() - 10, 14, 14)
            painter.setPen(QColor(p.surface))
            painter.setBrush(QColor(p.accent))
            painter.drawEllipse(mark)
            tick = icons.pixmap("check", p.accent_text, 10, ratio, 3)
            painter.drawPixmap(mark.x() + 2, mark.y() + 2, tick)
        text = row.adjusted(PAD_X + box.width() + 12, 0, -PAD_X, 0)

        name_font = QFont(option.font)
        name_font.setPixelSize(13)
        name_font.setWeight(QFont.Weight.DemiBold if selected else QFont.Weight.Medium)
        detail_font = QFont(option.font)
        detail_font.setPixelSize(12)
        names = QFontMetrics(name_font)
        details = QFontMetrics(detail_font)
        y = row.y() + (row.height() - names.height() - details.height() - 5) // 2
        title = QRect(text.x(), y, text.width(), names.height())
        if match:
            lens = QRect(title.right() - 13, title.center().y() - 6, 14, 14)
            painter.drawPixmap(visual(lens).topLeft(), icons.pixmap("search", p.text_muted, 14, ratio))
            title.adjust(0, 0, -20, 0)
        painter.setFont(name_font)
        painter.setPen(QColor(p.text))
        painter.drawText(visual(title), alignment,
                         names.elidedText(entry.name, Qt.TextElideMode.ElideMiddle, title.width()))

        detail = QRect(text.x(), title.bottom() + 6, text.width(), details.height())
        painter.setFont(detail_font)
        if entry.status is not ItemStatus.PENDING or entry.metadata_error:
            colour = {"success": p.success, "danger": p.danger, "warning": p.warning,
                      "accent": p.handle}[entry.status_kind()]
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colour))
            painter.drawEllipse(visual(QRect(detail.x(), detail.center().y() - 2, 5, 5)))
            detail.setLeft(detail.left() + 10)
            painter.setPen(QColor(colour))
            label = details.elidedText(entry.status_text(), Qt.TextElideMode.ElideRight,
                                       detail.width())
            painter.drawText(visual(detail), alignment, label)
            detail.setLeft(detail.left() + details.horizontalAdvance(label) + 10)
        subtitle = self._detail(entry, details, detail.width()) if detail.width() > 0 else ""
        if subtitle:
            painter.setPen(QColor(p.text_muted))
            painter.drawText(visual(detail), alignment, subtitle)
        painter.restore()
