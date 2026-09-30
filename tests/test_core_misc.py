"""Tests de unidades, variables, selección de páginas e imágenes."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image

from stamper.core.images import (apply_opacity, downscale_for_target, inspect_image,
                                 is_supported_image, prepare_image,
                                 remove_white_background, rotate_expand)
from stamper.core.models import WhiteRemoval
from stamper.core.pages import MissingPagePolicy, PageScope, PageSelection
from stamper.core.pdf_engine import PDFEngine
from stamper.core.units import (PT_PER_MM, Unit, describe_page_size, format_pt,
                                mm_to_pt, pt_to_mm)
from stamper.core.variables import (VariableContext, expand, unknown_variables)


# ---------------------------------------------------------------------------
# Unidades
# ---------------------------------------------------------------------------
def test_millimetre_conversion_matches_the_pdf_standard():
    """25,4 mm son exactamente 72 puntos: es la base de todo lo demás."""
    assert mm_to_pt(25.4) == pytest.approx(72.0)
    assert pt_to_mm(72.0) == pytest.approx(25.4)
    assert PT_PER_MM == pytest.approx(72.0 / 25.4)


@pytest.mark.parametrize("unit", list(Unit))
def test_units_round_trip(unit):
    for points in (0.0, 1.0, 72.0, 595.276, 1234.5):
        assert unit.to_pt(unit.from_pt(points)) == pytest.approx(points)


def test_page_size_descriptions():
    assert describe_page_size(595.276, 841.890) == "A4 vertical"
    assert describe_page_size(841.890, 595.276) == "A4 horizontal"
    assert describe_page_size(612.0, 792.0) == "Letter vertical"
    assert describe_page_size(792.0, 612.0) == "Letter horizontal"
    assert "mm" in describe_page_size(400.0, 650.0)


def test_format_pt_uses_the_requested_unit():
    assert format_pt(mm_to_pt(35.0)) == "35.0 mm"
    assert format_pt(72.0, Unit.INCH) == "1.000 in"
    assert format_pt(72.0, Unit.PT) == "72.0 pt"


# ---------------------------------------------------------------------------
# Variables
# ---------------------------------------------------------------------------
def test_variables_are_resolved_at_processing_time():
    moment = datetime(2026, 9, 29, 9, 41)
    context = VariableContext(source=Path("/x/Albaranes/contrato001.pdf"),
                              page_number=2, page_count=4, index=7, total=148,
                              moment=moment)
    assert expand("Firmado el {date}", context) == "Firmado el 29/09/2026"
    assert expand("{time}", context) == "09:41"
    assert expand("{date_iso}", context) == "2026-09-29"
    assert expand("{filename}", context) == "contrato001"
    assert expand("{parent}", context) == "Albaranes"
    assert expand("{page} de {pages}", context) == "2 de 4"
    assert expand("{index}/{count}", context) == "7/148"


def test_unknown_variables_are_left_visible():
    """Una variable mal escrita se ve en la previsualización, no desaparece."""
    context = VariableContext.for_preview()
    assert expand("Hola {fehca}", context) == "Hola {fehca}"
    assert unknown_variables("{date} y {fehca} y {otra}") == ["fehca", "otra"]
    assert unknown_variables("{date} {filename}") == []


def test_expand_handles_empty_input():
    assert expand("", VariableContext.for_preview()) == ""


# ---------------------------------------------------------------------------
# Descubrimiento progresivo de PDFs
# ---------------------------------------------------------------------------
def test_pdf_discovery_is_recursive_fast_and_skips_hidden_trees(tmp_path):
    root_pdf = tmp_path / "raiz.PDF"
    nested_pdf = tmp_path / "clientes" / "2026" / "contrato.pdf"
    hidden_pdf = tmp_path / ".cache" / "oculto.pdf"
    ignored = tmp_path / "clientes" / "notas.txt"
    nested_pdf.parent.mkdir(parents=True)
    hidden_pdf.parent.mkdir()
    for path in (root_pdf, nested_pdf, hidden_pdf, ignored):
        path.write_bytes(b"x")

    scanned: list[Path] = []
    found = list(PDFEngine.iter_collect_pdfs(
        [tmp_path], recursive=True, on_directory=scanned.append))

    assert set(found) == {root_pdf, nested_pdf}
    assert tmp_path in scanned
    assert hidden_pdf.parent not in scanned


def test_pdf_discovery_can_be_cancelled_between_directories(tmp_path):
    for name in ("a", "b", "c"):
        folder = tmp_path / name
        folder.mkdir()
        (folder / f"{name}.pdf").write_bytes(b"x")
    scanned: list[Path] = []

    found = list(PDFEngine.iter_collect_pdfs(
        [tmp_path], recursive=True, on_directory=scanned.append,
        should_stop=lambda: len(scanned) >= 2))

    assert len(scanned) == 2
    assert len(found) <= 1


# ---------------------------------------------------------------------------
# Página del elemento
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("scope,page_number,pages,expected", [
    (PageScope.FIRST, 1, 6, 1),
    (PageScope.FIRST, 1, 1, 1),
    (PageScope.LAST, 1, 6, 6),
    (PageScope.LAST, 1, 1, 1),
    (PageScope.SPECIFIC, 3, 6, 3),
    (PageScope.SPECIFIC, 1, 6, 1),
    (PageScope.SPECIFIC, 6, 6, 6),
])
def test_each_scope_resolves_to_exactly_one_page(scope, page_number, pages, expected):
    """Un elemento se aplica a una sola página, nunca a varias."""
    result = PageSelection(scope, page_number).resolve(pages)
    assert result.index == expected - 1
    assert result.indices == (expected - 1,)
    assert len(result.indices) == 1
    assert result.ok
    assert not result.has_warning


def test_zero_page_document_is_handled():
    result = PageSelection(PageScope.FIRST).resolve(0)
    assert result.index is None
    assert result.indices == ()
    assert not result.ok


@pytest.mark.parametrize("policy,expected_index,substituted", [
    (MissingPagePolicy.USE_LAST_PAGE, 2, True),
    (MissingPagePolicy.SKIP_DOCUMENT, None, False),
])
def test_missing_page_policies(policy, expected_index, substituted):
    """La página 9 en un documento de 3: se sustituye o se omite."""
    result = PageSelection(PageScope.SPECIFIC, 9).resolve(3, policy)
    assert result.index == expected_index
    assert result.substituted is substituted
    assert result.requested == 9
    assert result.page_count == 3
    assert result.has_warning
    assert result.warning_text()
    assert "9" in result.warning_text()


def test_first_and_last_never_produce_a_warning():
    """Cualquier PDF tiene primera y última página."""
    for scope in (PageScope.FIRST, PageScope.LAST):
        for pages in (1, 2, 500):
            result = PageSelection(scope).resolve(pages)
            assert result.ok and not result.has_warning


def test_applies_to_answers_for_a_single_page():
    """Es lo que usa el lienzo para no dibujar el sello en páginas ajenas."""
    selection = PageSelection(PageScope.SPECIFIC, 3)
    assert selection.applies_to(2, 5)
    assert not selection.applies_to(0, 5)
    assert not selection.applies_to(4, 5)

    last = PageSelection(PageScope.LAST)
    assert last.applies_to(4, 5)
    assert not last.applies_to(0, 5)


def test_page_selection_serialisation_round_trip():
    original = PageSelection(PageScope.SPECIFIC, 7)
    restored = PageSelection.from_dict(original.to_dict())
    assert restored.scope is PageScope.SPECIFIC
    assert restored.page_number == 7
    assert restored.describe() == "Página 7"
    assert PageSelection(PageScope.LAST).describe() == "Última página"


def test_page_number_is_validated():
    assert PageSelection(PageScope.SPECIFIC, 1).validate() is None
    assert PageSelection(PageScope.SPECIFIC, 0).validate() is not None
    assert PageSelection(PageScope.SPECIFIC, 99999999).validate() is not None
    # Con primera o última el número no se usa, así que nunca es un problema.
    assert PageSelection(PageScope.FIRST, 0).validate() is None


@pytest.mark.parametrize("stored,expected_scope,expected_number", [
    ({"scope": "all"}, PageScope.FIRST, 1),
    ({"scope": "odd"}, PageScope.FIRST, 1),
    ({"scope": "even"}, PageScope.SPECIFIC, 2),
    ({"scope": "custom", "expression": "4"}, PageScope.SPECIFIC, 4),
    ({"scope": "custom", "expression": "2-6,8"}, PageScope.SPECIFIC, 2),
    ({"scope": "custom", "expression": "ultima"}, PageScope.LAST, 1),
    ({"scope": "custom", "expression": ""}, PageScope.LAST, 1),
    ({"scope": "inventado"}, PageScope.FIRST, 1),
    ({}, PageScope.FIRST, 1),
])
def test_old_templates_are_migrated(stored, expected_scope, expected_number):
    """Una plantilla guardada con el modelo antiguo sigue cargando.

    Se traduce a la página más parecida en lugar de descartarla: quedarse sin
    los presets al actualizar sería peor que la traducción aproximada.
    """
    selection = PageSelection.from_dict(stored)
    assert selection.scope is expected_scope
    if expected_scope is PageScope.SPECIFIC:
        assert selection.page_number == expected_number


# ---------------------------------------------------------------------------
# Imágenes
# ---------------------------------------------------------------------------
@pytest.fixture
def signature_on_white(tmp_path: Path) -> Path:
    """Firma oscura sobre fondo blanco, como un escaneo real."""
    path = tmp_path / "escaneo.png"
    image = Image.new("RGB", (200, 100), (255, 255, 255))
    for x in range(20, 180):
        for y in range(45, 55):
            image.putpixel((x, y), (20, 20, 60))
    for x in range(60, 80):                 # un gris claro, casi fondo
        for y in range(20, 30):
            image.putpixel((x, y), (243, 243, 243))
    image.save(path)
    return path


def test_supported_formats():
    assert is_supported_image("firma.png")
    assert is_supported_image("firma.JPG")
    assert is_supported_image("sello.webp")
    assert not is_supported_image("documento.pdf")
    assert not is_supported_image("notas.txt")


def test_inspect_image_reports_dimensions(signature_on_white):
    info = inspect_image(signature_on_white)
    assert (info.width, info.height) == (200, 100)
    assert info.aspect == pytest.approx(2.0)


def test_white_removal_keeps_the_ink_and_drops_the_background(signature_on_white):
    from stamper.core.images import load_image
    source = load_image(signature_on_white)
    processed = remove_white_background(
        source, WhiteRemoval(enabled=True, tolerance=24, softness=6))

    # El trazo se queda opaco.
    assert processed.getpixel((100, 50))[3] > 200
    # El fondo blanco desaparece.
    assert processed.getpixel((5, 5))[3] == 0
    # El original no se ha tocado.
    assert source.getpixel((5, 5))[3] == 255


def test_white_removal_disabled_changes_nothing(signature_on_white):
    from stamper.core.images import load_image
    source = load_image(signature_on_white)
    assert remove_white_background(source, WhiteRemoval(enabled=False)) is source


def test_higher_tolerance_removes_light_greys(signature_on_white):
    from stamper.core.images import load_image
    source = load_image(signature_on_white)
    gentle = remove_white_background(
        source, WhiteRemoval(enabled=True, tolerance=4, softness=0))
    aggressive = remove_white_background(
        source, WhiteRemoval(enabled=True, tolerance=40, softness=0))
    # El gris claro sobrevive con tolerancia baja y no con la alta.
    assert gentle.getpixel((70, 25))[3] > 0
    assert aggressive.getpixel((70, 25))[3] == 0


def test_opacity_scales_the_alpha_channel(signature_on_white):
    from stamper.core.images import load_image
    source = load_image(signature_on_white)
    half = apply_opacity(source, 0.5)
    assert half.getpixel((100, 50))[3] == pytest.approx(127, abs=2)
    assert apply_opacity(source, 1.0) is source


def test_rotation_expands_the_canvas(signature_on_white):
    from stamper.core.images import load_image
    source = load_image(signature_on_white)
    turned = rotate_expand(source, 90)
    assert (turned.width, turned.height) == (source.height, source.width)
    free = rotate_expand(source, 30)
    assert free.width > source.width and free.height > source.height
    assert rotate_expand(source, 0) is source


def test_downscale_only_when_oversized():
    big = Image.new("RGBA", (6000, 3000))
    reduced = downscale_for_target(big, mm_to_pt(40.0), mm_to_pt(20.0), max_dpi=600)
    assert reduced.width < big.width
    # 40 mm a 600 ppp son unos 945 px.
    assert 800 < reduced.width < 1100

    small = Image.new("RGBA", (300, 150))
    assert downscale_for_target(small, mm_to_pt(40.0), mm_to_pt(20.0),
                                max_dpi=600) is small


def test_prepare_image_is_cached(signature_on_white):
    first = prepare_image(signature_on_white, opacity=0.8,
                          target_width_pt=100.0, target_height_pt=50.0)
    second = prepare_image(signature_on_white, opacity=0.8,
                           target_width_pt=100.0, target_height_pt=50.0)
    assert first is second


def test_prepare_image_quarter_turns_delegate_to_the_pdf_engine(signature_on_white):
    """Un giro de 90 grados no remuestrea: lo aplica PyMuPDF al incrustar."""
    prepared = prepare_image(signature_on_white, extra_rotation_ccw=90.0,
                             target_width_pt=100.0, target_height_pt=50.0)
    assert prepared.rotate_hint == 90
    assert prepared.lossless_passthrough


def test_prepare_image_free_angle_is_applied_to_the_bitmap(signature_on_white):
    prepared = prepare_image(signature_on_white, extra_rotation_ccw=37.0,
                             target_width_pt=100.0, target_height_pt=50.0)
    assert prepared.rotate_hint == 0
    assert not prepared.lossless_passthrough
    assert prepared.width > 200          # el lienzo se ha ampliado al girar


def test_corrupt_image_raises_a_readable_error(tmp_path):
    from stamper.core.errors import ImageLoadError
    broken = tmp_path / "roto.png"
    broken.write_bytes(b"no soy una imagen")
    with pytest.raises(ImageLoadError) as info:
        inspect_image(broken)
    assert "roto.png" in str(info.value)
