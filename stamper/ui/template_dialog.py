"""Guardar una configuración y encontrar plantillas sin abrirlas una a una."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QDateTime, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout,
                               QLabel, QLineEdit, QListWidgetItem,
                               QMessageBox, QVBoxLayout, QWidget)

from ..core.models import ElementKind, Template
from ..core.pages import PageScope
from ..services.template_manager import TemplateEntry
from . import theme
from .controls import SearchField
from .document_rows import DocumentList, DocumentRow, PaperArt, row_label
from .i18n import fold, tr
from .theme import Space
from .window_chrome import ToolDialog
from .widgets import Badge, Card, DialogHeader, Hint, LabeledButton, SectionTitle


def _summary(template: Template) -> tuple[str, str]:
    """Resumir el contenido sin abrir archivos ni mostrar las firmas del usuario."""
    if not template.elements:
        return "blank", ""
    images = sum(element.kind == ElementKind.IMAGE for element in template.elements)
    texts = len(template.elements) - images
    parts = []
    for label, count in ((tr("Imagen"), images), (tr("Texto"), texts)):
        if count:
            parts.append(label if count == 1 else f"{label} × {count}")
    pages = []
    for element in template.elements:
        target = element.pages
        page = (tr("Página {0}", target.page_number) if target.scope == PageScope.SPECIFIC
                else tr(target.scope.label))
        pages.append(page)
    kind = "mixed" if images and texts else "text" if texts else "image"
    return kind, "  ·  ".join([*parts, *dict.fromkeys(pages)])


class _TemplateRow(DocumentRow):
    def __init__(self, entry: str | TemplateEntry, parent: QWidget) -> None:
        template = entry.template if isinstance(entry, TemplateEntry) else None
        kind, detail = _summary(template) if template else ("blank", "")
        super().__init__(kind, parent)
        self.setAccessibleName(entry if isinstance(entry, str) else entry.name)
        self.setAccessibleDescription(detail)
        line = QHBoxLayout()
        line.setSpacing(Space.LG)
        text = QVBoxLayout()
        text.setSpacing(5)
        text.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        text.addWidget(row_label(self.accessibleName(), title=True))
        if detail:
            text.addWidget(row_label(detail))
        line.addLayout(text, 1)
        if template:
            date = QDateTime.fromString(template.updated_at, Qt.DateFormat.ISODate)
            if date.isValid():
                stamp = QLabel(date.date().toString("dd/MM/yyyy"))
                stamp.setObjectName("Hint")
                line.addWidget(stamp)
        self.content.addLayout(line)


class TemplateManagerDialog(ToolDialog):
    """El nombre que se va a guardar es independiente de la selección de la lista."""

    load_requested = Signal(str)
    delete_requested = Signal(str)
    save_requested = Signal(str)
    export_requested = Signal(str, object)
    import_requested = Signal(object)

    def __init__(self, names: list[str] | list[TemplateEntry], current: str = "",
                 parent: QWidget | None = None, *, can_save: bool = True) -> None:
        super().__init__(tr("Plantillas"), parent)
        height = (654 if can_save else 537) + self.top_margin - Space.XL
        screen = self.screen().availableGeometry()
        self.resize(min(760, screen.width() - 48), min(height, screen.height() - 64))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(Space.XL, self.top_margin, Space.XL, Space.XL)
        layout.setSpacing(Space.LG)
        header = DialogHeader("template", self.accessibleName(), tr(
            "Una plantilla guarda los elementos, su posición, las páginas y la configuración de salida."))
        self._import = LabeledButton("arrow-down", tr("Importar…"))
        self._import.clicked.connect(self._on_import)
        header.row.addWidget(self._import)
        layout.addWidget(header)

        self._save_card = Card(tr("Guardar la configuración actual"), padding=Space.LG,
                               spacing=Space.MD)
        self._name = QLineEdit(current)
        self._name.setPlaceholderText(tr("Nombre de la plantilla"))
        self._name.setAccessibleName(self._name.placeholderText())
        self._name.setClearButtonEnabled(True)
        self._name.setMinimumHeight(40)
        self._name.returnPressed.connect(self._on_save)
        self._save = LabeledButton("save", tr("Guardar"), primary=True)
        self._save.clicked.connect(self._on_save)
        self._name.textChanged.connect(self._update_save)
        self._name.setEnabled(can_save)
        self._update_save()
        save_row = QHBoxLayout()
        save_row.setSpacing(Space.MD)
        save_row.addWidget(self._name, 1)
        save_row.addWidget(self._save)
        self._save_card.add_layout(save_row)
        layout.addWidget(self._save_card)
        self._save_card.setVisible(can_save)

        library = Card(padding=Space.MD, spacing=Space.MD)
        layout.addWidget(library, 1)
        heading = QHBoxLayout()
        heading.setSpacing(Space.SM)
        heading.setContentsMargins(Space.SM, Space.XS, Space.XS, 0)
        heading.addWidget(SectionTitle(tr("Plantillas guardadas")))
        self._count = Badge()
        heading.addWidget(self._count, 0, Qt.AlignmentFlag.AlignVCenter)
        heading.addStretch()
        self._search = SearchField()
        self._search.setPlaceholderText("  ·  ".join([tr("Plantilla"), tr("Tipo"), tr("Página")]))
        self._search.setAccessibleName(tr("Plantillas guardadas"))
        self._search.setMinimumWidth(132)
        self._search.setMaximumWidth(255)
        self._search.textChanged.connect(self._filter)
        self._search.returnPressed.connect(self._on_load)
        QShortcut(QKeySequence.StandardKey.Find, self, self._search.setFocus)
        heading.addWidget(self._search, 1)
        library.add_layout(heading)

        self._list = DocumentList()
        self._list.setAccessibleName(tr("Plantillas guardadas"))
        self._list.itemActivated.connect(self._on_load)
        self._list.itemSelectionChanged.connect(self._update_selection)
        library.body.addWidget(self._list, 1)

        self._empty = QWidget()
        empty = QVBoxLayout(self._empty)
        empty.setSpacing(Space.MD)
        empty.addStretch()
        self._empty_icon = PaperArt("template", large=True)
        empty.addWidget(self._empty_icon, 0, Qt.AlignmentFlag.AlignCenter)
        self._hint = Hint()
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint.setStyleSheet("font-size: 13px;")
        empty.addWidget(self._hint)
        self._first_import = LabeledButton("arrow-down", tr("Importar una plantilla"),
                                           primary=not can_save)
        self._first_import.clicked.connect(self._on_import)
        empty.addWidget(self._first_import, 0, Qt.AlignmentFlag.AlignHCenter)
        empty.addStretch()
        library.body.addWidget(self._empty, 1)

        self._status = Hint()
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._status.hide)
        layout.addWidget(self._status)

        footer = QHBoxLayout()
        footer.setSpacing(Space.SM)
        self._delete = LabeledButton("trash", tr("Eliminar"), danger=True)
        self._delete.clicked.connect(self._on_delete)
        self._export = LabeledButton("external", tr("Exportar…"))
        self._export.setObjectName("Ghost")
        self._export.clicked.connect(self._on_export)
        self._load = LabeledButton("template", tr("Cargar"), primary=not can_save)
        self._load.clicked.connect(self._on_load)
        close = LabeledButton("", tr("Cerrar"))
        close.clicked.connect(self.accept)
        footer.addWidget(self._export)
        footer.addWidget(self._delete)
        footer.addStretch()
        footer.addWidget(close)
        footer.addWidget(self._load)
        layout.addLayout(footer)
        # Intro guarda desde el campo de nombre y carga desde la biblioteca.
        for button in self.findChildren(LabeledButton):
            button.setAutoDefault(False)
        self._items: dict[str, QListWidgetItem] = {}
        self.refresh(names, current)
        if can_save:
            self._name.selectAll()
            self._name.setFocus()
        elif names:
            self._list.setFocus()

    def refresh(self, names: list[str] | list[TemplateEntry], current: str = "") -> None:
        previous = set(self._items)
        self._items.clear()
        self._list.clear()
        for entry in names:
            row = _TemplateRow(entry, self._list)
            name, detail = row.accessibleName(), row.accessibleDescription()
            item = QListWidgetItem(self._list)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, name)
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, detail)
            item.setToolTip(f"{name}\n{detail}".strip())
            item.setSizeHint(QSize(0, row.sizeHint().height() + 2))
            self._list.setItemWidget(item, row)
            self._items[name] = item

        # Al importar, revelar la nueva plantilla incluso si la búsqueda la ocultaba.
        added = self._items.keys() - previous
        if len(added) == 1:
            current = added.pop()
            self._search.clear()
        if not names:
            self._search.clear()
        for control in (self._search, self._import, self._load, self._export, self._delete):
            control.setVisible(bool(names))
        self._first_import.setVisible(not names)
        self._list.setCurrentItem(self._items.get(current))
        self._filter()
        self._empty_icon.set_kind("search" if names else "template")

    def _filter(self) -> None:
        query = fold(self._search.text().strip())
        matches = []
        for name, item in self._items.items():
            detail = item.data(Qt.ItemDataRole.AccessibleDescriptionRole)
            item.setHidden(query not in fold(f"{name} {detail}"))
            if not item.isHidden():
                matches.append(item)
        total = len(self._items)
        self._count.set_state(f"{len(matches)} / {total}" if query else str(total), "accent")
        if not self._selected():
            self._list.setCurrentItem(matches[0] if matches else None)
        self._list.setVisible(bool(matches))
        self._empty.setVisible(not matches)
        if total:
            self._hint.setText(tr("Sin resultados"))
        elif self._name.isEnabled():
            self._hint.setText(tr("Escribe un nombre para guardar la plantilla."))
        else:
            self._hint.setText(tr(
                "Prepara las capas, las páginas y las opciones de salida que quieras reutilizar."))
        self._update_selection()

    def _selected(self) -> str | None:
        item = self._list.currentItem()
        if item and item.isSelected() and not item.isHidden():
            return item.data(Qt.ItemDataRole.AccessibleTextRole)
        return None

    def _update_selection(self) -> None:
        selected = bool(self._selected())
        for control in (self._load, self._export, self._delete):
            control.setEnabled(selected)

    def _update_save(self) -> None:
        self._save.setEnabled(self._name.isEnabled() and bool(self._name.text().strip()))

    def show_message(self, text: str, kind: str = "info") -> None:
        p = theme.active_palette()
        colour = {"danger": p.danger, "warning": p.warning, "success": p.success}
        self._status.setStyleSheet(f"color: {colour.get(kind, p.text_muted)};")
        self._status.setText(text)
        self._status.show()
        self._timer.start(5000)

    def _on_save(self) -> None:
        if self._save.isEnabled():
            self.save_requested.emit(self._name.text().strip())

    def _on_load(self) -> None:
        name = self._selected()
        if name:
            self.load_requested.emit(name)

    def _on_delete(self) -> None:
        name = self._selected()
        if not name:
            return
        answer = QMessageBox.question(
            self, tr("Eliminar plantilla"), tr("Se eliminará la plantilla '{0}'.", name),
            QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            self.delete_requested.emit(name)

    def _on_export(self) -> None:
        name = self._selected()
        if not name:
            return
        target, _ = QFileDialog.getSaveFileName(
            self, tr("Exportar la plantilla"), str(Path.home() / f"{name}.json"),
            tr("Plantilla (*.json)"))
        if target:
            self.export_requested.emit(name, Path(target))

    def _on_import(self) -> None:
        source, _ = QFileDialog.getOpenFileName(
            self, tr("Importar una plantilla"), str(Path.home()), tr("Plantilla (*.json)"))
        if source:
            self.import_requested.emit(Path(source))
