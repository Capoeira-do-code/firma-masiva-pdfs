"""Elementos manipulables del lienzo y guías inteligentes.

La escena trabaja **en puntos PDF**: una unidad de escena es un punto del
documento, y el zoom es solo la transformación de la vista. Esa decisión es la
que hace que arrastrar el sello sea exacto, porque el rectángulo del elemento en
la escena *es* el rectángulo que recibirá ``PlacementEngine``. No hay ninguna
conversión de píxeles de pantalla por el camino, así que el resultado no depende
del monitor, del zoom ni de la densidad de la pantalla.

Los tiradores y los contornos, en cambio, si deben medir lo mismo en pantalla a
cualquier zoom. Para eso los items conocen la escala de la vista y dividen por
ella al dibujar y al calcular el área sensible al ratón.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum, auto

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QPainter, QPainterPath, QPen, QPixmap,
                           QTransform)
from PySide6.QtWidgets import (QGraphicsItem, QGraphicsObject,
                               QGraphicsSceneHoverEvent, QGraphicsSceneMouseEvent,
                               QStyleOptionGraphicsItem)

from .i18n import tr
from ..core.geometry import PageGeometry, Rect
from ..core.models import Element, ImageElement, Placement
from ..core.placement import MIN_SIZE_PT, PlacementEngine
from . import theme

# Medidas en píxeles de pantalla (independientes del zoom).
HANDLE_SIZE = 9.0
HANDLE_HIT = 12.0
ROTATE_OFFSET = 26.0
OUTLINE_WIDTH = 1.4
SNAP_DISTANCE = 6.0          # píxeles de pantalla
ANGLE_SNAP = 15.0            # grados con Mayus pulsada
ANGLE_MAGNET = 3.5           # grados de imán hacia 0/90/180/270


class Grab(Enum):
    """Qué está arrastrando el usuario."""

    NONE = auto()
    MOVE = auto()
    ROTATE = auto()
    TOP_LEFT = auto()
    TOP = auto()
    TOP_RIGHT = auto()
    RIGHT = auto()
    BOTTOM_RIGHT = auto()
    BOTTOM = auto()
    BOTTOM_LEFT = auto()
    LEFT = auto()

    @property
    def is_resize(self) -> bool:
        return self not in (Grab.NONE, Grab.MOVE, Grab.ROTATE)

    @property
    def is_corner(self) -> bool:
        return self in (Grab.TOP_LEFT, Grab.TOP_RIGHT, Grab.BOTTOM_RIGHT,
                        Grab.BOTTOM_LEFT)

    @property
    def anchor_factors(self) -> tuple[float, float]:
        """Esquina que se queda quieta al arrastrar este tirador.

        Devuelve factores 0/1 (o 0,5 para los tiradores de lado, que no fijan
        nada en ese eje).
        """
        return {
            Grab.TOP_LEFT: (1.0, 1.0),
            Grab.TOP: (0.5, 1.0),
            Grab.TOP_RIGHT: (0.0, 1.0),
            Grab.RIGHT: (0.0, 0.5),
            Grab.BOTTOM_RIGHT: (0.0, 0.0),
            Grab.BOTTOM: (0.5, 0.0),
            Grab.BOTTOM_LEFT: (1.0, 0.0),
            Grab.LEFT: (1.0, 0.5),
        }.get(self, (0.5, 0.5))

    @property
    def cursor(self) -> Qt.CursorShape:
        return {
            Grab.MOVE: Qt.CursorShape.SizeAllCursor,
            Grab.ROTATE: Qt.CursorShape.CrossCursor,
            Grab.TOP_LEFT: Qt.CursorShape.SizeFDiagCursor,
            Grab.BOTTOM_RIGHT: Qt.CursorShape.SizeFDiagCursor,
            Grab.TOP_RIGHT: Qt.CursorShape.SizeBDiagCursor,
            Grab.BOTTOM_LEFT: Qt.CursorShape.SizeBDiagCursor,
            Grab.TOP: Qt.CursorShape.SizeVerCursor,
            Grab.BOTTOM: Qt.CursorShape.SizeVerCursor,
            Grab.LEFT: Qt.CursorShape.SizeHorCursor,
            Grab.RIGHT: Qt.CursorShape.SizeHorCursor,
        }.get(self, Qt.CursorShape.ArrowCursor)


@dataclass(slots=True)
class Guide:
    """Línea guía que se dibuja mientras se arrastra."""

    vertical: bool
    position: float           # coordenada en puntos de escena
    strong: bool = False      # centro de página: se marca más


class ElementSignals(QObject):
    """Señales del item. ``QGraphicsObject`` ya es ``QObject``, pero tenerlas
    agrupadas facilita conectarlas desde el controlador."""

    geometry_preview = Signal(str, object)     # id, Rect (durante el arrastre)
    geometry_committed = Signal(str, object, object)   # id, Placement antes, después
    rotation_preview = Signal(str, float)
    selected = Signal(str)
    double_clicked = Signal(str)
    context_requested = Signal(str, object)    # id, posición global


class ElementItem(QGraphicsObject):
    """Sello dibujado sobre la página, con tiradores de tamaño y giro."""

    def __init__(self, element: Element, geometry: PageGeometry,
                 natural_aspect: float | None = None) -> None:
        super().__init__()
        self.signals = ElementSignals()
        self.element_id = element.id
        self._element = element
        self._geometry = geometry
        self._natural_aspect = natural_aspect
        self._pixmap: QPixmap | None = None
        self._reduced: QPixmap | None = None
        self._reduction_key: tuple[int, int] | None = None
        self._placeholder = tr("Sin imagen")
        self._view_scale = 1.0
        self._grab = Grab.NONE
        self._hover = Grab.NONE
        self._snap_enabled = True
        self._show_guides = True

        # Estado del arrastre en curso.
        self._press_placement: Placement | None = None
        self._anchor_scene = QPointF()
        self._press_rect = Rect(0, 0, 1, 1)
        self._press_offset = QPointF()
        self._press_angle = 0.0
        self._press_rotation = 0.0
        self._active_guides: list[Guide] = []

        self.setFlags(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable
                      | QGraphicsItem.GraphicsItemFlag.ItemIsFocusable)
        self.setAcceptHoverEvents(True)
        self.setCacheMode(QGraphicsItem.CacheMode.NoCache)
        self.sync_from_element()

    # ------------------------------------------------------------------
    # Estado
    # ------------------------------------------------------------------
    @property
    def element(self) -> Element:
        return self._element

    def set_element(self, element: Element) -> None:
        self._element = element
        self.element_id = element.id
        self.sync_from_element()

    def set_page_geometry(self, geometry: PageGeometry) -> None:
        self._geometry = geometry
        self.sync_from_element()

    def set_natural_aspect(self, aspect: float | None) -> None:
        self._natural_aspect = aspect
        self.sync_from_element()

    def set_pixmap(self, pixmap: QPixmap | None) -> None:
        if pixmap is not self._pixmap:
            self._reduced = None
        self._pixmap = pixmap
        self.update()

    def set_placeholder(self, text: str) -> None:
        self._placeholder = text
        self.update()

    def set_view_scale(self, scale: float) -> None:
        """Escala escena->pantalla, para dibujar tiradores de tamaño constante."""
        new_scale = max(float(scale), 0.01)
        if abs(new_scale - self._view_scale) > 1e-6:
            self.prepareGeometryChange()
            self._view_scale = new_scale
            self.update()

    def set_snapping(self, enabled: bool, show_guides: bool = True) -> None:
        self._snap_enabled = enabled
        self._show_guides = show_guides

    def current_rect(self) -> Rect:
        """Rectángulo actual (sin girar) en puntos de escena."""
        return Rect(self.pos().x(), self.pos().y(),
                    self._size.width(), self._size.height())

    def sync_from_element(self) -> None:
        """Recoloca el item a partir del ``Placement`` del elemento."""
        rect = PlacementEngine.resolve(self._element.placement, self._geometry,
                                       self._natural_aspect)
        self.prepareGeometryChange()
        self._size = QRectF(0, 0, max(rect.width, MIN_SIZE_PT),
                            max(rect.height, MIN_SIZE_PT)).size()
        self.setTransformOriginPoint(self._size.width() / 2,
                                     self._size.height() / 2)
        self.setRotation(self._element.placement.rotation)
        self.setPos(rect.x, rect.y)
        self.setOpacity(1.0)
        self.update()

    # ------------------------------------------------------------------
    # Geometría de Qt
    # ------------------------------------------------------------------
    def _px(self, pixels: float) -> float:
        """Convierte píxeles de pantalla a unidades de escena."""
        return pixels / self._view_scale

    def boundingRect(self) -> QRectF:                    # noqa: N802
        margin = self._px(max(HANDLE_HIT, ROTATE_OFFSET + HANDLE_SIZE))
        return QRectF(0, 0, self._size.width(), self._size.height()
                      ).adjusted(-margin, -margin, margin, margin)

    def shape(self) -> QPainterPath:
        path = QPainterPath()
        if self.isSelected():
            margin = self._px(HANDLE_HIT)
            path.addRect(QRectF(0, 0, self._size.width(), self._size.height()
                                ).adjusted(-margin, -margin, margin, margin))
        else:
            path.addRect(QRectF(0, 0, self._size.width(), self._size.height()))
        return path

    # ------------------------------------------------------------------
    # Dibujado
    # ------------------------------------------------------------------
    def _handle_points(self) -> dict[Grab, QPointF]:
        w, h = self._size.width(), self._size.height()
        return {
            Grab.TOP_LEFT: QPointF(0, 0),
            Grab.TOP: QPointF(w / 2, 0),
            Grab.TOP_RIGHT: QPointF(w, 0),
            Grab.RIGHT: QPointF(w, h / 2),
            Grab.BOTTOM_RIGHT: QPointF(w, h),
            Grab.BOTTOM: QPointF(w / 2, h),
            Grab.BOTTOM_LEFT: QPointF(0, h),
            Grab.LEFT: QPointF(0, h / 2),
        }

    def _rotate_point(self) -> QPointF:
        return QPointF(self._size.width() / 2, -self._px(ROTATE_OFFSET))

    def _display_pixmap(self, painter: QPainter, source: QPixmap) -> QPixmap:
        """Filtra los trazos finos antes de reducirlos en el lienzo."""
        if not isinstance(self._element, ImageElement):
            return source
        # La longitud de cada eje incluye el zoom y el DPR sin depender del giro.
        transform = painter.deviceTransform()
        width = self._size.width() * math.hypot(transform.m11(), transform.m12())
        height = self._size.height() * math.hypot(transform.m21(), transform.m22())
        ratio = min(source.width() / max(1, width), source.height() / max(1, height))
        if ratio < 2:
            return source

        # Una sola copia por elemento. Reducir por potencias de dos permite
        # reutilizarla al mover el sello y entre pasos de zoom consecutivos.
        factor = 1 << int(math.log2(ratio))
        key = (source.cacheKey(), factor)
        if self._reduced is None or self._reduction_key != key:
            self._reduced = source.scaled(
                source.size() / factor, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation)
            self._reduction_key = key
        return self._reduced

    def paint(self, painter: QPainter, option: QStyleOptionGraphicsItem,
              widget=None) -> None:
        p = theme.active_palette()
        body = QRectF(0, 0, self._size.width(), self._size.height())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        opacity = max(min(self._element.placement.opacity, 1.0), 0.0)
        if self._pixmap is not None and not self._pixmap.isNull():
            painter.save()
            painter.setOpacity(opacity)
            pixmap = self._display_pixmap(painter, self._pixmap)
            painter.drawPixmap(body, pixmap, QRectF(pixmap.rect()))
            painter.restore()
        else:
            # Hueco visible cuando el elemento aún no tiene contenido.
            painter.save()
            pen = QPen(QColor(p.text_faint), self._px(1.2), Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(theme.with_alpha(p.surface_alt, 0.6))
            painter.drawRect(body)
            painter.setPen(QColor(p.text_muted))
            font = painter.font()
            font.setPointSizeF(max(self._px(11.0), 1.0))
            painter.setFont(font)
            painter.drawText(body, Qt.AlignmentFlag.AlignCenter, self._placeholder)
            painter.restore()

        if not self.isSelected():
            return

        # Contorno y tiradores.
        painter.save()
        outline = QPen(QColor(p.selection), self._px(OUTLINE_WIDTH))
        outline.setCosmetic(False)
        painter.setPen(outline)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(body)

        # Línea y tirador de giro.
        rotate_at = self._rotate_point()
        painter.drawLine(QPointF(body.center().x(), 0), rotate_at)

        handle = self._px(HANDLE_SIZE)
        painter.setBrush(QBrush(QColor(p.surface)))
        painter.setPen(QPen(QColor(p.handle), self._px(1.6)))
        for grab, point in self._handle_points().items():
            size = handle * (1.15 if grab is self._hover else 1.0)
            painter.drawRect(QRectF(point.x() - size / 2, point.y() - size / 2,
                                    size, size))
        rotate_size = handle * (1.2 if self._hover is Grab.ROTATE else 1.0)
        painter.drawEllipse(QRectF(rotate_at.x() - rotate_size / 2,
                                   rotate_at.y() - rotate_size / 2,
                                   rotate_size, rotate_size))
        painter.restore()

    # ------------------------------------------------------------------
    # Detección del tirador bajo el ratón
    # ------------------------------------------------------------------
    def _grab_at(self, local: QPointF) -> Grab:
        if not self.isSelected():
            body = QRectF(0, 0, self._size.width(), self._size.height())
            return Grab.MOVE if body.contains(local) else Grab.NONE

        tolerance = self._px(HANDLE_HIT) / 2
        rotate_at = self._rotate_point()
        if (abs(local.x() - rotate_at.x()) <= tolerance
                and abs(local.y() - rotate_at.y()) <= tolerance):
            return Grab.ROTATE
        # Las esquinas se comprueban antes que los lados para que ganen el
        # sorteo cuando el elemento es muy pequeño y se solapan.
        order = [Grab.TOP_LEFT, Grab.TOP_RIGHT, Grab.BOTTOM_RIGHT, Grab.BOTTOM_LEFT,
                 Grab.TOP, Grab.RIGHT, Grab.BOTTOM, Grab.LEFT]
        points = self._handle_points()
        for grab in order:
            point = points[grab]
            if (abs(local.x() - point.x()) <= tolerance
                    and abs(local.y() - point.y()) <= tolerance):
                return grab
        body = QRectF(0, 0, self._size.width(), self._size.height())
        return Grab.MOVE if body.contains(local) else Grab.NONE

    def hoverMoveEvent(self, event: QGraphicsSceneHoverEvent) -> None:   # noqa: N802
        found = self._grab_at(event.pos())
        if found is not self._hover:
            self._hover = found
            self.setCursor(found.cursor)
            self.update()
        super().hoverMoveEvent(event)

    def hoverLeaveEvent(self, event: QGraphicsSceneHoverEvent) -> None:  # noqa: N802
        self._hover = Grab.NONE
        self.unsetCursor()
        self.update()
        super().hoverLeaveEvent(event)

    # ------------------------------------------------------------------
    # Arrastre
    # ------------------------------------------------------------------
    def mousePressEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        was_selected = self.isSelected()
        self.setSelected(True)
        if not was_selected:
            self.signals.selected.emit(self.element_id)

        self._grab = self._grab_at(event.pos())
        if self._grab is Grab.NONE:
            self._grab = Grab.MOVE
        self._press_placement = self._element.placement.copy()
        self._press_rect = self.current_rect()
        self._press_offset = event.scenePos() - self.pos()
        self._press_rotation = self._element.placement.rotation
        self._active_guides = []

        if self._grab.is_resize:
            fx, fy = self._grab.anchor_factors
            anchor_local = QPointF(fx * self._size.width(), fy * self._size.height())
            self._anchor_scene = self.mapToScene(anchor_local)
        elif self._grab is Grab.ROTATE:
            centre = self.mapToScene(QPointF(self._size.width() / 2,
                                             self._size.height() / 2))
            delta = event.scenePos() - centre
            self._press_angle = math.degrees(math.atan2(delta.y(), delta.x()))

        event.accept()

    def mouseMoveEvent(self, event: QGraphicsSceneMouseEvent) -> None:   # noqa: N802
        if self._grab is Grab.NONE or self._press_placement is None:
            super().mouseMoveEvent(event)
            return

        modifiers = event.modifiers()
        if self._grab is Grab.MOVE:
            self._drag_move(event.scenePos(), modifiers)
        elif self._grab is Grab.ROTATE:
            self._drag_rotate(event.scenePos(), modifiers)
        else:
            self._drag_resize(event.scenePos(), modifiers)
        event.accept()

    def mouseReleaseEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        if self._grab is Grab.NONE or self._press_placement is None:
            super().mouseReleaseEvent(event)
            return

        before = self._press_placement
        after = self._placement_from_current()
        self._grab = Grab.NONE
        self._press_placement = None
        self._active_guides = []
        if self.scene() is not None:
            self.scene().set_guides([])
        # El comando de deshacer se crea una sola vez por gesto completo, no en
        # cada movimiento del ratón: así Ctrl+Z deshace "mover el sello" y no
        # doscientos micro-desplazamientos.
        if self._changed(before, after):
            self.signals.geometry_committed.emit(self.element_id, before, after)
        event.accept()

    @staticmethod
    def _changed(before: Placement, after: Placement) -> bool:
        return (abs(before.rel_x - after.rel_x) > 1e-9
                or abs(before.rel_y - after.rel_y) > 1e-9
                or abs(before.margin_x - after.margin_x) > 1e-6
                or abs(before.margin_y - after.margin_y) > 1e-6
                or abs(before.width - after.width) > 1e-6
                or abs(before.height - after.height) > 1e-6
                or abs(before.rel_width - after.rel_width) > 1e-9
                or abs(before.rotation - after.rotation) > 1e-6)

    # --- gestos ---------------------------------------------------------
    def _drag_move(self, scene_pos: QPointF, modifiers) -> None:
        target = scene_pos - self._press_offset
        rect = Rect(target.x(), target.y(), self._size.width(), self._size.height())

        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            # Mayus restringe al eje dominante del movimiento.
            dx = abs(rect.x - self._press_rect.x)
            dy = abs(rect.y - self._press_rect.y)
            if dx >= dy:
                rect = Rect(rect.x, self._press_rect.y, rect.width, rect.height)
            else:
                rect = Rect(self._press_rect.x, rect.y, rect.width, rect.height)

        guides: list[Guide] = []
        if self._snap_enabled and not (modifiers & Qt.KeyboardModifier.AltModifier):
            rect, guides = self._snap(rect)

        rect = PlacementEngine.ensure_visible(rect, self._geometry)
        self.setPos(rect.x, rect.y)
        self._publish_guides(guides)
        self.signals.geometry_preview.emit(self.element_id, rect)

    def _drag_resize(self, scene_pos: QPointF, modifiers) -> None:
        rotation = math.radians(self._element.placement.rotation)
        # Ejes locales del elemento expresados en la escena. Trabajar con ellos
        # permite redimensionar correctamente un sello girado.
        ux, uy = math.cos(rotation), math.sin(rotation)
        vx, vy = -math.sin(rotation), math.cos(rotation)

        delta = scene_pos - self._anchor_scene
        along_u = delta.x() * ux + delta.y() * uy
        along_v = delta.x() * vx + delta.y() * vy

        fx, fy = self._grab.anchor_factors
        width, height = self._press_rect.width, self._press_rect.height
        if fx != 0.5:
            width = along_u * (1.0 if fx == 0.0 else -1.0)
        if fy != 0.5:
            height = along_v * (1.0 if fy == 0.0 else -1.0)
        width = max(width, MIN_SIZE_PT)
        height = max(height, MIN_SIZE_PT)

        keep_aspect = self._element.placement.keep_aspect
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            keep_aspect = not keep_aspect
        if keep_aspect:
            aspect = PlacementEngine.effective_aspect(self._element.placement,
                                                      self._natural_aspect)
            if self._grab.is_corner:
                # En una esquina manda el eje que más ha cambiado, para que el
                # sello siga al ratón sin dar saltos.
                if abs(width / max(self._press_rect.width, 1e-6) - 1.0) >= \
                        abs(height / max(self._press_rect.height, 1e-6) - 1.0):
                    height = width / aspect
                else:
                    width = height * aspect
            elif fx != 0.5:
                height = width / aspect
            else:
                width = height * aspect
            width = max(width, MIN_SIZE_PT)
            height = max(height, MIN_SIZE_PT)

        # Reposiciona el item para que la esquina fijada no se mueva ni un punto.
        self._apply_size_keeping_anchor(width, height, fx, fy)
        self.signals.geometry_preview.emit(self.element_id, self.current_rect())

    def _apply_size_keeping_anchor(self, width: float, height: float,
                                   fx: float, fy: float) -> None:
        """Cambia el tamaño dejando quieta la esquina de referencia.

        Con giro, el punto fijo solo se mantiene si se resuelve la posición
        analíticamente: ``mapToScene(p) = pos + M(p - o) + o`` con ``o`` el
        centro (que se mueve al cambiar el tamaño) y ``M`` la rotación.
        """
        self.prepareGeometryChange()
        self._size.setWidth(width)
        self._size.setHeight(height)
        origin = QPointF(width / 2, height / 2)
        self.setTransformOriginPoint(origin)

        anchor_local = QPointF(fx * width, fy * height)
        rotation = self._element.placement.rotation
        transform = QTransform()
        transform.rotate(rotation)
        rotated = transform.map(anchor_local - origin)
        self.setPos(self._anchor_scene - rotated - origin)
        self.update()

    def _drag_rotate(self, scene_pos: QPointF, modifiers) -> None:
        centre = self.mapToScene(QPointF(self._size.width() / 2,
                                         self._size.height() / 2))
        delta = scene_pos - centre
        angle = math.degrees(math.atan2(delta.y(), delta.x()))
        rotation = (self._press_rotation + (angle - self._press_angle)) % 360.0

        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            rotation = round(rotation / ANGLE_SNAP) * ANGLE_SNAP
        else:
            # Imán suave hacia los ángulos rectos: es lo que se quiere el 95 %
            # de las veces y cuesta acertarlos a pulso.
            for target in (0.0, 90.0, 180.0, 270.0, 360.0):
                if abs(rotation - target) <= ANGLE_MAGNET:
                    rotation = target % 360.0
                    break

        self._element.placement.rotation = rotation
        self.setRotation(rotation)
        self.signals.rotation_preview.emit(self.element_id, rotation)

    # --- guías ----------------------------------------------------------
    def _snap(self, rect: Rect) -> tuple[Rect, list[Guide]]:
        scene = self.scene()
        if scene is None or not hasattr(scene, "snap_candidates"):
            return rect, []
        threshold = self._px(SNAP_DISTANCE)
        vertical, horizontal = scene.snap_candidates(self)

        guides: list[Guide] = []
        new_x, new_y = rect.x, rect.y

        best: tuple[float, float, float, bool] | None = None
        for value, strong in vertical:
            for own, offset in ((rect.x, 0.0), (rect.center_x, rect.width / 2),
                                (rect.right, rect.width)):
                distance = abs(own - value)
                if distance <= threshold and (best is None or distance < best[0]):
                    best = (distance, value - offset, value, strong)
        if best is not None:
            new_x = best[1]
            guides.append(Guide(True, best[2], best[3]))

        best = None
        for value, strong in horizontal:
            for own, offset in ((rect.y, 0.0), (rect.center_y, rect.height / 2),
                                (rect.bottom, rect.height)):
                distance = abs(own - value)
                if distance <= threshold and (best is None or distance < best[0]):
                    best = (distance, value - offset, value, strong)
        if best is not None:
            new_y = best[1]
            guides.append(Guide(False, best[2], best[3]))

        return Rect(new_x, new_y, rect.width, rect.height), guides

    def _publish_guides(self, guides: list[Guide]) -> None:
        self._active_guides = guides
        scene = self.scene()
        if scene is not None and hasattr(scene, "set_guides"):
            scene.set_guides(guides if self._show_guides else [])

    # ------------------------------------------------------------------
    def _placement_from_current(self) -> Placement:
        """``Placement`` equivalente al estado actual del item."""
        placement = PlacementEngine.apply_rect(self._element.placement,
                                               self.current_rect(), self._geometry)
        placement.rotation = self._element.placement.rotation
        return placement

    def commit_current(self) -> Placement:
        """Aplica al elemento el estado visual actual y lo devuelve."""
        placement = self._placement_from_current()
        self._element.placement = placement
        return placement

    def mouseDoubleClickEvent(self, event: QGraphicsSceneMouseEvent) -> None:  # noqa: N802
        self.signals.double_clicked.emit(self.element_id)
        event.accept()

    def contextMenuEvent(self, event) -> None:                # noqa: N802
        """Delega el menú en la ventana, que conoce las acciones del modelo."""
        if not self.isSelected():
            self.setSelected(True)
            self.signals.selected.emit(self.element_id)
        self.signals.context_requested.emit(self.element_id, event.screenPos())
        event.accept()
