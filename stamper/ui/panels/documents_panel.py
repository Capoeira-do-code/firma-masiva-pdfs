"""Panel izquierdo: la cola de documentos.

Acepta PDFs y carpetas arrastrados sobre cualquier punto del panel, y también
cuando la lista está vacía, que es el momento en el que más se intenta. Mientras
no hay nada muestra un estado vacío explicativo en lugar de una lista en blanco.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, QModelIndex, QPoint, Qt, Signal
from PySide6.QtGui import QAction, QFontMetrics, QKeySequence
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QFrame, QHBoxLayout,
                               QLabel, QListView, QMenu, QStackedWidget,
                               QVBoxLayout, QWidget)

from ..i18n import tr
from ...core.batch import ItemStatus
from ..documents_model import DocumentDelegate, DocumentEntry, DocumentsModel
from ..theme import Space, display_font
from ..widgets import (Hint, IconButton, LabeledButton,
                       Separator)


class DocumentsPanel(QFrame):
    """Lista de documentos con sus acciones."""

    add_files_requested = Signal()
    add_folder_requested = Signal()
    paths_dropped = Signal(list)
    selection_changed = Signal(object)          # DocumentEntry | None
    open_requested = Signal(object)             # Path
    reveal_requested = Signal(object)           # Path
    subfolders_toggled = Signal(bool)
    cleared = Signal()

    def __init__(self, model: DocumentsModel, parent: QWidget | None = None, *, pool=None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setAcceptDrops(True)
        self._model = model
        self._discovery_active = False
        self._discovery_found = 0
        self._discovery_folders = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(Space.MD, Space.LG, Space.MD, Space.LG)
        layout.setSpacing(Space.MD)

        # --- cabecera -------------------------------------------------
        header = QHBoxLayout()
        header.setSpacing(Space.SM)
        self.title = QLabel(tr("Documentos"))
        self._title_width = QFontMetrics(display_font(25)).horizontalAdvance(self.title.text())
        header.addSpacing(3)
        header.addWidget(self.title)
        self._count_label = QLabel("0")
        self._count_label.setObjectName("Count")
        header.addWidget(self._count_label)
        header.addStretch(1)
        self._clear_button = IconButton("trash", tr("Vaciar la lista"), self,
                                       button_size=26, size=15)
        self._clear_button.clicked.connect(self._confirm_clear)
        header.addWidget(self._clear_button)
        layout.addLayout(header)

        # --- acciones -------------------------------------------------
        actions = QHBoxLayout()
        actions.setSpacing(Space.SM)
        self._add_files = LabeledButton("plus", "PDFs", self)
        self._add_files.setToolTip(tr("Añadir archivos PDF (Ctrl+O)"))
        self._add_files.clicked.connect(self.add_files_requested.emit)
        self._add_folder = LabeledButton("folder-plus", tr("Carpeta"), self)
        self._add_folder.setToolTip(tr("Añadir todos los PDFs de una carpeta"))
        self._add_folder.clicked.connect(self.add_folder_requested.emit)
        actions.addWidget(self._add_files, 1)
        actions.addWidget(self._add_folder, 1)
        layout.addLayout(actions)

        # --- lista o estado vacío -------------------------------------
        self._stack = QStackedWidget(self)

        empty_holder = QWidget()
        empty_layout = QVBoxLayout(empty_holder)
        empty_layout.setContentsMargins(Space.SM, Space.XL, Space.SM, 0)
        empty_hint = Hint(tr("Aquí verás los archivos del lote y el estado de cada uno."))
        empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_hint)
        empty_layout.addStretch(1)
        self._stack.addWidget(empty_holder)

        self.list_view = QListView(self)
        self.list_view.setModel(model)
        self.list_view.setItemDelegate(DocumentDelegate(self.list_view, pool=pool))
        self.list_view.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list_view.setUniformItemSizes(True)
        self.list_view.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_view.setMouseTracking(True)
        self.list_view.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list_view.customContextMenuRequested.connect(self._show_menu)
        self.list_view.doubleClicked.connect(self._on_double_clicked)
        self._stack.addWidget(self.list_view)
        layout.addWidget(self._stack, 1)

        # --- pie ------------------------------------------------------
        layout.addWidget(Separator())
        self._subfolders = QCheckBox(tr("Incluir subcarpetas"), self)
        self._subfolders.setToolTip(
            tr("Al añadir una carpeta, buscar también dentro de sus subcarpetas"))
        self._subfolders.setChecked(True)
        self._subfolders.toggled.connect(self.subfolders_toggled.emit)
        layout.addWidget(self._subfolders)

        self._summary = QLabel()
        self._summary.setWordWrap(True)
        self._summary.setObjectName("Hint")
        layout.addWidget(self._summary)

        # --- atajos ---------------------------------------------------
        remove_action = QAction(tr("Quitar de la lista"), self)
        remove_action.setShortcut(QKeySequence(QKeySequence.StandardKey.Delete))
        remove_action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        remove_action.triggered.connect(self.remove_selected)
        self.addAction(remove_action)

        model.countChanged.connect(self._on_count_changed)
        model.dataChanged.connect(lambda *_: self._refresh_summary())
        self.list_view.selectionModel().selectionChanged.connect(
            lambda *_: self._emit_selection())
        self._on_count_changed(model.rowCount())

    # ------------------------------------------------------------------
    # Estado
    # ------------------------------------------------------------------
    def set_include_subfolders(self, value: bool) -> None:
        blocked = self._subfolders.blockSignals(True)
        self._subfolders.setChecked(bool(value))
        self._subfolders.blockSignals(blocked)

    def include_subfolders(self) -> bool:
        return self._subfolders.isChecked()

    def fit_title(self) -> None:
        """Ajustar el título también cuando el tema restablece las fuentes de Qt."""
        room = self.contentsRect().width() - self._count_label.sizeHint().width() - 74
        self.title.setFont(display_font(max(14, min(25, int(25 * room / max(self._title_width, 1))))))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit_title()

    def _on_count_changed(self, count: int) -> None:
        self._count_label.setText(str(count))
        self.fit_title()
        self._clear_button.setEnabled(count > 0 or self._discovery_active)
        self._stack.setCurrentIndex(1 if count else 0)
        self._refresh_summary()
        if count and not self.list_view.selectionModel().hasSelection():
            self.select_row(0)

    def _refresh_summary(self) -> None:
        count = self._model.rowCount()
        if not count and not self._discovery_active:
            self._summary.clear()
            return
        pages = self._model.total_pages()
        text = ""
        if count:
            unit = tr("documento") if count == 1 else tr("documentos")
            text = f"{count} {unit}"
            if pages:
                text += tr("  ·  {0} pag.", pages) if pages != 1 else tr("  ·  1 pag.")
        counts = self._model.status_counts()
        extras = []
        if counts[ItemStatus.DONE]:
            extras.append(tr("{0} completados", counts[ItemStatus.DONE]))
        if counts[ItemStatus.ERROR]:
            extras.append(tr("{0} con error", counts[ItemStatus.ERROR]))
        if counts[ItemStatus.SKIPPED]:
            extras.append(tr("{0} omitidos", counts[ItemStatus.SKIPPED]))
        if extras:
            text += "  ·  " + ", ".join(extras)
        if self._discovery_active:
            scanning = tr("Buscando… {0} carpetas", self._discovery_folders)
            if self._discovery_found:
                scanning += f" · {self._discovery_found} PDF"
            text += ("\n" if text else "") + scanning
        self._summary.setText(text)

    def set_discovery_progress(self, active: bool, found: int,
                               folders: int) -> None:
        """Muestra actividad real durante recorridos de carpetas grandes."""
        self._discovery_active = bool(active)
        self._discovery_found = max(int(found), 0)
        self._discovery_folders = max(int(folders), 0)
        self._clear_button.setEnabled(active or self._model.rowCount() > 0)
        self._summary.setWordWrap(True)
        self._refresh_summary()

    # ------------------------------------------------------------------
    # Selección
    # ------------------------------------------------------------------
    def select_row(self, row: int) -> None:
        if not (0 <= row < self._model.rowCount()):
            return
        index = self._model.index(row, 0)
        self.list_view.selectionModel().setCurrentIndex(
            index, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self.list_view.scrollTo(index, QAbstractItemView.ScrollHint.EnsureVisible)

    def restore_selection(self, rows: list[int], current: DocumentEntry | None) -> None:
        selection = self.list_view.selectionModel()
        selection.clear()
        for row in rows:
            selection.select(self._model.index(row, 0), QItemSelectionModel.SelectionFlag.Select)
        if current:
            index = self._model.index(self._model.row_of(current.path), 0)
            selection.setCurrentIndex(index, QItemSelectionModel.SelectionFlag.NoUpdate)
            self.list_view.scrollTo(index)

    def select_path(self, path: Path) -> None:
        row = self._model.row_of(path)
        if row >= 0:
            self.select_row(row)

    def current_entry(self) -> DocumentEntry | None:
        index = self.list_view.selectionModel().currentIndex()
        if not index.isValid():
            return None
        return self._model.entry(index.row())

    def selected_rows(self) -> list[int]:
        return sorted({i.row() for i in
                       self.list_view.selectionModel().selectedIndexes()})

    def _emit_selection(self) -> None:
        self.selection_changed.emit(self.current_entry())

    # ------------------------------------------------------------------
    # Acciones
    # ------------------------------------------------------------------
    def remove_selected(self) -> None:
        rows = self.selected_rows()
        if not rows:
            return
        next_row = min(rows)
        self._model.remove_rows(rows)
        if self._model.rowCount():
            self.select_row(min(next_row, self._model.rowCount() - 1))
        else:
            self.selection_changed.emit(None)

    def _confirm_clear(self) -> None:
        # Vaciar una lista de cientos de archivos por error es molesto, pero
        # tampoco conviene un diálogo para tres: se pregunta solo si hay unos
        # cuantos.
        count = self._model.rowCount()
        if count >= 8:
            from PySide6.QtWidgets import QMessageBox
            answer = QMessageBox.question(
                self, tr("Vaciar la lista"),
                tr("Se quitarán {0} documentos de la lista.\nLos archivos no se borran del disco.", count),
                QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
                QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._model.clear()
        self.cleared.emit()
        self.selection_changed.emit(None)

    def _on_double_clicked(self, index: QModelIndex) -> None:
        entry = self._model.entry(index.row())
        if entry is not None:
            self.open_requested.emit(entry.path)

    def _show_menu(self, position: QPoint) -> None:
        index = self.list_view.indexAt(position)
        if not index.isValid():
            return
        entry = self._model.entry(index.row())
        if entry is None:
            return
        rows = self.selected_rows() or [index.row()]

        menu = QMenu(self)
        open_action = menu.addAction(tr("Abrir el PDF original"))
        reveal_action = menu.addAction(tr("Mostrar en la carpeta"))
        result_action = None
        if entry.destination and Path(entry.destination).exists():
            menu.addSeparator()
            result_action = menu.addAction(tr("Abrir el PDF resultante"))
        menu.addSeparator()
        label = (tr("Quitar de la lista") if len(rows) == 1
                 else tr("Quitar {0} de la lista", len(rows)))
        remove_action = menu.addAction(label)
        keep_action = menu.addAction(tr("Quitar todos los demás"))

        chosen = menu.exec(self.list_view.viewport().mapToGlobal(position))
        if chosen is None:
            return
        if chosen is open_action:
            self.open_requested.emit(entry.path)
        elif chosen is reveal_action:
            self.reveal_requested.emit(entry.path)
        elif result_action is not None and chosen is result_action:
            self.open_requested.emit(Path(entry.destination))
        elif chosen is remove_action:
            self._model.remove_rows(rows)
            if self._model.rowCount():
                self.select_row(min(min(rows), self._model.rowCount() - 1))
            else:
                self.selection_changed.emit(None)
        elif chosen is keep_action:
            keep = set(rows)
            self._model.remove_rows([r for r in range(self._model.rowCount())
                                     if r not in keep])
            self.select_row(0)

    # ------------------------------------------------------------------
    # Arrastrar y soltar en todo el panel
    # ------------------------------------------------------------------
    def dragEnterEvent(self, event) -> None:            # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:             # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:                 # noqa: N802
        paths = [url.toLocalFile() for url in event.mimeData().urls()
                 if url.toLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.paths_dropped.emit(paths)
