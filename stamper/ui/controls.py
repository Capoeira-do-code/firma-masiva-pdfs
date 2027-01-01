"""Campos de búsqueda e interruptores que conservan las acciones de teclado de Qt."""

from PySide6.QtCore import QEasingCurve, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QCheckBox, QLineEdit, QSizePolicy, QWidget

from . import icons, theme


class SearchField(QLineEdit):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Search")
        self.setClearButtonEnabled(True)
        self.setMinimumHeight(38)
        self._lens = self.addAction(icons.icon("search", theme.active_palette().handle, 16,
                                              self.devicePixelRatioF()),
                                    QLineEdit.ActionPosition.LeadingPosition)
        self._lens.triggered.connect(lambda: self.setFocus())

    def refresh_icon(self) -> None:
        self._lens.setIcon(icons.icon("search", theme.active_palette().handle, 16,
                                      self.devicePixelRatioF()))


class Switch(QCheckBox):
    """Interruptor animado. QCheckBox mantiene foco, atajos y accesibilidad."""

    TEXT_OFFSET = 50

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._fraction = 0.
        self._motion = QVariantAnimation(self)
        self._motion.setDuration(150)
        self._motion.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._motion.valueChanged.connect(self._step)
        self.toggled.connect(self._move)

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = self.fontMetrics()
        width = self.TEXT_OFFSET + metrics.horizontalAdvance(self.text()) if self.text() else 40
        return QSize(width, max(26, metrics.height()))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return self.sizeHint()

    def hitButton(self, pos) -> bool:  # noqa: N802
        return self.rect().contains(pos)

    def _step(self, value: float) -> None:
        self._fraction = value
        self.update()

    def _move(self, checked: bool) -> None:
        self._motion.stop()
        if not self.isVisible():
            self._step(float(checked))
            return
        self._motion.setStartValue(self._fraction)
        self._motion.setEndValue(float(checked))
        self._motion.start()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = theme.active_palette()
        rtl = self.isRightToLeft()
        t = self._fraction if self._motion.state() == QVariantAnimation.State.Running else float(self.isChecked())
        track = QRectF(self.width() - 38 if rtl else 2, (self.height() - 22) / 2, 36, 22)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            if not self.isEnabled():
                painter.setOpacity(.48)
            if self.hasFocus():
                painter.setBrush(QColor(p.handle))
                painter.drawRoundedRect(track.adjusted(-2, -2, 2, 2), 13, 13)
                painter.setBrush(QColor(p.surface))
                painter.drawRoundedRect(track.adjusted(-1, -1, 1, 1), 12, 12)
            base = QColor(p.border_strong)
            on = QColor(p.accent_hover if self.underMouse() else p.accent)
            painter.setBrush(QColor.fromRgbF(*(a + (b - a) * t for a, b in
                                                zip(base.getRgbF(), on.getRgbF()))))
            painter.drawRoundedRect(track, 11, 11)
            x = track.x() + 2 + (1 - t if rtl else t) * 14
            knob = QRectF(x, track.y() + 2, 18, 18)
            painter.setBrush(QColor(0, 0, 0, 40))
            painter.drawEllipse(knob.translated(0, 1))
            painter.setBrush(Qt.GlobalColor.white)
            painter.drawEllipse(knob)
            if self.text():
                painter.setPen(QColor(p.text))
                box = self.rect().adjusted(0, 0, -self.TEXT_OFFSET, 0) if rtl else (
                    self.rect().adjusted(self.TEXT_OFFSET, 0, 0, 0))
                painter.drawText(box, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeading,
                                 self.text())
