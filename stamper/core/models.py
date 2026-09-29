"""Modelo de dominio: elementos que se estampan, colocación, salida y plantillas.

Todo lo que hay aquí son datos puros y serializables a JSON. No hay Qt, no hay
PyMuPDF y no hay lógica de coordenadas (eso vive en ``placement.py``): así una
plantilla guardada hoy se puede leer mañana desde la interfaz, desde los tests
o desde una futura CLI sin arrastrar dependencias.

Decisiones de diseño importantes
--------------------------------
*La posición se guarda de forma relativa, nunca en píxeles.* Un elemento
conoce su centro como fracción del ancho/alto de la página (modo relativo) o
como distancia a un borde (modo ancla). Ninguno de los dos depende del zoom ni
del monitor, por lo que la misma plantilla vale para un A4 y para un Letter.

*El tamaño se guarda por defecto en puntos absolutos.* Una firma de 35 mm debe
medir 35 mm tanto en A4 como en Letter; escalarla con la página la deformaria.
Quien prefiera lo contrario tiene ``SizeMode.RELATIVE``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from enum import Enum

from .pages import MissingPagePolicy, PageSelection
from .units import mm_to_pt


# ---------------------------------------------------------------------------
# Enumeraciones de colocación
# ---------------------------------------------------------------------------
class PositionMode(str, Enum):
    """Cómo se expresa la posición del elemento."""

    RELATIVE = "relative"   # centro como fracción del tamaño de página
    ANCHOR = "anchor"       # ancla + márgenes reales (mm)

    @property
    def label(self) -> str:
        return {
            PositionMode.RELATIVE: "Posición relativa",
            PositionMode.ANCHOR: "Ancla + márgenes",
        }[self]


class SizeMode(str, Enum):
    """Cómo se expresa el tamaño del elemento."""

    ABSOLUTE = "absolute"   # puntos PDF (la interfaz lo muestra en mm)
    RELATIVE = "relative"   # fracción del ancho de página

    @property
    def label(self) -> str:
        return {
            SizeMode.ABSOLUTE: "Tamaño fijo (mm)",
            SizeMode.RELATIVE: "Proporcional a la página",
        }[self]


class BatchPlacementMode(str, Enum):
    """Si el lote comparte una colocación o guarda una por documento."""

    SAME_POSITION = "same_position"
    PER_DOCUMENT = "per_document"

    @property
    def label(self) -> str:
        return {
            BatchPlacementMode.SAME_POSITION: "Misma posición",
            BatchPlacementMode.PER_DOCUMENT: "Por documento",
        }[self]


class Anchor(str, Enum):
    """Las nueve anclas clasicas.

    ``factors`` devuelve ``(fx, fy)`` donde 0 = borde inicial, 0.5 = centro y
    1 = borde final. ``PlacementEngine`` usa esos factores tanto para colocar
    como para deducir los márgenes al arrastrar.
    """

    TOP_LEFT = "top_left"
    TOP_CENTER = "top_center"
    TOP_RIGHT = "top_right"
    MIDDLE_LEFT = "middle_left"
    CENTER = "center"
    MIDDLE_RIGHT = "middle_right"
    BOTTOM_LEFT = "bottom_left"
    BOTTOM_CENTER = "bottom_center"
    BOTTOM_RIGHT = "bottom_right"

    @property
    def factors(self) -> tuple[float, float]:
        return {
            Anchor.TOP_LEFT: (0.0, 0.0),
            Anchor.TOP_CENTER: (0.5, 0.0),
            Anchor.TOP_RIGHT: (1.0, 0.0),
            Anchor.MIDDLE_LEFT: (0.0, 0.5),
            Anchor.CENTER: (0.5, 0.5),
            Anchor.MIDDLE_RIGHT: (1.0, 0.5),
            Anchor.BOTTOM_LEFT: (0.0, 1.0),
            Anchor.BOTTOM_CENTER: (0.5, 1.0),
            Anchor.BOTTOM_RIGHT: (1.0, 1.0),
        }[self]

    @property
    def label(self) -> str:
        return {
            Anchor.TOP_LEFT: "Arriba izquierda",
            Anchor.TOP_CENTER: "Arriba centro",
            Anchor.TOP_RIGHT: "Arriba derecha",
            Anchor.MIDDLE_LEFT: "Centro izquierda",
            Anchor.CENTER: "Centro",
            Anchor.MIDDLE_RIGHT: "Centro derecha",
            Anchor.BOTTOM_LEFT: "Abajo izquierda",
            Anchor.BOTTOM_CENTER: "Abajo centro",
            Anchor.BOTTOM_RIGHT: "Abajo derecha",
        }[self]

    @property
    def margin_x_label(self) -> str:
        fx, _ = self.factors
        return {0.0: "Margen izquierdo", 0.5: "Desplazamiento X", 1.0: "Margen derecho"}[fx]

    @property
    def margin_y_label(self) -> str:
        _, fy = self.factors
        return {0.0: "Margen superior", 0.5: "Desplazamiento Y", 1.0: "Margen inferior"}[fy]

    @classmethod
    def grid(cls) -> list[list["Anchor"]]:
        """Las anclas en forma de rejilla 3x3, para dibujar el selector."""
        return [
            [cls.TOP_LEFT, cls.TOP_CENTER, cls.TOP_RIGHT],
            [cls.MIDDLE_LEFT, cls.CENTER, cls.MIDDLE_RIGHT],
            [cls.BOTTOM_LEFT, cls.BOTTOM_CENTER, cls.BOTTOM_RIGHT],
        ]


class ElementKind(str, Enum):
    IMAGE = "image"
    TEXT = "text"


# ---------------------------------------------------------------------------
# Colocación
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class Placement:
    """Posición, tamaño, giro y opacidad de un elemento, sin unidades de pantalla."""

    position_mode: PositionMode = PositionMode.RELATIVE

    # Modo relativo: centro del elemento como fracción de la página.
    rel_x: float = 0.78
    rel_y: float = 0.86

    # Modo ancla: ancla + márgenes en puntos.
    anchor: Anchor = Anchor.BOTTOM_RIGHT
    margin_x: float = mm_to_pt(18.0)
    margin_y: float = mm_to_pt(14.0)

    # Tamaño.
    size_mode: SizeMode = SizeMode.ABSOLUTE
    width: float = mm_to_pt(45.0)          # puntos
    height: float = mm_to_pt(18.0)         # puntos
    rel_width: float = 0.20                # fracción del ancho de página
    keep_aspect: bool = True

    # Aspecto y giro.
    rotation: float = 0.0                  # grados, sentido horario (como Qt)
    opacity: float = 1.0                   # 0..1

    def __post_init__(self) -> None:
        self.clamp()

    # --- utilidades ----------------------------------------------------
    @property
    def aspect(self) -> float:
        """Relación ancho/alto actual del elemento."""
        return self.width / self.height if self.height > 0 else 1.0

    def clamp(self) -> None:
        """Deja todos los valores dentro de rangos utilizables."""
        self.rel_x = min(max(float(self.rel_x), -0.5), 1.5)
        self.rel_y = min(max(float(self.rel_y), -0.5), 1.5)
        self.width = max(float(self.width), 1.0)
        self.height = max(float(self.height), 1.0)
        self.rel_width = min(max(float(self.rel_width), 0.001), 3.0)
        self.opacity = min(max(float(self.opacity), 0.0), 1.0)
        self.rotation = float(self.rotation) % 360.0
        self.margin_x = float(self.margin_x)
        self.margin_y = float(self.margin_y)

    def copy(self) -> "Placement":
        return replace(self)

    def with_size(self, width: float, height: float) -> "Placement":
        out = self.copy()
        out.width = max(float(width), 1.0)
        out.height = max(float(height), 1.0)
        return out

    def to_dict(self) -> dict:
        return {
            "position_mode": self.position_mode.value,
            "rel_x": round(self.rel_x, 6),
            "rel_y": round(self.rel_y, 6),
            "anchor": self.anchor.value,
            "margin_x": round(self.margin_x, 4),
            "margin_y": round(self.margin_y, 4),
            "size_mode": self.size_mode.value,
            "width": round(self.width, 4),
            "height": round(self.height, 4),
            "rel_width": round(self.rel_width, 6),
            "keep_aspect": bool(self.keep_aspect),
            "rotation": round(self.rotation, 4),
            "opacity": round(self.opacity, 4),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Placement":
        def enum_of(enum_cls, key, default):
            try:
                return enum_cls(str(data.get(key, default.value)))
            except ValueError:
                return default

        return cls(
            position_mode=enum_of(PositionMode, "position_mode", PositionMode.RELATIVE),
            rel_x=float(data.get("rel_x", 0.78)),
            rel_y=float(data.get("rel_y", 0.86)),
            anchor=enum_of(Anchor, "anchor", Anchor.BOTTOM_RIGHT),
            margin_x=float(data.get("margin_x", mm_to_pt(18.0))),
            margin_y=float(data.get("margin_y", mm_to_pt(14.0))),
            size_mode=enum_of(SizeMode, "size_mode", SizeMode.ABSOLUTE),
            width=float(data.get("width", mm_to_pt(45.0))),
            height=float(data.get("height", mm_to_pt(18.0))),
            rel_width=float(data.get("rel_width", 0.20)),
            keep_aspect=bool(data.get("keep_aspect", True)),
            rotation=float(data.get("rotation", 0.0)),
            opacity=float(data.get("opacity", 1.0)),
        )


# ---------------------------------------------------------------------------
# Tratamiento de imagen
# ---------------------------------------------------------------------------
@dataclass(slots=True)
class WhiteRemoval:
    """Eliminación opcional del fondo blanco de un sello.

    Nunca se toca el archivo original: el ajuste se aplica sobre una copia en
    memoria cada vez que se dibuja o se estampa, de modo que se puede desactivar
    en cualquier momento sin haber perdido nada.
    """

    enabled: bool = False
    tolerance: int = 24        # 0..255, distancia al blanco puro
    softness: int = 6          # margen de transición para no dejar bordes duros

    def copy(self) -> "WhiteRemoval":
        return replace(self)

    def to_dict(self) -> dict:
        return {"enabled": self.enabled, "tolerance": self.tolerance,
                "softness": self.softness}

    @classmethod
    def from_dict(cls, data: dict) -> "WhiteRemoval":
        return cls(
            enabled=bool(data.get("enabled", False)),
            tolerance=int(min(max(int(data.get("tolerance", 24)), 0), 255)),
            softness=int(min(max(int(data.get("softness", 6)), 0), 128)),
        )


# ---------------------------------------------------------------------------
# Tipografía
# ---------------------------------------------------------------------------
class FontFamily(str, Enum):
    """Familias base-14, siempre disponibles y sin incrustar archivos."""

    SANS = "sans"
    SERIF = "serif"
    MONO = "mono"

    @property
    def label(self) -> str:
        return {FontFamily.SANS: "Helvetica",
                FontFamily.SERIF: "Times",
                FontFamily.MONO: "Courier"}[self]

    def pdf_font_name(self, *, bold: bool = False, italic: bool = False) -> str:
        """Nombre corto que espera ``pymupdf.Font``."""
        table = {
            FontFamily.SANS: {(False, False): "helv", (True, False): "hebo",
                              (False, True): "heit", (True, True): "hebi"},
            FontFamily.SERIF: {(False, False): "tiro", (True, False): "tibo",
                               (False, True): "tiit", (True, True): "tibi"},
            FontFamily.MONO: {(False, False): "cour", (True, False): "cobo",
                              (False, True): "coit", (True, True): "cobi"},
        }
        return table[self][(bool(bold), bool(italic))]

    def qt_families(self) -> list[str]:
        """Familias equivalentes para la interfaz (solo paneles, no el lienzo)."""
        return {
            FontFamily.SANS: ["Helvetica", "Arial", "Segoe UI"],
            FontFamily.SERIF: ["Times New Roman", "Times", "Georgia"],
            FontFamily.MONO: ["Courier New", "Courier", "Consolas"],
        }[self]


# ---------------------------------------------------------------------------
# Elementos
# ---------------------------------------------------------------------------
def _new_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass(slots=True)
class Element:
    """Base comun de todo lo que se puede estampar."""

    id: str = field(default_factory=_new_id)
    name: str = "Elemento"
    enabled: bool = True
    placement: Placement = field(default_factory=Placement)
    pages: PageSelection = field(default_factory=PageSelection)

    @property
    def kind(self) -> ElementKind:  # pragma: no cover - sobrescrito
        raise NotImplementedError

    def describe(self) -> str:  # pragma: no cover - sobrescrito
        raise NotImplementedError

    def copy(self, *, new_id: bool = False) -> "Element":  # pragma: no cover
        raise NotImplementedError

    def _base_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind.value,
            "name": self.name,
            "enabled": self.enabled,
            "placement": self.placement.to_dict(),
            "pages": self.pages.to_dict(),
        }


@dataclass(slots=True)
class ImageElement(Element):
    """Una imagen (firma, sello, logotipo) colocada sobre la página."""

    stamp_id: str | None = None      # id en la biblioteca de sellos
    image_path: str = ""             # ruta absoluta de la imagen a usar
    white_removal: WhiteRemoval = field(default_factory=WhiteRemoval)

    @property
    def kind(self) -> ElementKind:
        return ElementKind.IMAGE

    def describe(self) -> str:
        from pathlib import Path
        if self.image_path:
            return Path(self.image_path).name
        return "Sin imagen"

    def copy(self, *, new_id: bool = False) -> "ImageElement":
        return ImageElement(
            id=_new_id() if new_id else self.id,
            name=self.name,
            enabled=self.enabled,
            placement=self.placement.copy(),
            pages=self.pages.copy(),
            stamp_id=self.stamp_id,
            image_path=self.image_path,
            white_removal=self.white_removal.copy(),
        )

    def to_dict(self) -> dict:
        data = self._base_dict()
        data.update({
            "stamp_id": self.stamp_id,
            "image_path": self.image_path,
            "white_removal": self.white_removal.to_dict(),
        })
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "ImageElement":
        return cls(
            id=str(data.get("id") or _new_id()),
            name=str(data.get("name", "Firma")),
            enabled=bool(data.get("enabled", True)),
            placement=Placement.from_dict(data.get("placement", {})),
            pages=PageSelection.from_dict(data.get("pages", {})),
            stamp_id=data.get("stamp_id") or None,
            image_path=str(data.get("image_path", "")),
            white_removal=WhiteRemoval.from_dict(data.get("white_removal", {})),
        )


@dataclass(slots=True)
class TextElement(Element):
    """Texto vectorial: fecha, "APROBADO", nombre del revisor, etc.

    ``text`` admite variables que se resuelven en el momento de procesar:
    ``{date}``, ``{time}``, ``{datetime}``, ``{filename}``, ``{page}``,
    ``{pages}``. Ver ``variables.py``.
    """

    text: str = "Firmado el {date}"
    family: FontFamily = FontFamily.SANS
    font_size: float = 11.0                       # puntos
    bold: bool = False
    italic: bool = False
    color: tuple[float, float, float] = (0.0, 0.0, 0.0)   # RGB 0..1

    @property
    def kind(self) -> ElementKind:
        return ElementKind.TEXT

    def describe(self) -> str:
        text = self.text.strip().replace("\n", " ")
        return text if len(text) <= 34 else text[:33] + "…"

    @property
    def pdf_font_name(self) -> str:
        return self.family.pdf_font_name(bold=self.bold, italic=self.italic)

    def copy(self, *, new_id: bool = False) -> "TextElement":
        return TextElement(
            id=_new_id() if new_id else self.id,
            name=self.name,
            enabled=self.enabled,
            placement=self.placement.copy(),
            pages=self.pages.copy(),
            text=self.text,
            family=self.family,
            font_size=self.font_size,
            bold=self.bold,
            italic=self.italic,
            color=tuple(self.color),
        )

    def to_dict(self) -> dict:
        data = self._base_dict()
        data.update({
            "text": self.text,
            "family": self.family.value,
            "font_size": round(float(self.font_size), 3),
            "bold": self.bold,
            "italic": self.italic,
            "color": [round(float(c), 4) for c in self.color],
        })
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "TextElement":
        try:
            family = FontFamily(str(data.get("family", FontFamily.SANS.value)))
        except ValueError:
            family = FontFamily.SANS
        raw_color = data.get("color", [0.0, 0.0, 0.0])
        try:
            color = (float(raw_color[0]), float(raw_color[1]), float(raw_color[2]))
        except (TypeError, IndexError, ValueError):
            color = (0.0, 0.0, 0.0)
        return cls(
            id=str(data.get("id") or _new_id()),
            name=str(data.get("name", "Texto")),
            enabled=bool(data.get("enabled", True)),
            placement=Placement.from_dict(data.get("placement", {})),
            pages=PageSelection.from_dict(data.get("pages", {})),
            text=str(data.get("text", "")),
            family=family,
            font_size=float(data.get("font_size", 11.0)),
            bold=bool(data.get("bold", False)),
            italic=bool(data.get("italic", False)),
            color=color,
        )


def element_from_dict(data: dict) -> Element:
    """Reconstruye el elemento correcto a partir del discriminador ``kind``."""
    kind = str(data.get("kind", ElementKind.IMAGE.value))
    if kind == ElementKind.TEXT.value:
        return TextElement.from_dict(data)
    return ImageElement.from_dict(data)


# ---------------------------------------------------------------------------
# Salida
# ---------------------------------------------------------------------------
class OutputMode(str, Enum):
    SAME_FOLDER = "same_folder"
    CUSTOM_FOLDER = "custom_folder"

    @property
    def label(self) -> str:
        return {OutputMode.SAME_FOLDER: "Misma carpeta que el original",
                OutputMode.CUSTOM_FOLDER: "Carpeta específica"}[self]


class ConflictPolicy(str, Enum):
    """Qué hacer si el archivo de salida ya existe."""

    SUFFIX = "suffix"        # añadir (1), (2)...  -> valor por defecto
    SKIP = "skip"            # dejar el existente y omitir
    OVERWRITE = "overwrite"  # sobrescribir, solo si el usuario lo elige

    @property
    def label(self) -> str:
        return {ConflictPolicy.SUFFIX: "Añadir (1), (2)...",
                ConflictPolicy.SKIP: "Omitir el documento",
                ConflictPolicy.OVERWRITE: "Sobrescribir el archivo existente"}[self]


DEFAULT_FILENAME_TEMPLATE = "{filename}_firmado"


@dataclass(slots=True)
class OutputConfig:
    """Dónde y con qué nombre se escriben los PDFs resultantes.

    El original nunca se sobrescribe: ``OutputNamer`` rechaza cualquier destino
    que coincida con el origen, incluso con ``ConflictPolicy.OVERWRITE``.
    """

    mode: OutputMode = OutputMode.CUSTOM_FOLDER
    folder: str = ""
    subfolder: str = ""                 # subcarpeta opcional dentro del destino
    filename_template: str = DEFAULT_FILENAME_TEMPLATE
    conflict: ConflictPolicy = ConflictPolicy.SUFFIX
    optimize: bool = False              # comprimir al guardar (por defecto no)

    def copy(self) -> "OutputConfig":
        return replace(self)

    def to_dict(self) -> dict:
        return {
            "mode": self.mode.value,
            "folder": self.folder,
            "subfolder": self.subfolder,
            "filename_template": self.filename_template,
            "conflict": self.conflict.value,
            "optimize": bool(self.optimize),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "OutputConfig":
        def enum_of(enum_cls, key, default):
            try:
                return enum_cls(str(data.get(key, default.value)))
            except ValueError:
                return default

        return cls(
            mode=enum_of(OutputMode, "mode", OutputMode.CUSTOM_FOLDER),
            folder=str(data.get("folder", "")),
            subfolder=str(data.get("subfolder", "")),
            filename_template=str(data.get("filename_template",
                                           DEFAULT_FILENAME_TEMPLATE)),
            conflict=enum_of(ConflictPolicy, "conflict", ConflictPolicy.SUFFIX),
            optimize=bool(data.get("optimize", False)),
        )


# ---------------------------------------------------------------------------
# Plantillas
# ---------------------------------------------------------------------------
TEMPLATE_FORMAT_VERSION = 1


@dataclass(slots=True)
class Template:
    """Preset completo: elementos, salida y política de páginas.

    Es la unidad que permite el caso de uso principal: elegir "Albaranes",
    soltar 80 PDFs y pulsar procesar.
    """

    name: str = "Sin título"
    elements: list[Element] = field(default_factory=list)
    output: OutputConfig = field(default_factory=OutputConfig)
    missing_page_policy: MissingPagePolicy = MissingPagePolicy.SKIP_DOCUMENT
    version: int = TEMPLATE_FORMAT_VERSION
    created_at: str = ""
    updated_at: str = ""

    def copy(self, *, new_ids: bool = False) -> "Template":
        return Template(
            name=self.name,
            elements=[e.copy(new_id=new_ids) for e in self.elements],
            output=self.output.copy(),
            missing_page_policy=self.missing_page_policy,
            version=self.version,
            created_at=self.created_at,
            updated_at=self.updated_at,
        )

    def describe(self) -> str:
        if not self.elements:
            return "Sin elementos"
        active = [e for e in self.elements if e.enabled]
        images = sum(1 for e in active if e.kind is ElementKind.IMAGE)
        texts = sum(1 for e in active if e.kind is ElementKind.TEXT)
        parts = []
        if images:
            parts.append(f"{images} imagen" if images == 1 else f"{images} imágenes")
        if texts:
            parts.append(f"{texts} texto" if texts == 1 else f"{texts} textos")
        return ", ".join(parts) if parts else "Sin elementos activos"

    def to_dict(self) -> dict:
        return {
            "version": TEMPLATE_FORMAT_VERSION,
            "name": self.name,
            "elements": [e.to_dict() for e in self.elements],
            "output": self.output.to_dict(),
            "missing_page_policy": self.missing_page_policy.value,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Template":
        try:
            policy = MissingPagePolicy(str(data.get("missing_page_policy",
                                                    MissingPagePolicy.SKIP_DOCUMENT.value)))
        except ValueError:
            policy = MissingPagePolicy.SKIP_DOCUMENT
        raw_elements = data.get("elements") or []
        elements: list[Element] = []
        for raw in raw_elements:
            if isinstance(raw, dict):
                elements.append(element_from_dict(raw))
        return cls(
            name=str(data.get("name", "Sin título")),
            elements=elements,
            output=OutputConfig.from_dict(data.get("output", {})),
            missing_page_policy=policy,
            version=int(data.get("version", TEMPLATE_FORMAT_VERSION)),
            created_at=str(data.get("created_at", "")),
            updated_at=str(data.get("updated_at", "")),
        )
