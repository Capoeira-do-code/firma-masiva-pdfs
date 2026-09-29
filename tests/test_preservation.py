"""El PDF original tiene que salir intacto salvo por el sello.

Se comprueba lo que el usuario notaria si se perdiera: el texto sigue siendo
texto, los marcadores llevan a su sitio, los enlaces funcionan, los metadatos
están, el número y el tamaño de las páginas no cambian y las páginas no se han
convertido en imágenes.
"""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from stamper.core.models import ImageElement, Placement, TextElement
from stamper.core.pages import PageScope, PageSelection
from stamper.core.pdf_engine import PDFEngine
from stamper.core.units import mm_to_pt

from conftest import make_pdf


@pytest.fixture
def rich_pdf(workdir: Path) -> Path:
    """PDF con texto, vectores, marcadores, enlaces y metadatos."""
    path = workdir / "rico.pdf"
    doc = pymupdf.open()
    for number in range(4):
        page = doc.new_page(width=595.276, height=841.890)
        page.insert_text((60, 90), f"Capitulo {number + 1}", fontsize=18,
                         fontname="hebo")
        page.insert_text((60, 130), "Texto corrido que debe seguir siendo texto.",
                         fontsize=11, fontname="helv")
        page.draw_circle(pymupdf.Point(300, 400), 80, color=(0.1, 0.3, 0.8),
                         width=2)
        page.draw_rect(pymupdf.Rect(60, 500, 520, 560), fill=(0.93, 0.95, 1.0))

    doc.set_metadata({
        "title": "Documento de referencia",
        "author": "Roberto",
        "subject": "Pruebas de preservación",
        "keywords": "sello, lote, pdf",
    })
    doc.set_toc([[1, "Capitulo 1", 1], [1, "Capitulo 2", 2],
                 [2, "Apartado 2.1", 3], [1, "Capitulo 3", 4]])
    doc[0].insert_link({
        "kind": pymupdf.LINK_GOTO,
        "from": pymupdf.Rect(60, 600, 240, 620),
        "page": 2,
    })
    doc[1].insert_link({
        "kind": pymupdf.LINK_URI,
        "from": pymupdf.Rect(60, 640, 300, 660),
        "uri": "https://example.invalid/documentación",
    })
    doc.save(str(path))
    doc.close()
    return path


def _stamp(engine: PDFEngine, source: Path, marker: Path,
           destination: Path, **kwargs) -> None:
    element = ImageElement(
        image_path=str(marker),
        pages=PageSelection(PageScope.FIRST),
        placement=Placement(rel_x=0.8, rel_y=0.9, width=mm_to_pt(40.0)),
    )
    outcome = engine.stamp_document(source, destination, [element], **kwargs)
    assert outcome.ok


@pytest.mark.parametrize("optimize", [False, True], ids=["conservador", "optimizado"])
def test_everything_important_survives(rich_pdf, marker, workdir, optimize):
    engine = PDFEngine()
    destination = workdir / f"sellado-{optimize}.pdf"
    _stamp(engine, rich_pdf, marker, destination, optimize=optimize)

    original = pymupdf.open(str(rich_pdf))
    stamped = pymupdf.open(str(destination))
    try:
        # Número de páginas y tamaño exacto.
        assert stamped.page_count == original.page_count
        for index in range(original.page_count):
            assert stamped[index].rect == original[index].rect

        # El texto sigue siendo texto extraible.
        for index in range(original.page_count):
            extracted = stamped[index].get_text("text")
            assert f"Capitulo {index + 1}" in extracted
            assert "Texto corrido" in extracted

        # Marcadores.
        assert stamped.get_toc() == original.get_toc()
        assert len(stamped.get_toc()) == 4

        # Enlaces: el interno y el externo.
        links = stamped[0].get_links()
        assert any(link["kind"] == pymupdf.LINK_GOTO for link in links)
        uri_links = stamped[1].get_links()
        assert any(link.get("uri", "").startswith("https://example.invalid")
                   for link in uri_links)

        # Metadatos.
        assert stamped.metadata["title"] == "Documento de referencia"
        assert stamped.metadata["author"] == "Roberto"
        assert stamped.metadata["keywords"] == "sello, lote, pdf"

        # Los vectores siguen siendo vectores: el circulo y el rectángulo
        # aparecen como dibujos, no como píxeles.
        drawings = stamped[0].get_drawings()
        assert len(drawings) >= 2
    finally:
        original.close()
        stamped.close()


