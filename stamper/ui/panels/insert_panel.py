"""Herramientas para añadir una firma, un archivo o texto al documento."""

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import (QColor, QFontMetricsF, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from .. import icons, theme
from ..i18n import tr
from ..widgets import LabeledButton, SectionTitle, Separator

HEADER_HEIGHT = 48


class DrawButton(QPushButton):
    """Acceso a la mesa de firma con una vista de detalle de la portada."""

    compact_changed = Signal(bool)

    def __init__(self, cover: QPixmap) -> None:
        super().__init__(tr("Dibujar firma"))
        self._cover = cover
        self._detail = QPixmap()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setToolTip(tr("Dibuja tu firma o abre un PDF o una imagen para firmar encima."))
        self.set_compact(False)

    def set_compact(self, compact: bool) -> None:
        self.setFixedHeight(76 if compact else 112)
        self.compact_changed.emit(compact)

    def paintEvent(self, event) -> None:
        compact = self.height() < 90
        rtl = self.isRightToLeft()
        area = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        with QPainter(self) as painter:
            painter.setRenderHints(QPainter.RenderHint.Antialiasing |
                                   QPainter.RenderHint.SmoothPixmapTransform)
            clip = QPainterPath()
            clip.addRoundedRect(area, 6, 6)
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
            if self.underMouse() or self.isDown():
                painter.fillRect(area, QColor(22, 38, 70, 22 if self.isDown() else 9))
            painter.setClipping(False)
            painter.setPen(QPen(QColor("#1548CC" if self.hasFocus() else "#E6DFD2"),
                                1.5 if self.hasFocus() else 1))
            painter.drawPath(clip)
            font = theme.display_font(25 if compact else 30)
            label = self.text()
            avail = area.width() * .52
            metrics = QFontMetricsF(font)
            if metrics.horizontalAdvance(label) > avail:
                font.setPixelSize(max(13, int(font.pixelSize() * avail / metrics.horizontalAdvance(label))))
            painter.setFont(font)
            painter.setPen(QColor("#17213D"))
            inset = 18
            box = area.adjusted(inset, 0, -inset, 0)
            if not compact:
                box.translate(0, -13)
            painter.drawText(box, Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter, label)
            if not compact:
                arrow = "arrow-left" if rtl else "arrow-right"
                x = self.width() - inset - 24 if rtl else inset
                painter.drawPixmap(x, 64, icons.pixmap(arrow, "#17213D", 24,
                                                       self.devicePixelRatioF(), 1.6))


class InsertPanel(QFrame):
    def __init__(self, cover: QPixmap) -> None:
        super().__init__()
        self.setObjectName("InsertPanel")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        # Si aún no hay capas, el título ocupa el lugar de las pestañas.
        title = SectionTitle(tr("Añadir"))
        title.setContentsMargins(16, 0, 16, 0)
        title.setFixedHeight(HEADER_HEIGHT - 1)
        line = Separator()
        outer.addWidget(title)
        outer.addWidget(line)
        layout = QVBoxLayout()
        outer.addLayout(layout)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        self.draw = DrawButton(cover)
        self.draw.compact_changed.connect(title.setHidden)
        self.draw.compact_changed.connect(line.setHidden)
        layout.addWidget(self.draw)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.image = LabeledButton("image", tr("Firma o sello"), icon_size=17)
        self.text = LabeledButton("text", tr("Texto o fecha"), icon_size=17)
        row.addWidget(self.image, 1)
        row.addWidget(self.text, 1)
        layout.addLayout(row)


class _EditorTab(LabeledButton):
    """El icono y el texto comparten el color de la pestaña activa."""

    def __init__(self, symbol: str, title: str) -> None:
        super().__init__(symbol, title, icon_size=16)
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setFixedHeight(HEADER_HEIGHT)
        self.toggled.connect(self.refresh_icon)

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        colour = p.handle if self.isChecked() else p.text_muted
        self.setIcon(icons.icon(self._icon_name, colour, self._icon_size,
                                self.devicePixelRatioF(), spacing=5, rtl=self.isRightToLeft()))


class EditorSwitch(QWidget):
    """Permite volver a añadir sin sustituir el elemento que se está editando."""

    def __init__(self) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.add = _EditorTab("plus", tr("Añadir"))
        self.edit = _EditorTab("pencil", tr("Editar"))
        row.addWidget(self.add, 1)
        row.addWidget(self.edit, 1)
        self.refresh_icon()
        self.set_state(0, False)

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        self.setStyleSheet(f"""
            QPushButton {{
                background: transparent; color: {p.text_muted};
                border: none; border-radius: 0; border-bottom: 1px solid {p.border};
                padding: 1px 2px 0; font-size: 14px; font-weight: 500;
            }}
            QPushButton:checked {{
                color: {p.handle}; font-weight: 600;
                border-bottom: 2px solid {p.handle}; padding-top: 2px;
            }}
            QPushButton:hover, QPushButton:focus {{ background: {p.surface_alt}; }}
            QPushButton:pressed {{ background: {p.border}; }}
        """)

    def set_state(self, count: int, editing: bool) -> None:
        self.setVisible(count > 0)
        self.edit.setText(tr("Editar") + (f"  ({count})" if count > 1 else ""))
        (self.edit if editing else self.add).setChecked(True)
