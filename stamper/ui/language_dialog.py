"""Selector de idioma con búsqueda por código, nombre nativo, español e inglés."""

from PySide6.QtCore import QEvent, QLocale, QRect, QSignalBlocker, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QListView,
                               QListWidgetItem, QStyle, QStyledItemDelegate,
                               QVBoxLayout, QWidget)

from ..languages import LANGUAGE_NAMES, LANGUAGES
from . import icons, theme
from .controls import SearchField
from .i18n import fold, tr
from .theme import Space
from .widgets import Hint, LabeledButton, RowListWidget, SectionTitle, Separator
from .window_chrome import ToolDialog


def _secondary(tag: str, language: str, english: str) -> str:
    """Distinguir también los idiomas que comparten el mismo código base."""
    native, spanish = LANGUAGE_NAMES[tag]
    if language == "es":
        label = {
            "es": "Castellano", "pt": "Portugués de Portugal",
            "pt-BR": "Portugués de Brasil", "zh-Hans": "Chino simplificado",
            "zh-Hant": "Chino tradicional",
        }.get(tag, spanish.split()[0].capitalize())
    else:
        label = {
            "pt": "European Portuguese", "pt-BR": "Brazilian Portuguese",
            "zh-Hans": "Simplified Chinese", "zh-Hant": "Traditional Chinese",
        }.get(tag, english)
    return label if label != native else ""


class _LanguageDelegate(QStyledItemDelegate):
    """Cada celda conserva la selección, el foco y el orden visual de Qt."""

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return self.parent().gridSize()

    def paint(self, painter, option, index) -> None:
        p = theme.active_palette()
        tag = index.data(Qt.ItemDataRole.UserRole)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        rtl = option.direction == Qt.LayoutDirection.RightToLeft
        rect = option.rect.adjusted(0, 1, -3, -1)

        def box(x: int, width: int) -> QRect:
            logical = QRect(rect.x() + x, rect.y(), width, rect.height())
            return QStyle.visualRect(option.direction, rect, logical)

        painter.save()
        painter.setClipRect(rect)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        if selected or option.state & QStyle.StateFlag.State_MouseOver:
            painter.setBrush(QColor(p.accent_soft if selected else p.surface_alt))
            painter.drawRoundedRect(rect, 5, 5)
        if selected:
            tick = icons.pixmap("check", p.handle, 16, painter.device().devicePixelRatioF(), 2.5)
            painter.drawPixmap(box(9, 16).x(), rect.center().y() - 7, tick)

        font = QFont(option.font)
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.Medium)
        painter.setFont(font)
        painter.setPen(QColor(p.handle if selected else p.text_faint))
        leading = Qt.AlignRight if rtl else Qt.AlignLeft
        trailing = Qt.AlignLeft if rtl else Qt.AlignRight
        code = tag.upper()
        code_width = max(40, QFontMetrics(font).horizontalAdvance(code))
        painter.drawText(box(rect.width() - code_width - 12, code_width),
                         Qt.AlignVCenter | Qt.AlignAbsolute | trailing, code)

        native = LANGUAGES[tag]
        secondary = index.data(Qt.ItemDataRole.AccessibleDescriptionRole)
        available = max(1, rect.width() - code_width - 57)
        inline = rect.width() >= 410
        if inline:
            split = int(available * .51)
            name_box = box(32, split if secondary else available)
            sub_box = box(32 + split + 10, available - split - 10)
        else:
            name_box = box(32, available).translated(0, -9 if secondary else 0)
            sub_box = box(32, available).translated(0, 9)
        for text, area, size, weight, colour in (
                (native, name_box, 14, QFont.Weight.DemiBold if selected else QFont.Weight.Medium,
                 p.handle if selected else p.text),
                (secondary, sub_box, 13 if inline else 12, QFont.Weight.Normal, p.text_muted)):
            if not text:
                continue
            font.setWeight(weight)
            font.setPixelSize(size)
            painter.setFont(font)
            painter.setPen(QColor(colour))
            label = QFontMetrics(font).elidedText(text, Qt.ElideRight, area.width())
            painter.drawText(area, Qt.AlignVCenter | Qt.AlignAbsolute | leading, label)
        painter.restore()


