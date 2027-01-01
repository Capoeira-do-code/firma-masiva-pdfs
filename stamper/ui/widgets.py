"""Componentes reutilizables de interfaz.

Son las piezas de las que están hechos todos los paneles. Tenerlas en un solo
sitio evita que cada panel invente su propio espaciado, su propio alto de campo
o su propia forma de mostrar un aviso, que es lo que hace que una aplicación
parezca hecha a trozos.
"""

from __future__ import annotations

from typing import Sequence

from PySide6.QtCore import (QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt,
                            QTimer, Signal)
from PySide6.QtGui import QColor, QLinearGradient, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (QAbstractSpinBox, QButtonGroup, QDoubleSpinBox, QFrame, QGraphicsOpacityEffect,
                               QGridLayout, QHBoxLayout, QLabel, QListWidget,
                               QPushButton, QSizePolicy, QSlider, QVBoxLayout,
                               QWidget)

from .i18n import tr
from ..core.units import Unit
from . import icons, theme
from .theme import Space


# ---------------------------------------------------------------------------
# Contenedores y texto
# ---------------------------------------------------------------------------
class _CardHeader(QWidget):
    clicked = Signal()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class Card(QFrame):
    """Tarjeta con título opcional y acciones a la derecha del título."""

    expanded = Signal()

    def __init__(self, title: str = "", parent: QWidget | None = None,
                 *, spacing: int = Space.SM, padding: int = Space.MD) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(padding, padding, padding, padding)
        outer.setSpacing(spacing)

        self.header: QHBoxLayout | None = None
        self._header_widget: _CardHeader | None = None
        self.title_label: QLabel | None = None
        self._collapse_button: IconButton | None = None
        self._collapsed = False
        if title:
            self._header_widget = _CardHeader(self)
            self.header = QHBoxLayout(self._header_widget)
            self.header.setContentsMargins(0, 0, 0, 0)
            self.header.setSpacing(Space.SM)
            self.title_label = SectionTitle(title)
            self.header.addWidget(self.title_label)
            self.header.addStretch(1)
            outer.addWidget(self._header_widget)

        self._body_widget = QWidget(self)
        self.body = QVBoxLayout(self._body_widget)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(spacing)
        outer.addWidget(self._body_widget)

    def add_header_widget(self, widget: QWidget) -> None:
        """Añade un control a la derecha del título (por ejemplo, un botón +)."""
        if self.header is None:
            self.body.addWidget(widget)
        else:
            self.header.addWidget(widget)

    def add(self, widget: QWidget) -> QWidget:
        self.body.addWidget(widget)
        return widget

    def add_layout(self, layout) -> None:
        self.body.addLayout(layout)

    def set_title(self, text: str) -> None:
        if self.title_label is not None:
            self.title_label.setText(text)

    def set_collapsible(self, collapsed: bool = False) -> None:
        """Convierte la tarjeta en un bloque desplegable.

        La cabecera permanece visible y el botón indica de forma inequívoca si
        los ajustes están abiertos. Se puede llamar después de construir todo el
        contenido de la tarjeta.
        """
        if self._collapse_button is None:
            self._collapse_button = IconButton(
                "chevron-down", tr("Comprimir esta sección"), self,
                button_size=24, size=13)
            self._collapse_button.clicked.connect(
                lambda: self.set_collapsed(not self._collapsed))
            self.add_header_widget(self._collapse_button)
            if self._header_widget is not None:
                self._header_widget.setCursor(Qt.CursorShape.PointingHandCursor)
                self._header_widget.setToolTip(
                    tr("Haz clic para desplegar o comprimir esta sección"))
                self._header_widget.clicked.connect(
                    lambda: self.set_collapsed(not self._collapsed))
            if self.title_label is not None:
                self.title_label.setAttribute(
                    Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.set_collapsed(collapsed)

    def set_collapsed(self, collapsed: bool) -> None:
        opening = self._collapsed and not collapsed
        self._collapsed = bool(collapsed)
        self._body_widget.setVisible(not self._collapsed)
        if self._collapse_button is not None:
            side = "chevron-left" if self.isRightToLeft() else "chevron-right"
            self._collapse_button.set_icon_name(side if self._collapsed else "chevron-down")
            self._collapse_button.setToolTip(
                tr("Desplegar esta sección") if self._collapsed
                else tr("Comprimir esta sección"))
        if opening:
            self.expanded.emit()

    def is_collapsed(self) -> bool:
        return self._collapsed


class RowListWidget(QListWidget):
    """Lista con filas personalizadas que se ajustan al ancho disponible."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        # La propia fila ya reserva el espacio interior en su layout.
        self.setProperty("rows", True)
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)

    def updateGeometries(self) -> None:  # noqa: N802
        super().updateGeometries()
        # setItemWidget puede conservar el ancho previo al ajuste de la barra.
        self.updateEditorGeometries()


class FileNameLabel(QLabel):
    """Una ruta larga no debe ensanchar el inspector ni tapar la extensión."""

    def __init__(self) -> None:
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setStyleSheet("font-size: 13px; font-weight: 600;")

    def set_name(self, name: str) -> None:
        self.setToolTip(name)
        self.setAccessibleName(name)
        self._elide()

    def _elide(self) -> None:
        name = " ".join(self.accessibleName().splitlines())
        self.setText(self.fontMetrics().elidedText(
            name, Qt.TextElideMode.ElideMiddle, self.contentsRect().width()))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._elide()


class PageNumber(QLabel):
    """Conservar la página y el total incluso en un visor estrecho."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__("–", parent)
        self._number = ""
        self._full = "–"
        self.setObjectName("Hint")
        self.setMinimumWidth(60)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

    def set_page(self, page: int, total: int) -> None:
        self._full = tr("Página {0} de {1}", page, total) if total else "–"
        self._number = f"{page} / {total}" if total else "–"
        self.setToolTip(self._full)
        self.setAccessibleName(self._full)
        self.setText(self._full)

    def paintEvent(self, event) -> None:
        if self.fontMetrics().horizontalAdvance(self._full) <= self.width():
            super().paintEvent(event)
        else:
            with QPainter(self) as painter:
                text = self._number.replace(" ", "")
                width = self.fontMetrics().horizontalAdvance(text)
                if width > self.width():
                    font = self.font()
                    font.setPixelSize(max(9, int(12 * self.width() / width)))
                    painter.setFont(font)
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, text)


