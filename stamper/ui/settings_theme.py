"""Selector visual del tema. La miniatura reutiliza la foto de la portada."""

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QHBoxLayout, QLabel,
                               QSizePolicy, QVBoxLayout, QWidget)

from ..services.settings_store import Theme
from . import icons, theme
from .i18n import tr
from .theme import Space


class _ThemeChoice(QAbstractButton):
    """Una ventana en miniatura que también se puede elegir con el teclado."""

    def __init__(self, value: str, cover: QPixmap) -> None:
        super().__init__()
        self.value = value
        self.cover = cover
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setAccessibleName(tr(Theme.LABELS[value]))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(Space.SM)
        self.preview = QWidget()
        self.preview.setFixedHeight(104)
        self.caption = QLabel(self.accessibleName())
        self.caption.setWordWrap(True)
        self.caption.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        for part in (self.preview, self.caption):
            part.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            layout.addWidget(part)
        self.toggled.connect(self.refresh_icon)
        self.refresh_icon()

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        self.caption.setStyleSheet(
            f"font-size: 12px; font-weight: {600 if self.isChecked() else 500};"
            f"color: {p.handle if self.isChecked() else p.text_muted};")
        self.update()

    def _window(self, painter: QPainter, p: theme.Palette) -> None:
        # Coordenadas de una maqueta de 160 × 96 puntos. No se crean ventanas
        # auxiliares ni se cambia el tema global para mostrar los otros modos.
        painter.fillRect(QRectF(0, 0, 160, 96), QColor(p.window))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p.border_strong))
        for x in (8, 13, 18):
            painter.drawEllipse(QPointF(x, 8), 1.6, 1.6)

        def bar(x, y, width, height, colour):
            painter.setBrush(QColor(colour))
            painter.drawRoundedRect(QRectF(x, y, width, height), height / 2, height / 2)

        bar(11, 25, 50, 5, p.text)
        bar(11, 34, 33, 5, p.handle)
        bar(11, 45, 54, 2, p.border_strong)
        bar(11, 53, 27, 8, p.accent)
        bar(42, 53, 23, 8, p.border)
        for y in (70, 77, 84):
            bar(11, y, 56, 1.4, p.border)

    def paintEvent(self, event) -> None:  # noqa: N802
        palette = theme.active_palette()
        box = QRectF(self.preview.geometry()).adjusted(4, 4, -4, -4)
        clip = QPainterPath()
        clip.addRoundedRect(box, 9, 9)
        with QPainter(self) as painter:
            painter.setRenderHints(QPainter.RenderHint.Antialiasing |
                                   QPainter.RenderHint.SmoothPixmapTransform)
            painter.setClipPath(clip)
            painter.save()
            painter.translate(box.topLeft())
            painter.scale(box.width() / 160, box.height() / 96)
            if self.isRightToLeft():
                painter.translate(160, 0)
                painter.scale(-1, 1)
            self._window(painter, theme.DARK if self.value == Theme.DARK else theme.LIGHT)
            if self.value == Theme.SYSTEM:
                split = QPainterPath()
                split.moveTo(61, 0)
                split.lineTo(160, 0)
                split.lineTo(160, 96)
                split.lineTo(18, 96)
                split.closeSubpath()
                painter.save()
                painter.setClipPath(split, Qt.ClipOperation.IntersectClip)
                self._window(painter, theme.DARK)
                painter.restore()
            painter.restore()
            # La foto conserva su proporción y la orientación del plumín
            # incluso al ensanchar el diálogo o al invertir la interfaz.
            if not self.cover.isNull():
                width = box.width() * 82 / 160
                x = box.left() if self.isRightToLeft() else box.right() - width
                area = QRectF(x, box.top(), width, box.height())
                w, h = self.cover.width(), self.cover.height()
                scale = max(area.width() / w, area.height() / h)
                crop_w, crop_h = area.width() / scale, area.height() / scale
                crop = QRectF((w - crop_w) * .66, (h - crop_h) * .55, crop_w, crop_h)
                painter.drawPixmap(area, self.cover, crop)
            painter.setClipping(False)
            painter.setPen(QPen(QColor(palette.border), 1))
            painter.drawPath(clip)
            if self.isChecked() or self.hasFocus() or self.underMouse():
                painter.setBrush(Qt.BrushStyle.NoBrush)
                strong = self.isChecked() or self.hasFocus()
                colour = palette.handle if strong else palette.border_strong
                painter.setPen(QPen(QColor(colour), 2 if strong else 1))
                painter.drawRoundedRect(box.adjusted(-3, -3, 3, 3), 12, 12)
            if self.isChecked():
                x = box.left() + 15 if self.isRightToLeft() else box.right() - 15
                y = box.top() + 15
                painter.setBrush(QColor(palette.accent))
                painter.setPen(QPen(QColor(palette.accent_text), 1.5))
                painter.drawEllipse(QPointF(x, y), 9, 9)
                painter.drawPixmap(int(x) - 6, int(y) - 6, icons.pixmap(
                    "check", palette.accent_text, 12, self.devicePixelRatioF(), 3))


class ThemePicker(QWidget):
    """Tres opciones exclusivas. Seleccionar de nuevo el tema actual no lo reaplica."""

    changed = Signal(str)

    def __init__(self, current: str) -> None:
        super().__init__()
        self.setAccessibleName(tr("Tema"))
        self.group = QButtonGroup(self)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(Space.MD)
        cover = QPixmap(str(Path(__file__).with_name("assets") / "ink-studio.png"))
        cover = cover.scaledToHeight(240, Qt.TransformationMode.SmoothTransformation)
        for index, value in enumerate(Theme.ALL):
            choice = _ThemeChoice(value, cover)
            self.group.addButton(choice, index)
            layout.addWidget(choice, 1)
        self.setCurrentIndex(self.findData(current))
        self.group.idToggled.connect(self._selection)

    def _selection(self, index: int, checked: bool) -> None:
        if checked:
            self.changed.emit(Theme.ALL[index])

    def findData(self, value: str) -> int:  # noqa: N802
        return Theme.ALL.index(value) if value in Theme.ALL else -1

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        if button := self.group.button(index):
            button.setChecked(True)

    def currentData(self) -> str:  # noqa: N802
        return Theme.ALL[self.group.checkedId()]
