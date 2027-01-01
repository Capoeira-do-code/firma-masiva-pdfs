"""Inspector: contenido, posición, tamaño, giro y opacidad del elemento activo.

Dos ideas guian este panel:

*El usuario escribe milímetros.* Todos los campos de medida son
``MeasureField``, así que se introduce "35 mm" o "18 mm de margen" y el modelo
recibe puntos. Nadie tiene que pensar en puntos tipográficos.

*Los dos modos de posición son intercambiables sin sorpresas.* Al pasar de
"relativa" a "ancla + márgenes" el sello no se mueve: se convierte la posición
actual, que es lo que hace ``PlacementEngine.convert_position_mode``.

Mientras se arrastra un deslizador se emiten vistas previas y solo al soltarlo se
confirma el cambio, de modo que deshacer retrocede un gesto completo y no
cincuenta pasos intermedios.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QColorDialog, QComboBox, QHBoxLayout,
                               QMenu, QPlainTextEdit, QPushButton,
                               QVBoxLayout, QWidget)

from ..i18n import tr
from ...core.geometry import PageGeometry
from ...core.models import (Anchor, Element, ElementKind, FontFamily, Placement, PositionMode, SizeMode, TextElement)
from ...core.placement import PlacementEngine
from ...core.units import Unit
from ...core.variables import VARIABLES
from .. import theme
from .quick_placement import QuickPlacement
from .pages_panel import PagesPanel, SegmentedChoice
from ..theme import Space
from ..widgets import (Card, FieldLabel, Hint, IconButton,
                       LabeledButton, MeasureField, SliderField, labelled, pair)


class ColourButton(QPushButton):
    """Botón que muestra y elige un color."""

    colour_changed = Signal(tuple)          # (r, g, b) en 0..1

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._colour = (0.0, 0.0, 0.0)
        self.setFixedHeight(30)
        self.setIconSize(QSize(18, 16))
        self.setStyleSheet("padding: 2px 6px;")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(tr("Color del texto"))
        self.setToolTip(tr("Color del texto"))
        self.clicked.connect(self._choose)
        self.refresh_icon()

    def colour(self) -> tuple[float, float, float]:
        return self._colour

    def set_colour(self, colour: tuple[float, float, float]) -> None:
        if self._colour == colour:
            return
        self._colour = tuple(float(c) for c in colour)      # type: ignore[assignment]
        self.refresh_icon()

    def refresh_icon(self) -> None:
        # La muestra conserva el color de la tinta también en modo oscuro.
        qc = QColor.fromRgbF(*self._colour)
        self.setText(qc.name().upper())
        self.setAccessibleDescription(self.text())
        ratio = self.devicePixelRatioF()
        sample = QPixmap(self.iconSize() * ratio)
        sample.setDevicePixelRatio(ratio)
        sample.fill(Qt.GlobalColor.transparent)
        with QPainter(sample) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(qc)
            painter.setPen(QPen(QColor(theme.active_palette().border_strong), 1))
            painter.drawRoundedRect(QRectF(1.5, 1.5, 13, 13), 3, 3)
        self.setIcon(QIcon(sample))

    def _choose(self) -> None:
        chosen = QColorDialog.getColor(QColor.fromRgbF(*self._colour), self,
                                       tr("Color del texto"))
        if chosen.isValid():
            self.set_colour((chosen.redF(), chosen.greenF(), chosen.blueF()))
            self.colour_changed.emit(self._colour)


class InspectorPanel(QWidget):
    """Ajustes del elemento seleccionado."""

    placement_preview = Signal(str, object)     # id, Placement (sin confirmar)
    placement_edited = Signal(str, object)      # id, Placement (confirmado)
    text_edited = Signal(str, str)
    font_edited = Signal(str, object, float, bool, bool)
    colour_edited = Signal(str, tuple)
    image_change_requested = Signal(str)
    white_removal_requested = Signal(str)
    center_requested = Signal(str, bool, bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._element: Element | None = None
        self._geometry = PageGeometry(0, 595.276, 841.890, 0)
        self._aspect: float | None = None
        self._unit = Unit.MM
        self._loading = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self._content_card = self._build_content_card()
        layout.addWidget(self._content_card)
        self.pages = PagesPanel(self)
        layout.addWidget(self.pages)
        self.quick = QuickPlacement(self)
        self.quick.placement_preview.connect(self.placement_preview)
        self.quick.placement_edited.connect(self.placement_edited)
        layout.addWidget(self.quick)
        self._geometry_card = self._build_geometry_card()
        layout.addWidget(self._geometry_card)

        self.set_element(None)

    # ==================================================================
    # Construcción
    # ==================================================================
    def _build_content_card(self) -> Card:
        card = Card(padding=0)
        card.layout().setContentsMargins(16, 0, 16, 16)
        # Solo el editor visible debe aportar altura al panel.
        # --- imagen ---------------------------------------------------
        image_page = QWidget()
        image_layout = QVBoxLayout(image_page)
        image_layout.setContentsMargins(0, 0, 0, 0)
        image_layout.setSpacing(Space.SM)

        buttons = QHBoxLayout()
        buttons.setSpacing(Space.SM)
        change = LabeledButton("image", tr("Cambiar"), image_page)
        change.setToolTip(tr("Elegir otra imagen para este elemento"))
        change.clicked.connect(lambda: self._request(self.image_change_requested))
        white = LabeledButton("droplet", tr("Sin fondo"), image_page)
        white.setToolTip(tr("Eliminar el fondo blanco de la imagen (no destructivo)"))
        white.clicked.connect(lambda: self._request(self.white_removal_requested))
        buttons.addWidget(change, 1)
        buttons.addWidget(white, 1)
        image_layout.addLayout(buttons)
        self._image_page = card.add(image_page)

        # --- texto ----------------------------------------------------
        text_page = QWidget()
        text_layout = QVBoxLayout(text_page)
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(Space.SM)

        self._text_edit = QPlainTextEdit(text_page)
        self._text_edit.setPlaceholderText(tr("Firmado el {date}"))
        self._text_edit.setAccessibleName(tr("Texto o fecha"))
        self._text_edit.setStyleSheet("font-size: 13px;")
        self._text_edit.setFixedHeight(58)
        self._text_edit.setToolTip(
            tr("Texto que se estampará. Admite variables como {date} o {filename}."))
        self._text_edit.textChanged.connect(self._on_text_changed)
        text_layout.addWidget(self._text_edit)

        self._variables_hint = Hint("")
        self._variables_hint.setVisible(False)
        text_layout.addWidget(self._variables_hint)

        font_row = QHBoxLayout()
        font_row.setSpacing(Space.SM)
        self._family = QComboBox(text_page)
        self._family.setFixedHeight(34)
        for family in FontFamily:
            self._family.addItem(family.label, family.value)
        self._family.currentIndexChanged.connect(lambda _: self._emit_font())
        self._font_size = MeasureField(text_page, unit=Unit.PT, minimum_pt=4.0,
                                       maximum_pt=400.0)
        self._font_size.setFixedHeight(34)
        self._font_size.setToolTip(tr("Tamaño de la letra en puntos"))
        self._font_size.value_changed_pt.connect(lambda _: self._emit_font())
        font_row.addWidget(self._family, 2)
        font_row.addWidget(self._font_size, 1)
        text_layout.addLayout(font_row)

        style_row = QHBoxLayout()
        style_row.setSpacing(6)
        self._bold = QPushButton("B", text_page)
        self._bold.setCheckable(True)
        self._bold.setToolTip(tr("Negrita"))
        self._bold.setAccessibleName(tr("Negrita"))
        self._bold.setFixedSize(32, 30)
        self._bold.setObjectName("Chip")
        self._bold.setStyleSheet("font-weight: 700; padding: 1px; font-size: 14px;")
        self._bold.toggled.connect(lambda _: self._emit_font())
        self._italic = QPushButton("I", text_page)
        self._italic.setCheckable(True)
        self._italic.setToolTip(tr("Cursiva"))
        self._italic.setAccessibleName(tr("Cursiva"))
        self._italic.setFixedSize(32, 30)
        self._italic.setObjectName("Chip")
        self._italic.setStyleSheet("font-style: italic; padding: 1px; font-size: 14px;")
        self._italic.toggled.connect(lambda _: self._emit_font())
        self._colour = ColourButton(text_page)
        self._colour.colour_changed.connect(
            lambda colour: self._emit(self.colour_edited, colour))
        style_row.addWidget(self._bold)
        style_row.addWidget(self._italic)
        style_row.addWidget(self._colour, 1)

        self.insert_variable = LabeledButton("plus", tr("Insertar"), text_page)
        self.insert_variable.setObjectName("InsertVariable")
        self.insert_variable.setFixedHeight(30)
        menu = QMenu(self.insert_variable)
        for spec in VARIABLES[:4]:
            label = tr("{0} (ejemplo: {1})", tr(spec.description), spec.example)
            menu.addAction(label, lambda _checked=False, key=spec.name: self._insert_variable(key))
        menu.addSeparator()
        menu.addAction(tr("Nombre del archivo"), lambda: self._insert_variable("filename"))
        menu.addAction(tr("Número de página"), lambda: self._insert_variable("page"))
        self.insert_variable.setMenu(menu)
        style_row.addWidget(self.insert_variable)
        text_layout.addLayout(style_row)
        self._text_page = card.add(text_page)
        return card

    def _build_geometry_card(self) -> Card:
        card = Card(tr("Ajustes avanzados"), padding=16, spacing=10)
        card.add(FieldLabel(tr("Posición")))

        self._position_mode = SegmentedChoice(
            [(PositionMode.RELATIVE, tr("Relativa")), (PositionMode.ANCHOR, tr("Ancla"))],
            card)
        self._position_mode.changed.connect(self._on_position_mode_changed)
        self._position_mode.setToolTip(
            tr("Relativa: el sello guarda su posición como porcentaje de la página.\nAncla: el sello se mide desde un borde en milímetros."))
        card.add(self._position_mode)

        # --- posición relativa ---------------------------------------
        relative = QWidget()
        relative_layout = QVBoxLayout(relative)
        relative_layout.setContentsMargins(0, 0, 0, 0)
        relative_layout.setSpacing(Space.XS)
        self._pos_x = MeasureField(relative, minimum_pt=-3000.0, maximum_pt=6000.0)
        self._pos_y = MeasureField(relative, minimum_pt=-3000.0, maximum_pt=6000.0)
        self._pos_x.setToolTip(tr("Distancia desde el borde izquierdo de la página"))
        self._pos_y.setToolTip(tr("Distancia desde el borde superior de la página"))
        self._pos_x.value_changed_pt.connect(lambda _: self._emit_placement())
        self._pos_y.value_changed_pt.connect(lambda _: self._emit_placement())
        relative_layout.addWidget(pair(labelled("X", self._pos_x),
                                       labelled("Y", self._pos_y)))
        self._relative_hint = Hint("")
        relative_layout.addWidget(self._relative_hint)
        self._relative_page = card.add(relative)

        # --- ancla + márgenes ----------------------------------------
        anchored = QWidget()
        anchored_layout = QVBoxLayout(anchored)
        anchored_layout.setContentsMargins(0, 0, 0, 0)
        anchored_layout.setSpacing(Space.SM)
        self._anchor = QComboBox(anchored)
        self._anchor.setAccessibleName(tr("Ancla"))
        self._anchor.setToolTip(tr("Elige la esquina o el borde de referencia del sello"))
        for anchor in Anchor:
            self._anchor.addItem(tr(anchor.label), anchor.value)
        self._anchor.activated.connect(
            lambda _index: self._on_anchor_changed(Anchor(self._anchor.currentData())))
        anchored_layout.addWidget(self._anchor)

        self._margin_x = MeasureField(anchored, minimum_pt=-2000.0, maximum_pt=2000.0)
        self._margin_y = MeasureField(anchored, minimum_pt=-2000.0, maximum_pt=2000.0)
        self._margin_x.value_changed_pt.connect(lambda _: self._emit_placement())
        self._margin_y.value_changed_pt.connect(lambda _: self._emit_placement())
        self._margin_x_label = labelled(tr("Margen X"), self._margin_x)
        self._margin_y_label = labelled(tr("Margen Y"), self._margin_y)
        anchored_layout.addWidget(pair(self._margin_x_label, self._margin_y_label))
        self._anchor_page = card.add(anchored)

        # --- centrar --------------------------------------------------
        centre_row = QHBoxLayout()
        centre_row.setSpacing(Space.XS)
        centre_h = LabeledButton("", tr("Centrar X"), card)
        centre_h.clicked.connect(
            lambda: self._request_center(horizontal=True, vertical=False))
        centre_v = LabeledButton("", tr("Centrar Y"), card)
        centre_v.clicked.connect(
            lambda: self._request_center(horizontal=False, vertical=True))
        centre_both = IconButton("center", tr("Centrar en la página"), card,
                                 button_size=30, size=15)
        centre_both.clicked.connect(
            lambda: self._request_center(horizontal=True, vertical=True))
        centre_row.addWidget(centre_h, 1)
        centre_row.addWidget(centre_v, 1)
        centre_row.addWidget(centre_both)
        card.add_layout(centre_row)

        # --- tamaño ---------------------------------------------------
        self._size_title = card.add(FieldLabel(tr("Tamaño")))
        self._size_mode = SegmentedChoice(
            [(SizeMode.ABSOLUTE, tr("Fijo (mm)")),
             (SizeMode.RELATIVE, tr("Proporcional"))], card)
        self._size_mode.changed.connect(self._on_size_mode_changed)
        self._size_mode.setToolTip(
            tr("Tamaño fijo: el sello mide lo mismo en A4 y en Letter.\nProporcional: el sello crece con el ancho de la página."))
        card.add(self._size_mode)

        self._size_fields = card.add(QWidget())
        size_row = QHBoxLayout(self._size_fields)
        size_row.setContentsMargins(0, 0, 0, 0)
        size_row.setSpacing(Space.XS)
        self._width = MeasureField(card, minimum_pt=2.0, maximum_pt=4000.0)
        self._height = MeasureField(card, minimum_pt=2.0, maximum_pt=4000.0)
        self._width.value_changed_pt.connect(self._on_width_changed)
        self._height.value_changed_pt.connect(self._on_height_changed)
        self._aspect_lock = IconButton("lock", tr("Mantener la proporción"), card,
                                       checkable=True, button_size=30, size=15)
        self._aspect_lock.setChecked(True)
        self._aspect_lock.toggled.connect(self._on_aspect_toggled)
        size_row.addWidget(labelled(tr("Ancho"), self._width), 1)
        size_row.addWidget(labelled(tr("Alto"), self._height), 1)
        wrapper = QVBoxLayout()
        wrapper.addWidget(FieldLabel(" "))
        wrapper.addWidget(self._aspect_lock)
        size_row.addLayout(wrapper)

        self._size_hint = Hint("")
        card.add(self._size_hint)

        # --- giro y opacidad -----------------------------------------
        self._rotation = SliderField(tr("Giro"), 0, 359, 0, card, suffix="°",
                                     tooltip=tr("Giro del sello en sentido horario"))
        self._rotation.changed.connect(self._on_slider_changed)
        self._rotation.slider.sliderReleased.connect(self._emit_placement)
        card.add(self._rotation)

        self._angles = SegmentedChoice([(angle, f"{angle}°") for angle in (0, 90, 180, 270)], card)
        self._angles.changed.connect(self._set_rotation)
        self._rotation.changed.connect(self._angles.set_value)
        card.add(self._angles)

        self._opacity = SliderField(tr("Opacidad"), 5, 100, 100, card, suffix=" %",
                                    tooltip=tr("Transparencia del sello"))
        self._opacity.changed.connect(self._on_slider_changed)
        self._opacity.slider.sliderReleased.connect(self._emit_placement)
        card.add(self._opacity)

        card.set_collapsible(True)
        return card

    # ==================================================================
    # Estado
    # ==================================================================
    def set_unit(self, unit: Unit) -> None:
        self._unit = unit
        self._size_mode._group.button(0).setText(tr("Fijo (mm)").replace("mm", unit.label))
        for field in (self._pos_x, self._pos_y, self._margin_x, self._margin_y,
                      self._width, self._height):
            field.apply_unit(unit)
        self.refresh()

    def set_page_geometry(self, geometry: PageGeometry) -> None:
        self._geometry = geometry
        self.refresh()

    def set_natural_aspect(self, aspect: float | None) -> None:
        self._aspect = aspect
        self.refresh()

    def set_element(self, element: Element | None,
                    natural_aspect: float | None = None) -> None:
        self._element = element
        self._aspect = natural_aspect
        has = element is not None
        self.setVisible(has)
        if has:
            self.refresh()
        else:
            self.quick.refresh(None, self._geometry, None, self._unit)

    def show_controls(self, editable: bool) -> None:
        """En otra página solo se ofrecen las acciones de destino."""
        for section in (self._content_card, self.quick, self._geometry_card):
            section.setVisible(editable)

    # ==================================================================
    # Refresco desde el modelo
    # ==================================================================
    def refresh(self) -> None:
        element = self._element
        if element is None:
            return
        self._loading = True
        try:
            placement = element.placement
            is_text = element.kind is ElementKind.TEXT
            self._image_page.setVisible(not is_text)
            self._text_page.setVisible(is_text)
            self.quick.refresh(element, self._geometry, self._aspect, self._unit)

            if isinstance(element, TextElement):
                if self._text_edit.toPlainText() != element.text:
                    self._text_edit.setPlainText(element.text)
                index = self._family.findData(element.family.value)
                if index >= 0:
                    self._family.setCurrentIndex(index)
                self._font_size.set_value_pt(element.font_size)
                self._bold.setChecked(element.bold)
                self._italic.setChecked(element.italic)
                self._colour.set_colour(element.color)
                self._update_variables_hint(element.text)

            # --- posición ---------------------------------------------
            self._position_mode.set_value(placement.position_mode)
            anchored = placement.position_mode is PositionMode.ANCHOR
            self._relative_page.setVisible(not anchored)
            self._anchor_page.setVisible(anchored)

            rect = PlacementEngine.resolve(placement, self._geometry, self._aspect)
            self._pos_x.set_value_pt(rect.x)
            self._pos_y.set_value_pt(rect.y)
            self._relative_hint.setText(
                tr("Centro al {0:.1f} % del ancho y al {1:.1f} % del alto", placement.rel_x * 100, placement.rel_y * 100))

            self._anchor.setCurrentIndex(self._anchor.findData(placement.anchor.value))
            self._margin_x.set_value_pt(placement.margin_x)
            self._margin_y.set_value_pt(placement.margin_y)
            self._relabel_margins(placement.anchor)

            # --- tamaño -----------------------------------------------
            for control in (self._size_title, self._size_mode, self._size_fields):
                control.setVisible(not is_text)
            self._size_mode.set_value(placement.size_mode)
            self._width.set_value_pt(rect.width)
            self._height.set_value_pt(rect.height)
            self._aspect_lock.setChecked(placement.keep_aspect)
            self._aspect_lock.set_icon_name("lock" if placement.keep_aspect
                                            else "unlock")
            self._height.setEnabled(not placement.keep_aspect or self._aspect is None)
            if placement.size_mode is SizeMode.RELATIVE:
                self._size_hint.setText(
                    tr("{0:.1f} % del ancho de la página", placement.rel_width * 100))
            elif is_text:
                self._size_hint.setText(
                    tr("El tamaño del texto lo fija la letra; al arrastrar una esquina cambia el tamaño de letra."))
            else:
                self._size_hint.setText("")
            self._size_hint.setVisible(bool(self._size_hint.text()))

            self._rotation.set_value(int(round(placement.rotation)))
            self._angles.set_value(self._rotation.value())
            self._opacity.set_value(int(round(placement.opacity * 100)))
        finally:
            self._loading = False

    def _relabel_margins(self, anchor: Anchor) -> None:
        """Las etiquetas cambian con el ancla: "margen derecho" cuando procede."""
        for holder, text in ((self._margin_x_label, anchor.margin_x_label),
                             (self._margin_y_label, anchor.margin_y_label)):
            label = holder.findChild(FieldLabel)
            if label is not None:
                label.setText(tr(text))

    def _update_variables_hint(self, text: str) -> None:
        from ...core.variables import unknown_variables
        unknown = unknown_variables(text)
        if unknown:
            names = ", ".join(f"{{{name}}}" for name in unknown)
            self._variables_hint.setText(
                tr("Estas variables no existen y se escribirán tal cual: {0}", names))
            self._variables_hint.setVisible(True)
        else:
            self._variables_hint.setVisible(False)

    # ==================================================================
    # Emisión de cambios
    # ==================================================================
    def _current_id(self) -> str | None:
        return self._element.id if self._element is not None else None

    def _emit(self, signal, *args) -> None:
        element_id = self._current_id()
        if element_id and not self._loading:
            signal.emit(element_id, *args)

    def _request(self, signal) -> None:
        element_id = self._current_id()
        if element_id:
            signal.emit(element_id)

    def _request_center(self, *, horizontal: bool, vertical: bool) -> None:
        element_id = self._current_id()
        if element_id:
            self.center_requested.emit(element_id, horizontal, vertical)

    def _build_placement(self) -> Placement | None:
        """Construye el ``Placement`` que describen los campos actuales."""
        if self._element is None:
            return None
        placement = self._element.placement.copy()
        placement.position_mode = (self._position_mode.value()
                                   or placement.position_mode)
        placement.size_mode = self._size_mode.value() or placement.size_mode
        placement.keep_aspect = self._aspect_lock.isChecked()
        placement.rotation = float(self._rotation.value())
        placement.opacity = self._opacity.value() / 100.0

        width = self._width.value_pt()
        height = self._height.value_pt()
        if placement.keep_aspect and self._aspect:
            height = width / self._aspect
        placement.width = width
        placement.height = height
        if placement.size_mode is SizeMode.RELATIVE and self._geometry.width > 0:
            placement.rel_width = width / self._geometry.width

        if placement.position_mode is PositionMode.ANCHOR:
            placement.anchor = Anchor(self._anchor.currentData())
            placement.margin_x = self._margin_x.value_pt()
            placement.margin_y = self._margin_y.value_pt()
        else:
            # Los campos X/Y son la esquina superior izquierda; el modelo guarda
            # el centro en fracciones, así que se convierte aquí.
            from ...core.geometry import Rect
            rect = Rect(self._pos_x.value_pt(), self._pos_y.value_pt(),
                        width, height)
            placement = PlacementEngine.apply_rect(placement, rect, self._geometry)
            placement.rotation = float(self._rotation.value())
            placement.opacity = self._opacity.value() / 100.0
        placement.clamp()
        return placement

    def _emit_placement(self) -> None:
        if self._loading:
            return
        placement = self._build_placement()
        if placement is not None:
            self._emit(self.placement_edited, placement)

    def _on_slider_changed(self, value: int) -> None:
        if self._loading:
            return
        if self._rotation.slider.isSliderDown() or self._opacity.slider.isSliderDown():
            placement = self._build_placement()
            if placement is not None:
                self._emit(self.placement_preview, placement)
        else:
            # Las flechas del teclado y la rueda no emiten sliderReleased.
            self._emit_placement()

    # --- reacciones concretas ------------------------------------------
    def _on_position_mode_changed(self, mode: PositionMode) -> None:
        if self._loading or self._element is None:
            return
        anchor = None
        if mode is PositionMode.ANCHOR:
            rect = PlacementEngine.resolve(self._element.placement,
                                           self._geometry, self._aspect)
            anchor = PlacementEngine.best_anchor_for(rect, self._geometry)
        placement = PlacementEngine.convert_position_mode(
            self._element.placement, self._geometry, mode, self._aspect, anchor)
        self._emit(self.placement_edited, placement)

    def _on_size_mode_changed(self, mode: SizeMode) -> None:
        if self._loading or self._element is None:
            return
        placement = PlacementEngine.convert_size_mode(
            self._element.placement, self._geometry, mode, self._aspect)
        self._emit(self.placement_edited, placement)

    def _on_anchor_changed(self, anchor: Anchor) -> None:
        if self._loading or self._element is None:
            return
        self._relabel_margins(anchor)
        # Al cambiar de ancla se conserva el tamaño y se recalculan los márgenes
        # desde el nuevo borde, manteniendo el sello donde estaba.
        placement = self._element.placement.copy()
        placement.anchor = anchor
        rect = PlacementEngine.resolve(self._element.placement, self._geometry,
                                       self._aspect)
        updated = PlacementEngine.apply_rect(placement, rect, self._geometry)
        self._emit(self.placement_edited, updated)

    def _on_width_changed(self, width_pt: float) -> None:
        if self._loading:
            return
        if self._aspect_lock.isChecked() and self._aspect:
            self._height.set_value_pt(width_pt / self._aspect)
        self._emit_placement()

    def _on_height_changed(self, height_pt: float) -> None:
        if self._loading:
            return
        if self._aspect_lock.isChecked() and self._aspect:
            self._width.set_value_pt(height_pt * self._aspect)
        self._emit_placement()

    def _on_aspect_toggled(self, checked: bool) -> None:
        self._aspect_lock.set_icon_name("lock" if checked else "unlock")
        self._height.setEnabled(not checked or self._aspect is None)
        if self._loading:
            return
        if checked and self._aspect:
            self._height.set_value_pt(self._width.value_pt() / self._aspect)
        self._emit_placement()

    def _set_rotation(self, angle: int) -> None:
        self._rotation.set_value(angle)
        self._emit_placement()

    def _on_text_changed(self) -> None:
        if self._loading:
            return
        text = self._text_edit.toPlainText()
        self._update_variables_hint(text)
        self._emit(self.text_edited, text)

    def _insert_variable(self, name: str) -> None:
        self._text_edit.insertPlainText(f"{{{name}}}")
        self._text_edit.setFocus()

    def _emit_font(self) -> None:
        if self._loading:
            return
        family = FontFamily(self._family.currentData() or FontFamily.SANS)
        self._emit(self.font_edited, family, self._font_size.value_pt(),
                   self._bold.isChecked(), self._italic.isChecked())
