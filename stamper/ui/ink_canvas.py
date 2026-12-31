"""Lienzo de firma. La tinta y el recorte se guardan en coordenadas del papel."""

from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (QColor, QCursor, QImage, QKeySequence, QPainter,
                           QPainterPath, QPen, QPixmap, QTransform)
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import theme
from .i18n import tr

_MAX_SIDE = 4096
_HISTORY = 80
_MAX_ZOOM = 8.0


def _bounded_size(rect: QRectF, scale: float, limit: int) -> QSize:
    factor = min(scale, limit / max(rect.width(), rect.height()))
    return QSize(max(1, round(rect.width() * factor)),
                 max(1, round(rect.height() * factor)))


class _Stroke:
    """Curvas entre puntos medios, con extremos redondos y presión de lápiz."""

    def __init__(self, point: QPointF, color: QColor, width: float, pressure: float,
                 fit: float) -> None:
        self.color = color
        self.width = width / fit
        self.fit = fit
        self.last = point
        self._pressure = pressure
        self.parts = [(self._weight(), QPainterPath(point))]

    def _weight(self) -> float:
        return self.width * (0.35 + 0.65 * self._pressure)

    def append(self, point: QPointF, pressure: float, finish: bool) -> None:
        weight, path = self.parts[-1]
        # Filtrar pequeñas variaciones evita cambios bruscos de grosor y
        # permite pintar de una vez los tramos de presión uniforme.
        if not finish:
            self._pressure += (pressure - self._pressure) * 0.4
            if abs(self._weight() - weight) > self.width * 0.06:
                path = QPainterPath(path.currentPosition())
                self.parts.append((self._weight(), path))
        end = point if finish else (point + self.last) / 2
        path.quadTo(self.last, end)
        self.last = point

    def bounds(self) -> QRectF:
        rect = QRectF()
        for width, path in self.parts:
            r = width / 2
            rect = rect.united(path.boundingRect().adjusted(-r, -r, r, r))
        return rect

    def paint(self, painter: QPainter) -> None:
        for width, path in self.parts:
            if path.isEmpty():  # Un toque basta para poner el punto de una i.
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(self.color)
                painter.drawEllipse(path.currentPosition(), width / 2, width / 2)
                painter.setBrush(Qt.BrushStyle.NoBrush)
            else:
                painter.setPen(QPen(self.color, width, Qt.PenStyle.SolidLine,
                                    Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                painter.drawPath(path)


@dataclass(frozen=True, slots=True)
class _State:
    strokes: tuple[_Stroke, ...] = ()
    crop: QRectF | None = None


class InkCanvas(QWidget):
    """Firma manuscrita, opcionalmente sobre una imagen de referencia."""

    changed = Signal()
    zoom_changed = Signal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setTabletTracking(True)
        self._color = QColor("#172239")
        self._width = 2.5
        self._zoom = 1.0
        self._pan = QPointF()
        self._base = QImage()
        self._reduced = QImage()
        self._paper = QRectF()
        self._history = [_State()]
        self._index = 0
        self._crop_mode = False
        self._space = False
        self._action = ""
        self._origin = QPointF()
        self._stroke: _Stroke | None = None
        self._selection: QRectF | None = None
        self._update_cursor()

    def sizeHint(self) -> QSize:   # noqa: N802
        return QSize(600, 300)

    @property
    def _state(self) -> _State:
        return self._history[self._index]

    @property
    def has_ink(self) -> bool:
        return bool(self._state.strokes)

    @property
    def has_crop(self) -> bool:
        return self._state.crop is not None

    @property
    def can_undo(self) -> bool:
        return self._index > 0

    @property
    def can_redo(self) -> bool:
        return self._index < len(self._history) - 1

    @property
    def zoom(self) -> float:
        return self._zoom

    @property
    def crop_mode(self) -> bool:
        return self._crop_mode

    def set_base(self, image: QImage | None) -> None:
        self._cancel()
        self._crop_mode = False
        self._update_cursor()
        self._base = QImage()
        self._reduced = QImage()
        if image is not None and not image.isNull():
            size = _bounded_size(QRectF(image.rect()), 1, _MAX_SIDE)
            if image.size() != size:
                image = image.scaled(size, Qt.AspectRatioMode.IgnoreAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
            self._base = QImage(image)
            if self._base.devicePixelRatio() != 1:
                self._base.setDevicePixelRatio(1)
        self._paper = QRectF(self._base.rect())
        self._pan = QPointF()
        self._history = [_State()]
        self._index = 0
        self.set_zoom(1)
        self._notify()

    def set_pen(self, color: QColor, width: float) -> None:
        if color.isValid() and math.isfinite(width):
            self._color = QColor(color)
            self._width = min(48.0, max(0.25, width))
            self._update_cursor()

    def set_crop_mode(self, enabled: bool) -> None:
        self._cancel()
        self._crop_mode = bool(enabled)
        self._update_cursor()

    def _notify(self) -> None:
        self.update()
        self.changed.emit()

    def _commit(self, state: _State) -> None:
        # Compartir los trazos terminados evita guardar copias del mapa de bits.
        start = max(0, self._index + 1 - _HISTORY)
        self._history = self._history[start:self._index + 1]
        self._history.append(state)
        self._index = len(self._history) - 1
        self._notify()

    def undo(self) -> None:
        self._cancel()
        if self.can_undo:
            self._index -= 1
            self._notify()

    def redo(self) -> None:
        self._cancel()
        if self.can_redo:
            self._index += 1
            self._notify()

    def clear(self) -> None:
        self._cancel()
        if self.has_ink or self.has_crop:
            self._commit(_State())

    def clear_crop(self) -> None:
        self._cancel()
        if self.has_crop:
            self._commit(_State(self._state.strokes))

    def _ink_bounds(self) -> QRectF:
        bounds = QRectF()
        for stroke in self._state.strokes:
            bounds = bounds.united(stroke.bounds())
        pad = 5 / self._state.strokes[0].fit
        return bounds.intersected(self._paper).adjusted(-pad, -pad, pad, pad)

    def relative_ink_bounds(self) -> QRectF:
        """El mismo encuadre del PNG, en fracciones del papel de referencia."""
        if not self.has_ink or self._paper.isEmpty():
            return QRectF()
        rect = self._ink_bounds()
        w, h = self._paper.width(), self._paper.height()
        return QRectF(rect.x() / w, rect.y() / h, rect.width() / w, rect.height() / h)

    def export_image(self, include_base: bool, *, max_side: int | None = None) -> QImage:
        """Pinta directamente a la resolución final, sin guías ni marcas de selección."""
        composite = include_base and not self._base.isNull()
        if not self.has_ink and not composite:
            return QImage()
        if composite:
            region = self._state.crop if self.has_crop else self._paper
        else:
            region = self._ink_bounds()
        if region.isEmpty():
            return QImage()
        if composite:
            # Un zoom fraccional puede devolver 99,999999999 en el borde
            # del píxel 100. Evitar que el recorte añada una columna ajena.
            eps = 1e-7
            region = QRectF(region.adjusted(eps, eps, -eps, -eps).toAlignedRect())
        limit = _MAX_SIDE if max_side is None else min(_MAX_SIDE, max(1, max_side))
        # No perder la resolución del documento al firmar con la vista ampliada.
        scale = 1 if composite else max(1.0, 3 * self._state.strokes[0].fit)
        size = _bounded_size(region, scale, limit)
        result = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
        if result.isNull():
            return result
        result.fill(Qt.GlobalColor.transparent)
        with QPainter(result) as painter:
            painter.scale(size.width() / region.width(), size.height() / region.height())
            painter.translate(-region.topLeft())
            # Conservar el margen transparente incluso al firmar en un borde.
            painter.setClipRect(self._paper)
            self._paint_content(painter, region if composite else None)
        return result

    # Vista. La escala de ajuste se recalcula al redimensionar el widget.
    def _sheet(self) -> QRectF:
        return QRectF(self.rect()) if self._paper.isEmpty() else self._paper

    def _fit(self) -> float:
        sheet = self._sheet()
        return min(max(1, self.width()) / max(1, sheet.width()),
                   max(1, self.height()) / max(1, sheet.height()))

    def _transform(self) -> QTransform:
        scale = self._fit() * self._zoom
        center = self._sheet().center() - self._pan
        return QTransform(scale, 0, 0, scale, self.width() / 2 - center.x() * scale,
                          self.height() / 2 - center.y() * scale)

    def _to_paper(self, pos: QPointF) -> QPointF:
        return self._transform().inverted()[0].map(pos)

    def _clamp_pan(self) -> None:
        sheet = self._sheet()
        scale = self._fit() * self._zoom
        dx = max(0, (sheet.width() - self.width() / scale) / 2)
        dy = max(0, (sheet.height() - self.height() / scale) / 2)
        self._pan = QPointF(min(dx, max(-dx, self._pan.x())),
                            min(dy, max(-dy, self._pan.y())))

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._clamp_pan()
        super().resizeEvent(event)

    def set_zoom(self, zoom: float) -> None:
        self._zoom_at(zoom, QRectF(self.rect()).center())

    def _zoom_at(self, zoom: float, pos: QPointF) -> None:
        zoom = min(_MAX_ZOOM, max(1.0, zoom))
        if self._zoom == zoom or self._action:
            return
        before = self._to_paper(pos)
        self._zoom = zoom
        self._pan += self._to_paper(pos) - before
        self._clamp_pan()
        self._update_cursor()
        self.update()
        self.zoom_changed.emit(zoom)

    def wheelEvent(self, event) -> None:  # noqa: N802
        delta = event.angleDelta().y() or event.pixelDelta().y()
        self._zoom_at(self._zoom * 1.2 ** min(8, max(-8, delta / 120)), event.position())
        event.accept()

    def _screen_image(self) -> QImage:
        """Reducir antes de interpolar evita perder líneas finas de PDF al alejar."""
        density = self._fit() * self._zoom * self.devicePixelRatioF()
        if density > .5:
            return self._base
        factor = 1 << int(math.log2(1 / density))
        size = self._base.size() / factor
        if size.isEmpty():
            return self._base
        if self._reduced.size() != size:
            self._reduced = self._base.scaled(size, Qt.AspectRatioMode.IgnoreAspectRatio,
                                              Qt.TransformationMode.SmoothTransformation)
        return self._reduced

    def _paint_content(self, painter: QPainter, base: QRectF | None, *,
                       screen: bool = False) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if base is not None:
            if screen:
                painter.drawImage(base, self._screen_image())
            else:
                painter.drawImage(base, self._base, base)
        for stroke in self._state.strokes:
            stroke.paint(painter)

    def paintEvent(self, event) -> None:  # noqa: N802
        colors = theme.active_palette()
        transform = self._transform()
        paper = transform.mapRect(self._sheet())
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor(colors.canvas))
            painter.fillRect(paper, Qt.GlobalColor.white)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if self._base.isNull():
                y = paper.top() + paper.height() * 0.72
                painter.setPen(QPen(QColor("#D4D7DC"), 1))
                painter.drawLine(QPointF(paper.left() + paper.width() * .09, y),
                                 QPointF(paper.right() - paper.width() * .09, y))
                if not self.has_ink and not self._stroke:
                    painter.setFont(theme.display_font(29, italic=True))
                    painter.setPen(QColor("#929AA7"))
                    painter.drawText(QRectF(paper.left(), y - 54, paper.width(), 42),
                                     Qt.AlignmentFlag.AlignCenter, tr("Firma aquí"))
            painter.save()
            painter.setClipRect(paper)
            painter.setTransform(transform)
            self._paint_content(painter, self._paper if not self._base.isNull() else None,
                                screen=True)
            if self._stroke:
                self._stroke.paint(painter)
            painter.restore()
            selection = self._selection or self._state.crop
            if selection is not None:
                rect = transform.mapRect(selection)
                shade = QPainterPath()
                shade.addRect(paper)
                shade.addRect(rect)
                painter.fillPath(shade, QColor(16, 23, 36, 75 if self._crop_mode else 35))
                painter.setPen(QPen(QColor(colors.handle), 1.5))
                painter.drawRect(rect)
                if self._crop_mode:
                    painter.setBrush(Qt.GlobalColor.white)
                    for point in (rect.topLeft(), rect.topRight(),
                                  rect.bottomLeft(), rect.bottomRight()):
                        painter.drawEllipse(point, 4, 4)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            border = colors.handle if self.hasFocus() else colors.border_strong
            painter.setPen(QPen(QColor(border), 1))
            painter.drawRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5))

    # Interacción con ratón, lápiz y teclado.
    def _hit(self, point: QPointF) -> tuple[Qt.CursorShape, QPointF | None]:
        rect = self._state.crop
        if rect is not None:
            for corner in (rect.topLeft(), rect.topRight(), rect.bottomLeft(), rect.bottomRight()):
                if (point - corner).manhattanLength() * self._fit() * self._zoom < 12:
                    diagonal = corner in (rect.topLeft(), rect.bottomRight())
                    cursor = (Qt.CursorShape.SizeFDiagCursor if diagonal
                              else Qt.CursorShape.SizeBDiagCursor)
                    return cursor, 2 * rect.center() - corner
            if rect.contains(point):
                return Qt.CursorShape.SizeAllCursor, None
        return Qt.CursorShape.CrossCursor, None

    def _update_cursor(self, pos: QPointF | None = None) -> None:
        if self._action == "pan":
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif self._space:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif self._crop_mode:
            self.setCursor(self._hit(self._to_paper(pos))[0] if pos else Qt.CursorShape.CrossCursor)
        else:
            # Una punta con halo blanco se distingue incluso sobre papel oscuro.
            dot = QPixmap(64, 64)
            dot.setDevicePixelRatio(2)
            dot.fill(Qt.GlobalColor.transparent)
            with QPainter(dot) as painter:
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(QPen(Qt.GlobalColor.white, 1.5))
                painter.setBrush(self._color)
                radius = min(14, max(2, self._width * self._zoom / 2))
                painter.drawEllipse(QPointF(16, 16), radius, radius)
            self.setCursor(QCursor(dot, 16, 16))

    def _cancel(self) -> None:
        if self._action:
            self._action = ""
            self._stroke = None
            self._selection = None
            self._update_cursor()
            self.update()

    def _press(self, pos: QPointF, pressure: float, pan: bool = False) -> None:
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        if pan or self._space:
            self._action = "pan"
            self._origin = pos
            self._update_cursor()
            return
        point = self._to_paper(pos)
        if not self._sheet().contains(point):
            return
        if self._paper.isEmpty():
            self._paper = self._sheet()
        self._origin = point
        if self._crop_mode:
            cursor, opposite = self._hit(point)
            self._action = "move" if cursor == Qt.CursorShape.SizeAllCursor else "crop"
            if opposite is not None:
                self._origin = opposite
        else:
            self._action = "draw"
            self._stroke = _Stroke(point, self._color, self._width, pressure, self._fit())
        self.update()

    def _move(self, pos: QPointF, pressure: float = 1, finish: bool = False) -> None:
        if not self._action:
            if self._crop_mode:
                self._update_cursor(pos)
            return
        point = self._to_paper(pos)
        if self._action == "pan":
            self._pan += (pos - self._origin) / (self._fit() * self._zoom)
            self._origin = pos
            self._clamp_pan()
        elif self._action == "move":
            rect = self._state.crop.translated(point - self._origin)
            rect.moveLeft(max(0, min(rect.left(), self._paper.width() - rect.width())))
            rect.moveTop(max(0, min(rect.top(), self._paper.height() - rect.height())))
            self._selection = rect
        elif self._action == "crop":
            self._selection = QRectF(self._origin, point).normalized().intersected(self._paper)
        elif self._stroke:
            distance = (point - self._stroke.last).manhattanLength() * self._fit() * self._zoom
            if finish or distance >= 0.35:
                self._stroke.append(point, pressure, finish)
        self.update()

    def _release(self, pos: QPointF) -> None:
        if not self._action:
            return
        self._move(pos, finish=True)
        stroke, crop = self._stroke, self._selection
        self._cancel()
        if stroke:
            self._commit(_State((*self._state.strokes, stroke), self._state.crop))
        elif crop and crop != self._state.crop:
            if min(crop.width(), crop.height()) * self._fit() * self._zoom >= 4:
                self._commit(_State(self._state.strokes, crop))

    def mousePressEvent(self, event) -> None:   # noqa: N802
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            self._press(event.position(), 1, event.button() == Qt.MouseButton.MiddleButton)
        else:
            event.ignore()

    def mouseMoveEvent(self, event) -> None:   # noqa: N802
        self._move(event.position())

    def mouseReleaseEvent(self, event) -> None:   # noqa: N802
        self._release(event.position())

    def tabletEvent(self, event) -> None:   # noqa: N802
        event.accept()
        if event.type() == QEvent.Type.TabletPress:
            self._press(event.position(), event.pressure())
        elif event.type() == QEvent.Type.TabletMove:
            self._move(event.position(), event.pressure())
        elif event.type() == QEvent.Type.TabletRelease:
            self._release(event.position())

    def keyPressEvent(self, event) -> None:   # noqa: N802
        if event.key() == Qt.Key.Key_Space:
            self._space = True
            self._update_cursor()
        elif event.key() == Qt.Key.Key_Escape and self._action:
            self._cancel()
        elif event.matches(QKeySequence.StandardKey.Undo):
            self.undo()
        elif event.matches(QKeySequence.StandardKey.Redo):
            self.redo()
        elif self._crop_mode and event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.clear_crop()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:   # noqa: N802
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space = False
            self._update_cursor()
        else:
            super().keyReleaseEvent(event)

    def focusOutEvent(self, event) -> None:   # noqa: N802
        self._space = False
        self._cancel()
        self._update_cursor()
        super().focusOutEvent(event)
