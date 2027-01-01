"""Colocación directa sobre la página visible, en coordenadas PDF."""

from __future__ import annotations

from math import ceil, floor

from PySide6.QtCore import QPointF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ...core.geometry import PageGeometry, Rect
from ...core.models import (
    Anchor,
    Element,
    ImageElement,
    Placement,
    PositionMode,
    SizeMode,
)
from ...core.placement import MIN_SIZE_PT, PlacementEngine
from ...core.units import Unit, format_pt, mm_to_pt
from .. import theme
from ..i18n import tr
from ..widgets import Hint, IconButton, SectionTitle

_MARGIN = mm_to_pt(14)


class _Point(QAbstractButton):
    """Un punto de la hoja con área de clic y foco de teclado propios."""

    def __init__(self, anchor: Anchor) -> None:
        super().__init__()
        self.setFixedSize(26, 28)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(tr(anchor.label))
        self.setToolTip(self.accessibleName())

    def paintEvent(self, event) -> None:
        p = theme.active_palette()
        center = QPointF(self.width() / 2, self.height() / 2)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            if self.hasFocus() or self.underMouse() or self.isChecked():
                painter.setBrush(QColor(p.accent_soft if self.isChecked() else p.border))
                if self.hasFocus():
                    painter.setPen(QPen(QColor(p.handle), 1))
                painter.drawEllipse(center, 10, 10)
                painter.setPen(Qt.PenStyle.NoPen)
            if self.isChecked():
                painter.setBrush(QColor(p.handle))
                painter.drawEllipse(center, 6, 6)
                painter.setBrush(QColor(p.surface))
                painter.drawEllipse(center, 2, 2)
            else:
                painter.setBrush(QColor(p.text if self.underMouse() else p.text_faint))
                painter.drawEllipse(center, 2.7, 2.7)


class _Page(QWidget):
    chosen = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        # La izquierda física del PDF sigue a la izquierda en idiomas RTL.
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.setFixedSize(90, 100)
        grid = QGridLayout(self)
        grid.setContentsMargins(6, 8, 6, 8)
        grid.setSpacing(0)
        group = QButtonGroup(self)
        self.points = {}
        for row, anchors in enumerate(Anchor.grid()):
            for col, anchor in enumerate(anchors):
                button = _Point(anchor)
                button.clicked.connect(lambda _checked, a=anchor: self.chosen.emit(a))
                group.addButton(button)
                grid.addWidget(button, row, col)
                self.points[anchor] = button

    def paintEvent(self, event) -> None:
        p = theme.active_palette()
        edge = QPainterPath(QPointF(5, .5))
        edge.lineTo(76, .5)
        edge.lineTo(89.5, 14)
        edge.lineTo(89.5, 95)
        edge.quadTo(89.5, 99.5, 85, 99.5)
        edge.lineTo(5, 99.5)
        edge.quadTo(.5, 99.5, .5, 95)
        edge.lineTo(.5, 5)
        edge.quadTo(.5, .5, 5, .5)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(p.border_strong), 1))
            painter.setBrush(QColor(p.surface_alt))
            painter.drawPath(edge)
            fold = QPainterPath(QPointF(76, .5))
            fold.lineTo(76, 11)
            fold.quadTo(76, 14, 79, 14)
            fold.lineTo(89.5, 14)
            painter.setBrush(QColor(p.border))
            painter.drawPath(fold)


class _PlacementHint(Hint):
    """Reservar las líneas que corresponden al ancho real junto a la hoja."""

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        # En Windows Qt puede calcular la altura antes de que el deslizador
        # y la cuadrícula hayan repartido el ancho del inspector.
        if event.size().width() != event.oldSize().width():
            # heightForWidth respeta el mínimo anterior incluso al ensanchar.
            self.setMinimumHeight(0)
            self.setMinimumHeight(self.heightForWidth(event.size().width()))


class _WidthSlider(QSlider):
    def wheelEvent(self, event) -> None:
        # Desplazar el inspector con la rueda no debe redimensionar la firma.
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()


