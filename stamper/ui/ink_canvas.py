"""Lienzo de firma. La tinta y el recorte se guardan en coordenadas del papel."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QLineF, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (QColor, QCursor, QImage, QKeySequence, QPainter,
                           QPainterPath, QPainterPathStroker, QPen, QPixmap,
                           QPointingDevice, QTransform)
from PySide6.QtWidgets import QSizePolicy, QWidget

from . import theme
from .i18n import tr

_MAX_SIDE = 4096
_HISTORY = 80
_MAX_ZOOM = 8.0
_MAX_STROKES = 4096
_MAX_POINTS = 100_000


def _bounded_size(rect: QRectF, scale: float, limit: int) -> QSize:
    factor = min(scale, limit / max(rect.width(), rect.height()))
    return QSize(max(1, round(rect.width() * factor)),
                 max(1, round(rect.height() * factor)))


class _Stroke:
    """Curvas entre puntos medios, con extremos redondos y presión de lápiz."""

    def __init__(self, point: QPointF, color: QColor, width: float, pressure: float,
                 fit: float, fountain: bool = False) -> None:
        self.color = color
        self.width = width / fit
        self.fit = fit
        self.last = point
        self._pressure = pressure
        self._fountain = fountain
        self._angle = .62 if fountain else 1.
        self.parts = [(self._weight(), QPainterPath(point))]
        self._clip: QRectF | None = None

    def _weight(self) -> float:
        return self.width * self._angle * (0.35 + 0.65 * self._pressure)

    def pen(self) -> tuple[QColor, float, bool]:
        return QColor(self.color), self.width * self.fit, self._fountain

    def append(self, point: QPointF, pressure: float, finish: bool) -> None:
        weight, path = self.parts[-1]
        # Filtrar pequeñas variaciones evita cambios bruscos de grosor y
        # permite pintar de una vez los tramos de presión uniforme.
        if not finish:
            self._pressure += (pressure - self._pressure) * 0.4
            if self._fountain:
                # La proyección perpendicular al filo inclinado del plumín
                # da perfiles finos y descendentes anchos, incluso con ratón.
                dx, dy = point.x() - self.last.x(), point.y() - self.last.y()
                length = math.hypot(dx, dy)
                if length:
                    spread = abs(.47 * dx + .88 * dy) / length
                    self._angle += (.32 + .81 * spread - self._angle) * .55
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
        return rect if self._clip is None else rect.intersected(self._clip)

    def vector(self, origin: QPointF, paper: QRectF) -> dict:
        """Solo curvas y grosores visibles. Sin muestras de presión ni eventos."""
        parts = []
        for weight, path in self.parts:
            row = [weight]
            # quadTo se almacena en Qt como una curva cúbica de tres puntos.
            for i in range(path.elementCount()):
                point = path.elementAt(i)
                row.extend((point.x - origin.x(), point.y - origin.y()))
            parts.append(row)
        data = {"color": self.color.name(QColor.NameFormat.HexArgb),
                "width": self.width, "pen": self.width * self.fit,
                "fountain": self._fountain, "parts": parts}
        bounds = self.bounds()
        if self._clip is not None or not paper.contains(bounds):
            # Un trazo que salía del papel debe seguir terminando en el borde.
            # Dejar espacio al suavizado en las aristas que no tocaban el borde.
            pad = 5 / self.fit
            clip = self._clip or bounds.adjusted(-pad, -pad, pad, pad).intersected(paper)
            clip = clip.translated(-origin)
            data["clip"] = list(clip.getRect())
        return data

    @classmethod
    def from_vector(cls, data: dict) -> _Stroke:
        """Validar la geometría antes de enviarla al motor gráfico."""
        color = data["color"]
        width, pen = data["width"], data["pen"]
        if (not re.fullmatch(r"#[a-fA-F0-9]{8}", color) or not 1e-8 < width <= 1e5
                or not .24 <= pen <= 49 or not isinstance(data["fountain"], bool)):
            raise ValueError
        parts = []
        for row in data["parts"]:
            if (not isinstance(row, list) or not row or len(row) % 6 != 3
                    or not 0 < row[0] <= 1e5 or not all(abs(v) <= 1e6 for v in row)):
                raise ValueError
            path = QPainterPath(QPointF(row[1], row[2]))
            for i in range(3, len(row), 6):
                path.cubicTo(*row[i:i + 6])
            parts.append((row[0], path))
        if not parts:
            raise ValueError
        stroke = cls(parts[-1][1].currentPosition(), QColor(color), pen, 1,
                     pen / width, data["fountain"])
        stroke.width = width
        stroke.parts = parts
        if "clip" in data:
            clip = data["clip"]
            if len(clip) != 4 or not all(abs(v) <= 1e6 for v in clip):
                raise ValueError
            stroke._clip = QRectF(*clip)
            if stroke.bounds().isEmpty():
                raise ValueError
        return stroke

    def touches(self, area: QPainterPath) -> bool:
        if not self.bounds().intersects(area.boundingRect()):
            return False
        # Intersectar la tinta real. Qt cierra las curvas abiertas si se
        # comprueba el camino sin grosor y detectaría el interior de la rúbrica.
        stroker = QPainterPathStroker()
        stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
        stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        for width, path in self.parts:
            if path.isEmpty():
                ink = QPainterPath()
                ink.addEllipse(path.currentPosition(), width / 2, width / 2)
            else:
                stroker.setWidth(width)
                ink = stroker.createStroke(path)
            if area.intersects(ink):
                return True
        return False

    def paint(self, painter: QPainter) -> None:
        if self._clip is not None:
            painter.save()
            painter.setClipRect(self._clip, Qt.ClipOperation.IntersectClip)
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
        if self._clip is not None:
            painter.restore()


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
        self._initial = self._history[0]
        self._index = 0
        self._crop_mode = False
        self._fountain = False
        self._eraser = False
        self._remaining: tuple[_Stroke, ...] | None = None
        self._guide = "dots"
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
    def modified(self) -> bool:
        return self._state != self._initial

    @property
    def last_pen(self) -> tuple[QColor, float, bool] | None:
        return self._state.strokes[-1].pen() if self.has_ink else None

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
        base = QImage()
        if image is not None and not image.isNull():
            size = _bounded_size(QRectF(image.rect()), 1, _MAX_SIDE)
            if image.size() != size:
                image = image.scaled(size, Qt.AspectRatioMode.IgnoreAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)
            base = QImage(image)
            if base.devicePixelRatio() != 1:
                base.setDevicePixelRatio(1)
        self._reset(base, QRectF(base.rect()), _State())

    def _reset(self, base: QImage, paper: QRectF, initial: _State) -> None:
        self._cancel()
        self._crop_mode = False
        self._base = base
        self._reduced = QImage()
        self._paper = paper
        self._pan = QPointF()
        self._initial = initial
        self._history = [initial]
        self._index = 0
        self.set_zoom(1)
        self._update_cursor()
        self._notify()

    def set_pen(self, color: QColor, width: float, *, fountain: bool = False) -> None:
        if color.isValid() and math.isfinite(width):
            self._color = QColor(color)
            self._width = min(48.0, max(0.25, width))
            self._fountain = fountain
            self._update_cursor()

    def set_guide(self, guide: str) -> None:
        self._guide = guide
        self.update()

    def set_eraser(self, enabled: bool) -> None:
        self._cancel()
        self._eraser = enabled
        if enabled:
            self._crop_mode = False
        self._update_cursor()

    def set_crop_mode(self, enabled: bool) -> None:
        self._cancel()
        self._crop_mode = bool(enabled)
        if enabled:
            self._eraser = False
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

    def add_normalized_strokes(self, strokes: list[list[tuple[float, float]]],
                               aspect: float) -> bool:
        """Encajar una firma externa en la vista sin los márgenes de su lienzo."""
        try:
            if (not math.isfinite(aspect) or not 0 < aspect <= 1000
                    or not 0 < len(strokes) <= _MAX_STROKES
                    or not 0 < sum(map(len, strokes)) <= _MAX_POINTS):
                return False
            lines = []
            left = top = math.inf
            right = bottom = 0.
            for stroke in strokes:
                points = []
                for x, y in stroke:
                    if not (0 <= x <= 1 and 0 <= y <= 1):
                        return False
                    x = x * aspect
                    left, right = min(left, x), max(right, x)
                    top, bottom = min(top, y), max(bottom, y)
                    points.append(QPointF(x, y))
                if points:
                    lines.append(points)
        except (TypeError, ValueError, OverflowError):
            return False
        if not lines:
            return False

        sheet = self._sheet()
        view = self._transform().inverted()[0].mapRect(QRectF(self.rect()))
        target = view.intersected(sheet)
        if self.has_crop and target.intersects(self._state.crop):
            target = target.intersected(self._state.crop)
        if target.isEmpty():
            return False
        center = QPointF((left + right) / 2, (top + bottom) / 2)
        # Conservar la proporción incluso en una rúbrica muy horizontal o un punto.
        edge = 1.15 * self._width / self._pen_fit()
        width = max(.01, min(target.width() * .78, target.width() - edge))
        height = max(.01, min(target.height() * .78, target.height() - edge))
        scale = min(width / max(right - left, 1e-8), height / max(bottom - top, 1e-8))

        def place(point: QPointF) -> QPointF:
            return target.center() + (point - center) * scale

        added = []
        for line in lines:
            stroke = _Stroke(place(line[0]), self._color, self._width,
                             1, self._pen_fit(), self._fountain)
            for point in line[1:]:
                stroke.append(place(point), 1, False)
            stroke.append(stroke.last, 1, True)
            added.append(stroke)
        self._cancel()
        self._paper = sheet
        self._commit(_State((*self._state.strokes, *added), self._state.crop))
        return True

    def _ink_bounds(self) -> QRectF:
        bounds = QRectF()
        for stroke in self._state.strokes:
            bounds = bounds.united(stroke.bounds())
        pad = 5 / self._state.strokes[0].fit
        return bounds.intersected(self._paper).adjusted(-pad, -pad, pad, pad)

    def export_ink(self) -> dict | None:
        """El origen está en el recorte de tinta, nunca en el PDF o la foto."""
        if not self.has_ink:
            return None
        origin = self._ink_bounds().topLeft()
        if abs(origin.x()) < 1e-8:
            origin.setX(0)
        if abs(origin.y()) < 1e-8:
            origin.setY(0)
        return {"version": 1, "strokes": [s.vector(origin, self._paper)
                                           for s in self._state.strokes]}

    def restore_ink(self, data: dict | None) -> bool:
        """Reabrir en un papel nuevo, sin conservar el encuadre del documento."""
        if not isinstance(data, dict) or data.get("version") != 1:
            return False
        raw = data.get("strokes")
        if not isinstance(raw, list) or not 0 < len(raw) <= _MAX_STROKES:
            return False
        try:
            strokes = tuple(_Stroke.from_vector(item) for item in raw)
        except (KeyError, ValueError, TypeError, IndexError, OverflowError):
            return False
        self._eraser = False
        self._color, self._width, self._fountain = strokes[-1].pen()
        self._reset(QImage(), self._editing_paper(strokes), _State(strokes))
        return True

    def _editing_paper(self, strokes: tuple[_Stroke, ...]) -> QRectF:
        """Centrar la tinta en la libreta real sin heredar el formato de la página."""
        bounds = QRectF()
        for stroke in strokes:
            bounds = bounds.united(stroke.bounds())
        aspect = max(1, self.width()) / max(1, self.height())
        height = max(bounds.height() * 1.5, bounds.width() * 1.3 / aspect,
                     80 / strokes[0].fit)
        paper = QRectF(0, 0, height * aspect, height)
        paper.moveCenter(bounds.center())
        return paper

    def relative_ink_bounds(self) -> QRectF:
        """El mismo encuadre del PNG, en fracciones del papel de referencia."""
        if not self.has_ink or self._paper.isEmpty():
            return QRectF()
        rect = self._ink_bounds()
        w, h = self._paper.width(), self._paper.height()
        return QRectF((rect.x() - self._paper.x()) / w, (rect.y() - self._paper.y()) / h,
                      rect.width() / w, rect.height() / h)

    def _output(self, composite: bool, max_side: int | None) -> tuple[QRectF, QSize]:
        if not self.has_ink and not composite:
            return QRectF(), QSize()
        if composite:
            region = self._state.crop if self.has_crop else self._paper
        else:
            region = self._ink_bounds()
        if region.isEmpty():
            return QRectF(), QSize()
        if composite:
            # Un zoom fraccional puede devolver 99,999999999 en el borde
            # del píxel 100. Evitar que el recorte añada una columna ajena.
            eps = 1e-7
            region = QRectF(region.adjusted(eps, eps, -eps, -eps).toAlignedRect())
        limit = _MAX_SIDE if max_side is None else min(_MAX_SIDE, max(1, max_side))
        # No perder la resolución del documento al firmar con la vista ampliada.
        scale = 1 if composite else max(1.0, 3 * self._state.strokes[0].fit)
        return region, _bounded_size(region, scale, limit)

    def export_size(self, include_base: bool) -> QSize:
        """Tamaño real del PNG sin crear el mapa de bits."""
        return self._output(include_base and not self._base.isNull(), None)[1]

    def export_image(self, include_base: bool, *, max_side: int | None = None) -> QImage:
        """Pinta directamente a la resolución final, sin guías ni marcas de selección."""
        composite = include_base and not self._base.isNull()
        region, size = self._output(composite, max_side)
        if size.isEmpty():
            return QImage()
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

    def _pen_fit(self) -> float:
        """Al continuar una firma, el mismo plumín deja el mismo grosor."""
        if self._initial.strokes:
            return self._initial.strokes[-1].fit
        return self._fit()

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
        if self._initial.strokes and len(self._history) == 1 and not self._action:
            self._paper = self._editing_paper(self._initial.strokes)
            self._update_cursor()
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
        strokes = self._remaining if screen and self._remaining is not None else self._state.strokes
        for stroke in strokes:
            stroke.paint(painter)

    def _draw_paper(self, painter: QPainter, paper: QRectF) -> None:
        """Las pautas pertenecen a la vista. Nunca se pintan en el PNG."""
        painter.fillRect(paper, QColor("#fffefb"))
        viewport = QRectF(self.rect()).intersected(paper)
        unit = 22 * self._zoom
        y = paper.top() + paper.height() * .69
        if self._guide != "plain":
            painter.setPen(QPen(QColor("#cdd5e0" if self._guide == "dots" else "#e2e8ef"),
                                1.6 if self._guide == "dots" else 1,
                                Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            first = math.floor((viewport.top() - y) / unit)
            last = math.ceil((viewport.bottom() - y) / unit)
            if self._guide == "dots":
                x = paper.center().x()
                cols = range(math.floor((viewport.left() - x) / unit),
                             math.ceil((viewport.right() - x) / unit) + 1)
                painter.drawPoints([QPointF(x + i * unit, y + j * unit)
                                    for i in cols for j in range(first, last + 1)])
            else:
                painter.drawLines([QLineF(paper.left(), y + j * unit, paper.right(), y + j * unit)
                                   for j in range(first, last + 1)])
        if self._guide != "plain" or not (self.has_ink or self._stroke):
            left = paper.left() + paper.width() * .105
            painter.setPen(QPen(QColor("#98a8bf"), 1.2))
            painter.drawLine(QPointF(left, y), QPointF(paper.right() - paper.width() * .105, y))
            painter.setPen(QPen(QColor("#778ba9"), 1.6, Qt.SolidLine, Qt.RoundCap))
            for d in (-5, 5):
                painter.drawLine(QPointF(left + 6 - d, y - 18), QPointF(left + 6 + d, y - 8))
        if not self.has_ink and not self._stroke and self._zoom == 1:
            r = QRectF(paper.left() + paper.width() * .15, y - paper.height() * .35,
                       paper.width() * .70, paper.height() * .32)
            text = tr("Firma aquí")
            font = theme.display_font(min(54, max(22, round(paper.width() / 14))), italic=True)
            painter.setFont(font)
            metrics = painter.fontMetrics()
            scale = min(1., (r.width() - 10) / max(1, metrics.horizontalAdvance(text)),
                        r.height() / metrics.height())
            if scale < 1:
                font.setPixelSize(max(12, int(font.pixelSize() * scale)))
                painter.setFont(font)
            painter.setPen(QColor("#788aa5"))
            painter.drawText(r, Qt.AlignCenter, text)

    def paintEvent(self, event) -> None:  # noqa: N802
        colors = theme.active_palette()
        transform = self._transform()
        paper = transform.mapRect(self._sheet())
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor(colors.canvas))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.save()
            painter.setClipRect(paper)
            if self._base.isNull():
                self._draw_paper(painter, paper)
            else:
                painter.fillRect(paper, Qt.GlobalColor.white)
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
            painter.setPen(QPen(QColor(colors.border_strong), 1))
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
                erasing = self._eraser or self._action == "erase"
                if erasing:
                    painter.setPen(QPen(QColor("#354260"), 1.5))
                painter.setBrush(QColor(255, 255, 255, 185) if erasing else self._color)
                width = self._width * self._fit() / self._pen_fit()
                radius = 9 if erasing else min(14, max(2, width * self._zoom / 2))
                painter.drawEllipse(QPointF(16, 16), radius, radius)
            self.setCursor(QCursor(dot, 16, 16))

    def _cancel(self) -> None:
        if self._action:
            self._action = ""
            self._remaining = None
            self._stroke = None
            self._selection = None
            self._update_cursor()
            self.update()

    def _press(self, pos: QPointF, pressure: float, pan: bool = False, *,
               stylus_eraser: bool = False) -> None:
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        if pan or self._space:
            self._action = "pan"
            self._origin = pos
            self._update_cursor()
            return
        point = self._to_paper(pos)
        if not self._sheet().contains(point):
            return
        if self._eraser or stylus_eraser:
            self._action = "erase"
            self._remaining = self._state.strokes
            self._origin = point
            self._move(pos)
            self._update_cursor()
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
            self._stroke = _Stroke(point, self._color, self._width, pressure,
                                   self._pen_fit(), self._fountain)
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
        elif self._action == "erase":
            radius = 9 / (self._fit() * self._zoom)
            area = QPainterPath()
            if self._origin == point:
                area.addEllipse(point, radius, radius)
            else:
                sweep = QPainterPath(self._origin)
                sweep.lineTo(point)
                stroker = QPainterPathStroker()
                stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
                stroker.setWidth(2 * radius)
                area = stroker.createStroke(sweep)
            self._remaining = tuple(stroke for stroke in self._remaining
                                    if not stroke.touches(area))
            self._origin = point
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
        stroke, crop, remaining = self._stroke, self._selection, self._remaining
        self._cancel()
        if stroke:
            self._commit(_State((*self._state.strokes, stroke), self._state.crop))
        elif remaining is not None and remaining != self._state.strokes:
            self._commit(_State(remaining, self._state.crop))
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
            self._press(event.position(), event.pressure(),
                        stylus_eraser=event.pointerType() == QPointingDevice.PointerType.Eraser)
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
