"""Diálogos de la aplicación.

Se usan con cuentagotas: casi todo el trabajo se hace en la ventana principal. Un
diálogo aparece solo cuando hay que concentrarse en una tarea puntual (ajustar el
fondo de una firma, revisar los errores de un lote, cambiar preferencias).
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QDialog, QDialogButtonBox,
                               QHBoxLayout, QLabel,
                               QPushButton,
                               QVBoxLayout, QWidget)

from ..core.errors import ImageLoadError
from ..core.images import load_image, remove_white_background
from ..core.models import WhiteRemoval
from . import theme
from .activity_dialog import ErrorsDialog as ErrorsDialog, LogDialog as LogDialog
from .history_dialog import HistoryDialog as HistoryDialog
from .i18n import tr
from .settings_dialog import SettingsDialog as SettingsDialog
from .template_dialog import TemplateManagerDialog as TemplateManagerDialog
from .theme import Radius, Space
from .widgets import FieldLabel, Hint, SliderField


def checkerboard(size: QSize, cell: int = 8) -> QPixmap:
    """Fondo de cuadros para que se vea donde la imagen es transparente."""
    p = theme.active_palette()
    pixmap = QPixmap(size)
    light = QColor(p.surface_alt)
    dark = QColor(p.border)
    pixmap.fill(light)
    painter = QPainter(pixmap)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(dark)
    for y in range(0, size.height(), cell):
        for x in range(0, size.width(), cell):
            if (x // cell + y // cell) % 2:
                painter.drawRect(x, y, cell, cell)
    painter.end()
    return pixmap


class _ImagePreview(QLabel):
    """Muestra una imagen sobre el fondo de cuadros."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(212, 132)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setToolTip(title)
        p = theme.active_palette()
        self.setStyleSheet(f"border: 1px solid {p.border};"
                           f"border-radius: {Radius.SM}px;")
        self._empty()

    def _empty(self) -> None:
        self.setPixmap(checkerboard(self.size()))

    def show_image(self, image: QImage) -> None:
        background = checkerboard(self.size())
        scaled = image.scaled(self.size() * 0.92,
                              Qt.AspectRatioMode.KeepAspectRatio,
                              Qt.TransformationMode.SmoothTransformation)
        painter = QPainter(background)
        x = (background.width() - scaled.width()) // 2
        y = (background.height() - scaled.height()) // 2
        painter.drawImage(x, y, scaled)
        painter.end()
        self.setPixmap(background)


class WhiteRemovalDialog(QDialog):
    """Ajuste no destructivo del fondo blanco de un sello.

    Se ve el antes y el después a la vez, porque el valor correcto de tolerancia
    depende del escaneo y no hay forma de acertarlo sin mirar.
    """

    def __init__(self, image_path: Path, settings: WhiteRemoval,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("Eliminar el fondo blanco"))
        self.setModal(True)
        self._path = Path(image_path)
        self._settings = settings.copy()
        self._source: QImage | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(Space.LG, Space.LG, Space.LG, Space.LG)
        layout.setSpacing(Space.MD)

        layout.addWidget(Hint(
            tr("El archivo original no se modifica: el ajuste se aplica al estampar y se puede desactivar en cualquier momento.")))

        previews = QHBoxLayout()
        previews.setSpacing(Space.MD)
        before_column = QVBoxLayout()
        before_column.setSpacing(4)
        before_column.addWidget(FieldLabel("Original"))
        self._before = _ImagePreview("Original", self)
        before_column.addWidget(self._before)
        after_column = QVBoxLayout()
        after_column.setSpacing(4)
        after_column.addWidget(FieldLabel(tr("Resultado")))
        self._after = _ImagePreview(tr("Resultado"), self)
        after_column.addWidget(self._after)
        previews.addLayout(before_column)
        previews.addLayout(after_column)
        previews.addStretch(1)
        layout.addLayout(previews)

        self._enabled_toggle = QPushButton(tr("Eliminar el fondo blanco"), self)
        self._enabled_toggle.setCheckable(True)
        self._enabled_toggle.setChecked(self._settings.enabled)
        self._enabled_toggle.setObjectName("Chip")
        self._enabled_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self._enabled_toggle.toggled.connect(self._on_toggled)
        layout.addWidget(self._enabled_toggle)

        self._tolerance = SliderField(
            tr("Tolerancia"), 0, 120, self._settings.tolerance, self,
            tooltip=tr("Cuánto se aleja del blanco puro un píxel que aún se considera fondo"))
        self._tolerance.changed.connect(lambda _: self._refresh_after())
        layout.addWidget(self._tolerance)

        self._softness = SliderField(
            tr("Suavizado del borde"), 0, 60, self._settings.softness, self,
            tooltip=tr("Una transición suave evita el borde recortado y dentado"))
        self._softness.changed.connect(lambda _: self._refresh_after())
        layout.addWidget(self._softness)

        self._warning = Hint("")
        self._warning.setObjectName("Warning")
        self._warning.setVisible(False)
        layout.addWidget(self._warning)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr("Aplicar"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Cancelar"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._load()
        self._on_toggled(self._settings.enabled)

    # ------------------------------------------------------------------
    def _load(self) -> None:
        try:
            image = load_image(self._path)
        except ImageLoadError as exc:
            self._warning.setText(exc.user_message)
            self._warning.setVisible(True)
            return
        # Para la previsualización basta una versión pequeña, y así el
        # deslizador responde al instante incluso con un escaneo grande.
        preview = image.copy()
        preview.thumbnail((420, 300))
        self._preview_source = preview
        self._source = self._to_qimage(preview)
        if self._source is not None:
            self._before.show_image(self._source)
        self._refresh_after()

    @staticmethod
    def _to_qimage(pil_image) -> QImage | None:
        data = pil_image.convert("RGBA").tobytes("raw", "RGBA")
        image = QImage(data, pil_image.width, pil_image.height,
                       pil_image.width * 4, QImage.Format.Format_RGBA8888)
        return image.copy()

    def _on_toggled(self, enabled: bool) -> None:
        self._tolerance.setEnabled(enabled)
        self._softness.setEnabled(enabled)
        self._refresh_after()

    def _refresh_after(self) -> None:
        if self._source is None:
            return
        settings = self.result_settings()
        if not settings.enabled:
            self._after.show_image(self._source)
            self._warning.setVisible(False)
            return
        processed = remove_white_background(self._preview_source, settings)
        image = self._to_qimage(processed)
        if image is not None:
            self._after.show_image(image)

        # Aviso cuando la tolerancia es tan alta que se come el propio trazo.
        alpha = processed.getchannel("A")
        opaque = sum(alpha.histogram()[33:])
        total = max(processed.width * processed.height, 1)
        if opaque / total < 0.02:
            self._warning.setText(
                tr("Con esta tolerancia casi no queda nada visible. Prueba con un valor más bajo."))
            self._warning.setVisible(True)
        else:
            self._warning.setVisible(False)

    def result_settings(self) -> WhiteRemoval:
        return WhiteRemoval(enabled=self._enabled_toggle.isChecked(),
                            tolerance=self._tolerance.value(),
                            softness=self._softness.value())
