"""Herramientas de la libreta. El papel y los muestrarios son solo para la vista."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QConicalGradient, QLinearGradient, QPainter,
                           QPainterPath, QPen)
from PySide6.QtWidgets import QAbstractButton, QWidget

from . import theme


def _metal(radius: int, *colours: str) -> QLinearGradient:
    shine = QLinearGradient(-radius, 0, radius, 0)
    for i, colour in enumerate(colours):
        shine.setColorAt(i / (len(colours) - 1), QColor(colour))
    return shine


class Instrument(QAbstractButton):
    """Los plumines sobresalen un poco más al seleccionarlos."""

    def __init__(self, kind: str, label: str):
        super().__init__()
        self.kind = kind
        self.colour = QColor("#153ab9")
        self.setFixedSize(44, 64)
        self.setCheckable(True)
        self.setToolTip(label)
        self.setAccessibleName(label)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)
        self.setFocusPolicy(Qt.StrongFocus)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = theme.active_palette()
        with QPainter(self) as pen:
            pen.setRenderHint(QPainter.Antialiasing)
            pen.setPen(Qt.NoPen)
            if self.isChecked() or self.underMouse() or self.hasFocus():
                pen.setBrush(QColor(p.accent_soft if self.isChecked() else p.surface_alt))
                if self.hasFocus():
                    pen.setPen(QPen(QColor(p.handle), 1))
                pen.drawRoundedRect(QRectF(1, 4, self.width() - 2, self.height() + 4), 6, 6)
            pen.save()
            pen.translate(self.width() / 2, 8 if self.isChecked() else 12 if self.underMouse() else 17)
            pen.setPen(Qt.NoPen)
            silver = _metal(11, "#596579", "#f7fbff", "#b3bbcc", "#747f90", "#dce1ea")
            gold = _metal(11, "#a66927", "#fff5d4", "#e7bb72", "#8d5725", "#ffdb99")
            if self.kind == "eraser":
                pen.setBrush(_metal(11, "#ba6274", "#fda6a9", "#ffb8ac", "#ef939a", "#da798c"))
                pen.drawRoundedRect(QRectF(-11, 6, 22, 38), 4, 4)
                pen.fillRect(QRectF(-11, 23, 22, 38), silver)
                for y in (25, 28, 36, 39):
                    pen.fillRect(QRectF(-11, y, 22, 1), QColor(37, 51, 74, 90))
            else:
                nib = QPainterPath(QPointF(0, 1))
                if self.kind == "fountain":
                    nib.quadTo(2, 10, 10, 18)
                    nib.lineTo(7, 32)
                    nib.lineTo(-7, 32)
                    nib.lineTo(-10, 18)
                    nib.quadTo(-2, 10, 0, 1)
                    pen.setBrush(gold)
                    pen.setPen(QPen(QColor("#946631"), .8))
                    pen.drawPath(nib)
                    pen.setPen(QPen(QColor("#523718"), 1))
                    pen.drawLine(0, 1, 0, 19)
                    pen.setBrush(QColor("#392a1b"))
                    pen.drawEllipse(QPointF(0, 19), 1.4, 1.4)
                    pen.setPen(QPen(QColor("#fff6dd"), 1))
                    pen.drawLine(-7, 19, -5, 28)
                    pen.drawLine(7, 19, 5, 28)
                    pen.setPen(Qt.NoPen)
                    pen.fillRect(QRectF(-10, 30, 20, 6), gold)
                else:
                    pen.setBrush(self.colour)
                    pen.drawEllipse(QPointF(0, 6), 1.6, 2.8)
                    nib.moveTo(-2, 6)
                    for x, y in ((2, 6), (2, 12), (9, 32), (-9, 32), (-2, 12)):
                        nib.lineTo(x, y)
                    pen.fillPath(nib, silver)
                    pen.fillRect(QRectF(-10, 31, 20, 5), silver)
                ink = self.colour
                resin = _metal(11, ink.darker(165).name(), ink.lighter(155).name(),
                               ink.name(), ink.darker(170).name(), ink.name())
                pen.fillRect(QRectF(-11, 35, 22, 26), resin)
                pen.fillRect(QRectF(-11, 38, 22, 1.5), gold if self.kind == "fountain" else silver)
            pen.restore()
            if self.isChecked():
                pen.fillRect(1, self.height() - 3, self.width() - 2, 3, QColor(p.handle))


class Swatch(QAbstractButton):
    def __init__(self, label: str, value: str = ""):
        super().__init__()
        self.setFixedSize(32, 34)
        self.setProperty("ink", value)
        self.custom = not value
        self.setAccessibleName(label)
        self.setToolTip(label)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCheckable(True)
        self.setAttribute(Qt.WA_Hover)

    def paintEvent(self, event) -> None:  # noqa: N802
        palette = theme.active_palette()
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            point = QPointF(self.rect().center()) + QPointF(.5, .5)
            if self.isChecked() or self.hasFocus():
                painter.setPen(QPen(QColor(palette.handle if self.hasFocus() else palette.text), 1.5))
                painter.drawEllipse(point, 14, 14)
            painter.setPen(QPen(QColor(132, 143, 166, 115), 1))
            if self.custom:
                gradient = QConicalGradient(point, 90)
                for i in range(13):
                    gradient.setColorAt(i / 12, QColor.fromHsv(i * 30 % 360, 185, 225))
                painter.setBrush(gradient)
            else:
                painter.setBrush(QColor(self.property("ink")))
            radius = 11.5 if self.underMouse() and not self.isChecked() else 10.5
            painter.drawEllipse(point, radius, radius)
            if self.custom:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(self.property("ink") or palette.surface))
                painter.drawEllipse(point, 6.5, 6.5)


class PaperDesk(QWidget):
    """Dos hojas bajo la superficie de escritura y una sombra suave."""

    def __init__(self, canvas):
        super().__init__()
        self.canvas = canvas
        self.reference = False
        canvas.setParent(self)

    def resizeEvent(self, event) -> None:  # noqa: N802
        self.canvas.setGeometry(self.rect().adjusted(20, 17, -20, -25))
        super().resizeEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = theme.active_palette()
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor(p.canvas))
            sheet = QRectF(self.canvas.geometry())
            painter.setPen(Qt.NoPen)
            for i in range(12, 0, -1):
                painter.setBrush(QColor(4, 12, 34, 3 if i > 5 else 6))
                painter.drawRoundedRect(sheet.adjusted(-i, 5 - i, i, 6 + i), i, i)
            if not self.reference:
                painter.setPen(QColor("#b9c3cf"))
                painter.setBrush(QColor("#fffefb"))
                for i in (6, 3):
                    painter.drawRect(sheet.adjusted(i, i, -i, i))


class WidthSample(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(76, 26)
        self._width = 2.
        self._ink = QColor("#1438c8")
        self._fountain = False

    def set_pen(self, colour: QColor, width: float, fountain: bool) -> None:
        self._width, self._ink, self._fountain = width, colour, fountain
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        from .ink_canvas import _Stroke
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            if theme.active_palette().dark or self._ink.lightness() > 200:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor("#afb9c5" if self._ink.lightness() > 200 else "#fffefb"))
                painter.drawRoundedRect(self.rect(), 4, 4)
            path = QPainterPath(QPointF(7, 16))
            path.cubicTo(32, -12, 32, 39, 68, 9)
            sample = _Stroke(path.currentPosition(), self._ink, self._width, 1, 1, self._fountain)
            for i in range(1, 42):
                sample.append(path.pointAtPercent(1 - i / 41), 1, i == 41)
            sample.paint(painter)
