"""Muestras de los estilos de tinta guardados en este equipo."""

from __future__ import annotations

from PySide6.QtCore import QLocale, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QSizePolicy, QWidget

from ..services.settings_store import MAX_INK_FAVORITES, InkStyle, SettingsStore
from . import theme
from .i18n import tr
from .ink_canvas import _Stroke
from .widgets import SectionTitle


class _Star(QAbstractButton):
    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(30, 30)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = theme.active_palette()
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            if self.hasFocus() or self.underMouse() or self.isDown():
                painter.setPen(QPen(QColor(p.handle), 1.5) if self.hasFocus() else Qt.NoPen)
                painter.setBrush(QColor(p.surface_alt))
                painter.drawRoundedRect(QRectF(1, 1, 28, 28), 5, 5)
            if not self.isEnabled():
                painter.setOpacity(.4)
            shape = QPainterPath(QPointF(15, 5.5))
            for x, y in ((18, 11.6), (24.7, 12.5), (19.8, 17.2), (21, 24),
                         (15, 20.8), (9, 24), (10.2, 17.2), (5.3, 12.5), (12, 11.6)):
                shape.lineTo(x, y)
            shape.closeSubpath()
            outline = p.warning if self.isChecked() else p.text_muted
            painter.setPen(QPen(QColor(outline), 1.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.setBrush(QColor("#ffc24a") if self.isChecked() else Qt.NoBrush)
            painter.drawPath(shape)


class _Sample(QAbstractButton):
    """Un trazo de ejemplo con el mismo plumín que utiliza el lienzo."""

    def __init__(self, number: int) -> None:
        super().__init__()
        self._number = number
        self.ink: InkStyle | None = None
        self._sample: _Stroke | None = None
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_Hover)
        self.setFixedHeight(34)
        self.setMinimumWidth(42)
        self.setMaximumWidth(66)
        self.setContextMenuPolicy(Qt.ActionsContextMenu)
        self.remove = QAction(tr("Quitar estilo de favoritos"), self)
        self.remove.setShortcuts([Qt.Key_Delete, Qt.Key_Backspace])
        self.remove.setShortcutContext(Qt.WidgetShortcut)
        self.addAction(self.remove)
        self.hide()

    def set_ink(self, ink: InkStyle | None) -> None:
        if self.ink == ink:
            return
        self.ink = ink
        self.setVisible(ink is not None)
        if not ink:
            self._sample = None
            return
        instrument = tr("Pluma") if ink.fountain else tr("Bolígrafo")
        width = QLocale().toString(ink.width, "f", 1)
        label = f"{tr('Estilo favorito {0}', self._number)} · {instrument} · {width} px · {ink.colour}"
        self.setAccessibleName(label)
        self.setToolTip(label)
        line = QPainterPath(QPointF(2, 17))
        line.cubicTo(10, 11, 17, -3, 21, 4)
        line.cubicTo(24, 10, 6, 22, 12, 19)
        line.cubicTo(16, 17, 26, 6, 27, 11)
        line.cubicTo(28, 18, 34, 9, 40, 10)
        self._sample = _Stroke(line.pointAtPercent(0), QColor(ink.colour), ink.width,
                               1, 1, ink.fountain)
        for i in range(1, 65):
            self._sample.append(line.pointAtPercent(i / 64), 1, i == 64)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._sample is None:
            return
        p = theme.active_palette()
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            if not self.isEnabled():
                painter.setOpacity(.5)
            highlighted = self.isChecked() or self.hasFocus()
            border = p.handle if highlighted else p.border_strong if self.underMouse() else p.border
            paper = "#fffefb" if p.dark else p.surface
            if self._sample.color.lightness() > 200:
                paper = "#596579"
            painter.setBrush(QColor(paper))
            painter.setPen(QPen(QColor(border), 2 if highlighted else 1))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 6, 6)
            painter.setBrush(Qt.NoBrush)
            painter.translate(self.width() / 2, self.height() / 2)
            painter.scale(min(1., (self.width() - 8) / 46), 1)
            painter.translate(-21, -11)
            self._sample.paint(painter)


class InkFavorites(QWidget):
    """Última herramienta de escritura y hasta cuatro combinaciones reutilizables."""

    selected = Signal(bool, QColor, float)

    def __init__(self, settings: SettingsStore) -> None:
        super().__init__()
        self._settings = settings
        self._current = settings.last_ink_style
        self._styles = list(settings.ink_favorites)
        self._defer = QTimer(self, singleShot=True, interval=240)
        self._defer.timeout.connect(self._save)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.setAccessibleName(tr("Favoritos"))
        self._title = SectionTitle(self.accessibleName())
        self._title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        layout.addWidget(self._title, 1)
        self.samples = [_Sample(i + 1) for i in range(MAX_INK_FAVORITES)]
        for button in self.samples:
            layout.addWidget(button)
            button.clicked.connect(lambda _, b=button: self._select(b))
            button.remove.triggered.connect(lambda _, b=button: self._remove(b.ink))
        self.star = _Star()
        self.star.clicked.connect(self._toggle)
        layout.addWidget(self.star)
        self.setFixedHeight(34)
        self._refresh()

    def last_style(self) -> tuple[bool, QColor, float] | None:
        ink = self._current
        return (ink.fountain, QColor(ink.colour), ink.width) if ink else None

    def set_current(self, fountain: bool, colour: QColor, width: float) -> None:
        if not colour.isValid() or not 0.5 <= width <= 8:
            return
        style = InkStyle(fountain, colour.name(), float(width))
        if style != self._current:
            self._current = style
            self._refresh()
            # El deslizador de grosor puede emitir muchos cambios por segundo.
            if self.isVisible():
                self._defer.start()
            else:
                self._save()

    def _select(self, button: _Sample) -> None:
        ink = button.ink
        if ink:
            self._current = ink
            self._refresh()
            self._save()
            self.selected.emit(ink.fountain, QColor(ink.colour), ink.width)

    def _toggle(self) -> None:
        if self._current in self._styles:
            self._remove(self._current)
        elif self._current and len(self._styles) < MAX_INK_FAVORITES:
            self._styles.append(self._current)
            self._refresh()
            self._save()

    def _remove(self, style: InkStyle | None) -> None:
        if style in self._styles:
            self._styles.remove(style)
            self._refresh()
            self._save()
            self.star.setFocus()

    def _refresh(self) -> None:
        count = len(self._styles)
        active = self._current in self._styles
        self.star.setChecked(active)
        self.star.setEnabled(self._current is not None and (active or count < MAX_INK_FAVORITES))
        label = tr("Quitar estilo de favoritos") if active else tr("Guardar estilo en favoritos")
        if not active and count == MAX_INK_FAVORITES:
            label = f"{count}/{count} · " + tr("Quitar estilo de favoritos")
        self.star.setToolTip(label)
        self.star.setAccessibleName(label)
        self._fit_title()
        for i, button in enumerate(self.samples):
            button.set_ink(self._styles[i] if i < count else None)
            button.setChecked(button.ink is not None and button.ink == self._current)

    def _fit_title(self) -> None:
        available = self.width() - self.star.width() - 6 - len(self._styles) * 50
        self._title.setVisible(not self._styles or available >= self._title.sizeHint().width())

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._fit_title()
        super().resizeEvent(event)

    def _save(self) -> None:
        self._defer.stop()
        self._settings.save_ink_styles(self._current, tuple(self._styles))

    def hideEvent(self, event) -> None:  # noqa: N802
        if self._defer.isActive():
            self._save()
        super().hideEvent(event)
