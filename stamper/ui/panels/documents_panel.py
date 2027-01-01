"""Panel izquierdo: la cola de documentos.

Acepta PDFs y carpetas arrastrados sobre cualquier punto del panel, y también
cuando la lista está vacía, que es el momento en el que más se intenta. Mientras
no hay nada muestra un estado vacío explicativo en lugar de una lista en blanco.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QItemSelectionModel, QModelIndex, QPoint, Qt, Signal
from PySide6.QtGui import QAction, QFont, QFontMetrics, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QListView, QMenu, QSizePolicy, QStackedWidget,
                               QVBoxLayout, QWidget)

from ...core.batch import ItemStatus
from .. import icons, theme
from ..controls import Switch
from ..documents_model import DocumentDelegate, DocumentEntry, DocumentsModel
from ..i18n import fold, tr
from ..theme import Space
from ..widgets import Hint, IconButton, LabeledButton, Separator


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
        self._matches: list[int] = []
        self._match = 0
        self._scroll_before_find = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(Space.SM, Space.MD, Space.SM, Space.MD)
        layout.setSpacing(10)

        # --- cabecera -------------------------------------------------
        header = QHBoxLayout()
        header.setContentsMargins(Space.XS, 0, 0, 0)
        header.setSpacing(Space.XS)
        self.title = QLabel(tr("Documentos"))
        self.title.setAccessibleName(self.title.text())
        header.addWidget(self.title)
        self._count_label = QLabel("0")
        self._count_label.setObjectName("Hint")
        self._count_label.setMargin(2)
        header.addWidget(self._count_label, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addStretch(1)
        find = QKeySequence(QKeySequence.StandardKey.Find)
        self._find_button = IconButton(
            "search", f"{tr('Nombre del archivo')} ({find.toString(QKeySequence.NativeText)})",
            self, button_size=26, size=16, checkable=True)
        self._find_button.toggled.connect(self._toggle_find)
        header.addWidget(self._find_button)
        shortcut = QShortcut(find, self, self._focus_find)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._clear_button = IconButton("trash", tr("Vaciar la lista"), self,
                                       button_size=26, size=15)
        self._clear_button.clicked.connect(self._confirm_clear)
        header.addWidget(self._clear_button)
        layout.addLayout(header)

        # --- acciones -------------------------------------------------
        actions = QHBoxLayout()
        actions.setContentsMargins(Space.XS, 0, Space.XS, 0)
        actions.setSpacing(6)
        self._add_files = LabeledButton("plus", "PDFs", self)
        self._add_files.setToolTip(tr("Añadir archivos PDF (Ctrl+O)"))
        self._add_files.clicked.connect(self.add_files_requested.emit)
        self._add_folder = LabeledButton("folder-plus", tr("Carpeta"), self)
        self._add_folder.setToolTip(tr("Añadir todos los PDFs de una carpeta"))
        self._add_folder.clicked.connect(self.add_folder_requested.emit)
        for button in (self._add_files, self._add_folder):
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.setAccessibleName(button.text())
        actions.addWidget(self._add_files, 1)
        actions.addWidget(self._add_folder, 1)
        layout.addLayout(actions)
        folders = QHBoxLayout()
        folders.setContentsMargins(Space.XS, 0, Space.XS, 0)
        self._subfolders = Switch(tr("Incluir subcarpetas"), self)
        self._subfolders.setAccessibleName(self._subfolders.text())
        self._subfolders.setToolTip(
            tr("Al añadir una carpeta, buscar también dentro de sus subcarpetas"))
        self._subfolders.setChecked(True)
        self._subfolders.toggled.connect(self.subfolders_toggled.emit)
        folders.addWidget(self._subfolders)
        folders.addStretch()
        layout.addLayout(folders)
        layout.addWidget(Separator())
        self._find_bar = self._build_find_bar()
        layout.addWidget(self._find_bar)

        # --- lista o estado vacío -------------------------------------
        self._stack = QStackedWidget(self)

        empty_holder = QWidget()
        empty_layout = QVBoxLayout(empty_holder)
        empty_layout.setContentsMargins(Space.SM, 0, Space.SM, 0)
        empty_layout.setSpacing(Space.SM)
        empty_layout.addStretch(1)
        self._empty_icon = QLabel()
        empty_layout.addWidget(self._empty_icon, 0, Qt.AlignmentFlag.AlignCenter)
        empty_hint = Hint(tr("Aquí verás los archivos del lote y el estado de cada uno."))
        empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        policy = empty_hint.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
        empty_hint.setSizePolicy(policy)
        empty_layout.addWidget(empty_hint)
        empty_layout.addStretch(1)
        self._stack.addWidget(empty_holder)

        self.list_view = QListView(self)
        self.list_view.setAccessibleName(tr("Documentos"))
        self.list_view.setModel(model)
        self._delegate = DocumentDelegate(self.list_view, pool=pool)
        self.list_view.setItemDelegate(self._delegate)
        self.list_view.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list_view.setUniformItemSizes(True)
        self.list_view.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_view.setMouseTracking(True)
        self.list_view.setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list_view.verticalScrollBar().rangeChanged.connect(self._ensure_match_visible)
        self.list_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list_view.customContextMenuRequested.connect(self._show_menu)
        self.list_view.doubleClicked.connect(self._on_double_clicked)
        self._stack.addWidget(self.list_view)
        layout.addWidget(self._stack, 1)

        # --- pie ------------------------------------------------------
        self._summary_rule = Separator()
        layout.addWidget(self._summary_rule)
        footer = QHBoxLayout()
        footer.setContentsMargins(Space.XS, 0, Space.XS, 0)
        footer.setSpacing(Space.SM)
        self._summary_icon = QLabel()
        footer.addWidget(self._summary_icon, 0, Qt.AlignmentFlag.AlignTop)
        self._summary = Hint()
        footer.addWidget(self._summary, 1)
        layout.addLayout(footer)
        self.refresh_icon()

        # --- atajos ---------------------------------------------------
        remove_action = QAction(tr("Quitar de la lista"), self.list_view)
        remove_action.setShortcut(QKeySequence(QKeySequence.StandardKey.Delete))
        remove_action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        remove_action.triggered.connect(self.remove_selected)
        self.list_view.addAction(remove_action)

        model.countChanged.connect(self._on_count_changed)
        model.dataChanged.connect(lambda *_: self._refresh_summary())
        self.list_view.selectionModel().selectionChanged.connect(
            lambda *_: self._emit_selection())
        self._on_count_changed(model.rowCount())

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        ratio = self.devicePixelRatioF()
        self._empty_icon.setPixmap(icons.pixmap("file-plus", p.text_faint, 30, ratio, 1.5))
        self._summary_icon.setPixmap(icons.pixmap("layers", p.text_muted, 15, ratio))

    # ------------------------------------------------------------------
    # Localizar archivos sin cambiar el PDF activo ni la selección múltiple
    # ------------------------------------------------------------------
    def _build_find_bar(self) -> QWidget:
        bar = QWidget(self)
        line = QHBoxLayout(bar)
        line.setContentsMargins(Space.XS, 0, Space.XS, 0)
        line.setSpacing(2)
        self._search = QLineEdit(bar)
        self._search.setPlaceholderText(tr("Nombre del archivo"))
        self._search.setAccessibleName(self._search.placeholderText())
        self._search.setClearButtonEnabled(True)
        self._search.installEventFilter(self)
        self._search.textChanged.connect(self._find_matches)
        line.addWidget(self._search, 1)
        self._results = QLabel()
        self._results.setObjectName("Hint")
        self._results.setMargin(2)
        line.addWidget(self._results)
        self._prev = IconButton("chevron-up", tr("Anterior"), bar, size=15, button_size=23)
        self._next = IconButton("chevron-down", tr("Siguiente"), bar, size=15, button_size=23)
        # Mantener el foco en el campo al pulsar una flecha con el ratón.
        self._prev.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._next.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._prev.clicked.connect(lambda: self._step(-1))
        self._next.clicked.connect(lambda: self._step(1))
        line.addWidget(self._prev)
        line.addWidget(self._next)
        bar.hide()
        return bar

    def _focus_find(self) -> None:
        if self._find_button.isEnabled():
            self._find_button.setChecked(True)
            self._search.setFocus()
            self._search.selectAll()

    def _toggle_find(self, visible: bool) -> None:
        self._find_bar.setVisible(visible)
        if visible:
            self._scroll_before_find = self.list_view.verticalScrollBar().value()
            self._find_matches()
            self._search.setFocus()
        else:
            self._search.clear()
            self.list_view.setFocus()
            self.list_view.verticalScrollBar().setValue(self._scroll_before_find)
            self.list_view.scrollTo(self.list_view.currentIndex())

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self._search and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self._find_button.setChecked(False)
                return True
            if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_Return, Qt.Key.Key_Enter):
                back = event.key() == Qt.Key.Key_Up or event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                self._step(-1 if back else 1)
                return True
        return super().eventFilter(watched, event)

    def _find_matches(self) -> None:
        query = fold(self._search.text().strip())
        self._match = 0
        self._matches = []
        if query:
            self._matches = [row for row, entry in enumerate(self._model.entries)
                             if query in fold(entry.name)]
        for button in (self._prev, self._next):
            button.setVisible(bool(query))
            button.setEnabled(len(self._matches) > 1)
        self._step(0)

    def _ensure_match_visible(self) -> None:
        if self._matches:
            self.list_view.scrollTo(self._model.index(self._matches[self._match], 0))

    def _step(self, direction: int) -> None:
        if not self._matches:
            missing = bool(self._search.text().strip())
            self._results.setText("0" if missing else "")
            self._results.setToolTip(tr("Sin resultados") if missing else "")
            self._delegate.set_match(-1)
            return
        self._match = (self._match + direction) % len(self._matches)
        row = self._matches[self._match]
        self._results.setText(f"{self._match + 1}/{len(self._matches)}")
        self._results.setToolTip(self._model.entry(row).name)
        self._delegate.set_match(row)
        self.list_view.scrollTo(self._model.index(row, 0), QAbstractItemView.ScrollHint.PositionAtCenter)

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
        width = self.contentsRect().width()
        room = width - self._count_label.sizeHint().width() - 88
        font = QFont(self.font())
        font.setWeight(QFont.Weight.DemiBold)
        font.setPixelSize(17)
        name = self.title.accessibleName()
        if QFontMetrics(font).horizontalAdvance(name) > room:
            font.setPixelSize(15)
        self.title.setFont(font)
        self.title.setText(QFontMetrics(font).elidedText(name, Qt.TextElideMode.ElideRight, room))
        self.title.setToolTip(name if name != self.title.text() else "")
        folder = self._add_folder.accessibleName()
        fits = self._add_folder.fontMetrics().horizontalAdvance(folder) <= (width - 30) // 2 - 40
        self._add_folder.setText(folder if fits else "")
        metrics = self._subfolders.fontMetrics()
        available = width - Switch.TEXT_OFFSET - 2 * (Space.SM + Space.XS)
        self._subfolders.setText(metrics.elidedText(
            self._subfolders.accessibleName(), Qt.TextElideMode.ElideRight, available))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit_title()

    def _on_count_changed(self, count: int) -> None:
        self._count_label.setText(str(count))
        self.fit_title()
        self._clear_button.setEnabled(count > 0 or self._discovery_active)
        self._find_button.setEnabled(count > 0)
        if not count:
            self._find_button.setChecked(False)
        elif self._find_button.isChecked():
            self._find_matches()
        self._stack.setCurrentIndex(1 if count else 0)
        self._refresh_summary()
        if count and not self.list_view.selectionModel().hasSelection():
            self.select_row(0)

    def _refresh_summary(self) -> None:
        count = self._model.rowCount()
        for widget in (self._summary_rule, self._summary_icon, self._summary):
            widget.setVisible(bool(count or self._discovery_active))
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
        done = counts[ItemStatus.DONE]
        skipped = counts[ItemStatus.SKIPPED]
        if done:
            extras.append(tr("{0} completados", done) if done > 1
                          else f"1 {tr('Completado').lower()}")
        if counts[ItemStatus.ERROR]:
            extras.append(tr("{0} con error", counts[ItemStatus.ERROR]))
        if skipped:
            extras.append(tr("{0} omitidos", skipped) if skipped > 1
                          else f"1 {tr('Omitido').lower()}")
        if extras:
            text += "\n" + ", ".join(item.replace(" ", "\u00a0") for item in extras)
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