class SectionTitle(QLabel):
    """Rótulo de sección en la caja original de la traducción."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("SectionTitle")


class Hint(QLabel):
    """Texto de ayuda pequeño, que se ajusta al ancho disponible."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("Hint")
        self.setWordWrap(True)


class IconTile(QWidget):
    """Identidad de cada herramienta en la portada y en su cabecera."""

    def __init__(self, symbol: str, size: int = 44) -> None:
        super().__init__()
        self._symbol = symbol
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = theme.active_palette()
        top, bottom = theme.tool_colours(self._symbol)
        edge = self.width()
        radius = edge * .3
        gradient = QLinearGradient(0, 0, edge * .45, edge)
        gradient.setColorAt(0, QColor(top))
        gradient.setColorAt(1, QColor(bottom))
        box = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(0, 0, 0, 20), 1))
            painter.setBrush(gradient)
            painter.drawRoundedRect(box, radius, radius)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(255, 255, 255, 48), 1))
            painter.drawRoundedRect(box.adjusted(1, 1, -1, -1), radius - 1, radius - 1)
            size = round(edge * .57)
            icon = icons.pixmap(self._symbol, p.accent_text, size, self.devicePixelRatioF(), 1.8)
            inset = (edge - size) // 2
            painter.drawPixmap(inset, inset, icon)


class DialogHeader(QWidget):
    """Cabecera común de las herramientas auxiliares."""

    def __init__(self, symbol: str, title: str, subtitle: str = "") -> None:
        super().__init__()
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(Space.MD)
        self.row.addWidget(IconTile(symbol))
        labels = QVBoxLayout()
        labels.setSpacing(Space.XS)
        self.title = QLabel(title)
        self.title.setObjectName("HeroTitle")
        self.title.setWordWrap(True)
        labels.addWidget(self.title)
        if subtitle:
            labels.addWidget(Hint(subtitle))
        self.row.addLayout(labels, 1)


