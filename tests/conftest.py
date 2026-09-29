"""Utilidades compartidas por los tests.

La idea central de esta batería es no creerse nada: se genera un PDF, se sella,
se vuelve a rasterizar el resultado y se **miden los píxeles** para comprobar
que el sello ha caído donde el motor de colocación dijo que caeria. Es la única
forma de detectar un error de signo o de sistema de coordenadas.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

# Permite ejecutar pytest sin instalar el paquete.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Colores del marcador de pruebas. Son deliberadamente saturados y distintos
# entre si para poder localizarlos sin ambiguedad en la imagen renderizada.
BODY = (220, 30, 30)      # rojo: cuerpo del sello
TOP_EDGE = (30, 200, 30)  # verde: borde SUPERIOR del sello
LEFT_EDGE = (30, 30, 220) # azul: borde IZQUIERDO del sello

A4 = (595.276, 841.890)
A4_LANDSCAPE = (841.890, 595.276)
LETTER = (612.0, 792.0)


# ---------------------------------------------------------------------------
# Generación de material de prueba
# ---------------------------------------------------------------------------
def make_marker(path: Path, width: int = 240, height: int = 120,
                band: int = 18) -> Path:
    """Imagen asimetrica: permite detectar giros y espejados, no solo posición."""
    image = Image.new("RGBA", (width, height), (*BODY, 255))
    for x in range(width):
        for y in range(band):
            image.putpixel((x, y), (*TOP_EDGE, 255))
    for y in range(height):
        for x in range(band):
            image.putpixel((x, y), (*LEFT_EDGE, 255))
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "PNG")
    return path


def make_pdf(path: Path, *, size: tuple[float, float] = A4, pages: int = 1,
             rotation: int = 0, cropbox: tuple[float, float, float, float] | None = None,
             with_text: bool = True) -> Path:
    """Crea un PDF de prueba con contenido real (texto y un recuadro)."""
    doc = pymupdf.open()
    for number in range(pages):
        page = doc.new_page(width=size[0], height=size[1])
        if with_text:
            page.insert_text((40, 60), f"Documento de prueba - página {number + 1}",
                             fontsize=12, fontname="helv")
            page.draw_rect(pymupdf.Rect(30, 30, size[0] - 30, size[1] - 30),
                           color=(0.75, 0.75, 0.75), width=0.6)
        if cropbox is not None:
            page.set_cropbox(pymupdf.Rect(*cropbox))
        if rotation:
            page.set_rotation(rotation)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    doc.close()
    return path


# ---------------------------------------------------------------------------
# Medición del resultado
# ---------------------------------------------------------------------------
def render_pil(pdf_path: Path, page_index: int = 0,
               scale: float = 2.0) -> tuple[Image.Image, float]:
    """Rasteriza una página y devuelve la imagen junto con su escala."""
    doc = pymupdf.open(str(pdf_path))
    try:
        page = doc[page_index]
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
        return image, scale
    finally:
        doc.close()


def colour_bbox(image: Image.Image, colour: tuple[int, int, int],
                tolerance: int = 60) -> tuple[int, int, int, int] | None:
    """Caja envolvente (en píxeles) de los píxeles próximos a ``colour``."""
    pixels = image.load()
    min_x, min_y = image.width, image.height
    max_x = max_y = -1
    for y in range(image.height):
        for x in range(image.width):
            red, green, blue = pixels[x, y]
            if (abs(red - colour[0]) < tolerance
                    and abs(green - colour[1]) < tolerance
                    and abs(blue - colour[2]) < tolerance):
                if x < min_x:
                    min_x = x
                if y < min_y:
                    min_y = y
                if x > max_x:
                    max_x = x
                if y > max_y:
                    max_y = y
    if max_x < 0:
        return None
    return (min_x, min_y, max_x + 1, max_y + 1)


def measured_rect_pt(pdf_path: Path, page_index: int = 0, scale: float = 2.0,
                     colour: tuple[int, int, int] = BODY
                     ) -> tuple[float, float, float, float]:
    """Posición real del marcador en el PDF final, en puntos y espacio visual.

    Mide el conjunto del marcador (cuerpo rojo más las dos bandas de borde),
    porque el rojo por sí solo deja fuera los bordes verde y azul.
    """
    image, used_scale = render_pil(pdf_path, page_index, scale)
    boxes = [colour_bbox(image, c) for c in (BODY, TOP_EDGE, LEFT_EDGE)]
    boxes = [b for b in boxes if b is not None]
    if not boxes:
        raise AssertionError("No se ha encontrado el marcador en el PDF resultante")
    x0 = min(b[0] for b in boxes) / used_scale
    y0 = min(b[1] for b in boxes) / used_scale
    x1 = max(b[2] for b in boxes) / used_scale
    y1 = max(b[3] for b in boxes) / used_scale
    return (x0, y0, x1, y1)


def ink_bbox_pt(pdf_path: Path, page_index: int = 0, scale: float = 2.0,
                region: tuple[float, float, float, float] | None = None,
                threshold: int = 200) -> tuple[float, float, float, float] | None:
    """Envolvente de cualquier píxel no blanco, en puntos.

    ``region`` limita la busqueda a una zona (en puntos) para poder medir un
    sello de texto sin que interfiera el contenido del documento.
    """
    image, used_scale = render_pil(pdf_path, page_index, scale)
    x_start, y_start = 0, 0
    x_end, y_end = image.width, image.height
    if region is not None:
        x_start = max(0, int(region[0] * used_scale))
        y_start = max(0, int(region[1] * used_scale))
        x_end = min(image.width, int(region[2] * used_scale))
        y_end = min(image.height, int(region[3] * used_scale))

    pixels = image.load()
    min_x, min_y = x_end, y_end
    max_x = max_y = -1
    for y in range(y_start, y_end):
        for x in range(x_start, x_end):
            red, green, blue = pixels[x, y]
            if red < threshold or green < threshold or blue < threshold:
                if x < min_x:
                    min_x = x
                if y < min_y:
                    min_y = y
                if x > max_x:
                    max_x = x
                if y > max_y:
                    max_y = y
    if max_x < 0:
        return None
    return (min_x / used_scale, min_y / used_scale,
            (max_x + 1) / used_scale, (max_y + 1) / used_scale)


def marker_orientation(pdf_path: Path, page_index: int = 0,
                       scale: float = 2.0) -> str:
    """Orientación del marcador en el resultado: ``"upright"`` si está derecho.

    Compara donde han caído las bandas verde (borde superior) y azul (borde
    izquierdo) respecto al centro del cuerpo rojo.
    """
    image, _ = render_pil(pdf_path, page_index, scale)
    body = colour_bbox(image, BODY)
    top = colour_bbox(image, TOP_EDGE)
    left = colour_bbox(image, LEFT_EDGE)
    if not (body and top and left):
        return "missing"

    body_cx = (body[0] + body[2]) / 2
    body_cy = (body[1] + body[3]) / 2
    top_cx, top_cy = (top[0] + top[2]) / 2, (top[1] + top[3]) / 2
    left_cx, left_cy = (left[0] + left[2]) / 2, (left[1] + left[3]) / 2

    def side(cx: float, cy: float) -> str:
        dx, dy = cx - body_cx, cy - body_cy
        if abs(dx) > abs(dy):
            return "right" if dx > 0 else "left"
        return "bottom" if dy > 0 else "top"

    top_side, left_side = side(top_cx, top_cy), side(left_cx, left_cy)
    if top_side == "top" and left_side == "left":
        return "upright"
    return f"top->{top_side}, left->{left_side}"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture
def marker(tmp_path: Path) -> Path:
    return make_marker(tmp_path / "marcador.png")


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    folder = tmp_path / "trabajo"
    folder.mkdir(parents=True, exist_ok=True)
    return folder