def test_pages_are_not_rasterised(rich_pdf, marker, workdir):
    """El sello se añade encima; la página no se convierte en imagen.

    Si el motor rasterizase la página habría una imagen del tamaño de la hoja.
    Se comprueba que la única imagen incrustada es el propio sello.
    """
    engine = PDFEngine()
    destination = workdir / "sellado.pdf"
    _stamp(engine, rich_pdf, marker, destination)

    stamped = pymupdf.open(str(destination))
    try:
        page = stamped[0]
        page_area = page.rect.width * page.rect.height
        for image in page.get_images(full=True):
            xref = image[0]
            for rect in page.get_image_rects(xref):
                assert rect.width * rect.height < page_area * 0.35, (
                    "hay una imagen que cubre la página: se ha rasterizado")
        assert len(page.get_images()) == 1
    finally:
        stamped.close()


def test_quality_of_the_stamp_is_preserved(workdir, marker):
    """Sin tratamiento, la imagen se incrusta sin recodificar."""
    from stamper.core.images import prepare_image

    prepared = prepare_image(marker, target_width_pt=mm_to_pt(40.0),
                             target_height_pt=mm_to_pt(20.0))
    assert prepared.lossless_passthrough
    assert prepared.data == Path(marker).read_bytes()


def test_processing_with_opacity_uses_the_alpha_channel(workdir, marker):
    """Con opacidad si hace falta procesar, pero se sigue usando PNG sin perdidas."""
    from stamper.core.images import prepare_image

    prepared = prepare_image(marker, opacity=0.5,
                             target_width_pt=mm_to_pt(40.0),
                             target_height_pt=mm_to_pt(20.0))
    assert not prepared.lossless_passthrough
    assert prepared.data[:8] == b"\x89PNG\r\n\x1a\n"


def test_source_file_is_never_written_to(rich_pdf, marker, workdir):
    before = rich_pdf.read_bytes()
    engine = PDFEngine()
    _stamp(engine, rich_pdf, marker, workdir / "salida.pdf")
    assert rich_pdf.read_bytes() == before


def test_output_is_not_left_half_written_on_failure(rich_pdf, workdir):
    """Si falla la escritura no debe quedar un PDF truncado con el nombre bueno."""
    engine = PDFEngine()
    destination = workdir / "salida.pdf"
    element = ImageElement(image_path=str(workdir / "no-existe.png"))
    with pytest.raises(Exception):
        engine.stamp_document(rich_pdf, destination, [element])
    assert not destination.exists()
    # Tampoco quedan temporales por el camino.
    assert not list(workdir.glob("*.tmp"))


def test_text_stamp_is_searchable_in_the_result(rich_pdf, workdir):
    engine = PDFEngine()
    destination = workdir / "con-texto.pdf"
    element = TextElement(text="REVISADO 29/09/2026", font_size=16.0,
                          placement=Placement(rel_x=0.5, rel_y=0.2))
    engine.stamp_document(rich_pdf, destination, [element])

    stamped = pymupdf.open(str(destination))
    try:
        found = stamped[0].search_for("REVISADO")
        assert found, "el texto del sello no se puede buscar en el PDF"
    finally:
        stamped.close()