class FieldLabel(QLabel):
    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("FieldLabel")


class Separator(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Separator")
        self.setFixedHeight(1)


class Badge(QLabel):
    """Etiqueta de estado con color según el tipo."""

    KINDS = ("neutral", "success", "warning", "danger", "accent")

    def __init__(self, text: str = "", kind: str = "neutral",
                 parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._kind = kind
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.refresh()

    def set_state(self, text: str, kind: str = "neutral") -> None:
        self.setText(text)
        self._kind = kind if kind in self.KINDS else "neutral"
        self.refresh()

    def refresh(self) -> None:
        p = theme.active_palette()
        colours = {
            "neutral": (p.text_muted, p.surface_alt),
            "success": (p.success, theme.with_alpha(p.success, 0.14).name(
                QColor.NameFormat.HexArgb)),
            "warning": (p.warning, theme.with_alpha(p.warning, 0.16).name(
                QColor.NameFormat.HexArgb)),
            "danger": (p.danger, theme.with_alpha(p.danger, 0.16).name(
                QColor.NameFormat.HexArgb)),
            "accent": (p.handle, p.accent_soft),
        }
        fore, back = colours[self._kind]
        self.setStyleSheet(
            f"color: {fore}; background: {back}; border-radius: 7px;"
            " padding: 3px 8px; font-size: 11px; font-weight: 600;")


# ---------------------------------------------------------------------------
# Botones
# ---------------------------------------------------------------------------
class IconButton(QPushButton):
    """Botón de solo icono, con tooltip obligatorio.

    El tooltip no es opcional a propósito: un botón sin etiqueta necesita decir
    lo que hace, y así no se cuela ninguno sin explicación.
    """

    def __init__(self, name: str, tooltip: str, parent: QWidget | None = None,
                 *, size: int = 18, checkable: bool = False,
                 button_size: int = 30) -> None:
        super().__init__(parent)
        self.setObjectName("IconButton")
        self._icon_name = name
        self._icon_size = size
        self.setToolTip(tooltip)
        self.setAccessibleName(tooltip)
        self.setCheckable(checkable)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(button_size, button_size)
        self.setIconSize(QSize(size, size))
        self.refresh_icon()

    def set_icon_name(self, name: str) -> None:
        self._icon_name = name
        self.refresh_icon()

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        ratio = self.devicePixelRatioF() or 1.0
        colour = p.handle if (self.isCheckable() and self.isChecked()) else p.text_muted
        self.setIcon(icons.icon(self._icon_name, colour, self._icon_size, ratio))

    def setChecked(self, checked: bool) -> None:      # noqa: N802 (API de Qt)
        super().setChecked(checked)
        self.refresh_icon()

    def nextCheckState(self) -> None:                 # noqa: N802 (API de Qt)
        super().nextCheckState()
        self.refresh_icon()


class LabeledButton(QPushButton):
    """Botón con icono y texto, para las acciones de los paneles."""

    def __init__(self, name: str, text: str, parent: QWidget | None = None,
                 *, primary: bool = False, danger: bool = False,
                 icon_size: int = 15) -> None:
        super().__init__(text, parent)
        self._icon_name = name
        self._icon_size = icon_size
        self._primary = primary
        self._danger = danger
        self.setObjectName("Primary" if primary else ("Danger" if danger else ""))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(icon_size + 5, icon_size))
        self.refresh_icon()

    def set_icon_name(self, name: str) -> None:
        self._icon_name = name
        self.refresh_icon()

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        colour = p.accent_text if self._primary else (p.danger if self._danger else p.text_muted)
        ratio = self.devicePixelRatioF() or 1.0
        if self._icon_name:
            self.setIcon(icons.icon(self._icon_name, colour, self._icon_size, ratio,
                                    spacing=5, rtl=self.isRightToLeft(),
                                    disabled_colour=p.text_faint))


class ChipGroup(QWidget):
    """Control segmentado de "chips". Alternativa compacta a un grupo de radios."""

    changed = Signal(object)          # emite el valor asociado al chip elegido

    def __init__(self, options: Sequence[tuple[object, str]],
                 parent: QWidget | None = None, *, spacing: int = Space.XS,
                 wrap_at: int = 0) -> None:
        super().__init__(parent)
        self._values: list[object] = []
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        if wrap_at > 0:
            layout = QGridLayout(self)
            layout.setHorizontalSpacing(spacing)
            layout.setVerticalSpacing(spacing)
        else:
            layout = QHBoxLayout(self)
            layout.setSpacing(spacing)
        layout.setContentsMargins(0, 0, 0, 0)

        for position, (value, label) in enumerate(options):
            button = QPushButton(label, self)
            button.setObjectName("Chip")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self._group.addButton(button, position)
            self._values.append(value)
            if wrap_at > 0:
                layout.addWidget(button, position // wrap_at, position % wrap_at)
            else:
                layout.addWidget(button)
        if wrap_at <= 0:
            layout.addStretch(1)

        self._group.idClicked.connect(self._on_clicked)

    def _on_clicked(self, index: int) -> None:
        if 0 <= index < len(self._values):
            self.changed.emit(self._values[index])

    def value(self) -> object | None:
        index = self._group.checkedId()
        return self._values[index] if 0 <= index < len(self._values) else None

    def set_value(self, value: object) -> None:
        """Selecciona un chip sin emitir la señal (para cargar estado)."""
        for index, candidate in enumerate(self._values):
            if candidate == value:
                button = self._group.button(index)
                if button is not None:
                    was_blocked = button.blockSignals(True)
                    button.setChecked(True)
                    button.blockSignals(was_blocked)
                return


# ---------------------------------------------------------------------------
# Campos numéricos con unidades reales
# ---------------------------------------------------------------------------
class MeasureField(QDoubleSpinBox):
    """Campo de medida: el usuario escribe milímetros, el modelo guarda puntos.

    Es el único punto donde se convierten unidades en la interfaz, así que no
    hay forma de que un panel guarde milímetros por error en un modelo que
    espera puntos.
    """

    value_changed_pt = Signal(float)

    def __init__(self, parent: QWidget | None = None, *, unit: Unit = Unit.MM,
                 minimum_pt: float = 0.0, maximum_pt: float = 5000.0) -> None:
        super().__init__(parent)
        self._unit = unit
        self._emitting = False
        self.setKeyboardTracking(False)
        self.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.UpDownArrows)
        self.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._min_pt = minimum_pt
        self._max_pt = maximum_pt
        self.apply_unit(unit)
        self.valueChanged.connect(self._on_value_changed)

    def apply_unit(self, unit: Unit) -> None:
        """Cambia la unidad mostrada conservando la medida real."""
        current_pt = self.value_pt() if self._unit else self._min_pt
        self._unit = unit
        blocked = self.blockSignals(True)
        self.setDecimals(unit.decimals)
        self.setSingleStep(unit.step)
        self.setSuffix(f" {unit.label}")
        self.setRange(unit.from_pt(self._min_pt), unit.from_pt(self._max_pt))
        self.setValue(unit.from_pt(current_pt))
        self.blockSignals(blocked)

    def value_pt(self) -> float:
        return self._unit.to_pt(self.value())

    def set_value_pt(self, points: float) -> None:
        """Fija el valor sin emitir señal: se usa al refrescar desde el modelo."""
        blocked = self.blockSignals(True)
        self.setValue(self._unit.from_pt(float(points)))
        self.blockSignals(blocked)

    def _on_value_changed(self, _value: float) -> None:
        if not self._emitting:
            self._emitting = True
            self.value_changed_pt.emit(self.value_pt())
            self._emitting = False


class SliderField(QWidget):
    """Etiqueta + deslizador + valor, todo en una fila compacta."""

    changed = Signal(int)

    def __init__(self, label: str, minimum: int, maximum: int, value: int,
                 parent: QWidget | None = None, *, suffix: str = "",
                 tooltip: str = "") -> None:
        super().__init__(parent)
        self._suffix = suffix
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        self._label = FieldLabel(label)
        self._value_label = QLabel()
        self._value_label.setObjectName("FieldLabel")
        self._value_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        top.addWidget(self._label)
        top.addStretch(1)
        top.addWidget(self._value_label)
        layout.addLayout(top)

        self.slider = QSlider(Qt.Orientation.Horizontal, self)
        self.slider.setRange(minimum, maximum)
        self.slider.setValue(value)
        if tooltip:
            self.slider.setToolTip(tooltip)
            self.setToolTip(tooltip)
        layout.addWidget(self.slider)

        self.slider.valueChanged.connect(self._on_changed)
        self._update_label(value)

    def _on_changed(self, value: int) -> None:
        self._update_label(value)
        self.changed.emit(value)

    def _update_label(self, value: int) -> None:
        self._value_label.setText(f"{value}{self._suffix}")

    def value(self) -> int:
        return self.slider.value()

    def set_value(self, value: int) -> None:
        blocked = self.slider.blockSignals(True)
        self.slider.setValue(int(value))
        self.slider.blockSignals(blocked)
        self._update_label(int(value))


# ---------------------------------------------------------------------------
# Estados vacíos y avisos
# ---------------------------------------------------------------------------
class DropZone(QWidget):
    """Zona de arrastre con estado vacío explicativo.

    Aparece cuando todavía no hay documentos o no hay sello, y es clicable:
    arrastrar y hacer clic llevan al mismo sitio, que es lo que la gente intenta.
    """

    clicked = Signal()
    files_dropped = Signal(list)

    def __init__(self, icon_name: str, title: str, subtitle: str = "",
                 parent: QWidget | None = None, *, accepts=None,
                 compact: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("DropZone")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._compact = compact
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setProperty("active", False)
        self._accepts = tuple(accepts or (".pdf",))
        self._icon_name = icon_name

        layout = QVBoxLayout(self)
        layout.setContentsMargins(Space.LG, Space.XL if not compact else Space.MD,
                                  Space.LG, Space.XL if not compact else Space.MD)
        layout.setSpacing(Space.SM)
        layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self._icon_label = QLabel()
        self._icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._icon_label)

        self._title = QLabel(title)
        self._title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title.setWordWrap(True)
        self._title.setObjectName("Title" if compact else "HeroTitle")
        self._title.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self._title)

        self._subtitle = Hint(subtitle)
        self._subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._subtitle.setVisible(bool(subtitle))
        layout.addWidget(self._subtitle)

        self.refresh_icon()

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        ratio = self.devicePixelRatioF() or 1.0
        if self._compact:
            pixmap = icons.pixmap(self._icon_name, p.handle, 22, ratio, 1.7)
        else:
            pixmap = icons.pixmap(self._icon_name, p.handle, 48, ratio, 1.25)
        self._icon_label.setPixmap(pixmap)

    def set_texts(self, title: str, subtitle: str = "") -> None:
        self._title.setText(title)
        self._subtitle.setText(subtitle)
        self._subtitle.setVisible(bool(subtitle))

    def _set_active(self, active: bool) -> None:
        self.setProperty("active", active)
        self.style().unpolish(self)
        self.style().polish(self)

    # --- interacción ----------------------------------------------------
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:      # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()

    def _urls(self, event) -> list[str]:
        data = event.mimeData()
        if not data.hasUrls():
            return []
        result = []
        for url in data.urls():
            path = url.toLocalFile()
            if not path:
                continue
            lowered = path.lower()
            if lowered.endswith(self._accepts) or "/" not in lowered[-1:]:
                result.append(path)
        return result

    def dragEnterEvent(self, event) -> None:                      # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._set_active(True)

    def dragLeaveEvent(self, event) -> None:                      # noqa: N802
        self._set_active(False)

    def dropEvent(self, event) -> None:                           # noqa: N802
        self._set_active(False)
        paths = [url.toLocalFile() for url in event.mimeData().urls()
                 if url.toLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.files_dropped.emit(paths)


class Toast(QFrame):
    """Aviso breve que aparece abajo y se va solo.

    Se usa para confirmaciones ("Plantilla guardada") en lugar de un diálogo
    modal: informa sin obligar a hacer clic en Aceptar.
    """

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(Space.MD, Space.SM, Space.MD, Space.SM)
        layout.setSpacing(Space.SM)

        self._icon = QLabel()
        layout.addWidget(self._icon)
        self._label = QLabel()
        self._label.setStyleSheet("font-size: 12px; font-weight: 500;")
        layout.addWidget(self._label)

        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)
        self._fade = QPropertyAnimation(self._effect, b"opacity", self)
        self._fade.setDuration(160)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._hide)
        self._hide_connected = False
        self.hide()

    def show_message(self, text: str, *, kind: str = "info",
                     duration: int = 2600) -> None:
        p = theme.active_palette()
        colour = {"info": p.text_muted, "success": p.success,
                  "warning": p.warning, "danger": p.danger}.get(kind, p.text_muted)
        name = {"info": "info", "success": "check", "warning": "alert",
                "danger": "alert"}.get(kind, "info")
        ratio = self.devicePixelRatioF() or 1.0
        self._icon.setPixmap(icons.pixmap(name, colour, 16, ratio))
        self._label.setText(text)
        # Se fuerza el recálculo del diseño antes de medir: con un aviso ya
        # visible, adjustSize() se queda con el ancho del mensaje anterior y el
        # texto nuevo aparece cortado.
        layout = self.layout()
        if layout is not None:
            layout.invalidate()
            layout.activate()
        self.resize(self.sizeHint())
        self._reposition()
        self.show()
        self.raise_()
        self._fade.stop()
        self._fade.setStartValue(self._effect.opacity())
        self._fade.setEndValue(1.0)
        self._fade.start()
        self._timer.start(max(duration, 800))

    def _hide(self) -> None:
        self._fade.stop()
        self._fade.setStartValue(self._effect.opacity())
        self._fade.setEndValue(0.0)
        # Se conecta una sola vez y se comprueba con una bandera: desconectar a
        # ciegas una señal sin receptores hace que Qt emita un aviso.
        if not self._hide_connected:
            self._fade.finished.connect(self.hide)
            self._hide_connected = True
        self._fade.start()

    def _reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        x = (parent.width() - self.width()) // 2
        # Se deja hueco para la barra inferior: un aviso encima de los botones
        # de acción tapa justamente lo que el usuario quiere pulsar.
        y = parent.height() - self.height() - 88
        self.move(max(x, Space.MD), max(y, Space.MD))


