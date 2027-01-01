"""Filas de plantillas y lotes. La ilustración usa solo el tipo o el estado."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from . import theme
from .theme import Space
from .widgets import FileNameLabel, RowListWidget


class PaperArt(QWidget):
    """Pequeña pila de papel vectorial, sin leer firmas ni documentos reales."""

    def __init__(self, kind: str, *, large: bool = False,
                 ink: QImage | None = None) -> None:
        super().__init__()
        self._kind = kind
        self._large = large
        self._ink = ink
        width, height = (130, 100) if large else (46, 52)
        if kind == "draft":
            width, height = 82, 82
        self.setFixedSize(width, height)

    def set_kind(self, kind: str) -> None:
        self._kind = kind
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        palette = theme.active_palette()
        ink = QColor({
            "text": "#7050CC", "mixed": "#007F82",
            "warning": theme.LIGHT.warning, "danger": theme.LIGHT.danger,
            "success": "#008963", "blank": theme.LIGHT.text_faint,
        }.get(self._kind, theme.LIGHT.accent))
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.translate(self.width() / 2, self.height() / 2)
            if self._large:
                self._decoration(painter, palette)
                painter.scale(1.7, 1.7)

            if self._kind == "draft":
                painter.scale(1.48, 1.48)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.save()
            painter.rotate(-12)
            gradient = QLinearGradient(0, -22, 0, 20)
            gradient.setColorAt(0, ink.lighter(155))
            gradient.setColorAt(1, ink)
            painter.setBrush(gradient)
            painter.drawRoundedRect(QRectF(-18, -22, 31, 41), 3.8, 3.8)
            painter.restore()

            painter.rotate(4)
            page = QRectF(-13, -19, 31, 41)
            painter.setBrush(theme.with_alpha(palette.page_shadow, .14))
            painter.drawRoundedRect(page.translated(0, 1.5), 3.5, 3.5)
            painter.setPen(QPen(QColor("#C4CFE1"), .9))
            painter.setBrush(Qt.GlobalColor.white)
            painter.drawRoundedRect(page, 3.5, 3.5)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(ink)
            painter.drawRoundedRect(QRectF(-8, -13, 11, 2.4), 1.2, 1.2)
            painter.setBrush(QColor("#CDD7E8"))
            for y, length in ((-6, 21), (-2, 17), (2, 11)):
                painter.drawRoundedRect(QRectF(-8, y, length, 1.6), .8, .8)
            painter.setPen(QPen(ink, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            if self._kind == "draft":
                if self._ink is not None and not self._ink.isNull():
                    painter.setRenderHint(QPainter.SmoothPixmapTransform)
                    area = QRectF(-9, 6, 22, 12)
                    size = self._ink.size().toSizeF().scaled(area.size(), Qt.KeepAspectRatio)
                    target = QRectF(area.topLeft(), size)
                    target.moveCenter(area.center())
                    painter.drawImage(target, self._ink)
                else:
                    painter.drawLine(QPointF(-8, 10), QPointF(2, 10))
                    painter.drawLine(QPointF(-8, 14), QPointF(0, 14))
                self._pencil(painter)
                return
            if self._kind == "blank":
                return
            if self._kind in ("danger", "warning"):
                painter.setBrush(ink)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(QPointF(8, 11), 6.6, 6.6)
                painter.setPen(QPen(Qt.GlobalColor.white, 1.7, Qt.PenStyle.SolidLine,
                                    Qt.PenCapStyle.RoundCap))
                painter.drawLine(QPointF(8, 7.5), QPointF(8, 11.5))
                painter.drawPoint(QPointF(8, 14.5))
            elif self._kind == "text":
                painter.drawLine(QPointF(-8, 9), QPointF(0, 9))
                painter.drawLine(QPointF(-4, 9), QPointF(-4, 16))
                painter.drawLine(QPointF(4, 10), QPointF(13, 10))
                painter.drawLine(QPointF(4, 14), QPointF(10, 14))
            else:
                stroke = QPainterPath(QPointF(-8, 14))
                stroke.cubicTo(3, 10, 0, -1, -3, 11)
                stroke.cubicTo(-6, 21, 3, 6, 4, 11)
                stroke.cubicTo(5, 15, 8, 7, 13, 10)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(stroke)
                painter.drawLine(QPointF(-1, 16), QPointF(12, 14))
            if self._large:
                self._emblem(painter, palette)

    @staticmethod
    def _pencil(painter: QPainter) -> None:
        painter.translate(7, 16)
        painter.rotate(27)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(32, 45, 70, 32))
        painter.drawRoundedRect(QRectF(-2.2, -35, 7, 36), 3, 3)
        painter.setBrush(QColor("#EB997F"))
        painter.drawRoundedRect(QRectF(-3.1, -37, 6.2, 8), 1.7, 1.7)
        painter.setBrush(QColor("#F6D3A5"))
        painter.drawPolygon([QPointF(-3.1, -6), QPointF(0, 1), QPointF(3.1, -6)])
        painter.setBrush(QColor("#28334A"))
        painter.drawPolygon([QPointF(-1.15, -1.6), QPointF(0, 1), QPointF(1.15, -1.6)])
        for top, height, colours in (
            (-30, 24, ("#DE7709", "#FFDF76", "#FFBA23", "#D57A0A")),
            (-33, 3, ("#66758D", "#F5FAFF", "#D7E2EE", "#627087")),
        ):
            fill = QLinearGradient(-3.1, 0, 3.1, 0)
            for stop, colour in zip((0, .28, .68, 1), colours):
                fill.setColorAt(stop, QColor(colour))
            painter.fillRect(QRectF(-3.1, top, 6.2, height), fill)

    @staticmethod
    def _decoration(painter: QPainter, palette: theme.Palette) -> None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(palette.accent_soft))
        painter.drawEllipse(QPointF(0, 0), 47, 47)
        for x, y, size in ((-54, 6, 6), (44, -30, 7), (53, -15, 3)):
            painter.setBrush(theme.with_alpha(palette.handle, .65))
            painter.drawPolygon([QPointF(x + i * size, y + j * size) for i, j in (
                (0, -1), (.25, -.25), (1, 0), (.25, .25),
                (0, 1), (-.25, .25), (-1, 0), (-.25, -.25))])

    def _emblem(self, painter: QPainter, palette: theme.Palette) -> None:
        painter.translate(17, 15)
        painter.setPen(QPen(QColor(palette.surface), 1.6))
        painter.setBrush(QColor(palette.accent))
        painter.drawEllipse(QPointF(), 9.5, 9.5)
        painter.setPen(QPen(Qt.GlobalColor.white, 1.4, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap))
        if self._kind == "search":
            painter.drawEllipse(QPointF(-1, -1), 3.4, 3.4)
            painter.drawLine(QPointF(1.5, 1.5), QPointF(4.5, 4.5))
        elif self._kind == "clock":
            painter.drawEllipse(QPointF(), 4.8, 4.8)
            painter.drawPolyline([QPointF(0, -2.6), QPointF(), QPointF(2, 1.2)])
        else:
            painter.drawLine(-4, 0, 4, 0)
            painter.drawLine(0, -4, 0, 4)


def row_label(value: str, *, title: bool = False) -> FileNameLabel:
    """Conservar el texto completo para accesibilidad y adaptar el visible al ancho."""
    label = FileNameLabel()
    label.setObjectName("SectionTitle" if title else "Hint")
    label.setStyleSheet("font-size: 14px; font-weight: 600;" if title else "")
    # Un nombre latino en una interfaz árabe se alinea también con la miniatura.
    edge = Qt.AlignmentFlag.AlignRight if label.isRightToLeft() else Qt.AlignmentFlag.AlignLeft
    label.setAlignment(edge | Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignVCenter)
    label.set_name(value)
    return label


class DocumentRow(QWidget):
    """El título, los metadatos y el marcador comparten márgenes en ambas listas."""

    def __init__(self, kind: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.selected = False
        layout = QHBoxLayout(self)
        layout.setContentsMargins(Space.MD, 10, Space.LG, 10)
        layout.setSpacing(Space.MD)
        layout.addWidget(PaperArt(kind))
        self.content = QVBoxLayout()
        self.content.setSpacing(5)
        layout.addLayout(self.content, 1)
        layout.addSpacing(20 + Space.MD)

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self.selected:
            return
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            offset = Space.LG + 10
            painter.translate(offset if self.isRightToLeft() else self.width() - offset,
                              self.height() / 2)
            painter.setBrush(QColor(theme.active_palette().accent))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(), 9.5, 9.5)
            painter.setPen(QPen(Qt.GlobalColor.white, 1.8, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPolyline([QPointF(-4, 0), QPointF(-1, 3), QPointF(4, -3)])


class DocumentList(RowListWidget):
    """Actualizar únicamente las dos marcas que cambian con la selección."""

    def selectionChanged(self, selected, deselected) -> None:  # noqa: N802
        super().selectionChanged(selected, deselected)
        for change, active in ((deselected, False), (selected, True)):
            for index in change.indexes():
                row = self.indexWidget(index)
                if isinstance(row, DocumentRow):
                    row.selected = active
                    row.update()
