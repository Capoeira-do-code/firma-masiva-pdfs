"""Seguimiento del lote y consulta de los archivos que se acaban de generar."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QModelIndex, QSize, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QListView, QProgressBar,
                               QVBoxLayout, QWidget)

from ...core.batch import BatchProgress, BatchReport, ItemResult, ItemStatus
from ...services import reveal
from .. import icons, theme
from ..i18n import tr
from ..theme import Space
from ..widgets import FileNameLabel, Hint, IconButton, LabeledButton, Separator, row


def format_duration(seconds: float) -> str:
    """Duración en un formato corto y legible."""
    total = int(max(seconds, 0))
    if total < 60:
        return f"{total} s"
    minutes, remainder = divmod(total, 60)
    if minutes < 60:
        return f"{minutes} min {remainder:02d} s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d} min"


class _ResultModel(QAbstractListModel):
    """Mostrar solo las filas visibles, también en lotes de miles de archivos."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.items: list[ItemResult] = []

    def replace(self, items: list[ItemResult]) -> None:
        self.beginResetModel()
        self.items = items
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.items)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.items):
            return None
        item = self.items[index.row()]
        target = item.destination if item.ok and item.destination else item.source
        if role == Qt.ItemDataRole.DisplayRole:
            return target.name if item.ok else f"{tr(item.status.label)}   ·   {target.name}"
        if role == Qt.ItemDataRole.DecorationRole:
            p = theme.active_palette()
            if item.status is ItemStatus.ERROR:
                symbol, colour = "alert", p.danger
            elif not item.ok or item.warnings:
                symbol, colour = "alert", p.warning
            else:
                symbol, colour = "file", p.text_muted
            return icons.icon(symbol, colour, 16, self.parent().devicePixelRatioF(), 1.7)
        if role == Qt.ItemDataRole.ToolTipRole:
            return "\n".join(filter(None, (str(target), item.message, *item.warnings)))
        if role == Qt.ItemDataRole.SizeHintRole:
            return QSize(1, 34)
        return None


class _Counter(QWidget):
    def __init__(self, title: str, kind: str) -> None:
        super().__init__()
        self._kind = kind
        self._value = QLabel("0")
        self._label = Hint(title)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        for label in (self._value, self._label):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(label)

    def set_value(self, value: int) -> None:
        self._value.setText(str(value))
        self.refresh_icon()

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        colour = p.text_muted if self._value.text() == "0" else getattr(p, self._kind)
        self._value.setStyleSheet(f"font-size: 23px; font-weight: 600; color: {colour};")