# ---------------------------------------------------------------------------
# Ayudas de composición
# ---------------------------------------------------------------------------
def row(*widgets: QWidget, spacing: int = Space.SM,
        stretch_last: bool = False) -> QHBoxLayout:
    """Fila horizontal con varios widgets."""
    layout = QHBoxLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    for index, widget in enumerate(widgets):
        layout.addWidget(widget, 1 if (stretch_last and index == len(widgets) - 1) else 0)
    return layout


def labelled(label: str, widget: QWidget, *, stretch: bool = True) -> QWidget:
    """Campo con su etiqueta encima. El patron más usado en el inspector."""
    container = QWidget()
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(3)
    layout.addWidget(FieldLabel(label))
    layout.addWidget(widget)
    if stretch:
        widget.setSizePolicy(QSizePolicy.Policy.Expanding,
                             widget.sizePolicy().verticalPolicy())
    return container


def pair(first: QWidget, second: QWidget, *, spacing: int = Space.SM) -> QWidget:
    """Dos campos del mismo ancho, uno al lado del otro."""
    container = QWidget()
    layout = QHBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    layout.addWidget(first, 1)
    layout.addWidget(second, 1)
    return container


def refresh_icons(root: QWidget) -> None:
    """Vuelve a generar los iconos de todos los hijos tras cambiar de tema."""
    icons.clear_cache()
    for widget in root.findChildren(QWidget):
        refresher = getattr(widget, "refresh_icon", None)
        if callable(refresher):
            try:
                refresher()
            except TypeError:
                pass
        refresh_state = getattr(widget, "refresh", None)
        if isinstance(widget, Badge) and callable(refresh_state):
            refresh_state()
