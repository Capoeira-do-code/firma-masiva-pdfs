"""PlacementEngine: única autoridad sobre coordenadas y tamaños.

Traduce en los dos sentidos entre la descripción *abstracta* de un elemento
(``Placement``: relativa o con ancla, en fracciones y milímetros) y un
rectángulo *concreto* en el espacio visual de una página (puntos PDF, origen
arriba-izquierda, rotación ya aplicada).

Esa doble dirección es lo que hace que la aplicación sea fiable:

- ``resolve()`` se usa al dibujar el lienzo y al estampar el PDF. Si ambos
  llaman a la misma función, lo que se ve es literalmente lo que se escribe.
- ``apply_rect()`` es la inversa: cuando el usuario arrastra o redimensiona,
  convierte el rectángulo resultante otra vez a fracciones o márgenes. Al no
  guardar nunca píxeles, la posición sobrevive a cambios de zoom, de monitor y
  de tamaño de página.

``resolve(apply_rect(r)) == r`` y ``apply_rect(resolve(p)) == p`` son
invariantes cubiertos por los tests.

El giro se trata aparte a propósito: ``resolve()`` devuelve siempre la caja
*sin girar* (la que el usuario manipula) y el giro se aplica alrededor de su
centro. ``visual_bounds()`` da la envolvente ya girada, que es la que necesita
el motor PDF.
"""

from __future__ import annotations

from .geometry import PageGeometry, Rect
from .models import Anchor, Placement, PositionMode, SizeMode
from .units import Unit, format_pt

# Tamaño mínimo utilizable de un elemento, en puntos (~1,8 mm). Evita que un
# arrastre accidental deje un sello de tamaño cero e imposible de volver a coger.
MIN_SIZE_PT = 5.0