class ProgressPanel(QFrame):
    """Capa de progreso y resultado. No crea otro bucle modal de eventos."""

    cancel_requested = Signal()
    close_requested = Signal()
    open_folder_requested = Signal()
    show_errors_requested = Signal()
    process_again_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ProgressBackdrop")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._report: BatchReport | None = None
        self._total = 0

        self._card = QFrame(self)
        self._card.setObjectName("ProgressCard")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(Space.XL, Space.XL, Space.XL, Space.XL)
        outer.addWidget(self._card, 0, Qt.AlignmentFlag.AlignCenter)
        content = QVBoxLayout(self._card)
        content.setContentsMargins(24, 22, 24, 22)
        self._progress = self._build_progress()
        self._result = self._build_result()
        content.addWidget(self._progress)
        content.addWidget(self._result)
        self._result.hide()
        self.refresh_icon()
        self.hide()

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        self._card.setStyleSheet(f"""
            QFrame#ProgressCard {{
                background: {p.surface}; border: 1px solid {p.border}; border-radius: 9px;
            }}
            QListView {{
                background: {p.window}; border: none; border-radius: 5px;
                padding: 3px; font-size: 13px;
            }}
            QListView::item {{ padding: 4px 8px; border-radius: 4px; }}
            QListView::item:hover {{ background: {p.surface_alt}; }}
            QListView::item:selected {{ background: {p.accent_soft}; color: {p.text}; }}
            QPushButton#Ghost:hover {{ background: {p.surface_alt}; }}
        """)
        if self._report is not None:
            self._set_title(self._report)

    def _build_progress(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(Space.LG)
        title = QLabel(tr("Procesando documentos"))
        title.setObjectName("HeroTitle")
        title.setWordWrap(True)
        self._percent = QLabel()
        self._percent.setObjectName("Title")
        heading = row(title, self._percent, spacing=Space.LG)
        heading.setStretch(0, 1)
        layout.addLayout(heading)
        self._current = FileNameLabel()
        self._current.setStyleSheet("")
        self._current.setObjectName("Hint")
        self._current.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._current)
        self._bar = QProgressBar()
        self._bar.setRange(0, 100)
        self._bar.setFixedHeight(8)
        self._bar.setTextVisible(False)
        self._bar.setAccessibleName(title.text())
        layout.addWidget(self._bar)
        self._counter_label = QLabel()
        self._counter_label.setObjectName("SectionTitle")
        self._stats = Hint()
        self._stats.setAlignment(Qt.AlignmentFlag.AlignTrailing | Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(row(self._counter_label, self._stats, spacing=Space.LG, stretch_last=True))
        layout.addWidget(Separator())
        self._cancel = LabeledButton("", tr("Cancelar"))
        self._cancel.setToolTip(
            tr("Se detiene después del documento actual; lo ya generado se conserva"))
        self._cancel.clicked.connect(self._on_cancel)
        layout.addWidget(self._cancel, 0, Qt.AlignmentFlag.AlignTrailing)
        return page

    def _build_result(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(Space.LG)
        header = QHBoxLayout()
        header.setSpacing(Space.MD)
        self._result_icon = QLabel()
        header.addWidget(self._result_icon)
        titles = QVBoxLayout()
        titles.setSpacing(Space.XS)
        self._result_title = QLabel()
        self._result_title.setObjectName("HeroTitle")
        self._result_title.setWordWrap(True)
        titles.addWidget(self._result_title)
        self._result_detail = Hint()
        titles.addWidget(self._result_detail)
        header.addLayout(titles, 1)
        self._close = IconButton("close", tr("Cerrar"), button_size=30)
        self._close.clicked.connect(self.close_requested.emit)
        header.addWidget(self._close, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header)
        QShortcut(QKeySequence(Qt.Key.Key_Escape), page, self.close_requested.emit,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)

        layout.addWidget(Separator())
        counters = QHBoxLayout()
        counters.setSpacing(Space.SM)
        self._done_counter = _Counter(tr("Correctos"), "success")
        self._error_counter = _Counter(tr("Con error"), "danger")
        self._skipped_counter = _Counter(tr("Omitidos"), "warning")
        for counter in (self._done_counter, self._error_counter, self._skipped_counter):
            if counters.count():
                line = QFrame()
                line.setObjectName("Separator")
                line.setFixedSize(1, 34)
                counters.addWidget(line)
            counters.addWidget(counter, 1)
        layout.addLayout(counters)

        self._files = QListView()
        self._files.setAccessibleName(tr("Documentos"))
        self._files.setUniformItemSizes(True)
        self._files.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self._files.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._model = _ResultModel(self._files)
        self._files.setModel(self._model)
        self._files.selectionModel().currentChanged.connect(self._selected)
        self._files.activated.connect(self._activate)
        layout.addWidget(self._files)
        self._target = QWidget()
        target = QHBoxLayout(self._target)
        target.setContentsMargins(0, 0, 0, 0)
        target.setSpacing(Space.SM)
        self._location = FileNameLabel()
        self._location.setObjectName("Hint")
        self._location.setStyleSheet("")
        target.addWidget(self._location, 1)
        self._view = IconButton("external", tr("Abrir el PDF resultante"),
                                button_size=26, size=15)
        self._view.clicked.connect(self._activate)
        target.addWidget(self._view)
        layout.addWidget(self._target)
        layout.addWidget(Separator())

        buttons = QHBoxLayout()
        buttons.setSpacing(Space.SM)
        self._again = LabeledButton("refresh", tr("Procesar de nuevo"))
        self._again.setObjectName("Ghost")
        self._again.clicked.connect(self.process_again_requested.emit)
        self._errors_button = LabeledButton("alert", tr("Ver errores"))
        self._errors_button.clicked.connect(self.show_errors_requested.emit)
        self._open_folder = LabeledButton("folder", tr("Abrir carpeta"), primary=True)
        self._open_folder.clicked.connect(self.open_folder_requested.emit)
        buttons.addWidget(self._again)
        buttons.addStretch(1)
        buttons.addWidget(self._errors_button)
        buttons.addWidget(self._open_folder)
        layout.addLayout(buttons)
        return page

    def start(self, total: int) -> None:
        self._report = None
        self._total = total
        self._result.hide()
        self._model.replace([])
        self._progress.show()
        self._cancel.setEnabled(True)
        self._cancel.setText(tr("Cancelar"))
        self.update_progress(BatchProgress(total=total, current_name=tr("Preparando…")))
        self.show()
        self.raise_()

    def update_progress(self, progress: BatchProgress) -> None:
        percent = int(progress.percent)
        self._bar.setValue(percent)
        self._percent.setText(f"{percent} %")
        unit = tr("documento") if progress.total == 1 else tr("documentos")
        self._counter_label.setText(f"{progress.processed} / {progress.total} {unit}")
        if progress.current_name and self._cancel.isEnabled():
            self._current.set_name(progress.current_name)
        parts = [tr("Tiempo: {0}", format_duration(progress.elapsed))]
        remaining = progress.estimated_remaining_seconds()
        if remaining is not None and progress.remaining:
            parts.append(tr("quedan unos {0}", format_duration(remaining)))
        if progress.failed:
            parts.append(tr("{0} con error", progress.failed))
        if progress.skipped == 1:
            parts.append(f"1 {tr('Omitido').lower()}")
        elif progress.skipped:
            parts.append(tr("{0} omitidos", progress.skipped))
        self._stats.setText("   ·   ".join(parts))

    def mark_cancelling(self) -> None:
        self._cancel.setEnabled(False)
        self._cancel.setText(tr("Cancelando…"))
        self._current.set_name(tr("Terminando el documento actual para no dejarlo a medias…"))

    def _on_cancel(self) -> None:
        self.mark_cancelling()
        self.cancel_requested.emit()

    def _set_title(self, report: BatchReport) -> None:
        p = theme.active_palette()
        symbol = "alert"
        if report.cancelled:
            title, colour = tr("Proceso cancelado"), p.warning
        elif report.failed:
            title, colour = tr("Terminado con errores"), p.danger
        elif report.skipped or report.with_warnings:
            title, colour = tr("Documentos con incidencias"), p.warning
        else:
            title, symbol, colour = tr("Todo listo"), "check", p.success
        self._result_title.setText(title)
        self._result_icon.setPixmap(icons.pixmap(symbol, colour, 28, self.devicePixelRatioF(), 2.2))

    def show_result(self, report: BatchReport) -> None:
        self._report = report
        self._progress.hide()
        self._result.show()
        self._set_title(report)
        errors, skipped, warnings = len(report.failed), len(report.skipped), len(report.with_warnings)
        self._done_counter.set_value(len(report.succeeded))
        self._error_counter.set_value(errors)
        self._skipped_counter.set_value(skipped)
        total = self._total if report.cancelled and self._total else report.total
        unit = tr("documento") if total == 1 else tr("documentos")
        count = f"{report.total} / {total}" if total != report.total else str(total)
        duration = "< 1 s" if 0 < report.elapsed < 1 else format_duration(report.elapsed)
        parts = [f"{count} {unit}", tr("Tiempo total: {0}", duration)]
        if warnings:
            parts.append(tr("{0} con avisos", warnings))
        self._result_detail.setText("   ·   ".join(parts))
        self._errors_button.setVisible(bool(errors or warnings or skipped))
        self._errors_button.setText(tr("Ver errores") if errors else tr("Detalle"))
        self._model.replace(report.results)
        self._files.setVisible(bool(report.results))
        self._files.setFixedHeight(6 + min(4, report.total) * 34)
        if report.results:
            first = next((i for i, item in enumerate(report.results) if item.ok), 0)
            self._files.setCurrentIndex(self._model.index(first))
        self._selected()
        self.show()
        self.raise_()
        # La fila de acciones depende de las incidencias y del idioma. La
        # ventana centra esta tarjeta antes del próximo ciclo de eventos de Qt.
        self._result.layout().activate()
        self._card.layout().activate()
        (self._files if report.results else self._close).setFocus()

    def _item(self) -> ItemResult | None:
        position = self._files.currentIndex().row()
        return self._model.items[position] if 0 <= position < len(self._model.items) else None

    def selected_folder(self) -> Path | None:
        item = self._item()
        if item and item.destination:
            return item.destination.parent
        if self._report and self._report.output_folders:
            return self._report.output_folders[0]
        return None

    def _selected(self) -> None:
        item = self._item()
        folder = self.selected_folder()
        self._open_folder.setEnabled(folder is not None)
        self._target.setVisible(item is not None)
        if item:
            self._view.setVisible(bool(item.ok and item.destination))
            self._location.set_name(str(folder) if item.ok and folder else
                                    item.message or tr(item.status.label))

    def _activate(self) -> None:
        item = self._item()
        if item and item.ok and item.destination:
            reveal.open_path(item.destination)
        elif item:
            self.show_errors_requested.emit()

    def report(self) -> BatchReport | None:
        return self._report

    def center_in(self, parent: QWidget) -> None:
        """Cubre la ventana y centra una tarjeta opaca sobre el fondo."""
        width = min(max(int(parent.width() * .52), 572), 640)
        width = max(width, self._card.minimumSizeHint().width())
        self._card.setFixedWidth(min(width, max(1, parent.width() - 40)))
        self.setGeometry(parent.rect())
