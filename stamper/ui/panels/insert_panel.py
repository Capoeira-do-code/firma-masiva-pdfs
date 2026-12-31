"""Herramientas para añadir una firma, un archivo o texto al documento."""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (QColor, QFontMetricsF, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from .. import icons, theme
from ..i18n import tr
from ..widgets import LabeledButton


class DrawButton(QPushButton):
    """Acceso a la mesa de firma con una vista de detalle de la portada."""

    def __init__(self, cover: QPixmap) -> None:
        super().__init__(tr("Dibujar firma"))
        self._cover = cover
        self._detail = QPixmap()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setToolTip(tr("Dibuja tu firma o abre un PDF o una imagen para firmar encima."))
        self.set_compact(False)

    def set_compact(self, compact: bool) -> None:
        self.setFixedHeight(68 if compact else 118)

    def paintEvent(self, event) -> None:
        compact = self.height() < 90
        rtl = self.isRightToLeft()
        active = self.underMouse() or self.hasFocus()
        area = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        with QPainter(self) as painter:
            painter.setRenderHints(QPainter.RenderHint.Antialiasing |
                                   QPainter.RenderHint.SmoothPixmapTransform)
            clip = QPainterPath()
            clip.addRoundedRect(area, 9, 9)
            painter.setClipPath(clip)
            painter.save()
            if rtl:
                painter.translate(self.width(), 0)
                painter.scale(-1, 1)
            paper = QColor("#F6EEE1")
            painter.fillRect(area, paper)
            if not self._cover.isNull():
                # Se mantiene visible la punta del plumín al redimensionar el panel.
                destination = QRectF(self.width() * .38, 0, self.width() * .62, self.height())
                pixels = round(destination.width() * self.devicePixelRatioF())
                if self._detail.width() != pixels:
                    self._detail = self._cover.scaledToWidth(pixels, Qt.TransformationMode.SmoothTransformation)
                w, h = self._detail.width(), self._detail.height()
                crop_h = w * destination.height() / destination.width()
                source = QRectF(0, .575 * h - .64 * crop_h, w, crop_h)
                painter.drawPixmap(destination, self._detail, source)
                fade = QLinearGradient(destination.topLeft(), destination.topRight())
                fade.setColorAt(0, paper)
                fade.setColorAt(.25, paper)
                fade.setColorAt(.65, theme.with_alpha(paper.name(), 0))
                painter.fillRect(area, fade)
            painter.restore()
            if self.isDown():
                painter.fillRect(area, QColor(22, 38, 70, 18))
            painter.setClipping(False)
            painter.setPen(QPen(QColor("#1548CC" if active else "#E6DFD2"), 1.5 if active else 1))
            painter.drawPath(clip)
            font = theme.display_font(25 if compact else 30)
            label = self.text()
            avail = area.width() * .52
            metrics = QFontMetricsF(font)
            if metrics.horizontalAdvance(label) > avail:
                font.setPixelSize(max(13, int(font.pixelSize() * avail / metrics.horizontalAdvance(label))))
            painter.setFont(font)
            painter.setPen(QColor("#123FC6" if active else "#17213D"))
            inset = 18
            box = area.adjusted(inset, 0, -inset, 0)
            if not compact:
                box.translate(0, -14)
            painter.drawText(box, Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter, label)
            if not compact:
                arrow = "arrow-left" if rtl else "arrow-right"
                x = self.width() - inset - 25 if rtl else inset
                painter.drawPixmap(x, 69, icons.pixmap(arrow, "#123FC6", 25,
                                                       self.devicePixelRatioF(), 1.5))


class InsertPanel(QFrame):
    def __init__(self, cover: QPixmap) -> None:
        super().__init__()
        self.setObjectName("InsertPanel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        self.draw = DrawButton(cover)
        layout.addWidget(self.draw)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.image = LabeledButton("image", tr("Firma o sello"), icon_size=16)
        self.text = LabeledButton("text", tr("Texto o fecha"), icon_size=16)
        row.addWidget(self.image, 1)
        row.addWidget(self.text, 1)
        layout.addLayout(row)


class EditorSwitch(QWidget):
    """Permite volver a añadir sin sustituir el elemento que se está editando."""

    def __init__(self) -> None:
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 6)
        switch = QFrame()
        switch.setObjectName("ModeSwitch")
        outer.addWidget(switch)
        row = QHBoxLayout(switch)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(2)
        self.add = LabeledButton("plus", tr("Añadir"))
        self.edit = LabeledButton("pencil", tr("Editar"))
        for button in (self.add, self.edit):
            button.setCheckable(True)
            button.setAutoExclusive(True)
            row.addWidget(button, 1)
        self.set_state(0, False)

    def set_state(self, count: int, editing: bool) -> None:
        self.setVisible(count > 0)
        self.edit.setText(tr("Editar") + (f"  ({count})" if count > 1 else ""))
        (self.edit if editing else self.add).setChecked(True)