class PlacementEngine:
    """Conversiones ``Placement`` <-> ``Rect``. Sin estado: todo son funciones."""

    # ------------------------------------------------------------------
    # Tamaño
    # ------------------------------------------------------------------
    @staticmethod
    def effective_aspect(placement: Placement, natural_aspect: float | None) -> float:
        """Relación ancho/alto que debe respetar el elemento.

        Si el usuario mantiene la proporción y conocemos la de la imagen o del
        texto, manda esa; si no, la que tenga guardada el propio ``Placement``.
        """
        if placement.keep_aspect and natural_aspect and natural_aspect > 0:
            return float(natural_aspect)
        return placement.aspect if placement.aspect > 0 else 1.0

    @staticmethod
    def resolve_size(placement: Placement, page: PageGeometry,
                     natural_aspect: float | None = None) -> tuple[float, float]:
        """Ancho y alto del elemento en puntos, para esta página concreta."""
        if placement.size_mode is SizeMode.RELATIVE:
            width = placement.rel_width * page.width
        else:
            width = placement.width

        width = max(float(width), MIN_SIZE_PT)

        if placement.keep_aspect and natural_aspect and natural_aspect > 0:
            height = width / float(natural_aspect)
        elif placement.size_mode is SizeMode.RELATIVE:
            height = width / PlacementEngine.effective_aspect(placement, natural_aspect)
        else:
            height = placement.height

        return (width, max(float(height), MIN_SIZE_PT))

    # ------------------------------------------------------------------
    # Posición: Placement -> Rect
    # ------------------------------------------------------------------
    @staticmethod
    def resolve(placement: Placement, page: PageGeometry,
                natural_aspect: float | None = None) -> Rect:
        """Caja **sin girar** del elemento en el espacio visual de la página."""
        width, height = PlacementEngine.resolve_size(placement, page, natural_aspect)

        if placement.position_mode is PositionMode.ANCHOR:
            fx, fy = placement.anchor.factors
            x = PlacementEngine._anchor_coord(fx, placement.margin_x, page.width, width)
            y = PlacementEngine._anchor_coord(fy, placement.margin_y, page.height, height)
            return Rect(x, y, width, height)

        cx = placement.rel_x * page.width
        cy = placement.rel_y * page.height
        return Rect.from_center(cx, cy, width, height)

    @staticmethod
    def _anchor_coord(factor: float, margin: float, page_size: float,
                      element_size: float) -> float:
        """Coordenada del borde inicial del elemento según el factor de ancla.

        ``factor`` 0 mide el margen desde el borde inicial, 1 desde el final y
        0,5 interpreta el margen como un desplazamiento respecto al centro.
        """
        if factor <= 0.0:
            return margin
        if factor >= 1.0:
            return page_size - margin - element_size
        return (page_size - element_size) / 2.0 + margin

    @staticmethod
    def visual_bounds(placement: Placement, page: PageGeometry,
                      natural_aspect: float | None = None) -> Rect:
        """Envolvente del elemento **con el giro aplicado**.

        Es el rectángulo que ``PDFEngine`` convierte al espacio sin rotar para
        escribir en el PDF, y el que la interfaz usa para saber si el elemento
        se sale de la página.
        """
        box = PlacementEngine.resolve(placement, page, natural_aspect)
        return box.rotated_bounds(placement.rotation)

    # ------------------------------------------------------------------
    # Posición: Rect -> Placement (la inversa, usada al arrastrar)
    # ------------------------------------------------------------------
    @staticmethod
    def apply_rect(placement: Placement, rect: Rect, page: PageGeometry) -> Placement:
        """Devuelve un ``Placement`` nuevo que resuelve exactamente a ``rect``.

        No muta el original: los comandos de deshacer/rehacer guardan el antes y
        el después, así que conviene que estos objetos sean inmutables en la
        práctica.
        """
        out = placement.copy()

        width = max(rect.width, MIN_SIZE_PT)
        height = max(rect.height, MIN_SIZE_PT)

        if out.size_mode is SizeMode.RELATIVE and page.width > 0:
            out.rel_width = width / page.width
        out.width = width
        out.height = height

        if out.position_mode is PositionMode.ANCHOR:
            fx, fy = out.anchor.factors
            out.margin_x = PlacementEngine._margin_from_rect(
                fx, rect.x, rect.right, rect.center_x, page.width)
            out.margin_y = PlacementEngine._margin_from_rect(
                fy, rect.y, rect.bottom, rect.center_y, page.height)
        else:
            out.rel_x = rect.center_x / page.width if page.width else 0.5
            out.rel_y = rect.center_y / page.height if page.height else 0.5

        out.clamp()
        return out

    @staticmethod
    def _margin_from_rect(factor: float, start: float, end: float,
                          center: float, page_size: float) -> float:
        """Inversa de ``_anchor_coord``."""
        if factor <= 0.0:
            return start
        if factor >= 1.0:
            return page_size - end
        return center - page_size / 2.0

    # ------------------------------------------------------------------
    # Operaciones de conveniencia sobre la posición
    # ------------------------------------------------------------------
    @staticmethod
    def move_center_to(placement: Placement, cx: float, cy: float,
                       page: PageGeometry,
                       natural_aspect: float | None = None) -> Placement:
        """Recoloca el elemento para que su centro caiga en ``(cx, cy)``."""
        width, height = PlacementEngine.resolve_size(placement, page, natural_aspect)
        return PlacementEngine.apply_rect(
            placement, Rect.from_center(cx, cy, width, height), page)

    @staticmethod
    def nudge(placement: Placement, dx: float, dy: float, page: PageGeometry,
              natural_aspect: float | None = None) -> Placement:
        """Desplaza el elemento ``dx``/``dy`` puntos (teclas de flecha)."""
        rect = PlacementEngine.resolve(placement, page, natural_aspect)
        return PlacementEngine.apply_rect(placement, rect.moved(dx, dy), page)

    @staticmethod
    def center_on_page(placement: Placement, page: PageGeometry,
                       natural_aspect: float | None = None,
                       *, horizontal: bool = True, vertical: bool = True) -> Placement:
        """Centra el elemento en la página, en uno o los dos ejes."""
        rect = PlacementEngine.resolve(placement, page, natural_aspect)
        cx = page.width / 2.0 if horizontal else rect.center_x
        cy = page.height / 2.0 if vertical else rect.center_y
        return PlacementEngine.apply_rect(
            placement, rect.centered_at(cx, cy), page)

    @staticmethod
    def align(placement: Placement, page: PageGeometry, anchor: Anchor,
              margin_x: float, margin_y: float,
              natural_aspect: float | None = None) -> Placement:
        """Alinea el elemento a un ancla conservando su tamaño actual."""
        width, height = PlacementEngine.resolve_size(placement, page, natural_aspect)
        fx, fy = anchor.factors
        x = PlacementEngine._anchor_coord(fx, margin_x, page.width, width)
        y = PlacementEngine._anchor_coord(fy, margin_y, page.height, height)
        return PlacementEngine.apply_rect(placement, Rect(x, y, width, height), page)

    @staticmethod
    def resize_keeping_anchor(placement: Placement, page: PageGeometry,
                              new_width: float,
                              natural_aspect: float | None = None) -> Placement:
        """Cambia el ancho manteniendo proporción y punto de referencia.

        En modo ancla el elemento crece "hacia dentro" de la página, que es lo
        que uno espera de un sello anclado a la esquina inferior derecha.
        """
        out = placement.copy()
        new_width = max(float(new_width), MIN_SIZE_PT)
        aspect = PlacementEngine.effective_aspect(out, natural_aspect)
        if out.size_mode is SizeMode.RELATIVE and page.width > 0:
            out.rel_width = new_width / page.width
        out.width = new_width
        out.height = max(new_width / aspect, MIN_SIZE_PT)
        out.clamp()
        return out

    # ------------------------------------------------------------------
    # Conversión de modos, sin que el elemento se mueva
    # ------------------------------------------------------------------
    @staticmethod
    def convert_position_mode(placement: Placement, page: PageGeometry,
                              mode: PositionMode,
                              natural_aspect: float | None = None,
                              anchor: Anchor | None = None) -> Placement:
        """Cambia de modo relativo a ancla (o al revés) sin mover el elemento.

        Se resuelve la posición actual, se cambia el modo y se vuelve a aplicar
        el mismo rectángulo, de forma que el usuario no ve ningún salto.
        """
        rect = PlacementEngine.resolve(placement, page, natural_aspect)
        out = placement.copy()
        out.position_mode = mode
        if anchor is not None:
            out.anchor = anchor
        return PlacementEngine.apply_rect(out, rect, page)

    @staticmethod
    def convert_size_mode(placement: Placement, page: PageGeometry,
                          mode: SizeMode,
                          natural_aspect: float | None = None) -> Placement:
        """Cambia entre tamaño fijo y proporcional conservando el tamaño actual."""
        width, height = PlacementEngine.resolve_size(placement, page, natural_aspect)
        out = placement.copy()
        out.size_mode = mode
        out.width = width
        out.height = height
        if mode is SizeMode.RELATIVE and page.width > 0:
            out.rel_width = width / page.width
        out.clamp()
        return out

    @staticmethod
    def best_anchor_for(rect: Rect, page: PageGeometry) -> Anchor:
        """Ancla más natural para un rectángulo, según en qué tercio ha caído.

        Se usa al pasar a modo ancla desde la interfaz: si el sello está abajo a
        la derecha, lo razonable es anclarlo ahí.
        """
        def third(value: float, size: float) -> float:
            if size <= 0:
                return 0.5
            ratio = value / size
            if ratio < 1 / 3:
                return 0.0
            if ratio > 2 / 3:
                return 1.0
            return 0.5

        fx = third(rect.center_x, page.width)
        fy = third(rect.center_y, page.height)
        for candidate in Anchor:
            if candidate.factors == (fx, fy):
                return candidate
        return Anchor.CENTER

    # ------------------------------------------------------------------
    # Comprobaciones y descripciones
    # ------------------------------------------------------------------
    @staticmethod
    def fits_in_page(placement: Placement, page: PageGeometry,
                     natural_aspect: float | None = None,
                     tolerance: float = 0.5) -> bool:
        """``True`` si el elemento (ya girado) cabe entero dentro de la página."""
        bounds = PlacementEngine.visual_bounds(placement, page, natural_aspect)
        return (bounds.x >= -tolerance and bounds.y >= -tolerance
                and bounds.right <= page.width + tolerance
                and bounds.bottom <= page.height + tolerance)

    @staticmethod
    def ensure_visible(rect: Rect, page: PageGeometry,
                       min_visible: float = MIN_SIZE_PT * 2) -> Rect:
        """Evita que un arrastre deje el elemento completamente fuera de la hoja.

        Se permite que sobresalga (a veces se quiere, por ejemplo un sello a
        sangre), pero siempre queda un trozo agarrable dentro de la página.
        """
        x = min(max(rect.x, min_visible - rect.width), page.width - min_visible)
        y = min(max(rect.y, min_visible - rect.height), page.height - min_visible)
        return Rect(x, y, rect.width, rect.height)

    @staticmethod
    def describe(placement: Placement, page: PageGeometry,
                 natural_aspect: float | None = None,
                 unit: Unit = Unit.MM) -> str:
        """Texto corto para la barra de estado del lienzo."""
        rect = PlacementEngine.resolve(placement, page, natural_aspect)
        parts = [
            f"X {format_pt(rect.x, unit)}",
            f"Y {format_pt(rect.y, unit)}",
            f"An {format_pt(rect.width, unit)}",
            f"Al {format_pt(rect.height, unit)}",
        ]
        if placement.rotation:
            parts.append(f"{placement.rotation:.0f}°")
        if placement.opacity < 1.0:
            parts.append(f"{placement.opacity * 100:.0f}% opacidad")
        return "   ".join(parts)