def test_standard_font_is_not_embedded_for_latin_text(workdir):
    """Un sello de texto normal no debe incrustar una fuente en cada página.

    Se midió que incrustar un subconjunto añade unos 26 KB **por página
    sellada**. Aquí se ponen tres elementos de texto en tres páginas distintas,
    que es la forma de pedir varias páginas con el modelo de una página por
    elemento: si cada uno incrustara su fuente, el archivo creceria unos 78 KB.
    """
    engine = PDFEngine()
    source = make_pdf(workdir / "tres.pdf", pages=3, with_text=False)
    destination = workdir / "con-fecha.pdf"
    elements = [
        TextElement(name=f"Fecha {number}", text="Firmado el 29/09/2026",
                    font_size=9.0,
                    pages=PageSelection(PageScope.SPECIFIC, number))
        for number in (1, 2, 3)
    ]
    outcome = engine.stamp_document(source, destination, elements)
    assert outcome.pages_stamped == (1, 2, 3)

    added = destination.stat().st_size - source.stat().st_size
    assert added < 12_000, (
        f"el sello de texto ha añadido {added} bytes: parece que se esta "
        "incrustando la fuente en cada página")

    stamped = pymupdf.open(str(destination))
    try:
        for index in range(3):
            embedded = [name for _xref, _ext, _type, name, _ref, _enc
                        in stamped[index].get_fonts() if "+" in name]
            assert not embedded, f"hay fuentes incrustadas: {embedded}"
            assert "Firmado el 29/09/2026" in stamped[index].get_text("text")
    finally:
        stamped.close()


def test_text_outside_latin1_still_works(workdir):
    """El euro o un alfabeto no latino usan la ruta que sí incrusta la fuente."""
    engine = PDFEngine()
    source = make_pdf(workdir / "base.pdf", with_text=False)
    destination = workdir / "euro.pdf"
    element = TextElement(text="Importe: 9.073,80 €", font_size=12.0)
    engine.stamp_document(source, destination, [element])

    stamped = pymupdf.open(str(destination))
    try:
        extracted = stamped[0].get_text("text")
        assert "9.073,80" in extracted
        assert "€" in extracted, "se ha perdido el símbolo del euro"
    finally:
        stamped.close()


def test_spanish_accents_survive_the_light_path(workdir):
    engine = PDFEngine()
    source = make_pdf(workdir / "base.pdf", with_text=False)
    destination = workdir / "acentos.pdf"
    text = "Señalización y Camión · Última revisión"
    element = TextElement(text=text, font_size=12.0)
    engine.stamp_document(source, destination, [element])

    stamped = pymupdf.open(str(destination))
    try:
        assert text in stamped[0].get_text("text")
    finally:
        stamped.close()


def test_output_overhead_stays_reasonable(workdir, marker):
    """Sellar no debe multiplicar el tamaño del documento."""
    engine = PDFEngine()
    source = make_pdf(workdir / "base.pdf", pages=8)
    destination = workdir / "sellado.pdf"
    elements = [
        ImageElement(image_path=str(marker),
                     pages=PageSelection(PageScope.LAST, "1"),
                     placement=Placement(rel_x=0.8, rel_y=0.9,
                                         width=mm_to_pt(45.0))),
        TextElement(text="Firmado el 29/09/2026", font_size=9.0,
                    pages=PageSelection(PageScope.FIRST),
                    placement=Placement(rel_x=0.2, rel_y=0.95)),
    ]
    engine.stamp_document(source, destination, elements)

    added = destination.stat().st_size - source.stat().st_size
    # El marcador de pruebas es un PNG de colores planos; con la firma real es
    # bastante menos. El límite deja margen sin dejar pasar una regresión.
    assert added < 60_000, f"el sello ha añadido {added} bytes"


def test_long_document_keeps_every_page_and_only_stamps_one(workdir, marker):
    """Un documento de 40 páginas sale con sus 40 páginas y un solo sello."""
    engine = PDFEngine()
    source = make_pdf(workdir / "largo.pdf", pages=40)
    destination = workdir / "largo-sellado.pdf"
    element = ImageElement(image_path=str(marker),
                           pages=PageSelection(PageScope.LAST),
                           placement=Placement(rel_x=0.5, rel_y=0.9,
                                               width=mm_to_pt(30.0)))
    outcome = engine.stamp_document(source, destination, [element])
    assert outcome.pages_stamped == (40,)

    stamped = pymupdf.open(str(destination))
    try:
        assert stamped.page_count == 40
        # Solo la última página lleva imagen.
        assert len(stamped[39].get_images()) == 1
        for index in range(39):
            assert not stamped[index].get_images(), (
                f"hay un sello inesperado en la página {index + 1}")
    finally:
        stamped.close()
