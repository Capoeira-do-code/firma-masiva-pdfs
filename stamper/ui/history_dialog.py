"""Consulta del historial de lotes y sus carpetas de destino."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QListWidgetItem, QMessageBox,
                               QVBoxLayout, QWidget)

from ..services import reveal
from ..services.history import BatchHistory, BatchHistoryEntry
from . import icons, theme
from .controls import SearchField
from .document_rows import DocumentList, DocumentRow, PaperArt, row_label
from .i18n import fold, tr
from .panels.progress_panel import format_duration
from .theme import Space
from .window_chrome import ToolDialog
from .widgets import Badge, Card, DialogHeader, Hint, LabeledButton, SectionTitle


def _result(entry: BatchHistoryEntry) -> tuple[str, str, str]:
    """Estado principal y desglose, incluidos los lotes interrumpidos."""
    skipped = (f"1 {tr('Omitido').lower()}" if entry.skipped == 1
               else tr("{0} omitidos", entry.skipped))
    if entry.cancelled:
        status, kind = tr("Proceso cancelado"), "warning"
    elif entry.failed:
        status, kind = tr("{0} con error", entry.failed), "danger"
    elif entry.skipped:
        status, kind = skipped, "warning"
    else:
        return tr("Completado"), "success", ""

    counts = [f"1 {tr('Completado').lower()}" if entry.succeeded == 1
              else tr("{0} completados", entry.succeeded)]
    if entry.cancelled and entry.failed:
        counts.append(tr("{0} con error", entry.failed))
    if (entry.cancelled or entry.failed) and entry.skipped:
        counts.append(skipped)
    return status, kind, "  ·  ".join(counts)


class _BatchRow(DocumentRow):
    """El resumen identifica el lote sin abrir sus documentos."""

    def __init__(self, entry: BatchHistoryEntry, parent: QWidget) -> None:
        status, kind, detail = _result(entry)
        super().__init__(kind, parent)
        self.has_errors = bool(entry.failed)
        unit = tr("documento") if entry.total == 1 else tr("documentos")
        title = f"{entry.total} {unit}"
        heading = QHBoxLayout()
        heading.setSpacing(Space.SM)
        template = entry.template or tr("Sin plantilla")
        label = f"{title}  ·  {template}" if entry.template else title
        heading.addWidget(row_label(label, title=True), 1)
        date = Hint(entry.date_label())
        date.setTextFormat(Qt.TextFormat.PlainText)
        date.setWordWrap(False)
        heading.addWidget(date)
        self.content.addLayout(heading)

        folder = QHBoxLayout()
        folder.setSpacing(Space.XS)
        self._folder_icon = QLabel()
        folder.addWidget(self._folder_icon)
        self.available = entry.folder_exists()
        if not self.available:
            warning = QLabel(tr("Carpeta no disponible"))
            warning.setObjectName("Warning")
            folder.addWidget(warning)
        folder.addWidget(row_label(entry.output_folder), 1)
        self.content.addLayout(folder)
        self.refresh_icon()

        summary = QHBoxLayout()
        summary.setSpacing(Space.SM)
        summary.addWidget(Badge(status, kind))
        summary.addWidget(row_label(detail), 1)
        if entry.elapsed >= 1:
            elapsed = Hint(format_duration(entry.elapsed))
            elapsed.setWordWrap(False)
            summary.addWidget(elapsed)
        self.content.addLayout(summary)

        description = [title, template, entry.date_label(), entry.output_folder, status, detail]
        if not self.available:
            description.append(tr("Carpeta no disponible"))
        self.setAccessibleName("\n".join(filter(None, description)))

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        self._folder_icon.setPixmap(icons.pixmap(
            "folder" if self.available else "alert",
            p.text_muted if self.available else p.warning, 14, self.devicePixelRatioF()))


class HistoryDialog(ToolDialog):
    """Lotes recientes. Solo información del proceso, nunca copias de los PDFs."""

    def __init__(self, history: BatchHistory, parent: QWidget | None = None) -> None:
        super().__init__(tr("Lotes recientes"), parent)
        height = (590 if history.entries else 404) + self.top_margin - Space.XL
        screen = self.screen().availableGeometry()
        self.resize(min(760, screen.width() - 48), min(height, screen.height() - 64))
        self._history = history

        layout = QVBoxLayout(self)
        layout.setContentsMargins(Space.XL, self.top_margin, Space.XL, Space.XL)
        layout.setSpacing(Space.LG)
        layout.addWidget(DialogHeader("clock", self.accessibleName(), tr(
            "Se guarda solo el resumen del proceso y la carpeta de destino. Los documentos no se copian dentro de la aplicación.")))

        results = Card(padding=Space.MD)
        layout.addWidget(results, 1)
        tools = QHBoxLayout()
        tools.setSpacing(Space.MD)
        tools.setContentsMargins(Space.XS, Space.XS, Space.XS, 0)
        self._search = SearchField()
        self._search.setPlaceholderText("  ·  ".join(
            [tr("Plantilla"), tr("Carpeta"), tr("Fecha y hora")]))
        self._search.setAccessibleName(self._search.placeholderText())
        QShortcut(QKeySequence.StandardKey.Find, self, self._search.setFocus)
        self._search.textChanged.connect(self._filter)
        tools.addWidget(self._search, 1)
        self._count = Badge()
        tools.addWidget(self._count, 0, Qt.AlignmentFlag.AlignVCenter)
        self._errors = LabeledButton("alert", tr("Con error"))
        self._errors.setObjectName("Ghost")
        self._errors.setCheckable(True)
        self._errors.setAutoDefault(False)
        self._errors.setMinimumHeight(38)
        self._errors.toggled.connect(self._filter)
        tools.addWidget(self._errors)
        results.add_layout(tools)

        self._list = DocumentList(self)
        self._list.setAccessibleName(self.accessibleName())
        self._list.currentItemChanged.connect(self._selection)
        self._list.itemSelectionChanged.connect(self._selection)
        self._list.itemDoubleClicked.connect(self._open_selected)
        results.add(self._list)
        self._empty = QWidget()
        empty = QVBoxLayout(self._empty)
        empty.setSpacing(Space.MD)
        empty.addStretch()
        self._empty_icon = PaperArt("clock", large=True)
        empty.addWidget(self._empty_icon, 0, Qt.AlignmentFlag.AlignCenter)
        self._empty_text = SectionTitle()
        self._empty_text.setWordWrap(True)
        self._empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.addWidget(self._empty_text)
        empty.addStretch()
        results.add(self._empty)

        buttons = QHBoxLayout()
        buttons.setSpacing(Space.SM)
        self._clear_button = LabeledButton("trash", tr("Vaciar el historial"), danger=True)
        self._clear_button.setAutoDefault(False)
        self._clear_button.clicked.connect(self._clear)
        buttons.addWidget(self._clear_button)
        buttons.addStretch(1)
        close = LabeledButton("", tr("Cerrar"))
        close.clicked.connect(self.accept)
        buttons.addWidget(close)
        self._open_button = LabeledButton("folder", tr("Abrir la carpeta"), primary=True)
        self._open_button.setDefault(True)
        self._open_button.clicked.connect(self._open_selected)
        buttons.addWidget(self._open_button)
        layout.addLayout(buttons)

        self.reload()
        if history.entries:
            self._list.setFocus()

    def reload(self) -> None:
        self._list.clear()
        if not self.isVisible() or not self._history.entries:
            self._search.clear()
        has_errors = any(entry.failed for entry in self._history.entries)
        self._errors.setVisible(has_errors)
        if not has_errors or not self.isVisible():
            self._errors.setChecked(False)
        self._empty_icon.set_kind("search" if self._history.entries else "clock")
        for entry in self._history.entries:
            row = _BatchRow(entry, self._list)
            item = QListWidgetItem(self._list)
            item.setSizeHint(QSize(0, row.sizeHint().height() + 2))
            item.setData(Qt.ItemDataRole.AccessibleTextRole, row.accessibleName())
            item.setData(Qt.ItemDataRole.UserRole, entry.output_folder)
            item.setToolTip(row.accessibleName())
            self._list.setItemWidget(item, row)
        self._filter()

    def _filter(self) -> None:
        query = fold(self._search.text().strip())
        matches = []
        total = self._list.count()
        for index in range(total):
            item = self._list.item(index)
            text = item.data(Qt.ItemDataRole.AccessibleTextRole)
            item.setHidden(query not in fold(text) or
                           (self._errors.isChecked() and not self._list.itemWidget(item).has_errors))
            if not item.isHidden():
                matches.append(item)
        self._list.setCurrentItem(matches[0] if matches else None)
        self._selection()
        self._search.setVisible(bool(total))
        self._count.setVisible(bool(total))
        count = f"{len(matches)} / {total}" if query or self._errors.isChecked() else str(total)
        self._count.set_state(count, "accent")
        self._list.setVisible(bool(matches))
        self._empty.setVisible(not matches)
        self._empty_text.setText(tr("Sin resultados") if total else tr(
            "Todavía no has procesado ningún lote."))
        self._clear_button.setVisible(bool(total))
        self._open_button.setVisible(bool(total))

    def _selection(self) -> None:
        item = self._list.currentItem()
        row = self._list.itemWidget(item) if item and item.isSelected() else None
        self._open_button.setEnabled(bool(row and row.available))
        self._open_button.setToolTip(
            tr("Carpeta no disponible") if row and not row.available else "")

    def _open_selected(self) -> None:
        item = self._list.currentItem()
        if item is None or not self._open_button.isEnabled():
            return
        folder = item.data(Qt.ItemDataRole.UserRole)
        if folder and Path(folder).is_dir():
            reveal.open_folder(Path(folder))
        else:
            QMessageBox.information(self, tr("Carpeta no disponible"),
                                    tr("Esa carpeta ya no existe."))
            self.reload()

    def _clear(self) -> None:
        answer = QMessageBox.question(
            self, tr("Vaciar el historial"), tr("Se borrará la lista de lotes recientes."),
            QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            self._history.clear()
            self.reload()
