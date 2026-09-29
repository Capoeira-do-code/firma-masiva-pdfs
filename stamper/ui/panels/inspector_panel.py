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

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (QColorDialog, QComboBox, QHBoxLayout, QLabel,
                               QPlainTextEdit, QPushButton, QStackedWidget,
                               QVBoxLayout, QWidget)

from ...core.geometry import PageGeometry
from ...core.models import (Anchor, Element, ElementKind, FontFamily, Placement, PositionMode, SizeMode, TextElement)
from ...core.placement import PlacementEngine
from ...core.units import Unit
from ...core.variables import VARIABLES
from .. import icons, theme
from ..theme import Radius, Space
from ..widgets import (AnchorGrid, Card, ChipGroup, FieldLabel, Hint, IconButton,
                       LabeledButton, MeasureField, SliderField, labelled, pair)


class ColourButton(QPushButton):
    """Botón que muestra y elige un color."""

    colour_changed = Signal(tuple)          # (r, g, b) en 0..1

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._colour = (0.0, 0.0, 0.0)
        self.setFixedHeight(28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Color del texto")
        self.clicked.connect(self._choose)
        self._refresh()

    def colour(self) -> tuple[float, float, float]:
        return self._colour

    def set_colour(self, colour: tuple[float, float, float]) -> None:
        self._colour = tuple(float(c) for c in colour)      # type: ignore[assignment]
        self._refresh()

    def _refresh(self) -> None:
        p = theme.active_palette()
        qc = QColor.fromRgbF(*self._colour)
        self.setText(qc.name().upper())
        self.setStyleSheet(
            f"QPushButton {{ background: {qc.name()}; "
            f"color: {'#FFFFFF' if qc.lightness() < 140 else '#101014'}; "
            f"border: 1px solid {p.border_strong}; border-radius: {Radius.SM}px; "
            f"font-size: 11px; font-weight: 600; padding: 4px 10px; }}")

    def _choose(self) -> None:
        chosen = QColorDialog.getColor(QColor.fromRgbF(*self._colour), self,
                                       "Color del texto")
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
        layout.setSpacing(Space.SM)

        self._content_card = self._build_content_card()
        layout.addWidget(self._content_card)
        self._geometry_card = self._build_geometry_card()
        layout.addWidget(self._geometry_card)

        self._placeholder = Hint(
            "Selecciona un elemento para ajustar su posición y su tamaño.")
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._placeholder)

        self.set_element(None)

    # ==================================================================
    # Construcción
    # ==================================================================
    def _build_content_card(self) -> Card:
        card = Card("Contenido")
        self._content_stack = QStackedWidget(card)

        # --- imagen ---------------------------------------------------
        image_page = QWidget()
        image_layout = QVBoxLayout(image_page)
        image_layout.setContentsMargins(0, 0, 0, 0)
        image_layout.setSpacing(Space.SM)

        preview_row = QHBoxLayout()
        preview_row.setSpacing(Space.SM)
        self._thumb = QLabel()
        self._thumb.setFixedSize(76, 50)
        self._thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._thumb.setStyleSheet(
            f"background: {theme.active_palette().surface_alt};"
            f"border: 1px solid {theme.active_palette().border};"
            f"border-radius: {Radius.SM}px;")
        preview_row.addWidget(self._thumb)

        info_column = QVBoxLayout()
        info_column.setSpacing(2)
        self._image_name = QLabel("Sin imagen")
        self._image_name.setWordWrap(True)
        self._image_name.setStyleSheet("font-size: 12px; font-weight: 600;")
        self._image_size = Hint("")
        info_column.addWidget(self._image_name)
        info_column.addWidget(self._image_size)
        info_column.addStretch(1)
        preview_row.addLayout(info_column, 1)
        image_layout.addLayout(preview_row)

        buttons = QHBoxLayout()
        buttons.setSpacing(Space.XS)
        change = LabeledButton("image", "Cambiar", image_page)
        change.setToolTip("Elegir otra imagen para este elemento")
        change.clicked.connect(lambda: self._request(self.image_change_requested))
        white = LabeledButton("droplet", "Sin fondo", image_page)
        white.setToolTip("Eliminar el fondo blanco de la imagen (no destructivo)")
        white.clicked.connect(lambda: self._request(self.white_removal_requested))
        buttons.addWidget(change, 1)
        buttons.addWidget(white, 1)
        image_layout.addLayout(buttons)
        self._content_stack.addWidget(image_page)

        # --- texto ----------------------------------------------------
        text_page = QWidget()
        text_layout = QVBoxLayout(text_page)
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(Space.SM)

        self._text_edit = QPlainTextEdit(text_page)
        self._text_edit.setPlaceholderText("Firmado el {date}")
        self._text_edit.setFixedHeight(58)
        self._text_edit.setToolTip(
            "Texto que se estampará. Admite variables como {date} o {filename}.")
        self._text_edit.textChanged.connect(self._on_text_changed)
        text_layout.addWidget(self._text_edit)

        self._variables_hint = Hint("")
        self._variables_hint.setVisible(False)
        text_layout.addWidget(self._variables_hint)

        chips_row = QWidget()
        chips_layout = QHBoxLayout(chips_row)
        chips_layout.setContentsMargins(0, 0, 0, 0)
        chips_layout.setSpacing(Space.XS)
        chips_layout.addWidget(FieldLabel("Insertar:"))
        for spec in VARIABLES[:4]:
            chip = QPushButton(f"{{{spec.name}}}", chips_row)
            chip.setObjectName("Chip")
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setToolTip(f"{spec.description} (ejemplo: {spec.example})")
            chip.clicked.connect(
                lambda _checked=False, name=spec.name: self._insert_variable(name))
            chips_layout.addWidget(chip)
        chips_layout.addStretch(1)
        text_layout.addWidget(chips_row)

        font_row = QHBoxLayout()
        font_row.setSpacing(Space.XS)
        self._family = QComboBox(text_page)
        for family in FontFamily:
            self._family.addItem(family.label, family)
        self._family.currentIndexChanged.connect(lambda _: self._emit_font())
        self._font_size = MeasureField(text_page, unit=Unit.PT, minimum_pt=4.0,
                                       maximum_pt=400.0)
        self._font_size.setToolTip("Tamaño de la letra en puntos")
        self._font_size.value_changed_pt.connect(lambda _: self._emit_font())
        font_row.addWidget(self._family, 2)
        font_row.addWidget(self._font_size, 1)
        text_layout.addLayout(font_row)

        style_row = QHBoxLayout()
        style_row.setSpacing(Space.XS)
        self._bold = IconButton("text", "Negrita", text_page, checkable=True,
                                button_size=28, size=14)
        self._bold.setText("B")
        self._bold.setIcon(icons.icon("text", "transparent", 1))
        self._bold.setStyleSheet("font-weight: 800; font-size: 13px;")
        self._bold.toggled.connect(lambda _: self._emit_font())
        self._italic = IconButton("text", "Cursiva", text_page, checkable=True,
                                  button_size=28, size=14)
        self._italic.setText("I")
        self._italic.setIcon(icons.icon("text", "transparent", 1))
        self._italic.setStyleSheet("font-style: italic; font-size: 13px;")
        self._italic.toggled.connect(lambda _: self._emit_font())
        self._colour = ColourButton(text_page)
        self._colour.colour_changed.connect(
            lambda colour: self._emit(self.colour_edited, colour))
        style_row.addWidget(self._bold)
        style_row.addWidget(self._italic)
        style_row.addWidget(self._colour, 1)
        text_layout.addLayout(style_row)
        self._content_stack.addWidget(text_page)

        card.add(self._content_stack)
        return card

    def _build_geometry_card(self) -> Card:
        card = Card("Posición y tamaño")

        self._position_mode = ChipGroup(
            [(PositionMode.RELATIVE, "Relativa"), (PositionMode.ANCHOR, "Ancla")],
            card)
        self._position_mode.changed.connect(self._on_position_mode_changed)
        self._position_mode.setToolTip(
            "Relativa: el sello guarda su posición como porcentaje de la página.\n"
            "Ancla: el sello se mide desde un borde en milímetros.")
        card.add(self._position_mode)

        self._position_stack = QStackedWidget(card)

        # --- posición relativa ---------------------------------------
        relative = QWidget()
        relative_layout = QVBoxLayout(relative)
        relative_layout.setContentsMargins(0, 0, 0, 0)
        relative_layout.setSpacing(Space.XS)
        self._pos_x = MeasureField(relative, minimum_pt=-3000.0, maximum_pt=6000.0)
        self._pos_y = MeasureField(relative, minimum_pt=-3000.0, maximum_pt=6000.0)
        self._pos_x.setToolTip("Distancia desde el borde izquierdo de la página")
        self._pos_y.setToolTip("Distancia desde el borde superior de la página")
        self._pos_x.value_changed_pt.connect(lambda _: self._emit_placement())
        self._pos_y.value_changed_pt.connect(lambda _: self._emit_placement())
        relative_layout.addWidget(pair(labelled("X", self._pos_x),
                                       labelled("Y", self._pos_y)))
        self._relative_hint = Hint("")
        relative_layout.addWidget(self._relative_hint)
        self._position_stack.addWidget(relative)

        # --- ancla + márgenes ----------------------------------------
        anchored = QWidget()
        anchored_layout = QHBoxLayout(anchored)
        anchored_layout.setContentsMargins(0, 0, 0, 0)
        anchored_layout.setSpacing(Space.MD)
        self._anchor_grid = AnchorGrid(anchored)
        self._anchor_grid.changed.connect(self._on_anchor_changed)
        anchored_layout.addWidget(self._anchor_grid, 0,
                                  Qt.AlignmentFlag.AlignTop)

        margins = QVBoxLayout()
        margins.setSpacing(Space.XS)
        self._margin_x = MeasureField(anchored, minimum_pt=-2000.0, maximum_pt=2000.0)
        self._margin_y = MeasureField(anchored, minimum_pt=-2000.0, maximum_pt=2000.0)
        self._margin_x.value_changed_pt.connect(lambda _: self._emit_placement())
        self._margin_y.value_changed_pt.connect(lambda _: self._emit_placement())
        self._margin_x_label = labelled("Margen X", self._margin_x)
        self._margin_y_label = labelled("Margen Y", self._margin_y)
        margins.addWidget(self._margin_x_label)
        margins.addWidget(self._margin_y_label)
        anchored_layout.addLayout(margins, 1)
        self._position_stack.addWidget(anchored)
        card.add(self._position_stack)

        # --- centrar --------------------------------------------------
        centre_row = QHBoxLayout()
        centre_row.setSpacing(Space.XS)
        centre_h = LabeledButton("", "Centrar X", card)
        centre_h.clicked.connect(
            lambda: self._request_center(horizontal=True, vertical=False))
        centre_v = LabeledButton("", "Centrar Y", card)
        centre_v.clicked.connect(
            lambda: self._request_center(horizontal=False, vertical=True))
        centre_both = IconButton("center", "Centrar en la página", card,
                                 button_size=30, size=15)
        centre_both.clicked.connect(
            lambda: self._request_center(horizontal=True, vertical=True))
        centre_row.addWidget(centre_h, 1)
        centre_row.addWidget(centre_v, 1)
        centre_row.addWidget(centre_both)
        card.add_layout(centre_row)

        # --- tamaño ---------------------------------------------------
        self._size_mode = ChipGroup(
            [(SizeMode.ABSOLUTE, "Fijo (mm)"),
             (SizeMode.RELATIVE, "Proporcional")], card)
        self._size_mode.changed.connect(self._on_size_mode_changed)
        self._size_mode.setToolTip(
            "Tamaño fijo: el sello mide lo mismo en A4 y en Letter.\n"
            "Proporcional: el sello crece con el ancho de la página.")
        card.add(self._size_mode)

        size_row = QHBoxLayout()
        size_row.setSpacing(Space.XS)
        self._width = MeasureField(card, minimum_pt=2.0, maximum_pt=4000.0)
        self._height = MeasureField(card, minimum_pt=2.0, maximum_pt=4000.0)
        self._width.value_changed_pt.connect(self._on_width_changed)
        self._height.value_changed_pt.connect(self._on_height_changed)
        self._aspect_lock = IconButton("lock", "Mantener la proporción", card,
                                       checkable=True, button_size=30, size=15)
        self._aspect_lock.setChecked(True)
        self._aspect_lock.toggled.connect(self._on_aspect_toggled)
        size_row.addWidget(labelled("Ancho", self._width), 1)
        size_row.addWidget(labelled("Alto", self._height), 1)
        wrapper = QVBoxLayout()
        wrapper.addWidget(FieldLabel(" "))
        wrapper.addWidget(self._aspect_lock)
        size_row.addLayout(wrapper)
        card.add_layout(size_row)

        self._size_hint = Hint("")
        card.add(self._size_hint)

        # --- giro y opacidad -----------------------------------------
        self._rotation = SliderField("Giro", 0, 359, 0, card, suffix="°",
                                     tooltip="Giro del sello en sentido horario")
        self._rotation.changed.connect(self._on_rotation_preview)
        self._rotation.slider.sliderReleased.connect(self._emit_placement)
        card.add(self._rotation)

        quick_row = QHBoxLayout()
        quick_row.setSpacing(Space.XS)
        for angle in (0, 90, 180, 270):
            button = QPushButton(f"{angle}°", card)
            button.setObjectName("Chip")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.clicked.connect(
                lambda _checked=False, value=angle: self._set_rotation(value))
            quick_row.addWidget(button)
        quick_row.addStretch(1)
        card.add_layout(quick_row)

        self._opacity = SliderField("Opacidad", 5, 100, 100, card, suffix=" %",
                                    tooltip="Transparencia del sello")
        self._opacity.changed.connect(self._on_opacity_preview)
        self._opacity.slider.sliderReleased.connect(self._emit_placement)
        card.add(self._opacity)

        card.set_collapsible(True)
        return card

    # ==================================================================
    # Estado
    # ==================================================================
    def set_unit(self, unit: Unit) -> None:
        self._unit = unit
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
        self._content_card.setVisible(has)
        self._geometry_card.setVisible(has)
        self._placeholder.setVisible(not has)
        if has:
            self.refresh()

    def set_image_preview(self, pixmap: QPixmap | None, name: str,
                          detail: str = "") -> None:
        """Miniatura y datos de la imagen del elemento activo."""
        if pixmap is not None and not pixmap.isNull():
            self._thumb.setPixmap(pixmap.scaled(
                self._thumb.size() * (self.devicePixelRatioF() or 1.0),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
        else:
            ratio = self.devicePixelRatioF() or 1.0
            self._thumb.setPixmap(icons.pixmap(
                "image", theme.active_palette().text_faint, 22, ratio))
        self._image_name.setText(name or "Sin imagen")
        self._image_size.setText(detail)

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
            self._content_stack.setCurrentIndex(1 if is_text else 0)
            self._content_card.set_title("Texto" if is_text else "Imagen")

            if isinstance(element, TextElement):
                if self._text_edit.toPlainText() != element.text:
                    self._text_edit.setPlainText(element.text)
                index = self._family.findData(element.family)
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
            self._position_stack.setCurrentIndex(1 if anchored else 0)

            rect = PlacementEngine.resolve(placement, self._geometry, self._aspect)
            self._pos_x.set_value_pt(rect.x)
            self._pos_y.set_value_pt(rect.y)
            self._relative_hint.setText(
                f"Centro al {placement.rel_x * 100:.1f} % del ancho y al "
                f"{placement.rel_y * 100:.1f} % del alto")

            self._anchor_grid.set_anchor(placement.anchor)
            self._margin_x.set_value_pt(placement.margin_x)
            self._margin_y.set_value_pt(placement.margin_y)
            self._relabel_margins(placement.anchor)

            # --- tamaño -----------------------------------------------
            self._size_mode.set_value(placement.size_mode)
            self._width.set_value_pt(rect.width)
            self._height.set_value_pt(rect.height)
            self._aspect_lock.setChecked(placement.keep_aspect)
            self._aspect_lock.set_icon_name("lock" if placement.keep_aspect
                                            else "unlock")
            self._height.setEnabled(not placement.keep_aspect or self._aspect is None)
            if placement.size_mode is SizeMode.RELATIVE:
                self._size_hint.setText(
                    f"{placement.rel_width * 100:.1f} % del ancho de la página")
            elif is_text:
                self._size_hint.setText(
                    "El tamaño del texto lo fija la letra; al arrastrar una "
                    "esquina cambia el tamaño de letra.")
            else:
                self._size_hint.setText("")

            self._rotation.set_value(int(round(placement.rotation)))
            self._opacity.set_value(int(round(placement.opacity * 100)))
        finally:
            self._loading = False

    def _relabel_margins(self, anchor: Anchor) -> None:
        """Las etiquetas cambian con el ancla: "margen derecho" cuando procede."""
        for holder, text in ((self._margin_x_label, anchor.margin_x_label),
                             (self._margin_y_label, anchor.margin_y_label)):
            label = holder.findChild(FieldLabel)
            if label is not None:
                label.setText(text)

    def _update_variables_hint(self, text: str) -> None:
        from ...core.variables import unknown_variables
        unknown = unknown_variables(text)
        if unknown:
            names = ", ".join(f"{{{name}}}" for name in unknown)
            self._variables_hint.setText(
                f"Estas variables no existen y se escribirán tal cual: {names}")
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
            placement.anchor = self._anchor_grid.anchor()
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

    def _emit_preview(self) -> None:
        if self._loading:
            return
        placement = self._build_placement()
        if placement is not None:
            self._emit(self.placement_preview, placement)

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

    def _on_rotation_preview(self, value: int) -> None:
        if not self._loading:
            self._emit_preview()

    def _on_opacity_preview(self, value: int) -> None:
        if not self._loading:
            self._emit_preview()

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
        family = self._family.currentData() or FontFamily.SANS
        self._emit(self.font_edited, family, self._font_size.value_pt(),
                   self._bold.isChecked(), self._italic.isChecked())
