"""Conversiones entre unidades reales y puntos PDF.

El PDF mide siempre en *puntos tipográficos*: 1 pulgada = 72 pt y
25,4 mm = 1 pulgada, por lo tanto 1 mm = 72 / 25,4 = 2,834645... pt.

Toda la aplicación trabaja internamente en puntos. Las unidades solo se
convierten en la frontera con la interfaz, para que el usuario pueda escribir
"35 mm" sin que el nucleo tenga que saber nada de milímetros.
"""

from __future__ import annotations

from enum import Enum

PT_PER_INCH = 72.0
MM_PER_INCH = 25.4
PT_PER_MM = PT_PER_INCH / MM_PER_INCH          # 2.8346456692913384
PT_PER_CM = PT_PER_MM * 10.0


def mm_to_pt(mm: float) -> float:
    return float(mm) * PT_PER_MM


def pt_to_mm(pt: float) -> float:
    return float(pt) / PT_PER_MM


def cm_to_pt(cm: float) -> float:
    return float(cm) * PT_PER_CM


def pt_to_cm(pt: float) -> float:
    return float(pt) / PT_PER_CM


def inch_to_pt(inch: float) -> float:
    return float(inch) * PT_PER_INCH


def pt_to_inch(pt: float) -> float:
    return float(pt) / PT_PER_INCH


class Unit(str, Enum):
    """Unidad de medida que se muestra al usuario."""

    MM = "mm"
    CM = "cm"
    INCH = "in"
    PT = "pt"

    @property
    def label(self) -> str:
        return {
            Unit.MM: "mm",
            Unit.CM: "cm",
            Unit.INCH: "in",
            Unit.PT: "pt",
        }[self]

    @property
    def decimals(self) -> int:
        return {Unit.MM: 1, Unit.CM: 2, Unit.INCH: 3, Unit.PT: 1}[self]

    @property
    def step(self) -> float:
        return {Unit.MM: 1.0, Unit.CM: 0.1, Unit.INCH: 0.05, Unit.PT: 1.0}[self]

    def from_pt(self, pt: float) -> float:
        return {
            Unit.MM: pt_to_mm,
            Unit.CM: pt_to_cm,
            Unit.INCH: pt_to_inch,
            Unit.PT: lambda v: float(v),
        }[self](pt)

    def to_pt(self, value: float) -> float:
        return {
            Unit.MM: mm_to_pt,
            Unit.CM: cm_to_pt,
            Unit.INCH: inch_to_pt,
            Unit.PT: lambda v: float(v),
        }[self](value)


def format_pt(pt: float, unit: Unit = Unit.MM) -> str:
    """Formatea una medida en puntos usando la unidad indicada."""
    value = unit.from_pt(pt)
    return f"{value:.{unit.decimals}f} {unit.label}"


# Tamaños de página habituales en puntos, útiles para describir documentos.
KNOWN_PAGE_SIZES: dict[str, tuple[float, float]] = {
    "A3": (841.89, 1190.55),
    "A4": (595.28, 841.89),
    "A5": (419.53, 595.28),
    "Letter": (612.0, 792.0),
    "Legal": (612.0, 1008.0),
    "Tabloid": (792.0, 1224.0),
}


def describe_page_size(width_pt: float, height_pt: float, tolerance_pt: float = 3.0) -> str:
    """Devuelve una descripción legible del tamaño de página.

    Ejemplos: ``"A4 vertical"``, ``"Letter horizontal"``, ``"210 x 297 mm"``.
    """
    landscape = width_pt > height_pt
    short, long = sorted((float(width_pt), float(height_pt)))
    for name, (w, h) in KNOWN_PAGE_SIZES.items():
        if abs(short - w) <= tolerance_pt and abs(long - h) <= tolerance_pt:
            return f"{name} {'horizontal' if landscape else 'vertical'}"
    return f"{pt_to_mm(width_pt):.0f} x {pt_to_mm(height_pt):.0f} mm"
