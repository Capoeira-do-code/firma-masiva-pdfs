"""Controles de la mesa de edición y el área de exportación."""

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QFrame, QMenu, QPushButton, QScrollArea, QSizePolicy,
                               QWidget)

from . import icons, theme
from .i18n import tr
from .widgets import IconButton, LabeledButton


class ExportArea(QScrollArea):
    """Mantiene el destino junto a la acción principal incluso al editar capas."""

    def __init__(self, panel: QWidget):
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setWidget(panel)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.widget().sizeHint()

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(1, min(44, self.sizeHint().height()))

    def eventFilter(self, source, event) -> bool:  # noqa: N802
        if source is self.widget() and event.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()
        return super().eventFilter(source, event)


class ZoomMenu(QPushButton):
    """Permite volver a un porcentaje exacto además del zoom incremental."""

    zoom_requested = Signal(float)
    fit_requested = Signal(str)

    def __init__(self, parent: QWidget):
        super().__init__("100 %", parent)
        self.setObjectName("ZoomMenu")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(60, 30)
        choices = QMenu(self)
        self.setMenu(choices)
        for percentage in (25, 50, 75, 100, 125, 150, 200, 400):
            action = choices.addAction(f"{percentage} %")
            action.triggered.connect(lambda _, n=percentage: self.zoom_requested.emit(n / 100))
        choices.addSeparator()
        for mode, title in (("page", tr("Ajustar la página")),
                            ("width", tr("Ajustar al ancho"))):
            action = choices.addAction(title)
            action.triggered.connect(lambda _, m=mode: self.fit_requested.emit(m))


class PreviewButton(LabeledButton):
    """Conservar el acceso a la comparación al estrechar el visor."""

    def __init__(self):
        super().__init__("compare", tr("Vista previa"), icon_size=17)
        self.setObjectName("Preview")
        self.setCheckable(True)
        self.setFixedHeight(30)
        self.setAccessibleName(self.text())
        self.toggled.connect(self.refresh_icon)

    def set_compact(self, compact: bool) -> None:
        text = "" if compact else self.accessibleName()
        if text != self.text():
            self.setText(text)
            self.refresh_icon()

    def refresh_icon(self) -> None:
        p = theme.active_palette()
        spacing = 5 if self.text() else 0
        self.setIconSize(QSize(17 + spacing, 17))
        self.setIcon(icons.icon("compare", p.handle if self.isChecked() else p.text_muted,
                                17, self.devicePixelRatioF(), spacing=spacing,
                                rtl=self.isRightToLeft()))


class ViewerBar(QFrame):
    """La barra se adapta tanto al divisor como al tamaño de la ventana."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("CanvasToolbar")
        self.setFixedHeight(48)
        self.setMinimumWidth(366)
        self.preview = PreviewButton()
        self.fit_width = IconButton("fit-width", tr("Ajustar al ancho"), self)

    def resizeEvent(self, event) -> None:  # noqa: N802
        room = self.width() - 416
        width = self.preview.fontMetrics().horizontalAdvance(self.preview.accessibleName())
        self.preview.set_compact(room < width)
        # En el visor más estrecho, el ajuste de ancho sigue en el menú de zoom.
        self.fit_width.setVisible(self.width() >= 410)
        super().resizeEvent(event)


class StepIndicator(QWidget):
    """Tres segmentos muestran el avance incluso cuando aún falta elegir destino."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(33, 33)
        self._step = 1
        self._ready = False

    def set_step(self, step: int, ready: bool) -> None:
        self._step, self._ready = step, ready
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = theme.active_palette()
        ink = p.success if self._ready else p.handle
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            for i in range(3):
                pen = QPen(QColor(ink if i < self._step else p.border), 2.5)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(pen)
                painter.drawArc(QRectF(2, 2, 29, 29), (83 - 120 * i) * 16, -106 * 16)
            symbol = "check" if self._ready else ("file-plus", "pencil", "folder")[self._step - 1]
            painter.drawPixmap(9, 9, icons.pixmap(symbol, ink, 15, self.devicePixelRatioF(), 2.1))
