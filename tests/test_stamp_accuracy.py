"""El test que decide si la aplicación sirve para algo.

Comprueba, midiendo píxeles del PDF ya generado, que un sello colocado en una
posición aparece exactamente en esa posición. Se repite sobre todas las
combinaciones problematicas: A4 vertical y horizontal, Letter, páginas rotadas
90/180/270 grados y CropBox distinto del MediaBox.

Si alguno de estos tests falla, la aplicación está mintiendo al usuario en la
previsualización y no se debe publicar.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from stamper.core.geometry import PageGeometry
from stamper.core.models import (Anchor, ImageElement, Placement, PositionMode,
                                 SizeMode, TextElement)
from stamper.core.pages import PageScope, PageSelection
from stamper.core.pdf_engine import PDFEngine
from stamper.core.placement import PlacementEngine
from stamper.core.units import mm_to_pt

from conftest import (A4, A4_LANDSCAPE, LETTER, ink_bbox_pt, make_pdf,
                      marker_orientation, measured_rect_pt)

# Tolerancia en puntos. 1,5 pt es ~0,5 mm: por debajo del grosor de un trazo de
# boligrafo, y por encima del ruido de rasterizar y medir píxeles.
TOLERANCE_PT = 1.5

# (nombre, tamaño de página, rotación, cropbox)
PAGE_CASES = [
    ("A4 vertical", A4, 0, None),
    ("A4 horizontal", A4_LANDSCAPE, 0, None),
    ("Letter", LETTER, 0, None),
    ("A4 rotada 90", A4, 90, None),
    ("A4 rotada 180", A4, 180, None),
    ("A4 rotada 270", A4, 270, None),
    ("A4 horizontal rotada 90", A4_LANDSCAPE, 90, None),
    ("CropBox reducido", A4, 0, (40.0, 50.0, 555.0, 790.0)),
    ("CropBox reducido y rotada 90", A4, 90, (40.0, 50.0, 555.0, 790.0)),
    ("CropBox reducido y rotada 270", A4, 270, (40.0, 50.0, 555.0, 790.0)),
]


def _stamp(engine: PDFEngine, source: Path, destination: Path,
           element) -> PageGeometry:
    """Sella y devuelve la geometría visual de la página sellada."""
    info = engine.inspect(source)
    outcome = engine.stamp_document(source, destination, [element])
    assert outcome.ok, f"No se ha aplicado ningún elemento: {outcome.warnings}"
    return info.first


@pytest.mark.parametrize("label,size,rotation,cropbox", PAGE_CASES,
                         ids=[c[0] for c in PAGE_CASES])
def test_anchor_placement_lands_where_expected(marker, workdir, label, size,
                                               rotation, cropbox):
    """Ancla abajo-derecha con márgenes reales: el caso de uso más habitual."""
    engine = PDFEngine()
    source = make_pdf(workdir / "origen.pdf", size=size, rotation=rotation,
                      cropbox=cropbox)
    destination = workdir / f"salida-{label.replace(' ', '_')}.pdf"

    element = ImageElement(
        name="Sello",
        image_path=str(marker),
        placement=Placement(
            position_mode=PositionMode.ANCHOR,
            anchor=Anchor.BOTTOM_RIGHT,
            margin_x=mm_to_pt(18.0),
            margin_y=mm_to_pt(14.0),
            size_mode=SizeMode.ABSOLUTE,
            width=mm_to_pt(45.0),
            keep_aspect=True,
        ),
    )

    geometry = _stamp(engine, source, destination, element)
    expected = PlacementEngine.visual_bounds(
        element.placement, geometry, engine.natural_aspect(element))
    measured = measured_rect_pt(destination)

    assert measured[0] == pytest.approx(expected.x, abs=TOLERANCE_PT), f"{label}: X"
    assert measured[1] == pytest.approx(expected.y, abs=TOLERANCE_PT), f"{label}: Y"
    assert measured[2] == pytest.approx(expected.right, abs=TOLERANCE_PT), f"{label}: derecha"
    assert measured[3] == pytest.approx(expected.bottom, abs=TOLERANCE_PT), f"{label}: abajo"

    # Los márgenes reales pedidos por el usuario deben cumplirse.
    assert geometry.width - measured[2] == pytest.approx(mm_to_pt(18.0), abs=TOLERANCE_PT)
    assert geometry.height - measured[3] == pytest.approx(mm_to_pt(14.0), abs=TOLERANCE_PT)


@pytest.mark.parametrize("label,size,rotation,cropbox", PAGE_CASES,
                         ids=[c[0] for c in PAGE_CASES])
def test_stamp_stays_upright_on_rotated_pages(marker, workdir, label, size,
                                              rotation, cropbox):
    """En una página rotada el sello debe verse derecho, no girado con ella."""
    engine = PDFEngine()
    source = make_pdf(workdir / "origen.pdf", size=size, rotation=rotation,
                      cropbox=cropbox)
    destination = workdir / "salida.pdf"
    element = ImageElement(image_path=str(marker),
                           placement=Placement(rel_x=0.5, rel_y=0.5,
                                               width=mm_to_pt(50.0), keep_aspect=True))
    _stamp(engine, source, destination, element)
    assert marker_orientation(destination) == "upright", label


@pytest.mark.parametrize("label,size,rotation,cropbox", PAGE_CASES,
                         ids=[c[0] for c in PAGE_CASES])
def test_relative_placement_lands_where_expected(marker, workdir, label, size,
                                                 rotation, cropbox):
    """Modo posición relativa: el centro cae en la fracción pedida."""
    engine = PDFEngine()
    source = make_pdf(workdir / "origen.pdf", size=size, rotation=rotation,
                      cropbox=cropbox)
    destination = workdir / "salida.pdf"

    element = ImageElement(
        image_path=str(marker),
        placement=Placement(position_mode=PositionMode.RELATIVE,
                            rel_x=0.76, rel_y=0.88,
                            width=mm_to_pt(40.0), keep_aspect=True),
    )
    geometry = _stamp(engine, source, destination, element)
    measured = measured_rect_pt(destination)

    centre_x = (measured[0] + measured[2]) / 2
    centre_y = (measured[1] + measured[3]) / 2
    assert centre_x / geometry.width == pytest.approx(0.76, abs=0.004), f"{label}: rel X"
    assert centre_y / geometry.height == pytest.approx(0.88, abs=0.004), f"{label}: rel Y"


@pytest.mark.parametrize("angle", [0, 15, 45, 90, 180, 270, 330])
def test_rotated_stamp_keeps_its_centre(marker, workdir, angle):
    """Girar el sello no debe desplazarlo: el centro se mantiene."""
    engine = PDFEngine()
    source = make_pdf(workdir / "origen.pdf", size=A4)
    destination = workdir / f"salida-{angle}.pdf"

    element = ImageElement(
        image_path=str(marker),
        placement=Placement(rel_x=0.5, rel_y=0.5, width=mm_to_pt(50.0),
                            keep_aspect=True, rotation=float(angle)),
    )
    geometry = _stamp(engine, source, destination, element)
    expected = PlacementEngine.visual_bounds(
        element.placement, geometry, engine.natural_aspect(element))
    measured = measured_rect_pt(destination)

    centre_x = (measured[0] + measured[2]) / 2
    centre_y = (measured[1] + measured[3]) / 2
    assert centre_x == pytest.approx(geometry.width / 2, abs=2.0)
    assert centre_y == pytest.approx(geometry.height / 2, abs=2.0)
    # La envolvente medida coincide con la que predice PlacementEngine.
    assert (measured[2] - measured[0]) == pytest.approx(expected.width, abs=3.0)
    assert (measured[3] - measured[1]) == pytest.approx(expected.height, abs=3.0)


@pytest.mark.parametrize("label,size,rotation,cropbox", PAGE_CASES,
                         ids=[c[0] for c in PAGE_CASES])
def test_text_element_lands_where_expected(workdir, label, size, rotation, cropbox):
    """Un sello de texto también cae donde dice el motor de colocación."""
    engine = PDFEngine()
    source = make_pdf(workdir / "origen.pdf", size=size, rotation=rotation,
                      cropbox=cropbox, with_text=False)
    destination = workdir / "salida.pdf"

    element = TextElement(
        name="Fecha",
        text="APROBADO",
        font_size=24.0,
        placement=Placement(position_mode=PositionMode.ANCHOR,
                            anchor=Anchor.BOTTOM_RIGHT,
                            margin_x=mm_to_pt(20.0), margin_y=mm_to_pt(20.0)),
    )
    info = engine.inspect(source)
    geometry = info.first
    width, height = engine.text_natural_size(element)
    placement = element.placement.copy()
    placement.width, placement.height = width, height
    placement.keep_aspect = False
    expected = PlacementEngine.resolve(placement, geometry)

    engine.stamp_document(source, destination, [element])

    # Se mide solo alrededor de donde debería estar el texto.
    region = (expected.x - 25, expected.y - 25, expected.right + 25, expected.bottom + 25)
    measured = ink_bbox_pt(destination, region=region)
    assert measured is not None, f"{label}: no se ha encontrado el texto"

    # El texto real no llena la caja de métricas por arriba y por abajo (ascendentes
    # y descendentes), así que se comprueba que quede contenido y bien alineado.
    assert measured[0] == pytest.approx(expected.x, abs=4.0), f"{label}: X del texto"
    assert measured[2] <= expected.right + 4.0, f"{label}: el texto se sale por la derecha"
    assert measured[1] >= expected.y - 4.0, f"{label}: el texto se sale por arriba"
    assert measured[3] <= expected.bottom + 4.0, f"{label}: el texto se sale por abajo"


def test_text_stays_vector_and_searchable(workdir):
    """El texto se escribe como texto, no como imagen."""
    import pymupdf

    engine = PDFEngine()
    source = make_pdf(workdir / "origen.pdf", with_text=False)
    destination = workdir / "salida.pdf"
    element = TextElement(text="Firmado por Roberto", font_size=14.0)
    engine.stamp_document(source, destination, [element])

    doc = pymupdf.open(str(destination))
    try:
        extracted = doc[0].get_text("text")
    finally:
        doc.close()
    assert "Firmado por Roberto" in extracted


def test_rotated_text_keeps_its_centre(workdir):
    """El texto girado libremente tampoco se desplaza ni se deforma."""
    engine = PDFEngine()
    source = make_pdf(workdir / "origen.pdf", with_text=False)
    destination = workdir / "salida.pdf"

    element = TextElement(
        text="CONFIDENCIAL", font_size=30.0,
        placement=Placement(rel_x=0.5, rel_y=0.5, rotation=45.0),
    )
    engine.stamp_document(source, destination, [element])

    geometry = engine.inspect(source).first
    measured = ink_bbox_pt(destination)
    assert measured is not None
    centre_x = (measured[0] + measured[2]) / 2
    centre_y = (measured[1] + measured[3]) / 2
    assert centre_x == pytest.approx(geometry.width / 2, abs=4.0)
    assert centre_y == pytest.approx(geometry.height / 2, abs=4.0)


def test_only_the_requested_page_is_stamped(marker, workdir):
    """Solo se sella la página pedida, ni una más."""
    engine = PDFEngine()
    source = make_pdf(workdir / "origen.pdf", pages=5)
    destination = workdir / "salida.pdf"

    element = ImageElement(
        image_path=str(marker),
        pages=PageSelection(PageScope.SPECIFIC, 2),
        placement=Placement(rel_x=0.5, rel_y=0.5, width=mm_to_pt(60.0)),
    )
    outcome = engine.stamp_document(source, destination, [element])
    assert outcome.pages_stamped == (2,)

    for page_index in range(5):
        try:
            found = measured_rect_pt(destination, page_index=page_index, scale=1.0)
        except AssertionError:
            found = None
        if page_index == 1:
            assert found is not None, f"falta el sello en la página {page_index + 1}"
        else:
            assert found is None, f"sello inesperado en la página {page_index + 1}"
