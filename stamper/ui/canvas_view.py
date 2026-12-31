"""Visor y editor de la página: escena, guías y vista con zoom.

La escena mide en puntos PDF. El zoom es la transformación de la vista y la
página se rasteriza a ``zoom x densidad_de_pantalla``, de modo que en un monitor
Retina cada píxel de la imagen cae sobre un píxel físico y el texto del PDF se ve
nítido, sin que ninguna coordenada dependa de esos píxeles.

Los renderizados se piden con un token creciente y se descartan los que llegan
tarde. Además se aplica un pequeño retardo al soltar el zoom: mover la rueda diez
veces no lanza diez rasterizados completos, solo el último.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import (QPointF, QRectF, Qt, QThreadPool, QTimer, Signal)
from PySide6.QtGui import (QColor, QKeyEvent, QPainter, QPen, QPixmap,
                           QWheelEvent)
from PySide6.QtWidgets import (QGraphicsPixmapItem, QGraphicsScene, QGraphicsView,
                               QWidget)

from ..core.geometry import PageGeometry
from ..core.models import Element
from ..core.pages import MissingPagePolicy
from ..core.pdf_engine import PDFEngine
from ..core.variables import VariableContext
from . import theme
from .canvas_items import ElementItem, Guide
from .workers import RenderResult, RenderTask

MIN_ZOOM = 0.08
MAX_ZOOM = 8.0
ZOOM_STEP = 1.18
RENDER_DELAY_MS = 130
PAGE_MARGIN_PT = 26.0        # aire alrededor de la hoja, en puntos
STAMP_MIME_TYPE = "application/x-firma-masiva-stamp-id"


class PageScene(QGraphicsScene):
    """Escena de una página: fondo, sombra, elementos y guías inteligentes."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._geometry = PageGeometry(0, 595.276, 841.890, 0)
        self._guides: list[Guide] = []
        self._margin_guides_pt: tuple[float, ...] = ()

        self.page_item = QGraphicsPixmapItem()
        self.page_item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.page_item.setZValue(-100)
        self.addItem(self.page_item)
        self.set_page_geometry(self._geometry)

    # ------------------------------------------------------------------
    @property
    def geometry(self) -> PageGeometry:
        return self._geometry

    def set_page_geometry(self, geometry: PageGeometry) -> None:
        self._geometry = geometry
        self.setSceneRect(QRectF(-PAGE_MARGIN_PT, -PAGE_MARGIN_PT,
                                 geometry.width + 2 * PAGE_MARGIN_PT,
                                 geometry.height + 2 * PAGE_MARGIN_PT))
        for item in self.element_items():
            item.set_page_geometry(geometry)
        self.update()

    def set_page_pixmap(self, pixmap: QPixmap) -> None:
        """Coloca la imagen rasterizada ajustada exactamente a la hoja.

        La escala del item traduce píxeles de imagen a puntos de página, así que
        la imagen encaja al punto con ``sceneRect`` independientemente de a que
        resolución se haya rasterizado.
        """
        self.page_item.setPixmap(pixmap)
        if pixmap.width() > 0:
            self.page_item.setScale(self._geometry.width / pixmap.width())
        self.page_item.setPos(0, 0)

    def clear_page_pixmap(self) -> None:
        self.page_item.setPixmap(QPixmap())

    def element_items(self) -> list[ElementItem]:
        return [item for item in self.items() if isinstance(item, ElementItem)]

    def item_for(self, element_id: str) -> ElementItem | None:
        for item in self.element_items():
            if item.element_id == element_id:
                return item
        return None

    def set_margin_guides(self, margins_pt: Sequence[float]) -> None:
        """Márgenes (en puntos) a los que también se engancha el sello."""
        self._margin_guides_pt = tuple(float(m) for m in margins_pt)

    # ------------------------------------------------------------------
    # Guías
    # ------------------------------------------------------------------
    def set_guides(self, guides: list[Guide]) -> None:
        if guides != self._guides:
            self._guides = list(guides)
            self.update()

    def snap_candidates(self, exclude: ElementItem | None = None
                        ) -> tuple[list[tuple[float, bool]], list[tuple[float, bool]]]:
        """Líneas a las que engancharse: ``(verticales, horizontales)``.

        Se ofrecen el centro de la página (marcado como fuerte), los bordes, los
        márgenes habituales y los bordes y centros de los demás elementos, que es
        lo que permite alinear una fecha con una firma sin pelearse con el ratón.
        """
        width, height = self._geometry.width, self._geometry.height
        vertical: list[tuple[float, bool]] = [(width / 2, True), (0.0, False),
                                              (width, False)]
        horizontal: list[tuple[float, bool]] = [(height / 2, True), (0.0, False),
                                                (height, False)]
        for margin in self._margin_guides_pt:
            if 0 < margin < width / 2:
                vertical.extend([(margin, False), (width - margin, False)])
            if 0 < margin < height / 2:
                horizontal.extend([(margin, False), (height - margin, False)])

        for item in self.element_items():
            if item is exclude or not item.isVisible():
                continue
            rect = item.current_rect()
            vertical.extend([(rect.x, False), (rect.center_x, False),
                             (rect.right, False)])
            horizontal.extend([(rect.y, False), (rect.center_y, False),
                               (rect.bottom, False)])
        return vertical, horizontal

    # ------------------------------------------------------------------
    # Dibujado del fondo y de las guías
    # ------------------------------------------------------------------
    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:   # noqa: N802
        p = theme.active_palette()
        painter.save()
        painter.fillRect(rect, QColor(p.canvas))

        page = QRectF(0, 0, self._geometry.width, self._geometry.height)
        # Sombra suave para que la hoja se despegue del fondo.
        # Medidas en píxeles de pantalla para no engordar la sombra al ampliar.
        shadow = QColor(p.page_shadow)
        unit = 1 / max(painter.worldTransform().m11(), .01)
        painter.setPen(Qt.PenStyle.NoPen)
        for radius, alpha in ((14, 3), (10, 4), (7, 5), (4, 7), (2, 9), (1, 13)):
            spread = radius * unit
            shadow.setAlpha(alpha * (3 if p.dark else 1))
            painter.setBrush(shadow)
            painter.drawRoundedRect(
                page.adjusted(-spread, -spread * .6, spread, spread * 1.4),
                spread, spread)
        painter.setBrush(QColor("#FFFFFF"))
        painter.setPen(QPen(QColor(p.border if not p.dark else "#000000"), 0))
        painter.drawRect(page)
        painter.restore()

    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:   # noqa: N802
        if not self._guides:
            return
        p = theme.active_palette()
        views = self.views()
        scale = views[0].transform().m11() if views else 1.0
        scale = max(scale, 0.01)
        painter.save()
        for guide in self._guides:
            colour = QColor(p.guide)
            pen = QPen(colour, 1.0 / scale)
            if not guide.strong:
                pen.setStyle(Qt.PenStyle.DashLine)
                pen.setDashPattern([5.0, 4.0])
            painter.setPen(pen)
            if guide.vertical:
                painter.drawLine(QPointF(guide.position, rect.top()),
                                 QPointF(guide.position, rect.bottom()))
            else:
                painter.drawLine(QPointF(rect.left(), guide.position),
                                 QPointF(rect.right(), guide.position))
        painter.restore()


