"""Primitivas geometricas independientes de Qt y de PyMuPDF.

Dos sistemas de coordenadas conviven en la aplicación y conviene no mezclarlos:

*espacio visual de página*
    Lo que el usuario ve. Origen arriba-izquierda, ``y`` hacia abajo, unidades
    en puntos PDF y con la rotación ``/Rotate`` de la página YA aplicada. Sus
    dimensiones coinciden con ``page.rect`` de PyMuPDF. Es el espacio en el que
    trabajan el lienzo de edición y el ``PlacementEngine``.

*espacio sin rotar de página*
    El espacio en el que PyMuPDF escribe contenido: relativo al CropBox, origen
    arriba-izquierda y SIN aplicar ``/Rotate``. Solo aparece dentro de
    ``PDFEngine``, que traduce del visual a este mediante
    ``page.derotation_matrix``.

Mantener el espacio visual como única verdad para el usuario es lo que
garantiza que "lo que se ve es lo que se obtiene".
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Rect:
    """Rectángulo con origen arriba-izquierda: ``(x, y, width, height)``."""

    x: float
    y: float
    width: float
    height: float

    # --- constructores -------------------------------------------------
    @classmethod
    def from_center(cls, cx: float, cy: float, width: float, height: float) -> "Rect":
        return cls(cx - width / 2.0, cy - height / 2.0, width, height)

    @classmethod
    def from_edges(cls, x0: float, y0: float, x1: float, y1: float) -> "Rect":
        return cls(min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))

    # --- propiedades ---------------------------------------------------
    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    @property
    def center_x(self) -> float:
        return self.x + self.width / 2.0

    @property
    def center_y(self) -> float:
        return self.y + self.height / 2.0

    @property
    def center(self) -> tuple[float, float]:
        return (self.center_x, self.center_y)

    @property
    def area(self) -> float:
        return self.width * self.height

    @property
    def is_empty(self) -> bool:
        return self.width <= 0.0 or self.height <= 0.0

    # --- operaciones ---------------------------------------------------
    def edges(self) -> tuple[float, float, float, float]:
        """``(x0, y0, x1, y1)`` - el formato que espera PyMuPDF."""
        return (self.x, self.y, self.right, self.bottom)

    def moved(self, dx: float, dy: float) -> "Rect":
        return Rect(self.x + dx, self.y + dy, self.width, self.height)

    def moved_to(self, x: float, y: float) -> "Rect":
        return Rect(x, y, self.width, self.height)

    def centered_at(self, cx: float, cy: float) -> "Rect":
        return Rect.from_center(cx, cy, self.width, self.height)

    def resized(self, width: float, height: float) -> "Rect":
        return Rect(self.x, self.y, width, height)

    def scaled(self, factor: float) -> "Rect":
        return Rect(self.x * factor, self.y * factor,
                    self.width * factor, self.height * factor)

    def inflated(self, dx: float, dy: float | None = None) -> "Rect":
        dy = dx if dy is None else dy
        return Rect(self.x - dx, self.y - dy,
                    self.width + 2 * dx, self.height + 2 * dy)

    def contains_point(self, x: float, y: float) -> bool:
        return self.x <= x <= self.right and self.y <= y <= self.bottom

    def intersects(self, other: "Rect") -> bool:
        return not (self.right <= other.x or other.right <= self.x
                    or self.bottom <= other.y or other.bottom <= self.y)

    def rotated_bounds(self, degrees_cw: float) -> "Rect":
        """Caja envolvente del rectángulo al girarlo sobre su propio centro.

        La rotación se expresa en grados y en sentido *horario*, el mismo
        convenio que usan Qt y la interfaz. El centro no se mueve, por lo que
        el resultado sigue siendo coherente con el lienzo de edición.
        """
        if degrees_cw % 360 == 0:
            return self
        rad = math.radians(degrees_cw)
        cos_a, sin_a = abs(math.cos(rad)), abs(math.sin(rad))
        w = self.width * cos_a + self.height * sin_a
        h = self.width * sin_a + self.height * cos_a
        return Rect.from_center(self.center_x, self.center_y, w, h)

    def as_tuple(self) -> tuple[float, float, float, float]:
        return (self.x, self.y, self.width, self.height)

    def rounded(self, digits: int = 3) -> "Rect":
        return Rect(round(self.x, digits), round(self.y, digits),
                    round(self.width, digits), round(self.height, digits))

    def __str__(self) -> str:  # pragma: no cover - solo depuración
        return (f"Rect(x={self.x:.2f}, y={self.y:.2f}, "
                f"w={self.width:.2f}, h={self.height:.2f})")


@dataclass(frozen=True, slots=True)
class PageGeometry:
    """Dimensiones útiles de una página, en el *espacio visual*.

    ``width``/``height`` ya tienen la rotación aplicada, igual que
    ``page.rect``. ``rotation`` se conserva porque ``PDFEngine`` la necesita
    para volver al espacio sin rotar, y porque la interfaz la muestra.
    """

    index: int                 # índice 0-based dentro del documento
    width: float               # puntos, rotación aplicada
    height: float              # puntos, rotación aplicada
    rotation: int = 0          # 0, 90, 180 o 270
    unrotated_width: float = 0.0   # ancho del CropBox sin rotar
    unrotated_height: float = 0.0  # alto del CropBox sin rotar

    def __post_init__(self) -> None:
        if self.unrotated_width <= 0.0 or self.unrotated_height <= 0.0:
            swap = self.rotation % 180 == 90
            object.__setattr__(self, "unrotated_width",
                               self.height if swap else self.width)
            object.__setattr__(self, "unrotated_height",
                               self.width if swap else self.height)

    @property
    def number(self) -> int:
        """Número de página que ve el usuario (1-based)."""
        return self.index + 1

    @property
    def rect(self) -> Rect:
        return Rect(0.0, 0.0, self.width, self.height)

    @property
    def is_landscape(self) -> bool:
        return self.width > self.height

    @property
    def aspect(self) -> float:
        return self.width / self.height if self.height else 1.0

    def clamp(self, x: float, y: float) -> tuple[float, float]:
        return (min(max(x, 0.0), self.width), min(max(y, 0.0), self.height))

    def normalize(self, x: float, y: float) -> tuple[float, float]:
        return (x / self.width if self.width else 0.0,
                y / self.height if self.height else 0.0)

    def denormalize(self, rel_x: float, rel_y: float) -> tuple[float, float]:
        return (rel_x * self.width, rel_y * self.height)
