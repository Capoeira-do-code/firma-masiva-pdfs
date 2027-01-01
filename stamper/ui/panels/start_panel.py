"""Portada de la aplicación. Conserva los atajos y el arrastre en toda la ventana."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from .. import icons, theme
from ..controls import Switch
from ..i18n import tr
from ..widgets import IconTile, LabeledButton, Separator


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
        row = QHBoxLayout(self)
        row.setContentsMargins(9, 0, 11, 0)
        row.setSpacing(12)
        row.addWidget(IconTile(symbol, 32))
        self.label = QLabel(label)
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(self.label, 1)
        self.arrow = QLabel()
        self.arrow.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(self.arrow)
        self.refresh_icon()

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.layout().sizeHint()

    def enterEvent(self, event) -> None:  # noqa: N802
        super().enterEvent(event)
        self.refresh_icon()

    def leaveEvent(self, event) -> None:  # noqa: N802
        super().leaveEvent(event)
        self.refresh_icon()

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        ratio = self.devicePixelRatioF()
        arrow = "chevron-left" if self.isRightToLeft() else "chevron-right"
        ink = p.text if self.underMouse() else p.text_faint
        self.arrow.setPixmap(icons.pixmap(arrow, ink, 17, ratio, 2))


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
        self.subfolders = Switch(tr("Incluir subcarpetas"))
        box.addWidget(self.subfolders)
        box.addStretch(5)
        group = QFrame()
        group.setObjectName("StartLinks")
        links = QVBoxLayout(group)
        links.setContentsMargins(5, 4, 5, 4)
        links.setSpacing(0)
        self.library = _Link("signature", tr("Sellos y firmas"))
        self.library.arrow.hide()
        self.signatures = LabeledButton("arrow-down", tr("Importar firmas"))
        self.signatures.setObjectName("ImportLink")
        first = QHBoxLayout()
        first.setContentsMargins(0, 0, 10, 0)
        # El hueco entre las dos acciones no debe activar ninguna de ellas.
        first.addWidget(self.library)
        first.addStretch(1)
        first.addWidget(self.signatures)
        links.addLayout(first)
        self.templates = _Link("template", tr("Plantillas"))
        self.history = _Link("clock", tr("Lotes recientes"))
        for link in (self.templates, self.history):
            rule = QHBoxLayout()
            rule.setContentsMargins(52, 0, 12, 0)
            rule.addWidget(Separator())
            links.addLayout(rule)
            links.addWidget(link)
        box.addWidget(group)
        box.addStretch(2)

    def resizeEvent(self, event) -> None:
        gutter = max(round(self.width() * .115), (self.width() - 540) // 2)
        # En traducciones largas cedemos primero el espacio de los márgenes.
        required = max(self.files.sizeHint().width() + self.folder.sizeHint().width() + 12,
                       self.library.layout().sizeHint().width() + self.signatures.sizeHint().width() + 26)
        gutter = min(gutter, max(16, (self.width() - required) // 2))
        self.layout().setContentsMargins(gutter, 0, gutter, 0)
        self.headline.setFixedHeight(min(228, round(self.height() * .26)))
        for link in (self.library, self.templates, self.history):
            link.setFixedHeight(min(62, max(46, self.height() // 12)))
        super().resizeEvent(event)