class QuickPlacement(QFrame):
    """Nueve destinos y un ajuste proporcional del ancho de la firma."""

    placement_preview = Signal(str, object)
    placement_edited = Signal(str, object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self._element_id: str | None = None
        self._preview: Placement | None = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(24)

        left = QVBoxLayout()
        left.setSpacing(10)
        position = SectionTitle(tr("Posición"))
        position.setWordWrap(True)
        position.setMaximumWidth(134)
        left.addWidget(position)
        self.page = _Page()
        self.page.chosen.connect(self._place)
        left.addWidget(self.page)
        left.addStretch()
        layout.addLayout(left)

        right = QVBoxLayout()
        right.setSpacing(10)
        self.sizing = QWidget()
        # Algunos estilos nativos calculan el mínimo de la fila a partir
        # del ancho preferido del deslizador. Dar prioridad al espacio real.
        self.sizing.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        sizes = QVBoxLayout(self.sizing)
        sizes.setContentsMargins(0, 0, 0, 0)
        sizes.setSpacing(10)
        heading = QHBoxLayout()
        title = SectionTitle(tr("Tamaño"))
        title.setWordWrap(True)
        heading.addWidget(title, 1)
        self.value = QLabel()
        self.value.setObjectName("Hint")
        self.value.setStyleSheet("font-size: 13px; font-weight: 500;")
        self.value.setToolTip(tr("Ancho"))
        heading.addWidget(self.value)
        sizes.addLayout(heading)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.smaller = IconButton("minus", tr("Reducir"), size=15, button_size=28)
        self.larger = IconButton("plus", tr("Ampliar"), size=15, button_size=28)
        self.slider = _WidthSlider(Qt.Orientation.Horizontal)
        self.slider.setMinimumWidth(56)
        self.slider.setAccessibleName(tr("Ancho"))
        if self.isRightToLeft():
            self.slider.setStyleSheet(
                "QSlider::sub-page:horizontal { background: transparent; }"
                "QSlider::add-page:horizontal { background: palette(highlight); border-radius: 2px; }")
        title.setBuddy(self.slider)
        self.slider.valueChanged.connect(self._resize)
        self.slider.sliderReleased.connect(self._finish_resize)
        self.smaller.clicked.connect(lambda: self.slider.triggerAction(QSlider.SliderSingleStepSub))
        self.larger.clicked.connect(lambda: self.slider.triggerAction(QSlider.SliderSingleStepAdd))
        row.addWidget(self.smaller)
        row.addWidget(self.slider, 1)
        row.addWidget(self.larger)
        sizes.addLayout(row)
        right.addWidget(self.sizing)
        self.hint = _PlacementHint(tr("Arrastra para mover. Usa las esquinas para cambiar el tamaño."))
        self.hint.setMinimumWidth(100)
        right.addWidget(self.hint, 1)
        layout.addLayout(right, 1)

    def refresh(self, element: Element | None, geometry: PageGeometry,
                aspect: float | None, unit: Unit) -> None:
        self._element_id = element.id if element else None
        self._preview = None
        self.setVisible(element is not None)
        if element is None:
            return
        self._geometry = geometry
        self._placement = element.placement.copy()
        self._aspect = aspect
        self._unit = unit
        image = isinstance(element, ImageElement)
        self.sizing.setVisible(image)
        self.hint.setAlignment(Qt.AlignmentFlag.AlignLeading |
                               (Qt.AlignmentFlag.AlignTop if image else Qt.AlignmentFlag.AlignVCenter))
        # Un rectángulo de ancho 1 da las dimensiones de la envolvente por
        # punto de ancho. Así, el límite sirve también para giros intermedios.
        ratio = PlacementEngine.effective_aspect(self._placement, aspect)
        bounds = Rect(0, 0, 1, 1 / ratio).rotated_bounds(self._placement.rotation)
        self._max_width = min(geometry.width / bounds.width, geometry.height / bounds.height)
        if self._placement.size_mode is SizeMode.RELATIVE:
            self._max_width = min(self._max_width, 3 * geometry.width)
        minimum = MIN_SIZE_PT * max(1, ratio)
        self.setEnabled(self._max_width >= minimum)
        self._scale = 10 ** unit.decimals
        with QSignalBlocker(self.slider):
            self.slider.setSliderDown(False)
            self.slider.setRange(ceil(unit.from_pt(minimum) * self._scale),
                                 floor(unit.from_pt(self._max_width) * self._scale))
            self.slider.setSingleStep(round(unit.step * self._scale))
            self.slider.setPageStep(self.slider.singleStep() * 5)
        self._show_placement(self._placement)
        self._start_value = self.slider.value()

    def _show_placement(self, placement: Placement) -> None:
        rect = PlacementEngine.resolve(placement, self._geometry, self._aspect)
        current = PlacementEngine.best_anchor_for(rect, self._geometry)
        self.page.points[current].setChecked(True)
        width = format_pt(rect.width, self._unit)
        self.value.setText(width)
        self.slider.setAccessibleDescription(width)
        with QSignalBlocker(self.slider):
            self.slider.setValue(round(self._unit.from_pt(rect.width) * self._scale))
        self.smaller.setEnabled(self.slider.value() > self.slider.minimum())
        self.larger.setEnabled(self.slider.value() < self.slider.maximum())

    def _place(self, anchor: Anchor) -> None:
        if not self._element_id:
            return
        page = self._geometry
        target = self._placement.copy()
        target.anchor = anchor
        width, _ = PlacementEngine.resolve_size(target, page, self._aspect)
        if width > self._max_width:
            target = PlacementEngine.resize_keeping_anchor(target, page, self._max_width, self._aspect)
        bounds = PlacementEngine.visual_bounds(target, page, self._aspect)
        fx, fy = anchor.factors
        dx = max(0, page.width - bounds.width - 2 * _MARGIN)
        dy = max(0, page.height - bounds.height - 2 * _MARGIN)
        target = PlacementEngine.move_center_to(
            target, page.width / 2 + (fx - .5) * dx, page.height / 2 + (fy - .5) * dy,
            page, self._aspect)
        self._commit(target)

    def _resize(self, value: int) -> None:
        if not self._element_id:
            return
        if value == self._start_value:
            target = self._placement.copy()
        else:
            target = self._resized(self._unit.to_pt(value / self._scale))
        if self.slider.isSliderDown():
            self._preview = target
            self._show_placement(target)
            self.placement_preview.emit(self._element_id, target)
        else:
            self._commit(target)

    def _resized(self, width: float) -> Placement:
        # Partir siempre del inicio del gesto evita acumular redondeos y
        # permite volver al punto inicial tras tocar el borde de la página.
        source, page = self._placement, self._geometry
        target = PlacementEngine.resize_keeping_anchor(source, page, width, self._aspect)
        original = PlacementEngine.visual_bounds(source, page, self._aspect)
        bounds = PlacementEngine.visual_bounds(target, page, self._aspect)
        fx, fy = source.anchor.factors if source.position_mode is PositionMode.ANCHOR else (.5, .5)
        cx = original.center_x + (.5 - fx) * (bounds.width - original.width)
        cy = original.center_y + (.5 - fy) * (bounds.height - original.height)
        cx = min(max(cx, bounds.width / 2), page.width - bounds.width / 2)
        cy = min(max(cy, bounds.height / 2), page.height - bounds.height / 2)
        return PlacementEngine.move_center_to(target, cx, cy, page, self._aspect)

    def _finish_resize(self) -> None:
        if self._preview is not None:
            target, self._preview = self._preview, None
            self._commit(target)

    def _commit(self, target: Placement) -> None:
        changed = target.to_dict() != self._placement.to_dict()
        self._placement = target
        self._show_placement(target)
        self._start_value = self.slider.value()
        if changed:
            self.placement_edited.emit(self._element_id, target)
