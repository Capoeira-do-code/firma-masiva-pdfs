"""Portada de la aplicación. Conserva los atajos y el arrastre en toda la ventana."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPixmap
from PySide6.QtWidgets import (QCheckBox, QFrame, QHBoxLayout, QLabel,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from .. import icons, theme
from ..i18n import tr
from ..widgets import LabeledButton, Separator


class Workspace(QWidget):
    """El editor tiene sus propias zonas de arrastre. La portada acepta en ambas mitades."""

    files_dropped = Signal(list)

    def dragEnterEvent(self, event) -> None:
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()
            self.setProperty("dragging", True)
            self.update()

    def dragLeaveEvent(self, event) -> None:
        self.setProperty("dragging", False)
        self.update()

    def dropEvent(self, event) -> None:
        self.setProperty("dragging", False)
        self.update()
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.files_dropped.emit(paths)

    def paintEvent(self, event) -> None:
        if self.property("dragging"):
            painter = QPainter(self)
            painter.fillRect(self.rect(), QColor(theme.active_palette().accent_soft))


class Cover(QPushButton):
    """Fotografía a sangre, con la punta de la pluma en la zona visible."""

    def __init__(self) -> None:
        super().__init__()
        self.setAccessibleName(tr("Elegir PDFs"))
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.image = QPixmap(str(Path(__file__).parents[1] / "assets" / "ink-studio.png"))

    def paintEvent(self, event) -> None:
        if self.image.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        scale = max(self.width() / self.image.width(), self.height() / self.image.height())
        w, h = self.width() / scale, self.height() / scale
        crop = QRectF((self.image.width() - w) * .66, (self.image.height() - h) * .55, w, h)
        painter.drawPixmap(QRectF(self.rect()), self.image, crop)


class _Headline(QPushButton):
    """Compone dos líneas según el ancho real de las palabras de cada idioma."""

    def __init__(self) -> None:
        super().__init__(tr("Arrastra aquí tus PDFs"))
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def paintEvent(self, event) -> None:
        font = theme.display_font(80)
        rtl = self.isRightToLeft()
        if not rtl:
            font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 97)
        normal = QFontMetricsF(font)
        font.setItalic(True)
        italic = QFontMetricsF(font)
        words = self.text().split()

        def width(lines):
            return max(normal.horizontalAdvance(lines[0]), italic.horizontalAdvance(lines[1]))

        def balance(lines):
            # La línea superior, de mayor peso, puede ser un poco más larga.
            return max(normal.horizontalAdvance(lines[0]) * .86,
                       italic.horizontalAdvance(lines[1]))

        splits = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
        lines = min(splits, key=balance) if splits else (self.text(), "")
        # Los signos de las escrituras devanagari y tailandesa sobresalen
        # por encima y por debajo de la línea base.
        tall = any("\u0900" <= c <= "\u097f" or "\u0e00" <= c <= "\u0e7f"
                   for c in self.text())
        size = min(self.height() / (2.70 if tall else 2.42),
                   80 * (self.width() - 32) / max(width(lines), 1))
        font.setPixelSize(max(1, round(size)))
        p = theme.active_palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        alignment = Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignVCenter
        alignment |= Qt.AlignmentFlag.AlignRight if rtl else Qt.AlignmentFlag.AlignLeft
        leading = size * (1.24 if tall else 1.14 if rtl else 1.035)
        for i, line in enumerate(lines):
            font.setItalic(bool(i))
            painter.setFont(font)
            painter.setPen(QColor(p.handle if i else p.text))
            dy = (i - .5) * leading if lines[1] else 0
            metrics = QFontMetricsF(font)
            ink = metrics.tightBoundingRect(line)
            # La cursiva y algunas marcas diacríticas sobrepasan el avance.
            left = max(3, 2 - ink.left())
            right = max(6, ink.right() + 2 - metrics.horizontalAdvance(line))
            bounds = QRectF(left, dy, self.width() - left - right, self.height())
            painter.drawText(bounds, alignment | Qt.TextFlag.TextDontClip, line)


class _Link(QPushButton):
    """Acceso de una sola línea, con icono y flecha al extremo opuesto."""

    def __init__(self, symbol: str, label: str) -> None:
        super().__init__()
        self.setObjectName("StartLink")
        self.setAccessibleName(label)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.symbol = symbol
        row = QHBoxLayout(self)
        row.setContentsMargins(2, 0, 4, 0)
        row.setSpacing(14)
        self.icon_label = QLabel()
        row.addWidget(self.icon_label)
        row.addWidget(QLabel(label), 1)
        self.arrow = QLabel()
        row.addWidget(self.arrow)
        self.refresh_icon()

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        ratio = self.devicePixelRatioF()
        arrow = "arrow-left" if self.isRightToLeft() else "arrow-right"
        self.icon_label.setPixmap(icons.pixmap(self.symbol, p.text, 20, ratio, 1.65))
        self.arrow.setPixmap(icons.pixmap(arrow, p.text_muted, 17, ratio, 1.5))


class StartPanel(QFrame):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("Start")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        box = QVBoxLayout(self)
        box.setSpacing(0)
        box.addStretch(4)
        self.headline = _Headline()
        box.addWidget(self.headline)
        hint = QLabel(tr("También puedes soltar una carpeta completa"))
        hint.setWordWrap(True)
        hint.setObjectName("Intro")
        box.addWidget(hint)
        box.addSpacing(28)
        actions = QHBoxLayout()
        actions.setSpacing(12)
        self.files = LabeledButton("file-plus", tr("Elegir PDFs"), primary=True, icon_size=18)
        self.folder = LabeledButton("folder", tr("Abrir carpeta"), icon_size=18)
        for button in (self.files, self.folder):
            button.setFixedHeight(46)
            actions.addWidget(button)
        actions.addStretch()
        box.addLayout(actions)
        box.addSpacing(16)
        self.subfolders = QCheckBox(tr("Incluir subcarpetas"))
        box.addWidget(self.subfolders)
        box.addStretch(5)
        self.library = _Link("signature", tr("Sellos y firmas"))
        self.library.arrow.hide()
        self.signatures = LabeledButton("arrow-down", tr("Importar firmas"))
        self.signatures.setObjectName("ImportLink")
        first = QHBoxLayout()
        first.addWidget(self.library, 1)
        first.addWidget(self.signatures)
        box.addWidget(Separator())
        box.addLayout(first)
        self.templates = _Link("template", tr("Plantillas"))
        self.history = _Link("clock", tr("Lotes recientes"))
        for link in (self.templates, self.history):
            box.addWidget(Separator())
            box.addWidget(link)
        box.addStretch(2)

    def resizeEvent(self, event) -> None:
        gutter = max(round(self.width() * .115), (self.width() - 540) // 2)
        # En traducciones largas cedemos primero el espacio de los márgenes.
        required = max(self.files.sizeHint().width() + self.folder.sizeHint().width() + 12,
                       self.library.layout().sizeHint().width() + self.signatures.sizeHint().width() + 16)
        gutter = min(gutter, max(16, (self.width() - required) // 2))
        self.layout().setContentsMargins(gutter, 0, gutter, 0)
        self.headline.setFixedHeight(min(228, round(self.height() * .26)))
        for link in (self.library, self.templates, self.history):
            link.setFixedHeight(min(60, max(44, self.height() // 14)))
        super().resizeEvent(event)
