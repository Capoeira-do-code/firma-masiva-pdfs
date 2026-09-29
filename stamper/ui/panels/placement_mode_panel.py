"""Selector de cómo se comparte la colocación dentro del lote."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget

from ...core.models import BatchPlacementMode
from ..widgets import Card, ChipGroup, Hint


class PlacementModePanel(Card):
    """Dos modos explícitos: común (predeterminado) o por documento."""

    mode_changed = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Colocación en el lote", parent)
        self._selector = ChipGroup([
            (BatchPlacementMode.SAME_POSITION, "Misma posición"),
            (BatchPlacementMode.PER_DOCUMENT, "Por documento"),
        ], self)
        self._selector.setToolTip(
            "Misma posición usa una sola colocación en todo el lote.\n"
            "Por documento permite mover las firmas al seleccionar cada PDF.")
        self._selector.changed.connect(self._on_changed)
        self.add(self._selector)

        self._hint = Hint("")
        self.add(self._hint)
        self.set_mode(BatchPlacementMode.SAME_POSITION)

    def set_mode(self, mode: BatchPlacementMode) -> None:
        mode = BatchPlacementMode(mode)
        self._selector.set_value(mode)
        if mode is BatchPlacementMode.SAME_POSITION:
            self._hint.setText(
                "Una sola colocación para todos los PDFs (predeterminado).")
        else:
            self._hint.setText(
                "Selecciona cada PDF de la izquierda y coloca sus firmas. "
                "Cada documento conservará su propia posición y página.")

    def _on_changed(self, mode: BatchPlacementMode) -> None:
        self.set_mode(mode)
        self.mode_changed.emit(mode)
