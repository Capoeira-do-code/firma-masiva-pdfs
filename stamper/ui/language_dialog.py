"""Selector con búsqueda por código, nombre nativo, español e inglés."""

import unicodedata

from PySide6.QtCore import QLocale, Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QVBoxLayout, QWidget)

from ..languages import LANGUAGE_NAMES, LANGUAGES
from .i18n import tr
from .widgets import Hint, LabeledButton


def _fold(text: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFD", text.casefold())
                   if not unicodedata.combining(char))


class LanguageDialog(QDialog):
    def __init__(self, code: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Idioma"))
        self.resize(430, min(520, self.screen().availableGeometry().height() - 70))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(10)
        title = QLabel(tr("Idioma de la interfaz"))
        title.setObjectName("Title")
        layout.addWidget(title)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Buscar idioma…"))
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.list = QListWidget()
        self.list.setSpacing(2)
        self._terms = {}
        for tag in sorted(LANGUAGES, key=lambda key: _fold(LANGUAGES[key])):
            native, spanish = LANGUAGE_NAMES[tag]
            english = QLocale.languageToString(QLocale(tag).language())
            self._terms[tag] = _fold(f"{tag} {native} {spanish} {english}")
            item = QListWidgetItem(f"{native}    ·    {tag}", self.list)
            item.setData(Qt.ItemDataRole.UserRole, tag)
            if tag == code:
                self.list.setCurrentItem(item)
        self.list.itemDoubleClicked.connect(self.accept)
        layout.addWidget(self.list, 1)
        self.note = Hint()
        layout.addWidget(self.note)
        buttons = QHBoxLayout()
        cancel = LabeledButton("", tr("Cancelar"))
        cancel.clicked.connect(self.reject)
        self.apply = LabeledButton("check", tr("Usar idioma"), primary=True)
        self.apply.setDefault(True)
        self.apply.clicked.connect(self.accept)
        buttons.addStretch()
        buttons.addWidget(cancel)
        buttons.addWidget(self.apply)
        layout.addLayout(buttons)
        self.list.currentRowChanged.connect(self._selection)
        self.search.textChanged.connect(self._filter)
        self.search.setFocus()
        self._selection()

    @property
    def code(self) -> str:
        current = self.list.currentItem()
        return current.data(Qt.ItemDataRole.UserRole) if current else ""

    def _selection(self) -> None:
        code = self.code
        self.apply.setEnabled(bool(code))
        if not code:
            self.note.setText(tr("Sin resultados"))
        elif code in {"es", "en", "pt"}:
            self.note.setText("")
        else:
            self.note.setText(tr("Traducción automática"))

    def _filter(self, value: str) -> None:
        query = _fold(value.strip())
        match = None
        for row in range(self.list.count()):
            item = self.list.item(row)
            code = item.data(Qt.ItemDataRole.UserRole)
            item.setHidden(query not in self._terms[code])
            if not item.isHidden() and (match is None or query == code.lower()):
                match = item
        self.list.setCurrentItem(match)
        self._selection()


class LanguageCombo(QComboBox):
    """El teclado y la rueda no deben reconstruir el editor al recorrer la lista."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("Language")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedWidth(63)
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.setAccessibleName(tr("Idioma"))
        self.setToolTip(tr("Cambiar idioma…"))
        for code in LANGUAGES:
            self.addItem(code.split("-")[0].upper(), code)
        self.currentIndexChanged.connect(self._describe_language)

    def _describe_language(self, index: int) -> None:
        self.setAccessibleDescription(LANGUAGES.get(self.itemData(index), ""))

    def showPopup(self) -> None:
        dialog = LanguageDialog(self.currentData(), self.window())
        chosen = dialog.code if dialog.exec() else ""
        dialog.deleteLater()
        self.hidePopup()
        if chosen:
            self.setCurrentIndex(self.findData(chosen))

    def wheelEvent(self, event) -> None:
        event.ignore()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            event.ignore()
        else:
            self.showPopup()