class PageView(QGraphicsView):
    """Vista con zoom, desplazamiento y renderizado bajo demanda."""

    zoom_changed = Signal(float)
    render_failed = Signal(str)
    rendered = Signal()
    element_selected = Signal(str)
    background_clicked = Signal()
    paths_dropped = Signal(list, object)      # rutas, punto de la escena o None
    stamp_dropped = Signal(str, object)       # id de biblioteca, punto o None

    def __init__(self, engine: PDFEngine, parent: QWidget | None = None, *,
                 pool: QThreadPool | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("PageView")
        # Las coordenadas del PDF conservan el origen visual en la esquina izquierda.
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self._engine = engine
        self._pool = pool or QThreadPool.globalInstance()
        self._render_task: RenderTask | None = None

        self._scene = PageScene(self)
        self.setScene(self._scene)
        self.setRenderHints(QPainter.RenderHint.Antialiasing
                            | QPainter.RenderHint.SmoothPixmapTransform
                            | QPainter.RenderHint.TextAntialiasing)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.SmartViewportUpdate)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFrameShape(QGraphicsView.Shape.NoFrame)

        self._source: Path | None = None
        self._page_index = 0
        self._page_count = 0
        self._batch_index = self._batch_size = 1
        self._zoom = 1.0
        self._fit_mode: str | None = "page"      # "page", "width" o None
        self._token = 0
        self._pending_token = 0
        self._final_preview = False
        self._preview_elements: list[Element] = []
        self._policy = MissingPagePolicy.SKIP_DOCUMENT
        self._panning = False
        self._space_held = False
        self._drop_active = False

        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(RENDER_DELAY_MS)
        self._render_timer.timeout.connect(self._launch_render)

    # ------------------------------------------------------------------
    @property
    def page_scene(self) -> PageScene:
        return self._scene

    @property
    def fit_mode(self) -> str | None:
        return self._fit_mode

    @property
    def zoom(self) -> float:
        return self._zoom

    @property
    def page_index(self) -> int:
        return self._page_index

    @property
    def page_count(self) -> int:
        return self._page_count

    @property
    def source(self) -> Path | None:
        return self._source

    # ------------------------------------------------------------------
    # Documento
    # ------------------------------------------------------------------
    def set_document(self, source: Path | None, page_count: int,
                     geometry: PageGeometry | None = None, *,
                     page_index: int = 0, keep_view: bool = False) -> None:
        """Muestra un documento. ``keep_view`` conserva zoom y desplazamiento."""
        self.cancel_render()
        self._source = Path(source) if source else None
        self._page_count = max(int(page_count), 0)
        self._page_index = min(max(page_index, 0), max(self._page_count - 1, 0))
        if geometry is not None:
            self._scene.set_page_geometry(geometry)
        self._scene.clear_page_pixmap()
        if self._source is None:
            return
        if not keep_view and self._fit_mode:
            self.apply_fit(self._fit_mode)
        self.request_render(immediate=True)

    def set_page_index(self, index: int) -> None:
        if self._page_count <= 0:
            return
        new_index = min(max(index, 0), self._page_count - 1)
        if new_index == self._page_index:
            return
        self._page_index = new_index
        self._scene.clear_page_pixmap()
        self.request_render(immediate=True)

    def next_page(self) -> None:
        self.set_page_index(self._page_index + 1)

    def previous_page(self) -> None:
        self.set_page_index(self._page_index - 1)

    def set_page_geometry(self, geometry: PageGeometry) -> None:
        self._scene.set_page_geometry(geometry)
        if self._fit_mode:
            self.apply_fit(self._fit_mode)

    # ------------------------------------------------------------------
    # Vista previa final ("resultado real")
    # ------------------------------------------------------------------
    def set_batch_context(self, index: int, total: int) -> None:
        self._batch_index, self._batch_size = index, max(total, 1)

    def set_final_preview(self, enabled: bool, elements: Sequence[Element] | None = None,
                          policy: MissingPagePolicy = MissingPagePolicy.SKIP_DOCUMENT
                          ) -> None:
        """Alterna entre editar y ver el resultado realmente estampado."""
        self._final_preview = bool(enabled)
        self._preview_elements = [e.copy() for e in (elements or [])]
        self._policy = policy
        for item in self._scene.element_items():
            item.setVisible(not self._final_preview and item.data(0) is not False)
        self.request_render(immediate=True)

    @property
    def final_preview(self) -> bool:
        return self._final_preview

    def set_elements_visible(self, visible: bool) -> None:
        """Oculta los sellos para comparar con el original."""
        for item in self._scene.element_items():
            item.setVisible(visible)

    # ------------------------------------------------------------------
    # Zoom
    # ------------------------------------------------------------------
    def set_zoom(self, zoom: float, *, from_fit: bool = False) -> None:
        new_zoom = min(max(float(zoom), MIN_ZOOM), MAX_ZOOM)
        if not from_fit:
            self._fit_mode = None
        if abs(new_zoom - self._zoom) < 1e-6:
            return
        self._zoom = new_zoom
        self.setTransform(self.transform().fromScale(new_zoom, new_zoom))
        for item in self._scene.element_items():
            item.set_view_scale(new_zoom)
        self.zoom_changed.emit(new_zoom)
        self.request_render()

    def zoom_in(self) -> None:
        self.set_zoom(self._zoom * ZOOM_STEP)

    def zoom_out(self) -> None:
        self.set_zoom(self._zoom / ZOOM_STEP)

    def apply_fit(self, mode: str) -> None:
        """``"page"`` ajusta la hoja completa, ``"width"`` ajusta al ancho."""
        geometry = self._scene.geometry
        viewport = self.viewport().size()
        if geometry.width <= 0 or geometry.height <= 0:
            return
        available_w = max(viewport.width() - 2 * PAGE_MARGIN_PT, 40)
        available_h = max(viewport.height() - 2 * PAGE_MARGIN_PT, 40)
        if mode == "width":
            zoom = available_w / geometry.width
        else:
            zoom = min(available_w / geometry.width, available_h / geometry.height)
        self._fit_mode = mode
        self.set_zoom(zoom, from_fit=True)
        if mode == "page":
            self.centerOn(geometry.width / 2, geometry.height / 2)
        else:
            self.centerOn(geometry.width / 2, self.mapToScene(
                self.viewport().rect().center()).y())

    def resizeEvent(self, event) -> None:                    # noqa: N802
        super().resizeEvent(event)
        if self._fit_mode:
            self.apply_fit(self._fit_mode)

    # ------------------------------------------------------------------
    # Renderizado
    # ------------------------------------------------------------------
    def request_render(self, *, immediate: bool = False) -> None:
        if self._source is None:
            return
        if immediate:
            self._render_timer.stop()
            self._launch_render()
        else:
            self._render_timer.start()

    def _render_scale(self) -> float:
        """Píxeles de imagen por punto PDF.

        Se multiplica por la densidad real de la pantalla para que en Retina la
        imagen tenga un píxel por píxel físico. Se limita para que un zoom muy
        alto sobre un A3 no intente rasterizar cientos de megapíxeles.
        """
        ratio = self.devicePixelRatioF() or 1.0
        scale = self._zoom * ratio
        geometry = self._scene.geometry
        megapixels = (geometry.width * scale) * (geometry.height * scale) / 1e6
        if megapixels > 16.0:
            scale *= math.sqrt(16.0 / megapixels)
        return max(scale, 0.05)

    def cancel_render(self) -> None:
        self._render_timer.stop()
        self._pending_token = -1
        if self._render_task is not None:
            self._render_task.cancelled.set()
            self._render_task = None

    def _launch_render(self) -> None:
        if self._source is None:
            return
        self.cancel_render()
        self._token += 1
        self._pending_token = self._token
        elements = self._preview_elements if self._final_preview else None
        context = None
        if elements:
            context = VariableContext(
                source=self._source, page_number=self._page_index + 1,
                page_count=max(self._page_count, 1),
                index=self._batch_index, total=self._batch_size)
        task = RenderTask(self._engine, self._source, self._page_index,
                          self._render_scale(), self._token,
                          elements=elements, missing_page_policy=self._policy,
                          context=context)
        task.signals.finished.connect(self._on_rendered)
        task.signals.failed.connect(self._on_render_failed)
        self._render_task = task
        self._pool.start(task, 1)

    def _on_rendered(self, result: RenderResult) -> None:
        # Un resultado de un token antiguo llega cuando el usuario ya ha vuelto a
        # mover el zoom: se descarta para no pintar una imagen desfasada.
        if result.token != self._pending_token:
            return
        if self._source is None or result.source != self._source:
            return
        if result.page_index != self._page_index:
            return
        self._scene.set_page_geometry(result.geometry)
        self._scene.set_page_pixmap(QPixmap.fromImage(result.image))
        self.rendered.emit()

    def _on_render_failed(self, token: int, message: str) -> None:
        if token == self._pending_token:
            self.render_failed.emit(message)

    # ------------------------------------------------------------------
    # Elementos
    # ------------------------------------------------------------------
    def add_element_item(self, item: ElementItem) -> None:
        item.set_view_scale(self._zoom)
        item.set_page_geometry(self._scene.geometry)
        self._scene.addItem(item)

    def remove_element_item(self, element_id: str) -> None:
        item = self._scene.item_for(element_id)
        if item is not None:
            self._scene.removeItem(item)

    def clear_element_items(self) -> None:
        for item in self._scene.element_items():
            self._scene.removeItem(item)

    def select_element(self, element_id: str | None) -> None:
        for item in self._scene.element_items():
            item.setSelected(item.element_id == element_id)

    # ------------------------------------------------------------------
    # Ratón y teclado
    # ------------------------------------------------------------------
    def wheelEvent(self, event: QWheelEvent) -> None:         # noqa: N802
        modifiers = event.modifiers()
        zoom_modifier = (Qt.KeyboardModifier.ControlModifier
                         | Qt.KeyboardModifier.MetaModifier)
        if modifiers & zoom_modifier:
            delta = event.angleDelta().y() or event.pixelDelta().y()
            if delta:
                factor = ZOOM_STEP if delta > 0 else 1 / ZOOM_STEP
                self.set_zoom(self._zoom * factor)
            event.accept()
            return
        super().wheelEvent(event)

    def event(self, event) -> bool:
        # Gesto de pinza del trackpad (habitual en macOS).
        if event.type() == event.Type.NativeGesture:
            try:
                gesture = event.gestureType()
            except AttributeError:
                gesture = None
            if gesture == Qt.NativeGestureType.ZoomNativeGesture:
                self.set_zoom(self._zoom * (1.0 + event.value()))
                return True
        return super().event(event)

    def mousePressEvent(self, event) -> None:                 # noqa: N802
        middle = event.button() == Qt.MouseButton.MiddleButton
        if middle or (self._space_held and event.button() == Qt.MouseButton.LeftButton):
            self._panning = True
            self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            # Se reenvia como botón izquierdo porque ScrollHandDrag solo
            # reacciona a ese.
            from PySide6.QtGui import QMouseEvent
            forwarded = QMouseEvent(event.type(), event.position(),
                                    event.globalPosition(),
                                    Qt.MouseButton.LeftButton,
                                    Qt.MouseButton.LeftButton, event.modifiers())
            super().mousePressEvent(forwarded)
            return
        if event.button() == Qt.MouseButton.LeftButton:
            item = self.itemAt(event.position().toPoint())
            if not isinstance(item, ElementItem):
                self.background_clicked.emit()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:               # noqa: N802
        if self._panning:
            self._panning = False
            self.setDragMode(QGraphicsView.DragMode.NoDrag)
            self.setCursor(Qt.CursorShape.OpenHandCursor if self._space_held
                           else Qt.CursorShape.ArrowCursor)
            from PySide6.QtGui import QMouseEvent
            forwarded = QMouseEvent(event.type(), event.position(),
                                    event.globalPosition(),
                                    Qt.MouseButton.LeftButton,
                                    Qt.MouseButton.NoButton, event.modifiers())
            super().mouseReleaseEvent(forwarded)
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:         # noqa: N802
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:       # noqa: N802
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = False
            if not self._panning:
                self.setCursor(Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        super().keyReleaseEvent(event)

    # ------------------------------------------------------------------
    # Arrastrar y soltar sobre el documento
    # ------------------------------------------------------------------
    @staticmethod
    def _dropped_paths(event) -> list[str]:
        data = event.mimeData()
        if not data.hasUrls():
            return []
        return [url.toLocalFile() for url in data.urls() if url.toLocalFile()]

    @staticmethod
    def _dropped_stamp_id(event) -> str | None:
        data = event.mimeData()
        if not data.hasFormat(STAMP_MIME_TYPE):
            return None
        try:
            return bytes(data.data(STAMP_MIME_TYPE)).decode("utf-8").strip() or None
        except (UnicodeDecodeError, ValueError):
            return None

    def dragEnterEvent(self, event) -> None:                   # noqa: N802
        if self._dropped_paths(event) or self._dropped_stamp_id(event):
            event.acceptProposedAction()
            self._drop_active = True
            self.viewport().update()

    def dragMoveEvent(self, event) -> None:                    # noqa: N802
        if self._dropped_paths(event) or self._dropped_stamp_id(event):
            event.acceptProposedAction()

    def dragLeaveEvent(self, event) -> None:                   # noqa: N802
        self._drop_active = False
        self.viewport().update()

    def dropEvent(self, event) -> None:                        # noqa: N802
        self._drop_active = False
        self.viewport().update()
        paths = self._dropped_paths(event)
        stamp_id = self._dropped_stamp_id(event)
        if not paths and not stamp_id:
            return
        event.acceptProposedAction()
        # Se envía también el punto de la página donde se ha soltado: si es una
        # imagen, el sello se crea justo ahí en lugar de en la esquina por
        # defecto, que es lo que uno espera al soltar sobre un sitio concreto.
        point = self.mapToScene(event.position().toPoint())
        inside = self._scene.geometry.rect.contains_point(point.x(), point.y())
        target = point if inside else None
        if stamp_id:
            self.stamp_dropped.emit(stamp_id, target)
        else:
            self.paths_dropped.emit(paths, target)

    def drawForeground(self, painter: QPainter, rect) -> None:  # noqa: N802
        super().drawForeground(painter, rect)
        if not getattr(self, "_drop_active", False):
            return
        # Marco de aviso mientras se arrastra algo encima.
        p = theme.active_palette()
        painter.save()
        painter.setBrush(theme.with_alpha(p.accent, 0.10))
        pen = QPen(QColor(p.accent), 2.0 / max(self._zoom, 0.01))
        pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawRect(self._scene.geometry.rect.x,
                         self._scene.geometry.rect.y,
                         self._scene.geometry.width,
                         self._scene.geometry.height)
        painter.restore()