class _LanguageList(RowListWidget):
    """Dos columnas en una ventana amplia y una cuando falta espacio."""

    def __init__(self) -> None:
        super().__init__()
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(True)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setUniformItemSizes(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setGridSize(QSize(300, 50))
        self.setItemDelegate(_LanguageDelegate(self))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        # Reservar el mismo espacio para la barra antes y después de filtrar.
        width = self.width() - self.verticalScrollBar().sizeHint().width() - Space.MD
        cell = width // 2 if width >= 570 else width
        self.setGridSize(QSize(max(1, cell), 38 if cell >= 413 else 50))


class LanguageDialog(ToolDialog):
    PAGE_SIZE = 18

    def __init__(self, code: str, parent: QWidget) -> None:
        super().__init__(tr("Idioma de la interfaz"), parent)
        screen = self.screen().availableGeometry()
        self.setObjectName("LanguagePicker")
        self.resize(min(530, screen.width() - 48), min(536 + self.top_margin, screen.height() - 70))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(Space.XL, self.top_margin, Space.XL, Space.XL)
        layout.setSpacing(Space.MD)
        title = QLabel(self.accessibleName())
        title.setObjectName("PickerTitle")
        layout.addWidget(title)
        self.search = SearchField()
        self.search.setPlaceholderText(tr("Buscar idioma…"))
        self.search.setAccessibleName(self.search.placeholderText())
        self.search.installEventFilter(self)
        QShortcut(QKeySequence.StandardKey.Find, self, self._find)
        layout.addWidget(self.search)
        self.list = _LanguageList()
        self.list.setAccessibleName(tr("Idioma"))
        self.list.setMinimumSize(300, 150)
        self._entries = {}
        # El idioma actual siempre está a la vista. Los demás se ordenan por nombre.
        for tag in sorted(LANGUAGES, key=lambda key: (key != code, fold(LANGUAGES[key]))):
            native, spanish = LANGUAGE_NAMES[tag]
            english = QLocale.languageToString(QLocale(tag).language())
            secondary = _secondary(tag, code, english)
            self._entries[tag] = (fold(f"{tag} {native} {spanish} {english} {secondary}"),
                                  secondary)
        self.list.itemDoubleClicked.connect(self.accept)
        layout.addWidget(self.list, 1)

        self._empty = QWidget()
        empty = QVBoxLayout(self._empty)
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lens = QLabel()
        empty.addWidget(self._lens, 0, Qt.AlignmentFlag.AlignCenter)
        empty.addWidget(SectionTitle(tr("Sin resultados")), 0, Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._empty, 1)
        layout.addWidget(Separator())
        buttons = QHBoxLayout()
        buttons.setSpacing(Space.SM)
        self.count = Hint()
        self.count.setWordWrap(False)
        buttons.addWidget(self.count)
        self._info = QLabel()
        buttons.addWidget(self._info)
        self.note = Hint()
        buttons.addWidget(self.note, 1)
        cancel = LabeledButton("", tr("Cancelar"))
        cancel.clicked.connect(self.reject)
        self.apply = LabeledButton("", tr("Usar idioma"), primary=True)
        self.apply.setDefault(True)
        self.apply.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(self.apply)
        layout.addLayout(buttons)
        self.list.currentRowChanged.connect(self._selection)
        self.list.verticalScrollBar().valueChanged.connect(self._at_end)
        self.list.viewport().installEventFilter(self)
        self.search.textChanged.connect(self._filter)
        self._filter("")
        self.refresh_icon()
        self.search.setFocus()

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        ratio = self.devicePixelRatioF()
        self._lens.setPixmap(icons.pixmap("search", p.handle, 36, ratio, 1.6))
        self._info.setPixmap(icons.pixmap("info", p.text_muted, 16, ratio))
        self.list.viewport().update()

    @property
    def code(self) -> str:
        current = self.list.currentItem()
        return current.data(Qt.ItemDataRole.UserRole) if current and not current.isHidden() else ""

    def _selection(self) -> None:
        code = self.code
        self.apply.setEnabled(bool(code))
        automatic = bool(code) and code not in {"es", "en", "pt"}
        self._info.setVisible(automatic)
        self.count.setVisible(not automatic)
        self.note.setText(tr("Traducción automática") if automatic else "")

    def _at_end(self) -> None:
        bar = self.list.verticalScrollBar()
        if bar.maximum() and bar.value() >= bar.maximum():
            self._append_page()

    def _fill_view(self) -> None:
        # Si todo cabe al agrandar la ventana, no habrá desplazamiento.
        if self.list.isVisible() and not self.list.verticalScrollBar().maximum():
            self._append_page()

    def _append_page(self) -> None:
        start = self.list.count()
        if start >= len(self._matches):
            return
        end = start + self.PAGE_SIZE
        # No pedir otro desplazamiento solo para la última fila.
        if len(self._matches) - end <= 2:
            end = len(self._matches)
        for tag in self._matches[start:end]:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, tag)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, LANGUAGES[tag])
            item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, self._entries[tag][1])
            item.setToolTip(f"{LANGUAGES[tag]} · {tag}")
            self.list.addItem(item)
        self._update_count()
        QTimer.singleShot(0, self, self._fill_view)

    def _update_count(self) -> None:
        count = len(self._matches) if self.search.text().strip() else self.list.count()
        self.count.setText(f"{count} / {len(LANGUAGES)}")
        self.count.setAccessibleName(f"{tr('Idioma')} · {self.count.text()}")

    def _filter(self, value: str) -> None:
        # Se busca en el índice completo aunque solo haya una página en pantalla.
        query = fold(value.strip())
        self._matches = [code for code, (terms, _) in self._entries.items() if query in terms]
        if query:
            self._matches.sort(key=lambda code: code.lower() != query)
        with QSignalBlocker(self.list), QSignalBlocker(self.list.verticalScrollBar()):
            self.list.clear()
            self._append_page()
            self.list.setCurrentRow(0 if self._matches else -1)
            self.list.scrollToTop()
        self.list.setVisible(bool(self._matches))
        self._empty.setVisible(not self._matches)
        self._update_count()
        self._selection()

    def _find(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    def eventFilter(self, source, event) -> bool:  # noqa: N802
        if (event.type() == QEvent.Type.Resize and source is self.list.viewport()):
            QTimer.singleShot(0, self, self._fill_view)
        if (source is self.search and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up) and self.code):
            self.list.setFocus()
            return True
        return super().eventFilter(source, event)


class LanguageCombo(QComboBox):
    """El teclado y la rueda no deben reconstruir el editor al recorrer la lista."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("Language")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedWidth(66)
        self.setStyleSheet("""
            QComboBox#Language { padding: 6px 0 6px 5px; font-size: 12px; }
            QComboBox#Language::drop-down { width: 16px; }
        """)
        self.setIconSize(QSize(15, 15))
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.setAccessibleName(tr("Idioma"))
        self.setToolTip(tr("Cambiar idioma…"))
        for code in LANGUAGES:
            self.addItem(code.split("-")[0].upper(), code)
        self.currentIndexChanged.connect(self._describe_language)
        self._describe_language(self.currentIndex())
        self.refresh_icon()

    def refresh_icon(self) -> None:
        globe = icons.icon("globe", theme.active_palette().text_muted, 15,
                           self.devicePixelRatioF(), 1.8)
        for index in range(self.count()):
            self.setItemIcon(index, globe)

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
